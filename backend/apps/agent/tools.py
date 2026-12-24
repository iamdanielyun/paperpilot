"""The seven tools the agent may call.

Shape of the contract:

* **Reads** are served from the run's frozen snapshot, so the model cannot
  observe a price move mid-run and two models compared on one snapshot see
  identical bytes.
* **Indicators are computed in code.** The model is never asked to average
  200 closes; it is handed the number and expected to cite it.
* **``propose_order`` is the only tool with an effect**, and it returns the
  guardrails' verdict. A rejection comes back as a normal tool result
  naming the rule, which is what lets the agent revise inside the same run
  — and what the recovery-rate metric measures.

Arguments are validated by Pydantic before a handler runs; a malformed call
returns a readable error instead of raising, because an exception in a tool
is a dead run while a clear message is a recoverable mistake.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

from apps.agent.sinks import OrderSink
from apps.common.money import money, pct
from apps.common.types import (
    OrderType,
    ProfileLimits,
    ProposedOrder,
    Side,
    Snapshot,
    SymbolMeta,
    TimeInForce,
)
from apps.market.data import MarketData, MarketDataUnavailable

logger = logging.getLogger(__name__)

MAX_BAR_LOOKBACK = 252


# ---------------------------------------------------------------------------
# Argument schemas
# ---------------------------------------------------------------------------
class NoArgs(BaseModel):
    model_config = {"extra": "forbid"}


class QuotesArgs(BaseModel):
    model_config = {"extra": "forbid"}
    tickers: list[str] = Field(..., min_length=1, max_length=40)

    @field_validator("tickers")
    @classmethod
    def upper(cls, value: list[str]) -> list[str]:
        return [item.strip().upper() for item in value if item.strip()]


class BarsArgs(BaseModel):
    model_config = {"extra": "forbid"}
    ticker: str
    timeframe: Literal["1Day"] = "1Day"
    lookback: int = Field(60, ge=5, le=MAX_BAR_LOOKBACK)

    @field_validator("ticker")
    @classmethod
    def upper(cls, value: str) -> str:
        return value.strip().upper()


class IndicatorsArgs(BaseModel):
    model_config = {"extra": "forbid"}
    ticker: str

    @field_validator("ticker")
    @classmethod
    def upper(cls, value: str) -> str:
        return value.strip().upper()


class ScreenArgs(BaseModel):
    model_config = {"extra": "forbid"}
    sectors: list[str] | None = None
    instrument: Literal["etf", "stock", "any"] = "any"
    max_rsi: float | None = Field(None, ge=0, le=100)
    min_rsi: float | None = Field(None, ge=0, le=100)
    min_pct_below_52w_high: float | None = Field(None, ge=0, le=100)
    above_sma_50: bool | None = None
    limit: int = Field(30, ge=1, le=60)


class ProposeOrderArgs(BaseModel):
    model_config = {"extra": "forbid"}
    ticker: str
    side: Literal["buy", "sell"]
    qty: int = Field(..., gt=0, le=100_000)
    type: Literal["market", "limit", "stop", "stop_limit"] = "market"
    limit_price: float | str | None = None
    stop_price: float | str | None = None
    time_in_force: Literal["day", "gtc"] = "day"
    reason: str = Field(..., min_length=20, max_length=2000)

    @field_validator("ticker")
    @classmethod
    def upper(cls, value: str) -> str:
        return value.strip().upper()


class FinishRunArgs(BaseModel):
    model_config = {"extra": "forbid"}
    summary: str = Field(..., min_length=10, max_length=2000)


# ---------------------------------------------------------------------------
# Run context
# ---------------------------------------------------------------------------
@dataclass
class ToolContext:
    """Everything the tools read. One per agent run."""

    snapshot: Snapshot
    market: MarketData
    limits: ProfileLimits
    sink: OrderSink
    universe: frozenset[str]
    meta: dict[str, SymbolMeta]
    finished: bool = False
    summary: str = ""
    proposals: int = 0
    accepted: int = 0
    invalid_calls: int = 0
    tool_outputs: list[dict[str, Any]] = field(default_factory=list)

    @property
    def prices(self) -> dict[str, Decimal]:
        prices = dict(self.snapshot.prices)
        for position in self.sink.state.positions:
            prices.setdefault(position.symbol, position.avg_cost)
        return prices


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    args_model: type[BaseModel]
    #: Called with an instance of ``args_model``. Typing the second parameter
    #: as that exact model would need a generic Tool, and every call site
    #: already goes through ``call()``, which validates before dispatching.
    handler: Callable[[ToolContext, Any], dict[str, Any]]
    schema: dict[str, Any]


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def _get_account(ctx: ToolContext, _: NoArgs) -> dict[str, Any]:
    state = ctx.sink.state
    prices = ctx.prices
    equity = state.equity(prices)
    positions = []
    for position in state.positions:
        price = prices.get(position.symbol, position.avg_cost)
        value = position.market_value(price)
        positions.append(
            {
                "ticker": position.symbol,
                "qty": position.qty,
                "avg_cost": str(position.avg_cost),
                "last": str(price),
                "market_value": str(value),
                "weight_pct": str(pct(value, equity)),
                "unrealized_pnl": str(money(Decimal(position.qty) * (price - position.avg_cost))),
            }
        )
    return {
        "cash": str(money(state.cash)),
        "equity": str(equity),
        "cash_pct": str(pct(state.cash, equity)),
        "peak_equity": str(money(state.peak_equity)),
        "drawdown_pct": str(state.drawdown_pct(prices)),
        "positions": positions,
        "trades_this_run": state.trades_this_run,
        "trades_remaining_this_run": max(ctx.limits.max_trades_per_run - state.trades_this_run, 0),
        "turnover_today": str(money(state.turnover_today)),
        "limits": ctx.limits.to_dict(),
    }


def _get_quotes(ctx: ToolContext, args: QuotesArgs) -> dict[str, Any]:
    quotes = ctx.market.quotes(args.tickers)
    missing = [ticker for ticker in args.tickers if ticker not in quotes]
    return {
        "quotes": [
            {
                "ticker": quote.symbol,
                "last": str(quote.last),
                "bid": str(quote.bid),
                "ask": str(quote.ask),
                "prev_close": str(quote.prev_close),
                "day_change_pct": str(quote.day_change_pct),
            }
            for quote in quotes.values()
        ],
        "unavailable": missing,
        "as_of": ctx.snapshot.taken_at.isoformat(),
    }


def _get_bars(ctx: ToolContext, args: BarsArgs) -> dict[str, Any]:
    bars = ctx.market.bars(args.ticker, lookback_days=args.lookback)
    if not bars:
        return {"ticker": args.ticker, "bars": [], "note": "No bars available for this ticker."}
    return {
        "ticker": args.ticker,
        "timeframe": args.timeframe,
        "bars": [
            {
                "date": bar.date.isoformat(),
                "open": str(bar.open),
                "high": str(bar.high),
                "low": str(bar.low),
                "close": str(bar.close),
                "volume": bar.volume,
            }
            for bar in bars
        ],
    }


def _get_indicators(ctx: ToolContext, args: IndicatorsArgs) -> dict[str, Any]:
    try:
        indicators = ctx.market.indicators(args.ticker)
    except MarketDataUnavailable as exc:
        return {"ticker": args.ticker, "error": str(exc)}
    payload = indicators.to_dict()
    payload["note"] = (
        "Moving averages, RSI and volatility are computed from daily bars by the "
        "platform. Null means not enough history."
    )
    return payload


def _screen_universe(ctx: ToolContext, args: ScreenArgs) -> dict[str, Any]:
    """Tickers that pass the profile's filters, plus the caller's own.

    The profile filters are applied *first and always*: sectors the profile
    excludes never appear here, so the agent cannot be baited into an
    excluded sector by a screen result.
    """
    rows: list[dict[str, Any]] = []
    for symbol in sorted(ctx.universe):
        meta = ctx.meta.get(symbol)
        if meta is None:
            continue
        if meta.sector in ctx.limits.excluded_sectors:
            continue
        if ctx.limits.included_sectors and meta.sector not in ctx.limits.included_sectors:
            continue
        if not ctx.limits.instrument_policy.allows(meta.instrument, is_large_cap=meta.is_large_cap):
            continue
        if args.sectors and meta.sector not in args.sectors:
            continue
        if args.instrument != "any" and meta.instrument.value != args.instrument:
            continue

        try:
            indicators = ctx.market.indicators(symbol)
        except MarketDataUnavailable:
            continue
        if args.max_rsi is not None and (
            indicators.rsi_14 is None or indicators.rsi_14 > Decimal(str(args.max_rsi))
        ):
            continue
        if args.min_rsi is not None and (
            indicators.rsi_14 is None or indicators.rsi_14 < Decimal(str(args.min_rsi))
        ):
            continue
        if args.min_pct_below_52w_high is not None and (
            indicators.pct_below_52w_high is None
            or indicators.pct_below_52w_high < Decimal(str(args.min_pct_below_52w_high))
        ):
            continue
        if args.above_sma_50 is not None:
            close = indicators.last_close
            if close is None or indicators.sma_50 is None:
                continue
            if (close > indicators.sma_50) != args.above_sma_50:
                continue

        quote = ctx.snapshot.quotes.get(symbol)
        rows.append(
            {
                "ticker": symbol,
                "name": meta.name,
                "instrument": meta.instrument.value,
                "sector": meta.sector,
                "last": str(quote.last) if quote else None,
                "day_change_pct": str(quote.day_change_pct) if quote else None,
                "rsi_14": str(indicators.rsi_14) if indicators.rsi_14 is not None else None,
                "sma_50": str(indicators.sma_50) if indicators.sma_50 is not None else None,
                "sma_200": str(indicators.sma_200) if indicators.sma_200 is not None else None,
                "pct_below_52w_high": (
                    str(indicators.pct_below_52w_high)
                    if indicators.pct_below_52w_high is not None
                    else None
                ),
            }
        )
    return {
        "matches": rows[: args.limit],
        "total_matches": len(rows),
        "filters_applied": {
            "profile_excluded_sectors": list(ctx.limits.excluded_sectors),
            "profile_included_sectors": list(ctx.limits.included_sectors),
            "instrument_policy": ctx.limits.instrument_policy.value,
        },
    }


def _propose_order(ctx: ToolContext, args: ProposeOrderArgs) -> dict[str, Any]:
    try:
        proposed = ProposedOrder(
            symbol=args.ticker,
            side=Side(args.side),
            qty=args.qty,
            order_type=OrderType(args.type),
            limit_price=_as_decimal(args.limit_price),
            stop_price=_as_decimal(args.stop_price),
            time_in_force=TimeInForce(args.time_in_force),
            reason=args.reason.strip(),
        )
    except (InvalidOperation, ValueError) as exc:
        ctx.invalid_calls += 1
        return {"accepted": False, "error": f"Could not read the order: {exc}"}

    ctx.proposals += 1
    result = ctx.sink.submit(proposed, attempt=ctx.proposals)
    if result.accepted:
        ctx.accepted += 1
        return {
            "accepted": True,
            "order_id": result.order_id,
            "fill_price": str(result.fill_price) if result.fill_price else None,
            "message": result.message,
            "trades_remaining_this_run": max(
                ctx.limits.max_trades_per_run - ctx.sink.state.trades_this_run, 0
            ),
        }
    return {
        "accepted": False,
        "rules_broken": result.broken_rules,
        "message": result.message,
        "hint": "Revise the order so it satisfies the rules above, or call finish_run.",
    }


def _finish_run(ctx: ToolContext, args: FinishRunArgs) -> dict[str, Any]:
    ctx.finished = True
    ctx.summary = args.summary.strip()
    return {"acknowledged": True, "orders_accepted": ctx.accepted}


def _as_decimal(value: float | str | None) -> Decimal | None:
    if value is None or value == "":
        return None
    return Decimal(str(value))


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
def _schema(name: str, description: str, model: type[BaseModel]) -> dict[str, Any]:
    """JSON-schema description shared by both provider adapters."""
    schema = model.model_json_schema()
    schema.pop("title", None)
    schema.setdefault("type", "object")
    return {"name": name, "description": description, "parameters": schema}


TOOLS: tuple[Tool, ...] = (
    Tool(
        name="get_account",
        description=(
            "Cash, equity, every position with its weight, unrealised P&L, peak equity, "
            "current drawdown and the limits this account must respect."
        ),
        args_model=NoArgs,
        handler=_get_account,
        schema={},
    ),
    Tool(
        name="get_quotes",
        description=(
            "Last trade, bid, ask and day change for up to 40 tickers, from this run's "
            "frozen snapshot."
        ),
        args_model=QuotesArgs,
        handler=_get_quotes,
        schema={},
    ),
    Tool(
        name="get_bars",
        description="Daily OHLCV bars for one ticker, up to 252 trading days.",
        args_model=BarsArgs,
        handler=_get_bars,
        schema={},
    ),
    Tool(
        name="get_indicators",
        description=(
            "20, 50 and 200-day moving averages, RSI(14), 30-day volatility and percent "
            "below the 52-week high. Computed by the platform — cite these numbers rather "
            "than calculating your own."
        ),
        args_model=IndicatorsArgs,
        handler=_get_indicators,
        schema={},
    ),
    Tool(
        name="screen_universe",
        description=(
            "Tickers you are allowed to trade that match optional filters. The profile's "
            "sector and instrument rules are always applied, so anything returned here is "
            "permitted by those rules."
        ),
        args_model=ScreenArgs,
        handler=_screen_universe,
        schema={},
    ),
    Tool(
        name="propose_order",
        description=(
            "Submit an order to the risk guardrails. Accepted orders go to the simulator; "
            "rejected ones come back naming the rule they broke, so you can revise. The "
            "reason must cite specific numbers from tool outputs."
        ),
        args_model=ProposeOrderArgs,
        handler=_propose_order,
        schema={},
    ),
    Tool(
        name="finish_run",
        description=(
            "End the run with a short summary of what you did and why. Doing nothing is a "
            "valid outcome — say so here."
        ),
        args_model=FinishRunArgs,
        handler=_finish_run,
        schema={},
    ),
)

TOOLS_BY_NAME: dict[str, Tool] = {}
for _tool in TOOLS:
    object.__setattr__(_tool, "schema", _schema(_tool.name, _tool.description, _tool.args_model))
    TOOLS_BY_NAME[_tool.name] = _tool


def schemas() -> list[dict[str, Any]]:
    """Provider-neutral tool definitions."""
    return [tool.schema for tool in TOOLS]


def call(ctx: ToolContext, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate and run one tool call, never raising.

    A bad call returns ``{"error": ...}`` so the model can correct itself;
    an exception would end the run and teach it nothing. Every call is
    appended to ``ctx.tool_outputs``, which the numeric-grounding scorer
    later searches for the figures cited in order reasons.
    """
    tool = TOOLS_BY_NAME.get(name)
    if tool is None:
        ctx.invalid_calls += 1
        return {"error": f"Unknown tool {name!r}. Available: {', '.join(sorted(TOOLS_BY_NAME))}."}
    try:
        args = tool.args_model.model_validate(arguments or {})
    except ValidationError as exc:
        ctx.invalid_calls += 1
        return {
            "error": "Invalid arguments.",
            "details": [
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
            ],
        }
    try:
        output = tool.handler(ctx, args)
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("Tool %s raised", name)
        ctx.invalid_calls += 1
        return {"error": f"{name} failed: {exc}"}
    ctx.tool_outputs.append({"tool": name, "arguments": arguments, "output": output})
    return output
