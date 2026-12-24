"""Thin Alpaca REST client, plus the guard that keeps this app on paper.

Only the handful of endpoints PaperPilot needs are wrapped. Responses are
parsed with ``decimal_json_loads`` so no price ever becomes a float.

The paper-only guard runs at import of the client and again in
``apps.market.apps.MarketConfig.ready``: wrong URL or a live-looking key and
the process refuses to start. Alpaca key ids are prefixed ``PK`` for paper
and ``AK`` for live, which is the second half of the check.
"""

from __future__ import annotations

import datetime as dt
import logging
from decimal import Decimal
from typing import Any

import httpx
from django.conf import settings

from apps.common.money import ZERO, decimal_json_loads
from apps.common.types import Bar, MarketClock, Quote

logger = logging.getLogger(__name__)

LIVE_TRADING_HOSTS = ("api.alpaca.markets",)
PAPER_KEY_PREFIX = "PK"
LIVE_KEY_PREFIX = "AK"


class LiveTradingRefused(RuntimeError):
    """Raised when configuration points anywhere near real money."""


class AlpacaError(RuntimeError):
    """Any non-2xx response from Alpaca."""


def assert_paper_only() -> None:
    """Refuse to run against live trading endpoints or live keys.

    PaperPilot simulates fills itself; the only reason it talks to Alpaca's
    *trading* API at all is the optional realism check, which mirrors orders
    into a paper account. There is no code path that should ever reach live.
    """
    trading_url = (settings.ALPACA_TRADING_BASE_URL or "").lower()
    host = trading_url.split("//")[-1].split("/")[0]
    if host in LIVE_TRADING_HOSTS:
        raise LiveTradingRefused(
            f"ALPACA_TRADING_BASE_URL points at the live trading host ({host}). "
            "PaperPilot only runs against https://paper-api.alpaca.markets."
        )
    key_id = settings.ALPACA_API_KEY_ID or ""
    if key_id.startswith(LIVE_KEY_PREFIX):
        raise LiveTradingRefused(
            "ALPACA_API_KEY_ID looks like a live key (AK… prefix). Use paper keys (PK…)."
        )


