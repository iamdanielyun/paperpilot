"""Freeze the demo account into static JSON for the GitHub Pages build.

The Pages site is static, so the SPA needs its data as files it can fetch.
These are the same serializers the live API uses, rendered to disk — not a
second, parallel set of shapes that could drift from the API. If a serializer
changes, the export changes with it.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from rest_framework.renderers import JSONRenderer

from apps.accounts.questionnaire import as_dicts
from apps.agent.models import AgentRun
from apps.agent.serializers import AgentRunDetailSerializer, AgentRunListSerializer
from apps.brokerage.models import Account, Order
from apps.brokerage.serializers import (
    AccountSerializer,
    OrderSerializer,
    PortfolioSnapshotSerializer,
)
from apps.evals.models import EvalRun
from apps.market.models import Ticker

DEFAULT_OUT = Path(__file__).resolve().parents[4].parent / "frontend" / "public" / "demo"


def render(data: Any) -> bytes:
    """Render through DRF so Decimals and dates match the live API exactly."""
    return JSONRenderer().render(data)


def last_prices(account: Account) -> dict[str, Decimal]:
    """Closing prices from the account's most recent end-of-day snapshot."""
    latest = account.snapshots.order_by("-date").first()
    if not latest:
        return {}
    return {row["symbol"]: Decimal(str(row["price"])) for row in latest.positions}


class Command(BaseCommand):
    help = "Write the demo account to static JSON the Pages build serves."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--out", default=str(DEFAULT_OUT))
        parser.add_argument("--account", type=int, default=0)

    def handle(self, *args: Any, **options: Any) -> None:
        out = Path(options["out"])
        out.mkdir(parents=True, exist_ok=True)

        queryset = (
            Account.objects.filter(pk=options["account"])
            if options["account"]
            else Account.objects.filter(is_demo=True)
        )
        accounts = list(queryset.select_related("risk_profile"))
        if not accounts:
            raise CommandError("No demo account found. Run `manage.py seed_demo` first.")

        # The live API fills this from the quote cache. Here it comes from the
        # last end-of-day snapshot, so the exported equity, drawdown and P&L
        # agree with the prices the export also ships in quotes.json.
        prices = last_prices(accounts[0])

        written: list[tuple[str, int]] = []

        def write(name: str, payload: Any) -> None:
            body = render(payload)
            (out / name).write_bytes(body)
            written.append((name, len(body)))

        write(
            "accounts.json",
            AccountSerializer(accounts, many=True, context={"prices": prices}).data,
        )
        write("questionnaire.json", as_dicts())

        tickers = Ticker.objects.active()
        write(
            "universe.json",
            [
                {
                    "symbol": ticker.symbol,
                    "name": ticker.name,
                    "kind": ticker.kind,
                    "sector": ticker.sector,
                    "sector_label": ticker.get_sector_display(),
                    "is_large_cap": ticker.is_large_cap,
                    "split_pending_on": ticker.split_pending_on,
                }
                for ticker in tickers
            ],
        )

        runs: list[AgentRun] = []
        for account in accounts:
            write(
                f"snapshots-{account.id}.json",
                PortfolioSnapshotSerializer(account.snapshots.order_by("date"), many=True).data,
            )
            orders = (
                Order.objects.filter(account=account)
                .select_related("ticker", "fill")
                .order_by("-created_at")
            )
            write(f"orders-{account.id}.json", OrderSerializer(orders, many=True).data)
            runs.extend(
                AgentRun.objects.filter(account=account)
                .select_related("risk_profile")
                .order_by("-scheduled_for")
            )

        write("runs.json", AgentRunListSerializer(runs, many=True).data)
        # One file per run rather than one big index: transcripts are the bulk
        # of the export, and opening a single run should not pull every other
        # run's transcript down with it.
        for run in runs:
            write(f"run-{run.id}.json", AgentRunDetailSerializer(run).data)

        # The last prices the demo saw, so the dashboard has something to show.
        latest = accounts[0].snapshots.order_by("-date").first()
        as_of = f"{latest.date}T21:00:00Z" if latest else None
        write(
            "quotes.json",
            {
                "market_open": False,
                "quotes": [
                    {
                        "symbol": symbol,
                        "bid": str(price),
                        "ask": str(price),
                        "last": str(price),
                        "prev_close": str(price),
                        "as_of": as_of,
                    }
                    for symbol, price in sorted(prices.items())
                ],
                "unavailable": [],
            },
        )

        eval_run = EvalRun.objects.order_by("-started_at").first()
        write("eval-summary.json", eval_run.summary if eval_run else None)

        total = sum(size for _, size in written)
        for name, size in written:
            if name.startswith("run-") and name != "runs.json":
                continue
            self.stdout.write(f"  {name:<28} {size / 1024:7.1f} kB")
        run_bytes = sum(size for name, size in written if name.startswith("run-"))
        self.stdout.write(f"  {len(runs)} run transcripts   {run_bytes / 1024:7.1f} kB")
        self.stdout.write(
            self.style.SUCCESS(f"Wrote {len(written)} files ({total / 1024:.0f} kB) to {out}")
        )

        manifest = {
            "generated_from": "manage.py export_demo",
            "accounts": [account.id for account in accounts],
            "runs": len(runs),
            "files": dict(written),
        }
        (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
