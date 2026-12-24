from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.agent.models import AgentRun
from apps.guardrails.models import GuardrailEvent


class GuardrailEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = GuardrailEvent
        fields = ("id", "rule", "passed", "message", "proposed", "attempt", "order", "created_at")


class AgentRunListSerializer(serializers.ModelSerializer):
    """Light payload for the run list; the transcript is big."""

    orders_filled = serializers.SerializerMethodField()

    class Meta:
        model = AgentRun
        fields = (
            "id",
            "model",
            "prompt_version",
            "scheduled_for",
            "trigger",
            "status",
            "summary",
            "tool_calls",
            "orders_proposed",
            "orders_accepted",
            "orders_filled",
            "input_tokens",
            "output_tokens",
            "cost_usd",
            "latency_ms",
            "created_at",
            "finished_at",
        )

    def get_orders_filled(self, obj: AgentRun) -> int:
        return obj.orders.filter(status="filled").count()


class AgentRunDetailSerializer(AgentRunListSerializer):
    """Everything behind one decision: transcript, guardrails, orders."""

    guardrail_events = GuardrailEventSerializer(many=True, read_only=True)
    orders = serializers.SerializerMethodField()
    first_attempt_compliance = serializers.FloatField(read_only=True)

    class Meta(AgentRunListSerializer.Meta):
        fields = (  # type: ignore[assignment]  # widening the parent's tuple
            *AgentRunListSerializer.Meta.fields,
            "transcript",
            "snapshot_key",
            "error",
            "guardrail_events",
            "orders",
            "first_attempt_compliance",
            "risk_profile",
        )

    def get_orders(self, obj: AgentRun) -> Any:
        from apps.brokerage.serializers import OrderSerializer

        return OrderSerializer(
            obj.orders.select_related("ticker", "fill").order_by("created_at"), many=True
        ).data


class TriggerRunSerializer(serializers.Serializer):
    scheduled_for = serializers.DateTimeField(required=False)
