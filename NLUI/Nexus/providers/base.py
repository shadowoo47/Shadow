"""Base provider interface for Nexus LLM brain."""

from __future__ import annotations

import abc
from typing import Any, AsyncIterator
from ..types import NexusEvent, NexusMessage, NexusProviderInfo

import app_config  # noqa: E402  (central env-backed settings)


# -- Thinking-effort support -------------------------------------------------
#
# The dashboard exposes a Claude-Desktop-style effort selector
# (off / low / medium / high). Every provider translates it into whatever the
# backend actually supports: native reasoning parameters where they exist
# (OpenRouter ``reasoning``, OpenAI ``reasoning_effort``, Anthropic
# ``thinking`` budgets, Ollama ``think``) and — everywhere else — a bounded
# max_tokens ceiling plus a short behavioural hint, so "off" genuinely stops
# the model from reasoning at length and "high" is allowed to think more.

EFFORT_LEVELS = ("off", "low", "medium", "high")

EFFORT_BUDGETS: dict[str, dict[str, Any]] = {
    # ceiling applied when the caller did not set one; native thinking budgets
    "off":    {"max_tokens": 400,  "temperature": 0.4, "anthropic": None,   "ollama_think": False, "hint": "Answer directly and concisely. Do not show step-by-step reasoning."},
    "low":    {"max_tokens": 800,  "temperature": 0.5, "anthropic": 1024,   "ollama_think": False, "hint": "Keep the answer brief. Reason only minimally, if at all."},
    "medium": {"max_tokens": 2048, "temperature": 0.7, "anthropic": 4096,   "ollama_think": False, "hint": ""},
    "high":   {"max_tokens": 4096, "temperature": 0.7, "anthropic": 10240,  "ollama_think": True,  "hint": "Take your time and reason thoroughly before answering. Be complete but stay on topic."},
}


def normalize_effort(effort: str | None) -> str:
    """Clamp any incoming effort value to a known level (default medium)."""

    key = str(effort or "medium").strip().lower()
    return key if key in EFFORT_BUDGETS else "medium"


def apply_effort(
    effort: str | None,
    *,
    model: str,
    temperature: float,
    max_tokens: int | None,
) -> dict[str, Any]:
    """Resolve one effort level into concrete request adjustments.

    Returns a dict with:
      effort           – the normalized level
      temperature      – adjusted sampling temperature
      max_tokens       – bounded output ceiling
      reasoning        – OpenRouter-style {"effort": ...} or None
      reasoning_effort – OpenAI o-series "minimal/low/medium/high" or None
      anthropic        – thinking budget tokens or None
      ollama_think     – True only for high effort (and reasoning models)
      hint             – short behavioural suffix for providers without
                         native thinking support ("" means none)
    """

    level = normalize_effort(effort)
    budget = EFFORT_BUDGETS[level]

    adjusted_max = int(max_tokens or budget["max_tokens"])
    adjusted_max = min(adjusted_max, budget["max_tokens"]) if level in ("off", "low") else max(adjusted_max, min(budget["max_tokens"], 4096))

    # OpenRouter "reasoning" values (off maps to minimal so thinking models
    # stay short; providers without thinking ignore the field harmlessly).
    reasoning_map = {"off": "minimal", "low": "low", "medium": "medium", "high": "high"}
    # OpenAI o-series uses the same scale; only send it for reasoning models.
    is_openai_reasoning = bool(model) and model.lower().split("-")[0].startswith("o")

    return {
        "effort": level,
        "temperature": float(budget["temperature"]) if level in ("off", "low") else float(temperature),
        "max_tokens": adjusted_max,
        "reasoning": {"effort": reasoning_map[level]},
        "reasoning_effort": reasoning_map[level] if is_openai_reasoning else None,
        "anthropic": budget["anthropic"],
        "ollama_think": bool(budget["ollama_think"]) and bool(model) and any(
            tag in model.lower() for tag in ("r1", "qwen3", "deepseek", "think", "reason", "qwq")
        ),
        "hint": str(budget["hint"]),
    }


