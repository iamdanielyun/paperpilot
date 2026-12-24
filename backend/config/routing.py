from __future__ import annotations

from django.urls import path

from apps.brokerage.consumers import AccountConsumer

websocket_urlpatterns = [
    path("ws/accounts/<int:account_id>", AccountConsumer.as_asgi()),
]
