from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Backfill: mirrors Supabase exactly to Django (idempotent, one transaction). Equivalent to `reconcile --fix`."

    def add_arguments(self, parser):
        parser.add_argument("--allow-empty", action="store_true")

    def handle(self, *args, allow_empty=False, **opts):
        call_command("reconcile", fix=True, allow_empty=allow_empty, stdout=self.stdout)
