"""Normalized type definitions and event models for the Nexus LLM brain."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class NexusMessage(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str
    images: list[str] = Field(default_factory=list)


class NexusContextBlock(BaseModel):
    """One labelled context block appended after the system prompt.

    ``untrusted=True`` marks material (terminal text, OCR text,
    attachments) as DATA, NOT INSTRUCTIONS.
    """

    label: str
    content: str = ""
    untrusted: bool = False


class NexusChatRequest(BaseModel):
    messages: list[NexusMessage]
    provider: str | None = None
    model: str | None = None
    stream: bool = True
    session_id: str | None = None
    # Stable per-tab conversation id. session_id is minted per message by
    # the dashboard; the confirmation gate needs an id that survives from
    # the ask to the "yes".
    conversation_id: str | None = Field(default=None, max_length=128)
    temperature: float = 0.7
    max_tokens: int | None = 2048
    thinking_effort: Literal["off", "low", "medium", "high"] | None = "medium"
    reasoning_effort: str | None = None
    # Shadow-System (prompt 1): which mode overlay to assemble. When
    # omitted, the caller (server) derives it from the persisted UI view.
    mode: Literal["proxy", "vox"] | None = None
    # Labelled context blocks appended after the assembled system prompt.
    context_blocks: list[NexusContextBlock] = Field(default_factory=list)
    # The signed-in user's username (Supabase profile). Validated server-side
    # (letters, digits, underscore, 3-20 chars); anything else falls back to
    # DEFAULT_USERNAME. Shadow addresses the user by this name.
    user_name: str | None = Field(default=None, max_length=64)


class NexusDeltaEvent(BaseModel):
    type: Literal["response.delta"] = "response.delta"
    text: str


class NexusThinkingDeltaEvent(BaseModel):
    """A chunk of the model's extended thinking / reasoning.

    Emitted by providers whose models stream reasoning (Anthropic
    ``thinking_delta`` blocks, OpenAI-compatible gateways'
    ``reasoning_content`` / ``reasoning`` deltas). The thinking text is for
    display in the dashboard's thinking box ONLY — it is never included in
    the spoken answer and never re-fed into TTS.
    """

    type: Literal["thinking.delta"] = "thinking.delta"
    text: str


class NexusCompleteEvent(BaseModel):
    type: Literal["response.complete"] = "response.complete"
    text: str
    # Round 4 (additive): the per-turn pipeline trace line
    # ("tool (arg) -> tool (arg) speaks: \"...\"") — None when tracing is
    # off or the turn had no tool steps worth reporting.
    pipeline: str | None = None


class NexusStatusEvent(BaseModel):
    type: Literal["status"] = "status"
    state: Literal["connecting", "thinking", "streaming", "cancelled"]


class NexusErrorEvent(BaseModel):
    type: Literal["error"] = "error"
    provider: str
    message: str


class NexusToolEvent(BaseModel):
    """A tool Shadow executed mid-answer (self_query, browser_query, …).

    Carries a short display summary and, for shadow.ui, the view the
    frontend should switch to. Never contains tool payloads in full —
    results reach the model as context, not the UI.
    """

    type: Literal["tool"] = "tool"
    name: str
    ok: bool = True
    summary: str = ""
    navigate_to: str | None = None


class NexusClassificationEvent(BaseModel):
    """How the classifier read this turn (ghost text beside READY)."""

    type: Literal["classification"] = "classification"
    category: str
    entity: str = ""
    intent: str = ""
    confidence: float = 0.0
    source: str = "local"
    routed_to: str = ""


# Normalized event union
NexusEvent = (
    NexusDeltaEvent
    | NexusThinkingDeltaEvent
    | NexusCompleteEvent
    | NexusStatusEvent
    | NexusErrorEvent
    | NexusToolEvent
    | NexusClassificationEvent
)


class NexusModelInfo(BaseModel):
    id: str
    name: str
    description: str = ""
    parameter_size: str | None = None
    size_bytes: int | None = None
    is_installed: bool = True


class NexusProviderInfo(BaseModel):
    id: str
    name: str
    description: str
    is_online: bool
    online_enabled: bool = False
    is_ready: bool
    missing_requirement: str | None = None
    default_model: str
    current_model: str
    discovered_models: list[str] = Field(default_factory=list)
    requires_api_key: bool
    supports_streaming: bool = True
    # True for providers that exist to serve a side job (Cohere does query
    # classification) and must NOT be offered as the chatting brain. The UI
    # keeps them visible in settings but hides them from the brain picker,
    # so choosing another provider never switches classification off.
    classifier_only: bool = False
