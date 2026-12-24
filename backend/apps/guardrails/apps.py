from __future__ import annotations

from django.apps import AppConfig


class GuardrailsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.guardrails"
    verbose_name = "Risk guardrails"
