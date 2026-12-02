"""Prüfsummen der Nutzerdaten - beweist, dass ein Umzug/Restore nichts verändert oder verloren hat."""
import hashlib
import json
from pathlib import Path

from django.apps import apps
from django.conf import settings

# Karten-Mirrors fehlen bewusst im Backup (per Sync neu aufbaubar) und werden nur gezählt, nicht verglichen
INFO_ONLY = {"ScryfallCard", "YgoCard", "YgoPrintCode", "JobRun"}


def take() -> dict:
    out = {"tables": {}, "info": {}, "media": {}}
    for model in sorted(apps.get_app_config("core").get_models(), key=lambda m: m.__name__):
        name = model.__name__
        if name in INFO_ONLY:
            out["info"][name] = model.objects.count()
            continue
        h, n = hashlib.sha256(), 0
        for row in model.objects.order_by("pk").values_list(*[f.attname for f in model._meta.concrete_fields]).iterator():
            h.update(json.dumps(row, default=str, sort_keys=True).encode())
            n += 1
        out["tables"][name] = {"count": n, "sha256": h.hexdigest()}
    root = Path(settings.MEDIA_ROOT)
    for f in sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []:
        out["media"][f.relative_to(root).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


def diff(expected: dict, actual: dict) -> list[str]:
    problems = []
    for section in ("tables", "media"):
        for key in sorted(set(expected[section]) | set(actual[section])):
            if expected[section].get(key) != actual[section].get(key):
                problems.append(f"{section}/{key}: erwartet {expected[section].get(key)}, gefunden {actual[section].get(key)}")
    return problems
