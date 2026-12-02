from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.supabase_sync import SourceError, SupabaseSource, run


def report(stdout, results):
    stdout.write(f"{'Tabelle':20}{'Supabase':>9}{'Django':>8}{'fehlt':>7}{'anders':>8}{'extra':>7}")
    for r in results:
        flag = "" if r.clean else "  <-- Abweichung"
        stdout.write(f"{r.name:20}{r.source:>9}{r.django:>8}{len(r.missing):>7}{len(r.changed):>8}{len(r.extra):>7}{flag}")
        if r.skipped:
            stdout.write(f"    übersprungen: {r.skipped}")
        if r.unmapped:
            stdout.write(f"    Supabase-Spalten ohne Django-Feld (Schema-Drift): {sorted(r.unmapped)}")
        for pk, diff in list(r.changed.items())[:3]:
            stdout.write(f"    z. B. {pk}: {diff}")


class Command(BaseCommand):
    help = "Vergleicht Django mit Supabase (nur lesen). Exit-Code 1 bei Abweichungen; --fix gleicht an."

    def add_arguments(self, parser):
        parser.add_argument("--fix", action="store_true", help="Django exakt auf Supabase-Stand bringen (upsert + Extras löschen)")
        parser.add_argument("--allow-empty", action="store_true")

    def handle(self, *args, fix=False, allow_empty=False, **opts):
        try:
            results = run(SupabaseSource(settings.SUPABASE_URL, settings.SUPABASE_PAT), apply=fix, allow_empty=allow_empty)
        except SourceError as e:
            raise CommandError(str(e))
        report(self.stdout, results)
        if fix:
            self.stdout.write(self.style.SUCCESS("Django wurde auf Supabase-Stand gebracht."))
        elif not all(r.clean for r in results):
            raise CommandError("Abweichungen gefunden (siehe oben); mit --fix angleichen.")
        else:
            self.stdout.write(self.style.SUCCESS("Keine Abweichungen."))
