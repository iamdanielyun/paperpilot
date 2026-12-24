"""Build a deterministic demo account with a history worth looking at.

The public GitHub Pages site has no backend, so it ships a frozen export of
this account. That export has to show what the project is actually about: an
equity curve against SPY, agent runs with real transcripts, and guardrail
decisions. All of it is generated offline from a seeded RNG, so the demo is
reproducible and never touches a market-data vendor.
"""

from __future__ import annotations

import datetime as dt
import random
from decimal import Decimal
from typing import Any

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import RiskProfile
from apps.agent import runner
from apps.agent.models import AgentRun
from apps.agent.providers.scripted import RuleBasedProvider
from apps.brokerage import execution
from apps.brokerage.models import Account, Fill, LedgerEntry, Order
from apps.common.money import money
from apps.common.types import MarketClock, Quote, Snapshot
from apps.evals.builder import synthesise_bars, universe_meta
from apps.guardrails.models import GuardrailEvent
from apps.market import indicators as indicator_lib
from apps.market.data import SnapshotMarketData
from apps.market.models import Ticker

DEMO_USERNAME = "demo"
SEED = 20261224

# Rough recent levels, so the demo's prices are not absurd on sight. Anything
# not listed gets a plausible invented level; none of this is market data.
ANCHORS = {
    "SPY": Decimal("598.00"),
    "QQQ": Decimal("521.00"),
    "IWM": Decimal("242.00"),
    "BND": Decimal("73.50"),
}


def weekdays(count: int, *, end: dt.date) -> list[dt.date]:
    days: list[dt.date] = []
    cursor = end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= dt.timedelta(days=1)
    return sorted(days)


def price_paths(symbols: list[str], sessions: int, rng: random.Random) -> dict[str, list[Decimal]]:
    """A plausible path per symbol: a small drift plus daily noise.

    Not a market model — just something that produces a readable chart and
    sensible indicators. Each symbol gets its own drift so the sector ETFs do
    not move as one block.
    """
    paths: dict[str, list[Decimal]] = {}
    for symbol in symbols:
        start = ANCHORS.get(symbol, money(Decimal(str(round(rng.uniform(28, 420), 2)))))
        drift = Decimal(str(round(rng.uniform(-0.0006, 0.0014), 6)))
        sigma = rng.uniform(0.004, 0.013)
        series = [money(start)]
        for _ in range(sessions - 1):
            shock = Decimal(str(round(rng.gauss(0, sigma), 5)))
            series.append(money(max(series[-1] * (Decimal("1") + drift + shock), Decimal("1"))))
        paths[symbol] = series
    return paths


def snapshot_for(
    day: dt.date, index: int, paths: dict[str, list[Decimal]], meta: dict[str, Any]
) -> Snapshot:
    """A frozen market view for one session, built from the price paths."""
    taken_at = dt.datetime.combine(day, dt.time(14, 3), tzinfo=dt.UTC)
    quotes: dict[str, Quote] = {}
    bars: dict[str, tuple] = {}
    indicators = {}
    for symbol, series in paths.items():
        last = series[index]
        prev = series[max(index - 1, 0)]
        half = money(last * Decimal("0.0001"))
        quotes[symbol] = Quote(
            symbol=symbol,
            bid=money(last - half),
            ask=money(last + half),
            last=last,
            prev_close=prev,
            as_of=taken_at,
        )
        # Indicators need a year of history and the generated path is shorter,
        # so pad behind it with a synthetic series ending at the same price.
        direction = "up" if last > prev else "down" if last < prev else "flat"
        symbol_bars = synthesise_bars(last=last, direction=direction, wobble="normal")
        bars[symbol] = symbol_bars
        indicators[symbol] = indicator_lib.compute(symbol, symbol_bars)

    clock = MarketClock(
        timestamp=taken_at,
        is_open=True,
        next_open=dt.datetime.combine(day + dt.timedelta(days=1), dt.time(14, 30), tzinfo=dt.UTC),
        next_close=dt.datetime.combine(day, dt.time(21, 0), tzinfo=dt.UTC),
    )
    return Snapshot(
        taken_at=taken_at,
        quotes=quotes,
        bars=bars,
        indicators=indicators,
        meta=meta,
        clock=clock,
    )


