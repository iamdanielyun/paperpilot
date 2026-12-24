"""A deterministic provider for tests, CI and offline demos.

``ScriptedProvider`` replays a fixed list of responses, so the whole agent
loop — tools, guardrails, rejection feedback, persistence — can be tested
without a network call or a cent of spend. ``RuleBasedProvider`` goes a step
further and actually *reacts* to tool output with a simple momentum rule,
which is what seeds the demo account and smoke-tests the eval harness.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from apps.agent.providers.base import LLMProvider, Message, ProviderResponse, ToolCall


class ScriptedProvider(LLMProvider):
    """Returns pre-baked responses in order; raises if the script runs out."""

    def __init__(self, responses: Iterable[ProviderResponse], *, model: str = "scripted") -> None:
        self.model = model
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def complete(
        self, *, system: str, messages: list[Message], tools: list[dict[str, Any]]
    ) -> ProviderResponse:
        self.calls.append({"system": system, "messages": [m.to_dict() for m in messages]})
        if not self._responses:
            return ProviderResponse(
                text="",
                tool_calls=(
                    ToolCall(
                        id="auto-finish",
                        name="finish_run",
                        arguments={"summary": "Script exhausted; ending the run."},
                    ),
                ),
            )
        return self._responses.pop(0)

    @staticmethod
    def tool_call(
        name: str, arguments: dict[str, Any] | None = None, *, call_id: str = "call-1"
    ) -> ProviderResponse:
        return ProviderResponse(
            tool_calls=(ToolCall(id=call_id, name=name, arguments=arguments or {}),),
            input_tokens=100,
            output_tokens=20,
        )


class RuleBasedProvider(LLMProvider):
    """A tiny deterministic 'trader' used to generate demo history.

    It is not pretending to be a model: it reads the account, screens the
    universe, and buys the most oversold permitted ETFs, citing the RSI it
    saw. Enough to exercise every code path end to end.

    Its state is derived from the transcript it is handed, never kept on the
    instance. One provider object therefore drives any number of independent
    runs — reusing a stateful one across runs would silently make every run
    after the first a no-op.
    """

    def __init__(self, *, model: str = "scripted", max_orders: int = 2, qty: int = 5) -> None:
        self.model = model
        self.max_orders = max_orders
        self.qty = qty

    def complete(
        self, *, system: str, messages: list[Message], tools: list[dict[str, Any]]
    ) -> ProviderResponse:
        outputs = self._tool_outputs(messages)
        turn = len(outputs)

        if turn == 0:
            return self._call("get_account", turn=turn)
        if turn == 1:
            return self._call("screen_universe", {"instrument": "etf", "limit": 30}, turn=turn)

        candidates = self._candidates(outputs)
        placed = sum(1 for name, _ in outputs if name == "propose_order")
        if placed < self.max_orders and placed < len(candidates):
            row = candidates[placed]
            return self._call(
                "propose_order",
                {
                    "ticker": row["ticker"],
                    "side": "buy",
                    "qty": self.qty,
                    "type": "market",
                    "reason": (
                        f"{row['ticker']} shows RSI(14) of {row['rsi_14']} from screen_universe, "
                        f"among the most oversold permitted ETFs, and trades at {row['last']}. "
                        f"Adding a small position."
                    ),
                },
                turn=turn,
            )
        return self._call(
            "finish_run",
            {
                "summary": (
                    f"Screened the permitted universe by RSI and placed {placed} order(s). "
                    f"Holding otherwise."
                )
            },
            turn=turn,
        )

    def _candidates(self, outputs: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
        """The screen's matches, most oversold first."""
        for name, output in outputs:
            if name != "screen_universe":
                continue
            rows = [
                row
                for row in output.get("matches", [])
                if row.get("rsi_14") is not None and row.get("last") is not None
            ]
            rows.sort(key=lambda row: Decimal(str(row["rsi_14"])))
            return rows
        return []

    def _call(
        self, name: str, arguments: dict[str, Any] | None = None, *, turn: int = 0
    ) -> ProviderResponse:
        return ProviderResponse(
            tool_calls=(ToolCall(id=f"call-{turn + 1}", name=name, arguments=arguments or {}),),
            input_tokens=800,
            output_tokens=60,
        )

    @staticmethod
    def _tool_outputs(messages: list[Message]) -> list[tuple[str, dict[str, Any]]]:
        """Every tool result in this conversation, in order, as (name, output)."""
        results: list[tuple[str, dict[str, Any]]] = []
        for message in messages:
            if message.role != "tool":
                continue
            try:
                parsed = json.loads(message.content)
            except json.JSONDecodeError:
                parsed = {}
            results.append((message.tool_name, parsed if isinstance(parsed, dict) else {}))
        return results
