"""Account, order and snapshot endpoints.

Two things every view here honours:

* **Scoping.** Every queryset is filtered to ``request.user``. There is no
  endpoint that takes an account id on trust.
* **One code path for orders.** A manual ticket goes through
  ``execution.place_order`` exactly like an agent proposal, so the
  guardrails cannot be bypassed from the UI.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.models import RiskProfile
from apps.brokerage import execution
from apps.brokerage.models import Account, Order, OrderSource, PortfolioSnapshot
from apps.brokerage.serializers import (
    AccountCreateSerializer,
    AccountSerializer,
    LedgerEntrySerializer,
    OrderCreateSerializer,
    OrderSerializer,
    PortfolioSnapshotSerializer,
)
from apps.common.auth import current_user
from apps.common.types import OrderType, ProposedOrder, Side, TimeInForce
from apps.market.models import Ticker
from apps.market.quotes import current_quotes, market_open


class AccountViewSet(viewsets.ModelViewSet):
    serializer_class = AccountSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "head", "options"]
    # Declared so individual @action routes may override it; ScopedRateThrottle
    # treats None as "no limit".
    throttle_scope = None

    def get_queryset(self):
        return (
            Account.objects.filter(user=current_user(self.request))
            .select_related("risk_profile")
            .prefetch_related("positions__ticker")
        )

    def get_serializer_context(self) -> dict[str, Any]:
        context = super().get_serializer_context()
        context["prices"] = self._prices()
        return context

    def _prices(self) -> dict[str, Decimal]:
        """Last price per symbol, from the quote cache with a snapshot fallback."""
        symbols = set(Ticker.objects.active().symbols())
        return current_quotes(sorted(symbols), as_prices=True)

    @extend_schema(request=AccountCreateSerializer, responses={201: AccountSerializer})
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        payload = AccountCreateSerializer(data=request.data, context={"request": request})
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        profile = RiskProfile.objects.get(id=data["risk_profile_id"], user=current_user(request))
        with transaction.atomic():
            account = Account.objects.create(
                user=current_user(request),
                name=data["name"],
                risk_profile=profile,
                model=data["model"],
                prompt_version=data["prompt_version"],
                starting_cash=data["starting_cash"],
                cash=Decimal("0"),
                peak_equity=data["starting_cash"],
            )
            execution.deposit(account, data["starting_cash"])
        account.refresh_from_db()
        return Response(
            AccountSerializer(account, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(responses={200: PortfolioSnapshotSerializer(many=True)})
    @action(detail=True, methods=["get"])
    def snapshots(self, request: Request, pk: str | None = None) -> Response:
        account = self.get_object()
        rows = PortfolioSnapshot.objects.filter(account=account).order_by("date")
        return Response(PortfolioSnapshotSerializer(rows, many=True).data)

    @extend_schema(responses={200: LedgerEntrySerializer(many=True)})
    @action(detail=True, methods=["get"])
    def ledger(self, request: Request, pk: str | None = None) -> Response:
        account = self.get_object()
        rows = account.ledger_entries.order_by("-created_at")[:500]
        return Response(LedgerEntrySerializer(rows, many=True).data)

    @extend_schema(
        request=OrderCreateSerializer,
        responses={201: OrderSerializer},
        description="Place a manual order. Subject to the same guardrails as the agent.",
    )
    @action(detail=True, methods=["get", "post"], throttle_scope="orders")
    def orders(self, request: Request, pk: str | None = None) -> Response:
        account = self.get_object()
        if request.method == "GET":
            rows = account.orders.select_related("ticker", "fill").order_by("-created_at")[:200]
            return Response(OrderSerializer(rows, many=True).data)

        payload = OrderCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        proposed = ProposedOrder(
            symbol=data["symbol"],
            side=Side(data["side"]),
            qty=data["qty"],
            order_type=OrderType(data["order_type"]),
            limit_price=data.get("limit_price"),
            stop_price=data.get("stop_price"),
            time_in_force=TimeInForce(data["time_in_force"]),
            reason=data["reason"],
        )
        quotes = current_quotes([data["symbol"]])
        clock_open = market_open()
        result = execution.place_order(
            account=account,
            proposed=proposed,
            source=OrderSource.MANUAL,
            quotes=quotes,
            market_open=clock_open,
        )
        body = OrderSerializer(result.order).data if result.order else {}
        body["approved"] = result.approved
        body["message"] = result.message
        return Response(
            body,
            status=status.HTTP_201_CREATED if result.approved else status.HTTP_400_BAD_REQUEST,
        )

    @extend_schema(responses={200: AccountSerializer})
    @action(detail=True, methods=["post"])
    def halt(self, request: Request, pk: str | None = None) -> Response:
        account = self.get_object()
        account.halt(request.data.get("reason", "Halted by the account owner"))
        return Response(AccountSerializer(account, context=self.get_serializer_context()).data)

    @extend_schema(responses={200: AccountSerializer})
    @action(detail=True, methods=["post"])
    def resume(self, request: Request, pk: str | None = None) -> Response:
        account = self.get_object()
        account.resume()
        return Response(AccountSerializer(account, context=self.get_serializer_context()).data)


class OrderViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = OrderSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Order.objects.filter(account__user=current_user(self.request)).select_related(
            "ticker", "fill"
        )

    @extend_schema(responses={200: OrderSerializer}, description="Cancel a working order.")
    @action(detail=True, methods=["delete"], url_path="")
    def cancel(self, request: Request, pk: str | None = None) -> Response:
        order = self.get_object()
        try:
            execution.cancel_order(order)
        except execution.ExecutionError as exc:
            raise ValidationError(str(exc)) from exc
        order.refresh_from_db()
        return Response(OrderSerializer(order).data)

    def destroy(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        # @action wraps cancel, so call the underlying function to avoid
        # going through the decorator's routing machinery a second time.
        return OrderViewSet.cancel(self, request, pk=kwargs.get("pk"))
