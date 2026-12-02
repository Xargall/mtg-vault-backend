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
    return Game.objects.create(slug="mtg", name="Magic")


def test_dedup_treats_null_set_code_as_equal(user, game):
    kw = dict(user=user, game=game, card_id="x")
    CollectionCard.objects.create(**kw)
    with pytest.raises(IntegrityError), transaction.atomic():
        CollectionCard.objects.create(**kw)
    # bekannter Druck bleibt neben dem unbekannten erlaubt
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
