"""Anthropic adapter, written against the Messages API.

Wire format:

* request ``{"model", "system", "messages", "tools", "max_tokens"}``
* tools   ``{"name", "description", "input_schema"}``
* output  content blocks of ``{"type": "text"}`` and
          ``{"type": "tool_use", "id", "name", "input"}``
* results go back as a user message containing
          ``{"type": "tool_result", "tool_use_id", "content"}`` blocks.

The one structural difference from OpenAI: tool results are *user* turns
rather than their own role, so consecutive results are merged into a single
message here.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
from django.conf import settings

from apps.agent.providers.base import (
    LLMProvider,
    Message,
    ProviderError,
    ProviderResponse,
    ToolCall,
    estimate_tokens,
)

logger = logging.getLogger(__name__)

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
MAX_OUTPUT_TOKENS = 2048


class AnthropicProvider(LLMProvider):
    def __init__(self, model: str, *, api_key: str | None = None, timeout: float = 60.0) -> None:
        self.model = model
        self.api_key = api_key if api_key is not None else settings.ANTHROPIC_API_KEY
        self.timeout = timeout
        if not self.api_key:
            raise ProviderError("ANTHROPIC_API_KEY is not set.")

    @staticmethod
    def encode_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "name": tool["name"],
                "description": tool["description"],
                "input_schema": tool["parameters"],
            }
            for tool in tools
        ]

    @staticmethod
    def encode_messages(messages: list[Message]) -> list[dict[str, Any]]:
        encoded: list[dict[str, Any]] = []
        for message in messages:
            if message.role == "tool":
                block = {
                    "type": "tool_result",
                    "tool_use_id": message.tool_call_id,
                    "content": message.content,
                }
                if (
                    encoded
                    and encoded[-1]["role"] == "user"
                    and isinstance(encoded[-1]["content"], list)
                ):
                    encoded[-1]["content"].append(block)
                else:
                    encoded.append({"role": "user", "content": [block]})
                continue
            if message.role == "assistant" and message.tool_calls:
                content: list[dict[str, Any]] = []
                if message.content:
                    content.append({"type": "text", "text": message.content})
                content.extend(
                    {
                        "type": "tool_use",
                        "id": call.id,
                        "name": call.name,
                        "input": call.arguments,
                    }
                    for call in message.tool_calls
                )
                encoded.append({"role": "assistant", "content": content})
                continue
            encoded.append({"role": message.role, "content": message.content})
        return encoded

    @staticmethod
    def decode(payload: dict[str, Any]) -> ProviderResponse:
        text_parts: list[str] = []
        calls: list[ToolCall] = []
        for block in payload.get("content", []):
            if block.get("type") == "text":
                text_parts.append(block.get("text", ""))
            elif block.get("type") == "tool_use":
                calls.append(
                    ToolCall(
                        id=block.get("id", ""),
                        name=block.get("name", ""),
                        arguments=block.get("input") or {},
                    )
                )
        usage = payload.get("usage") or {}
        return ProviderResponse(
            text="\n".join(part for part in text_parts if part),
            tool_calls=tuple(calls),
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            stop_reason=payload.get("stop_reason", ""),
            raw=payload,
        )

    def complete(
        self, *, system: str, messages: list[Message], tools: list[dict[str, Any]]
    ) -> ProviderResponse:
        body = {
            "model": self.model,
            "system": system,
            "messages": self.encode_messages(messages),
            "tools": self.encode_tools(tools),
            "max_tokens": MAX_OUTPUT_TOKENS,
        }
        response = httpx.post(
            API_URL,
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": API_VERSION,
                "content-type": "application/json",
            },
            json=body,
            timeout=self.timeout,
        )
        if response.status_code >= 400:
            raise ProviderError(f"Anthropic {response.status_code}: {response.text[:400]}")
        decoded = self.decode(response.json())
        if decoded.input_tokens == 0:
            return ProviderResponse(
                text=decoded.text,
                tool_calls=decoded.tool_calls,
                input_tokens=estimate_tokens(system + json.dumps(body["messages"], default=str)),
                output_tokens=estimate_tokens(decoded.text),
                stop_reason=decoded.stop_reason,
                raw=decoded.raw,
            )
        return decoded
