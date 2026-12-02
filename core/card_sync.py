"""Spiegelt die öffentlichen Karten-Tabellen (scryfall_cards, ygoprodeck_*) aus Supabase nach Django.

Nur lesend gegen Supabase (Management-API, read_only). Keyset-Paging statt Offset (178k Zeilen), Upsert in Batches,
danach werden Zeilen gelöscht, die in Supabase nicht mehr existieren. Die Zeilen werden nicht einzeln verglichen -
ein Upsert ist idempotent und billiger als ein Diff über 178k Objekte."""
from django.db import transaction

from .models import ScryfallCard, YgoCard, YgoPrintCode
from .supabase_sync import SourceError, convert

# (Supabase-Tabelle, Model, PK-Spalte, PK-Typ, Seitengröße); FK-sichere Reihenfolge, Löschen läuft rückwärts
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
    """Bringt die Karten-Tabellen in Django auf Supabase-Stand; gibt {tabelle: (gelesen, gelöscht)} zurück.
    Alles in einer Transaktion: bei einem Fehler bleibt Django unverändert."""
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
            if not seen and model.objects.exists() and not allow_empty:  # Schutz vor leerer/fehlerhafter Quelle
                raise SourceError(f"{table}: Quelle liefert 0 Zeilen, Django hat Daten - abgebrochen (allow_empty).")
            seen_by_model[model] = seen
            stats[table] = [len(seen), 0]
        if unmapped:  # Schema-Drift lieber laut abbrechen als stillschweigend Spalten verlieren
            raise SourceError(f"Supabase-Spalten ohne Django-Feld (Schema-Drift): { {k: sorted(v) for k, v in unmapped.items()} }")
        for table, model, *_ in reversed(CARD_SPECS):
            stale = list(set(model.objects.values_list("pk", flat=True)) - seen_by_model[model])
            for i in range(0, len(stale), 5000):
                model.objects.filter(pk__in=stale[i:i + 5000]).delete()
            stats[table][1] = len(stale)
    return stats
