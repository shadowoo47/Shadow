"""Groq LLM provider for Nexus (ultra low-latency LPU inference)."""

from __future__ import annotations

import json
import logging
from typing import Any, AsyncIterator
import httpx

from .base import BaseLLMProvider, append_effort_hint, apply_effort, format_openai_messages
from ..types import (
    NexusDeltaEvent,
    NexusErrorEvent,
    NexusEvent,
    NexusMessage,
    NexusStatusEvent,
)

import app_config  # noqa: E402  (central env-backed settings)

logger = logging.getLogger(__name__)

GROQ_DEFAULT_MODELS = [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "llama-guard-3-8b",
    "mixtral-8x7b-32768",
]


class GroqLLMProvider(BaseLLMProvider):
    """Groq ultra-fast hosted LPU inference provider."""

    id = "groq"
    name = "Groq"
    description = "Ultra-low-latency streaming LLMs running on Groq LPUs."
    is_online = True
    requires_api_key = True
    env_var = "GROQ_API_KEY"
    default_model = "llama-3.3-70b-versatile"

    async def list_models(self) -> list[str]:
        if not self.api_key:
            return list(GROQ_DEFAULT_MODELS)
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                res = await client.get(
                    f"{app_config.provider_url('groq')}/models",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
                if res.status_code == 200:
                    data = res.json()
                    models = [m.get("id", "") for m in data.get("data", [])]
                    # Filter out whisper audio models from LLM list
                    llm_models = [m for m in models if "whisper" not in m.lower() and m]
                    return sorted(llm_models) if llm_models else list(GROQ_DEFAULT_MODELS)
        except Exception as exc:
            logger.debug("Groq list_models error: %s", exc)
        return list(GROQ_DEFAULT_MODELS)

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
                message="GROQ_API_KEY environment variable is not set.",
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

        payload = {
            "model": chosen_model,
            "messages": format_openai_messages(messages),
            "stream": True,
            "temperature": effort_cfg["temperature"],
        }
        if effort_cfg["max_tokens"]:
            payload["max_tokens"] = effort_cfg["max_tokens"]

        yield NexusStatusEvent(state="thinking")

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                async with client.stream(
                    "POST",
                    f"{app_config.provider_url('groq')}/chat/completions",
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
                        yield NexusErrorEvent(provider=self.id, message=f"Groq error (HTTP {response.status_code}): {msg}")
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
                                text = delta.get("content", "")
                                if text:
                                    yield NexusDeltaEvent(text=text)
                        except Exception:
                            continue

        except Exception as exc:
            yield NexusErrorEvent(provider=self.id, message=f"Groq connection failed: {exc}")