class AlpacaClient:
    """Synchronous Alpaca Market Data + paper Trading client."""

    def __init__(
        self,
        *,
        key_id: str | None = None,
        secret_key: str | None = None,
        data_base_url: str | None = None,
        trading_base_url: str | None = None,
        feed: str | None = None,
        timeout: float = 10.0,
    ) -> None:
        assert_paper_only()
        self.key_id = key_id if key_id is not None else settings.ALPACA_API_KEY_ID
        self.secret_key = secret_key if secret_key is not None else settings.ALPACA_API_SECRET_KEY
        self.data_base_url = (data_base_url or settings.ALPACA_DATA_BASE_URL).rstrip("/")
        self.trading_base_url = (trading_base_url or settings.ALPACA_TRADING_BASE_URL).rstrip("/")
        self.feed = feed or settings.ALPACA_DATA_FEED
        self.timeout = timeout
        if not self.key_id or not self.secret_key:
            raise AlpacaError(
                "Alpaca credentials are not configured. Set ALPACA_API_KEY_ID and "
                "ALPACA_API_SECRET_KEY, or use SnapshotMarketData for offline work."
            )

    # -- plumbing ---------------------------------------------------------
    @property
    def headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self.key_id,
            "APCA-API-SECRET-KEY": self.secret_key,
            "Accept": "application/json",
        }

    def _get(self, base: str, path: str, params: dict[str, Any] | None = None) -> Any:
        url = f"{base}{path}"
        response = httpx.get(url, headers=self.headers, params=params, timeout=self.timeout)
        if response.status_code >= 400:
            raise AlpacaError(f"GET {path} → {response.status_code}: {response.text[:300]}")
        return decimal_json_loads(response.content)

    def _post(self, base: str, path: str, payload: dict[str, Any]) -> Any:
        response = httpx.post(
            f"{base}{path}", headers=self.headers, json=payload, timeout=self.timeout
        )
        if response.status_code >= 400:
            raise AlpacaError(f"POST {path} → {response.status_code}: {response.text[:300]}")
        return decimal_json_loads(response.content)

    # -- market data ------------------------------------------------------
    def clock(self) -> MarketClock:
        raw = self._get(self.trading_base_url, "/v2/clock")
        return MarketClock(
            timestamp=dt.datetime.fromisoformat(raw["timestamp"]),
            is_open=bool(raw["is_open"]),
            next_open=dt.datetime.fromisoformat(raw["next_open"]) if raw.get("next_open") else None,
            next_close=(
                dt.datetime.fromisoformat(raw["next_close"]) if raw.get("next_close") else None
            ),
        )

    def calendar(self, start: dt.date, end: dt.date) -> list[dict[str, str]]:
        """Market days between *start* and *end*, with open/close times.

        Holidays and early closes come from here, never from a hard-coded
        list — that is the difference between a simulator that is right in
        November and one that is wrong on the day after Thanksgiving.
        """
        return self._get(
            self.trading_base_url,
            "/v2/calendar",
            {"start": start.isoformat(), "end": end.isoformat()},
        )

    def latest_quotes(self, symbols: list[str]) -> dict[str, Quote]:
        """Top of book for *symbols* plus the previous close for day change."""
        if not symbols:
            return {}
        joined = ",".join(sorted({s.upper() for s in symbols}))
        quote_payload = self._get(
            self.data_base_url,
            "/v2/stocks/quotes/latest",
            {"symbols": joined, "feed": self.feed},
        )
        trade_payload = self._get(
            self.data_base_url,
            "/v2/stocks/trades/latest",
            {"symbols": joined, "feed": self.feed},
        )
        snapshot_payload = self._get(
            self.data_base_url,
            "/v2/stocks/snapshots",
            {"symbols": joined, "feed": self.feed},
        )
        quotes: dict[str, Quote] = {}
        for symbol in joined.split(","):
            q = (quote_payload.get("quotes") or {}).get(symbol) or {}
            t = (trade_payload.get("trades") or {}).get(symbol) or {}
            snap = snapshot_payload.get(symbol) or {}
            prev_bar = snap.get("prevDailyBar") or {}
            bid = Decimal(str(q.get("bp", "0")))
            ask = Decimal(str(q.get("ap", "0")))
            last = Decimal(str(t.get("p", "0"))) or ask or bid
            if last <= ZERO:
                logger.warning("No price for %s in %s feed", symbol, self.feed)
                continue
            quotes[symbol] = Quote(
                symbol=symbol,
                bid=bid or last,
                ask=ask or last,
                last=last,
                prev_close=Decimal(str(prev_bar.get("c", "0"))),
                as_of=dt.datetime.fromisoformat(t["t"]) if t.get("t") else None,
            )
        return quotes

    def daily_bars(self, symbol: str, *, lookback_days: int = 400) -> tuple[Bar, ...]:
        """Daily bars for *symbol*, oldest first, limited to *lookback_days*."""
        end = dt.datetime.now(dt.UTC).date()
        start = end - dt.timedelta(days=int(lookback_days * 1.6) + 10)
        raw = self._get(
            self.data_base_url,
            f"/v2/stocks/{symbol.upper()}/bars",
            {
                "timeframe": "1Day",
                "start": start.isoformat(),
                "end": end.isoformat(),
                "adjustment": "split",
                "limit": 10_000,
                "feed": self.feed,
            },
        )
        bars = [
            Bar(
                date=dt.date.fromisoformat(str(item["t"])[:10]),
                open=Decimal(str(item["o"])),
                high=Decimal(str(item["h"])),
                low=Decimal(str(item["l"])),
                close=Decimal(str(item["c"])),
                volume=int(item["v"]),
            )
            for item in (raw.get("bars") or [])
        ]
        return tuple(bars[-lookback_days:])

    # -- paper trading (realism check only) --------------------------------
    def mirror_order(
        self, *, symbol: str, side: str, qty: int, order_type: str, limit_price: Decimal | None
    ) -> dict[str, Any]:
        """Place the same order in Alpaca's paper account.

        Used only to measure how far our simulated fill price lands from a
        real paper broker's. Never the source of truth for the ledger.
        """
        payload: dict[str, Any] = {
            "symbol": symbol.upper(),
            "qty": str(qty),
            "side": side,
            "type": order_type,
            "time_in_force": "day",
            "client_order_id": f"paperpilot-{dt.datetime.now(dt.UTC).timestamp():.0f}-{symbol}",
        }
        if limit_price is not None:
            payload["limit_price"] = str(limit_price)
        return self._post(self.trading_base_url, "/v2/orders", payload)

    def get_order(self, order_id: str) -> dict[str, Any]:
        return self._get(self.trading_base_url, f"/v2/orders/{order_id}")
