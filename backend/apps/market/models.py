"""Market reference data: the tradable universe."""

from __future__ import annotations

from django.db import models

from apps.common.types import Instrument, SymbolMeta


class Sector(models.TextChoices):
    """GICS sectors, plus two buckets for broad-market funds."""

    TECHNOLOGY = "information_technology", "Information Technology"
    FINANCIALS = "financials", "Financials"
    HEALTH_CARE = "health_care", "Health Care"
    ENERGY = "energy", "Energy"
    INDUSTRIALS = "industrials", "Industrials"
    CONSUMER_DISCRETIONARY = "consumer_discretionary", "Consumer Discretionary"
    CONSUMER_STAPLES = "consumer_staples", "Consumer Staples"
    UTILITIES = "utilities", "Utilities"
    MATERIALS = "materials", "Materials"
    REAL_ESTATE = "real_estate", "Real Estate"
    COMMUNICATION_SERVICES = "communication_services", "Communication Services"
    BROAD_MARKET = "broad_market", "Broad Market"
    FIXED_INCOME = "fixed_income", "Fixed Income"


class TickerQuerySet(models.QuerySet["Ticker"]):
    def active(self) -> TickerQuerySet:
        return self.filter(active=True)

    def symbols(self) -> list[str]:
        return list(self.values_list("symbol", flat=True))


class Ticker(models.Model):
    """One tradable symbol.

    The universe is deliberately small (~30) because the free Alpaca plan
    streams at most 30 symbols on one connection. Anything outside this
    table is rejected by the guardrails, which is also the defence against
    an agent inventing a ticker.
    """

    symbol = models.CharField(max_length=12, unique=True)
    name = models.CharField(max_length=120)
    kind = models.CharField(
        max_length=8,
        choices=[(Instrument.ETF.value, "ETF"), (Instrument.STOCK.value, "Stock")],
    )
    sector = models.CharField(max_length=32, choices=Sector.choices)
    is_large_cap = models.BooleanField(
        default=False,
        help_text="Large caps are tradable under the etfs_and_large_caps policy.",
    )
    active = models.BooleanField(default=True)
    split_pending_on = models.DateField(
        null=True,
        blank=True,
        help_text="Set when a split is announced; the UI warns and the agent is told.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TickerQuerySet.as_manager()

    class Meta:
        ordering = ["symbol"]
        indexes = [models.Index(fields=["active", "sector"])]

    def __str__(self) -> str:
        return f"{self.symbol} ({self.get_sector_display()})"

    @property
    def instrument(self) -> Instrument:
        return Instrument(self.kind)

    def to_meta(self) -> SymbolMeta:
        return SymbolMeta(
            symbol=self.symbol,
            name=self.name,
            instrument=self.instrument,
            sector=self.sector,
            is_large_cap=self.is_large_cap,
        )