def backdate(run: AgentRun, when: dt.datetime) -> None:
    """Move a seeded run and its rows back to the session it belongs to.

    ``created_at`` is ``auto_now_add``, so without this every seeded row would
    carry today's date. That is not just cosmetic: the daily-turnover
    guardrail sums fills by ``created_at__date``, so 45 sessions seeded in one
    process would look like one enormous trading day and every run after the
    second would be rejected for breaching the turnover limit.
    """
    orders = Order.objects.filter(agent_run=run)
    order_ids = list(orders.values_list("id", flat=True))
    AgentRun.objects.filter(pk=run.pk).update(created_at=when, started_at=when, finished_at=when)
    orders.update(created_at=when, updated_at=when)
    Fill.objects.filter(order_id__in=order_ids).update(created_at=when)
    LedgerEntry.objects.filter(order_id__in=order_ids).update(created_at=when)
    GuardrailEvent.objects.filter(agent_run=run).update(created_at=when)


class Command(BaseCommand):
    help = "Create (or rebuild) the demo account, its history and its agent runs."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--reset", action="store_true", help="Delete the existing demo first.")
        parser.add_argument("--days", type=int, default=45)
        parser.add_argument("--model", default="scripted")

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        rng = random.Random(SEED)
        user_model = get_user_model()

        if options["reset"]:
            Account.objects.filter(is_demo=True).delete()
            user_model.objects.filter(username=DEMO_USERNAME).delete()
            self.stdout.write("Removed the previous demo account.")

        if not Ticker.objects.exists():
            self.stderr.write("No tickers. Run `manage.py seed_universe` first.")
            return

        user, _ = user_model.objects.get_or_create(
            username=DEMO_USERNAME, defaults={"is_active": False}
        )
        user.set_unusable_password()
        user.save(update_fields=["password"])

        profile = RiskProfile.from_answers(
            user=user,
            answers={
                "horizon": "3_10y",
                "drawdown_reaction": "hold",
                "goal": "balanced",
                "max_loss": "20pct",
                "instruments": "etfs_and_large_caps",
                "excluded_sectors": ["energy"],
            },
        )

        account = Account.objects.create(
            user=user,
            name="Demo — moderate profile",
            risk_profile=profile,
            model=options["model"],
            prompt_version="trader_v1",
            starting_cash=money(Decimal("100000")),
            cash=money(Decimal("0")),
            peak_equity=money(Decimal("100000")),
            is_demo=True,
        )
        execution.deposit(account, money(Decimal("100000")), memo="Demo opening balance")
        account.refresh_from_db()

        symbols = sorted(Ticker.objects.active().symbols())
        sessions = options["days"]
        days = weekdays(sessions, end=timezone.now().date() - dt.timedelta(days=1))
        paths = price_paths(symbols, sessions, rng)
        meta = universe_meta()
        provider = RuleBasedProvider(max_orders=2)  # stateless across runs

        runs = 0
        for index, day in enumerate(days):
            snapshot = snapshot_for(day, index, paths, meta)
            prices = {symbol: quote.last for symbol, quote in snapshot.quotes.items()}

            # The agent decides every other session, which keeps the decision
            # log readable while still exercising the loop repeatedly.
            if index >= 2 and index % 2 == 0:
                try:
                    run = runner.execute(
                        account=account,
                        scheduled_for=snapshot.taken_at,
                        market=SnapshotMarketData(snapshot),
                        provider=provider,
                        trigger="schedule",
                        snapshot=snapshot,
                    )
                    backdate(run, snapshot.taken_at)
                    runs += 1
                except runner.RunSkipped as exc:
                    self.stdout.write(f"  {day}: skipped ({exc})")

            account.refresh_from_db()
            execution.take_snapshot(account, prices, on=day, spy_close=prices.get("SPY"))

        account.refresh_from_db()
        final = {symbol: series[-1] for symbol, series in paths.items()}
        self.stdout.write(
            self.style.SUCCESS(
                f"Demo account {account.id}: {runs} agent runs over {len(days)} sessions, "
                f"equity {account.equity(final)}, "
                f"{account.open_positions().count()} open positions."
            )
        )
