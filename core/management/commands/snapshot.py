import json

from django.core.management.base import BaseCommand, CommandError

from core import snapshot


class Command(BaseCommand):
    help = "Prints checksums of all user data + avatars as JSON; with --compare <file> it is compared against an earlier state (exit 1 on difference)."

    def add_arguments(self, parser):
        parser.add_argument("--compare", help="path of a previously created snapshot file")
        parser.add_argument("--output", help="write JSON to this file instead of the console (platform-independent, e.g. /backups/snapshot.json)")

    def handle(self, *args, compare=None, output=None, **opts):
        now = snapshot.take()
        if not compare:
            text = json.dumps(now, indent=1, sort_keys=True)
            if output:
                with open(output, "w", encoding="utf-8") as fh:
                    fh.write(text)
                self.stdout.write(f"Snapshot written to {output}.")
            else:
                self.stdout.write(text)
            return
        with open(compare, encoding="utf-8") as fh:
            problems = snapshot.diff(json.load(fh), now)
        if problems:
            raise CommandError("Differences:\n  " + "\n  ".join(problems))
        self.stdout.write(self.style.SUCCESS(
            f"Identical: {sum(t['count'] for t in now['tables'].values())} records in {len(now['tables'])} tables, {len(now['media'])} media files."))
