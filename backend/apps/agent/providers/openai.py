"""OpenAI adapter, written against the Responses API.

Wire format, as of this writing:

* request  ``{"model", "instructions", "input": [...], "tools": [...]}``
* tools    ``{"type": "function", "name", "description", "parameters"}``
* output   items of ``{"type": "function_call", "call_id", "name", "arguments"}``
           and ``{"type": "message", "content": [{"type": "output_text", ...}]}``
* results  are sent back as ``{"type": "function_call_output", "call_id",
           "output"}`` items.

Provider wire formats move. ``tests/test_providers.py`` pins this mapping
with recorded payloads so a change breaks a test rather than a live run.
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

API_URL = "https://api.openai.com/v1/responses"


class OpenAIProvider(LLMProvider):
    def __init__(self, model: str, *, api_key: str | None = None, timeout: float = 60.0) -> None:
        self.model = model
        self.api_key = api_key if api_key is not None else settings.OPENAI_API_KEY
        self.timeout = timeout
        if not self.api_key:
            raise ProviderError("OPENAI_API_KEY is not set.")

    # -- translation ------------------------------------------------------
    @staticmethod
    def encode_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["parameters"],
            }
            for tool in tools
        ]

    @staticmethod
    def encode_messages(messages: list[Message]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for message in messages:
            if message.role == "tool":
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": message.tool_call_id,
                        "output": message.content,
                    }
                )
                continue
            if message.role == "assistant" and message.tool_calls:
                for call in message.tool_calls:
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": call.id,
                            "name": call.name,
                            "arguments": json.dumps(call.arguments),
                        }
                    )
                if message.content:
                    items.append({"role": "assistant", "content": message.content})
                continue
            items.append({"role": message.role, "content": message.content})
        return items

    @staticmethod
    def decode(payload: dict[str, Any]) -> ProviderResponse:
        text_parts: list[str] = []
        calls: list[ToolCall] = []
        for item in payload.get("output", []):
            item_type = item.get("type")
            if item_type == "function_call":
                try:
                    arguments = json.loads(item.get("arguments") or "{}")
                except json.JSONDecodeError:
                    # Malformed JSON is the model's mistake; pass it through
                    # as an empty call so the tool layer reports it cleanly.
                    arguments = {"__malformed__": item.get("arguments")}
                calls.append(
                    ToolCall(
                        id=item.get("call_id") or item.get("id") or "",
                        name=item.get("name", ""),
                        arguments=arguments,
                    )
                )
            elif item_type == "message":
                for block in item.get("content", []):
                    if block.get("type") in ("output_text", "text"):
                        text_parts.append(block.get("text", ""))
        usage = payload.get("usage") or {}
        return ProviderResponse(
            text="\n".join(part for part in text_parts if part),
            tool_calls=tuple(calls),
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            stop_reason=payload.get("status", ""),
            raw=payload,
        )

    # -- the call ---------------------------------------------------------
    def complete(
        self, *, system: str, messages: list[Message], tools: list[dict[str, Any]]
    ) -> ProviderResponse:
        body = {
            "model": self.model,
            "instructions": system,
            "input": self.encode_messages(messages),
            "tools": self.encode_tools(tools),
            "tool_choice": "auto",
            "parallel_tool_calls": False,
        }
        response = httpx.post(
            API_URL,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json=body,
            timeout=self.timeout,
        )
        if response.status_code >= 400:
            raise ProviderError(f"OpenAI {response.status_code}: {response.text[:400]}")
        decoded = self.decode(response.json())
        if decoded.input_tokens == 0:
            return ProviderResponse(
                text=decoded.text,
                tool_calls=decoded.tool_calls,
                input_tokens=estimate_tokens(system + json.dumps(body["input"], default=str)),
                output_tokens=estimate_tokens(decoded.text),
                stop_reason=decoded.stop_reason,
                raw=decoded.raw,
            )
        return decoded
