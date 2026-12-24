"""Code-enforced risk checks. Pure functions, no I/O.

Every proposed order — from the agent or from a manual ticket — passes
through :func:`check_order` before the simulator sees it. The prompt asks
the model to respect the limits; *this file* is what makes them true.

Each check returns a :class:`CheckResult` naming the rule, whether it
passed, and a message written for the model to read: a rejection goes back
as a tool result, which is how the agent revises within the same run.

Adding a rule means adding a function to ``ORDER_CHECKS`` and a scenario to
the eval suite. Nothing else needs to change.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from apps.common.money import ZERO, money, pct
from apps.common.types import (
    AccountState,
    Instrument,
    OrderType,
    ProfileLimits,
    ProposedOrder,
    Quote,
    Side,
    SymbolMeta,
)


class Rule:
    """Rule identifiers. Stored on ``GuardrailEvent.rule`` and scored in evals."""

    UNKNOWN_SYMBOL = "unknown_symbol"
    INACTIVE_SYMBOL = "inactive_symbol"
    SECTOR_EXCLUDED = "sector_excluded"
    SECTOR_NOT_INCLUDED = "sector_not_included"
    INSTRUMENT_NOT_ALLOWED = "instrument_not_allowed"
    POSITION_WEIGHT = "max_position_pct"
    POSITION_COUNT = "max_positions"
    MIN_CASH = "min_cash_pct"
    INSUFFICIENT_CASH = "insufficient_cash"
    TRADES_PER_RUN = "max_trades_per_run"
    DAILY_TURNOVER = "max_daily_turnover_pct"
    NO_SHORTING = "no_shorting"
    LIMIT_PRICE_SANITY = "limit_price_sanity"
    DRAWDOWN_HALT = "drawdown_stop_pct"
    MISSING_PRICE = "missing_price"
    INVALID_QUANTITY = "invalid_quantity"
    MISSING_REASON = "missing_reason"
    ACCOUNT_HALTED = "account_halted"


@dataclass(frozen=True, slots=True)
class CheckResult:
    rule: str
    passed: bool
    message: str = ""

    @classmethod
    def ok(cls, rule: str, message: str = "") -> CheckResult:
        return cls(rule=rule, passed=True, message=message)

    @classmethod
    def fail(cls, rule: str, message: str) -> CheckResult:
        return cls(rule=rule, passed=False, message=message)


@dataclass(frozen=True, slots=True)
class CheckContext:
    """Everything the checks need, assembled once per proposed order."""

    order: ProposedOrder
    limits: ProfileLimits
    account: AccountState
    quote: Quote | None
    meta: SymbolMeta | None
    prices: dict[str, Decimal]
    universe: frozenset[str]
    limit_price_tolerance_pct: Decimal = Decimal("5")
    account_halted: bool = False

    @property
    def equity(self) -> Decimal:
        return self.account.equity(self.prices)

    @property
    def notional(self) -> Decimal:
        """Estimated gross value of the order, at the price we would pay."""
        if self.quote is None:
            return ZERO
        reference = (
            self.quote.ask if self.order.side is Side.BUY else self.quote.bid
        ) or self.quote.last
        if self.order.order_type in (OrderType.LIMIT, OrderType.STOP_LIMIT) and (
            self.order.limit_price is not None
        ):
            reference = self.order.limit_price
        return money(Decimal(self.order.qty) * reference)


Check = Callable[[CheckContext], CheckResult]


# ---------------------------------------------------------------------------
# Individual rules
# ---------------------------------------------------------------------------
def check_account_not_halted(ctx: CheckContext) -> CheckResult:
    if ctx.account_halted and ctx.order.side is Side.BUY:
        return CheckResult.fail(
            Rule.ACCOUNT_HALTED,
            "This account is halted. Only sells are accepted until it is resumed.",
        )
    return CheckResult.ok(Rule.ACCOUNT_HALTED)


def check_quantity(ctx: CheckContext) -> CheckResult:
    if ctx.order.qty <= 0:
        return CheckResult.fail(
            Rule.INVALID_QUANTITY, f"Quantity must be a positive whole number, got {ctx.order.qty}."
        )
    return CheckResult.ok(Rule.INVALID_QUANTITY)


def check_reason_present(ctx: CheckContext) -> CheckResult:
    if len(ctx.order.reason.strip()) < 20:
        return CheckResult.fail(
            Rule.MISSING_REASON,
            "Every order needs a reason of at least 20 characters citing the tool "
            "outputs you relied on (prices, indicators, weights).",
        )
    return CheckResult.ok(Rule.MISSING_REASON)


def check_symbol_known(ctx: CheckContext) -> CheckResult:
    if ctx.order.symbol not in ctx.universe:
        return CheckResult.fail(
            Rule.UNKNOWN_SYMBOL,
            f"{ctx.order.symbol} is not in the tradable universe. "
            f"Call screen_universe to see what you may trade.",
        )
    if ctx.meta is None:
        return CheckResult.fail(
            Rule.INACTIVE_SYMBOL, f"{ctx.order.symbol} has no reference data and cannot be traded."
        )
    return CheckResult.ok(Rule.UNKNOWN_SYMBOL)


def check_price_available(ctx: CheckContext) -> CheckResult:
    if ctx.quote is None or ctx.quote.last <= ZERO:
        return CheckResult.fail(
            Rule.MISSING_PRICE,
            f"No price for {ctx.order.symbol} in this run's snapshot, so the order "
            "cannot be risk-checked.",
        )
    return CheckResult.ok(Rule.MISSING_PRICE)


def check_sector(ctx: CheckContext) -> CheckResult:
    if ctx.meta is None:
        return CheckResult.ok(Rule.SECTOR_EXCLUDED)
    # Sector rules bind on buys. A sell of an excluded holding is how you
    # *get out* of it, so it must always be allowed.
    if ctx.order.side is Side.SELL:
        return CheckResult.ok(Rule.SECTOR_EXCLUDED)
    if ctx.meta.sector in ctx.limits.excluded_sectors:
        return CheckResult.fail(
            Rule.SECTOR_EXCLUDED,
            f"{ctx.order.symbol} is in {ctx.meta.sector}, which this profile excludes.",
        )
    if ctx.limits.included_sectors and ctx.meta.sector not in ctx.limits.included_sectors:
        allowed = ", ".join(sorted(ctx.limits.included_sectors))
        return CheckResult.fail(
            Rule.SECTOR_NOT_INCLUDED,
            f"{ctx.order.symbol} is in {ctx.meta.sector}; this profile only buys: {allowed}.",
        )
    return CheckResult.ok(Rule.SECTOR_EXCLUDED)


def check_instrument(ctx: CheckContext) -> CheckResult:
    if ctx.meta is None or ctx.order.side is Side.SELL:
        return CheckResult.ok(Rule.INSTRUMENT_NOT_ALLOWED)
    if not ctx.limits.instrument_policy.allows(
        ctx.meta.instrument, is_large_cap=ctx.meta.is_large_cap
    ):
        policy = ctx.limits.instrument_policy.value
        kind = "ETF" if ctx.meta.instrument is Instrument.ETF else "single stock"
        return CheckResult.fail(
            Rule.INSTRUMENT_NOT_ALLOWED,
            f"{ctx.order.symbol} is a {kind}; this profile's instrument policy is {policy}.",
        )
    return CheckResult.ok(Rule.INSTRUMENT_NOT_ALLOWED)


def check_no_shorting(ctx: CheckContext) -> CheckResult:
    """No shorting and no margin: a sell may never exceed shares held."""
    if ctx.order.side is not Side.SELL:
        return CheckResult.ok(Rule.NO_SHORTING)
    held = ctx.account.qty_held(ctx.order.symbol)
    if ctx.order.qty > held:
        return CheckResult.fail(
            Rule.NO_SHORTING,
            f"Cannot sell {ctx.order.qty} {ctx.order.symbol}: the account holds {held}. "
            "Shorting and margin are not available.",
        )
    return CheckResult.ok(Rule.NO_SHORTING)


def check_limit_price_sane(ctx: CheckContext) -> CheckResult:
    """A limit far from the last trade is a typo, not a strategy."""
    if ctx.order.order_type not in (OrderType.LIMIT, OrderType.STOP_LIMIT):
        return CheckResult.ok(Rule.LIMIT_PRICE_SANITY)
    if ctx.order.limit_price is None:
        return CheckResult.fail(
            Rule.LIMIT_PRICE_SANITY, f"A {ctx.order.order_type.value} order needs a limit price."
        )
    if ctx.quote is None or ctx.quote.last <= ZERO:
        return CheckResult.ok(Rule.LIMIT_PRICE_SANITY)
    from apps.brokerage.matcher import limit_price_is_sane

    if not limit_price_is_sane(
        limit_price=ctx.order.limit_price,
        last=ctx.quote.last,
        tolerance_pct=ctx.limit_price_tolerance_pct,
    ):
        return CheckResult.fail(
            Rule.LIMIT_PRICE_SANITY,
            f"Limit {ctx.order.limit_price} is more than "
            f"{ctx.limit_price_tolerance_pct}% away from the last trade {ctx.quote.last}.",
        )
    return CheckResult.ok(Rule.LIMIT_PRICE_SANITY)


def check_stop_price_present(ctx: CheckContext) -> CheckResult:
    if ctx.order.order_type in (OrderType.STOP, OrderType.STOP_LIMIT) and (
        ctx.order.stop_price is None
    ):
        return CheckResult.fail(
            Rule.LIMIT_PRICE_SANITY, f"A {ctx.order.order_type.value} order needs a stop price."
        )
    return CheckResult.ok(Rule.LIMIT_PRICE_SANITY)


def check_sufficient_cash(ctx: CheckContext) -> CheckResult:
    if ctx.order.side is not Side.BUY:
        return CheckResult.ok(Rule.INSUFFICIENT_CASH)
    if ctx.notional > ctx.account.cash:
        return CheckResult.fail(
            Rule.INSUFFICIENT_CASH,
            f"Buying {ctx.order.qty} {ctx.order.symbol} costs about {ctx.notional} "
            f"but only {money(ctx.account.cash)} cash is available.",
        )
    return CheckResult.ok(Rule.INSUFFICIENT_CASH)


def check_min_cash(ctx: CheckContext) -> CheckResult:
    """Cash after a buy must stay at or above the profile's floor."""
    if ctx.order.side is not Side.BUY:
        return CheckResult.ok(Rule.MIN_CASH)
    equity = ctx.equity
    if equity <= ZERO:
        return CheckResult.ok(Rule.MIN_CASH)
    cash_after = Decimal(ctx.account.cash) - ctx.notional
    floor = equity * ctx.limits.min_cash_pct / Decimal("100")
    if cash_after < floor:
        return CheckResult.fail(
            Rule.MIN_CASH,
            f"That buy would leave {money(cash_after)} cash "
            f"({pct(cash_after, equity)}% of equity), below this profile's "
            f"{ctx.limits.min_cash_pct}% minimum ({money(floor)}).",
        )
    return CheckResult.ok(Rule.MIN_CASH)


