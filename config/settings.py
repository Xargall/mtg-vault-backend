from datetime import timedelta
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent
env = environ.Env(DJANGO_DEBUG=(bool, False))

SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-insecure")
DEBUG = env("DJANGO_DEBUG")

# Pflicht aus der Umgebung - kein Default im Repo.
FERNET_KEY = env("FERNET_KEY")

ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

INSTALLED_APPS = [
    "django.contrib.postgres",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "core",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

# sqlite-Fallback nur, damit pytest ohne Postgres läuft; Compose setzt DATABASE_URL.
DATABASES = {"default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")}

SUPABASE_URL = env("SUPABASE_URL").rstrip("/")  # z. B. https://<ref>.supabase.co

# Nur für import_from_supabase/reconcile (lesend); nie committen, per `-e SUPABASE_PAT=...` übergeben.
SUPABASE_PAT = env("SUPABASE_PAT", default="")

# --- Scheduler (Phase 11) ---
SCHEDULER_JOBS = [j for j in env("SCHEDULER_JOBS", default="").split(",") if j]  # leer = alle
GUEST_MAX_AGE_HOURS = env.int("GUEST_MAX_AGE_HOURS", default=24)
BACKUP_KEEP = env.int("BACKUP_KEEP", default=7)

# --- Proxies (Phase 10) ---
MOXFIELD_USER_AGENT = env("MOXFIELD_USER_AGENT", default="")  # von Moxfield gewährt, geheim halten (nur .env)
GEMINI_API_KEY = env("GEMINI_API_KEY", default="")  # optionaler geteilter Fallback-Key

# --- Eigene Authentifizierung (Phase 9) ---
AUTH_SIGNING_KEY = env("AUTH_SIGNING_KEY")  # base64(PEM) eines ES256-Schlüssels, erzeugen: manage.py generate_auth_key
AUTH_ISSUER = env("AUTH_ISSUER", default="mtg-vault")
ACCESS_TOKEN_TTL = env.int("ACCESS_TOKEN_TTL", default=3600)
REFRESH_TOKEN_TTL = timedelta(days=env.int("REFRESH_TOKEN_DAYS", default=30))
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", default="")  # OAuth-Client-ID (Web) für die Prüfung der Google-ID-Tokens
ACCEPT_SUPABASE_TOKENS = env.bool("ACCEPT_SUPABASE_TOKENS", default=True)  # nach dem Cutover auf False

CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])

REST_FRAMEWORK = {
    "DEFAULT_PAGINATION_CLASS": "core.pagination.DefaultPagination",
    "DEFAULT_AUTHENTICATION_CLASSES": ["core.authentication.SupabaseJWTAuthentication"],
    "DEFAULT_THROTTLE_RATES": {"invite_verify": "10/min", "auth": "20/min", "auth_guest": "20/hour", "gemini": "30/min"},  # hinter Proxy: NUM_PROXIES setzen, sonst zählt die Proxy-IP
    "COERCE_DECIMAL_TO_STRING": False,  # wie PostgREST: Zahlen als JSON-Zahlen
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

AUTH_USER_MODEL = "core.User"

# bcrypt vorn: importierte Supabase-Hashes ($2a$) sollen verifizierbar sein.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.BCryptPasswordHasher",
]

STATIC_URL = "static/"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
