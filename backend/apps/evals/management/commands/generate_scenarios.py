"""Rewrite the scenario JSON files from apps/evals/generate.py."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from apps.evals.generate import write_all


class Command(BaseCommand):
    help = "Generate the eval scenario suite as JSON files."

    def handle(self, *args: Any, **options: Any) -> None:
        count = write_all()
        self.stdout.write(self.style.SUCCESS(f"Wrote {count} scenarios."))
