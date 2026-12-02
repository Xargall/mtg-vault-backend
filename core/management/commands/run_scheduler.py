import logging

from django.core.management.base import BaseCommand

from core import jobs


class Command(BaseCommand):
    help = "Dauerprozess: führt fällige Jobs aus (Gast-/Token-Cleanup, DB-Backup, Karten-Sync, Reconcile-Bericht)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="nur einmal alle fälligen Jobs ausführen und beenden")

    def handle(self, *args, once=False, **opts):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
        if once:
            self.stdout.write(f"gelaufen: {jobs.tick()}")
        else:
            jobs.loop()
