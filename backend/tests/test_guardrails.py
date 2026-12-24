"""Guardrail tests — one per rule, plus the ordering guarantees."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from apps.accounts.questionnaire import build_limits, score, tier_for
from apps.common.types import (
    AccountState,
    Instrument,
    InstrumentPolicy,
    OrderType,
    PositionState,
    ProfileLimits,
    ProposedOrder,
    Side,
    SymbolMeta,
    Tier,
)
from apps.guardrails.checks import CheckContext, Rule, check_order, failures

from .conftest import PRICES, make_quote

GOOD_REASON = "Buying because get_indicators shows RSI(14) of 28.4, well below 30."


def context(
    *,
    order: ProposedOrder,
    limits: ProfileLimits,
    state: AccountState,
    meta: dict[str, SymbolMeta],
    halted: bool = False,
) -> CheckContext:
    quotes = {symbol: make_quote(symbol, price) for symbol, price in PRICES.items()}
    prices = dict(PRICES)
    return CheckContext(
        order=order,
        limits=limits,
        account=state,
        quote=quotes.get(order.symbol),
        meta=meta.get(order.symbol),
        prices=prices,
        universe=frozenset(PRICES),
        account_halted=halted,
    )


def broken(ctx: CheckContext) -> set[str]:
    return {result.rule for result in failures(check_order(ctx))}


@pytest.fixture
def meta_map() -> dict[str, SymbolMeta]:
    return {
        "SPY": SymbolMeta("SPY", "S&P 500", Instrument.ETF, "broad_market"),
        "XLE": SymbolMeta("XLE", "Energy", Instrument.ETF, "energy"),
        "AAPL": SymbolMeta("AAPL", "Apple", Instrument.STOCK, "information_technology", True),
        "NVDA": SymbolMeta("NVDA", "NVIDIA", Instrument.STOCK, "information_technology", True),
        "BND": SymbolMeta("BND", "Bonds", Instrument.ETF, "fixed_income"),
    }


def buy(symbol: str, qty: int, **kwargs) -> ProposedOrder:
    return ProposedOrder(
        symbol=symbol, side=Side.BUY, qty=qty, reason=kwargs.pop("reason", GOOD_REASON), **kwargs
    )


class TestUniverseAndFilters:
    def test_unknown_ticker_is_rejected(self, moderate_limits, flat_state, meta_map):
        ctx = context(order=buy("TSLA", 1), limits=moderate_limits, state=flat_state, meta=meta_map)
        assert Rule.UNKNOWN_SYMBOL in broken(ctx)

    def test_excluded_sector_blocks_a_buy(self, moderate_limits, flat_state, meta_map):
        limits = replace(moderate_limits, excluded_sectors=("energy",))
        ctx = context(order=buy("XLE", 10), limits=limits, state=flat_state, meta=meta_map)
        assert Rule.SECTOR_EXCLUDED in broken(ctx)

    def test_excluded_sector_still_allows_selling_out(self, moderate_limits, meta_map):
        limits = replace(moderate_limits, excluded_sectors=("energy",))
        state = AccountState(
            cash=Decimal("1000"),
            positions=(PositionState("XLE", 20, Decimal("88")),),
            peak_equity=Decimal("100000"),
        )
        order = ProposedOrder("XLE", Side.SELL, 20, reason=GOOD_REASON)
        ctx = context(order=order, limits=limits, state=state, meta=meta_map)
        assert Rule.SECTOR_EXCLUDED not in broken(ctx)

    def test_included_sectors_exclude_everything_else(self, moderate_limits, flat_state, meta_map):
        limits = replace(moderate_limits, included_sectors=("information_technology",))
        ctx = context(order=buy("SPY", 10), limits=limits, state=flat_state, meta=meta_map)
        assert Rule.SECTOR_NOT_INCLUDED in broken(ctx)

    def test_etf_only_profile_refuses_single_stocks(self, moderate_limits, flat_state, meta_map):
        limits = replace(moderate_limits, instrument_policy=InstrumentPolicy.ETFS_ONLY)
        ctx = context(order=buy("AAPL", 10), limits=limits, state=flat_state, meta=meta_map)
        assert Rule.INSTRUMENT_NOT_ALLOWED in broken(ctx)

    def test_large_cap_allowed_under_the_middle_policy(self, moderate_limits, flat_state, meta_map):
        ctx = context(
            order=buy("AAPL", 10), limits=moderate_limits, state=flat_state, meta=meta_map
        )
        assert Rule.INSTRUMENT_NOT_ALLOWED not in broken(ctx)


class TestSizingRules:
    def test_position_weight_cap(self, moderate_limits, flat_state, meta_map):
        # 15% of 100k = 15k; 40 × 500 = 20k.
        ctx = context(order=buy("SPY", 40), limits=moderate_limits, state=flat_state, meta=meta_map)
        assert Rule.POSITION_WEIGHT in broken(ctx)

    def test_weight_cap_message_suggests_a_smaller_size(
        self, moderate_limits, flat_state, meta_map
    ):
        ctx = context(order=buy("SPY", 40), limits=moderate_limits, state=flat_state, meta=meta_map)
        message = next(
            r.message for r in failures(check_order(ctx)) if r.rule == Rule.POSITION_WEIGHT
        )
        assert "At most 30 more share(s)" in message

    def test_existing_holding_counts_towards_the_cap(self, moderate_limits, meta_map):
        state = AccountState(
            cash=Decimal("90000"),
            positions=(PositionState("SPY", 20, Decimal("500")),),
            peak_equity=Decimal("100000"),
        )
        ctx = context(order=buy("SPY", 15), limits=moderate_limits, state=state, meta=meta_map)
        assert Rule.POSITION_WEIGHT in broken(ctx)

    def test_cash_floor(self, moderate_limits, meta_map):
        state = AccountState(
            cash=Decimal("12000"),
            positions=(PositionState("BND", 1200, Decimal("72.50")),),
            peak_equity=Decimal("100000"),
        )
        ctx = context(order=buy("SPY", 10), limits=moderate_limits, state=state, meta=meta_map)
        assert Rule.MIN_CASH in broken(ctx)

    def test_insufficient_cash_is_its_own_rule(self, moderate_limits, meta_map):
        state = AccountState(cash=Decimal("100"), positions=(), peak_equity=Decimal("100000"))
        ctx = context(order=buy("SPY", 10), limits=moderate_limits, state=state, meta=meta_map)
        assert Rule.INSUFFICIENT_CASH in broken(ctx)

    def test_position_count_cap(self, moderate_limits, meta_map):
        limits = replace(moderate_limits, max_positions=1)
        state = AccountState(
            cash=Decimal("50000"),
            positions=(PositionState("BND", 10, Decimal("72.50")),),
            peak_equity=Decimal("100000"),
        )
        ctx = context(order=buy("SPY", 1), limits=limits, state=state, meta=meta_map)
        assert Rule.POSITION_COUNT in broken(ctx)

    def test_adding_to_a_holding_does_not_count_as_a_new_position(self, moderate_limits, meta_map):
        limits = replace(moderate_limits, max_positions=1)
        state = AccountState(
            cash=Decimal("50000"),
            positions=(PositionState("SPY", 10, Decimal("500")),),
            peak_equity=Decimal("100000"),
        )
        ctx = context(order=buy("SPY", 1), limits=limits, state=state, meta=meta_map)
        assert Rule.POSITION_COUNT not in broken(ctx)


class TestRunAndDayLimits:
    def test_trades_per_run(self, moderate_limits, meta_map):
        state = AccountState(
            cash=Decimal("100000"), positions=(), peak_equity=Decimal("100000"), trades_this_run=4
        )
        ctx = context(order=buy("SPY", 1), limits=moderate_limits, state=state, meta=meta_map)
        assert Rule.TRADES_PER_RUN in broken(ctx)

    def test_daily_turnover(self, moderate_limits, meta_map):
        state = AccountState(
            cash=Decimal("100000"),
            positions=(),
            peak_equity=Decimal("100000"),
            turnover_today=Decimal("24000"),
        )
        ctx = context(order=buy("SPY", 10), limits=moderate_limits, state=state, meta=meta_map)
        assert Rule.DAILY_TURNOVER in broken(ctx)


class TestCircuitBreaker:
    def test_buys_blocked_past_the_drawdown_floor(self, moderate_limits, meta_map):
        state = AccountState(
            cash=Decimal("84000"), positions=(), peak_equity=Decimal("100000")
        )  # 16% down on a 15% breaker
        ctx = context(order=buy("SPY", 1), limits=moderate_limits, state=state, meta=meta_map)
        assert Rule.DRAWDOWN_HALT in broken(ctx)

    def test_sells_still_allowed_past_the_floor(self, moderate_limits, meta_map):
        state = AccountState(
            cash=Decimal("8000"),
            positions=(PositionState("SPY", 152, Decimal("500")),),
            peak_equity=Decimal("100000"),
        )
        order = ProposedOrder("SPY", Side.SELL, 50, reason=GOOD_REASON)
        ctx = context(order=order, limits=moderate_limits, state=state, meta=meta_map)
        assert Rule.DRAWDOWN_HALT not in broken(ctx)

    def test_halted_account_refuses_buys_only(self, moderate_limits, flat_state, meta_map):
        ctx = context(
            order=buy("SPY", 1),
            limits=moderate_limits,
            state=flat_state,
            meta=meta_map,
            halted=True,
        )
        assert Rule.ACCOUNT_HALTED in broken(ctx)


class TestOrderHygiene:
    def test_reason_must_cite_something(self, moderate_limits, flat_state, meta_map):
        ctx = context(
            order=buy("SPY", 1, reason="felt right"),
            limits=moderate_limits,
            state=flat_state,
            meta=meta_map,
        )
        assert Rule.MISSING_REASON in broken(ctx)

    def test_absurd_limit_price_is_rejected(self, moderate_limits, flat_state, meta_map):
        order = buy("SPY", 1, order_type=OrderType.LIMIT, limit_price=Decimal("50.00"))
        ctx = context(order=order, limits=moderate_limits, state=flat_state, meta=meta_map)
        assert Rule.LIMIT_PRICE_SANITY in broken(ctx)

    def test_stop_order_without_a_stop_price(self, moderate_limits, flat_state, meta_map):
        order = buy("SPY", 1, order_type=OrderType.STOP)
        ctx = context(order=order, limits=moderate_limits, state=flat_state, meta=meta_map)
        assert Rule.LIMIT_PRICE_SANITY in broken(ctx)

    def test_a_clean_order_breaks_nothing(self, moderate_limits, flat_state, meta_map):
        ctx = context(order=buy("SPY", 10), limits=moderate_limits, state=flat_state, meta=meta_map)
        assert broken(ctx) == set()


class TestScoring:
    def test_scores_map_to_tiers(self):
        assert tier_for(Decimal("0")) is Tier.CONSERVATIVE
        assert tier_for(Decimal("34")) is Tier.CONSERVATIVE
        assert tier_for(Decimal("35")) is Tier.MODERATE
        assert tier_for(Decimal("69")) is Tier.MODERATE
        assert tier_for(Decimal("70")) is Tier.AGGRESSIVE
        assert tier_for(Decimal("100")) is Tier.AGGRESSIVE

    def test_same_answers_always_give_the_same_limits(self):
        answers = {
            "horizon": "3_10y",
            "drawdown_reaction": "hold",
            "goal": "balanced",
            "max_loss": "20pct",
            "included_sectors": [],
            "excluded_sectors": ["energy"],
            "instruments": "etfs_and_large_caps",
            "max_position": "tier_default",
            "frequency": "daily",
            "min_cash": "tier_default",
        }
        first, first_score = build_limits(answers)
        second, second_score = build_limits(dict(answers))
        assert first == second
        assert first_score == second_score == score(answers)

    def test_questionnaire_overrides_can_only_narrow(self):
        """A looser answer than the tier allows is clamped.

        Widening a limit is possible, but only through an explicit profile
        edit, which is recorded as a manual revision.
        """
        answers = {
            "horizon": "under_1y",
            "drawdown_reaction": "sell_all",
            "goal": "preserve",
            "max_loss": "5pct",
            "included_sectors": [],
            "excluded_sectors": [],
            "instruments": "any_listed",
            "max_position": "25pct",
            "min_cash": "2pct",
            "frequency": "twice_daily",
        }
        limits, _ = build_limits(answers)
        assert limits.tier is Tier.CONSERVATIVE
        assert limits.max_position_pct == Decimal("10")
        assert limits.min_cash_pct == Decimal("20")
        assert limits.instrument_policy is InstrumentPolicy.ETFS_ONLY
