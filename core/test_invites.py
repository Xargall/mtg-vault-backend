from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import InvitedUser, InviteCode, InviteRedemption, User

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _fresh_throttle():
    cache.clear()


def verify(code, client=None):
    return (client or APIClient()).post("/api/invites/verify/", {"code": code}, format="json")


def test_verify_needs_no_login_and_issues_a_token_for_active_codes_only():
    InviteCode.objects.create(code="GOOD")
    InviteCode.objects.create(code="OFF", is_active=False)
    r = verify("GOOD")
    assert r.status_code == 200 and InviteRedemption.objects.get(token=r.json()["token"]).code_id == "GOOD"
    assert verify("OFF").status_code == 400 and verify("nope").status_code == 400
    assert verify(123).status_code == 400 and verify("OFF").json() == {"detail": "invite_invalid"}


def test_verify_is_rate_limited():
    codes = [verify(f"guess{i}").status_code for i in range(12)]
    assert codes[:10] == [400] * 10 and codes[10:] == [429, 429]


def test_redeem_marks_user_invited_exactly_once_and_respects_expiry():
    InviteCode.objects.create(code="GOOD")
    user = User.objects.create_user("a@example.com")
    api = APIClient()
    api.force_authenticate(user)
    token = verify("GOOD").json()["token"]
    assert api.post("/api/invites/redeem/", {"token": token}, format="json").json() == {"redeemed": True}
    assert InvitedUser.objects.filter(user=user).exists() and api.get("/me/").json()["is_invited"] is True
    other = APIClient()
    other.force_authenticate(User.objects.create_user("b@example.com"))
    assert other.post("/api/invites/redeem/", {"token": token}, format="json").json() == {"redeemed": False}  # schon verbraucht

    expired = InviteRedemption.objects.create(code_id="GOOD", expires_at=timezone.now() - timedelta(seconds=1))
    assert other.post("/api/invites/redeem/", {"token": str(expired.token)}, format="json").json() == {"redeemed": False}
    assert other.post("/api/invites/redeem/", {"token": "not-a-uuid"}, format="json").json() == {"redeemed": False}
    assert not InvitedUser.objects.filter(user__email="b@example.com").exists()


def test_redeem_requires_login():
    assert APIClient().post("/api/invites/redeem/", {"token": "x"}, format="json").status_code in (401, 403)
