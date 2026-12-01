"""xKiro LLM provider for Nexus."""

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
    NexusThinkingDeltaEvent,
)

import app_config  # noqa: E402  (central env-backed settings)

logger = logging.getLogger(__name__)

DEFAULT_XKIRO_MODELS = [
    "qwen/qwen3.7-flash:free",
    "qwen/qwen3.8-omni-flash:free",
    "deepseek/deepseek-v4.1-flash:free",
    "qwen/qwen3.7-plus:free",
    "qwen/qwen3.6-plus:free",
    "qwen/qwen3.8-max:free",
    "qwen/qwen3.7-max:free",
    "openai/gpt-5.6-sol",
    "google/gemini-3-flash",
    "anthropic/claude-opus-5",
    "anthropic/claude-opus-4.8",
    "anthropic/claude-fable-5-1",
]


class XKiroProvider(BaseLLMProvider):
    """xKiro API provider."""

    id = "xkiro"
    name = "xKiro"
    description = "xKiro high-efficiency intelligence models."
    is_online = True
    requires_api_key = True
    env_var = "XKIRO_API_KEY"
    default_model = "qwen/qwen3.7-flash:free"

    def __init__(self, current_model: str | None = None, online_enabled: bool = False, base_url: str | None = None) -> None:
        super().__init__(current_model=current_model, online_enabled=online_enabled)
        self.base_url = (base_url or app_config.provider_url("xkiro")).rstrip("/")

    async def _fetch_raw_models(self) -> list[dict[str, Any]]:
        """Fetch the raw /models objects from xKiro (empty list on failure)."""
        if not self.api_key:
            return []
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                res = await client.get(
                    f"{self.base_url}/models",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
                if res.status_code == 200:
                    return [m for m in res.json().get("data", []) if isinstance(m, dict) and m.get("id")]
        except Exception as exc:
            logger.debug("xKiro list_models error: %s", exc)
        return []

    @staticmethod
    def _model_is_free(model: dict[str, Any]) -> bool | None:
        """Classify an xKiro model object as free / paid / unknown (None)."""
        mid = str(model.get("id", ""))
        if ":free" in mid.lower():
            return True
        if model.get("free") is True:
            return True
        pricing = model.get("pricing")
        if isinstance(pricing, dict) and pricing:
            try:
                if all(float(v) == 0 for v in pricing.values()):
                    return True
                return False
            except (TypeError, ValueError):
                pass
        for key in ("price", "cost"):
            if key in model:
                try:
                    return float(model[key]) == 0
                except (TypeError, ValueError):
                    pass
        return None

    async def list_models(self) -> list[str]:
        raw = await self._fetch_raw_models()
        discovered = [str(m.get("id", "")) for m in raw if m.get("id")]
        merged: list[str] = []
        seen: set[str] = set()
        for mid in [*discovered, *DEFAULT_XKIRO_MODELS]:
            if mid and mid not in seen:
                seen.add(mid)
                merged.append(mid)
        return merged or list(DEFAULT_XKIRO_MODELS)

    async def model_details(self) -> list[dict[str, Any]]:
        raw = await self._fetch_raw_models()
        details: list[dict[str, Any]] = []
        seen: set[str] = set()
        for m in raw:
            mid = str(m.get("id", ""))
            if not mid or mid in seen:
                continue
            seen.add(mid)
            details.append({"id": mid, "name": str(m.get("name") or mid), "free": self._model_is_free(m)})
        # Always keep the known free catalogue visible even if the API omits it.
        for mid in DEFAULT_XKIRO_MODELS:
            if mid in seen:
                continue
            seen.add(mid)
            details.append({"id": mid, "name": mid, "free": True if ":free" in mid.lower() else None})
        return details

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
                message="XKIRO_API_KEY environment variable is not set.",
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
        # xKiro speaks OpenAI-style reasoning_effort; "off" means: no reasoning.
        if effort_cfg["effort"] in ("low", "medium", "high"):
            payload["reasoning_effort"] = effort_cfg["effort"]

        yield NexusStatusEvent(state="thinking")

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/chat/completions",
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
                        yield NexusErrorEvent(provider=self.id, message=f"xKiro error (HTTP {response.status_code}): {msg}")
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
                                # Reasoning models stream their chain-of-thought
                                # in a separate field (OpenAI-style
                                # ``reasoning_content``; some gateways use
                                # ``reasoning``). Display-only — it is never
                                # part of the answer text.
                                reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
                                if isinstance(reasoning, str) and reasoning:
                                    yield NexusThinkingDeltaEvent(text=reasoning)
                                text = delta.get("content", "")
                                if text:
                                    yield NexusDeltaEvent(text=text)
                        except Exception:
                            continue

        except Exception as exc:
            yield NexusErrorEvent(provider=self.id, message=f"xKiro connection failed: {exc}")
