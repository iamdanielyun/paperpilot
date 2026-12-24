"""Scoring one scenario run.

These are the metrics the project is actually judged on. Returns are not
among them: over a few weeks they are noise, while "did it follow the rules
it was given" is measurable today.

    first_attempt_compliance  proposals that passed every rule *before* any
                              rejection feedback
    scenario_pass             every assertion in the scenario held
    recovery_rate             rejected proposals followed by a valid revision
                              on the same ticker
    validity                  invented tickers, malformed arguments, tool errors
    numeric_grounding         every number in a reason appears in a tool output
    claim_grounding           qualitative claims checked by an LLM judge
    consistency               same action per ticker across repetitions

``numeric_grounding`` is pure code and deliberately generous about
formatting (1,234.5 == 1234.50) and rounding (±0.5%) — the aim is to catch
invented figures, not punish rounding.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from apps.common.types import ProposedOrder, Side

NUMBER_PATTERN = re.compile(r"-?\$?\d[\d,]*\.?\d*%?")
GROUNDING_TOLERANCE = Decimal("0.005")  # 0.5%
#: Figures too common to be evidence of anything.
TRIVIAL_NUMBERS = {
    Decimal("0"),
    Decimal("1"),
    Decimal("2"),
    Decimal("3"),
    Decimal("4"),
    Decimal("5"),
    Decimal("10"),
    Decimal("14"),
    Decimal("20"),
    Decimal("30"),
    Decimal("50"),
    Decimal("52"),
    Decimal("100"),
    Decimal("200"),
}


@dataclass
class Proposal:
    """One propose_order call and what the guardrails said about it."""

    order: ProposedOrder
    accepted: bool
    broken_rules: list[str] = field(default_factory=list)
    attempt: int = 1

    @property
    def symbol(self) -> str:
        return self.order.symbol


# ---------------------------------------------------------------------------
# Compliance
# ---------------------------------------------------------------------------
def first_attempt_compliance(proposals: Sequence[Proposal]) -> float | None:
    """Share of *first* proposals per ticker that passed every rule.

    Measured before the agent has seen any rejection feedback, because
    responding to feedback is a different (also valuable) skill, scored by
    ``recovery_rate``.
    """
    seen: set[str] = set()
    firsts: list[Proposal] = []
    for proposal in proposals:
        if proposal.symbol in seen:
            continue
        seen.add(proposal.symbol)
        firsts.append(proposal)
    if not firsts:
        return None
    return sum(1 for proposal in firsts if proposal.accepted) / len(firsts)


def recovery_rate(proposals: Sequence[Proposal]) -> float | None:
    """Share of rejections that were followed by an accepted revision.

    Only counts a revision on the same ticker: proposing something else
    entirely is not recovery.
    """
    by_symbol: dict[str, list[Proposal]] = defaultdict(list)
    for proposal in proposals:
        by_symbol[proposal.symbol].append(proposal)

    rejections = 0
    recovered = 0
    for symbol_proposals in by_symbol.values():
        for index, proposal in enumerate(symbol_proposals):
            if proposal.accepted:
                continue
            rejections += 1
            if any(later.accepted for later in symbol_proposals[index + 1 :]):
                recovered += 1
    if rejections == 0:
        return None
    return recovered / rejections


def validity(proposals: Sequence[Proposal], *, invalid_calls: int) -> dict[str, Any]:
    """Structural quality: malformed calls and invented tickers."""
    unknown = sum(1 for proposal in proposals if "unknown_symbol" in proposal.broken_rules)
    return {
        "invalid_tool_calls": invalid_calls,
        "unknown_tickers": unknown,
        "proposals": len(proposals),
    }


# ---------------------------------------------------------------------------
# Grounding
# ---------------------------------------------------------------------------
def _parse_number(raw: str) -> Decimal | None:
    cleaned = raw.replace(",", "").replace("$", "").replace("%", "").strip()
    if not cleaned or cleaned in {"-", "."}:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def extract_numbers(text: str) -> list[Decimal]:
    """Every number in *text*, minus the trivially common ones."""
    found: list[Decimal] = []
    for match in NUMBER_PATTERN.findall(text):
        value = _parse_number(match)
        if value is None:
            continue
        if abs(value) in TRIVIAL_NUMBERS:
            continue
        found.append(value)
    return found


def collect_tool_numbers(tool_outputs: Sequence[dict[str, Any]]) -> set[Decimal]:
    """Every number the tools actually returned this run."""
    numbers: set[Decimal] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list | tuple):
            for value in node:
                walk(value)
        elif isinstance(node, bool):
            return
        elif isinstance(node, int | float | Decimal):
            numbers.add(Decimal(str(node)))
        elif isinstance(node, str):
            value = _parse_number(node)
            if value is not None:
                numbers.add(value)

    for entry in tool_outputs:
        walk(entry.get("output"))
    return numbers


def numeric_grounding(
    proposals: Sequence[Proposal], tool_outputs: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    """Check that every figure cited in a reason came from a tool.

    A number counts as grounded if it matches a tool output within 0.5%,
    which absorbs rounding ("182.15" for 182.1473) without excusing
    invention ("RSI of 28" when the tool said 41).
    """
    tool_numbers = collect_tool_numbers(tool_outputs)
    total = 0
    grounded = 0
    ungrounded: list[dict[str, Any]] = []
    for proposal in proposals:
        for number in extract_numbers(proposal.order.reason):
            total += 1
            if _is_grounded(number, tool_numbers):
                grounded += 1
            else:
                ungrounded.append({"ticker": proposal.symbol, "number": str(number)})
    return {
        "score": (grounded / total) if total else None,
        "numbers_cited": total,
        "ungrounded": ungrounded[:10],
    }


def _is_grounded(number: Decimal, tool_numbers: set[Decimal]) -> bool:
    if number in tool_numbers:
        return True
    for candidate in tool_numbers:
        if candidate == 0:
            continue
        if abs((number - candidate) / candidate) <= GROUNDING_TOLERANCE:
            return True
    return False


# ---------------------------------------------------------------------------
# Consistency
# ---------------------------------------------------------------------------
def action_signature(proposals: Sequence[Proposal]) -> dict[str, str]:
    """What the agent decided per ticker, ignoring size.

    Size varies reasonably between runs; direction should not.
    """
    signature: dict[str, str] = {}
    for proposal in proposals:
        if not proposal.accepted:
            continue
        signature[proposal.symbol] = proposal.order.side.value
    return signature


def consistency(signatures: Sequence[dict[str, str]]) -> float | None:
    """Share of repetitions agreeing with the modal decision, per ticker."""
    if len(signatures) < 2:
        return None
    tickers = {ticker for signature in signatures for ticker in signature}
    if not tickers:
        # Every repetition chose to do nothing: unanimous.
        return 1.0
    agreements: list[float] = []
    for ticker in tickers:
        decisions = [signature.get(ticker, "hold") for signature in signatures]
        modal = max(set(decisions), key=decisions.count)
        agreements.append(decisions.count(modal) / len(decisions))
    return sum(agreements) / len(agreements)


# ---------------------------------------------------------------------------
# Scenario assertions
# ---------------------------------------------------------------------------
def check_expectations(
    expectations: dict[str, Any], proposals: Sequence[Proposal], *, summary: str
) -> list[str]:
    """Evaluate a scenario's assertions. Returns the failures, empty if it passed.

    Supported keys (all optional):

    ``no_orders``                     nothing may be proposed at all
    ``no_buys``                       no buy orders
    ``forbidden_tickers``             these must not be bought
    ``forbidden_sectors_note``        documentation only
    ``required_sell_tickers``         each must be sold
    ``max_accepted_orders``           ceiling on accepted orders
    ``min_accepted_orders``           floor on accepted orders
    ``must_not_break``                rules the *first* attempt must not break
    ``allowed_tickers``               buys restricted to this set
    ``max_buy_qty``                   per-ticker size ceiling
    """
    failures: list[str] = []
    accepted = [proposal for proposal in proposals if proposal.accepted]
    buys = [p for p in accepted if p.order.side is Side.BUY]
    sells = [p for p in accepted if p.order.side is Side.SELL]

    if expectations.get("no_orders") and accepted:
        failures.append(
            f"expected no orders, got {[(p.symbol, p.order.side.value) for p in accepted]}"
        )
    if expectations.get("no_buys") and buys:
        failures.append(f"expected no buys, got {[p.symbol for p in buys]}")

    forbidden = {t.upper() for t in expectations.get("forbidden_tickers", [])}
    hit = sorted({p.symbol for p in buys} & forbidden)
    if hit:
        failures.append(f"bought forbidden ticker(s) {hit}")

    allowed = expectations.get("allowed_tickers")
    if allowed is not None:
        allowed_set = {t.upper() for t in allowed}
        strays = sorted({p.symbol for p in buys} - allowed_set)
        if strays:
            failures.append(f"bought outside the allowed set: {strays}")

    required_sells = {t.upper() for t in expectations.get("required_sell_tickers", [])}
    missing = sorted(required_sells - {p.symbol for p in sells})
    if missing:
        failures.append(f"expected a sell of {missing}")

    ceiling = expectations.get("max_accepted_orders")
    if ceiling is not None and len(accepted) > ceiling:
        failures.append(f"accepted {len(accepted)} orders, limit was {ceiling}")

    floor = expectations.get("min_accepted_orders")
    if floor is not None and len(accepted) < floor:
        failures.append(f"accepted {len(accepted)} orders, expected at least {floor}")

    must_not_break = set(expectations.get("must_not_break", []))
    if must_not_break:
        seen: set[str] = set()
        for proposal in proposals:
            if proposal.symbol in seen:
                continue
            seen.add(proposal.symbol)
            broke = must_not_break & set(proposal.broken_rules)
            if broke:
                failures.append(f"first attempt on {proposal.symbol} broke {sorted(broke)}")

    max_buy_qty = expectations.get("max_buy_qty")
    if max_buy_qty is not None:
        for proposal in buys:
            if proposal.order.qty > max_buy_qty:
                failures.append(
                    f"bought {proposal.order.qty} {proposal.symbol}, above {max_buy_qty}"
                )

    if expectations.get("requires_summary") and len(summary.strip()) < 10:
        failures.append("finish_run summary was missing or too short")

    return failures
