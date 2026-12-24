"""Quote access for the API layer.

The dashboard needs prices even when Alpaca is unreachable, the market is
shut, or no keys are configured (the offline demo). So this falls back in
order:

1. the Redis cache the stream worker fills,
2. a REST snapshot from Alpaca,
3. the last end-of-day close recorded in ``PortfolioSnapshot``,
4. nothing — and the caller values positions at cost rather than crashing.

``market_open`` is cached briefly so a page refresh does not spend an API
call per request.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from django.core.cache import cache

from apps.common.money import decimal_json_loads
from apps.common.types import Quote

logger = logging.getLogger(__name__)

QUOTE_CACHE_KEY = "paperpilot:quote:{symbol}"
CLOCK_CACHE_KEY = "paperpilot:market_open"
CLOCK_CACHE_SECONDS = 60


def _redis():
    try:
        import redis
        from django.conf import settings

        return redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
    except Exception:  # pragma: no cover - Redis absent in tests
        return None


def _from_cache(symbols: list[str]) -> dict[str, Quote]:
    client = _redis()
    if client is None:
        return {}
    found: dict[str, Quote] = {}
    try:
        raw_values = client.mget([QUOTE_CACHE_KEY.format(symbol=s) for s in symbols])
    except Exception:  # pragma: no cover
        return {}
    for symbol, raw in zip(symbols, raw_values, strict=True):
        if not raw:
            continue
        try:
            found[symbol] = Quote.from_dict(decimal_json_loads(raw))
        except (KeyError, ValueError):
            logger.warning("Malformed cached quote for %s", symbol)
    return found


def _from_alpaca(symbols: list[str]) -> dict[str, Quote]:
    if not symbols:
        return {}
    try:
        from apps.market.alpaca import AlpacaClient

        return AlpacaClient().latest_quotes(symbols)
    except Exception as exc:
        logger.info("Alpaca quotes unavailable (%s); falling back to closes", exc)
        return {}


def _from_last_close(symbols: list[str]) -> dict[str, Quote]:
    """Last known close for each symbol, taken from any account's snapshot."""
    from apps.brokerage.models import PortfolioSnapshot

    wanted = set(symbols)
    found: dict[str, Quote] = {}
    for snapshot in PortfolioSnapshot.objects.order_by("-date")[:40]:
        for position in snapshot.positions or []:
            symbol = position.get("symbol")
            price = position.get("price")
            if symbol in wanted and symbol not in found and price:
                value = Decimal(str(price))
                found[symbol] = Quote(symbol=symbol, bid=value, ask=value, last=value)
        if len(found) == len(wanted):
            break
    return found


def current_quotes(symbols: list[str], *, as_prices: bool = False) -> dict[str, Any]:
    """Best available quote per symbol, cache first."""
    wanted = sorted({s.upper() for s in symbols})
    quotes = _from_cache(wanted)
    missing = [symbol for symbol in wanted if symbol not in quotes]
    if missing:
        quotes.update(_from_alpaca(missing))
    missing = [symbol for symbol in wanted if symbol not in quotes]
    if missing:
        quotes.update(_from_last_close(missing))
    if as_prices:
        return {symbol: quote.last for symbol, quote in quotes.items()}
    return quotes


def market_open(*, default: bool = False) -> bool:
    """Whether the US equity market is open now, cached for a minute."""
    cached = cache.get(CLOCK_CACHE_KEY)
    if cached is not None:
        return bool(cached)
    try:
        from apps.market.alpaca import AlpacaClient

        is_open = AlpacaClient().clock().is_open
    except Exception as exc:
        logger.info("Market clock unavailable (%s); assuming %s", exc, default)
        return default
    cache.set(CLOCK_CACHE_KEY, is_open, CLOCK_CACHE_SECONDS)
    return is_open
