"""The fill matcher: *should this order fill against this quote, and at what price?*

Deliberately pure. No Django, no database, no clock of its own — just
``(order parameters, quote, market state) -> FillDecision``. Every realism
rule in the plan lives here, which means every one of them is unit-testable
without a database:

* buys cross the spread and pay the **ask**, sells receive the **bid**;
* slippage is 2bps on ETFs and 5bps on single stocks, always against us;
* a limit order never fills worse than its limit, even after slippage;
* a stop becomes a market order once the **last trade** crosses it;
* nothing fills outside regular market hours.

What is deliberately *not* modelled, and why, is in ``docs/simulator.md``:
no partial fills (IEX volume is a slice of the tape, so sizing from it
would mislead), no commissions, no extended hours.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from apps.common.money import ZERO, bps, money
from apps.common.types import OrderType, Quote, Side, TimeInForce

DEFAULT_SLIPPAGE_BPS_ETF = Decimal("2")
DEFAULT_SLIPPAGE_BPS_STOCK = Decimal("5")


@dataclass(frozen=True, slots=True)
class MatchableOrder:
    """The parts of an order the matcher needs. Built from ``brokerage.Order``."""

    symbol: str
    side: Side
    qty: int
    order_type: OrderType
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    time_in_force: TimeInForce = TimeInForce.DAY
    is_etf: bool = False
    stop_triggered: bool = False


@dataclass(frozen=True, slots=True)
class FillDecision:
    """Whether to fill, at what price, and why.

    ``reason`` is always populated — a no-fill reason is what the order
    detail view shows ("limit 498.00 not reached; ask 500.10").
    """

    fill: bool
    price: Decimal | None = None
    slippage_bps: Decimal = ZERO
    reason: str = ""
    triggers_stop: bool = False

    @property
    def rejected(self) -> bool:
        return not self.fill


def slippage_for(
    *, is_etf: bool, etf_bps: Decimal | None = None, stock_bps: Decimal | None = None
) -> Decimal:
    if is_etf:
        return DEFAULT_SLIPPAGE_BPS_ETF if etf_bps is None else etf_bps
    return DEFAULT_SLIPPAGE_BPS_STOCK if stock_bps is None else stock_bps


def _base_price(side: Side, quote: Quote) -> Decimal:
    """Buys lift the ask, sells hit the bid."""
    return quote.ask if side is Side.BUY else quote.bid


def _apply_slippage(price: Decimal, side: Side, slippage_bps: Decimal) -> Decimal:
    """Slippage always costs us: higher for a buy, lower for a sell."""
    return bps(price, slippage_bps, direction=1 if side is Side.BUY else -1)


def decide(
    order: MatchableOrder,
    quote: Quote,
    *,
    market_open: bool,
    etf_bps: Decimal | None = None,
    stock_bps: Decimal | None = None,
) -> FillDecision:
    """Decide whether *order* fills against *quote*."""
    if not market_open:
        return FillDecision(
            fill=False,
            reason="Market closed; the order queues until the next open.",
        )
    if quote.bid <= ZERO or quote.ask <= ZERO:
        return FillDecision(fill=False, reason="No two-sided quote available.")
    if quote.ask < quote.bid:
        return FillDecision(fill=False, reason="Crossed book; waiting for a sane quote.")

    slip = slippage_for(is_etf=order.is_etf, etf_bps=etf_bps, stock_bps=stock_bps)

    match order.order_type:
        case OrderType.MARKET:
            price = _apply_slippage(_base_price(order.side, quote), order.side, slip)
            return FillDecision(
                fill=True,
                price=price,
                slippage_bps=slip,
                reason=(
                    f"Market {order.side.value} filled at the "
                    f"{'ask' if order.side is Side.BUY else 'bid'} "
                    f"{_base_price(order.side, quote)} plus {slip}bps."
                ),
            )

        case OrderType.LIMIT:
            return _decide_limit(order, quote, slip)

        case OrderType.STOP:
            triggered = order.stop_triggered or _stop_crossed(order, quote)
            if not triggered:
                return FillDecision(
                    fill=False,
                    reason=(f"Stop {order.stop_price} not reached; last trade {quote.last}."),
                )
            price = _apply_slippage(_base_price(order.side, quote), order.side, slip)
            return FillDecision(
                fill=True,
                price=price,
                slippage_bps=slip,
                triggers_stop=not order.stop_triggered,
                reason=(
                    f"Stop {order.stop_price} crossed by last trade {quote.last}; "
                    f"filled as a market order."
                ),
            )

        case OrderType.STOP_LIMIT:
            triggered = order.stop_triggered or _stop_crossed(order, quote)
            if not triggered:
                return FillDecision(
                    fill=False,
                    reason=f"Stop {order.stop_price} not reached; last trade {quote.last}.",
                )
            decision = _decide_limit(order, quote, slip)
            return FillDecision(
                fill=decision.fill,
                price=decision.price,
                slippage_bps=decision.slippage_bps,
                triggers_stop=not order.stop_triggered,
                reason=f"Stop triggered. {decision.reason}",
            )

    raise ValueError(f"Unsupported order type: {order.order_type}")  # pragma: no cover


def _stop_crossed(order: MatchableOrder, quote: Quote) -> bool:
    """A stop triggers on the **last trade**, not on the book."""
    if order.stop_price is None:
        raise ValueError("A stop order needs a stop price")
    if order.side is Side.BUY:
        return quote.last >= order.stop_price
    return quote.last <= order.stop_price


def _decide_limit(order: MatchableOrder, quote: Quote, slip: Decimal) -> FillDecision:
    if order.limit_price is None:
        raise ValueError("A limit order needs a limit price")
    limit = order.limit_price

    if order.side is Side.BUY:
        if quote.ask > limit:
            return FillDecision(fill=False, reason=f"Limit {limit} not reached; ask {quote.ask}.")
        # We take the market's price, not our limit — a marketable limit that
        # finds a better ask fills better. Slippage may not push us past the
        # limit: that is the whole point of a limit order.
        price = min(_apply_slippage(quote.ask, Side.BUY, slip), limit)
        return FillDecision(
            fill=True,
            price=money(price),
            slippage_bps=slip,
            reason=f"Buy limit {limit} marketable against ask {quote.ask}.",
        )

    if quote.bid < limit:
        return FillDecision(fill=False, reason=f"Limit {limit} not reached; bid {quote.bid}.")
    price = max(_apply_slippage(quote.bid, Side.SELL, slip), limit)
    return FillDecision(
        fill=True,
        price=money(price),
        slippage_bps=slip,
        reason=f"Sell limit {limit} marketable against bid {quote.bid}.",
    )


def limit_price_is_sane(*, limit_price: Decimal, last: Decimal, tolerance_pct: Decimal) -> bool:
    """Guard against fat fingers: a limit far from the last trade is a typo.

    Used by the guardrails rather than the matcher, but it belongs with the
    price logic.
    """
    if last <= ZERO:
        return False
    deviation = abs(Decimal(limit_price) - Decimal(last)) / Decimal(last) * Decimal("100")
    return deviation <= Decimal(tolerance_pct)
