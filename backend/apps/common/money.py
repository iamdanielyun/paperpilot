"""Money and share arithmetic.

Every price, cash amount and P&L figure in PaperPilot is a ``Decimal``
quantised to four places; share quantities are whole integers (fractional
shares are a stretch goal). Floats never touch the ledger — JSON is parsed
with ``parse_float=Decimal`` wherever market data enters the system.

Two helpers matter:

``money`` rounds to the cent-fraction used by the ledger (4dp, ROUND_HALF_UP).
``bps`` applies a basis-point adjustment to a price, which is how slippage is
modelled.
"""

from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, TypedDict

#: Ledger precision. Matches ``Decimal(18, 4)`` on the model fields.
QUANTUM = Decimal("0.0001")
#: Display precision for prices quoted to the user.
CENTS = Decimal("0.01")
ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")
BPS_DIVISOR = Decimal("10000")


def money(value: Decimal | int | str) -> Decimal:
    """Quantise *value* to ledger precision, rounding half up."""
    return Decimal(value).quantize(QUANTUM, rounding=ROUND_HALF_UP)


def cents(value: Decimal | int | str) -> Decimal:
    """Quantise *value* to whole cents, for display and limit prices."""
    return Decimal(value).quantize(CENTS, rounding=ROUND_HALF_UP)


def bps(value: Decimal, basis_points: Decimal, *, direction: int) -> Decimal:
    """Move *value* by *basis_points*, upward when ``direction`` is 1.

    >>> bps(Decimal("100"), Decimal("5"), direction=1)
    Decimal('100.0500')
    """
    if direction not in (1, -1):
        raise ValueError("direction must be 1 (worse for buyer) or -1 (worse for seller)")
    adjustment = (Decimal(value) * Decimal(basis_points)) / BPS_DIVISOR
    return money(Decimal(value) + adjustment * direction)


def bps_between(reference: Decimal, actual: Decimal) -> Decimal:
    """Signed difference between two prices, in basis points of *reference*.

    Used by the realism check to compare a simulated fill with Alpaca's.
    """
    if reference == ZERO:
        return ZERO
    return ((Decimal(actual) - Decimal(reference)) / Decimal(reference) * BPS_DIVISOR).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def pct(part: Decimal, whole: Decimal) -> Decimal:
    """*part* as a percentage of *whole*; zero when *whole* is zero."""
    if Decimal(whole) == ZERO:
        return ZERO
    return (Decimal(part) / Decimal(whole) * ONE_HUNDRED).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def decimal_json_loads(raw: str | bytes) -> Any:
    """``json.loads`` that yields ``Decimal`` instead of ``float``.

    All market data is deserialised through this. A float that reaches a
    price field is a bug that only shows up as a one-cent ledger drift
    weeks later.
    """
    return json.loads(raw, parse_float=Decimal, parse_int=int)


class DecimalEncoder(json.JSONEncoder):
    """Serialise ``Decimal`` as a JSON string, preserving exactness."""

    def default(self, o: Any) -> Any:
        if isinstance(o, Decimal):
            return str(o)
        return super().default(o)


def dumps(payload: Any, **kwargs: Any) -> str:
    return json.dumps(payload, cls=DecimalEncoder, **kwargs)


class MoneyField(TypedDict):
    """Keyword arguments for a money column.

    A ``TypedDict`` rather than a plain dict so that ``DecimalField(**MONEY)``
    type-checks: mypy can expand a TypedDict against the field's signature,
    but a ``dict[str, int]`` matches nothing and produces one error per
    keyword argument the overload accepts.
    """

    max_digits: int
    decimal_places: int


#: Every monetary column in the project. 18 digits with 4 decimal places holds
#: any realistic equity balance without losing a sub-cent fill price.
MONEY: MoneyField = {"max_digits": 18, "decimal_places": 4}
