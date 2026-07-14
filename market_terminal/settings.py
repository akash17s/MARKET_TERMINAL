"""Settings for the standalone Market Terminal.

Self-contained Django project extracted from the Hitech BIMS ERP: live NSE/BSE
signals, Advance/Decline breadth, charts, Claude AI analysis, and the Angel One
instrument watchlist. Runs locally with NO login (open access) by design.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent

# Local-use app: a baked-in dev key is fine (override with SECRET_KEY in .env).
SECRET_KEY = os.getenv("SECRET_KEY", "dev-insecure-local-market-terminal-key-change-me")
DEBUG = os.getenv("DEBUG", "True").strip().lower() in ("1", "true", "yes", "on")
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "market_data",
]

# No AuthenticationMiddleware — this app has no login. Sessions + CSRF + messages
# are kept so the settings/watchlist forms work.
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ROOT_URLCONF = "market_terminal.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "market_terminal.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = os.getenv("TIME_ZONE", "Asia/Kolkata")  # IST for market hours
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "TIMEOUT": 300,
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Angel One SmartAPI (live market data) ---
ANGEL_API_KEY = os.getenv("ANGEL_API_KEY", "")
ANGEL_CLIENT_CODE = os.getenv("ANGEL_CLIENT_CODE", "")
ANGEL_MPIN = os.getenv("ANGEL_MPIN", "")
ANGEL_TOTP_SECRET = os.getenv("ANGEL_TOTP_SECRET", "")
ANGEL_CANDLE_INTERVAL = os.getenv("ANGEL_CANDLE_INTERVAL", "FIFTEEN_MINUTE")
ANGEL_CANDLE_LOOKBACK_DAYS = int(os.getenv("ANGEL_CANDLE_LOOKBACK_DAYS", "10"))
ANGEL_SESSION_TTL_SECONDS = int(os.getenv("ANGEL_SESSION_TTL_SECONDS", str(6 * 60 * 60)))
ANGEL_QUOTE_TTL_SECONDS = int(os.getenv("ANGEL_QUOTE_TTL_SECONDS", "3"))
ANGEL_CANDLE_TTL_SECONDS = int(os.getenv("ANGEL_CANDLE_TTL_SECONDS", "90"))
MARKET_BREADTH_TTL_SECONDS = int(os.getenv("MARKET_BREADTH_TTL_SECONDS", "30"))

# --- Claude AI analyst (Anthropic) ---
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
MARKET_AI_MODEL = os.getenv("MARKET_AI_MODEL", "claude-opus-4-8")
MARKET_AI_TTL_SECONDS = int(os.getenv("MARKET_AI_TTL_SECONDS", "120"))

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
