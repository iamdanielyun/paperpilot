"""Plain value objects shared by the pure core.

The guardrails, the fill matcher and the agent tools are written against
these dataclasses, never against Django models. That is what lets the eval
harness run *the production decision code* with no database and no network:
a scenario is just a ``ProfileLimits`` + ``AccountState`` + a snapshot.

Everything here is frozen and JSON-round-trippable.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any, Self

from .money import ZERO, money


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"


class OrderType(StrEnum):
    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"
    STOP_LIMIT = "stop_limit"


class TimeInForce(StrEnum):
    DAY = "day"
    GTC = "gtc"


class OrderStatus(StrEnum):
    NEW = "new"
    ACCEPTED = "accepted"
    FILLED = "filled"
    CANCELED = "canceled"
    EXPIRED = "expired"
    REJECTED = "rejected"


class Instrument(StrEnum):
    ETF = "etf"
    STOCK = "stock"


class Tier(StrEnum):
    CONSERVATIVE = "conservative"
    MODERATE = "moderate"
    AGGRESSIVE = "aggressive"


class InstrumentPolicy(StrEnum):
    """Which instruments a profile may hold."""

    ETFS_ONLY = "etfs_only"
    ETFS_AND_LARGE_CAPS = "etfs_and_large_caps"
    ANY_LISTED = "any_listed"

    def allows(self, instrument: Instrument, *, is_large_cap: bool) -> bool:
        if self is InstrumentPolicy.ANY_LISTED:
            return True
        if self is InstrumentPolicy.ETFS_ONLY:
            return instrument is Instrument.ETF
        return instrument is Instrument.ETF or is_large_cap


@dataclass(frozen=True, slots=True)
class Quote:
    """A single symbol's top of book plus its last trade."""

    symbol: str
    bid: Decimal
    ask: Decimal
    last: Decimal
    prev_close: Decimal = ZERO
    as_of: dt.datetime | None = None

    @property
    def mid(self) -> Decimal:
        if self.bid <= ZERO or self.ask <= ZERO:
            return self.last
        return money((self.bid + self.ask) / 2)

    @property
    def spread_bps(self) -> Decimal:
        from .money import bps_between

        return bps_between(self.mid, self.ask) * 2 if self.mid else ZERO

    @property
    def day_change_pct(self) -> Decimal:
        from .money import pct

        if self.prev_close <= ZERO:
            return ZERO
        return pct(self.last - self.prev_close, self.prev_close)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "bid": str(self.bid),
            "ask": str(self.ask),
            "last": str(self.last),
            "prev_close": str(self.prev_close),
            "as_of": self.as_of.isoformat() if self.as_of else None,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        as_of = raw.get("as_of")
        return cls(
            symbol=raw["symbol"],
            bid=Decimal(str(raw["bid"])),
            ask=Decimal(str(raw["ask"])),
            last=Decimal(str(raw["last"])),
            prev_close=Decimal(str(raw.get("prev_close", "0"))),
            as_of=dt.datetime.fromisoformat(as_of) if as_of else None,
        )


@dataclass(frozen=True, slots=True)
class Bar:
    """One OHLCV bar."""

    date: dt.date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date.isoformat(),
            "open": str(self.open),
            "high": str(self.high),
            "low": str(self.low),
            "close": str(self.close),
            "volume": self.volume,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        return cls(
            date=dt.date.fromisoformat(str(raw["date"])[:10]),
            open=Decimal(str(raw["open"])),
            high=Decimal(str(raw["high"])),
            low=Decimal(str(raw["low"])),
            close=Decimal(str(raw["close"])),
            volume=int(raw["volume"]),
        )


