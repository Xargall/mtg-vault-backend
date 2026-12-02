from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.card_sync import sync_cards
from core.supabase_sync import SourceError, SupabaseSource


class Command(BaseCommand):
    help = "Spiegelt scryfall_cards / ygoprodeck_* aus Supabase (nur lesen) nach Django; idempotent, kann wiederholt laufen."

    def add_arguments(self, parser):
        parser.add_argument("--allow-empty", action="store_true")

    def handle(self, *args, allow_empty=False, **opts):
        last = {}

        def progress(table, n):
            if n // 20000 != last.get(table, 0) // 20000:
                self.stdout.write(f"  {table}: {n}")
            last[table] = n

        try:
            stats = sync_cards(SupabaseSource(settings.SUPABASE_URL, settings.SUPABASE_PAT), progress, allow_empty)
        except SourceError as e:
            raise CommandError(str(e))
        for table, (n, deleted) in stats.items():
            self.stdout.write(f"{table:24}{n:>8} gespiegelt, {deleted} entfernt")
        self.stdout.write(self.style.SUCCESS("Karten-Mirror auf Supabase-Stand."))
