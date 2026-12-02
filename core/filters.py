"""Shared query-parameter filters for the read API (PostgREST-like, so the Angular client can translate
its Supabase queries 1:1 on failover).

`field=x`, `field__in=a&field__in=b` (repeated, values may contain commas), `field__istartswith`, `field__icontains`,
`feld__iexact`, `feld__isnull=true|false`, `feld__iregex` (PostgREST imatch), `feld__not_istartswith`, `ordering=feld,-feld2`. Unbekannte Felder/Lookups -> 400."""
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError

LOOKUPS = {"in", "istartswith", "icontains", "iexact", "isnull", "iregex", "not_istartswith"}
MAX_REGEX = 100  # iregex is evaluated as a Postgres regex: limit the length
RESERVED = {"limit", "offset", "ordering", "format"}


def apply_filters(qs, params, allowed: set, alias: dict | None = None, skip: set = frozenset()):
    alias = alias or {}
    for key in params:
        if key in RESERVED or key in skip:
            continue
        field, _, lookup = key.partition("__")
        if field not in allowed or (lookup and lookup not in LOOKUPS):
            raise ValidationError({key: "Unbekannter Filter."})
        if lookup == "in":
            value = params.getlist(key)
        elif lookup == "isnull":
            value = params[key].lower() == "true"
        else:
            value = params[key]
            if value.lower() in ("true", "false"):  # PostgREST spelling for booleans
                value = value.capitalize()
        if lookup == "iregex" and len(value) > MAX_REGEX:
            raise ValidationError({key: "Pattern too long."})
        negate = lookup == "not_istartswith"
        orm = alias.get(field, field) + (f"__{'istartswith' if negate else lookup}" if lookup else "")
        try:
            qs = qs.exclude(**{orm: value}) if negate else qs.filter(**{orm: value})
        except (ValueError, TypeError, DjangoValidationError):
            raise ValidationError({key: "Invalid value."})
    return qs


def apply_ordering(qs, params, allowed: set, alias: dict | None = None, default=None):
    alias = alias or {}
    raw = params.get("ordering")
    fields = [f for f in raw.split(",") if f] if raw else ([default] if default else [])
    order = []
    for f in fields:
        name = f.lstrip("-")
        if name not in allowed | {"pk"}:
            raise ValidationError({"ordering": "Unbekanntes Feld."})
        order.append(("-" if f.startswith("-") else "") + alias.get(name, name))
    return qs.order_by(*order, "pk") if order else qs
