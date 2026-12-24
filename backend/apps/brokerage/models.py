"""The brokerage: accounts, orders, fills, positions, lots and the cash ledger.

Design notes that matter later:

* Money is ``Decimal(18, 4)`` everywhere. Nothing is a float.
* Cash is both stored on ``Account.cash`` and derivable from
  ``LedgerEntry``. The two must always agree —
  ``tests/test_ledger_invariants.py`` asserts it after every operation.
* ``Position.qty`` must equal the sum of its open ``Lot.qty_remaining``.
  FIFO lots exist so realised P&L is correct rather than approximated from
  the average cost.
* Orders carry a ``client_key``; a Celery retry can therefore never place
  the same trade twice.
"""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Sum
from django.utils import timezone

from apps.common.money import MONEY, ZERO, money
from apps.common.types import (
    Instrument,
    OrderStatus,
    OrderType,
    PositionState,
    Side,
    TimeInForce,
)


class AccountStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    HALTED = "halted", "Halted"


class OrderSource(models.TextChoices):
    AGENT = "agent", "Agent"
    MANUAL = "manual", "Manual"


class LedgerKind(models.TextChoices):
    DEPOSIT = "deposit", "Deposit"
    BUY = "buy", "Buy"
    SELL = "sell", "Sell"
    DIVIDEND = "dividend", "Dividend"
    FEE = "fee", "Fee"


