from datetime import timedelta
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
env = environ.Env(DJANGO_DEBUG=(bool, False))

DEBUG = env("DJANGO_DEBUG")
SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-insecure" if DEBUG else "")
# Im Betrieb nie mit Platzhalter/kurzem Schlüssel starten (er signiert Sessions und CSRF-Tokens).
if not DEBUG and (len(SECRET_KEY) < 32 or SECRET_KEY in ("change-me", "dev-insecure")):
    raise ImproperlyConfigured("DJANGO_SECRET_KEY fehlt oder ist zu schwach (mind. 32 Zeichen) - siehe README, Abschnitt Schlüssel erzeugen")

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
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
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
SUPABASE_PUSH = env.bool("SUPABASE_PUSH", default=False)  # Phase 14d: Django -> Supabase spiegeln (nur wenn Django führt)
SUPABASE_PUSH_DELETE = env.bool("SUPABASE_PUSH_DELETE", default=False)  # auch in Django gelöschte Zeilen in Supabase löschen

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

# --- Betrieb hinter einem TLS-Proxy (Caddy, Cloudflare Tunnel, ...) ---
NUM_PROXIES = env.int("NUM_PROXIES", default=0)  # 0 = nur die direkte Verbindung zählt (X-Forwarded-For wird ignoriert); hinter 1 Proxy: 1
ENABLE_ADMIN = env.bool("ENABLE_ADMIN", default=DEBUG)  # Django-Admin ist im Betrieb aus, solange nicht ausdrücklich gewünscht
if env.bool("BEHIND_TLS_PROXY", default=False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = env.int("HSTS_SECONDS", default=3600)  # erst nach erfolgreichem Test hochsetzen (z. B. 31536000)
    CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

REST_FRAMEWORK = {
    "NUM_PROXIES": NUM_PROXIES,
    "DEFAULT_PAGINATION_CLASS": "core.pagination.DefaultPagination",
    "DEFAULT_AUTHENTICATION_CLASSES": ["core.authentication.SupabaseJWTAuthentication"],
    "DEFAULT_THROTTLE_RATES": {"invite_verify": "10/min", "auth": "20/min", "auth_guest": "20/hour", "gemini": "30/min"},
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
