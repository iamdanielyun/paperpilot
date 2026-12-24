from __future__ import annotations

from django.apps import AppConfig


class BrokerageConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.brokerage"
    verbose_name = "Brokerage and simulator"
