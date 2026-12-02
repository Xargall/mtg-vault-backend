import os
import subprocess
import tarfile
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from core.jobs import BACKUP_DIR


class Command(BaseCommand):
    help = ("Restores a backup (DB dump + matching media archive). OVERWRITES the current database - "
            "meant for a fresh instance (move/NAS). Afterwards reload cards via run_job sync_mtg / sync_ygo.")

    def add_arguments(self, parser):
        parser.add_argument("--file", help="dump file (default: newest in /backups)")
        parser.add_argument("--yes", action="store_true", help="explicitly confirm the overwrite")

    def handle(self, *args, file=None, yes=False, **opts):
        dumps = sorted(Path(BACKUP_DIR).glob("mtgvault-2*.dump"))
        dump = Path(file) if file else (dumps[-1] if dumps else None)
        if not dump or not dump.is_file():
            raise CommandError(f"No dump found (searched in {BACKUP_DIR}).")
        if not yes:
            raise CommandError(f"Would OVERWRITE the database with {dump.name}. Pass --yes to proceed.")
        db = connection.settings_dict
        connection.close()
        res = subprocess.run(
            ["pg_restore", "--clean", "--if-exists", "--no-owner", "--no-privileges", "-h", db["HOST"] or "localhost",
             "-p", str(db["PORT"] or 5432), "-U", db["USER"], "-d", db["NAME"], str(dump)],
            env={**os.environ, "PGPASSWORD": db["PASSWORD"]}, capture_output=True, text=True, timeout=3600)
        if res.returncode:  # pg_restore also reports harmless warnings with exit 1 - only show real errors
            # pg_dump (client 17) writes "SET transaction_timeout", which a Postgres 16 server does not know: harmless, the data is complete
            errors = [l for l in res.stderr.splitlines()
                      if "error" in l.lower() and "unrecognized configuration parameter" not in l and "errors ignored on restore" not in l]
            if errors:
                raise CommandError("pg_restore failed:\n" + "\n".join(errors[:10]))
        self.stdout.write(f"Database restored from {dump.name}.")
        media = dump.with_name(dump.name.replace("mtgvault-", "mtgvault-media-", 1).removesuffix(".dump") + ".tar.gz")
        if media.is_file():
            root = Path(settings.MEDIA_ROOT)
            with tarfile.open(media) as tar:
                tar.extractall(root.parent, filter="data")  # "data": refuses paths outside and special files
            self.stdout.write(f"Media restored from {media.name}.")
        else:
            self.stdout.write("No media archive found for this dump (no avatars backed up?).")
        call_command("migrate", interactive=False, verbosity=0)
        self.stdout.write(self.style.SUCCESS("Done. Reload cards: run_job sync_mtg and run_job sync_ygo."))
