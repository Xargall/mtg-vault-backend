import json
import re
from pathlib import Path

from django.http import JsonResponse
from rest_framework.decorators import api_view, parser_classes
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import MultiPartParser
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
                     "is_invited": InvitedUser.objects.filter(user=request.user).exists()})


@api_view(["PUT"])
@parser_classes([MultiPartParser])
def me_avatar(request):
    upload = request.FILES.get("file")
    if not upload or not (upload.content_type or "").startswith("image/"):
        raise ValidationError({"file": "An image is required"})
    if upload.size > MAX_AVATAR_BYTES:
        raise ValidationError({"file": "Max 5 MB"})
    ext = re.sub(r"[^a-z0-9]", "", Path(upload.name).suffix.lower())[:5] or "jpg"
    avatar, _ = Avatar.objects.get_or_create(user=request.user)
    if avatar.image:
        avatar.image.delete(save=False)  # immer genau eine Datei pro User, wie der upsert-Pfad in Supabase
    avatar.image.save(f"{request.user.id}/avatar.{ext}", upload, save=True)
    return Response({"size": avatar.image.size})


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
