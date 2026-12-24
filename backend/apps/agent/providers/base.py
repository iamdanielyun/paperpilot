"""Provider-neutral LLM interface.

The loop speaks this vocabulary; each adapter translates to its own wire
format. Keeping the transcript provider-neutral is what lets one stored
``AgentRun.transcript`` be read, diffed and replayed regardless of which
model produced it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "arguments": self.arguments}


@dataclass(frozen=True, slots=True)
class ProviderResponse:
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)


@dataclass
class Message:
    """One transcript entry, in provider-neutral form."""

    role: str  # system | user | assistant | tool
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str = ""
    tool_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            payload["tool_calls"] = [call.to_dict() for call in self.tool_calls]
        if self.tool_call_id:
            payload["tool_call_id"] = self.tool_call_id
            payload["tool_name"] = self.tool_name
        return payload

    @classmethod
    def tool_result(cls, call: ToolCall, output: dict[str, Any]) -> Message:
        return cls(
            role="tool",
            content=json.dumps(output, default=str),
            tool_call_id=call.id,
            tool_name=call.name,
        )


class LLMProvider(Protocol):
    """What the loop needs from a model."""

    model: str

    def complete(
        self, *, system: str, messages: list[Message], tools: list[dict[str, Any]]
    ) -> ProviderResponse: ...


class ProviderError(RuntimeError):
    """The provider call failed in a way the run cannot recover from."""


def estimate_tokens(text: str) -> int:
    """Rough fallback when a provider returns no usage block.

    Four characters per token is close enough for a cost *estimate*; the
    real figures come from the provider's usage block and from Langfuse.
    """
    return max(len(text) // 4, 1)
