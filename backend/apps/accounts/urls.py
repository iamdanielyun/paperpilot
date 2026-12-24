from __future__ import annotations

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.accounts.views import RiskProfileViewSet, questionnaire

# No trailing slashes: the API surface in the plan is /accounts/{id}/orders,
# and a redirect would break cross-origin POSTs from the SPA.
router = DefaultRouter(trailing_slash=False)
router.register("profiles", RiskProfileViewSet, basename="profile")

urlpatterns = [
    path("questionnaire", questionnaire, name="questionnaire"),
    path("", include(router.urls)),
]
