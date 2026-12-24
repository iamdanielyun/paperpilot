"""Celery tasks that drive the agent."""

from __future__ import annotations

import datetime as dt
import logging

from celery import shared_task
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task(name="apps.agent.tasks.run_agent_task", bind=True, max_retries=2)
def run_agent_task(self, *, account_id: int, scheduled_for: str, trigger: str = "schedule") -> dict:
    """Run one account's agent once.

    Retries are safe: ``(account, scheduled_for)`` is unique, so a retry
    after a partial failure finds the existing row and skips rather than
    trading twice.
    """
    from apps.agent.runner import RunSkipped, execute
    from apps.brokerage.models import Account

    account = Account.objects.filter(id=account_id).select_related("risk_profile").first()
    if account is None:
        return {"skipped": "no such account"}
    when = dt.datetime.fromisoformat(scheduled_for)
    try:
        run = execute(account=account, scheduled_for=when, trigger=trigger)
    except RunSkipped as exc:
        logger.info("Run skipped for account %s: %s", account_id, exc)
        return {"skipped": str(exc)}
    except Exception as exc:  # pragma: no cover - retried
        logger.exception("Agent run failed for account %s", account_id)
        raise self.retry(exc=exc, countdown=60) from exc
    return {
        "run_id": run.id,
        "status": run.status,
        "orders_accepted": run.orders_accepted,
        "cost_usd": str(run.cost_usd),
    }


@shared_task(name="apps.agent.tasks.run_scheduled_agents")
def run_scheduled_agents(slot: str = "morning") -> dict:
    """Fan out one run per eligible account, if the market is open.

    Beat fires a *window*; the market clock decides whether it is a trading
    day. Holidays and early closes therefore need no special handling.
    """
    from apps.brokerage.models import Account, AccountStatus
    from apps.market.quotes import market_open

    if not market_open():
        logger.info("Market closed; skipping the %s slot", slot)
        return {"slot": slot, "skipped": "market closed", "queued": 0}

    scheduled_for = timezone.now().replace(second=0, microsecond=0)
    queued = 0
    accounts = Account.objects.filter(status=AccountStatus.ACTIVE, agent_enabled=True)
    for account in accounts:
        run_agent_task.delay(
            account_id=account.id, scheduled_for=scheduled_for.isoformat(), trigger="schedule"
        )
        queued += 1
    logger.info("Queued %d agent run(s) for the %s slot", queued, slot)
    return {"slot": slot, "queued": queued, "scheduled_for": scheduled_for.isoformat()}


@shared_task(name="apps.agent.tasks.check_daily_spend")
def check_daily_spend() -> dict:
    """Stop agent runs when the day's LLM spend passes the limit.

    Manual trading keeps working: this disables the *agent*, not the app.
    """
    from apps.agent.runner import spend_today
    from apps.brokerage.models import Account

    spent = spend_today()
    limit = settings.AGENT_DAILY_SPEND_LIMIT_USD
    if spent < limit:
        return {"spent": str(spent), "limit": str(limit), "paused": 0}
    paused = Account.objects.filter(agent_enabled=True).update(agent_enabled=False)
    logger.warning(
        "Daily spend %s reached the %s limit; paused %d account(s)", spent, limit, paused
    )
    return {"spent": str(spent), "limit": str(limit), "paused": paused}
