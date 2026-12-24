"""Fill-logic tests: the realism rules, one assertion each."""

from __future__ import annotations

from decimal import Decimal

import pytest

from apps.brokerage import matcher
from apps.brokerage.matcher import FillDecision, MatchableOrder
from apps.common.types import OrderType, Quote, Side

ETF_SLIP = Decimal("2")
STOCK_SLIP = Decimal("5")


def quote(bid="100.00", ask="100.04", last="100.02") -> Quote:
    return Quote("SPY", Decimal(bid), Decimal(ask), Decimal(last))


def order(**kwargs) -> MatchableOrder:
    defaults = {
        "symbol": "SPY",
        "side": Side.BUY,
        "qty": 10,
        "order_type": OrderType.MARKET,
        "is_etf": True,
    }
    return MatchableOrder(**{**defaults, **kwargs})


def decide(order_obj: MatchableOrder, quote_obj: Quote, **kwargs) -> FillDecision:
    return matcher.decide(
        order_obj,
        quote_obj,
        market_open=kwargs.pop("market_open", True),
        etf_bps=ETF_SLIP,
        stock_bps=STOCK_SLIP,
        **kwargs,
    )


class TestMarketOrders:
    def test_buy_pays_the_ask_plus_slippage(self):
        decision = decide(order(), quote())
        assert decision.fill
        # 100.04 + 2bps = 100.04 + 0.020008 → 100.0600
        assert decision.price == Decimal("100.0600")

    def test_sell_receives_the_bid_minus_slippage(self):
        decision = decide(order(side=Side.SELL), quote())
        assert decision.price == Decimal("99.9800")

    def test_single_stock_slippage_is_higher_than_etf(self):
        etf = decide(order(is_etf=True), quote())
        stock = decide(order(is_etf=False), quote())
        assert stock.price > etf.price

    def test_nothing_fills_when_the_market_is_closed(self):
        decision = decide(order(), quote(), market_open=False)
        assert not decision.fill
        assert "closed" in decision.reason.lower()

    def test_no_fill_without_a_two_sided_quote(self):
        decision = decide(order(), Quote("SPY", Decimal("0"), Decimal("0"), Decimal("100")))
        assert not decision.fill

    def test_crossed_book_is_refused(self):
        decision = decide(order(), Quote("SPY", Decimal("101"), Decimal("100"), Decimal("100")))
        assert not decision.fill
        assert "crossed" in decision.reason.lower()


class TestLimitOrders:
    def test_buy_limit_below_the_ask_does_not_fill(self):
        decision = decide(order(order_type=OrderType.LIMIT, limit_price=Decimal("99.00")), quote())
        assert not decision.fill
        assert "99.00" in decision.reason

    def test_buy_limit_fills_at_the_ask_when_marketable(self):
        decision = decide(order(order_type=OrderType.LIMIT, limit_price=Decimal("101.00")), quote())
        assert decision.fill
        assert decision.price == Decimal("100.0600")

    def test_slippage_never_pushes_a_buy_past_its_limit(self):
        limit = Decimal("100.04")
        decision = decide(order(order_type=OrderType.LIMIT, limit_price=limit), quote())
        assert decision.fill
        assert decision.price <= limit

    def test_sell_limit_above_the_bid_does_not_fill(self):
        decision = decide(
            order(side=Side.SELL, order_type=OrderType.LIMIT, limit_price=Decimal("105")),
            quote(),
        )
        assert not decision.fill

    def test_slippage_never_pushes_a_sell_below_its_limit(self):
        limit = Decimal("100.00")
        decision = decide(
            order(side=Side.SELL, order_type=OrderType.LIMIT, limit_price=limit), quote()
        )
        assert decision.fill
        assert decision.price >= limit


class TestStopOrders:
    def test_sell_stop_waits_until_the_last_trade_crosses(self):
        stop = order(side=Side.SELL, order_type=OrderType.STOP, stop_price=Decimal("95"))
        assert not decide(stop, quote()).fill
        crossed = Quote("SPY", Decimal("94.90"), Decimal("94.94"), Decimal("94.92"))
        decision = decide(stop, crossed)
        assert decision.fill
        assert decision.triggers_stop

    def test_buy_stop_triggers_upward(self):
        stop = order(order_type=OrderType.STOP, stop_price=Decimal("105"))
        assert not decide(stop, quote()).fill
        crossed = Quote("SPY", Decimal("105.00"), Decimal("105.04"), Decimal("105.02"))
        assert decide(stop, crossed).fill

    def test_a_triggered_stop_stays_triggered(self):
        stop = order(
            side=Side.SELL,
            order_type=OrderType.STOP,
            stop_price=Decimal("95"),
            stop_triggered=True,
        )
        # Price recovered above the stop, but the stop already became a market order.
        decision = decide(stop, quote())
        assert decision.fill
        assert not decision.triggers_stop

    def test_stop_limit_needs_both_the_trigger_and_the_limit(self):
        stop_limit = order(
            order_type=OrderType.STOP_LIMIT,
            stop_price=Decimal("100.00"),
            limit_price=Decimal("100.01"),
        )
        decision = decide(stop_limit, quote())
        assert not decision.fill  # triggered, but the ask is above the limit
        assert "Stop triggered" in decision.reason


class TestSanityCheck:
    @pytest.mark.parametrize(
        ("limit", "expected"),
        [("100.00", True), ("104.90", True), ("106.00", False), ("50.00", False)],
    )
    def test_limit_within_tolerance(self, limit, expected):
        assert (
            matcher.limit_price_is_sane(
                limit_price=Decimal(limit), last=Decimal("100.00"), tolerance_pct=Decimal("5")
            )
            is expected
        )

    def test_zero_last_price_is_never_sane(self):
        assert not matcher.limit_price_is_sane(
            limit_price=Decimal("10"), last=Decimal("0"), tolerance_pct=Decimal("5")
        )
