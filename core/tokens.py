"""Eigener Token-Aussteller (ES256). Access-Tokens sind kurzlebige JWTs mit denselben Claims wie Supabase
(sub, email, aud=authenticated, is_anonymous, app_metadata.provider), Refresh-Tokens sind zufällig, werden nur als
SHA-256-Hash gespeichert und bei jeder Nutzung rotiert (Wiederverwendung eines alten Tokens widerruft die ganze Kette)."""
import base64
import hashlib
import secrets
import time
import uuid
from functools import lru_cache

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed

from .models import RefreshToken, User

AUDIENCE = "authenticated"


def generate_key_b64() -> str:
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return base64.b64encode(pem).decode()


@lru_cache
def _private_key():
    return serialization.load_pem_private_key(base64.b64decode(settings.AUTH_SIGNING_KEY), password=None)


@lru_cache
def public_key():
    return _private_key().public_key()


@lru_cache
def key_id() -> str:
    der = public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()[:16]


def jwks() -> dict:
    jwk = jwt.algorithms.ECAlgorithm.to_jwk(public_key(), as_dict=True)
    return {"keys": [{**jwk, "kid": key_id(), "alg": "ES256", "use": "sig"}]}


def issue_access_token(user: User) -> str:
    now = int(time.time())
    claims = {
        "iss": settings.AUTH_ISSUER, "aud": AUDIENCE, "sub": str(user.id), "role": "authenticated",
        "iat": now, "exp": now + settings.ACCESS_TOKEN_TTL, "email": user.email or "",
        "is_anonymous": user.is_guest, "app_metadata": {"provider": user.provider}, "user_metadata": user.user_metadata,
    }
    return jwt.encode(claims, _private_key(), algorithm="ES256", headers={"kid": key_id()})


def verify_access_token(token: str) -> dict:
    return jwt.decode(token, public_key(), algorithms=["ES256"], audience=AUDIENCE, issuer=settings.AUTH_ISSUER)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _new_refresh(user: User, family: uuid.UUID) -> str:
    raw = secrets.token_urlsafe(32)
    RefreshToken.objects.create(user=user, family=family, token_hash=_hash(raw),
                                expires_at=timezone.now() + settings.REFRESH_TOKEN_TTL)
    return raw


def session_for(user: User, family: uuid.UUID | None = None) -> dict:
    return {
        "access_token": issue_access_token(user), "refresh_token": _new_refresh(user, family or uuid.uuid4()),
        "token_type": "bearer", "expires_in": settings.ACCESS_TOKEN_TTL,
        "user": public_user(user),
    }


def public_user(user: User) -> dict:
    """Nutzerform wie supabase-js (`user.app_metadata.provider`, `created_at` für den Gast-Ablauf)."""
    return {"id": str(user.id), "email": user.email, "is_anonymous": user.is_guest, "provider": user.provider,
            "created_at": user.created_at.isoformat(), "app_metadata": {"provider": user.provider},
            "user_metadata": user.user_metadata}


def rotate(raw: str) -> dict:
    """Tauscht ein Refresh-Token gegen ein neues Paar. Unbekannt/abgelaufen/widerrufen -> 401; ein bereits
    benutztes Token deutet auf Diebstahl hin -> die gesamte Kette wird widerrufen."""
    reused = False
    with transaction.atomic():
        token = RefreshToken.objects.select_for_update().select_related("user").filter(token_hash=_hash(str(raw))).first()
        if token is None:
            raise AuthenticationFailed("invalid_refresh_token")
        if token.revoked_at is None:
            if token.expires_at <= timezone.now() or not token.user.is_active:
                raise AuthenticationFailed("invalid_refresh_token")
            token.revoked_at = timezone.now()
            token.save(update_fields=["revoked_at"])
            return session_for(token.user, token.family)
        RefreshToken.objects.filter(family=token.family, revoked_at__isnull=True).update(revoked_at=timezone.now())
        reused = True
    # Der Widerruf muss committen, bevor wir den Fehler werfen (sonst rollt atomic ihn zurück)
    if reused:
        raise AuthenticationFailed("invalid_refresh_token")


def revoke(raw: str) -> None:
    token = RefreshToken.objects.filter(token_hash=_hash(str(raw))).first()
    if token:
        RefreshToken.objects.filter(family=token.family, revoked_at__isnull=True).update(revoked_at=timezone.now())


def revoke_all(user: User) -> None:
    RefreshToken.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=timezone.now())
