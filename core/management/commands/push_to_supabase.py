from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.management.commands.reconcile import report
from core.supabase_push import push
from core.supabase_sync import SourceError, SupabaseSource


class Command(BaseCommand):
    help = "Django -> Supabase (user data). Without --apply only a plan (missing/different/extra relative to Supabase)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="actually write to Supabase")
        parser.add_argument("--delete", action="store_true", help="delete rows that exist only in Supabase")

        parser.add_argument("--allow-empty", action="store_true", help="delete even if Django has 0 rows for a table")

    def handle(self, *args, apply=False, delete=False, allow_empty=False, **opts):
        try:
            results = push(SupabaseSource(settings.SUPABASE_URL, settings.SUPABASE_PAT), apply=apply, delete=delete, allow_empty=allow_empty)
        except SourceError as e:
            raise CommandError(str(e))
        report(self.stdout, results)
        self.stdout.write(self.style.SUCCESS("Written." if apply else "Plan only - nothing written (--apply)."))
