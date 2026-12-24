from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import serializers

from apps.accounts.models import RiskProfile
from apps.accounts.questionnaire import InvalidAnswers, validate


class RiskProfileSerializer(serializers.ModelSerializer):
    tier_display = serializers.CharField(source="get_tier_display", read_only=True)

    class Meta:
        model = RiskProfile
        fields = (
            "id",
            "version",
            "tier",
            "tier_display",
            "risk_score",
            "answers",
            "max_position_pct",
            "max_positions",
            "min_cash_pct",
            "instrument_policy",
            "max_trades_per_run",
            "max_daily_turnover_pct",
            "drawdown_stop_pct",
            "included_sectors",
            "excluded_sectors",
            "manually_edited",
            "created_at",
        )
        read_only_fields = fields


class AnswersSerializer(serializers.Serializer):
    """Questionnaire submission. Scoring happens in code, not in the model."""

    answers = serializers.DictField()

    def validate_answers(self, value: dict[str, Any]) -> dict[str, Any]:
        try:
            validate(value)
        except InvalidAnswers as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return value


class ProfileEditSerializer(serializers.Serializer):
    """Hand edits to the limits. Each edit writes a new profile version.

    Loosening a limit is allowed — it is the user's account — but it is
    recorded, and the UI warns that the scored defaults no longer apply.
    """

    max_position_pct = serializers.DecimalField(
        max_digits=6,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
    )
    max_positions = serializers.IntegerField(required=False, min_value=1, max_value=30)
    min_cash_pct = serializers.DecimalField(
        max_digits=6,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
    )
    instrument_policy = serializers.ChoiceField(
        choices=["etfs_only", "etfs_and_large_caps", "any_listed"], required=False
    )
    max_trades_per_run = serializers.IntegerField(required=False, min_value=0, max_value=20)
    max_daily_turnover_pct = serializers.DecimalField(
        max_digits=6, decimal_places=2, required=False, min_value=Decimal("0")
    )
    drawdown_stop_pct = serializers.DecimalField(
        max_digits=6,
        decimal_places=2,
        required=False,
        min_value=Decimal("1"),
        max_value=Decimal("100"),
    )
    included_sectors = serializers.ListField(child=serializers.CharField(), required=False)
    excluded_sectors = serializers.ListField(child=serializers.CharField(), required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if not attrs:
            raise serializers.ValidationError("Provide at least one limit to change.")
        included = set(attrs.get("included_sectors") or [])
        excluded = set(attrs.get("excluded_sectors") or [])
        if included & excluded:
            raise serializers.ValidationError(
                f"Sectors cannot be both included and excluded: {sorted(included & excluded)}"
            )
        return attrs
