"""Test settings.

SQLite on purpose: the domain layer deliberately avoids Postgres-only
features (no JSONB operators, no ArrayField), so the suite runs with no
services. Production still runs Postgres 16 — see config/settings/prod.py.
"""

from __future__ import annotations

from .base import *  # noqa: F403

DEBUG = False
ALLOWED_HOSTS = ["*"]
SECRET_KEY = "test-key"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Tests must never reach the network. The Alpaca client raises if used.
ALPACA_API_KEY_ID = ""
ALPACA_API_SECRET_KEY = ""
OPENAI_API_KEY = ""
ANTHROPIC_API_KEY = ""
