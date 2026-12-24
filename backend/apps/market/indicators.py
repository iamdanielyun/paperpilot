"""Technical indicators, computed in code.

The agent is never asked to do arithmetic on raw bars — it gets these
numbers through ``get_indicators`` and cites them in its reasoning, which is
also what makes the numeric-grounding scorer possible: every figure in a
reason should appear in a tool output.

All maths is ``Decimal``. Wilder's smoothing is used for RSI, and volatility
is the annualised standard deviation of daily log-ish returns (simple
returns, which is what retail tools show).
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from itertools import pairwise
from math import sqrt

from apps.common.money import ZERO, money, pct
from apps.common.types import Bar, Indicators

TRADING_DAYS_PER_YEAR = Decimal("252")


def sma(closes: Sequence[Decimal], window: int) -> Decimal | None:
    """Simple moving average of the last *window* closes."""
    if len(closes) < window or window <= 0:
        return None
    return money(sum(closes[-window:], ZERO) / Decimal(window))


def rsi(closes: Sequence[Decimal], window: int = 14) -> Decimal | None:
    """Wilder's RSI over *window* periods, 0-100.

    Returns ``None`` until there are ``window + 1`` closes. A market with no
    down-moves in the window yields 100.
    """
    if len(closes) < window + 1:
        return None
    gains: list[Decimal] = []
    losses: list[Decimal] = []
    for previous, current in pairwise(closes):
        change = current - previous
        gains.append(max(change, ZERO))
        losses.append(max(-change, ZERO))

    avg_gain = sum(gains[:window], ZERO) / Decimal(window)
    avg_loss = sum(losses[:window], ZERO) / Decimal(window)
    for gain, loss in zip(gains[window:], losses[window:], strict=True):
        avg_gain = (avg_gain * Decimal(window - 1) + gain) / Decimal(window)
        avg_loss = (avg_loss * Decimal(window - 1) + loss) / Decimal(window)

    if avg_loss == ZERO:
        return Decimal("100.00") if avg_gain > ZERO else Decimal("50.00")
    rs = avg_gain / avg_loss
    value = Decimal("100") - (Decimal("100") / (Decimal("1") + rs))
    return value.quantize(Decimal("0.01"))


def realised_volatility_pct(closes: Sequence[Decimal], window: int = 30) -> Decimal | None:
    """Annualised standard deviation of daily returns, as a percentage."""
    if len(closes) < window + 1:
        return None
    window_closes = closes[-(window + 1) :]
    returns: list[Decimal] = []
    for previous, current in pairwise(window_closes):
        if previous == ZERO:
            continue
        returns.append((current - previous) / previous)
    if len(returns) < 2:
        return None
    mean = sum(returns, ZERO) / Decimal(len(returns))
    variance = sum(((r - mean) ** 2 for r in returns), ZERO) / Decimal(len(returns) - 1)
    # Decimal has no sqrt for our purposes here; the float hop is confined to
    # this one statistic, which is never used for money.
    daily_sd = Decimal(str(sqrt(float(variance))))
    return (daily_sd * Decimal(str(sqrt(float(TRADING_DAYS_PER_YEAR)))) * Decimal("100")).quantize(
        Decimal("0.01")
    )


def pct_below_52w_high(bars: Sequence[Bar]) -> Decimal | None:
    """How far the last close sits below the highest high of the last year."""
    if not bars:
        return None
    window = bars[-252:] if len(bars) > 252 else bars
    high = max(bar.high for bar in window)
    if high <= ZERO:
        return None
    return pct(high - bars[-1].close, high)


def compute(symbol: str, bars: Sequence[Bar]) -> Indicators:
    """Build the full indicator set for *symbol* from daily *bars*.

    Bars must be in ascending date order. Missing history yields ``None``
    fields rather than an error: a recently listed ETF has no 200-day
    average, and the agent is told so explicitly.
    """
    closes = [bar.close for bar in bars]
    return Indicators(
        symbol=symbol,
        sma_20=sma(closes, 20),
        sma_50=sma(closes, 50),
        sma_200=sma(closes, 200),
        rsi_14=rsi(closes, 14),
        volatility_30d_pct=realised_volatility_pct(closes, 30),
        pct_below_52w_high=pct_below_52w_high(bars),
        last_close=closes[-1] if closes else None,
    )
