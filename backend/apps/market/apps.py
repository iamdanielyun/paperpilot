from __future__ import annotations

from django.apps import AppConfig


class MarketConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.market"
    verbose_name = "Market data"

    def ready(self) -> None:
        """Refuse to boot if the configuration points at live trading."""
        from apps.market.alpaca import assert_paper_only

        assert_paper_only()
