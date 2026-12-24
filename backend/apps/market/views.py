from __future__ import annotations

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from apps.market.models import Ticker
from apps.market.quotes import current_quotes, market_open


@extend_schema(
    parameters=[OpenApiParameter("symbols", str, description="Comma-separated tickers.")],
    responses={200: dict},
    description="Latest quotes for the given symbols, or the whole universe.",
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def quotes(request: Request) -> Response:
    raw = request.query_params.get("symbols", "")
    symbols = [s.strip().upper() for s in raw.split(",") if s.strip()]
    if not symbols:
        symbols = Ticker.objects.active().symbols()
    found = current_quotes(symbols)
    return Response(
        {
            "market_open": market_open(),
            "quotes": [quote.to_dict() for quote in found.values()],
            "unavailable": [symbol for symbol in symbols if symbol not in found],
        }
    )


@extend_schema(
    parameters=[OpenApiParameter("lookback", int, description="Trading days, max 252.")],
    responses={200: dict},
    description="Daily bars for one symbol, for the price chart.",
)
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def bars(request: Request, symbol: str) -> Response:
    lookback = min(int(request.query_params.get("lookback", 120)), 252)
    try:
        from apps.market.data import LiveMarketData

        rows = LiveMarketData().bars(symbol.upper(), lookback_days=lookback)
    except Exception as exc:
        return Response({"symbol": symbol.upper(), "bars": [], "error": str(exc)})
    return Response({"symbol": symbol.upper(), "bars": [bar.to_dict() for bar in rows]})


@extend_schema(responses={200: dict}, description="The tradable universe.")
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def universe(_request: Request) -> Response:
    return Response(
        {
            "tickers": [
                {
                    "symbol": row.symbol,
                    "name": row.name,
                    "kind": row.kind,
                    "sector": row.sector,
                    "sector_label": row.get_sector_display(),
                    "is_large_cap": row.is_large_cap,
                    "split_pending_on": row.split_pending_on,
                }
                for row in Ticker.objects.active()
            ]
        }
    )
