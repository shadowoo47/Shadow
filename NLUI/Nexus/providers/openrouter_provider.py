"""OpenRouter unified model provider for Nexus."""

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

OPENROUTER_DEFAULT_MODELS = [
    "meta-llama/llama-3.3-70b-instruct",
    "anthropic/claude-3.5-haiku",
    "google/gemini-2.0-flash-exp:free",
    "mistralai/mistral-large-2411",
    "deepseek/deepseek-chat",
]


class OpenRouterProvider(BaseLLMProvider):
    """OpenRouter unified multi-model inference provider."""

    id = "openrouter"
    name = "OpenRouter"
    description = "Access to 100+ open and proprietary models through a single key."
    is_online = True
    requires_api_key = True
    env_var = "OPENROUTER_API_KEY"
    default_model = "meta-llama/llama-3.3-70b-instruct"

    async def list_models(self) -> list[str]:
        if not self.api_key:
            return list(OPENROUTER_DEFAULT_MODELS)
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                res = await client.get(
                    f"{app_config.provider_url('openrouter')}/models",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
                if res.status_code == 200:
                    data = res.json()
                    models = [m.get("id", "") for m in data.get("data", [])]
                    clean = [m for m in models if m]
                    return clean[:50] if clean else list(OPENROUTER_DEFAULT_MODELS)
        except Exception as exc:
            logger.debug("OpenRouter list_models error: %s", exc)
        return list(OPENROUTER_DEFAULT_MODELS)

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
                message="OPENROUTER_API_KEY environment variable is not set.",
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

        payload = {
            "model": chosen_model,
            "messages": formatted_messages,
            "stream": True,
            "temperature": effort_cfg["temperature"],
        }
        if effort_cfg["max_tokens"]:
            payload["max_tokens"] = effort_cfg["max_tokens"]
        # Native reasoning control: OpenRouter forwards this to thinking
        # models (deepseek-r1, o1/o3, ...) and ignores it for plain models.
        if effort_cfg["reasoning"]:
            payload["reasoning"] = effort_cfg["reasoning"]

        yield NexusStatusEvent(state="thinking")

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                async with client.stream(
                    "POST",
                    f"{app_config.provider_url('openrouter')}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "HTTP-Referer": "http://localhost:8443",
                        "X-Title": "SHADOW Voice Assistant",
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
                        yield NexusErrorEvent(provider=self.id, message=f"OpenRouter error (HTTP {response.status_code}): {msg}")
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
                                # OpenRouter streams chain-of-thought in
                                # ``delta.reasoning`` for thinking models.
                                reasoning = delta.get("reasoning") or delta.get("reasoning_content") or ""
                                if isinstance(reasoning, str) and reasoning:
                                    yield NexusThinkingDeltaEvent(text=reasoning)
                                text = delta.get("content", "")
                                if text:
                                    yield NexusDeltaEvent(text=text)
                        except Exception:
                            continue

        except Exception as exc:
            yield NexusErrorEvent(provider=self.id, message=f"OpenRouter connection failed: {exc}")
