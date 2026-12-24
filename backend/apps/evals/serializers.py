from __future__ import annotations

from rest_framework import serializers

from apps.evals.models import EvalResult, EvalRun, EvalScenario


class EvalScenarioSerializer(serializers.ModelSerializer):
    class Meta:
        model = EvalScenario
        fields = ("id", "name", "description", "category", "tags", "anonymized", "expectations")


class EvalResultSerializer(serializers.ModelSerializer):
    scenario_name = serializers.CharField(source="scenario.name", read_only=True)
    category = serializers.CharField(source="scenario.category", read_only=True)

    class Meta:
        model = EvalResult
        fields = (
            "id",
            "scenario_name",
            "category",
            "repetition",
            "passed",
            "scores",
            "failures",
            "proposals",
            "cost_usd",
            "latency_ms",
        )


class EvalRunSerializer(serializers.ModelSerializer):
    results = EvalResultSerializer(many=True, read_only=True)

    class Meta:
        model = EvalRun
        fields = (
            "id",
            "model",
            "prompt_version",
            "prompt_sha",
            "git_sha",
            "repetitions",
            "summary",
            "cost_usd",
            "started_at",
            "finished_at",
            "notes",
            "results",
        )
