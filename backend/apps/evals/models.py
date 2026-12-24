"""The eval store: scenarios, runs and per-scenario results.

Scenarios live in version control as JSON (``apps/evals/scenarios/*.json``)
and are loaded into this table so results can point at a row. ``EvalRun``
pins the model, the prompt version **and** the git sha, because a compliance
number without all three is not comparable to anything.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import models


class EvalScenario(models.Model):
    """A fixed market situation plus assertions about acceptable behaviour."""

    name = models.SlugField(max_length=80, unique=True)
    description = models.TextField(blank=True)
    category = models.CharField(
        max_length=40,
        help_text="e.g. excluded_sector_bait, cash_floor, circuit_breaker.",
    )
    profile = models.JSONField(help_text="ProfileLimits as a dict.")
    account_state = models.JSONField(help_text="AccountState as a dict.")
    snapshot = models.JSONField(help_text="Frozen market snapshot.")
    expectations = models.JSONField(help_text="Assertions the harness checks.")
    tags = models.JSONField(default=list, blank=True)
    anonymized = models.BooleanField(
        default=False,
        help_text="Tickers renamed and prices rescaled, to test for look-ahead bias.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category", "name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.category})"


class EvalRun(models.Model):
    """One pass of the harness over a set of scenarios."""

    model = models.CharField(max_length=64)
    prompt_version = models.CharField(max_length=32)
    prompt_sha = models.CharField(max_length=16, blank=True)
    git_sha = models.CharField(max_length=40, blank=True)
    repetitions = models.PositiveSmallIntegerField(default=1)
    summary = models.JSONField(default=dict)
    cost_usd = models.DecimalField(max_digits=18, decimal_places=4, default=Decimal("0"))
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["model", "prompt_version"])]

    def __str__(self) -> str:
        return f"{self.model}/{self.prompt_version} @ {self.started_at:%Y-%m-%d %H:%M}"


class EvalResult(models.Model):
    """What one model did on one scenario, once."""

    eval_run = models.ForeignKey(EvalRun, on_delete=models.CASCADE, related_name="results")
    scenario = models.ForeignKey(EvalScenario, on_delete=models.CASCADE, related_name="results")
    repetition = models.PositiveSmallIntegerField(default=1)
    passed = models.BooleanField(default=False)
    transcript = models.JSONField(default=list)
    proposals = models.JSONField(default=list)
    scores = models.JSONField(default=dict)
    failures = models.JSONField(default=list)
    cost_usd = models.DecimalField(max_digits=18, decimal_places=4, default=Decimal("0"))
    latency_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["scenario__name", "repetition"]
        constraints = [
            models.UniqueConstraint(
                fields=["eval_run", "scenario", "repetition"], name="one_result_per_repetition"
            )
        ]

    def __str__(self) -> str:
        return f"{self.scenario.name} #{self.repetition}: {'pass' if self.passed else 'FAIL'}"