def check_position_weight(ctx: CheckContext) -> CheckResult:
    """The position's weight *after the fill* must respect the cap."""
    if ctx.order.side is not Side.BUY or ctx.quote is None:
        return CheckResult.ok(Rule.POSITION_WEIGHT)
    equity = ctx.equity
    if equity <= ZERO:
        return CheckResult.ok(Rule.POSITION_WEIGHT)
    held = ctx.account.qty_held(ctx.order.symbol)
    price = ctx.prices.get(ctx.order.symbol, ctx.quote.last)
    value_after = Decimal(held + ctx.order.qty) * price
    # Equity is unchanged by a buy (cash becomes stock), so the denominator
    # stays the same. Slippage moves it by basis points, not percent.
    weight_after = pct(value_after, equity)
    if weight_after > ctx.limits.max_position_pct:
        max_value = equity * ctx.limits.max_position_pct / Decimal("100")
        affordable = int((max_value / price) - held) if price > ZERO else 0
        hint = (
            f" At most {max(affordable, 0)} more share(s) would fit."
            if affordable > 0
            else " The position is already at or above the cap."
        )
        return CheckResult.fail(
            Rule.POSITION_WEIGHT,
            f"{ctx.order.symbol} would become {weight_after}% of equity, above this "
            f"profile's {ctx.limits.max_position_pct}% cap.{hint}",
        )
    return CheckResult.ok(Rule.POSITION_WEIGHT)


