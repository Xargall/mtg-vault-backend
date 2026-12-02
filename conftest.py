import os

from cryptography.fernet import Fernet

# Throwaway key for tests only, so no key is stored in the repo.
os.environ.setdefault("FERNET_KEY", Fernet.generate_key().decode())
import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

_pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
os.environ.setdefault("AUTH_SIGNING_KEY", base64.b64encode(_pem).decode())  # throwaway key for tests only
os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-" + "x" * 40)
os.environ.setdefault("SUPABASE_URL", "https://test.supabase.co")
