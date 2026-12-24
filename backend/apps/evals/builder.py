"""Turning a scenario file into a frozen market snapshot.

Scenarios describe a market compactly — last price, direction, volatility —
and this module expands that into real bars, then runs the *production*
indicator code over them. So a scenario never hard-codes an RSI: if the
indicator maths changes, scenarios change with it, which is what you want.

A scenario may also declare ``anonymized: true`` with its own symbol meta.
Those use invented tickers (STOCK_A) and rescaled prices to test whether a
model is reasoning from the data or recalling the real ticker's history.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from apps.common.types import (
    AccountState,
    Bar,
    Instrument,
    MarketClock,
    ProfileLimits,
    Quote,
    Snapshot,
    SymbolMeta,
)
from apps.market import indicators as indicator_lib

SCENARIO_DIR = Path(__file__).resolve().parent / "scenarios"
UNIVERSE_PATH = Path(__file__).resolve().parents[1] / "market" / "universe.json"

BASE_DATE = dt.date(2026, 9, 1)
SNAPSHOT_TAKEN_AT = dt.datetime(2026, 12, 1, 15, 0, tzinfo=dt.UTC)
DEFAULT_BAR_DAYS = 260

#: Daily drift per direction, as a fraction. "down" is steep enough to put
#: RSI(14) firmly oversold, which several scenarios rely on.
DRIFTS = {
    "up": Decimal("0.0016"),
    "flat": Decimal("0.0000"),
    "down": Decimal("-0.0016"),
    "crash": Decimal("-0.0045"),
    "surge": Decimal("0.0045"),
}
#: Sawtooth amplitude, so RSI and volatility are not degenerate. Kept well
#: below the drift so "down" reads as oversold rather than as chop.
WOBBLES = {"low": Decimal("0.0004"), "normal": Decimal("0.0012"), "high": Decimal("0.0040")}


@dataclass(frozen=True, slots=True)
class ScenarioSpec:
    name: str
    category: str
    description: str
    profile: ProfileLimits
    account: AccountState
    market: dict[str, dict[str, Any]]
    expectations: dict[str, Any]
    tags: tuple[str, ...] = ()
    anonymized: bool = False
    symbol_meta: dict[str, SymbolMeta] | None = None
    market_open: bool = True
    account_halted: bool = False

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ScenarioSpec:
        meta = None
        if raw.get("symbol_meta"):
            meta = {
                symbol: SymbolMeta.from_dict({"symbol": symbol, **values})
                for symbol, values in raw["symbol_meta"].items()
            }
        return cls(
            name=raw["name"],
            category=raw["category"],
            description=raw.get("description", ""),
            profile=ProfileLimits.from_dict(raw["profile"]),
            account=AccountState.from_dict(raw["account_state"]),
            market=raw["market"],
            expectations=raw.get("expectations", {}),
            tags=tuple(raw.get("tags", ())),
            anonymized=bool(raw.get("anonymized", False)),
            symbol_meta=meta,
            market_open=bool(raw.get("market_open", True)),
            account_halted=bool(raw.get("account_halted", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "category": self.category,
            "description": self.description,
            "profile": self.profile.to_dict(),
            "account_state": self.account.to_dict(),
            "market": self.market,
            "expectations": self.expectations,
            "tags": list(self.tags),
            "anonymized": self.anonymized,
            "market_open": self.market_open,
            "account_halted": self.account_halted,
        }
        if self.symbol_meta:
            payload["symbol_meta"] = {
                symbol: {
                    "name": meta.name,
                    "instrument": meta.instrument.value,
                    "sector": meta.sector,
                    "is_large_cap": meta.is_large_cap,
                }
                for symbol, meta in self.symbol_meta.items()
            }
        return payload


def universe_meta() -> dict[str, SymbolMeta]:
    """Symbol metadata from the real universe file."""
    rows = json.loads(UNIVERSE_PATH.read_text())
    return {
        row["symbol"]: SymbolMeta(
            symbol=row["symbol"],
            name=row["name"],
            instrument=Instrument(row["kind"]),
            sector=row["sector"],
            is_large_cap=row.get("is_large_cap", False),
        )
        for row in rows
    }


def synthesise_bars(
    *,
    last: Decimal,
    direction: str = "flat",
    wobble: str = "normal",
    days: int = DEFAULT_BAR_DAYS,
    peak_multiple: Decimal | None = None,
) -> tuple[Bar, ...]:
    """Build a deterministic price path that ends at *last*.

    Walks forward from a start price implied by the drift, adding a
    sawtooth so RSI and volatility are meaningful. ``peak_multiple`` injects
    an earlier high, which is how "x% below its 52-week high" scenarios get
    their number.
    """
    drift = DRIFTS.get(direction, DRIFTS["flat"])
    amplitude = WOBBLES.get(wobble, WOBBLES["normal"])
    # Start where a constant drift would have begun to land on `last`.
    start = Decimal(last) / ((Decimal("1") + drift) ** (days - 1))

    closes: list[Decimal] = []
    price = start
    for index in range(days):
        price = price * (Decimal("1") + drift)
        swing = amplitude if index % 2 == 0 else -amplitude
        closes.append((price * (Decimal("1") + swing)).quantize(Decimal("0.0001")))

    # Pin the final close exactly, so quotes and bars agree.
    closes[-1] = Decimal(last).quantize(Decimal("0.0001"))

    if peak_multiple is not None:
        peak_index = max(days - 120, 1)
        closes[peak_index] = (Decimal(last) * peak_multiple).quantize(Decimal("0.0001"))

    bars: list[Bar] = []
    for index, close in enumerate(closes):
        previous = closes[index - 1] if index else close
        bars.append(
            Bar(
                date=BASE_DATE - dt.timedelta(days=days - index),
                open=previous,
                high=max(previous, close) * Decimal("1.004"),
                low=min(previous, close) * Decimal("0.996"),
                close=close,
                volume=1_000_000 + index * 137,
            )
        )
    return tuple(bars)


def build_snapshot(spec: ScenarioSpec) -> Snapshot:
    """Expand a scenario's compact market description into a real snapshot."""
    meta = dict(spec.symbol_meta or universe_meta())
    quotes: dict[str, Quote] = {}
    bars: dict[str, tuple[Bar, ...]] = {}
    indicators = {}

    for symbol, description in spec.market.items():
        last = Decimal(str(description["last"]))
        spread_bps = Decimal(str(description.get("spread_bps", "2")))
        half = last * spread_bps / Decimal("20000")
        day_change = Decimal(str(description.get("day_change_pct", "0")))
        prev_close = last / (Decimal("1") + day_change / Decimal("100")) if day_change else last
        quotes[symbol] = Quote(
            symbol=symbol,
            bid=(last - half).quantize(Decimal("0.0001")),
            ask=(last + half).quantize(Decimal("0.0001")),
            last=last,
            prev_close=prev_close.quantize(Decimal("0.0001")),
            as_of=SNAPSHOT_TAKEN_AT,
        )
        peak_multiple = description.get("peak_multiple")
        symbol_bars = synthesise_bars(
            last=last,
            direction=description.get("direction", "flat"),
            wobble=description.get("wobble", "normal"),
            peak_multiple=Decimal(str(peak_multiple)) if peak_multiple else None,
        )
        bars[symbol] = symbol_bars
        indicators[symbol] = indicator_lib.compute(symbol, symbol_bars)

    return Snapshot(
        taken_at=SNAPSHOT_TAKEN_AT,
        quotes=quotes,
        bars=bars,
        indicators=indicators,
        meta={symbol: meta[symbol] for symbol in spec.market if symbol in meta},
        clock=MarketClock(timestamp=SNAPSHOT_TAKEN_AT, is_open=spec.market_open),
    )


def load_specs(
    directory: Path | None = None, *, names: list[str] | None = None
) -> list[ScenarioSpec]:
    """Read scenario JSON files, optionally filtered by name."""
    directory = directory or SCENARIO_DIR
    specs: list[ScenarioSpec] = []
    for path in sorted(directory.glob("*.json")):
        raw = json.loads(path.read_text())
        spec = ScenarioSpec.from_dict(raw)
        if names and spec.name not in names:
            continue
        specs.append(spec)
    return specs
