"""Load the tradable universe from apps/market/universe.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand

from apps.market.models import Ticker


class Command(BaseCommand):
    help = "Create or update the tradable universe (idempotent)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--path",
            default=str(Path(__file__).resolve().parents[2] / "universe.json"),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        rows = json.loads(Path(options["path"]).read_text())
        created = updated = 0
        for row in rows:
            _, was_created = Ticker.objects.update_or_create(
                symbol=row["symbol"],
                defaults={
                    "name": row["name"],
                    "kind": row["kind"],
                    "sector": row["sector"],
                    "is_large_cap": row.get("is_large_cap", False),
                    "active": True,
                },
            )
            created += was_created
            updated += not was_created
        self.stdout.write(
            self.style.SUCCESS(f"Universe seeded: {created} created, {updated} updated.")
        )
