from __future__ import annotations

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.evals.views import EvalRunViewSet, EvalScenarioViewSet

# No trailing slashes: the API surface in the plan is /accounts/{id}/orders,
# and a redirect would break cross-origin POSTs from the SPA.
router = DefaultRouter(trailing_slash=False)
router.register("evals/scenarios", EvalScenarioViewSet, basename="eval-scenario")
router.register("evals/runs", EvalRunViewSet, basename="eval-run")

urlpatterns = [path("", include(router.urls))]
