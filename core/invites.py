"""Pendant zu verify_invite_code / redeem_invite_for_current_user (Supabase). verify läuft VOR der Registrierung
(kein Login) und wird deshalb pro IP gedrosselt, damit Invite-Codes nicht durchprobiert werden können."""
import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from .models import InvitedUser, InviteCode, InviteRedemption

REDEMPTION_TTL = timedelta(minutes=15)  # wie Supabase: expires_at = now() + 15 min


class InviteVerifyThrottle(AnonRateThrottle):
    scope = "invite_verify"


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([InviteVerifyThrottle])
def invite_verify(request):
    code = request.data.get("code")
    if not isinstance(code, str) or not InviteCode.objects.filter(code=code, is_active=True).exists():
        raise ValidationError({"detail": "invite_invalid"})
    redemption = InviteRedemption.objects.create(code_id=code, expires_at=timezone.now() + REDEMPTION_TTL)
    return Response({"token": str(redemption.token)})


@api_view(["POST"])
def invite_redeem(request):
    try:
        token = uuid.UUID(str(request.data.get("token")))
    except ValueError:
        return Response({"redeemed": False})
    with transaction.atomic():
        used = InviteRedemption.objects.filter(token=token, status="pending", expires_at__gt=timezone.now()).update(
            status="consumed", consumed_by=request.user, consumed_at=timezone.now())
        if used:
            InvitedUser.objects.get_or_create(user=request.user)
    return Response({"redeemed": bool(used)})
