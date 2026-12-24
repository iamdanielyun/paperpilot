from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import serializers

from apps.accounts.models import RiskProfile
from apps.accounts.serializers import RiskProfileSerializer
from apps.brokerage.models import (
    Account,
    Fill,
    LedgerEntry,
    Order,
    PortfolioSnapshot,
    Position,
)
from apps.common.money import ZERO, money, pct


class FillSerializer(serializers.ModelSerializer):
    notional = serializers.DecimalField(max_digits=18, decimal_places=4, read_only=True)

    class Meta:
        model = Fill
        fields = (
            "id",
            "qty",
            "price",
            "bid",
            "ask",
            "slippage_bps",
            "notional",
            "alpaca_price",
            "alpaca_gap_bps",
            "created_at",
        )


class OrderSerializer(serializers.ModelSerializer):
    symbol = serializers.CharField(source="ticker.symbol", read_only=True)
    fill = FillSerializer(read_only=True)

    class Meta:
        model = Order
        fields = (
            "id",
            "symbol",
            "side",
            "qty",
            "order_type",
            "limit_price",
            "stop_price",
            "time_in_force",
            "status",
            "source",
            "agent_run",
            "reason",
            "rejection_reason",
            "created_at",
            "fill",
        )


class PositionSerializer(serializers.ModelSerializer):
    symbol = serializers.CharField(source="ticker.symbol", read_only=True)
    name = serializers.CharField(source="ticker.name", read_only=True)
    sector = serializers.CharField(source="ticker.sector", read_only=True)
    last = serializers.SerializerMethodField()
    market_value = serializers.SerializerMethodField()
    weight_pct = serializers.SerializerMethodField()
    unrealized_pnl = serializers.SerializerMethodField()

    class Meta:
        model = Position
        fields = (
            "symbol",
            "name",
            "sector",
            "qty",
            "avg_cost",
            "realized_pnl",
            "last",
            "market_value",
            "weight_pct",
            "unrealized_pnl",
        )

    def _price(self, obj: Position) -> Decimal:
        prices: dict[str, Decimal] = self.context.get("prices") or {}
        return prices.get(obj.ticker.symbol, obj.avg_cost)

    def get_last(self, obj: Position) -> str:
        return str(self._price(obj))

    def get_market_value(self, obj: Position) -> str:
        return str(obj.market_value(self._price(obj)))

    def get_weight_pct(self, obj: Position) -> str:
        equity: Decimal = self.context.get("equity") or ZERO
        return str(pct(obj.market_value(self._price(obj)), equity))

    def get_unrealized_pnl(self, obj: Position) -> str:
        return str(obj.unrealized_pnl(self._price(obj)))


class AccountSerializer(serializers.ModelSerializer):
    risk_profile = RiskProfileSerializer(read_only=True)
    positions = serializers.SerializerMethodField()
    equity = serializers.SerializerMethodField()
    unrealized_pnl = serializers.SerializerMethodField()
    realized_pnl = serializers.SerializerMethodField()
    total_return_pct = serializers.SerializerMethodField()
    drawdown_pct = serializers.SerializerMethodField()
    open_orders = serializers.SerializerMethodField()

    class Meta:
        model = Account
        fields = (
            "id",
            "name",
            "model",
            "prompt_version",
            "status",
            "halt_reason",
            "agent_enabled",
            "is_demo",
            "starting_cash",
            "cash",
            "peak_equity",
            "equity",
            "unrealized_pnl",
            "realized_pnl",
            "total_return_pct",
            "drawdown_pct",
            "positions",
            "open_orders",
            "risk_profile",
            "created_at",
        )

    @property
    def prices(self) -> dict[str, Decimal]:
        return self.context.get("prices") or {}

    def get_positions(self, obj: Account) -> Any:
        return PositionSerializer(
            obj.open_positions(),
            many=True,
            context={"prices": self.prices, "equity": obj.equity(self.prices)},
        ).data

    def get_equity(self, obj: Account) -> str:
        return str(obj.equity(self.prices))

    def get_unrealized_pnl(self, obj: Account) -> str:
        total = sum(
            (
                position.unrealized_pnl(self.prices.get(position.ticker.symbol, position.avg_cost))
                for position in obj.open_positions()
            ),
            ZERO,
        )
        return str(money(total))

    def get_realized_pnl(self, obj: Account) -> str:
        from apps.brokerage.execution import realized_pnl

        return str(realized_pnl(obj))

    def get_total_return_pct(self, obj: Account) -> str:
        if obj.starting_cash <= ZERO:
            return "0.00"
        return str(pct(obj.equity(self.prices) - obj.starting_cash, obj.starting_cash))

    def get_drawdown_pct(self, obj: Account) -> str:
        from apps.guardrails.engine import account_state

        return str(account_state(obj).drawdown_pct(self.prices))

    def get_open_orders(self, obj: Account) -> Any:
        return OrderSerializer(
            obj.orders.filter(status__in=Order.OPEN_STATUSES).select_related("ticker"),
            many=True,
        ).data


class AccountCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    risk_profile_id = serializers.IntegerField()
    model = serializers.CharField(max_length=64)
    prompt_version = serializers.CharField(max_length=32, default="trader_v1")
    starting_cash = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=Decimal("1000"), default=Decimal("100000")
    )

    def validate_risk_profile_id(self, value: int) -> int:
        user = self.context["request"].user
        if not RiskProfile.objects.filter(id=value, user=user).exists():
            raise serializers.ValidationError("No such risk profile for this user.")
        return value

    def validate_model(self, value: str) -> str:
        from apps.agent.pricing import is_priced

        if not is_priced(value):
            raise serializers.ValidationError(
                "Unknown model. Add it to apps/agent/pricing.py so runs are costed."
            )
        return value


class OrderCreateSerializer(serializers.Serializer):
    """A manual order ticket. Faces exactly the same guardrails as the agent."""

    symbol = serializers.CharField(max_length=12)
    side = serializers.ChoiceField(choices=["buy", "sell"])
    qty = serializers.IntegerField(min_value=1, max_value=100000)
    order_type = serializers.ChoiceField(
        choices=["market", "limit", "stop", "stop_limit"], default="market"
    )
    limit_price = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True, min_value=Decimal("0.01")
    )
    stop_price = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True, min_value=Decimal("0.01")
    )
    time_in_force = serializers.ChoiceField(choices=["day", "gtc"], default="day")
    reason = serializers.CharField(
        max_length=2000,
        default="Manual order placed from the dashboard by the account owner.",
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        order_type = attrs["order_type"]
        if order_type in ("limit", "stop_limit") and attrs.get("limit_price") is None:
            raise serializers.ValidationError(f"A {order_type} order needs a limit price.")
        if order_type in ("stop", "stop_limit") and attrs.get("stop_price") is None:
            raise serializers.ValidationError(f"A {order_type} order needs a stop price.")
        attrs["symbol"] = attrs["symbol"].upper().strip()
        return attrs


class PortfolioSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model = PortfolioSnapshot
        fields = ("date", "equity", "cash", "positions", "spy_close")


class LedgerEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = LedgerEntry
        fields = ("id", "kind", "amount", "memo", "order", "created_at")
