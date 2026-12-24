from __future__ import annotations

from django.urls import path

from apps.market.views import bars, quotes, universe

urlpatterns = [
    path("market/quotes", quotes, name="market-quotes"),
    path("market/bars/<str:symbol>", bars, name="market-bars"),
    path("market/universe", universe, name="market-universe"),
]
