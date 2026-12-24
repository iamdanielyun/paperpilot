"""Celery tasks for the brokerage side.

``match_symbol`` is the hot one: the stream worker enqueues it per tick for
symbols that actually have working orders. It is deliberately tiny and
idempotent — ``try_fill`` locks the order row and no-ops on anything already
terminal, so a duplicate delivery cannot double-fill.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from celery import shared_task
from django.utils import timezone

from apps.common.types import Quote

logger = logging.getLogger(__name__)


@shared_task(name="apps.brokerage.tasks.match_symbol", ignore_result=True)
def match_symbol(symbol: str, quote_payload: dict[str, Any]) -> int:
    """Re-check working orders on *symbol* against a fresh quote."""
    from apps.brokerage.execution import match_open_orders
    from apps.market.quotes import market_open

    quote = Quote.from_dict(quote_payload)
    fills = match_open_orders(symbol, quote, market_open=market_open(default=True))
    if fills:
        logger.info("Filled %d order(s) on %s", len(fills), symbol)
    return len(fills)


@shared_task(name="apps.brokerage.tasks.sweep_working_orders")
def sweep_working_orders() -> int:
    """Safety net: re-price every working order from the current quotes.

    The stream drives matching, but a reconnect gap must not leave a
    marketable limit order unfilled.
    """
    from apps.brokerage.execution import match_open_orders
    from apps.brokerage.models import Order
    from apps.market.quotes import current_quotes, market_open

    if not market_open():
        return 0
    symbols = sorted(
        set(
            Order.objects.filter(status__in=Order.OPEN_STATUSES).values_list(
                "ticker__symbol", flat=True
            )
        )
    )
    if not symbols:
        return 0
    quotes = current_quotes(symbols)
    filled = 0
    for symbol, quote in quotes.items():
        filled += len(match_open_orders(symbol, quote, market_open=True))
    return filled


@shared_task(name="apps.brokerage.tasks.expire_day_orders_task")
def expire_day_orders_task() -> int:
    """Cancel working DAY orders after the close."""
    from apps.brokerage.execution import expire_day_orders

    expired = expire_day_orders()
    logger.info("Expired %d DAY order(s)", expired)
    return expired


@shared_task(name="apps.brokerage.tasks.take_end_of_day_snapshots")
def take_end_of_day_snapshots() -> int:
    """Write one PortfolioSnapshot per active account, plus SPY's close."""
    from apps.brokerage.execution import take_snapshot
    from apps.brokerage.models import Account
    from apps.market.models import Ticker
    from apps.market.quotes import current_quotes

    symbols = Ticker.objects.active().symbols()
    prices: dict[str, Decimal] = current_quotes(symbols, as_prices=True)
    spy_close = prices.get("SPY")
    today = timezone.now().date()
    count = 0
    for account in Account.objects.all():
        take_snapshot(account, prices, on=today, spy_close=spy_close)
        count += 1
    logger.info("Wrote %d end-of-day snapshot(s)", count)
    return count