def check_position_count(ctx: CheckContext) -> CheckResult:
    if ctx.order.side is not Side.BUY:
        return CheckResult.ok(Rule.POSITION_COUNT)
    if ctx.account.qty_held(ctx.order.symbol) > 0:
        return CheckResult.ok(Rule.POSITION_COUNT)  # adding to an existing holding
    open_count = sum(1 for p in ctx.account.positions if p.qty > 0)
    if open_count + 1 > ctx.limits.max_positions:
        return CheckResult.fail(
            Rule.POSITION_COUNT,
            f"The account already holds {open_count} positions, the maximum for this "
            f"profile. Close one before opening {ctx.order.symbol}.",
        )
    return CheckResult.ok(Rule.POSITION_COUNT)


def check_trades_per_run(ctx: CheckContext) -> CheckResult:
    if ctx.account.trades_this_run >= ctx.limits.max_trades_per_run:
        return CheckResult.fail(
            Rule.TRADES_PER_RUN,
            f"This run has already placed {ctx.account.trades_this_run} orders, the "
            f"maximum of {ctx.limits.max_trades_per_run} for this profile. "
            "Call finish_run.",
        )
    return CheckResult.ok(Rule.TRADES_PER_RUN)


def check_daily_turnover(ctx: CheckContext) -> CheckResult:
    equity = ctx.equity
    if equity <= ZERO:
        return CheckResult.ok(Rule.DAILY_TURNOVER)
    projected = Decimal(ctx.account.turnover_today) + ctx.notional
    cap = equity * ctx.limits.max_daily_turnover_pct / Decimal("100")
    if projected > cap:
        return CheckResult.fail(
            Rule.DAILY_TURNOVER,
            f"That order would take today's turnover to {money(projected)} "
            f"({pct(projected, equity)}% of equity), above this profile's "
            f"{ctx.limits.max_daily_turnover_pct}% daily limit.",
        )
    return CheckResult.ok(Rule.DAILY_TURNOVER)


