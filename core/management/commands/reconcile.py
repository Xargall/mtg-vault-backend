from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.supabase_sync import SourceError, SupabaseSource, run


def report(stdout, results):
    stdout.write(f"{'Table':20}{'Supabase':>9}{'Django':>8}{'missing':>8}{'changed':>8}{'extra':>7}")
    for r in results:
        flag = "" if r.clean else "  <-- difference"
        stdout.write(f"{r.name:20}{r.source:>9}{r.django:>8}{len(r.missing):>7}{len(r.changed):>8}{len(r.extra):>7}{flag}")
        if r.skipped:
            stdout.write(f"    skipped: {r.skipped}")
        if r.unmapped:
            stdout.write(f"    Supabase columns without a Django field (schema drift): {sorted(r.unmapped)}")
        for pk, diff in list(r.changed.items())[:3]:
            stdout.write(f"    z. B. {pk}: {diff}")


class Command(BaseCommand):
    help = "Compares Django with Supabase (read-only). Exit code 1 on differences; --fix aligns Django."

    def add_arguments(self, parser):
        parser.add_argument("--fix", action="store_true", help="bring Django to the exact Supabase state (upsert + delete extras)")
        parser.add_argument("--allow-empty", action="store_true")

    def handle(self, *args, fix=False, allow_empty=False, **opts):
        try:
            results = run(SupabaseSource(settings.SUPABASE_URL, settings.SUPABASE_PAT), apply=fix, allow_empty=allow_empty)
        except SourceError as e:
            raise CommandError(str(e))
        report(self.stdout, results)
        if fix:
            self.stdout.write(self.style.SUCCESS("Django was brought to the Supabase state."))
        elif not all(r.clean for r in results):
            raise CommandError("Differences found (see above); align with --fix.")
        else:
            self.stdout.write(self.style.SUCCESS("No differences."))
