"""OpenAI LLM provider for Nexus."""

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

OPENAI_DEFAULT_MODELS = [
    "gpt-4o-mini",
    "gpt-4o",
    "gpt-4-turbo",
    "gpt-3.5-turbo",
    "o1-mini",
    "o3-mini",
]


class OpenAIProvider(BaseLLMProvider):
    """OpenAI API provider."""

    id = "openai"
    name = "OpenAI"
    description = "Cloud models from OpenAI (GPT-4o, GPT-4o-mini, etc.)."
    is_online = True
    requires_api_key = True
    env_var = "OPENAI_API_KEY"
    default_model = "gpt-4o-mini"

    async def list_models(self) -> list[str]:
        if not self.api_key:
            return list(OPENAI_DEFAULT_MODELS)
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                res = await client.get(
                    f"{app_config.provider_url('openai')}/models",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
                if res.status_code == 200:
                    data = res.json()
                    models = [m.get("id", "") for m in data.get("data", [])]
                    chat_models = [
                        m for m in models
                        if any(k in m for k in ("gpt-4", "gpt-3.5", "o1", "o3", "chatgpt"))
                    ]
                    return sorted(chat_models) if chat_models else list(OPENAI_DEFAULT_MODELS)
        except Exception as exc:
            logger.debug("OpenAI list_models error: %s", exc)
        return list(OPENAI_DEFAULT_MODELS)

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
                message="OPENAI_API_KEY environment variable is not set.",
            )
            return

        chosen_model = (model or self.current_model or self.default_model).strip()
        effort_cfg = apply_effort(
            kwargs.get("thinking_effort") or kwargs.get("reasoning_effort"),
            model=chosen_model, temperature=temperature, max_tokens=max_tokens,
        )
        if effort_cfg["hint"]:
            messages = append_effort_hint(messages, effort_cfg["hint"])

        yield NexusStatusEvent(state="connecting")

        formatted_messages = []
        for m in messages:
            if m.images:
                content_parts: list[dict[str, Any]] = [{"type": "text", "text": m.content}]
                for img in m.images:
                    url = img if img.startswith("data:") else f"data:image/jpeg;base64,{img}"
                    content_parts.append({"type": "image_url", "image_url": {"url": url}})
                formatted_messages.append({"role": m.role, "content": content_parts})
            else:
                formatted_messages.append({"role": m.role, "content": m.content})

        payload: dict[str, Any] = {
            "model": chosen_model,
            "messages": formatted_messages,
            "stream": True,
        }
        # o-series reasoning models reject the temperature parameter and take
        # reasoning_effort instead; gpt-* models take temperature.
        if effort_cfg["reasoning_effort"]:
            payload["reasoning_effort"] = effort_cfg["reasoning_effort"]
        else:
            payload["temperature"] = effort_cfg["temperature"]
        if effort_cfg["max_tokens"]:
            payload["max_tokens"] = effort_cfg["max_tokens"]

        yield NexusStatusEvent(state="thinking")

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                async with client.stream(
                    "POST",
                    f"{app_config.provider_url('openai')}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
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
                        yield NexusErrorEvent(provider=self.id, message=f"OpenAI error (HTTP {response.status_code}): {msg}")
                        return

                    yield NexusStatusEvent(state="streaming")
                    async for line in response.aiter_lines():
                        line = line.strip()
                        if not line or not line.startswith("data: "):
                            continue
                        data_part = line[6:].strip()
                        if data_part == "[DONE]":
                            break
                        try:
                            parsed = json.loads(data_part)
                            choices = parsed.get("choices", [])
                            if choices:
                                delta = choices[0].get("delta", {})
                                # o-series reasoning models stream their
                                # chain-of-thought in ``delta.reasoning``.
                                reasoning = delta.get("reasoning") or delta.get("reasoning_content") or ""
                                if isinstance(reasoning, str) and reasoning:
                                    yield NexusThinkingDeltaEvent(text=reasoning)
                                text = delta.get("content", "")
                                if text:
                                    yield NexusDeltaEvent(text=text)
                        except Exception:
                            continue

        except Exception as exc:
            yield NexusErrorEvent(provider=self.id, message=f"OpenAI connection failed: {exc}")
