import time
from datetime import timedelta
from unittest.mock import patch

import jwt
import pytest
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core import tokens
from core.models import InvitedUser, InviteCode, InviteRedemption, RefreshToken, User

pytestmark = pytest.mark.django_db
PW = "correct-horse-battery"


@pytest.fixture(autouse=True)
def _fresh_throttle():
    cache.clear()


def post(path, data=None, token=None):
    c = APIClient()
    if token:
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return c.post(path, data or {}, format="json")


def invite():
    InviteCode.objects.get_or_create(code="GOOD")
    return str(InviteRedemption.objects.create(code_id="GOOD", expires_at=timezone.now() + timedelta(minutes=15)).token)


def signup(email="a@example.com", token=None, password=PW):
    return post("/auth/password/signup/", {"email": email, "password": password, "invite_token": token or invite()})


# ------------------------------------------------------------------ Passwort
def test_signup_needs_a_valid_unused_invite_and_creates_nothing_otherwise():
    for bad in (None, "not-a-uuid", "11111111-1111-1111-1111-111111111111"):
        r = post("/auth/password/signup/", {"email": "a@example.com", "password": PW, "invite_token": bad})
        assert r.status_code == 403 and r.json()["detail"] == "invite_required"
    assert not User.objects.exists()  # no half-created account
    tok = invite()
    assert signup(token=tok).status_code == 201
    assert signup("b@example.com", token=tok).status_code == 403  # Token verbraucht
    assert InvitedUser.objects.count() == 1


def test_signup_validates_email_password_and_duplicates():
    assert signup(password="short").status_code == 400
    assert post("/auth/password/signup/", {"email": "not-an-email", "password": PW, "invite_token": invite()}).status_code == 400
    assert signup().status_code == 201
    r = signup("A@Example.com")  # email is unique case-insensitively
    assert r.status_code == 400 and r.json()["detail"] == "email_taken"


def test_login_and_token_works_against_the_api():
    signup()
    r = post("/auth/password/login/", {"email": "A@example.com", "password": PW})
    assert r.status_code == 200
    body = r.json()
    me = APIClient()
    me.credentials(HTTP_AUTHORIZATION=f"Bearer {body['access_token']}")
    assert me.get("/me/").json()["email"] == "a@example.com"
    assert body["user"]["is_anonymous"] is False and body["token_type"] == "bearer"


def test_login_failures_are_indistinguishable_and_throttled():
    signup()
    wrong = post("/auth/password/login/", {"email": "a@example.com", "password": "nope-nope-nope"})
    unknown = post("/auth/password/login/", {"email": "x@example.com", "password": "nope-nope-nope"})
    assert wrong.status_code == unknown.status_code == 401 and wrong.json() == unknown.json()
    codes = [post("/auth/password/login/", {"email": "a@example.com", "password": "x"}).status_code for _ in range(25)]
    assert 429 in codes


def test_inactive_user_cannot_log_in():
    signup()
    User.objects.update(is_active=False)
    assert post("/auth/password/login/", {"email": "a@example.com", "password": PW}).status_code == 401


# ------------------------------------------------------------------ Tokens
def bearer(token):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return c


