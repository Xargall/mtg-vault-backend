import os

from cryptography.fernet import Fernet

# Wegwerf-Key nur für Tests, damit kein Key im Repo steht.
os.environ.setdefault("FERNET_KEY", Fernet.generate_key().decode())
import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

_pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
os.environ.setdefault("AUTH_SIGNING_KEY", base64.b64encode(_pem).decode())  # Wegwerf-Key nur für Tests
os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-" + "x" * 40)
os.environ.setdefault("SUPABASE_URL", "https://test.supabase.co")
