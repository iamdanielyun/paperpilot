"""Placing orders and applying fills.

This is the only module allowed to move money. Everything it does to an
account happens inside one ``transaction.atomic`` block that updates, in
lockstep:

    Order.status → Fill → Lot(s) → Position → LedgerEntry → Account.cash

If any part fails, none of it happened. The invariants the tests assert
afterwards are:

    account.cash == sum(ledger.amount)
    position.qty == sum(open lots' qty_remaining)

Guardrails run *before* an order is created, and the rejection is persisted
as a rejected ``Order`` plus its ``GuardrailEvent`` rows, so the decision log
can show what the agent wanted as well as what it got.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.brokerage import matcher
from apps.brokerage.models import (
    Account,
    AccountStatus,
    Fill,
    LedgerEntry,
    LedgerKind,
    Lot,
    Order,
    PortfolioSnapshot,
    Position,
)
from apps.common.money import ZERO, bps_between, money
from apps.common.types import (
    OrderStatus,
    OrderType,
    ProposedOrder,
    Quote,
    Side,
    TimeInForce,
)
from apps.guardrails import engine
from apps.guardrails.checks import CheckResult, rejection_message
from apps.market.models import Ticker

logger = logging.getLogger(__name__)

OPEN_ORDER_SYMBOLS_KEY = "paperpilot:open_order_symbols"


class ExecutionError(RuntimeError):
    """The order cannot be processed at all (bad symbol, bad state)."""


@dataclass(frozen=True, slots=True)
class PlacementResult:
    """What happened to a proposal: accepted (maybe filled) or rejected."""

    order: Order | None
    approved: bool
    results: list[CheckResult]
    fill: Fill | None = None

    @property
    def message(self) -> str:
        """The text handed back to the agent as a tool result."""
        if self.approved and self.order is not None:
            detail = (
                f" Filled {self.fill.qty} at {self.fill.price}."
                if self.fill
                else " Working; it will fill when the market reaches it."
            )
            return f"Order {self.order.id} accepted.{detail}"
        return rejection_message(self.results)


# ---------------------------------------------------------------------------
# Placing
# ---------------------------------------------------------------------------
def place_order(
    *,
    account: Account,
    proposed: ProposedOrder,
    source: str,
    quotes: dict[str, Quote],
    meta: dict | None = None,
    universe: frozenset[str] | None = None,
    agent_run=None,
    trades_this_run: int = 0,
    attempt: int = 1,
    market_open: bool = True,
    client_key: str | None = None,
) -> PlacementResult:
    """Risk-check *proposed* and, if it passes, create the order.

    Market orders are matched immediately against the quote in hand, which
    is how a real market order behaves; limit and stop orders are left
    working for the matcher to pick up on a later tick.
    """
    if universe is None:
        universe = frozenset(Ticker.objects.active().symbols())
    if meta is None:
        meta = {
            row.symbol: row.to_meta() for row in Ticker.objects.filter(symbol__in=[proposed.symbol])
        }

    ctx = engine.build_context(
        account=account,
        proposed=proposed,
        quotes=quotes,
        meta=meta,
        universe=universe,
        trades_this_run=trades_this_run,
    )
    approved, results = engine.evaluate(ctx)

    if not approved:
        order = _create_order(
            account=account,
            proposed=proposed,
            source=source,
            agent_run=agent_run,
            status=OrderStatus.REJECTED,
            client_key=client_key,
            rejection_reason=_first_failure(results),
        )
        engine.record(
            account=account,
            proposed=proposed,
            results=results,
            agent_run=agent_run,
            order=order,
            attempt=attempt,
        )
        logger.info("Order rejected for account %s: %s", account.id, order.rejection_reason)
        return PlacementResult(order=order, approved=False, results=results)

    order = _create_order(
        account=account,
        proposed=proposed,
        source=source,
        agent_run=agent_run,
        status=OrderStatus.ACCEPTED,
        client_key=client_key,
    )
    engine.record(
        account=account,
        proposed=proposed,
        results=results,
        agent_run=agent_run,
        order=order,
        attempt=attempt,
    )

    fill = None
    quote = quotes.get(proposed.symbol)
    if quote is not None:
        fill = try_fill(order, quote, market_open=market_open)
    if fill is None:
        _watch_symbol(order.ticker.symbol)
    return PlacementResult(order=order, approved=True, results=results, fill=fill)


def _first_failure(results: list[CheckResult]) -> str:
    for result in results:
        if not result.passed:
            return f"[{result.rule}] {result.message}"[:200]
    return ""


def _create_order(
    *,
    account: Account,
    proposed: ProposedOrder,
    source: str,
    agent_run,
    status: OrderStatus,
    client_key: str | None,
    rejection_reason: str = "",
) -> Order:
    ticker = Ticker.objects.filter(symbol=proposed.symbol).first()
    if ticker is None:
        # Unknown symbols are rejected by the guardrails before this point;
        # reaching here means the universe and the Ticker table disagree.
        raise ExecutionError(f"{proposed.symbol} is not a known ticker")
    return Order.objects.create(
        account=account,
        ticker=ticker,
        side=proposed.side.value,
        qty=proposed.qty,
        order_type=proposed.order_type.value,
        limit_price=proposed.limit_price,
        stop_price=proposed.stop_price,
        time_in_force=proposed.time_in_force.value,
        status=status.value,
        source=source,
        agent_run=agent_run,
        reason=proposed.reason,
        rejection_reason=rejection_reason,
        client_key=client_key or f"{source}-{uuid.uuid4()}",
    )


# ---------------------------------------------------------------------------
# Filling
# ---------------------------------------------------------------------------
def to_matchable(order: Order) -> matcher.MatchableOrder:
    return matcher.MatchableOrder(
        symbol=order.ticker.symbol,
        side=Side(order.side),
        qty=order.qty,
        order_type=OrderType(order.order_type),
        limit_price=order.limit_price,
        stop_price=order.stop_price,
        time_in_force=TimeInForce(order.time_in_force),
        is_etf=order.is_etf,
        stop_triggered=order.stop_triggered_at is not None,
    )


def try_fill(order: Order, quote: Quote, *, market_open: bool, now=None) -> Fill | None:
    """Attempt to fill *order* against *quote*, atomically.

    Returns the ``Fill`` when it executes, ``None`` when the order stays
    working. Cash is re-checked here, not only at placement: between the
    agent proposing and the market reaching a limit, another fill may have
    spent the money, and a real broker would reject rather than overdraw.
    """
    now = now or timezone.now()
    with transaction.atomic():
        locked = (
            Order.objects.select_for_update().select_related("account", "ticker").get(pk=order.pk)
        )
        if not locked.is_open:
            return None

        decision = matcher.decide(
            to_matchable(locked),
            quote,
            market_open=market_open,
            etf_bps=settings.SLIPPAGE_BPS_ETF,
            stock_bps=settings.SLIPPAGE_BPS_STOCK,
        )
        if decision.triggers_stop and locked.stop_triggered_at is None:
            locked.stop_triggered_at = now
            locked.save(update_fields=["stop_triggered_at"])
        if not decision.fill or decision.price is None:
            return None

        account = locked.account
        notional = money(Decimal(locked.qty) * decision.price)

        if Side(locked.side) is Side.BUY and notional > account.cash:
            locked.status = OrderStatus.REJECTED.value
            locked.rejection_reason = (
                f"[insufficient_cash] Fill at {decision.price} needs {notional}; "
                f"cash is {money(account.cash)}."
            )[:200]
            locked.save(update_fields=["status", "rejection_reason"])
            logger.info("Order %s rejected at fill time: cash moved", locked.id)
            return None

        if Side(locked.side) is Side.SELL:
            position = (
                Position.objects.select_for_update()
                .filter(account=account, ticker=locked.ticker)
                .first()
            )
            held = position.qty if position else 0
            if locked.qty > held:
                locked.status = OrderStatus.REJECTED.value
                locked.rejection_reason = (
                    f"[no_shorting] Sell of {locked.qty} exceeds the {held} held at fill time."
                )[:200]
                locked.save(update_fields=["status", "rejection_reason"])
                return None

        fill = Fill.objects.create(
            order=locked,
            qty=locked.qty,
            price=decision.price,
            bid=quote.bid,
            ask=quote.ask,
            slippage_bps=decision.slippage_bps,
        )
        if Side(locked.side) is Side.BUY:
            _apply_buy(account, locked, fill, now=now)
        else:
            _apply_sell(account, locked, fill, now=now)

        locked.status = OrderStatus.FILLED.value
        locked.save(update_fields=["status"])

    _unwatch_if_idle(order.ticker.symbol)
    _broadcast_fill(order, fill)
    return fill


def _apply_buy(account: Account, order: Order, fill: Fill, *, now: dt.datetime) -> None:
    position, _ = Position.objects.select_for_update().get_or_create(
        account=account, ticker=order.ticker, defaults={"qty": 0, "avg_cost": ZERO}
    )
    Lot.objects.create(
        position=position,
        qty_remaining=fill.qty,
        qty_opened=fill.qty,
        cost=fill.price,
        opened_at=now,
        order=order,
    )
    total_cost = Decimal(position.qty) * position.avg_cost + fill.notional
    position.qty += fill.qty
    position.avg_cost = money(total_cost / Decimal(position.qty))
    position.save(update_fields=["qty", "avg_cost", "updated_at"])

    _post_cash(
        account,
        kind=LedgerKind.BUY,
        amount=-fill.notional,
        order=order,
        memo=f"Buy {fill.qty} {order.ticker.symbol} @ {fill.price}",
    )


def _apply_sell(account: Account, order: Order, fill: Fill, *, now: dt.datetime) -> None:
    position = Position.objects.select_for_update().get(account=account, ticker=order.ticker)
    remaining = fill.qty
    realized = ZERO
    # FIFO: oldest lots first. Average cost would give a plausible-looking
    # but wrong realised figure as soon as a position is built in tranches.
    for lot in (
        position.lots.select_for_update().filter(qty_remaining__gt=0).order_by("opened_at", "id")
    ):
        if remaining <= 0:
            break
        take = min(lot.qty_remaining, remaining)
        realized += (fill.price - lot.cost) * Decimal(take)
        lot.qty_remaining -= take
        lot.save(update_fields=["qty_remaining"])
        remaining -= take
    if remaining > 0:  # pragma: no cover - guarded above and by the DB constraint
        raise ExecutionError(
            f"Lot shortfall selling {fill.qty} {order.ticker.symbol}: {remaining} unmatched"
        )

    position.qty -= fill.qty
    position.realized_pnl = money(position.realized_pnl + realized)
    if position.qty == 0:
        position.avg_cost = ZERO
    position.save(update_fields=["qty", "avg_cost", "realized_pnl", "updated_at"])

    _post_cash(
        account,
        kind=LedgerKind.SELL,
        amount=fill.notional,
        order=order,
        memo=f"Sell {fill.qty} {order.ticker.symbol} @ {fill.price}",
    )


def _post_cash(
    account: Account, *, kind: LedgerKind, amount: Decimal, order: Order | None, memo: str
) -> LedgerEntry:
    """Write a ledger entry and move ``Account.cash`` by the same amount."""
    entry = LedgerEntry.objects.create(
        account=account, kind=kind.value, amount=money(amount), order=order, memo=memo[:160]
    )
    Account.objects.filter(pk=account.pk).update(cash=F("cash") + money(amount))
    account.refresh_from_db(fields=["cash"])
    return entry


def deposit(account: Account, amount: Decimal, *, memo: str = "Opening deposit") -> LedgerEntry:
    if Decimal(amount) <= ZERO:
        raise ExecutionError("A deposit must be positive")
    return _post_cash(
        account, kind=LedgerKind.DEPOSIT, amount=Decimal(amount), order=None, memo=memo
    )


# ---------------------------------------------------------------------------
# Order lifecycle
# ---------------------------------------------------------------------------
def cancel_order(order: Order) -> Order:
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if not locked.is_open:
            raise ExecutionError(f"Order {locked.id} is {locked.status} and cannot be canceled")
        locked.status = OrderStatus.CANCELED.value
        locked.save(update_fields=["status"])
    _unwatch_if_idle(order.ticker.symbol)
    return locked


def expire_day_orders(*, account: Account | None = None, now=None) -> int:
    """Cancel working DAY orders at the close. Returns how many expired."""
    now = now or timezone.now()
    queryset = Order.objects.filter(
        status__in=Order.OPEN_STATUSES, time_in_force=TimeInForce.DAY.value
    )
    if account is not None:
        queryset = queryset.filter(account=account)
    symbols = list(queryset.values_list("ticker__symbol", flat=True).distinct())
    expired = queryset.update(status=OrderStatus.EXPIRED.value, updated_at=now)
    for symbol in symbols:
        _unwatch_if_idle(symbol)
    return expired


def match_open_orders(symbol: str, quote: Quote, *, market_open: bool) -> list[Fill]:
    """Re-check every working order on *symbol* against a new quote."""
    orders = (
        Order.objects.filter(status__in=Order.OPEN_STATUSES, ticker__symbol=symbol.upper())
        .select_related("account", "ticker")
        .order_by("created_at")
    )
    fills: list[Fill] = []
    for order in orders:
        fill = try_fill(order, quote, market_open=market_open)
        if fill is not None:
            fills.append(fill)
    return fills


# ---------------------------------------------------------------------------
# Peak equity, snapshots and the circuit breaker
# ---------------------------------------------------------------------------
def refresh_peak_equity(account: Account, prices: dict[str, Decimal]) -> Decimal:
    equity = account.equity(prices)
    if equity > account.peak_equity:
        account.peak_equity = equity
        account.save(update_fields=["peak_equity"])
    return account.peak_equity


def enforce_circuit_breaker(account: Account, prices: dict[str, Decimal]) -> bool:
    """Halt the account when drawdown passes the profile's floor.

    Halting stops *buying*, not the app: sells and manual trading keep
    working, which is what a circuit breaker should do.
    """
    limits = account.risk_profile.limits
    state = engine.account_state(account)
    drawdown = state.drawdown_pct(prices)
    if drawdown > limits.drawdown_stop_pct and account.status != AccountStatus.HALTED:
        account.halt(
            f"Drawdown {drawdown}% exceeded the {limits.drawdown_stop_pct}% circuit breaker"
        )
        return True
    return False


def take_snapshot(
    account: Account,
    prices: dict[str, Decimal],
    *,
    on: dt.date | None = None,
    spy_close: Decimal | None = None,
) -> PortfolioSnapshot:
    """Write the end-of-day equity row the chart is drawn from."""
    on = on or timezone.now().date()
    positions = [
        {
            "symbol": position.ticker.symbol,
            "qty": position.qty,
            "avg_cost": str(position.avg_cost),
            "price": str(prices.get(position.ticker.symbol, position.avg_cost)),
            "market_value": str(
                position.market_value(prices.get(position.ticker.symbol, position.avg_cost))
            ),
        }
        for position in account.open_positions()
    ]
    snapshot, _ = PortfolioSnapshot.objects.update_or_create(
        account=account,
        date=on,
        defaults={
            "equity": account.equity(prices),
            "cash": account.cash,
            "positions": positions,
            "spy_close": spy_close,
        },
    )
    refresh_peak_equity(account, prices)
    return snapshot


def realized_pnl(account: Account) -> Decimal:
    total = account.positions.aggregate(total=Sum("realized_pnl"))["total"]
    return money(total or ZERO)


def record_alpaca_mirror(fill: Fill, alpaca_price: Decimal) -> Fill:
    """Store the realism-check comparison for one fill."""
    fill.alpaca_price = money(alpaca_price)
    fill.alpaca_gap_bps = bps_between(money(alpaca_price), fill.price)
    fill.save(update_fields=["alpaca_price", "alpaca_gap_bps"])
    return fill


# ---------------------------------------------------------------------------
# Redis bookkeeping so a tick costs no database query
# ---------------------------------------------------------------------------
def _redis():
    try:
        import redis

        return redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
    except Exception:  # pragma: no cover - Redis is optional in tests
        return None


def _watch_symbol(symbol: str) -> None:
    client = _redis()
    if client is None:
        return
    try:
        client.sadd(OPEN_ORDER_SYMBOLS_KEY, symbol.upper())
    except Exception:  # pragma: no cover
        logger.warning("Could not register %s for matching", symbol, exc_info=True)


def _unwatch_if_idle(symbol: str) -> None:
    if Order.objects.filter(status__in=Order.OPEN_STATUSES, ticker__symbol=symbol.upper()).exists():
        return
    client = _redis()
    if client is None:
        return
    try:
        client.srem(OPEN_ORDER_SYMBOLS_KEY, symbol.upper())
    except Exception:  # pragma: no cover
        logger.warning("Could not deregister %s", symbol, exc_info=True)


def _broadcast_fill(order: Order, fill: Fill | None) -> None:
    """Push the fill to the dashboard over Channels."""
    if fill is None:
        return
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer

        layer = get_channel_layer()
        if layer is None:
            return
        async_to_sync(layer.group_send)(
            f"account.{order.account_id}",
            {
                "type": "order.filled",
                "order_id": order.id,
                "symbol": order.ticker.symbol,
                "side": order.side,
                "qty": fill.qty,
                "price": str(fill.price),
            },
        )
    except Exception:  # pragma: no cover - the UI refreshing late is not fatal
        logger.debug("Could not broadcast fill for order %s", order.id, exc_info=True)
