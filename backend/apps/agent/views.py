from __future__ import annotations

from typing import Any

from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from apps.agent.models import AgentRun, RunTrigger
from apps.agent.serializers import AgentRunDetailSerializer, AgentRunListSerializer
from apps.common.auth import current_user


class AgentRunViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [IsAuthenticated]
    throttle_scope = None

    def get_queryset(self):
        queryset = AgentRun.objects.filter(account__user=current_user(self.request)).select_related(
            "account", "risk_profile"
        )
        account_id = self.request.query_params.get("account")
        if account_id:
            queryset = queryset.filter(account_id=account_id)
        return queryset

    def get_serializer_class(self):
        if self.action == "retrieve":
            return AgentRunDetailSerializer
        return AgentRunListSerializer

    @extend_schema(
        responses={202: AgentRunListSerializer},
        description=(
            "Trigger a run now. Rate-limited to 10 a day: each run costs tokens. "
            "Runs asynchronously; poll the run list for the result."
        ),
    )
    @action(
        detail=False,
        methods=["post"],
        url_path=r"trigger/(?P<account_id>\d+)",
        throttle_scope="agent_run_trigger",
    )
    def trigger(self, request: Request, account_id: str, *args: Any, **kwargs: Any) -> Response:
        from apps.brokerage.models import Account

        account = Account.objects.filter(id=account_id, user=current_user(request)).first()
        if account is None:
            return Response({"detail": "No such account."}, status=status.HTTP_404_NOT_FOUND)

        from apps.agent.tasks import run_agent_task

        scheduled_for = timezone.now().replace(second=0, microsecond=0)
        task = run_agent_task.delay(
            account_id=account.id,
            scheduled_for=scheduled_for.isoformat(),
            trigger=RunTrigger.MANUAL,
        )
        return Response(
            {
                "queued": True,
                "task_id": getattr(task, "id", None),
                "scheduled_for": scheduled_for.isoformat(),
            },
            status=status.HTTP_202_ACCEPTED,
        )