def test_access_token_rejections():
    user = User.objects.create_user("a@example.com")
    good = tokens.issue_access_token(user)
    assert bearer(good).get("/me/").status_code == 200
    h = jwt.get_unverified_header(good)
    other = jwt.encode({"sub": str(user.id), "aud": "authenticated", "iss": "mtg-vault", "exp": int(time.time()) + 60},
                       __import__("cryptography.hazmat.primitives.asymmetric.ec", fromlist=["x"]).generate_private_key(
                           __import__("cryptography.hazmat.primitives.asymmetric.ec", fromlist=["x"]).SECP256R1()),
                       algorithm="ES256", headers={"kid": h["kid"]})  # correct kid, wrong key
    assert bearer(other).get("/me/").status_code == 401
    expired = jwt.encode({"sub": str(user.id), "aud": "authenticated", "iss": "mtg-vault", "exp": int(time.time()) - 5},
                         tokens._private_key(), algorithm="ES256", headers={"kid": h["kid"]})
    assert bearer(expired).get("/me/").status_code == 401
    wrong_iss = jwt.encode({"sub": str(user.id), "aud": "authenticated", "iss": "evil", "exp": int(time.time()) + 60},
                           tokens._private_key(), algorithm="ES256", headers={"kid": h["kid"]})
    assert bearer(wrong_iss).get("/me/").status_code == 401
    assert bearer(good[:-3] + "xyz").get("/me/").status_code == 401
    none_alg = jwt.encode({"sub": str(user.id), "aud": "authenticated"}, None, algorithm="none", headers={"kid": h["kid"]})
    assert bearer(none_alg).get("/me/").status_code == 401


def test_own_token_never_creates_users_and_deleted_user_is_locked_out():
    user = User.objects.create_user("a@example.com")
    tok = tokens.issue_access_token(user)
    user.delete()
    assert bearer(tok).get("/me/").status_code == 401 and not User.objects.exists()


def test_supabase_tokens_can_be_switched_off_after_cutover():
    with override_settings(ACCEPT_SUPABASE_TOKENS=False):
        foreign = jwt.encode({"sub": "x"}, "secret", algorithm="HS256", headers={"kid": "supabase-kid"})
        r = bearer(foreign).get("/me/")
        assert r.status_code == 401 and "Unknown token issuer" in r.json()["detail"]


def test_jwks_publishes_the_verification_key():
    keys = APIClient().get("/auth/jwks.json").json()["keys"]
    assert len(keys) == 1 and "d" not in keys[0] and keys[0]["kid"] == tokens.key_id()  # never the private part
    tok = tokens.issue_access_token(User.objects.create_user("a@example.com"))
    pub = jwt.PyJWK(keys[0]).key
    assert jwt.decode(tok, pub, algorithms=["ES256"], audience="authenticated", issuer="mtg-vault")["email"] == "a@example.com"


# ------------------------------------------------------------------ Refresh
def test_refresh_rotates_and_stores_only_hashes():
    s = signup().json()
    assert not RefreshToken.objects.filter(token_hash=s["refresh_token"]).exists()  # never in plain text
    r = post("/auth/refresh/", {"refresh_token": s["refresh_token"]})
    assert r.status_code == 200 and r.json()["refresh_token"] != s["refresh_token"]
    assert bearer(r.json()["access_token"]).get("/me/").status_code == 200


def test_reusing_an_old_refresh_token_kills_the_whole_chain():
    s = signup().json()
    new = post("/auth/refresh/", {"refresh_token": s["refresh_token"]}).json()
    assert post("/auth/refresh/", {"refresh_token": s["refresh_token"]}).status_code == 401  # Wiederverwendung = Diebstahl
    assert post("/auth/refresh/", {"refresh_token": new["refresh_token"]}).status_code == 401  # the new one is dead too
    assert post("/auth/refresh/", {"refresh_token": "unbekannt"}).status_code == 401


def test_expired_refresh_token_and_logout():
    s = signup().json()
    RefreshToken.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert post("/auth/refresh/", {"refresh_token": s["refresh_token"]}).status_code == 401
    s2 = post("/auth/password/login/", {"email": "a@example.com", "password": PW}).json()
    assert post("/auth/logout/", {"refresh_token": s2["refresh_token"]}).status_code == 204
    assert post("/auth/refresh/", {"refresh_token": s2["refresh_token"]}).status_code == 401
    assert post("/auth/logout/", {"refresh_token": "egal"}).status_code == 204  # idempotent


