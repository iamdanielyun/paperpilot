"""The two invariants that must never break.

    account.cash == sum(ledger.amount)
    position.qty == sum(open lots' qty_remaining)

Checked after every kind of operation, including a randomised sequence of
buys and sells via Hypothesis. A violation here means money was invented or
destroyed.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.brokerage import execution
from apps.brokerage.models import Lot, Order, Position
from apps.common.types import OrderType, ProposedOrder, Side

from .conftest import make_quote

pytestmark = pytest.mark.django_db


def assert_invariants(account) -> None:
    account.refresh_from_db()
    assert account.cash == account.ledger_cash(), "cash and ledger disagree"
    for position in Position.objects.filter(account=account):
        open_qty = sum(lot.qty_remaining for lot in Lot.objects.filter(position=position))
        assert position.qty == open_qty, f"{position.ticker.symbol}: qty vs lots"
        assert position.qty >= 0, "a position went short"


def buy(account, symbol, qty, price="500.00", reason=None):
    return execution.place_order(
        account=account,
        proposed=ProposedOrder(
            symbol=symbol,
            side=Side.BUY,
            qty=qty,
            order_type=OrderType.MARKET,
            reason=reason or f"Buying {qty} {symbol} to test the ledger invariants.",
        ),
        source="manual",
        quotes={symbol: make_quote(symbol, Decimal(price))},
        market_open=True,
    )


def sell(account, symbol, qty, price="500.00"):
    return execution.place_order(
        account=account,
        proposed=ProposedOrder(
            symbol=symbol,
            side=Side.SELL,
            qty=qty,
            order_type=OrderType.MARKET,
            reason=f"Selling {qty} {symbol} to test the ledger invariants.",
        ),
        source="manual",
        quotes={symbol: make_quote(symbol, Decimal(price))},
        market_open=True,
    )


class TestCashLedger:
    def test_opening_deposit_matches(self, account):
        assert account.cash == Decimal("100000.0000")
        assert_invariants(account)

    def test_buy_moves_cash_by_exactly_the_notional(self, account):
        before = account.cash
        result = buy(account, "SPY", 10)
        assert result.approved and result.fill is not None
        account.refresh_from_db()
        assert before - account.cash == result.fill.notional
        assert_invariants(account)

    def test_round_trip_leaves_cash_down_by_the_spread(self, account):
        buy(account, "SPY", 10)
        account.refresh_from_db()
        sell(account, "SPY", 10)
        account.refresh_from_db()
        # Lost the spread plus slippage both ways — never more than 1%.
        assert account.cash < Decimal("100000")
        assert account.cash > Decimal("99900")
        assert_invariants(account)

    def test_rejected_order_moves_no_cash(self, account):
        before = account.cash
        result = buy(account, "SPY", 10, reason="too short")
        assert not result.approved
        account.refresh_from_db()
        assert account.cash == before
        assert Order.objects.filter(status="rejected").count() == 1
        assert_invariants(account)


class TestFifoLots:
    def test_realised_pnl_uses_fifo_not_average(self, account):
        buy(account, "SPY", 10, price="100.00")
        buy(account, "SPY", 10, price="200.00")
        account.refresh_from_db()
        position = Position.objects.get(account=account, ticker__symbol="SPY")
        assert position.qty == 20
        assert position.avg_cost == pytest.approx(Decimal("150.01"), abs=Decimal("0.1"))

        sell(account, "SPY", 10, price="300.00")
        position.refresh_from_db()
        # FIFO sells the 100.00 lot: ~200 a share, not ~150 as average cost implies.
        assert position.realized_pnl > Decimal("1990")
        assert position.realized_pnl < Decimal("2010")
        assert_invariants(account)

    def test_lots_are_consumed_oldest_first(self, account):
        buy(account, "SPY", 5, price="100.00")
        buy(account, "SPY", 5, price="110.00")
        sell(account, "SPY", 5, price="120.00")
        position = Position.objects.get(account=account, ticker__symbol="SPY")
        lots = list(position.lots.order_by("opened_at", "id"))
        assert lots[0].qty_remaining == 0
        assert lots[1].qty_remaining == 5
        assert_invariants(account)

    def test_closing_a_position_zeroes_the_average(self, account):
        buy(account, "SPY", 4, price="100.00")
        sell(account, "SPY", 4, price="100.00")
        position = Position.objects.get(account=account, ticker__symbol="SPY")
        assert position.qty == 0
        assert position.avg_cost == Decimal("0")
        assert_invariants(account)


class TestNoShorting:
    def test_selling_more_than_held_is_rejected(self, account):
        buy(account, "SPY", 2)
        result = sell(account, "SPY", 5)
        assert not result.approved
        assert any(r.rule == "no_shorting" for r in result.results if not r.passed)
        assert_invariants(account)

    def test_selling_with_no_position_is_rejected(self, account):
        result = sell(account, "QQQ", 1, price="420.00")
        assert not result.approved
        assert_invariants(account)


@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    operations=st.lists(
        st.tuples(
            st.sampled_from(["buy", "sell"]),
            st.integers(min_value=1, max_value=8),
        ),
        min_size=1,
        max_size=12,
    )
)
@pytest.mark.django_db(transaction=False)
def test_random_order_sequences_preserve_the_invariants(account, operations):
    """Whatever sequence of trades runs, the books still balance.

    Rejections are expected and fine — the point is that an attempted
    overdraw or oversell never corrupts the ledger.
    """
    for side, qty in operations:
        if side == "buy":
            buy(account, "SPY", qty, price="500.00")
        else:
            sell(account, "SPY", qty, price="500.00")
        assert_invariants(account)
