import json

from django.core.management.base import BaseCommand, CommandError

from core import snapshot


class Command(BaseCommand):
    help = "Gibt Prüfsummen aller Nutzerdaten + Avatare als JSON aus; mit --compare <datei> wird gegen einen früheren Stand verglichen (Exit 1 bei Abweichung)."

    def add_arguments(self, parser):
        parser.add_argument("--compare", help="Pfad einer früher erzeugten Snapshot-Datei")
        parser.add_argument("--output", help="JSON in diese Datei schreiben statt auf die Konsole (plattformunabhängig, z. B. /backups/snapshot.json)")

    def handle(self, *args, compare=None, output=None, **opts):
        now = snapshot.take()
        if not compare:
            text = json.dumps(now, indent=1, sort_keys=True)
            if output:
                with open(output, "w", encoding="utf-8") as fh:
                    fh.write(text)
                self.stdout.write(f"Snapshot nach {output} geschrieben.")
            else:
                self.stdout.write(text)
            return
        with open(compare, encoding="utf-8") as fh:
            problems = snapshot.diff(json.load(fh), now)
        if problems:
            raise CommandError("Abweichungen:\n  " + "\n  ".join(problems))
        self.stdout.write(self.style.SUCCESS(
            f"Identisch: {sum(t['count'] for t in now['tables'].values())} Datensätze in {len(now['tables'])} Tabellen, {len(now['media'])} Mediendateien."))
