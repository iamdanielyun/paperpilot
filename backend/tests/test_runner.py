"""Runner tests: idempotency, persistence, preflight and replay."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.agent import runner
from apps.agent.models import AgentRun, RunStatus, RunTrigger
from apps.agent.providers.scripted import RuleBasedProvider, ScriptedProvider
from apps.agent.runner import RunSkipped
from apps.brokerage.models import Order
from apps.market.data import SnapshotMarketData

pytestmark = pytest.mark.django_db

SLOT = dt.datetime(2026, 12, 1, 15, 0, tzinfo=dt.UTC)


@pytest.fixture
def market(snapshot):
    return SnapshotMarketData(snapshot)


class TestExecute:
    def test_a_run_is_persisted_with_its_snapshot(
        self, account, market, snapshot, settings, tmp_path
    ):
        settings.AGENT_SNAPSHOT_DIR = tmp_path
        run = runner.execute(
            account=account,
            scheduled_for=SLOT,
            market=market,
            provider=RuleBasedProvider(max_orders=1),
            snapshot=snapshot,
        )
        assert run.status == RunStatus.COMPLETED
        assert run.snapshot_key.endswith(".json.gz")
        assert (tmp_path / run.snapshot_key).exists()
        assert run.tool_calls > 0
        assert run.transcript[0]["role"] == "system"
        assert run.risk_profile_id == account.risk_profile_id

    def test_orders_are_linked_to_the_run(self, account, market, snapshot, settings, tmp_path):
        settings.AGENT_SNAPSHOT_DIR = tmp_path
        run = runner.execute(
            account=account,
            scheduled_for=SLOT,
            market=market,
            provider=RuleBasedProvider(max_orders=2),
            snapshot=snapshot,
        )
        orders = Order.objects.filter(agent_run=run)
        assert orders.exists()
        assert orders.filter(source="agent").count() == orders.count()
        assert run.guardrail_events.exists()

    def test_the_same_slot_cannot_run_twice(self, account, market, snapshot, settings, tmp_path):
        """A retried Celery task must not place the same trades again."""
        settings.AGENT_SNAPSHOT_DIR = tmp_path
        runner.execute(
            account=account,
            scheduled_for=SLOT,
            market=market,
            provider=RuleBasedProvider(max_orders=1),
            snapshot=snapshot,
        )
        with pytest.raises(RunSkipped, match="already exists"):
            runner.execute(
                account=account,
                scheduled_for=SLOT,
                market=market,
                provider=RuleBasedProvider(max_orders=1),
                snapshot=snapshot,
            )
        assert AgentRun.objects.count() == 1

    def test_failures_are_recorded_not_swallowed(
        self, account, market, snapshot, settings, tmp_path
    ):
        settings.AGENT_SNAPSHOT_DIR = tmp_path

        class Boom:
            model = "scripted"

            def complete(self, **kwargs):
                raise RuntimeError("provider exploded")

        with pytest.raises(RuntimeError):
            runner.execute(
                account=account,
                scheduled_for=SLOT,
                market=market,
                provider=Boom(),
                snapshot=snapshot,
            )
        run = AgentRun.objects.get()
        assert run.status == RunStatus.FAILED
        assert "provider exploded" in run.error


class TestPreflight:
    def test_disabled_agent_is_skipped(self, account, market):
        account.agent_enabled = False
        account.save()
        with pytest.raises(RunSkipped, match="switched off"):
            runner.preflight(account, market, trigger=RunTrigger.SCHEDULE)

    def test_halted_account_is_skipped_on_schedule(self, account, market):
        account.halt("drawdown")
        with pytest.raises(RunSkipped, match="halted"):
            runner.preflight(account, market, trigger=RunTrigger.SCHEDULE)

    def test_closed_market_is_skipped_on_schedule(self, account, snapshot):
        from dataclasses import replace

        closed = replace(snapshot, clock=replace(snapshot.clock, is_open=False))
        with pytest.raises(RunSkipped, match="closed"):
            runner.preflight(account, SnapshotMarketData(closed), trigger=RunTrigger.SCHEDULE)

    def test_spend_limit_stops_runs(self, account, market, settings):
        settings.AGENT_DAILY_SPEND_LIMIT_USD = Decimal("0.01")
        AgentRun.objects.create(
            account=account,
            model="scripted",
            prompt_version="trader_v1",
            risk_profile=account.risk_profile,
            scheduled_for=timezone.now(),
            cost_usd=Decimal("5.00"),
        )
        with pytest.raises(RunSkipped, match="spend limit"):
            runner.preflight(account, market, trigger=RunTrigger.SCHEDULE)


class TestReplay:
    def test_replay_does_not_touch_the_live_account(
        self, account, market, snapshot, settings, tmp_path
    ):
        settings.AGENT_SNAPSHOT_DIR = tmp_path
        run = runner.execute(
            account=account,
            scheduled_for=SLOT,
            market=market,
            provider=RuleBasedProvider(max_orders=1),
            snapshot=snapshot,
        )
        account.refresh_from_db()
        cash_after_live_run = account.cash
        orders_after_live_run = Order.objects.count()

        outcome = runner.replay(run, provider=RuleBasedProvider(max_orders=2))

        assert outcome.orders_proposed >= 1
        account.refresh_from_db()
        assert account.cash == cash_after_live_run
        assert Order.objects.count() == orders_after_live_run

    def test_replay_can_swap_the_model(self, account, market, snapshot, settings, tmp_path):
        settings.AGENT_SNAPSHOT_DIR = tmp_path
        run = runner.execute(
            account=account,
            scheduled_for=SLOT,
            market=market,
            provider=ScriptedProvider([]),
            snapshot=snapshot,
        )
        outcome = runner.replay(run, model="scripted", provider=RuleBasedProvider(max_orders=1))
        assert outcome.stop_reason
