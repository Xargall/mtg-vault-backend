from datetime import timedelta
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
env = environ.Env(DJANGO_DEBUG=(bool, False))

DEBUG = env("DJANGO_DEBUG")
SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-insecure" if DEBUG else "")
# Never start in production with a placeholder/short key (it signs sessions and CSRF tokens).
if not DEBUG and (len(SECRET_KEY) < 32 or SECRET_KEY in ("change-me", "dev-insecure")):
    raise ImproperlyConfigured("DJANGO_SECRET_KEY is missing or too weak (at least 32 characters) - see the README section on generating keys")

# Required from the environment - no default in the repo.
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

# sqlite fallback only so pytest runs without Postgres; Compose sets DATABASE_URL.
DATABASES = {"default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")}

SUPABASE_URL = env("SUPABASE_URL").rstrip("/")  # z. B. https://<ref>.supabase.co

# Only for import_from_supabase/reconcile (read-only); never commit, pass via `-e SUPABASE_PAT=...`.
SUPABASE_PAT = env("SUPABASE_PAT", default="")
SUPABASE_PUSH = env.bool("SUPABASE_PUSH", default=False)  # Phase 14d: mirror Django -> Supabase (only when Django leads)
SUPABASE_PUSH_DELETE = env.bool("SUPABASE_PUSH_DELETE", default=False)  # also delete rows in Supabase that were deleted in Django

# --- Scheduler (Phase 11) ---
SCHEDULER_JOBS = [j for j in env("SCHEDULER_JOBS", default="").split(",") if j]  # empty = all
GUEST_MAX_AGE_HOURS = env.int("GUEST_MAX_AGE_HOURS", default=24)
BACKUP_KEEP = env.int("BACKUP_KEEP", default=7)

# --- Proxies (Phase 10) ---
MOXFIELD_USER_AGENT = env("MOXFIELD_USER_AGENT", default="")  # granted by Moxfield, keep secret (.env only)
GEMINI_API_KEY = env("GEMINI_API_KEY", default="")  # optionaler geteilter Fallback-Key

# --- Own authentication (phase 9) ---
AUTH_SIGNING_KEY = env("AUTH_SIGNING_KEY")  # base64(PEM) of an ES256 key, generate with: manage.py generate_auth_key
AUTH_ISSUER = env("AUTH_ISSUER", default="mtg-vault")
ACCESS_TOKEN_TTL = env.int("ACCESS_TOKEN_TTL", default=3600)
REFRESH_TOKEN_TTL = timedelta(days=env.int("REFRESH_TOKEN_DAYS", default=30))
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", default="")  # OAuth client ID (web) used to verify Google ID tokens
ACCEPT_SUPABASE_TOKENS = env.bool("ACCEPT_SUPABASE_TOKENS", default=True)  # set to False after the cutover

CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])

# --- Betrieb hinter einem TLS-Proxy (Caddy, Cloudflare Tunnel, ...) ---
NUM_PROXIES = env.int("NUM_PROXIES", default=0)  # 0 = only the direct connection counts (X-Forwarded-For is ignored); behind 1 proxy: 1
ENABLE_ADMIN = env.bool("ENABLE_ADMIN", default=DEBUG)  # Django admin is off in production unless explicitly requested
if env.bool("BEHIND_TLS_PROXY", default=False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = env.int("HSTS_SECONDS", default=3600)  # only raise after a successful test (e.g. 31536000)
    CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

REST_FRAMEWORK = {
    "NUM_PROXIES": NUM_PROXIES,
    "DEFAULT_PAGINATION_CLASS": "core.pagination.DefaultPagination",
    "DEFAULT_AUTHENTICATION_CLASSES": ["core.authentication.SupabaseJWTAuthentication"],
    "DEFAULT_THROTTLE_RATES": {"invite_verify": "10/min", "auth": "20/min", "auth_guest": "20/hour", "gemini": "30/min"},
    "COERCE_DECIMAL_TO_STRING": False,  # like PostgREST: numbers as JSON numbers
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
