"""Anthropic Claude LLM provider for Nexus."""

from __future__ import annotations

import json
import logging
from typing import Any, AsyncIterator
import httpx

from .base import BaseLLMProvider, append_effort_hint, apply_effort
from ..types import (
    NexusDeltaEvent,
    NexusErrorEvent,
    NexusEvent,
    NexusMessage,
    NexusStatusEvent,
    NexusThinkingDeltaEvent,
)

import app_config  # noqa: E402  (central env-backed settings)

logger = logging.getLogger(__name__)

ANTHROPIC_DEFAULT_MODELS = [
    "claude-3-5-haiku-20241022",
    "claude-3-5-sonnet-20241022",
    "claude-3-opus-20240229",
]


class AnthropicProvider(BaseLLMProvider):
    """Anthropic Claude API provider."""

    id = "anthropic"
    name = "Anthropic"
    description = "Claude 3.5 Sonnet, Claude 3.5 Haiku, and Opus models from Anthropic."
    is_online = True
    requires_api_key = True
    env_var = "ANTHROPIC_API_KEY"
    default_model = "claude-3-5-haiku-20241022"

    async def list_models(self) -> list[str]:
        return list(ANTHROPIC_DEFAULT_MODELS)

    async def stream_chat(
        self,
        messages: list[NexusMessage],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = 2048,
        **kwargs: Any,
    ) -> AsyncIterator[NexusEvent]:
        if not self.api_key:
            yield NexusErrorEvent(
                provider=self.id,
                message="ANTHROPIC_API_KEY environment variable is not set.",
            )
            return

        chosen_model = (model or self.current_model or self.default_model).strip()
        yield NexusStatusEvent(state="connecting")

        system_prompt = ""
        user_assistant_messages = []
        for m in messages:
            if m.role == "system":
                system_prompt += (m.content + "\n")
            else:
                if m.images:
                    content_parts: list[dict[str, Any]] = [{"type": "text", "text": m.content}]
                    for img in m.images:
                        media_type = "image/jpeg"
                        b64_data = img
                        if "data:" in img and ";base64," in img:
                            prefix, b64_data = img.split(";base64,")
                            media_type = prefix.replace("data:", "")
                        content_parts.append({
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type,
                                "data": b64_data,
                            },
                        })
                    user_assistant_messages.append({"role": m.role, "content": content_parts})
                else:
                    user_assistant_messages.append({"role": m.role, "content": m.content})

        if not user_assistant_messages:
            user_assistant_messages.append({"role": "user", "content": "Hello"})

        effort_cfg = apply_effort(
            kwargs.get("thinking_effort") or kwargs.get("reasoning_effort"),
            model=chosen_model, temperature=temperature, max_tokens=max_tokens,
        )

        # Only Claude 3.7 Sonnet and the Claude 4 family accept the extended
        # thinking parameter; 3.5 and earlier must not receive it.
        model_l = chosen_model.lower()
        supports_thinking = (
            "claude-3-7" in model_l
            or "claude-sonnet-4" in model_l
            or "claude-opus-4" in model_l
            or (model_l.startswith("claude-4") or ":4" in model_l)
        )
        thinking_budget = effort_cfg["anthropic"] if supports_thinking else None

        if thinking_budget is None and effort_cfg["hint"]:
            messages = append_effort_hint(messages, effort_cfg["hint"])
            # Rebuild the message list with the hint applied.
            user_assistant_messages = []
            for m in messages:
                if m.role == "system":
                    continue
                if m.images:
                    content_parts: list[dict[str, Any]] = [{"type": "text", "text": m.content}]
                    for img in m.images:
                        media_type = "image/jpeg"
                        b64_data = img
                        if "data:" in img and ";base64," in img:
                            prefix, b64_data = img.split(";base64,")
                            media_type = prefix.replace("data:", "")
                        content_parts.append(
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": media_type,
                                    "data": b64_data,
                                },
                            }
                        )
                    user_assistant_messages.append({"role": m.role, "content": content_parts})
                else:
                    user_assistant_messages.append({"role": m.role, "content": m.content})

        payload: dict[str, Any] = {
            "model": chosen_model,
            "messages": user_assistant_messages,
            "max_tokens": max(int(effort_cfg["max_tokens"] or 2048), (thinking_budget or 0) + 300),
            "temperature": 1.0 if thinking_budget else float(effort_cfg["temperature"]),
            "stream": True,
        }
        if thinking_budget:
            payload["thinking"] = {"type": "enabled", "budget_tokens": int(thinking_budget)}
        if system_prompt.strip():
            payload["system"] = system_prompt.strip()

        yield NexusStatusEvent(state="thinking")

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                async with client.stream(
                    "POST",
                    f"{app_config.provider_url('anthropic')}/messages",
                    headers={
                        "x-api-key": self.api_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    json=payload,
                ) as response:
                    if response.status_code != 200:
                        body = await response.aread()
                        try:
                            err_json = json.loads(body)
                            msg = err_json.get("error", {}).get("message") or body.decode(errors="replace")
                        except Exception:
                            msg = body.decode(errors="replace")
                        yield NexusErrorEvent(provider=self.id, message=f"Anthropic error (HTTP {response.status_code}): {msg}")
                        return

                    yield NexusStatusEvent(state="streaming")
                    current_event_type = ""
                    async for line in response.aiter_lines():
                        line = line.strip()
                        if line.startswith("event: "):
                            current_event_type = line[7:].strip()
                            continue
                        if not line.startswith("data: "):
                            continue
                        data_part = line[6:].strip()
                        if not data_part:
                            continue
                        try:
                            parsed = json.loads(data_part)
                            if current_event_type == "content_block_delta" or parsed.get("type") == "content_block_delta":
                                delta = parsed.get("delta", {})
                                if delta.get("type") == "text_delta":
                                    text = delta.get("text", "")
                                    if text:
                                        yield NexusDeltaEvent(text=text)
                                elif delta.get("type") == "thinking_delta":
                                    # Extended thinking (display-only).
                                    thinking = delta.get("thinking", "")
                                    if thinking:
                                        yield NexusThinkingDeltaEvent(text=thinking)
                            elif current_event_type == "message_stop" or parsed.get("type") == "message_stop":
                                break
                        except Exception:
                            continue

        except Exception as exc:
            yield NexusErrorEvent(provider=self.id, message=f"Anthropic connection failed: {exc}")