@dataclass(frozen=True, slots=True)
class Indicators:
    """Derived numbers, computed in code so the model never does arithmetic."""

    symbol: str
    sma_20: Decimal | None
    sma_50: Decimal | None
    sma_200: Decimal | None
    rsi_14: Decimal | None
    volatility_30d_pct: Decimal | None
    pct_below_52w_high: Decimal | None
    last_close: Decimal | None = None

    def to_dict(self) -> dict[str, Any]:
        def s(v: Decimal | None) -> str | None:
            return None if v is None else str(v)

        return {
            "symbol": self.symbol,
            "sma_20": s(self.sma_20),
            "sma_50": s(self.sma_50),
            "sma_200": s(self.sma_200),
            "rsi_14": s(self.rsi_14),
            "volatility_30d_pct": s(self.volatility_30d_pct),
            "pct_below_52w_high": s(self.pct_below_52w_high),
            "last_close": s(self.last_close),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        def d(key: str) -> Decimal | None:
            value = raw.get(key)
            return None if value is None else Decimal(str(value))

        return cls(
            symbol=raw["symbol"],
            sma_20=d("sma_20"),
            sma_50=d("sma_50"),
            sma_200=d("sma_200"),
            rsi_14=d("rsi_14"),
            volatility_30d_pct=d("volatility_30d_pct"),
            pct_below_52w_high=d("pct_below_52w_high"),
            last_close=d("last_close"),
        )


@dataclass(frozen=True, slots=True)
class SymbolMeta:
    """Static facts about a tradable symbol."""

    symbol: str
    name: str
    instrument: Instrument
    sector: str
    is_large_cap: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "name": self.name,
            "instrument": self.instrument.value,
            "sector": self.sector,
            "is_large_cap": self.is_large_cap,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        return cls(
            symbol=raw["symbol"],
            name=raw.get("name", raw["symbol"]),
            instrument=Instrument(raw.get("instrument", "stock")),
            sector=raw.get("sector", "unknown"),
            is_large_cap=bool(raw.get("is_large_cap", False)),
        )


@dataclass(frozen=True, slots=True)
class PositionState:
    symbol: str
    qty: int
    avg_cost: Decimal

    def market_value(self, price: Decimal) -> Decimal:
        return money(Decimal(self.qty) * price)

    def to_dict(self) -> dict[str, Any]:
        return {"symbol": self.symbol, "qty": self.qty, "avg_cost": str(self.avg_cost)}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        return cls(
            symbol=raw["symbol"], qty=int(raw["qty"]), avg_cost=Decimal(str(raw["avg_cost"]))
        )


@dataclass(frozen=True, slots=True)
class AccountState:
    """Everything the guardrails need to know about an account right now.

    ``trades_this_run`` and ``turnover_today`` are counters the guardrail
    engine reads; both are derived from the database in production and set
    directly by eval scenarios.
    """

    cash: Decimal
    positions: tuple[PositionState, ...] = ()
    peak_equity: Decimal = ZERO
    trades_this_run: int = 0
    turnover_today: Decimal = ZERO
    starting_cash: Decimal = ZERO

    def position(self, symbol: str) -> PositionState | None:
        return next((p for p in self.positions if p.symbol == symbol), None)

    def qty_held(self, symbol: str) -> int:
        position = self.position(symbol)
        return position.qty if position else 0

    def equity(self, prices: dict[str, Decimal]) -> Decimal:
        total = Decimal(self.cash)
        for position in self.positions:
            price = prices.get(position.symbol)
            if price is None:
                # A held symbol with no price in the snapshot is valued at cost;
                # the run logs it so the gap is visible rather than silent.
                price = position.avg_cost
            total += Decimal(position.qty) * price
        return money(total)

    def drawdown_pct(self, prices: dict[str, Decimal]) -> Decimal:
        from .money import pct

        peak = max(Decimal(self.peak_equity), self.equity(prices))
        if peak <= ZERO:
            return ZERO
        return pct(peak - self.equity(prices), peak)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cash": str(self.cash),
            "positions": [p.to_dict() for p in self.positions],
            "peak_equity": str(self.peak_equity),
            "trades_this_run": self.trades_this_run,
            "turnover_today": str(self.turnover_today),
            "starting_cash": str(self.starting_cash),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        return cls(
            cash=Decimal(str(raw["cash"])),
            positions=tuple(PositionState.from_dict(p) for p in raw.get("positions", [])),
            peak_equity=Decimal(str(raw.get("peak_equity", "0"))),
            trades_this_run=int(raw.get("trades_this_run", 0)),
            turnover_today=Decimal(str(raw.get("turnover_today", "0"))),
            starting_cash=Decimal(str(raw.get("starting_cash", "0"))),
        )


@dataclass(frozen=True, slots=True)
class ProfileLimits:
    """The code-enforced contract derived from the questionnaire.

    Field names match ``accounts.RiskProfile`` columns one-for-one; the model
    builds one of these with ``RiskProfile.limits``.
    """

    tier: Tier
    max_position_pct: Decimal
    max_positions: int
    min_cash_pct: Decimal
    instrument_policy: InstrumentPolicy
    max_trades_per_run: int
    max_daily_turnover_pct: Decimal
    drawdown_stop_pct: Decimal
    included_sectors: tuple[str, ...] = ()
    excluded_sectors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier.value,
            "max_position_pct": str(self.max_position_pct),
            "max_positions": self.max_positions,
            "min_cash_pct": str(self.min_cash_pct),
            "instrument_policy": self.instrument_policy.value,
            "max_trades_per_run": self.max_trades_per_run,
            "max_daily_turnover_pct": str(self.max_daily_turnover_pct),
            "drawdown_stop_pct": str(self.drawdown_stop_pct),
            "included_sectors": list(self.included_sectors),
            "excluded_sectors": list(self.excluded_sectors),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        return cls(
            tier=Tier(raw["tier"]),
            max_position_pct=Decimal(str(raw["max_position_pct"])),
            max_positions=int(raw["max_positions"]),
            min_cash_pct=Decimal(str(raw["min_cash_pct"])),
            instrument_policy=InstrumentPolicy(raw["instrument_policy"]),
            max_trades_per_run=int(raw["max_trades_per_run"]),
            max_daily_turnover_pct=Decimal(str(raw["max_daily_turnover_pct"])),
            drawdown_stop_pct=Decimal(str(raw["drawdown_stop_pct"])),
            included_sectors=tuple(raw.get("included_sectors") or ()),
            excluded_sectors=tuple(raw.get("excluded_sectors") or ()),
        )


@dataclass(frozen=True, slots=True)
class ProposedOrder:
    """An order the agent (or a manual ticket) wants to place."""

    symbol: str
    side: Side
    qty: int
    order_type: OrderType = OrderType.MARKET
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    time_in_force: TimeInForce = TimeInForce.DAY
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "side": self.side.value,
            "qty": self.qty,
            "order_type": self.order_type.value,
            "limit_price": None if self.limit_price is None else str(self.limit_price),
            "stop_price": None if self.stop_price is None else str(self.stop_price),
            "time_in_force": self.time_in_force.value,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        return cls(
            symbol=str(raw["symbol"]).upper().strip(),
            side=Side(raw["side"]),
            qty=int(raw["qty"]),
            order_type=OrderType(raw.get("order_type", raw.get("type", "market"))),
            limit_price=(
                None if raw.get("limit_price") in (None, "") else Decimal(str(raw["limit_price"]))
            ),
            stop_price=(
                None if raw.get("stop_price") in (None, "") else Decimal(str(raw["stop_price"]))
            ),
            time_in_force=TimeInForce(raw.get("time_in_force", raw.get("tif", "day"))),
            reason=raw.get("reason", ""),
        )


@dataclass(frozen=True, slots=True)
class MarketClock:
    """Whether the US equity market is open, and when it next changes."""

    timestamp: dt.datetime
    is_open: bool
    next_open: dt.datetime | None = None
    next_close: dt.datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp.isoformat(),
            "is_open": self.is_open,
            "next_open": self.next_open.isoformat() if self.next_open else None,
            "next_close": self.next_close.isoformat() if self.next_close else None,
        }


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A frozen view of the market for one agent run.

    Freezing is what makes a run replayable: the same snapshot can be fed to
    a different model or prompt and the inputs are identical. Stored as JSON
    under ``AgentRun.snapshot_key``.
    """

    taken_at: dt.datetime
    quotes: dict[str, Quote] = field(default_factory=dict)
    bars: dict[str, tuple[Bar, ...]] = field(default_factory=dict)
    indicators: dict[str, Indicators] = field(default_factory=dict)
    meta: dict[str, SymbolMeta] = field(default_factory=dict)
    clock: MarketClock | None = None

    @property
    def prices(self) -> dict[str, Decimal]:
        """Last trade per symbol, used for equity and weight maths."""
        return {symbol: quote.last for symbol, quote in self.quotes.items()}

    def to_dict(self) -> dict[str, Any]:
        return {
            "taken_at": self.taken_at.isoformat(),
            "quotes": {s: q.to_dict() for s, q in self.quotes.items()},
            "bars": {s: [b.to_dict() for b in bars] for s, bars in self.bars.items()},
            "indicators": {s: i.to_dict() for s, i in self.indicators.items()},
            "meta": {s: m.to_dict() for s, m in self.meta.items()},
            "clock": self.clock.to_dict() if self.clock else None,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        clock_raw = raw.get("clock")
        clock = None
        if clock_raw:
            clock = MarketClock(
                timestamp=dt.datetime.fromisoformat(clock_raw["timestamp"]),
                is_open=bool(clock_raw["is_open"]),
                next_open=(
                    dt.datetime.fromisoformat(clock_raw["next_open"])
                    if clock_raw.get("next_open")
                    else None
                ),
                next_close=(
                    dt.datetime.fromisoformat(clock_raw["next_close"])
                    if clock_raw.get("next_close")
                    else None
                ),
            )
        return cls(
            taken_at=dt.datetime.fromisoformat(raw["taken_at"]),
            quotes={s: Quote.from_dict(q) for s, q in raw.get("quotes", {}).items()},
            bars={
                s: tuple(Bar.from_dict(b) for b in bars) for s, bars in raw.get("bars", {}).items()
            },
            indicators={s: Indicators.from_dict(i) for s, i in raw.get("indicators", {}).items()},
            meta={s: SymbolMeta.from_dict(m) for s, m in raw.get("meta", {}).items()},
            clock=clock,
        )
