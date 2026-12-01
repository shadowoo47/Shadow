"""Orchestrator for the speech-to-text providers.

This module owns the provider lifecycle for the auditory input system:
it resolves slash commands to provider instances, caches each instance
until first use, routes file transcription and microphone listening to
the active provider, and exposes a small thread-safe stream bus that
the WebSocket route subscribes to.

Every public function returns ``{"success": bool, "message": str,
"data": Any}`` and never lets an exception escape; external failures
become short human-readable messages.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Callable

from stt_providers import (
    DEFAULT_COMMAND,
    GeminiSTTProvider,
    GroqSTTProvider,
    RealtimeSTTProvider,
    WhisperFileProvider,
)

logger = logging.getLogger(__name__)


#: Commands that capture a live microphone rather than reading files.
#: (Live microphone audio always flows through the RealtimeSTT stream
#: engine — WebRTC VAD + faster-whisper.)
_REALTIME_COMMANDS: frozenset[str] = frozenset({"/realtimestt", "/gemini-stt"})
#: Command used as the file-transcription fallback.
_FILE_FALLBACK_COMMAND: str = "/whisper-file"

#: Duck-typed view of a provider instance. All five provider classes
#: expose this exact surface (provider_id, label, command, is_ready,
#: missing_requirement, prepare, start, stop, transcribe); the engine
#: relies on it at runtime and annotates with this placeholder so the
#: registry stays lazily typed without a Protocol the differing start()
#: signatures would defeat.
STTProvider = Any

#: Command -> provider class registry. Construction stays lazy: classes
#: are only instantiated by :func:`_get_or_create_provider`.
_PROVIDER_FACTORIES: dict[str, Callable[[], Any]] = {
    "/realtimestt": RealtimeSTTProvider,
    "/whisper-file": WhisperFileProvider,
    "/groq-stt": GroqSTTProvider,
    "/gemini-stt": GeminiSTTProvider,
}

#: Display order for status listings.
_COMMAND_ORDER: tuple[str, ...] = tuple(_PROVIDER_FACTORIES.keys())

def _load_initial_command() -> str:
    try:
        from tts_config import load_config
        cfg = load_config()
        act = cfg.get("stt", {}).get("active_provider")
        mapping = {
            "realtimestt": "/realtimestt",
            "groq-stt": "/groq-stt",
            "gemini-stt": "/gemini-stt",
        }
        if act in mapping:
            return mapping[act]
        if act in ("whisper", "whisper-file", "vosk"):
            # Legacy values: the file engine (whisper-file) is no longer a
            # selectable mic provider, and Vosk was removed. The microphone
            # always uses the RealtimeSTT stream engine; file transcription
            # still falls back to whisper-file internally.
            logger.info("Legacy STT active_provider '%s' — defaulting the mic to /realtimestt", act)
            return "/realtimestt"
    except Exception:
        pass
    return DEFAULT_COMMAND

# -- module state --------------------------------------------------------

_state_lock = threading.Lock()
_provider_cache: dict[str, STTProvider] = {}
_active_command: str = _load_initial_command()
_listening: bool = False

_listeners_lock = threading.Lock()
_stream_listeners: list[Callable[[dict[str, str]], None]] = []


# -- stream bus ------------------------------------------------------------


def register_stream_listener(listener: Callable[[dict[str, str]], None]) -> Callable[[], None]:
    """Subscribe to transcription events; returns an unregister callable.

    Events are dicts with ``"type"`` (``"partial"``, ``"final"`` or
    ``"stopped"``) and ``"text"`` keys. Listeners run on provider worker
    threads, so they must be cheap and thread-safe.
    """
    with _listeners_lock:
        _stream_listeners.append(listener)

    def unregister() -> None:
        with _listeners_lock:
            try:
                _stream_listeners.remove(listener)
            except ValueError:
                pass

    return unregister


def _emit(event: dict[str, str]) -> None:
    """Fan one event out to every registered listener, swallowing errors."""
    with _listeners_lock:
        snapshot = list(_stream_listeners)
    for listener in snapshot:
        try:
            listener(event)
        except Exception:
            logger.exception("Auditory engine: stream listener raised")


def _on_provider_event(kind: str, text: str) -> None:
    """Bridge provider callbacks onto the stream bus."""
    if kind not in ("partial", "final"):
        return
    _emit({"type": kind, "text": text})


# -- internals -------------------------------------------------------------


def _get_or_create_provider(command: str) -> STTProvider:
    """Return the cached provider for a command, constructing on first use."""
    with _state_lock:
        cached = _provider_cache.get(command)
        if cached is not None:
            return cached
    factory = _PROVIDER_FACTORIES[command]
    provider: STTProvider = factory()
    with _state_lock:
        existing = _provider_cache.get(command)
        if existing is not None:
            return existing
        _provider_cache[command] = provider
    return provider


def _provider_descriptor(provider: STTProvider) -> dict[str, Any]:
    """Build the JSON-friendly descriptor for one provider."""
    return {
        "id": provider.provider_id,
        "label": provider.label,
        "command": provider.command,
        "isReady": bool(provider.is_ready),
    }


def _can_transcribe_files(provider: STTProvider) -> bool:
    """True for providers whose transcribe() reads audio files."""
    return provider.command not in _REALTIME_COMMANDS


def _stop_active_realtime_locked() -> None:
    """Stop the cached realtime provider if a session is live.

    Caller must NOT hold ``_state_lock``; provider stop() may join the
    worker thread that calls back into the engine.
    """
    global _listening
    with _state_lock:
        if not _listening:
            return
        command = _active_command
        provider = _provider_cache.get(command)
        _listening = False
    if provider is not None and command in _REALTIME_COMMANDS:
        try:
            provider.stop()
        except Exception:
            logger.exception("Auditory engine: provider stop failed")


# -- public API --------------------------------------------------------------


def get_active_stt_provider() -> dict[str, Any]:
    """Describe the currently active provider."""
    try:
        with _state_lock:
            command = _active_command
        provider = _get_or_create_provider(command)
        return {
            "success": True,
            "message": f"Active STT provider: {provider.label}.",
            "data": _provider_descriptor(provider),
        }
    except Exception as exc:
        logger.exception("Auditory engine: get_active_stt_provider failed")
        return {"success": False, "message": f"Could not read the active STT provider: {exc}", "data": None}


def set_stt_provider(command: str) -> dict[str, Any]:
    """Switch the active provider by its slash command.

    The switch is recorded even when the provider cannot be instantiated
    right now (e.g. its model is not downloaded yet): the user's choice must
    survive, and readiness is reported separately.
    """
    global _active_command
    try:
        normalized = command.strip() if isinstance(command, str) else ""
        if normalized not in _PROVIDER_FACTORIES:
            valid = ", ".join(_COMMAND_ORDER)
            return {
                "success": False,
                "message": f"Unknown STT command: {command!r}. Valid commands: {valid}.",
                "data": None,
            }
        note = ""
        try:
            provider = _get_or_create_provider(normalized)
        except Exception as build_error:  # model missing / engine not installed
            logger.warning("STT provider %s could not be built yet: %s", normalized, build_error)
            note = f" (not ready yet: {build_error})"
            provider = None
        _stop_active_realtime_locked()
        with _state_lock:
            _active_command = normalized
        descriptor = _provider_descriptor(provider) if provider is not None else {
            "id": _PROVIDER_IDS.get(normalized, normalized.lstrip("/")),
            "label": _PROVIDER_LABELS.get(normalized, normalized.lstrip("/")),
            "command": normalized,
            "isReady": False,
        }
        if descriptor["id"] == "whisper-file":
            descriptor["id"] = "whisper"
        return {
            "success": True,
            "message": f"STT provider switched to {descriptor['label']}.{note}",
            "data": descriptor,
        }
    except Exception as exc:
        logger.exception("Auditory engine: set_stt_provider failed")
        return {"success": False, "message": f"Could not switch STT provider: {exc}", "data": None}


def transcribe_file(file_path: str) -> dict[str, Any]:
    """Transcribe an audio file with the active or fallback provider."""
    try:
        candidate = str(file_path or "").strip()
        if not candidate:
            return {"success": False, "message": "No file path was provided.", "data": None}
        if not Path(candidate).is_file():
            return {"success": False, "message": f"File not found: {candidate}", "data": None}

        with _state_lock:
            command = _active_command
        provider = _get_or_create_provider(command)
        if not _can_transcribe_files(provider):
            provider = _get_or_create_provider(_FILE_FALLBACK_COMMAND)

        text = provider.transcribe(candidate)
        return {
            "success": True,
            "message": f"Transcribed with {provider.label}.",
            "data": {"text": text, "provider": provider.provider_id},
        }
    except Exception as exc:
        logger.exception("Auditory engine: transcribe_file failed")
        return {"success": False, "message": f"Transcription failed: {exc}", "data": None}


def transcribe_file_with(command: str, file_path: str) -> dict[str, Any]:
    """Transcribe with one named provider WITHOUT switching the active one.

    File uploads used to call set_stt_provider first, which stopped the
    live microphone and left the mic on the upload's provider.
    """
    try:
        provider = _get_or_create_provider(command)
        if not _can_transcribe_files(provider):
            return {"success": False, "message": f"{provider.label} cannot transcribe files.", "data": None}
        text = provider.transcribe(str(file_path))
        return {"success": True, "message": f"Transcribed with {provider.label}.",
                "data": {"text": text, "provider": provider.provider_id}}
    except Exception as exc:
        logger.warning("Auditory engine: %s transcription failed: %s", command, exc)
        return {"success": False, "message": f"Transcription failed: {exc}", "data": None}


def start_listening() -> dict[str, Any]:
    """Start microphone capture on the active realtime provider."""
    global _listening
    try:
        with _state_lock:
            if _listening:
                return {"success": True, "message": "Already listening.", "data": None}
            command = _active_command
        if command not in _REALTIME_COMMANDS:
            provider = _get_or_create_provider(command)
            return {
                "success": False,
                "message": f"{provider.label} transcribes files only; switch to /realtimestt or /gemini-stt to listen.",
                "data": None,
            }
        provider = _get_or_create_provider(command)
        missing = provider.missing_requirement()
        if missing:
            return {"success": False, "message": missing, "data": None}
        provider.start(_on_provider_event)
        with _state_lock:
            _listening = True
        return {"success": True, "message": f"Listening with {provider.label}.", "data": None}
    except Exception as exc:
        logger.exception("Auditory engine: start_listening failed")
        return {"success": False, "message": f"Could not start listening: {exc}", "data": None}


def stop_listening() -> dict[str, Any]:
    """Stop microphone capture and announce it on the stream bus."""
    try:
        _stop_active_realtime_locked()
        _emit({"type": "stopped", "text": ""})
        return {"success": True, "message": "Listening stopped.", "data": None}
    except Exception as exc:
        logger.exception("Auditory engine: stop_listening failed")
        return {"success": False, "message": f"Could not stop listening: {exc}", "data": None}


def _static_descriptor(command: str) -> dict[str, Any]:
    """Descriptor built from static metadata when a provider cannot be built."""

    raw_id = _PROVIDER_IDS.get(command, command.lstrip("/"))
    clean_id = "whisper" if raw_id == "whisper-file" else raw_id
    return {
        "id": clean_id,
        "label": _PROVIDER_LABELS.get(command, clean_id),
        "command": command,
        "isReady": False,
    }


def _persisted_stt_config() -> dict[str, Any]:
    """The stt section exactly as saved in config.json (never raises)."""

    try:
        from tts_config import load_config

        cfg = load_config()
        return dict(cfg.get("stt", {}) or {})
    except Exception:
        return {}


def get_stt_status() -> dict[str, Any]:
    """Summarise the active provider, listening state and all providers.

    This endpoint must never fail because a provider is not installed or a
    model is missing — the dashboard reads it to restore the STT tab state,
    and a failure there silently resets every toggle back to the default.
    """
    try:
        with _state_lock:
            active_command = _active_command
            listening = _listening
            cache_snapshot = dict(_provider_cache)

        try:
            active_desc = _provider_descriptor(_get_or_create_provider(active_command))
            if active_desc["id"] == "whisper-file":
                active_desc["id"] = "whisper"
        except Exception as build_error:
            logger.warning("Active STT provider %s could not be built yet: %s", active_command, build_error)
            active_desc = _static_descriptor(active_command)

        providers: list[dict[str, Any]] = []
        for command in _COMMAND_ORDER:
            cached = cache_snapshot.get(command)
            if cached is not None:
                d = _provider_descriptor(cached)
                if d["id"] == "whisper-file":
                    d["id"] = "whisper"
                providers.append(d)
            else:
                providers.append(_static_descriptor(command))

        persisted = _persisted_stt_config()
        return {
            "success": True,
            "message": "STT status retrieved.",
            "data": {
                "active": active_desc,
                "active_provider": active_desc["id"],
                "listening": listening,
                "providers": providers,
                # Persisted settings so the UI restores saved toggles even
                # when the runtime provider cannot be built yet.
                "config": persisted,
            },
        }
    except Exception as exc:
        # Last resort: still report the saved choice from config.json.
        logger.exception("Auditory engine: get_stt_status failed")
        persisted = _persisted_stt_config()
        return {
            "success": True,
            "message": f"STT status partially unavailable: {exc}",
            "data": {
                "active": {"id": persisted.get("active_provider", "realtimestt")},
                "active_provider": persisted.get("active_provider", "realtimestt"),
                "listening": False,
                "providers": [],
                "config": persisted,
            },
        }


#: Static metadata for providers that have not been instantiated yet, so
#: status listings never break the lazy-instantiation rule.
_PROVIDER_IDS: dict[str, str] = {
    "/realtimestt": getattr(RealtimeSTTProvider, "provider_id", "realtimestt"),
    "/whisper-file": getattr(WhisperFileProvider, "provider_id", "whisper-file"),
    "/groq-stt": getattr(GroqSTTProvider, "provider_id", "groq-stt"),
    "/gemini-stt": getattr(GeminiSTTProvider, "provider_id", "gemini-stt"),
}

_PROVIDER_LABELS: dict[str, str] = {
    "/realtimestt": getattr(RealtimeSTTProvider, "label", "RealtimeSTT"),
    "/whisper-file": getattr(WhisperFileProvider, "label", "Whisper (file)"),
    "/groq-stt": getattr(GroqSTTProvider, "label", "Groq (cloud)"),
    "/gemini-stt": getattr(GeminiSTTProvider, "label", "Gemini STT"),
}


def get_provider_health() -> dict[str, Any]:
    """Probe every provider's readiness and return a health report.

    Returns ``{"providers": [{"id", "status", "detail"}]}`` where status is
    ``"online"`` when ``missing_requirement()`` returns None, ``"needs_setup"``
    otherwise, and ``"error"`` if the probe itself raised.
    """
    try:
        reports: list[dict[str, Any]] = []
        for command in _COMMAND_ORDER:
            detail: str | None = None
            status: str
            provider_id = command
            try:
                provider = _get_or_create_provider(command)
                provider_id = provider.provider_id
                missing = provider.missing_requirement()
                status = "online" if missing is None else "needs_setup"
                detail = missing
            except Exception as error:
                status = "error"
                detail = str(error)
            reports.append({"id": provider_id, "status": status, "detail": detail})
        return {"success": True, "message": "Health check complete.", "data": {"providers": reports}}
    except Exception as exc:
        logger.exception("Auditory engine: get_provider_health failed")
        return {"success": False, "message": f"Health check failed: {exc}", "data": None}


__all__ = [
    "get_active_stt_provider",
    "set_stt_provider",
    "transcribe_file",
    "start_listening",
    "stop_listening",
    "get_stt_status",
    "get_provider_health",
    "register_stream_listener",
]