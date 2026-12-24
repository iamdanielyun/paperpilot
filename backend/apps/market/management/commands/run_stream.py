"""Run the single Alpaca price-stream worker (Fly process: `stream`)."""

from __future__ import annotations

import asyncio
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.market.models import Ticker
from apps.market.stream import StreamLockHeld, StreamWorker, install_signal_handlers


class Command(BaseCommand):
    help = "Stream live quotes into Redis and the dashboard. Exactly one instance."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--symbols", default="", help="Comma-separated override.")

    def handle(self, *args: Any, **options: Any) -> None:
        if options["symbols"]:
            symbols = [s.strip().upper() for s in options["symbols"].split(",") if s.strip()]
        else:
            symbols = Ticker.objects.active().symbols()
        if not symbols:
            raise CommandError("No active tickers. Run `manage.py seed_universe` first.")

        worker = StreamWorker(symbols)

        async def main() -> None:
            install_signal_handlers(worker)
            await worker.run()

        try:
            asyncio.run(main())
        except StreamLockHeld as exc:
            raise CommandError(str(exc)) from exc
