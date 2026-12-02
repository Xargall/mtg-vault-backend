from django.core.management.base import BaseCommand

from core.tokens import generate_key_b64


class Command(BaseCommand):
    help = "Generates an ES256 signing key for AUTH_SIGNING_KEY (base64). Put it into .env only, never commit it."

    def handle(self, *args, **opts):
        self.stdout.write(generate_key_b64())
