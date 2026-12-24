"""Bridge between Django models and the pure checks in ``checks.py``.

The split is the point: ``checks.py`` knows nothing about the database, so
the eval harness can run the identical rules against a frozen scenario,
while this module assembles the same ``CheckContext`` from live rows.
"""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings

from apps.common.types import AccountState, ProposedOrder, Quote, SymbolMeta
from apps.guardrails.checks import CheckContext, CheckResult, check_order, failures
from apps.guardrails.models import GuardrailEvent


def account_state(account, *, trades_this_run: int = 0) -> AccountState:
    """Snapshot an :class:`~apps.brokerage.models.Account` as a value object."""
    return AccountState(
        cash=account.cash,
        positions=account.position_states(),
        peak_equity=account.peak_equity,
        trades_this_run=trades_this_run,
        turnover_today=account.turnover_today(),
        starting_cash=account.starting_cash,
    )


def build_context(
    *,
    account,
    proposed: ProposedOrder,
    quotes: dict[str, Quote],
    meta: dict[str, SymbolMeta],
    universe: frozenset[str],
    trades_this_run: int = 0,
    state: AccountState | None = None,
) -> CheckContext:
    from apps.brokerage.models import AccountStatus

    prices: dict[str, Decimal] = {symbol: quote.last for symbol, quote in quotes.items()}
    resolved_state = state or account_state(account, trades_this_run=trades_this_run)
    # Held symbols missing from the snapshot are valued at cost by
    # AccountState.equity; fill them in so weight maths stays honest.
    for position in resolved_state.positions:
        prices.setdefault(position.symbol, position.avg_cost)
    return CheckContext(
        order=proposed,
        limits=account.risk_profile.limits,
        account=resolved_state,
        quote=quotes.get(proposed.symbol),
        meta=meta.get(proposed.symbol),
        prices=prices,
        universe=universe,
        limit_price_tolerance_pct=settings.LIMIT_PRICE_SANITY_PCT,
        account_halted=account.status == AccountStatus.HALTED,
    )


def evaluate(ctx: CheckContext) -> tuple[bool, list[CheckResult]]:
    """Run the rules. Returns ``(approved, all results)``."""
    results = check_order(ctx)
    return (not failures(results)), results


def record(
    *,
    account,
    proposed: ProposedOrder,
    results: list[CheckResult],
    agent_run=None,
    order=None,
    attempt: int = 1,
) -> list[GuardrailEvent]:
    """Persist every check result for this proposal."""
    payload = proposed.to_dict()
    return GuardrailEvent.objects.bulk_create(
        [
            GuardrailEvent(
                account=account,
                agent_run=agent_run,
                order=order,
                proposed=payload,
                rule=result.rule,
                passed=result.passed,
                message=result.message,
                attempt=attempt,
            )
            for result in results
        ]
    )
