"""Mirrors the public card tables (scryfall_cards, ygoprodeck_*) from Supabase to Django.

Read-only against Supabase (management API, read_only). Keyset paging instead of offset (178k rows), upsert in batches,
then rows that no longer exist in Supabase are deleted. Rows are not compared one by one -
an upsert is idempotent and cheaper than a diff over 178k objects."""
from django.db import transaction

from .models import ScryfallCard, YgoCard, YgoPrintCode
from .supabase_sync import SourceError, convert

# (Supabase table, model, PK column, PK type, page size); FK-safe order, deletion runs backwards
CARD_SPECS = [
    ("ygoprodeck_cards", YgoCard, "id", int, 5000),
    ("ygoprodeck_print_codes", YgoPrintCode, "set_code", str, 5000),
    ("scryfall_cards", ScryfallCard, "id", str, 3000),
]


def _literal(v) -> str:
    return str(v) if isinstance(v, int) else "'" + str(v).replace("'", "''") + "'"


def fetch_pages(source, table: str, pk: str, size: int):
    last = None
    while True:
        where = f"where t.{pk} > {_literal(last)}" if last is not None else ""
        page = source.query(f"select to_jsonb(t) as row from public.{table} t {where} order by t.{pk} limit {size}")
        if not page:
            return
        rows = [p["row"] for p in page]
        yield rows
        last = rows[-1][pk]
        if len(rows) < size:
            return


def sync_cards(source, progress=lambda *_: None, allow_empty: bool = False) -> dict:
    """Brings the card tables in Django to the Supabase state; returns {table: (read, deleted)}.
    Everything in one transaction: on an error Django stays unchanged."""
    stats, unmapped = {}, {}
    with transaction.atomic():
        seen_by_model = {}
        for table, model, pk, _, size in CARD_SPECS:
            pk_attr = model._meta.pk.attname
            seen, names = set(), [f.attname for f in model._meta.concrete_fields if not f.primary_key]
            for rows in fetch_pages(source, table, pk, size):
                objs = []
                for row in rows:
                    fields, extra = convert(model, row)
                    if extra:
                        unmapped.setdefault(table, set()).update(extra)
                    seen.add(fields[pk_attr])
                    objs.append(model(**fields))
                model.objects.bulk_create(objs, batch_size=1000, update_conflicts=True,
                                          unique_fields=[pk_attr], update_fields=names)
                progress(table, len(seen))
            if not seen and model.objects.exists() and not allow_empty:  # guard against an empty/faulty source
                raise SourceError(f"{table}: source returned 0 rows, Django has data - aborted (allow_empty).")
            seen_by_model[model] = seen
            stats[table] = [len(seen), 0]
        if unmapped:  # better to abort loudly on schema drift than to silently lose columns
            raise SourceError(f"Supabase columns without a Django field (schema drift): { {k: sorted(v) for k, v in unmapped.items()} }")
        for table, model, *_ in reversed(CARD_SPECS):
            stale = list(set(model.objects.values_list("pk", flat=True)) - seen_by_model[model])
            for i in range(0, len(stale), 5000):
                model.objects.filter(pk__in=stale[i:i + 5000]).delete()
            stats[table][1] = len(stale)
    return stats
