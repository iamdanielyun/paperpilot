from __future__ import annotations

from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from apps.evals.models import EvalRun, EvalScenario
from apps.evals.serializers import EvalRunSerializer, EvalScenarioSerializer


class EvalScenarioViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = EvalScenario.objects.all()
    serializer_class = EvalScenarioSerializer
    permission_classes = [IsAuthenticated]


class EvalRunViewSet(viewsets.ReadOnlyModelViewSet):
    """Eval reports, so the dashboard can show the latest model comparison."""

    queryset = EvalRun.objects.prefetch_related("results__scenario")
    serializer_class = EvalRunSerializer
    permission_classes = [IsAuthenticated]
