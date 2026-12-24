"""Token prices per model, in USD per million tokens.

**Verify these before quoting a number.** Model names and prices move; the
plan's cost estimate is only as good as this table. Langfuse records the
real spend per run, and ``cost_for`` is what writes ``AgentRun.cost_usd``.

An unknown model costs zero rather than raising: a missing price should not
take an account offline mid-run. ``is_priced`` tells the report generator to
flag the gap instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class ModelPrice:
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    provider: str
    label: str = ""


#: Last checked December 2026. Treat as an estimate, not a quote.
PRICES: dict[str, ModelPrice] = {
    "gpt-6.1-terra": ModelPrice(Decimal("0.60"), Decimal("2.40"), "openai", "Cheap candidate"),
    "gpt-6-luna": ModelPrice(Decimal("2.50"), Decimal("10.00"), "openai", "Stronger candidate"),
    "gpt-6.2-sol": ModelPrice(Decimal("5.00"), Decimal("20.00"), "openai", "Frontier"),
    "claude-sonnet-5-5": ModelPrice(
        Decimal("3.00"), Decimal("15.00"), "anthropic", "Cross-provider"
    ),
    "claude-haiku-5-5": ModelPrice(
        Decimal("1.00"), Decimal("5.00"), "anthropic", "Cheap candidate"
    ),
    "scripted": ModelPrice(Decimal("0"), Decimal("0"), "scripted", "Deterministic test double"),
}

DEFAULT_MODEL = "gpt-6.1-terra"


def is_priced(model: str) -> bool:
    return model in PRICES


def provider_for(model: str) -> str:
    """Which adapter handles *model*."""
    if model in PRICES:
        return PRICES[model].provider
    if model.startswith("claude"):
        return "anthropic"
    if model.startswith(("gpt", "o1", "o3", "o4")):
        return "openai"
    return "scripted"


def cost_for(model: str, *, input_tokens: int, output_tokens: int) -> Decimal:
    """USD cost of one call, quantised to four places."""
    price = PRICES.get(model)
    if price is None:
        return Decimal("0")
    million = Decimal("1000000")
    total = (
        Decimal(input_tokens) * price.input_per_mtok
        + Decimal(output_tokens) * price.output_per_mtok
    ) / million
    return total.quantize(Decimal("0.0001"))
