"""The single always-on price stream.

Alpaca's free plan allows **one** connection and 30 symbols. Two workers
connecting at once get one of them kicked, so this process holds a Redis
lock for its whole life and renews it on a heartbeat; a second copy started
by a deploy or a restart exits immediately instead of fighting for the
socket.

Each tick does three things:

1. writes the quote to the Redis cache that :class:`LiveMarketData` reads,
2. fans it out to the dashboard over the Channels group ``quotes``,
3. enqueues a match for that symbol **only if** it has open orders, which
   is tracked in a Redis set so a tick costs no database query.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import logging
import os
import signal
import socket
from decimal import Decimal
from typing import Any

from apps.common.money import ZERO
from apps.common.types import Quote

logger = logging.getLogger(__name__)

STREAM_LOCK_KEY = "paperpilot:stream:lock"
STREAM_LOCK_TTL_SECONDS = 30
STREAM_HEARTBEAT_SECONDS = 10
OPEN_ORDER_SYMBOLS_KEY = "paperpilot:open_order_symbols"
QUOTES_GROUP = "quotes"
MAX_BACKOFF_SECONDS = 60


class StreamLockHeld(RuntimeError):
    """Another stream worker owns the connection."""


def parse_messages(payload: Any) -> list[Quote]:
    """Turn one Alpaca websocket frame into quotes.

    Alpaca sends arrays of messages keyed by ``T``: ``q`` quote, ``t`` trade,
    ``error``, ``success``, ``subscription``. Quote and trade frames carry
    different fields, so a trade updates ``last`` while a quote updates the
    book; the caller merges them per symbol.
    """
    if isinstance(payload, dict):
        payload = [payload]
    quotes: list[Quote] = []
    for message in payload:
        kind = message.get("T")
        symbol = (message.get("S") or "").upper()
        if not symbol:
            continue
        if kind == "q":
            bid = Decimal(str(message.get("bp", "0")))
            ask = Decimal(str(message.get("ap", "0")))
            if bid <= ZERO and ask <= ZERO:
                continue
            # A quote frame carries no trade price: `last` stays empty and
            # merge_quote keeps whatever the last trade was.
            quotes.append(
                Quote(
                    symbol=symbol,
                    bid=bid,
                    ask=ask,
                    last=ZERO,
                    as_of=_parse_ts(message.get("t")),
                )
            )
        elif kind == "t":
            price = Decimal(str(message.get("p", "0")))
            if price <= ZERO:
                continue
            # A trade frame moves `last` only; the book is left alone.
            quotes.append(
                Quote(
                    symbol=symbol,
                    bid=ZERO,
                    ask=ZERO,
                    last=price,
                    as_of=_parse_ts(message.get("t")),
                )
            )
    return quotes


def _parse_ts(raw: str | None) -> dt.datetime | None:
    if not raw:
        return None
    try:
        return dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def merge_quote(previous: Quote | None, incoming: Quote) -> Quote:
    """Combine a trade-only or quote-only update with what we already hold.

    Zero means "this frame said nothing about that field", so the previous
    value survives. A symbol seen only through quote frames falls back to the
    mid for ``last``, which keeps the matcher from seeing a zero price.
    """
    merged = Quote(
        symbol=incoming.symbol,
        bid=incoming.bid or (previous.bid if previous else ZERO),
        ask=incoming.ask or (previous.ask if previous else ZERO),
        last=incoming.last or (previous.last if previous else ZERO),
        prev_close=(previous.prev_close if previous else ZERO) or incoming.prev_close,
        as_of=incoming.as_of or (previous.as_of if previous else None),
    )
    if merged.last <= ZERO and merged.bid > ZERO and merged.ask > ZERO:
        merged = Quote(
            symbol=merged.symbol,
            bid=merged.bid,
            ask=merged.ask,
            last=merged.mid,
            prev_close=merged.prev_close,
            as_of=merged.as_of,
        )
    return merged


class StreamWorker:
    """Owns the Alpaca websocket for the lifetime of the process."""

    def __init__(
        self,
        symbols: list[str],
        *,
        url: str | None = None,
        key_id: str | None = None,
        secret_key: str | None = None,
        redis_client=None,
        market_data=None,
    ) -> None:
        from django.conf import settings

        from apps.market.alpaca import assert_paper_only

        assert_paper_only()
        limit = settings.ALPACA_STREAM_SYMBOL_LIMIT
        if len(symbols) > limit:
            raise ValueError(
                f"{len(symbols)} symbols exceeds the plan's limit of {limit}. "
                "Trim the universe or poll REST snapshots for the remainder."
            )
        self.symbols = [s.upper() for s in symbols]
        self.url = url or settings.ALPACA_STREAM_URL
        self.key_id = key_id or settings.ALPACA_API_KEY_ID
        self.secret_key = secret_key or settings.ALPACA_API_SECRET_KEY
        self.owner = f"{socket.gethostname()}:{os.getpid()}"
        self._redis = redis_client
        self._market_data = market_data
        self._latest: dict[str, Quote] = {}
        self._stopping = asyncio.Event()

    # -- infrastructure ---------------------------------------------------
    @property
    def redis(self):
        if self._redis is None:
            import redis
            from django.conf import settings

            self._redis = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
        return self._redis

    @property
    def market_data(self):
        if self._market_data is None:
            from apps.market.data import LiveMarketData

            self._market_data = LiveMarketData(redis_client=self.redis)
        return self._market_data

    def acquire_lock(self) -> bool:
        return bool(
            self.redis.set(STREAM_LOCK_KEY, self.owner, nx=True, ex=STREAM_LOCK_TTL_SECONDS)
        )

    def renew_lock(self) -> bool:
        """Extend our lock, but only if we still hold it."""
        script = (
            "if redis.call('get', KEYS[1]) == ARGV[1] then "
            "return redis.call('expire', KEYS[1], ARGV[2]) else return 0 end"
        )
        return bool(
            self.redis.eval(script, 1, STREAM_LOCK_KEY, self.owner, STREAM_LOCK_TTL_SECONDS)
        )

    def release_lock(self) -> None:
        script = (
            "if redis.call('get', KEYS[1]) == ARGV[1] then "
            "return redis.call('del', KEYS[1]) else return 0 end"
        )
        with contextlib.suppress(Exception):
            self.redis.eval(script, 1, STREAM_LOCK_KEY, self.owner)

    # -- tick handling ----------------------------------------------------
    def handle_quotes(self, quotes: list[Quote]) -> None:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer

        channel_layer = get_channel_layer()
        touched: set[str] = set()
        for incoming in quotes:
            merged = merge_quote(self._latest.get(incoming.symbol), incoming)
            if merged.last <= ZERO:
                # Nothing usable yet (quote frames only, no book). Hold it
                # back rather than cache a zero price.
                self._latest[merged.symbol] = merged
                continue
            self._latest[merged.symbol] = merged
            self.market_data.publish_quote(merged)
            touched.add(merged.symbol)

        if channel_layer is not None and touched:
            payload = {
                "type": "quotes.update",
                "quotes": [self._latest[s].to_dict() for s in sorted(touched)],
            }
            with contextlib.suppress(Exception):
                async_to_sync(channel_layer.group_send)(QUOTES_GROUP, payload)

        self._request_matches(touched)

    def _request_matches(self, symbols: set[str]) -> None:
        """Ask the worker to re-check open orders, for watched symbols only."""
        if not symbols:
            return
        try:
            watched = set(self.redis.smembers(OPEN_ORDER_SYMBOLS_KEY) or [])
        except Exception:  # pragma: no cover
            logger.warning("Could not read open-order symbols", exc_info=True)
            return
        pending = symbols & watched
        if not pending:
            return
        from apps.brokerage.tasks import match_symbol

        for symbol in sorted(pending):
            quote = self._latest.get(symbol)
            if quote is None:
                continue
            match_symbol.delay(symbol, quote.to_dict())

    # -- main loop --------------------------------------------------------
    async def run(self) -> None:
        if not self.acquire_lock():
            holder = self.redis.get(STREAM_LOCK_KEY)
            raise StreamLockHeld(
                f"Stream lock held by {holder}. Exactly one stream worker may run "
                "(the free plan allows one connection)."
            )
        logger.info("Stream lock acquired by %s for %d symbols", self.owner, len(self.symbols))
        heartbeat = asyncio.create_task(self._heartbeat())
        try:
            await self._connect_forever()
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat
            self.release_lock()
            logger.info("Stream lock released")

    async def _heartbeat(self) -> None:
        while not self._stopping.is_set():
            await asyncio.sleep(STREAM_HEARTBEAT_SECONDS)
            if not self.renew_lock():
                logger.error("Lost the stream lock; shutting down to avoid a second connection")
                self.stop()
                return

    def stop(self) -> None:
        self._stopping.set()

    async def _connect_forever(self) -> None:
        import websockets

        backoff = 1
        while not self._stopping.is_set():
            try:
                async with websockets.connect(self.url, ping_interval=20) as socket_conn:
                    await self._authenticate(socket_conn)
                    await self._subscribe(socket_conn)
                    backoff = 1
                    await self._consume(socket_conn)
            except asyncio.CancelledError:  # pragma: no cover
                raise
            except Exception:
                if self._stopping.is_set():
                    return
                logger.warning("Stream dropped; reconnecting in %ss", backoff, exc_info=True)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)

    async def _authenticate(self, socket_conn: Any) -> None:
        await socket_conn.send(
            json.dumps({"action": "auth", "key": self.key_id, "secret": self.secret_key})
        )
        raw = await asyncio.wait_for(socket_conn.recv(), timeout=10)
        logger.info("Stream auth response: %s", raw)

    async def _subscribe(self, socket_conn: Any) -> None:
        await socket_conn.send(
            json.dumps({"action": "subscribe", "quotes": self.symbols, "trades": self.symbols})
        )

    async def _consume(self, socket_conn: Any) -> None:
        while not self._stopping.is_set():
            raw = await socket_conn.recv()
            try:
                payload = json.loads(raw, parse_float=Decimal)
            except json.JSONDecodeError:
                logger.warning("Unparseable stream frame: %r", raw[:200])
                continue
            quotes = parse_messages(payload)
            if quotes:
                await asyncio.to_thread(self.handle_quotes, quotes)


def install_signal_handlers(worker: StreamWorker) -> None:
    loop = asyncio.get_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, worker.stop)
