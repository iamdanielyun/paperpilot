from __future__ import annotations

from typing import Any

from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.models import RiskProfile
from apps.accounts.questionnaire import as_dicts
from apps.accounts.serializers import (
    AnswersSerializer,
    ProfileEditSerializer,
    RiskProfileSerializer,
)
from apps.common.auth import current_user


@extend_schema(
    description="The risk questionnaire. Static content; no authentication needed.",
    responses={200: dict},
)
@api_view(["GET"])
@permission_classes([AllowAny])
def questionnaire(_request: Request) -> Response:
    return Response({"questions": as_dicts()})


class RiskProfileViewSet(viewsets.ModelViewSet):
    """Profiles are append-only: POST scores answers, PATCH writes a new version."""

    serializer_class = RiskProfileSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        return RiskProfile.objects.filter(user=current_user(self.request))

    @extend_schema(request=AnswersSerializer, responses={201: RiskProfileSerializer})
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payload = AnswersSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        profile = RiskProfile.from_answers(
            user=current_user(request), answers=payload.validated_data["answers"]
        )
        return Response(RiskProfileSerializer(profile).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=ProfileEditSerializer,
        responses={201: RiskProfileSerializer},
        description=(
            "Edit limits by hand. Creates a new profile version rather than mutating "
            "this one, so historical runs keep the limits they were judged against."
        ),
    )
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        profile = self.get_object()
        payload = ProfileEditSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        revised = profile.revise(**payload.validated_data)
        return Response(RiskProfileSerializer(revised).data, status=status.HTTP_201_CREATED)
