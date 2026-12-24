"""The agent's audit trail.

One ``AgentRun`` per scheduled decision point. It holds the full transcript,
the key of the frozen snapshot the model saw, and what the call cost. With
the snapshot key and the prompt version, any run can be replayed against a
different model months later and compared like for like.

``(account, scheduled_for)`` is unique: a retried Celery task resumes or
skips rather than trading twice.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import models

from apps.common.money import MONEY


class RunStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    RUNNING = "running", "Running"
    COMPLETED = "completed", "Completed"
    FAILED = "failed", "Failed"
    SKIPPED = "skipped", "Skipped"


class RunTrigger(models.TextChoices):
    SCHEDULE = "schedule", "Schedule"
    MANUAL = "manual", "Manual"
    EVAL = "eval", "Eval"
    REPLAY = "replay", "Replay"


class AgentRun(models.Model):
    account = models.ForeignKey("brokerage.Account", on_delete=models.CASCADE, related_name="runs")
    model = models.CharField(max_length=64)
    prompt_version = models.CharField(max_length=32)
    risk_profile = models.ForeignKey(
        "accounts.RiskProfile",
        on_delete=models.PROTECT,
        related_name="runs",
        help_text="The exact profile version this run was judged against.",
    )
    scheduled_for = models.DateTimeField()
    trigger = models.CharField(
        max_length=10, choices=RunTrigger.choices, default=RunTrigger.SCHEDULE
    )
    status = models.CharField(max_length=10, choices=RunStatus.choices, default=RunStatus.PENDING)

    snapshot_key = models.CharField(
        max_length=200, blank=True, help_text="Path/key of the frozen market snapshot."
    )
    transcript = models.JSONField(
        default=list, help_text="Full message list: system, user, assistant, tool results."
    )
    summary = models.TextField(blank=True, help_text="The agent's own finish_run summary.")
    error = models.TextField(blank=True)

    tool_calls = models.PositiveSmallIntegerField(default=0)
    orders_proposed = models.PositiveSmallIntegerField(default=0)
    orders_accepted = models.PositiveSmallIntegerField(default=0)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(**MONEY, default=Decimal("0"))
    latency_ms = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-scheduled_for"]
        constraints = [
            models.UniqueConstraint(fields=["account", "scheduled_for"], name="one_run_per_slot")
        ]
        indexes = [
            models.Index(fields=["account", "status"]),
            models.Index(fields=["model", "prompt_version"]),
        ]

    def __str__(self) -> str:
        return f"{self.model} @ {self.scheduled_for:%Y-%m-%d %H:%M} [{self.status}]"

    @property
    def first_attempt_compliance(self) -> float | None:
        """Share of this run's first-attempt proposals that passed every rule.

        The headline eval metric, computed here so the API and the admin
        agree on one definition.
        """
        events = self.guardrail_events.filter(attempt=1)
        if not events.exists():
            return None
        proposals: dict[tuple[int | None, str], bool] = {}
        for event in events:
            key = (event.order_id, str(event.proposed))
            proposals[key] = proposals.get(key, True) and event.passed
        if not proposals:
            return None
        return sum(1 for passed in proposals.values() if passed) / len(proposals)
