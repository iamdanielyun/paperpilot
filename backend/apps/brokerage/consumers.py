"""WebSocket for one account's dashboard.

Pushes three kinds of message: ``quotes.update`` from the stream worker,
``order.filled`` from the execution layer, and ``run.progress`` from the
agent task. Authentication rides on the session or the token the SPA
already holds; an anonymous socket is closed rather than silently idle.
"""

from __future__ import annotations

import logging
from typing import Any

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

logger = logging.getLogger(__name__)

QUOTES_GROUP = "quotes"


class AccountConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self) -> None:
        self.account_id = int(self.scope["url_route"]["kwargs"]["account_id"])
        user = self.scope.get("user")
        if user is None or not user.is_authenticated:
            await self.close(code=4401)
            return
        if not await self._owns_account(user, self.account_id):
            await self.close(code=4403)
            return
        self.group_name = f"account.{self.account_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.channel_layer.group_add(QUOTES_GROUP, self.channel_name)
        await self.accept()
        await self.send_json({"type": "connected", "account_id": self.account_id})

    async def disconnect(self, code: int) -> None:
        group = getattr(self, "group_name", None)
        if group:
            await self.channel_layer.group_discard(group, self.channel_name)
            await self.channel_layer.group_discard(QUOTES_GROUP, self.channel_name)

    async def receive_json(self, content: dict[str, Any], **kwargs: Any) -> None:
        # The socket is push-only; a ping keeps intermediaries from idling it out.
        if content.get("type") == "ping":
            await self.send_json({"type": "pong"})

    # -- group handlers ---------------------------------------------------
    async def quotes_update(self, event: dict[str, Any]) -> None:
        await self.send_json({"type": "quotes", "quotes": event["quotes"]})

    async def order_filled(self, event: dict[str, Any]) -> None:
        await self.send_json({**event, "type": "fill"})

    async def run_progress(self, event: dict[str, Any]) -> None:
        await self.send_json({**event, "type": "run_progress"})

    @staticmethod
    @database_sync_to_async
    def _owns_account(user, account_id: int) -> bool:
        from apps.brokerage.models import Account

        return Account.objects.filter(id=account_id, user=user).exists()
