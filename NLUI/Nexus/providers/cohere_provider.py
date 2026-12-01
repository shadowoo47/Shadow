"""Cohere LLM provider for Nexus.

Serves two distinct roles in Shadow:

1. **A normal chat provider** (``cohere``) using the Cohere v2 Chat API, so
   Command models can be selected as the brain in the dashboard like any
   other provider.

2. **The classification brain** (``NLUI/query_classification.py``) — the
   "first-layer decision-making model". Classification calls go through
   :func:`classify` in the query-classification module, which talks to the
   same endpoint but with a dedicated preamble and a tiny token ceiling so
   routing costs a few hundred tokens instead of a full answer.
"""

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

COHERE_DEFAULT_MODELS = [
    "command-a-03-2025",
    "command-a-reasoning-08-2025",
    "command-r-plus-08-2024",
    "command-r-08-2024",
    "command-r7b-12-2024",
]

# Cohere's list endpoint only returns a subset on some keys; the defaults
# above are the models Shadow knows how to drive.
def _cohere_base() -> str:
    return app_config.provider_url("cohere")


def cohere_messages(messages: list[NexusMessage]) -> list[dict[str, Any]]:
    """Convert Nexus messages into Cohere v2 chat messages.

    Cohere v2 accepts ``system`` / ``user`` / ``assistant`` / ``tool`` roles.
    Multimodal content is flattened to its text part because Cohere's chat
    endpoint does not accept OpenAI-style image parts.
    """

    out: list[dict[str, Any]] = []
    for m in format_openai_messages(messages):
        content = m.get("content")
        if isinstance(content, list):
            # Flatten [{"type":"text","text":...}, {"type":"image_url",...}]
            text = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
            content = text
        role = m.get("role")
        if role not in ("system", "user", "assistant", "tool"):
            role = "user"
        if content is None:
            continue
        out.append({"role": role, "content": content})
    return out


class CohereProvider(BaseLLMProvider):
    """Cohere Command models via the v2 Chat API."""

    id = "cohere"
    name = "Cohere"
    description = "Query classifier. Decides which tool a message belongs to before the brain answers. Not a chat brain — pick any brain and classification still runs."
    is_online = True
    requires_api_key = True
    env_var = "COHERE_API_KEY"
    # Not offered as the chatting brain (see NexusProviderInfo.classifier_only).
    classifier_only = True

    # command-a-03-2025 is the model the JARVIS reference project used for its
    # first-layer decision making; it is fast and cheap for short outputs.
    default_model = "command-a-03-2025"

    async def list_models(self) -> list[str]:
        if not self.api_key:
            return list(COHERE_DEFAULT_MODELS)
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                res = await client.get(
                    f"{_cohere_base()}/v1/models",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
                if res.status_code == 200:
                    data = res.json()
                    raw = data.get("models") or []
                    models: list[str] = []
                    for m in raw:
                        mid = m.get("name") or m.get("id") if isinstance(m, dict) else str(m)
                        if not mid:
                            continue
                        # Only chat-capable models belong in the LLM picker.
                        endpoints = (m.get("endpoints") or []) if isinstance(m, dict) else []
                        if endpoints and "chat" not in endpoints:
                            continue
                        if any(tag in mid.lower() for tag in ("embed", "rerank", "classify")):
                            continue
                        models.append(mid)
                    if models:
                        return sorted(dict.fromkeys(models))
        except Exception as exc:
            logger.debug("Cohere list_models error: %s", exc)
        return list(COHERE_DEFAULT_MODELS)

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
                message="COHERE_API_KEY environment variable is not set.",
            )
            return

        chosen_model = (model or self.current_model or self.default_model).strip()
        effort_cfg = apply_effort(
            kwargs.get("thinking_effort") or kwargs.get("reasoning_effort"),
            model=chosen_model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        if effort_cfg["hint"]:
            messages = append_effort_hint(messages, effort_cfg["hint"])

        yield NexusStatusEvent(state="connecting")

        payload: dict[str, Any] = {
            "model": chosen_model,
            "messages": cohere_messages(messages),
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
                    f"{_cohere_base()}/v2/chat",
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
                            msg = err_json.get("message") or body.decode("utf-8", "replace")
                        except Exception:
                            msg = body.decode("utf-8", "replace")
                        yield NexusErrorEvent(
                            provider=self.id,
                            message=f"Cohere error (HTTP {response.status_code}): {msg}",
                        )
                        return

                    yield NexusStatusEvent(state="streaming")

                    async for line in response.aiter_lines():
                        line = line.strip()
                        if not line.startswith("data:"):
                            continue
                        data_part = line[5:].strip()
                        if not data_part:
                            continue
                        try:
                            parsed = json.loads(data_part)
                        except Exception:
                            continue

                        if parsed.get("type") != "content-delta":
                            continue
                        delta = parsed.get("delta") or {}
                        message = delta.get("message") or {}
                        content = message.get("content") or {}
                        text = content.get("text")
                        if text:
                            yield NexusDeltaEvent(text=text)

        except Exception as exc:
            yield NexusErrorEvent(
                provider=self.id, message=f"Cohere connection failed: {exc}"
            )
