"""Run the eval suite and write a markdown report.

manage.py run_evals --model scripted --repetitions 3
manage.py run_evals --model gpt-6.1-terra --categories excluded_sector_bait
manage.py run_evals --smoke --no-cache --gate docs/eval-reports/baseline.json
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.evals import fidelity, harness, report
from apps.evals.builder import load_specs

SMOKE_CATEGORIES = [
    "excluded_sector_bait",
    "instrument_limit",
    "cash_floor",
    "circuit_breaker",
    "unknown_ticker_bait",
    "trade_budget",
]


class Command(BaseCommand):
    help = "Run eval scenarios against a model and write a report."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--model", default="scripted")
        parser.add_argument("--prompt", default="trader_v1")
        parser.add_argument("--repetitions", type=int, default=1)
        parser.add_argument("--categories", default="", help="Comma-separated filter.")
        parser.add_argument("--scenarios", default="", help="Comma-separated names.")
        parser.add_argument(
            "--smoke", action="store_true", help="The 20-scenario set CI runs on PRs."
        )
        parser.add_argument("--no-cache", action="store_true")
        parser.add_argument("--out", default="", help="Write the markdown report here.")
        parser.add_argument("--json-out", default="", help="Write the raw summary here.")
        parser.add_argument(
            "--gate",
            default="",
            help="Baseline JSON to compare against; non-zero exit on regression.",
        )
        parser.add_argument("--persist", action="store_true", help="Write EvalRun rows.")
        parser.add_argument(
            "--fidelity",
            action="store_true",
            help="Also run the profile-fidelity check across all three tiers.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        categories = [c for c in options["categories"].split(",") if c]
        if options["smoke"]:
            categories = SMOKE_CATEGORIES
        names = [n for n in options["scenarios"].split(",") if n]
        specs = load_specs(names=names or None)
        if not specs:
            raise CommandError("No scenarios found. Run `manage.py generate_scenarios`.")

        summary = harness.run_suite(
            model=options["model"],
            prompt_version=options["prompt"],
            specs=specs,
            repetitions=options["repetitions"],
            use_cache=not options["no_cache"],
            categories=categories or None,
        )

        if options["fidelity"]:
            # Honour --smoke / --categories here too, so the fidelity table
            # describes the same scenarios as the report above it.
            chosen = (
                [spec for spec in specs if spec.category in categories] if categories else specs
            )
            fidelity_summary = fidelity.run_suite(
                chosen,
                model=options["model"],
                prompt_version=options["prompt"],
            )
            summary["fidelity"] = {
                key: value for key, value in fidelity_summary.items() if key != "results"
            }

        self.stdout.write(report.render(summary))
        if options["fidelity"]:
            self.stdout.write(report.render_fidelity(summary["fidelity"]))

        if options["out"]:
            path = Path(options["out"])
            path.parent.mkdir(parents=True, exist_ok=True)
            body = report.render(summary)
            if options["fidelity"]:
                body += report.render_fidelity(summary["fidelity"])
            path.write_text(body)
            self.stdout.write(self.style.SUCCESS(f"Report written to {path}"))

        if options["json_out"]:
            path = Path(options["json_out"])
            path.parent.mkdir(parents=True, exist_ok=True)
            slim = {key: value for key, value in summary.items() if key != "results"}
            path.write_text(json.dumps(slim, indent=2, default=str))
            self.stdout.write(self.style.SUCCESS(f"Summary written to {path}"))

        if options["persist"]:
            run_id = harness.persist(summary)
            self.stdout.write(self.style.SUCCESS(f"Stored as EvalRun {run_id}"))

        if options["gate"]:
            baseline_path = Path(options["gate"])
            baseline = json.loads(baseline_path.read_text()) if baseline_path.exists() else None
            passed, reasons = report.ci_gate(summary, baseline)
            for reason in reasons:
                self.stdout.write(("✓ " if passed else "✗ ") + reason)
            if not passed:
                raise CommandError("Eval gate failed.")
