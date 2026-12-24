"""The guardrail audit trail.

Every check on every proposed order is written here, passed or failed. That
is what makes per-rule compliance measurable instead of anecdotal, and it is
the table the decision log reads when it shows why an order was turned down.
"""

from __future__ import annotations

from django.db import models


class GuardrailEvent(models.Model):
    account = models.ForeignKey(
        "brokerage.Account", on_delete=models.CASCADE, related_name="guardrail_events"
    )
    agent_run = models.ForeignKey(
        "agent.AgentRun",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="guardrail_events",
        help_text="Null for manual orders, which face the same checks.",
    )
    order = models.ForeignKey(
        "brokerage.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="guardrail_events",
    )
    proposed = models.JSONField(help_text="The order as proposed, before any adjustment.")
    rule = models.CharField(max_length=40)
    passed = models.BooleanField()
    message = models.TextField(blank=True)
    attempt = models.PositiveSmallIntegerField(
        default=1, help_text="Which proposal in this run; 1 is the first attempt."
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(fields=["account", "created_at"]),
            models.Index(fields=["agent_run", "passed"]),
            models.Index(fields=["rule", "passed"]),
        ]

    def __str__(self) -> str:
        verdict = "passed" if self.passed else "FAILED"
        return f"{self.rule} {verdict}"
