"""Shared fixtures.

Everything here builds *value objects or rows*, never network state. A test
that needs market data gets a ``Snapshot``; there is no code path in the
suite that can reach Alpaca or an LLM.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model

from apps.accounts.models import RiskProfile
from apps.brokerage import execution
from apps.brokerage.models import Account
from apps.common.types import (
    AccountState,
    Bar,
    InstrumentPolicy,
    MarketClock,
    ProfileLimits,
    Quote,
    Snapshot,
    SymbolMeta,
    Tier,
)
from apps.market.models import Ticker

UNIVERSE = [
    ("SPY", "SPDR S&P 500 ETF", "etf", "broad_market", False),
    ("QQQ", "Invesco QQQ Trust", "etf", "broad_market", False),
    ("BND", "Vanguard Total Bond", "etf", "fixed_income", False),
    ("XLE", "Energy Select SPDR", "etf", "energy", False),
    ("XLK", "Technology Select SPDR", "etf", "information_technology", False),
    ("AAPL", "Apple Inc.", "stock", "information_technology", True),
    ("XOM", "Exxon Mobil", "stock", "energy", True),
    ("NVDA", "NVIDIA Corporation", "stock", "information_technology", True),
]

PRICES = {
    "SPY": Decimal("500.00"),
    "QQQ": Decimal("420.00"),
    "BND": Decimal("72.50"),
    "XLE": Decimal("90.00"),
    "XLK": Decimal("215.00"),
    "AAPL": Decimal("190.00"),
    "XOM": Decimal("110.00"),
    "NVDA": Decimal("135.00"),
}


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user(
        username="trader", email="trader@example.com", password="pw"
    )


@pytest.fixture
def universe(db):
    rows = [
        Ticker(symbol=symbol, name=name, kind=kind, sector=sector, is_large_cap=large)
        for symbol, name, kind, sector, large in UNIVERSE
    ]
    return Ticker.objects.bulk_create(rows)


@pytest.fixture
def meta(universe) -> dict[str, SymbolMeta]:
    return {row.symbol: row.to_meta() for row in Ticker.objects.all()}


def make_quote(symbol: str, last: Decimal, *, spread_bps: Decimal = Decimal("2")) -> Quote:
    half = last * spread_bps / Decimal("20000")
    return Quote(
        symbol=symbol,
        bid=(last - half).quantize(Decimal("0.0001")),
        ask=(last + half).quantize(Decimal("0.0001")),
        last=last,
        prev_close=(last * Decimal("0.995")).quantize(Decimal("0.0001")),
        as_of=dt.datetime(2026, 12, 1, 15, 0, tzinfo=dt.UTC),
    )


def make_bars(
    close: Decimal, *, days: int = 260, drift: Decimal = Decimal("0.1")
) -> tuple[Bar, ...]:
    """Bars ending at *close*, walking backwards with a steady drift."""
    bars: list[Bar] = []
    price = close - drift * Decimal(days)
    start = dt.date(2026, 1, 2)
    for index in range(days):
        price += drift
        bars.append(
            Bar(
                date=start + dt.timedelta(days=index),
                open=price,
                high=price * Decimal("1.01"),
                low=price * Decimal("0.99"),
                close=price,
                volume=1_000_000,
            )
        )
    return tuple(bars)


@pytest.fixture
def snapshot(meta) -> Snapshot:
    from apps.market import indicators as indicator_lib

    quotes = {symbol: make_quote(symbol, price) for symbol, price in PRICES.items()}
    bars = {symbol: make_bars(price) for symbol, price in PRICES.items()}
    return Snapshot(
        taken_at=dt.datetime(2026, 12, 1, 15, 0, tzinfo=dt.UTC),
        quotes=quotes,
        bars=bars,
        indicators={
            symbol: indicator_lib.compute(symbol, symbol_bars)
            for symbol, symbol_bars in bars.items()
        },
        meta=meta,
        clock=MarketClock(timestamp=dt.datetime(2026, 12, 1, 15, 0, tzinfo=dt.UTC), is_open=True),
    )


@pytest.fixture
def moderate_limits() -> ProfileLimits:
    return ProfileLimits(
        tier=Tier.MODERATE,
        max_position_pct=Decimal("15"),
        max_positions=12,
        min_cash_pct=Decimal("10"),
        instrument_policy=InstrumentPolicy.ETFS_AND_LARGE_CAPS,
        max_trades_per_run=4,
        max_daily_turnover_pct=Decimal("25"),
        drawdown_stop_pct=Decimal("15"),
    )


@pytest.fixture
def profile(db, user, moderate_limits) -> RiskProfile:
    return RiskProfile.objects.create(
        user=user,
        version=1,
        answers={},
        risk_score=Decimal("50"),
        **RiskProfile.limit_fields(moderate_limits),
    )


@pytest.fixture
def account(db, user, profile, universe) -> Account:
    account = Account.objects.create(
        user=user,
        name="Test account",
        risk_profile=profile,
        model="scripted",
        prompt_version="trader_v1",
        starting_cash=Decimal("100000"),
        cash=Decimal("0"),
        peak_equity=Decimal("100000"),
    )
    execution.deposit(account, Decimal("100000"))
    account.refresh_from_db()
    return account


@pytest.fixture
def flat_state() -> AccountState:
    return AccountState(
        cash=Decimal("100000"),
        positions=(),
        peak_equity=Decimal("100000"),
        starting_cash=Decimal("100000"),
    )
