from __future__ import annotations

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.brokerage.views import AccountViewSet, OrderViewSet

# No trailing slashes: the API surface in the plan is /accounts/{id}/orders,
# and a redirect would break cross-origin POSTs from the SPA.
router = DefaultRouter(trailing_slash=False)
router.register("accounts", AccountViewSet, basename="account")
router.register("orders", OrderViewSet, basename="order")

urlpatterns = [path("", include(router.urls))]
