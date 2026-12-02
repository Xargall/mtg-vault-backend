"""Umgekehrte Spiegelung (Phase 14d): Django (führend) -> Supabase (Backup).

Nur Nutzerdaten (Decks, Deck-Karten, Sammlung, Wunschliste) von Konten, die in Supabase existieren. Nie die Karten-Mirrors,
nie auth/vault/storage. Schreiben per Management-API-SQL (`jsonb_populate_recordset`, upsert per PK) - idempotent, ein
abgebrochener Lauf wird beim nächsten einfach fortgesetzt. Löschen nur mit delete=True."""
import json
import secrets
import uuid

from django.core.serializers.json import DjangoJSONEncoder

from .supabase_sync import SPECS, Result, SourceError, convert

TABLES = ("decks", "deck_cards", "collection_cards", "wishlist")  # FK-Reihenfolge; Löschen rückwärts
PUSH_SPECS = [s for s in SPECS if s.table in TABLES]
BATCH = 200


def _owner_ids(source) -> set:
    return {uuid.UUID(r["id"]) for r in source.fetch_users()}


def _django_rows(spec, owners):
    qs = spec.model.objects.all()
    qs = qs.filter(deck__user_id__in=owners) if spec.table == "deck_cards" else qs.filter(user_id__in=owners)
    return {obj.pk: obj for obj in qs}


def _payload(obj) -> dict:
    return {f.column: f.value_from_object(obj) for f in obj._meta.concrete_fields}


def _upsert_sql(spec, objs) -> str:
    cols = [f.column for f in spec.model._meta.concrete_fields]
    pk = spec.model._meta.pk.column
    data = json.dumps([_payload(o) for o in objs], cls=DjangoJSONEncoder)
    tag = "p" + secrets.token_hex(8)  # Dollar-Quote-Tag, der garantiert nicht im Payload vorkommt
    assert f"${tag}$" not in data
    col_list = ", ".join(f'"{c}"' for c in cols)
    sets = ", ".join(f'"{c}" = excluded."{c}"' for c in cols if c != pk)
    return (f'insert into public."{spec.table}" ({col_list}) select {col_list} '
            f'from jsonb_populate_recordset(null::public."{spec.table}", ${tag}${data}${tag}$::jsonb) '
            f'on conflict ("{pk}") do update set {sets}')


def _delete_sql(spec, keys) -> str:
    ids = ", ".join(f"'{uuid.UUID(str(k))}'" for k in keys)  # UUID() validiert -> keine Injektion
    return f'delete from public."{spec.table}" where "{spec.model._meta.pk.column}" in ({ids})'


def push(source, *, apply: bool = False, delete: bool = False, allow_empty: bool = False) -> list[Result]:
    """Vergleicht Django mit Supabase. Result.missing = fehlt in Supabase (wird eingefügt), changed = abweichend (wird
    überschrieben), extra = nur in Supabase (wird nur mit delete=True gelöscht). apply=False schreibt nichts."""
    owners = _owner_ids(source)
    plans = []
    for spec in PUSH_SPECS:
        model, pk = spec.model, spec.model._meta.pk
        theirs = {}
        res = Result(spec.table)
        for row in source.fetch(spec):
            fields, unmapped = convert(model, row)
            res.unmapped |= unmapped
            theirs[fields[pk.attname]] = fields
        ours = _django_rows(spec, owners)
        res.source, res.django = len(theirs), len(ours)
        upserts = []
        for key, obj in ours.items():
            fields = theirs.get(key)
            if fields is None:
                res.missing.append(key)
            else:
                diff = {k: (v, getattr(obj, k)) for k, v in fields.items() if getattr(obj, k) != v}
                if not diff:
                    continue
                res.changed[key] = diff
            upserts.append(obj)
        res.extra = [k for k in theirs if k not in ours]
        if delete and not allow_empty and res.extra and not ours:  # leere Django-Seite sieht nach Fehler aus, nicht nach "alles gelöscht"
            raise SourceError(f"{spec.table}: Django hat 0 Zeilen, Supabase {len(theirs)} - abgebrochen (--allow-empty, falls gewollt).")
        plans.append((spec, res, upserts))
    if apply:
        for spec, res, upserts in plans:
            for i in range(0, len(upserts), BATCH):
                source.query(_upsert_sql(spec, upserts[i:i + BATCH]), write=True)
        if delete:
            for spec, res, _ in reversed(plans):
                for i in range(0, len(res.extra), BATCH):
                    source.query(_delete_sql(spec, res.extra[i:i + BATCH]), write=True)
    return [res for _, res, _ in plans]
