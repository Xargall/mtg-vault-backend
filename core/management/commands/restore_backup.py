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
    help = ("Spielt ein Backup ein (DB-Dump + zugehöriges Medien-Archiv). ÜBERSCHREIBT die aktuelle Datenbank - "
            "gedacht für eine frische Instanz (Umzug/NAS). Danach Karten per run_job sync_mtg / sync_ygo neu laden.")

    def add_arguments(self, parser):
        parser.add_argument("--file", help="Dump-Datei (Standard: neuester in /backups)")
        parser.add_argument("--yes", action="store_true", help="Überschreiben ausdrücklich bestätigen")

    def handle(self, *args, file=None, yes=False, **opts):
        dumps = sorted(Path(BACKUP_DIR).glob("mtgvault-2*.dump"))
        dump = Path(file) if file else (dumps[-1] if dumps else None)
        if not dump or not dump.is_file():
            raise CommandError(f"Kein Dump gefunden (gesucht in {BACKUP_DIR}).")
        if not yes:
            raise CommandError(f"Würde die Datenbank mit {dump.name} ÜBERSCHREIBEN. Zum Ausführen --yes angeben.")
        db = connection.settings_dict
        connection.close()
        res = subprocess.run(
            ["pg_restore", "--clean", "--if-exists", "--no-owner", "--no-privileges", "-h", db["HOST"] or "localhost",
             "-p", str(db["PORT"] or 5432), "-U", db["USER"], "-d", db["NAME"], str(dump)],
            env={**os.environ, "PGPASSWORD": db["PASSWORD"]}, capture_output=True, text=True, timeout=3600)
        if res.returncode:  # pg_restore meldet auch harmlose Warnungen mit Exit 1 - nur echte Fehler zeigen
            # pg_dump (Client 17) schreibt "SET transaction_timeout", das ein Postgres-16-Server nicht kennt: harmlos, die Daten sind vollständig
            errors = [l for l in res.stderr.splitlines()
                      if "error" in l.lower() and "unrecognized configuration parameter" not in l and "errors ignored on restore" not in l]
            if errors:
                raise CommandError("pg_restore fehlgeschlagen:\n" + "\n".join(errors[:10]))
        self.stdout.write(f"Datenbank aus {dump.name} wiederhergestellt.")
        media = dump.with_name(dump.name.replace("mtgvault-", "mtgvault-media-", 1).removesuffix(".dump") + ".tar.gz")
        if media.is_file():
            root = Path(settings.MEDIA_ROOT)
            with tarfile.open(media) as tar:
                tar.extractall(root.parent, filter="data")  # "data": verweigert Pfade außerhalb und Sonderdateien
            self.stdout.write(f"Medien aus {media.name} wiederhergestellt.")
        else:
            self.stdout.write("Kein Medien-Archiv zu diesem Dump gefunden (keine Avatare gesichert?).")
        call_command("migrate", interactive=False, verbosity=0)
        self.stdout.write(self.style.SUCCESS("Fertig. Karten neu laden: run_job sync_mtg und run_job sync_ygo."))
