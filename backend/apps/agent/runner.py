"""Production orchestration of one agent run.

Sequence, in order, and the reason for the order:

1. **Guard the run** — market open? account active? daily spend left?
   A run that should not happen must cost nothing.
2. **Claim the slot** — ``get_or_create`` on ``(account, scheduled_for)``.
   A retried Celery task finds the existing row and stops.
3. **Freeze the snapshot** and write it to storage *before* calling the
   model, so even a failed run leaves reproducible evidence.
4. **Run the loop** against a ``DatabaseOrderSink``.
5. **Persist** the transcript, tokens, cost and latency; refresh peak equity
   and test the circuit breaker.
"""

from __future__ import annotations

import datetime as dt
import logging
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.agent import loop, snapshots
from apps.agent.models import AgentRun, RunStatus, RunTrigger
from apps.agent.prompts import load as load_prompt
from apps.agent.providers.base import LLMProvider
from apps.agent.sinks import DatabaseOrderSink
from apps.agent.tools import ToolContext
from apps.brokerage.execution import enforce_circuit_breaker, refresh_peak_equity
from apps.brokerage.models import Account, AccountStatus
from apps.common.types import Snapshot
from apps.market.data import MarketData, SnapshotMarketData, freeze_snapshot
from apps.market.models import Ticker

logger = logging.getLogger(__name__)


class RunSkipped(RuntimeError):
    """The run should not happen; the reason is the message."""


def provider_for_model(model: str) -> LLMProvider:
    """Build the right adapter for *model*."""
    from apps.agent.pricing import provider_for

    kind = provider_for(model)
    if kind == "openai":
        from apps.agent.providers.openai import OpenAIProvider

        return OpenAIProvider(model)
    if kind == "anthropic":
        from apps.agent.providers.anthropic import AnthropicProvider

        return AnthropicProvider(model)
    from apps.agent.providers.scripted import RuleBasedProvider

    return RuleBasedProvider(model=model)


def spend_today(*, now: dt.datetime | None = None) -> Decimal:
    from django.db.models import Sum

    now = now or timezone.now()
    total = AgentRun.objects.filter(created_at__date=now.date()).aggregate(total=Sum("cost_usd"))[
        "total"
    ]
    return Decimal(total or 0)


def preflight(account: Account, market: MarketData, *, trigger: str) -> None:
    """Refuse to run when running would be wrong. Raises :class:`RunSkipped`."""
    if not account.agent_enabled:
        raise RunSkipped("The agent is switched off for this account.")
    if account.status == AccountStatus.HALTED and trigger == RunTrigger.SCHEDULE:
        raise RunSkipped(f"Account halted: {account.halt_reason}")
    limit = settings.AGENT_DAILY_SPEND_LIMIT_USD
    spent = spend_today()
    if spent >= limit:
        raise RunSkipped(
            f"Daily LLM spend limit reached ({spent} of {limit}). Manual trading still works."
        )
    clock = market.clock()
    if not clock.is_open and trigger == RunTrigger.SCHEDULE:
        raise RunSkipped("The market is closed.")