def append_effort_hint(messages: list[NexusMessage], hint: str) -> list[NexusMessage]:
    """Append a behavioural hint for providers without native thinking.

    The hint is added to the most recent user message (falling back to the
    system message) so every chat-completions style API can carry it.
    """

    if not hint or not messages:
        return messages

    target_index = None
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].role == "user":
            target_index = i
            break
    if target_index is None:
        for i in range(len(messages) - 1, -1, -1):
            if messages[i].role == "system":
                target_index = i
                break
    if target_index is None:
        return messages

    updated = list(messages)
    msg = updated[target_index]
    clone = msg.model_copy() if hasattr(msg, "model_copy") else msg
    clone.content = f"{clone.content}\n\n[{hint}]"
    updated[target_index] = clone
    return updated


def format_openai_messages(messages: list[NexusMessage]) -> list[dict[str, Any]]:
    """Format Nexus messages with multimodal images for OpenAI-compatible APIs."""
    formatted: list[dict[str, Any]] = []
    for m in messages:
        if m.images:
            content_parts: list[dict[str, Any]] = [{"type": "text", "text": m.content}]
            for img in m.images:
                url = img if img.startswith("data:") or img.startswith("http") else f"data:image/jpeg;base64,{img}"
                content_parts.append({"type": "image_url", "image_url": {"url": url}})
            formatted.append({"role": m.role, "content": content_parts})
        else:
            formatted.append({"role": m.role, "content": m.content})
    return formatted


class BaseLLMProvider(abc.ABC):
    """Abstract base class for all Nexus LLM providers."""

    id: str = ""
    name: str = ""
    description: str = ""
    is_online: bool = True
    requires_api_key: bool = True
    env_var: str | None = None
    default_model: str = ""
    # Subclasses set True to hide themselves from the brain picker.
    classifier_only: bool = False

    def __init__(self, current_model: str | None = None, online_enabled: bool = False) -> None:
        self.current_model = current_model or self.default_model
        self.online_enabled = online_enabled

    @property
    def api_key(self) -> str:
        """The API key from the environment (.env.local), never from config.json."""
        if not self.env_var:
            return ""
        return app_config.secret(self.env_var)

    def is_ready(self) -> bool:
        """Whether this provider has all credentials and resources needed to execute."""
        return self.missing_requirement() is None

    def missing_requirement(self) -> str | None:
        """User-actionable requirement description if not ready, or None."""
        if self.requires_api_key:
            if not self.api_key:
                return f"{self.env_var} is not set (add it in Power Up or in .env.local)."
        return None

    def validate_model(self, model: str) -> tuple[bool, str | None]:
        """Validate candidate model name. Returns (is_valid, warning_or_error_message)."""
        candidate = (model or "").strip()
        if not candidate:
            return False, "Model name cannot be empty."
        return True, None

    @abc.abstractmethod
    async def list_models(self) -> list[str]:
        """Fetch available models dynamically from provider."""
        raise NotImplementedError

    async def model_details(self) -> list[dict[str, Any]]:
        """Richer per-model metadata for the dashboard model picker.

        Returns a list of ``{"id": ..., "name": ..., "free": True|False|None}``
        where ``free`` is ``None`` when the provider does not expose pricing.
        Gateways like xKiro override this to mark Free models.
        """
        models = await self.list_models()
        return [{"id": m, "name": m, "free": None} for m in models]

    @abc.abstractmethod
    async def stream_chat(
        self,
        messages: list[NexusMessage],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = 2048,
        **kwargs: Any,
    ) -> AsyncIterator[NexusEvent]:
        """Stream normalized events for a chat conversation."""
        raise NotImplementedError

    def get_info(self, discovered_models: list[str] | None = None) -> NexusProviderInfo:
        """Return provider descriptor for UI and client APIs."""
        # Ask the requirement question ONCE. is_ready() used to call
        # missing_requirement() a second time, and probing providers paid
        # their probe (Ollama's daemon ping: a full timeout) on every
        # redundant call — ~3 s status polls on the owner's machine.
        missing = self.missing_requirement()
        return NexusProviderInfo(
            id=self.id,
            name=self.name,
            description=self.description,
            is_online=self.is_online,
            online_enabled=self.online_enabled,
            is_ready=missing is None,
            missing_requirement=missing,
            default_model=self.default_model,
            current_model=self.current_model,
            discovered_models=discovered_models if discovered_models is not None else [],
            requires_api_key=self.requires_api_key,
            supports_streaming=True,
            classifier_only=bool(getattr(self, "classifier_only", False)),
        )
