"""Ollama local/offline LLM provider.

Discovers existing local models through Ollama's local HTTP API without moving,
copying, downloading, or touching model storage on disk, and never sets OLLAMA_MODELS.
Never auto-pulls models. Provides memory safety warnings for models exceeding 7B.
"""

from __future__ import annotations

import json
import logging
import time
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

# Default host if OLLAMA_HOST is not set

# The dashboard polls /api/nexus/status regularly; every poll used to pay
# the daemon probe (a full HTTP timeout when the daemon was dead-but-
# listening — ~3 s each on the owner's machine). The last probe answer is
# cached for this many seconds. Real chat attempts bypass the cache with
# force=True so a just-started or just-died daemon is never masked.
DAEMON_CACHE_TTL = 5.0


class OllamaProvider(BaseLLMProvider):
    """Local offline LLM provider running against Ollama daemon."""

    id = "ollama"
    name = "Ollama"
    description = "Local offline LLM runner on your CPU. Private, free, zero API keys required."
    is_online = False
    requires_api_key = False
    env_var = None
    default_model = "llama3.2:1b"

    def __init__(self, current_model: str | None = None, online_enabled: bool = False, base_url: str | None = None) -> None:
        super().__init__(current_model=current_model, online_enabled=online_enabled)
        self.base_url = (base_url or app_config.provider_url("ollama")).rstrip("/")
        self._available_models_cache: list[str] = []
        self._daemon_available: bool | None = None
        self._daemon_probe_alive: bool | None = None
        self._daemon_probe_at: float | None = None

    def check_daemon_alive(self, timeout: float = 1.5, force: bool = False) -> bool:
        """Ping the local Ollama daemon to see if it is running.

        The answer is cached for ``DAEMON_CACHE_TTL`` seconds so status
        polls don't each pay the probe. ``force=True`` bypasses the cache
        (used right before a real chat attempt, where a just-started or
        just-died daemon must not be masked by a stale answer).
        """
        if (
            not force
            and self._daemon_probe_alive is not None
            and self._daemon_probe_at is not None
            and (time.monotonic() - self._daemon_probe_at) < DAEMON_CACHE_TTL
        ):
            return self._daemon_probe_alive
        alive = self._probe_daemon(timeout)
        self._daemon_probe_alive = alive
        self._daemon_probe_at = time.monotonic()
        return alive

    def _probe_daemon(self, timeout: float) -> bool:
        try:
            # Connect cap tighter than the total timeout: a listening but
            # dead daemon must fail fast instead of holding the full slot.
            with httpx.Client(timeout=httpx.Timeout(timeout, connect=0.5)) as client:
                res = client.get(f"{self.base_url}/api/version")
                return res.status_code == 200
        except Exception:
            return False

    def missing_requirement(self) -> str | None:
        """Check if daemon is reachable without pulling or altering files."""
        if not self.check_daemon_alive():
            return (
                f"Ollama is not running at {self.base_url}. "
                "Start Ollama locally or run 'ollama serve' to enable offline LLM."
            )
        return None

    async def list_models(self) -> list[str]:
        """Fetch locally installed models dynamically from /api/tags."""
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                res = await client.get(f"{self.base_url}/api/tags")
                if res.status_code == 200:
                    data = res.json()
                    models_list = data.get("models", [])
                    names = [str(m.get("name") or m.get("model") or "").strip() for m in models_list]
                    clean_names = [n for n in names if n]
                    self._available_models_cache = clean_names
                    return clean_names
        except Exception as exc:
            logger.debug("Ollama list_models error: %s", exc)
        return self._available_models_cache

    def validate_model(self, model: str) -> tuple[bool, str | None]:
        candidate = (model or "").strip()
        if not candidate:
            return False, "Model name cannot be empty."

        # Memory advisory for 8GB RAM laptops (Ryzen 5700U with ~6-7.5GB available)
        lower = candidate.lower()
        if any(marker in lower for marker in ["13b", "14b", "30b", "32b", "70b"]):
            return (
                True,
                f"Warning: Model '{candidate}' is >7B parameters and will likely exceed available RAM on this machine without dedicated swap. Recommended: 1B-3B or 7B Q4_K_M quantized.",
            )
        return True, None

    async def stream_chat(
        self,
        messages: list[NexusMessage],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = 2048,
        **kwargs: Any,
    ) -> AsyncIterator[NexusEvent]:
        chosen_model = (model or self.current_model or self.default_model).strip()
        if not chosen_model:
            yield NexusErrorEvent(provider=self.id, message="No model specified for Ollama.")
            return

        # Check daemon availability — fresh, never the cached answer: this
        # is the real attempt, and a daemon that just started or died in
        # the last DAEMON_CACHE_TTL seconds must be handled honestly.
        if not self.check_daemon_alive(force=True):
            yield NexusErrorEvent(
                provider=self.id,
                message=f"Ollama is offline or unreachable at {self.base_url}. Start Ollama locally with 'ollama serve'.",
            )
            return

        yield NexusStatusEvent(state="connecting")

        formatted_messages = []
        for m in messages:
            msg_dict: dict[str, Any] = {"role": m.role, "content": m.content}
            if m.images:
                clean_imgs = []
                for img in m.images:
                    if "base64," in img:
                        clean_imgs.append(img.split("base64,")[1])
                    else:
                        clean_imgs.append(img)
                msg_dict["images"] = clean_imgs
            formatted_messages.append(msg_dict)

        effort_cfg = apply_effort(
            kwargs.get("thinking_effort") or kwargs.get("reasoning_effort"),
            model=chosen_model, temperature=temperature, max_tokens=max_tokens,
        )
        if effort_cfg["hint"]:
            messages = append_effort_hint(messages, effort_cfg["hint"])
            # Rebuild the already-formatted list with the hint applied.
            if formatted_messages:
                for m, msg_dict in zip(messages, formatted_messages):
                    msg_dict["content"] = m.content

        options: dict[str, Any] = {
            "temperature": effort_cfg["temperature"],
            "num_predict": int(effort_cfg["max_tokens"] or 2048),
        }
        # "think" is only valid on reasoning models (r1/qwen3/...); Ollama
        # ignores it elsewhere but we keep the request clean regardless.
        if effort_cfg["ollama_think"]:
            options["think"] = True
        elif effort_cfg["effort"] == "off" and any(
            tag in chosen_model.lower() for tag in ("r1", "qwen3", "deepseek", "qwq", "reason")
        ):
            options["think"] = False

        payload = {
            "model": chosen_model,
            "messages": formatted_messages,
            "stream": True,
            "options": options,
        }

        yield NexusStatusEvent(state="thinking")

        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                async with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as response:
                    if response.status_code == 404:
                        yield NexusErrorEvent(
                            provider=self.id,
                            message=f"Model '{chosen_model}' is not installed in local Ollama. Run 'ollama pull {chosen_model}' in your terminal first.",
                        )
                        return
                    if response.status_code != 200:
                        body = await response.aread()
                        yield NexusErrorEvent(
                            provider=self.id,
                            message=f"Ollama returned HTTP {response.status_code}: {body.decode(errors='replace')}",
                        )
                        return

                    yield NexusStatusEvent(state="streaming")
                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        try:
                            chunk_data = json.loads(line)
                        except Exception:
                            continue

                        delta_msg = chunk_data.get("message", {})
                        # Reasoning models (think: true) stream their
                        # chain-of-thought in ``message.thinking``.
                        thinking = delta_msg.get("thinking", "")
                        if isinstance(thinking, str) and thinking:
                            yield NexusThinkingDeltaEvent(text=thinking)
                        delta_text = delta_msg.get("content", "")
                        if delta_text:
                            yield NexusDeltaEvent(text=delta_text)

                        if chunk_data.get("done", False):
                            break

        except httpx.ConnectError:
            yield NexusErrorEvent(
                provider=self.id,
                message=f"Connection refused at {self.base_url}. Ollama service is not running.",
            )
        except Exception as exc:
            logger.exception("Ollama stream error")
            yield NexusErrorEvent(provider=self.id, message=f"Ollama streaming failed: {exc}")
