"""Settings shared by every environment.

Environment-specific modules (dev, prod, test) import * from here and override.
Nothing secret lives in this file; everything sensitive comes from the
environment, and `config.settings.prod` fails loudly if it is missing.
"""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
REPO_ROOT = BASE_DIR.parent

load_dotenv(REPO_ROOT / ".env")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    raw = os.environ.get(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def env_decimal(name: str, default: str) -> Decimal:
    return Decimal(os.environ.get(name) or default)


SECRET_KEY = env("DJANGO_SECRET_KEY", "insecure-dev-key-override-in-prod")
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")

INSTALLED_APPS = [
    "daphne",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third party
    "rest_framework",
    "rest_framework.authtoken",
    "corsheaders",
    "drf_spectacular",
    "channels",
    # Local
    "apps.accounts",
    "apps.market",
    "apps.brokerage",
    "apps.guardrails",
    "apps.agent",
    "apps.evals",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# DRF
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework.authentication.SessionAuthentication",
        "rest_framework.authentication.TokenAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": ("rest_framework.throttling.ScopedRateThrottle",),
    "DEFAULT_THROTTLE_RATES": {
        # Manual agent-run triggers are the expensive endpoint; see plan §Security.
        "agent_run_trigger": "10/day",
        "orders": "120/hour",
    },
    "DEFAULT_RENDERER_CLASSES": ("rest_framework.renderers.JSONRenderer",),
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "PaperPilot API",
    "DESCRIPTION": "Paper-trading simulator driven by a guardrailed LLM agent.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SCHEMA_PATH_PREFIX": "/api/v1",
    "COMPONENT_SPLIT_REQUEST": True,
}

# ---------------------------------------------------------------------------
# CORS / CSRF — the SPA is served from GitHub Pages, a different origin.
# ---------------------------------------------------------------------------
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:5173")
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = list(CORS_ALLOWED_ORIGINS)

# ---------------------------------------------------------------------------
# Celery
# ---------------------------------------------------------------------------
REDIS_URL = env("REDIS_URL", "redis://localhost:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = False  # never re-run a trade on worker loss
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TIMEZONE = "UTC"

# ---------------------------------------------------------------------------
# Channels
# ---------------------------------------------------------------------------
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [REDIS_URL]},
    }
}

# ---------------------------------------------------------------------------
# Market data (Alpaca)
# ---------------------------------------------------------------------------
ALPACA_API_KEY_ID = env("ALPACA_API_KEY_ID")
ALPACA_API_SECRET_KEY = env("ALPACA_API_SECRET_KEY")
ALPACA_DATA_FEED = env("ALPACA_DATA_FEED", "iex")
ALPACA_TRADING_BASE_URL = env("ALPACA_TRADING_BASE_URL", "https://paper-api.alpaca.markets")
ALPACA_DATA_BASE_URL = env("ALPACA_DATA_BASE_URL", "https://data.alpaca.markets")
ALPACA_STREAM_URL = env("ALPACA_STREAM_URL", "wss://stream.data.alpaca.markets/v2/iex")
# Free Basic plan: one connection, 30 symbols. See apps/market/stream.py.
ALPACA_STREAM_SYMBOL_LIMIT = int(env("ALPACA_STREAM_SYMBOL_LIMIT", "30"))
ALPACA_MIRROR_ORDERS = env_bool("ALPACA_MIRROR_ORDERS", False)

# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------
SLIPPAGE_BPS_ETF = env_decimal("SLIPPAGE_BPS_ETF", "2")
SLIPPAGE_BPS_STOCK = env_decimal("SLIPPAGE_BPS_STOCK", "5")
LIMIT_PRICE_SANITY_PCT = env_decimal("LIMIT_PRICE_SANITY_PCT", "5")

# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------
OPENAI_API_KEY = env("OPENAI_API_KEY")
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY")
AGENT_MAX_TOOL_CALLS = int(env("AGENT_MAX_TOOL_CALLS", "12"))
AGENT_TIMEOUT_SECONDS = int(env("AGENT_TIMEOUT_SECONDS", "90"))
AGENT_DAILY_SPEND_LIMIT_USD = env_decimal("AGENT_DAILY_SPEND_LIMIT_USD", "2.00")
AGENT_SNAPSHOT_DIR = Path(env("AGENT_SNAPSHOT_DIR", str(BASE_DIR / ".snapshots")))

LANGFUSE_PUBLIC_KEY = env("LANGFUSE_PUBLIC_KEY")
LANGFUSE_SECRET_KEY = env("LANGFUSE_SECRET_KEY")
LANGFUSE_HOST = env("LANGFUSE_HOST", "https://cloud.langfuse.com")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
    },
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {
        "django.db.backends": {"level": "WARNING", "handlers": ["console"], "propagate": False},
    },
}