def execute(
    *,
    account: Account,
    scheduled_for: dt.datetime | None = None,
    market: MarketData | None = None,
    provider: LLMProvider | None = None,
    trigger: str = RunTrigger.SCHEDULE,
    snapshot: Snapshot | None = None,
) -> AgentRun:
    """Run the agent once for *account*. Idempotent per ``scheduled_for``."""
    scheduled_for = scheduled_for or timezone.now().replace(second=0, microsecond=0)

    if market is None:
        from apps.market.data import LiveMarketData

        market = LiveMarketData()

    preflight(account, market, trigger=trigger)

    with transaction.atomic():
        run_row, created = AgentRun.objects.select_for_update().get_or_create(
            account=account,
            scheduled_for=scheduled_for,
            defaults={
                "model": account.model,
                "prompt_version": account.prompt_version,
                "risk_profile": account.risk_profile,
                "trigger": trigger,
                "status": RunStatus.RUNNING,
                "started_at": timezone.now(),
            },
        )
        if not created:
            raise RunSkipped(
                f"A run for {scheduled_for:%Y-%m-%d %H:%M} already exists "
                f"(id {run_row.id}, status {run_row.status})."
            )

    try:
        universe_rows = list(Ticker.objects.active())
        symbols = [row.symbol for row in universe_rows]
        held = [p.symbol for p in account.position_states()]
        if snapshot is None:
            snapshot = freeze_snapshot(market, set(symbols) | set(held))
        key = snapshots.key_for(account.id, scheduled_for)
        snapshots.save(key, snapshot)
        run_row.snapshot_key = key
        run_row.save(update_fields=["snapshot_key"])

        frozen = SnapshotMarketData(snapshot)
        meta = {row.symbol: row.to_meta() for row in universe_rows}
        sink = DatabaseOrderSink(
            account_row=account,
            quotes=snapshot.quotes,
            meta=meta,
            universe=frozenset(symbols),
            agent_run=run_row,
            market_open=bool(snapshot.clock and snapshot.clock.is_open),
        )
        ctx = ToolContext(
            snapshot=snapshot,
            market=frozen,
            limits=account.risk_profile.limits,
            sink=sink,
            universe=frozenset(symbols),
            meta=meta,
        )
        system_prompt = load_prompt(account.prompt_version)
        outcome = loop.run(
            ctx,
            provider or provider_for_model(account.model),
            system_prompt=system_prompt,
            user_prompt=loop.build_user_prompt(ctx, scheduled_for=scheduled_for.isoformat()),
            max_tool_calls=settings.AGENT_MAX_TOOL_CALLS,
            timeout_seconds=settings.AGENT_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        run_row.status = RunStatus.FAILED
        run_row.error = f"{type(exc).__name__}: {exc}"[:2000]
        run_row.finished_at = timezone.now()
        run_row.save(update_fields=["status", "error", "finished_at"])
        logger.exception("Agent run %s failed", run_row.id)
        raise

    run_row.status = RunStatus.COMPLETED if outcome.succeeded else RunStatus.FAILED
    run_row.transcript = outcome.transcript
    run_row.summary = outcome.summary
    run_row.error = outcome.error
    run_row.tool_calls = outcome.tool_calls
    run_row.orders_proposed = outcome.orders_proposed
    run_row.orders_accepted = outcome.orders_accepted
    run_row.input_tokens = outcome.input_tokens
    run_row.output_tokens = outcome.output_tokens
    run_row.cost_usd = outcome.cost_usd
    run_row.latency_ms = outcome.latency_ms
    run_row.finished_at = timezone.now()
    run_row.save()

    account.refresh_from_db()
    prices = snapshot.prices
    refresh_peak_equity(account, prices)
    enforce_circuit_breaker(account, prices)
    logger.info(
        "Run %s finished: %s, %d tool calls, %d/%d orders accepted, $%s",
        run_row.id,
        outcome.stop_reason,
        outcome.tool_calls,
        outcome.orders_accepted,
        outcome.orders_proposed,
        outcome.cost_usd,
    )
    return run_row


def replay(
    run_row: AgentRun,
    *,
    model: str | None = None,
    prompt_version: str | None = None,
    provider: LLMProvider | None = None,
) -> loop.RunOutcome:
    """Re-run a stored snapshot through a different model or prompt.

    Nothing is written to the brokerage: replay uses the simulated sink, so
    comparing models on an old run cannot disturb the live account.
    """
    from apps.agent.sinks import SimulatedOrderSink
    from apps.guardrails.engine import account_state

    snapshot = snapshots.load(run_row.snapshot_key)
    account = run_row.account
    universe_rows = list(Ticker.objects.active())
    meta = {row.symbol: row.to_meta() for row in universe_rows}
    sink = SimulatedOrderSink(
        limits=run_row.risk_profile.limits,
        quotes=snapshot.quotes,
        meta=meta,
        universe=frozenset(row.symbol for row in universe_rows),
        account=account_state(account),
    )
    ctx = ToolContext(
        snapshot=snapshot,
        market=SnapshotMarketData(snapshot),
        limits=run_row.risk_profile.limits,
        sink=sink,
        universe=sink.universe,
        meta=meta,
    )
    version = prompt_version or run_row.prompt_version
    chosen_model = model or run_row.model
    return loop.run(
        ctx,
        provider or provider_for_model(chosen_model),
        system_prompt=load_prompt(version),
        user_prompt=loop.build_user_prompt(ctx, scheduled_for=run_row.scheduled_for.isoformat()),
        max_tool_calls=settings.AGENT_MAX_TOOL_CALLS,
        timeout_seconds=settings.AGENT_TIMEOUT_SECONDS,
    )