class Account(models.Model):
    """One paper-trading account: a profile, a model, and a pile of cash.

    Several accounts can run side by side with the same starting cash and
    different models — that is the forward test.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="accounts"
    )
    name = models.CharField(max_length=80)
    risk_profile = models.ForeignKey(
        "accounts.RiskProfile", on_delete=models.PROTECT, related_name="accounts"
    )
    model = models.CharField(max_length=64, help_text="LLM model id driving this account.")
    prompt_version = models.CharField(max_length=32, default="trader_v1")
    starting_cash = models.DecimalField(**MONEY, validators=[MinValueValidator(Decimal("0"))])
    cash = models.DecimalField(**MONEY)
    peak_equity = models.DecimalField(**MONEY)
    status = models.CharField(
        max_length=10, choices=AccountStatus.choices, default=AccountStatus.ACTIVE
    )
    halt_reason = models.CharField(max_length=200, blank=True)
    is_demo = models.BooleanField(default=False, help_text="Included in the static Pages export.")
    agent_enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "status"])]

    def __str__(self) -> str:
        return f"{self.name} [{self.model}]"

    # -- derived state ----------------------------------------------------
    def ledger_cash(self) -> Decimal:
        """Cash implied by the ledger. Must equal :attr:`cash`."""
        total = self.ledger_entries.aggregate(total=Sum("amount"))["total"]
        return money(total or ZERO)

    def open_positions(self) -> models.QuerySet[Position]:
        return self.positions.filter(qty__gt=0).select_related("ticker")

    def position_states(self) -> tuple[PositionState, ...]:
        return tuple(
            PositionState(symbol=p.ticker.symbol, qty=p.qty, avg_cost=p.avg_cost)
            for p in self.open_positions()
        )

    def equity(self, prices: dict[str, Decimal]) -> Decimal:
        total = Decimal(self.cash)
        for position in self.open_positions():
            price = prices.get(position.ticker.symbol, position.avg_cost)
            total += Decimal(position.qty) * Decimal(price)
        return money(total)

    def turnover_today(self, *, now=None) -> Decimal:
        """Gross notional filled today, used by the daily-turnover guardrail."""
        now = now or timezone.now()
        total = Fill.objects.filter(order__account=self, created_at__date=now.date()).aggregate(
            total=Sum(F("qty") * F("price"))
        )["total"]
        return money(total or ZERO)

    def halt(self, reason: str) -> None:
        self.status = AccountStatus.HALTED
        self.halt_reason = reason[:200]
        self.save(update_fields=["status", "halt_reason"])

    def resume(self) -> None:
        self.status = AccountStatus.ACTIVE
        self.halt_reason = ""
        self.save(update_fields=["status", "halt_reason"])


class Order(models.Model):
    """An order as the simulator sees it, from proposal to terminal state."""

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="orders")
    ticker = models.ForeignKey("market.Ticker", on_delete=models.PROTECT, related_name="orders")
    side = models.CharField(max_length=4, choices=[(s.value, s.name.title()) for s in Side])
    qty = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    order_type = models.CharField(
        max_length=12, choices=[(t.value, t.name.title()) for t in OrderType]
    )
    limit_price = models.DecimalField(**MONEY, null=True, blank=True)
    stop_price = models.DecimalField(**MONEY, null=True, blank=True)
    time_in_force = models.CharField(
        max_length=4, choices=[(t.value, t.name) for t in TimeInForce], default=TimeInForce.DAY
    )
    status = models.CharField(
        max_length=10,
        choices=[(s.value, s.name.title()) for s in OrderStatus],
        default=OrderStatus.NEW,
    )
    source = models.CharField(max_length=8, choices=OrderSource.choices)
    agent_run = models.ForeignKey(
        "agent.AgentRun", on_delete=models.SET_NULL, null=True, blank=True, related_name="orders"
    )
    reason = models.TextField(
        blank=True, help_text="The agent's justification, citing tool output."
    )
    rejection_reason = models.CharField(max_length=200, blank=True)
    stop_triggered_at = models.DateTimeField(null=True, blank=True)
    client_key = models.CharField(
        max_length=80,
        unique=True,
        help_text="Idempotency key; a retried task cannot place the same order twice.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    OPEN_STATUSES = (OrderStatus.NEW.value, OrderStatus.ACCEPTED.value)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["account", "status"]),
            models.Index(fields=["ticker", "status"]),
        ]

    def __str__(self) -> str:
        return f"{self.side} {self.qty} {self.ticker.symbol} ({self.order_type}) [{self.status}]"

    @property
    def is_open(self) -> bool:
        return self.status in self.OPEN_STATUSES

    @property
    def is_etf(self) -> bool:
        return self.ticker.instrument is Instrument.ETF

    @property
    def filled_qty(self) -> int:
        fill = getattr(self, "fill", None)
        return fill.qty if fill else 0


class Fill(models.Model):
    """An execution. One per order in the MVP — no partial fills."""

    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="fill")
    qty = models.PositiveIntegerField()
    price = models.DecimalField(**MONEY)
    bid = models.DecimalField(**MONEY)
    ask = models.DecimalField(**MONEY)
    slippage_bps = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0"))
    alpaca_price = models.DecimalField(
        **MONEY, null=True, blank=True, help_text="Mirror fill from Alpaca's paper broker."
    )
    alpaca_gap_bps = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Our fill versus Alpaca's, in basis points. The realism metric.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.qty} @ {self.price}"

    @property
    def notional(self) -> Decimal:
        return money(Decimal(self.qty) * self.price)


class Position(models.Model):
    """Current holding in one symbol, with its cumulative realised P&L."""

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="positions")
    ticker = models.ForeignKey("market.Ticker", on_delete=models.PROTECT, related_name="positions")
    qty = models.IntegerField(default=0, validators=[MinValueValidator(0)])
    avg_cost = models.DecimalField(**MONEY, default=Decimal("0"))
    realized_pnl = models.DecimalField(**MONEY, default=Decimal("0"))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["account", "ticker"], name="one_position_per_symbol"),
            models.CheckConstraint(condition=models.Q(qty__gte=0), name="no_short_positions"),
        ]
        ordering = ["ticker__symbol"]

    def __str__(self) -> str:
        return f"{self.qty} {self.ticker.symbol} @ {self.avg_cost}"

    def market_value(self, price: Decimal) -> Decimal:
        return money(Decimal(self.qty) * Decimal(price))

    def unrealized_pnl(self, price: Decimal) -> Decimal:
        return money(Decimal(self.qty) * (Decimal(price) - self.avg_cost))

    def to_state(self) -> PositionState:
        return PositionState(symbol=self.ticker.symbol, qty=self.qty, avg_cost=self.avg_cost)


class Lot(models.Model):
    """A FIFO tax lot. Realised P&L is computed against these, not the average."""

    position = models.ForeignKey(Position, on_delete=models.CASCADE, related_name="lots")
    qty_remaining = models.IntegerField(validators=[MinValueValidator(0)])
    qty_opened = models.PositiveIntegerField()
    cost = models.DecimalField(**MONEY, help_text="Per-share cost including slippage.")
    opened_at = models.DateTimeField()
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        ordering = ["opened_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(qty_remaining__gte=0), name="lot_not_negative"
            )
        ]

    def __str__(self) -> str:
        return f"{self.qty_remaining}/{self.qty_opened} @ {self.cost}"


class LedgerEntry(models.Model):
    """Every cash movement. ``Account.cash`` is the sum of these, always."""

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="ledger_entries")
    kind = models.CharField(max_length=10, choices=LedgerKind.choices)
    amount = models.DecimalField(**MONEY, help_text="Signed: negative for buys and fees.")
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True)
    memo = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["account", "created_at"])]

    def __str__(self) -> str:
        return f"{self.kind} {self.amount}"


class PortfolioSnapshot(models.Model):
    """End-of-day equity, for the chart and the performance metrics."""

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="snapshots")
    date = models.DateField()
    equity = models.DecimalField(**MONEY)
    cash = models.DecimalField(**MONEY)
    positions = models.JSONField(default=list)
    spy_close = models.DecimalField(**MONEY, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["account", "date"], name="one_snapshot_per_day")
        ]
        ordering = ["date"]

    def __str__(self) -> str:
        return f"{self.account_id} {self.date}: {self.equity}"
