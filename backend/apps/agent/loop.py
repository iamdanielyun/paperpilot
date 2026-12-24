"""The agent loop.

Hand-written on purpose — no framework — because every step has to be
explainable: what the model saw, what it asked for, what the guardrails
said, and why the run stopped.

Bounds, all enforced here rather than hoped for:

* at most ``AGENT_MAX_TOOL_CALLS`` tool calls (default 12),
* at most ``AGENT_TIMEOUT_SECONDS`` wall-clock seconds (default 90),
* one nudge if the model replies with prose instead of calling a tool,
  then the run ends.

The loop is pure in the sense that matters: it takes a ``ToolContext`` and a
provider and returns a :class:`RunOutcome`. Persisting that outcome is
``runner.py``'s job, so the eval harness can run the loop with no database.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from apps.agent import tools as tool_module
from apps.agent.pricing import cost_for
from apps.agent.providers.base import LLMProvider, Message, ProviderError, ProviderResponse
from apps.agent.tools import ToolContext

logger = logging.getLogger(__name__)

DEFAULT_MAX_TOOL_CALLS = 12
DEFAULT_TIMEOUT_SECONDS = 90


class StopReason:
    FINISHED = "finished"
    TOOL_BUDGET = "tool_budget_exhausted"
    TIMEOUT = "timeout"
    NO_TOOL_CALL = "no_tool_call"
    PROVIDER_ERROR = "provider_error"


@dataclass
class RunOutcome:
    """Everything one run produced."""

    transcript: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal("0")
    latency_ms: int = 0
    stop_reason: str = ""
    summary: str = ""
    orders_proposed: int = 0
    orders_accepted: int = 0
    invalid_calls: int = 0
    error: str = ""

    @property
    def succeeded(self) -> bool:
        return self.stop_reason in (
            StopReason.FINISHED,
            StopReason.TOOL_BUDGET,
            StopReason.NO_TOOL_CALL,
        )


def build_user_prompt(ctx: ToolContext, *, scheduled_for: str) -> str:
    """The run-opening message: when it is, and what the account looks like.

    Deliberately thin. Everything else the model needs it must fetch with a
    tool, so the transcript shows what it actually looked at.
    """
    state = ctx.sink.state
    equity = state.equity(ctx.prices)
    held = ", ".join(f"{p.qty} {p.symbol}" for p in state.positions) or "no positions"
    clock = ctx.snapshot.clock
    market = "open" if (clock and clock.is_open) else "closed"
    return (
        f"Scheduled run for {scheduled_for}. The market is {market} and this snapshot "
        f"was taken at {ctx.snapshot.taken_at.isoformat()}.\n\n"
        f"The account holds {held} with {equity} total equity. "
        f"You may place at most {ctx.limits.max_trades_per_run} orders this run.\n\n"
        "Review the account and the market, then act or explicitly decide not to. "
        "Finish with finish_run."
    )


def run(
    ctx: ToolContext,
    provider: LLMProvider,
    *,
    system_prompt: str,
    user_prompt: str,
    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    clock=time.monotonic,
) -> RunOutcome:
    """Drive the model until it finishes or runs out of budget."""
    started = clock()
    messages: list[Message] = [Message(role="user", content=user_prompt)]
    transcript: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    outcome = RunOutcome(transcript=transcript)
    nudged = False
    schemas = tool_module.schemas()

    while True:
        elapsed = clock() - started
        if elapsed > timeout_seconds:
            outcome.stop_reason = StopReason.TIMEOUT
            break
        if outcome.tool_calls >= max_tool_calls:
            outcome.stop_reason = StopReason.TOOL_BUDGET
            break

        try:
            response: ProviderResponse = provider.complete(
                system=system_prompt, messages=messages, tools=schemas
            )
        except ProviderError as exc:
            logger.warning("Provider error: %s", exc)
            outcome.stop_reason = StopReason.PROVIDER_ERROR
            outcome.error = str(exc)
            break

        outcome.input_tokens += response.input_tokens
        outcome.output_tokens += response.output_tokens

        assistant = Message(role="assistant", content=response.text, tool_calls=response.tool_calls)
        messages.append(assistant)
        transcript.append(assistant.to_dict())

        if not response.wants_tools:
            if nudged:
                outcome.stop_reason = StopReason.NO_TOOL_CALL
                break
            nudged = True
            nudge = Message(
                role="user",
                content=(
                    "Reply with a tool call, not prose. If you are done, call finish_run "
                    "with your summary."
                ),
            )
            messages.append(nudge)
            transcript.append(nudge.to_dict())
            continue

        for call in response.tool_calls:
            if outcome.tool_calls >= max_tool_calls:
                break
            outcome.tool_calls += 1
            output = tool_module.call(ctx, call.name, call.arguments)
            result = Message.tool_result(call, output)
            messages.append(result)
            transcript.append(
                {
                    "role": "tool",
                    "tool_name": call.name,
                    "tool_call_id": call.id,
                    "arguments": call.arguments,
                    "content": output,
                }
            )

        if ctx.finished:
            outcome.stop_reason = StopReason.FINISHED
            break

    outcome.latency_ms = int((clock() - started) * 1000)
    outcome.summary = ctx.summary
    outcome.orders_proposed = ctx.proposals
    outcome.orders_accepted = ctx.accepted
    outcome.invalid_calls = ctx.invalid_calls
    outcome.cost_usd = cost_for(
        provider.model,
        input_tokens=outcome.input_tokens,
        output_tokens=outcome.output_tokens,
    )
    if not outcome.stop_reason:  # pragma: no cover - loop always sets one
        outcome.stop_reason = StopReason.FINISHED
    return outcome
