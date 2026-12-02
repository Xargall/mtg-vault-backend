"""Eigene Anmeldung (Pendant zu Supabase Auth): Passwort, Google-ID-Token, Gast, Refresh, Logout, Passwort ändern.
Neue Konten brauchen einen gültigen Invite-Token (serverseitig erzwungen, wie der Trigger enforce_invite_on_signup);
bestehende, schon eingeladene Konten melden sich ohne an."""
import uuid

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from . import tokens
from .models import InvitedUser, InviteRedemption, User


class AuthThrottle(AnonRateThrottle):
    scope = "auth"


class GuestThrottle(AnonRateThrottle):
    scope = "auth_guest"


class NoAuth(BaseAuthentication):
    """Authentifiziert nie, liefert aber den WWW-Authenticate-Header, damit Fehler 401 statt 403 werden."""

    def authenticate(self, request):
        return None

    def authenticate_header(self, request):
        return "Bearer"


def public(throttle=AuthThrottle):
    def wrap(view):
        view = throttle_classes([throttle])(view)
        view = permission_classes([AllowAny])(view)
        view = authentication_classes([NoAuth])(view)
        return view
    return wrap


def _str(data, name, max_len=256):
    value = data.get(name)
    if not isinstance(value, str) or not value or len(value) > max_len:
        raise ValidationError({name: "Expected a non-empty string"})
    return value


def _consume_invite(user: User, token) -> None:
    """Löst einen Invite-Token für `user` ein oder bricht ab (Aufrufer rollt die Transaktion zurück)."""
    try:
        token = uuid.UUID(str(token))
    except ValueError:
        raise PermissionDenied("invite_required")
    used = InviteRedemption.objects.filter(token=token, status="pending", expires_at__gt=timezone.now()).update(
        status="consumed", consumed_by=user, consumed_at=timezone.now())
    if not used:
        raise PermissionDenied("invite_required")
    InvitedUser.objects.get_or_create(user=user)


@api_view(["POST"])
@public()
def password_signup(request):
    email = _str(request.data, "email").strip().lower()
    password = _str(request.data, "password", 128)
    try:
        validate_email(email)
        validate_password(password)
    except DjangoValidationError as e:
        raise ValidationError({"detail": list(e.messages)})
    with transaction.atomic():
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError({"detail": "email_taken"})
        user = User.objects.create_user(email, password, provider="email")
        _consume_invite(user, request.data.get("invite_token"))
    return Response(tokens.session_for(user), status=201)


@api_view(["POST"])
@public()
def password_login(request):
    email = _str(request.data, "email").strip().lower()
    password = _str(request.data, "password", 128)
    user = User.objects.filter(email__iexact=email).first()
    if user is None:
        make_password(password)  # gleiche Rechenzeit, damit Kontenexistenz nicht messbar ist
    if user is None or not user.is_active or not user.check_password(password):
        raise AuthenticationFailed("invalid_credentials")
    return Response(tokens.session_for(user))


@api_view(["POST"])
@public()
def google_login(request):
    if not settings.GOOGLE_CLIENT_ID:
        return Response({"detail": "google_not_configured"}, status=503)
    from google.auth.transport import requests as g_requests
    from google.oauth2 import id_token
    try:
        info = id_token.verify_oauth2_token(_str(request.data, "id_token", 4096), g_requests.Request(), settings.GOOGLE_CLIENT_ID)
    except ValueError:
        raise AuthenticationFailed("invalid_google_token")
    if not info.get("email_verified") or not info.get("email"):
        raise AuthenticationFailed("email_not_verified")
    email = info["email"].lower()
    with transaction.atomic():
        user = (User.objects.select_for_update().filter(google_sub=info["sub"]).first()
                or User.objects.select_for_update().filter(email__iexact=email).first())  # verifizierte E-Mail verknüpft
        if user is None:
            meta = {k: info[k] for k in ("name", "picture") if info.get(k)}
            user = User.objects.create(email=email, provider="google", google_sub=info["sub"], user_metadata=meta,
                                       password=make_password(None))
        elif not user.is_active:
            raise AuthenticationFailed("invalid_credentials")
        elif user.google_sub is None:
            user.google_sub = info["sub"]
            user.save(update_fields=["google_sub"])
        if not InvitedUser.objects.filter(user=user).exists():
            _consume_invite(user, request.data.get("invite_token"))  # Fehler -> Transaktion (auch Konto-Neuanlage) zurück
    return Response(tokens.session_for(user))


@api_view(["POST"])
@public(GuestThrottle)
def guest_login(request):
    user = User.objects.create(is_guest=True, provider="anonymous", password=make_password(None))
    return Response(tokens.session_for(user), status=201)


@api_view(["POST"])
@public()
def refresh(request):
    return Response(tokens.rotate(_str(request.data, "refresh_token")))


@api_view(["POST"])
@public()
def logout(request):  # idempotent und ohne Login: wer das Token hat, darf die Kette beenden
    tokens.revoke(_str(request.data, "refresh_token"))
    return Response(status=204)


@api_view(["POST"])
def password_change(request):
    user = request.user
    if user.is_guest:
        raise PermissionDenied("guest_cannot_set_password")
    new = _str(request.data, "new_password", 128)
    try:
        validate_password(new, user)
    except DjangoValidationError as e:
        raise ValidationError({"detail": list(e.messages)})
    user.set_password(new)
    user.save(update_fields=["password"])
    tokens.revoke_all(user)  # alle anderen Sitzungen ungültig
    return Response(tokens.session_for(user))


@api_view(["GET"])
@public()
def jwks(request):
    return Response(tokens.jwks())
