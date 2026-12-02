from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.management.commands.reconcile import report
from core.supabase_push import push
from core.supabase_sync import SourceError, SupabaseSource


class Command(BaseCommand):
    help = "Django -> Supabase (Nutzerdaten). Ohne --apply nur Plan (fehlt/anders/extra bezogen auf Supabase)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="wirklich nach Supabase schreiben")
        parser.add_argument("--delete", action="store_true", help="Zeilen löschen, die nur in Supabase existieren")

        parser.add_argument("--allow-empty", action="store_true", help="Löschen auch dann, wenn Django für eine Tabelle 0 Zeilen hat")

    def handle(self, *args, apply=False, delete=False, allow_empty=False, **opts):
        try:
            results = push(SupabaseSource(settings.SUPABASE_URL, settings.SUPABASE_PAT), apply=apply, delete=delete, allow_empty=allow_empty)
        except SourceError as e:
            raise CommandError(str(e))
        report(self.stdout, results)
        self.stdout.write(self.style.SUCCESS("Geschrieben." if apply else "Nur Plan - nichts geschrieben (--apply)."))
