import logging

from django.core.management.base import BaseCommand

from core import jobs


class Command(BaseCommand):
    help = "Long-running process: runs due jobs (guest/token cleanup, DB backup, card sync, reconcile report)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="run all due jobs once and exit")

    def handle(self, *args, once=False, **opts):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
        if once:
            self.stdout.write(f"gelaufen: {jobs.tick()}")
        else:
            jobs.loop()
