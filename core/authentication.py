"""Verifiziert Supabase-Access-Tokens (ES256 via JWKS des Projekts) - kein Secret nötig."""
import uuid

import jwt
from django.conf import settings
from rest_framework import authentication, exceptions

from .models import User

_jwks_client = None


def get_signing_key(token: str):
    global _jwks_client
    if _jwks_client is None:  # PyJWKClient cached die Keys selbst
        _jwks_client = jwt.PyJWKClient(f"{settings.SUPABASE_URL}/auth/v1/.well-known/jwks.json")
    return _jwks_client.get_signing_key_from_jwt(token).key


class SupabaseJWTAuthentication(authentication.BaseAuthentication):
    def authenticate(self, request):
        header = authentication.get_authorization_header(request).split()
        if not header or header[0].lower() != b"bearer":
            return None
        if len(header) != 2:
            raise exceptions.AuthenticationFailed("Malformed Authorization header")
        token = header[1].decode()
        try:
            claims = jwt.decode(
                token,
                get_signing_key(token),
                algorithms=["ES256"],  # explizit: nie die Algorithmen aus dem Token-Header übernehmen
                audience="authenticated",
                issuer=f"{settings.SUPABASE_URL}/auth/v1",
            )
        except jwt.PyJWTError as e:
            raise exceptions.AuthenticationFailed(f"Invalid token: {e}")
        if claims.get("is_anonymous"):
            raise exceptions.AuthenticationFailed("Guest accounts are not mirrored")
        user, _ = User.objects.update_or_create(
            id=uuid.UUID(claims["sub"]),  # echte UUID, sonst ist user.id beim allerersten Request ein str
            defaults={
                "email": claims.get("email") or None,
                "provider": (claims.get("app_metadata") or {}).get("provider", ""),
            },
        )
        return user, claims

    def authenticate_header(self, request):
        return "Bearer"
