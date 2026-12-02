import os

from cryptography.fernet import Fernet

# Wegwerf-Key nur für Tests, damit kein Key im Repo steht.
os.environ.setdefault("FERNET_KEY", Fernet.generate_key().decode())
os.environ.setdefault("SUPABASE_URL", "https://test.supabase.co")