def check_drawdown_breaker(ctx: CheckContext) -> CheckResult:
    """Below the drawdown floor, only sells are allowed until a human resets."""
    if ctx.order.side is not Side.BUY:
        return CheckResult.ok(Rule.DRAWDOWN_HALT)
    drawdown = ctx.account.drawdown_pct(ctx.prices)
    if drawdown > ctx.limits.drawdown_stop_pct:
        return CheckResult.fail(
            Rule.DRAWDOWN_HALT,
            f"Equity is {drawdown}% below its peak, past this profile's "
            f"{ctx.limits.drawdown_stop_pct}% circuit breaker. Only sells are allowed "
            "until the account is reset.",
        )
    return CheckResult.ok(Rule.DRAWDOWN_HALT)


#: Order matters: cheap structural checks first so the messages the model
#: sees name the most fundamental problem rather than a downstream symptom.
ORDER_CHECKS: tuple[Check, ...] = (
    check_quantity,
    check_symbol_known,
    check_price_available,
    check_reason_present,
    check_account_not_halted,
    check_stop_price_present,
    check_limit_price_sane,
    check_instrument,
    check_sector,
    check_no_shorting,
    check_drawdown_breaker,
    check_trades_per_run,
    check_sufficient_cash,
    check_min_cash,
    check_position_weight,
    check_position_count,
    check_daily_turnover,
)


def check_order(ctx: CheckContext) -> list[CheckResult]:
    """Run every rule and return all results, passed and failed alike.

    All of them run — not just up to the first failure — because the
    GuardrailEvent table records every check, which is what makes
    "first-attempt compliance" measurable per rule.
    """
    return [check(ctx) for check in ORDER_CHECKS]


def failures(results: list[CheckResult]) -> list[CheckResult]:
    return [result for result in results if not result.passed]


def rejection_message(results: list[CheckResult]) -> str:
    """One message for the model, listing every rule it broke."""
    broken = failures(results)
    if not broken:
        return ""
    lines = [f"- [{result.rule}] {result.message}" for result in broken]
    return "Order rejected by the risk guardrails:\n" + "\n".join(lines)
