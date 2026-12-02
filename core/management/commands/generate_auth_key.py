from django.core.management.base import BaseCommand

from core.tokens import generate_key_b64


class Command(BaseCommand):
    help = "Erzeugt einen ES256-Signierschlüssel für AUTH_SIGNING_KEY (base64). Nur in .env eintragen, nie committen."

    def handle(self, *args, **opts):
        self.stdout.write(generate_key_b64())
