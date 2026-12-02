import json
import re
from pathlib import Path

from django.http import FileResponse, Http404, JsonResponse
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import Avatar, InvitedUser, UserSecret

SECRET_NAMES = {"gemini_api_key"}  # Allowlist: nur Secrets, die die App wirklich kennt
MAX_METADATA_BYTES = 16 * 1024
MAX_AVATAR_BYTES = 5 * 1024 * 1024
MAX_SECRET_CHARS = 512


def health(request):
    return JsonResponse({"status": "ok"})


@api_view(["GET", "PATCH", "DELETE"])
def me(request):
    if request.method == "DELETE":  # Pendant zu delete_unprivileged_account; Cascade räumt alle User-Daten
        request.user.delete()
        return Response(status=204)
    if request.method == "PATCH":  # Profil: nur user_metadata (wie updateUser({data}) in Supabase), sonst nichts
        replace, merge = request.data.get("user_metadata"), request.data.get("user_metadata_merge")
        if (replace is None) == (merge is None) or not isinstance(replace if merge is None else merge, dict):
            raise ValidationError({"user_metadata": "Send exactly one of user_metadata / user_metadata_merge (object)"})
        if merge is not None:  # wie updateUser({data}) in Supabase: Schlüssel zusammenführen, null löscht den Schlüssel
            metadata = {**request.user.user_metadata, **merge}
            metadata = {k: v for k, v in metadata.items() if v is not None}
        else:  # exakter Stand (Spiegel aus Supabase)
            metadata = replace
        if len(json.dumps(metadata)) > MAX_METADATA_BYTES:
            raise ValidationError({"user_metadata": "Max 16 KB"})
        request.user.user_metadata = metadata
        request.user.save(update_fields=["user_metadata"])
    return Response({"id": str(request.user.id), "email": request.user.email, "user_metadata": request.user.user_metadata,
                     "created_at": request.user.created_at.isoformat(), "provider": request.user.provider,
                     "is_anonymous": request.user.is_guest,
                     "is_invited": InvitedUser.objects.filter(user=request.user).exists()})


AVATAR_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg",  # .jpeg: vom Dual-Write aus dem Supabase-Bucket übernommen
                "png": "image/png", "webp": "image/webp", "gif": "image/gif"}


def sniff_image(head: bytes) -> str | None:
    """Echten Bildtyp an den Magic Bytes erkennen - Content-Type/Dateiendung vom Client sind frei wählbar (SVG/HTML-Upload = XSS)."""
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return None


@api_view(["PUT", "DELETE"])
@parser_classes([MultiPartParser])
def me_avatar(request):
    avatar = Avatar.objects.filter(user=request.user).first()
    if request.method == "DELETE":
        if avatar:
            avatar.delete()  # post_delete-Signal entfernt auch die Datei
        return Response(status=204)
    upload = request.FILES.get("file")
    if not upload:
        raise ValidationError({"file": "An image is required"})
    if upload.size > MAX_AVATAR_BYTES:
        raise ValidationError({"file": "Max 5 MB"})
    ext = sniff_image(upload.read(16))
    upload.seek(0)
    if not ext:
        raise ValidationError({"file": "Only JPEG, PNG, WebP or GIF images are allowed"})
    avatar, _ = Avatar.objects.get_or_create(user=request.user)
    if avatar.image:
        avatar.image.delete(save=False)  # immer genau eine Datei pro User, wie der upsert-Pfad in Supabase
    avatar.image.save(f"{request.user.id}/avatar.{ext}", upload, save=True)
    return Response({"size": avatar.image.size, "path": f"/avatars/{request.user.id}/"})


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def avatar_file(request, user_id):
    """Öffentlich wie der Supabase-Bucket `avatars` (ein <img> kann keinen Bearer senden); die UUID ist der Pfad."""
    avatar = Avatar.objects.filter(user_id=user_id).first()
    if not avatar or not avatar.image or not avatar.image.storage.exists(avatar.image.name):
        raise Http404()
    ext = Path(avatar.image.name).suffix.lstrip(".")
    res = FileResponse(avatar.image.open("rb"), content_type=AVATAR_TYPES.get(ext, "application/octet-stream"))
    res["X-Content-Type-Options"] = "nosniff"
    res["Content-Security-Policy"] = "default-src 'none'; sandbox"
    res["Cache-Control"] = "public, max-age=86400"  # der Client hängt ?v=<zeit> an, ein neuer Upload umgeht den Cache
    return res


@api_view(["GET", "PUT"])
def me_secret(request, name):
    if name not in SECRET_NAMES:
        raise NotFound()
    if request.method == "GET":  # nur Existenz, nie der Wert (wie has_user_secret)
        return Response({"exists": UserSecret.objects.filter(user=request.user, name=name).exists()})
    value = request.data.get("value")
    if not isinstance(value, str) or not value or len(value) > MAX_SECRET_CHARS:
        raise ValidationError({"value": f"Expected a non-empty string (max {MAX_SECRET_CHARS})"})
    secret, _ = UserSecret.objects.get_or_create(user=request.user, name=name)
    secret.set_value(value)
    secret.save()
    return Response(status=204)
