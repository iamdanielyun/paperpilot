"""The ``MarketData`` seam.

Everything that needs prices — the agent's tools, the fill matcher, the API,
the eval harness — depends on this protocol, never on Alpaca directly.
Two implementations:

``LiveMarketData``     Redis-cached quotes from the stream worker, REST for
                       bars and the market clock.
``SnapshotMarketData`` A frozen ``Snapshot``. No network, fully deterministic.

Swapping one for the other is what makes an agent run replayable and what
lets the eval harness exercise the production code path offline.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Protocol, runtime_checkable

from apps.common.money import decimal_json_loads
from apps.common.types import Bar, Indicators, MarketClock, Quote, Snapshot, SymbolMeta
from apps.market import indicators as indicator_lib

logger = logging.getLogger(__name__)

QUOTE_CACHE_KEY = "paperpilot:quote:{symbol}"
QUOTE_CACHE_TTL_SECONDS = 90


class MarketDataUnavailable(RuntimeError):
    """The requested data is not in this source."""


@runtime_checkable
class MarketData(Protocol):
    """Read-only market access. Implementations must not mutate state."""

    def clock(self) -> MarketClock: ...

    def quotes(self, symbols: Sequence[str]) -> dict[str, Quote]: ...

    def bars(self, symbol: str, *, lookback_days: int = 252) -> tuple[Bar, ...]: ...

    def indicators(self, symbol: str) -> Indicators: ...

    def meta(self, symbols: Sequence[str]) -> dict[str, SymbolMeta]: ...


class SnapshotMarketData:
    """Serves a frozen :class:`Snapshot`.

    Used by the eval harness, by replay, and by any agent run — production
    runs freeze a snapshot first and then read through this class, so live
    and replayed runs execute identical code.
    """

    def __init__(self, snapshot: Snapshot) -> None:
        self.snapshot = snapshot

    def clock(self) -> MarketClock:
        if self.snapshot.clock is None:
            return MarketClock(timestamp=self.snapshot.taken_at, is_open=True)
        return self.snapshot.clock

    def quotes(self, symbols: Sequence[str]) -> dict[str, Quote]:
        return {
            symbol: self.snapshot.quotes[symbol]
            for symbol in (s.upper() for s in symbols)
            if symbol in self.snapshot.quotes
        }

    def bars(self, symbol: str, *, lookback_days: int = 252) -> tuple[Bar, ...]:
        bars = self.snapshot.bars.get(symbol.upper(), ())
        return tuple(bars[-lookback_days:])

    def indicators(self, symbol: str) -> Indicators:
        key = symbol.upper()
        if key in self.snapshot.indicators:
            return self.snapshot.indicators[key]
        bars = self.bars(key, lookback_days=400)
        if not bars:
            raise MarketDataUnavailable(f"No bars for {key} in this snapshot")
        return indicator_lib.compute(key, bars)

    def meta(self, symbols: Sequence[str]) -> dict[str, SymbolMeta]:
        return {
            symbol: self.snapshot.meta[symbol]
            for symbol in (s.upper() for s in symbols)
            if symbol in self.snapshot.meta
        }


class LiveMarketData:
    """Alpaca-backed market data with a Redis quote cache.

    Quotes come from the cache the stream worker fills (sub-second fresh)
    and fall back to a REST call when a symbol is outside the 30-symbol
    stream budget or the cache has gone cold.
    """

    def __init__(self, client=None, redis_client=None) -> None:
        from apps.market.alpaca import AlpacaClient

        self.client = client or AlpacaClient()
        self._redis = redis_client
        self._bars_cache: dict[str, tuple[Bar, ...]] = {}

    @property
    def redis(self):
        if self._redis is None:
            import redis
            from django.conf import settings

            self._redis = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
        return self._redis

    def clock(self) -> MarketClock:
        return self.client.clock()

    def quotes(self, symbols: Sequence[str]) -> dict[str, Quote]:
        wanted = [s.upper() for s in symbols]
        found: dict[str, Quote] = {}
        missing: list[str] = []
        for symbol in wanted:
            cached = self._cached_quote(symbol)
            if cached is not None:
                found[symbol] = cached
            else:
                missing.append(symbol)
        if missing:
            found.update(self.client.latest_quotes(missing))
        return found

    def _cached_quote(self, symbol: str) -> Quote | None:
        try:
            raw = self.redis.get(QUOTE_CACHE_KEY.format(symbol=symbol))
        except Exception:  # pragma: no cover - cache is best effort
            logger.warning("Redis quote cache unavailable for %s", symbol, exc_info=True)
            return None
        if not raw:
            return None
        try:
            return Quote.from_dict(decimal_json_loads(raw))
        except (KeyError, ValueError, json.JSONDecodeError):
            logger.warning("Discarding malformed cached quote for %s", symbol)
            return None

    def publish_quote(self, quote: Quote) -> None:
        """Called by the stream worker for every tick."""
        from apps.common.money import dumps

        self.redis.setex(
            QUOTE_CACHE_KEY.format(symbol=quote.symbol),
            QUOTE_CACHE_TTL_SECONDS,
            dumps(quote.to_dict()),
        )

    def bars(self, symbol: str, *, lookback_days: int = 252) -> tuple[Bar, ...]:
        key = symbol.upper()
        if key not in self._bars_cache:
            self._bars_cache[key] = self.client.daily_bars(key, lookback_days=400)
        return tuple(self._bars_cache[key][-lookback_days:])

    def indicators(self, symbol: str) -> Indicators:
        bars = self.bars(symbol, lookback_days=400)
        if not bars:
            raise MarketDataUnavailable(f"No bars returned for {symbol}")
        return indicator_lib.compute(symbol.upper(), bars)

    def meta(self, symbols: Sequence[str]) -> dict[str, SymbolMeta]:
        from apps.market.models import Ticker

        rows = Ticker.objects.filter(symbol__in=[s.upper() for s in symbols])
        return {row.symbol: row.to_meta() for row in rows}


def freeze_snapshot(
    source: MarketData,
    symbols: Iterable[str],
    *,
    taken_at: dt.datetime | None = None,
    bar_lookback: int = 260,
) -> Snapshot:
    """Capture everything an agent run is allowed to see, once.

    After this returns, the run is sealed: the model cannot observe a price
    move mid-run, two models compared on the same snapshot see byte-identical
    inputs, and the run can be replayed months later.
    """
    symbol_list = sorted({s.upper() for s in symbols})
    quotes = source.quotes(symbol_list)
    bars: dict[str, tuple[Bar, ...]] = {}
    indicators: dict[str, Indicators] = {}
    for symbol in symbol_list:
        try:
            symbol_bars = source.bars(symbol, lookback_days=bar_lookback)
        except MarketDataUnavailable:
            logger.warning("No bars for %s; it will be absent from the snapshot", symbol)
            continue
        if not symbol_bars:
            continue
        bars[symbol] = symbol_bars
        indicators[symbol] = indicator_lib.compute(symbol, symbol_bars)
    return Snapshot(
        taken_at=taken_at or dt.datetime.now(dt.UTC),
        quotes=quotes,
        bars=bars,
        indicators=indicators,
        meta=source.meta(symbol_list),
        clock=source.clock(),
    )


def equity_from_prices(cash: Decimal, positions, prices: dict[str, Decimal]) -> Decimal:
    """Convenience used by serializers and the export command."""
    from apps.common.money import money

    total = Decimal(cash)
    for position in positions:
        price = prices.get(position.symbol, position.avg_cost)
        total += Decimal(position.qty) * Decimal(price)
    return money(total)
