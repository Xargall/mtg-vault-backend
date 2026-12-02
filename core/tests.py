import bcrypt
import pytest
from django.db import IntegrityError, transaction

from core.models import CollectionCard, DeckCard, Deck, Game, User, UserSecret, WishlistItem


def test_health(client):
    r = client.get("/health/")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


@pytest.fixture
def user(db):
    return User.objects.create_user("a@example.com", "pw")


@pytest.fixture
def game(db):
    return Game.objects.get(slug="mtg")  # per Migration geseedet


def test_dedup_treats_null_set_code_as_equal(user, game):
    kw = dict(user=user, game=game, card_id="x")
    CollectionCard.objects.create(**kw)
    with pytest.raises(IntegrityError), transaction.atomic():
        CollectionCard.objects.create(**kw)
    # the known print stays allowed next to the unknown one
    CollectionCard.objects.create(**kw, set_code="AMDE-DE033")


def test_check_constraints(user, game):
    with pytest.raises(IntegrityError), transaction.atomic():
        CollectionCard.objects.create(user=user, game=game, card_id="x", quantity=0)
    with pytest.raises(IntegrityError), transaction.atomic():
        WishlistItem.objects.create(user=user, game=game, card_id="x", priority=4)
    deck = Deck.objects.create(user=user, game=game, name="d")
    DeckCard.objects.create(deck=deck, card_id="x")
    with pytest.raises(IntegrityError), transaction.atomic():
        DeckCard.objects.create(deck=deck, card_id="x")


def test_imported_supabase_bcrypt_hash_logs_in(db):
    supa = bcrypt.hashpw(b"geheim", bcrypt.gensalt(prefix=b"2a")).decode()  # Supabase-Format $2a$
    u = User.objects.create(email="b@example.com", password="bcrypt$" + supa)
    assert u.check_password("geheim") and not u.check_password("falsch")


def test_secret_roundtrip_is_encrypted(user):
    s = UserSecret(user=user, name="gemini")
    s.set_value("AIza-key")
    s.save()
    assert "AIza" not in s.encrypted_value and s.get_value() == "AIza-key"


# --- Phase 2: Supabase-JWT-Auth -------------------------------------------
import time

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from core import authentication

from django.conf import settings as dj_settings

ISS = f"{dj_settings.SUPABASE_URL}/auth/v1"  # independent of whether .env or conftest supplies the URL
UID = "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def keys(monkeypatch, db):
    good, other = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setattr(authentication, "get_signing_key", lambda token: good.public_key())
    return good, other


def make_token(key, **over):
    claims = {"sub": UID, "aud": "authenticated", "iss": ISS, "exp": int(time.time()) + 60,
              "email": "j@example.com", "app_metadata": {"provider": "google"}, **over}
    return jwt.encode(claims, key, algorithm="ES256")


def test_valid_token_creates_user(client, keys):
    r = client.get("/me/", HTTP_AUTHORIZATION=f"Bearer {make_token(keys[0])}")
    assert r.status_code == 200, r.content
    assert r.json()["id"] == UID
    assert User.objects.get(id=UID).provider == "google"


@pytest.mark.parametrize("over", [{"exp": 1}, {"aud": "x"}, {"iss": "https://evil/auth/v1"}, {"is_anonymous": True}])
def test_bad_claims_rejected(client, keys, over):
    assert client.get("/me/", HTTP_AUTHORIZATION=f"Bearer {make_token(keys[0], **over)}").status_code == 401


def test_foreign_key_and_missing_token_rejected(client, keys):
    assert client.get("/me/", HTTP_AUTHORIZATION=f"Bearer {make_token(keys[1])}").status_code == 401
    assert client.get("/me/").status_code == 401


def test_first_request_user_id_is_a_uuid(keys):
    import uuid as _uuid

    from rest_framework.test import APIRequestFactory

    req = APIRequestFactory().get("/me/", HTTP_AUTHORIZATION=f"Bearer {make_token(keys[0])}")
    user, _ = authentication.SupabaseJWTAuthentication().authenticate(req)
    assert isinstance(user.id, _uuid.UUID)
