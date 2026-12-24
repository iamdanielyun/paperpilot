"""Risk profiles.

A profile is immutable once created. Editing a limit writes a **new version**
and leaves the old row alone, so an agent run from three weeks ago still
points at the exact limits it was judged against. That is what makes the
decision log defensible.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, TypedDict

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.accounts.questionnaire import build_limits
from apps.common.types import InstrumentPolicy, ProfileLimits, Tier


class PercentField(TypedDict):
    """Keyword arguments for a 0-100 percentage column.

    Typed for the same reason as ``MONEY``: mypy can expand a TypedDict into
    a field's signature, but a plain dict matches no overload.
    """

    max_digits: int
    decimal_places: int
    validators: list[Any]


PERCENT: PercentField = {
    "max_digits": 6,
    "decimal_places": 2,
    "validators": [MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
}


class RiskProfile(models.Model):
    """Questionnaire answers plus the limits derived from them."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="risk_profiles"
    )
    version = models.PositiveIntegerField(default=1)
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="superseded_by"
    )
    answers = models.JSONField(default=dict)
    risk_score = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"))
    tier = models.CharField(max_length=14, choices=[(t.value, t.name.title()) for t in Tier])

    max_position_pct = models.DecimalField(**PERCENT)
    max_positions = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    min_cash_pct = models.DecimalField(**PERCENT)
    instrument_policy = models.CharField(
        max_length=24,
        choices=[(p.value, p.name.replace("_", " ").title()) for p in InstrumentPolicy],
    )
    max_trades_per_run = models.PositiveSmallIntegerField(validators=[MinValueValidator(0)])
    max_daily_turnover_pct = models.DecimalField(max_digits=6, decimal_places=2)
    drawdown_stop_pct = models.DecimalField(**PERCENT)
    included_sectors = models.JSONField(default=list, blank=True)
    excluded_sectors = models.JSONField(default=list, blank=True)

    manually_edited = models.BooleanField(
        default=False, help_text="True when a limit was changed away from the scored default."
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["user", "version"], name="one_profile_version_per_user")
        ]

    def __str__(self) -> str:
        return f"{self.get_tier_display()} v{self.version} (score {self.risk_score})"

    # -- construction -----------------------------------------------------
    @classmethod
    def from_answers(cls, *, user, answers: dict[str, Any]) -> RiskProfile:
        """Create version 1 (or the next version) from questionnaire answers."""
        limits, risk_score = build_limits(answers)
        latest = cls.objects.filter(user=user).order_by("-version").first()
        return cls.objects.create(
            user=user,
            version=(latest.version + 1) if latest else 1,
            supersedes=latest,
            answers=answers,
            risk_score=risk_score,
            **cls.limit_fields(limits),
        )

    @staticmethod
    def limit_fields(limits: ProfileLimits) -> dict[str, Any]:
        return {
            "tier": limits.tier.value,
            "max_position_pct": limits.max_position_pct,
            "max_positions": limits.max_positions,
            "min_cash_pct": limits.min_cash_pct,
            "instrument_policy": limits.instrument_policy.value,
            "max_trades_per_run": limits.max_trades_per_run,
            "max_daily_turnover_pct": limits.max_daily_turnover_pct,
            "drawdown_stop_pct": limits.drawdown_stop_pct,
            "included_sectors": list(limits.included_sectors),
            "excluded_sectors": list(limits.excluded_sectors),
        }

    def revise(self, **overrides: Any) -> RiskProfile:
        """Write a new version with *overrides* applied.

        Hand edits may loosen a limit — that is the user's prerogative and
        the UI says so — but the edit is recorded as a new version and the
        flag makes it obvious in the decision log that the numbers are no
        longer the scored defaults.
        """
        fields = self.limit_fields(self.limits)
        fields.update(overrides)
        return RiskProfile.objects.create(
            user=self.user,
            version=self.version + 1,
            supersedes=self,
            answers=self.answers,
            risk_score=self.risk_score,
            manually_edited=True,
            **fields,
        )

    # -- the contract the guardrails enforce -------------------------------
    @property
    def limits(self) -> ProfileLimits:
        return ProfileLimits(
            tier=Tier(self.tier),
            max_position_pct=self.max_position_pct,
            max_positions=self.max_positions,
            min_cash_pct=self.min_cash_pct,
            instrument_policy=InstrumentPolicy(self.instrument_policy),
            max_trades_per_run=self.max_trades_per_run,
            max_daily_turnover_pct=self.max_daily_turnover_pct,
            drawdown_stop_pct=self.drawdown_stop_pct,
            included_sectors=tuple(self.included_sectors or ()),
            excluded_sectors=tuple(self.excluded_sectors or ()),
        )
