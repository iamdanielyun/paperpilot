"""Local development settings: Postgres and Redis from docker compose."""

from __future__ import annotations

import dj_database_url

from .base import *  # noqa: F403
from .base import env, env_bool

DEBUG = env_bool("DJANGO_DEBUG", True)
ALLOWED_HOSTS = ["*"]

DATABASES = {
    "default": dj_database_url.parse(
        env("DATABASE_URL", "postgres://paperpilot:paperpilot@localhost:5432/paperpilot"),
        conn_max_age=600,
    )
}

INSTALLED_APPS += ["drf_spectacular_sidecar"] if env_bool("SPECTACULAR_SIDECAR") else []  # noqa: F405