def test_password_change_revokes_other_sessions():
    s = signup().json()
    other = post("/auth/password/login/", {"email": "a@example.com", "password": PW}).json()
    r = post("/auth/password/change/", {"new_password": "an-even-better-pass"}, token=s["access_token"])
    assert r.status_code == 200
    assert post("/auth/refresh/", {"refresh_token": other["refresh_token"]}).status_code == 401
    assert post("/auth/password/login/", {"email": "a@example.com", "password": PW}).status_code == 401
    assert post("/auth/password/login/", {"email": "a@example.com", "password": "an-even-better-pass"}).status_code == 200
    assert post("/auth/password/change/", {"new_password": "short"}, token=s["access_token"]).status_code == 400
    assert post("/auth/password/change/", {"new_password": "x" * 12}).status_code in (401, 403)  # without login


# ------------------------------------------------------------------ Guest
def test_guest_login_gets_a_working_flagged_account():
    r = post("/auth/guest/")
    assert r.status_code == 201 and r.json()["user"]["is_anonymous"] is True
    user = User.objects.get()
    assert user.is_guest and user.email is None and not user.has_usable_password()
    assert bearer(r.json()["access_token"]).get("/api/games/").status_code == 200
    assert post("/auth/password/change/", {"new_password": "x" * 12}, token=r.json()["access_token"]).status_code == 403


def test_guest_creation_is_throttled():
    codes = [post("/auth/guest/").status_code for _ in range(22)]
    assert codes.count(201) == 20 and codes[-1] == 429


# ------------------------------------------------------------------ Google
GOOGLE = {"sub": "g-123", "email": "G@Example.com", "email_verified": True, "name": "Gina", "picture": "http://p"}


def google(info=GOOGLE, **body):
    with override_settings(GOOGLE_CLIENT_ID="cid"), patch("google.oauth2.id_token.verify_oauth2_token", return_value=info) as v:
        r = post("/auth/google/", {"id_token": "tok", **body})
        assert v.call_args.args[2] == "cid"  # the audience is checked
        return r


def test_google_new_user_needs_invite_and_is_rolled_back_without_one():
    assert google().status_code == 403 and not User.objects.exists()
    r = google(invite_token=invite())
    assert r.status_code == 200 and r.json()["user"]["email"] == "g@example.com"
    user = User.objects.get()
    assert user.provider == "google" and user.google_sub == "g-123" and InvitedUser.objects.filter(user=user).exists()
    assert user.user_metadata == {"name": "Gina", "picture": "http://p"}
    assert google().status_code == 200  # afterwards without an invite


def test_google_links_existing_imported_user_by_verified_email_then_by_sub():
    existing = User.objects.create(email="g@example.com", provider="google")
    InvitedUser.objects.create(user=existing)
    assert google().status_code == 200 and User.objects.count() == 1
    existing.refresh_from_db()
    assert existing.google_sub == "g-123"
    renamed = google({**GOOGLE, "email": "new@example.com"})  # email changed -> still the same account
    assert renamed.status_code == 200 and renamed.json()["user"]["id"] == str(existing.id) and User.objects.count() == 1


def test_google_rejects_unverified_email_bad_token_and_missing_config():
    assert google({**GOOGLE, "email_verified": False}).status_code == 401
    with override_settings(GOOGLE_CLIENT_ID="cid"), patch("google.oauth2.id_token.verify_oauth2_token", side_effect=ValueError("bad")):
        assert post("/auth/google/", {"id_token": "x"}).status_code == 401
    with override_settings(GOOGLE_CLIENT_ID=""):
        assert post("/auth/google/", {"id_token": "x"}).status_code == 503


def test_session_user_has_supabase_like_fields(client):
    r = client.post("/auth/guest/")
    user = r.json()["user"]
    assert user["app_metadata"] == {"provider": "anonymous"} and user["created_at"] and user["is_anonymous"] is True
    me = client.get("/me/", HTTP_AUTHORIZATION="Bearer " + r.json()["access_token"]).json()
    assert me["created_at"] == user["created_at"] and me["is_anonymous"] is True
