"""FastAPI backend for the NLUI interface.

``NLUI.py`` imports :func:`create_app` from here and hands the app to uvicorn.
Every route is deliberately thin: the registry owns the providers, this module
validates input, writes the rendered WAV into the configured output directory,
and turns a provider failure into an HTTP error whose text the interface shows
verbatim.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import re
import sys
import tempfile
import time

logger = logging.getLogger(__name__)
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import engine_paths  # noqa: F401  (adds both engine module directories to sys.path)

# Load .env / .env.local before anything reads the environment.
import app_config  # noqa: E402  (NLUI root is on sys.path via engine_paths)

from tts_config import CONFIG_PATH, ensure_config, output_dir
from tts_providers import registry
from tts_providers.audio_io import encode_wav_bytes
from tts_providers.base import ProviderError

import model_paths
import stream_engine

ROOT = Path(__file__).resolve().parent
STT_DIR = ROOT.parent / "Auditory Input — STT"
if str(STT_DIR) not in sys.path:
    sys.path.insert(0, str(STT_DIR))

if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from Nexus import (
    NexusChatRequest,
    NexusCompleteEvent,
    NexusDeltaEvent,
    NexusErrorEvent,
    NexusEvent,
    NexusMessage,
    NexusModelInfo,
    NexusProviderInfo,
    NexusStatusEvent,
    nexus_manager,
    nexus_registry,
)

import auditory_engine

PROJECT_ROOT = ROOT.parent.parent if (ROOT.parent.parent / "Frontend").is_dir() else ROOT.parent
DASHBOARD_DIST = PROJECT_ROOT / "Frontend" / "dist"
if not DASHBOARD_DIST.is_dir():
    DASHBOARD_DIST = ROOT.parent / "Frontend" / "dist"

VOICES_DIR = model_paths.TTS_VOICES_DIR
MAX_TEXT_CHARS = 5000
MAX_CHAT_CHARS = 24000  # total characters across a Nexus chat request


async def _read_upload_capped(file: "UploadFile", limit: int) -> bytes:
    """Read an upload in chunks and abort the moment it exceeds the limit —
    the payload is never buffered into memory before the check."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413, detail=f"Upload exceeds the {limit // (1024 * 1024)} MB limit.")
        chunks.append(chunk)
    return b"".join(chunks)
RENDER_LIMIT = 60
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.wav$")
MAX_AUDIO_UPLOAD_SIZE = 25 * 1024 * 1024  # 25MB


# Shared input constraints: ids are short slugs, free text is length-capped.
_ID = r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$"


class SettingsBody(BaseModel):
    updates: dict[str, Any] = Field(default_factory=dict, max_length=40)
    makeDefault: bool = False


class SynthesisBody(BaseModel):
    provider: str = Field(max_length=40, pattern=_ID)
    text: str = Field(max_length=20000)
    voice: str | None = Field(default=None, max_length=200)
    options: dict[str, Any] | None = Field(default=None, max_length=20)


class ModelDownloadBody(BaseModel):
    provider: str = Field(max_length=40, pattern=_ID)
    model: str = Field(default="", max_length=200)
    background: bool = True


class UIStateBody(BaseModel):
    """Persisted dashboard UI state (which view + which chat session).

    Saved so a page refresh drops the user back into the EXACT view they
    were in (VOX mode vs. Proxy mode) on the same conversation, instead of
    resetting to the default VOX-mode dashboard.

    VOX mode is "Voice-Operated Transmission" — the renamed legacy
    "focus" mode. The string "focus" is still accepted on write for
    backward compatibility and is normalized to "vox".
    """

    view: str | None = Field(default=None, max_length=20)  # "vox" | "conversation"  (legacy "focus" → "vox")
    active_session_id: str | None = Field(default=None, max_length=128)


class STTToggleBody(BaseModel):
    provider_id: str = Field(max_length=40, pattern=_ID)
    online_enabled: bool | None = None
    make_active: bool | None = False


class RenderErrorBody(BaseModel):
    """A frontend view failed to render (React error boundary fired).

    The dashboard reports the error here so it lands in the backend log and
    activity traces — otherwise it only exists in the browser console, which
    the operator cannot see.
    """

    view: str | None = Field(default=None, max_length=200)
    message: str | None = Field(default=None, max_length=2000)
    stack: str | None = Field(default=None, max_length=4000)
    component_stack: str | None = Field(default=None, max_length=4000)
    url: str | None = Field(default=None, max_length=1000)


class UiEventItem(BaseModel):
    """One privacy-safe UI interaction: WHAT happened, never WHAT was said.

    Frontend beacons (clicks, panels opened, file attach/detach by category,
    send lifecycle). Names and metadata are allow-listed server-side; free
    text, file names, and message content are rejected by design.
    """

    event: str = Field(max_length=64)
    view: str | None = Field(default=None, max_length=40)
    detail: dict[str, Any] = Field(default_factory=dict, max_length=20)


class UiEventsBody(BaseModel):
    events: list[UiEventItem] = Field(max_length=100)


class TTSToggleBody(BaseModel):
    provider_id: str = Field(max_length=40, pattern=_ID)
    online_enabled: bool | None = None
    make_active: bool | None = False


class WebRTCOfferBody(BaseModel):
    sdp: str = Field(max_length=20000)
    type: str = Field(default="offer", max_length=20)


class NexusProviderUpdateBody(BaseModel):
    provider_id: str = Field(max_length=40, pattern=_ID)
    model: str | None = Field(default=None, max_length=200)
    online_enabled: bool | None = None
    make_active: bool | None = False


class QueryClassificationBody(BaseModel):
    enabled: bool | None = None
    model: str | None = Field(default=None, max_length=200)


class QueryClassificationTestBody(BaseModel):
    query: str = Field(default="open chrome and tell me about mahatma gandhi", max_length=2000)


class NexusCancelBody(BaseModel):
    session_id: str = Field(max_length=128)


class FunctionSettingsBody(BaseModel):
    provider: str | None = Field(default=None, max_length=40, pattern=_ID)
    model: str | None = Field(default=None, max_length=200)
    api_key: str | None = Field(default=None, max_length=512)
    clear_key: bool = False
    realtime: bool | None = None
    tts: str | None = Field(default=None, max_length=40)
    stt: str | None = Field(default=None, max_length=40)


class ClassifyBody(BaseModel):
    query: str = Field(default="", max_length=2000)


_IMAGE_MIME = r"^image/(png|jpeg|jpg|webp)$"


class ScreenFrameBody(BaseModel):
    image_b64: str = Field(default="", max_length=8_000_000)
    mime: str = Field(default="image/jpeg", pattern=_IMAGE_MIME)


class ScreenAnalyzeBody(BaseModel):
    question: str = Field(default="", max_length=1000)
    image_b64: str | None = Field(default=None, max_length=8_000_000)
    mime: str = Field(default="image/jpeg", pattern=_IMAGE_MIME)


class HandsfreeBody(BaseModel):
    enabled: bool | None = None


def _evict_render_cache(directory: Path, max_files: int = 400, max_bytes: int = 512 * 1024 * 1024) -> int:
    """LRU-bound the TTS render cache (owner directive 2026-09-23: a voice
    generation that already happened must not sit in the cache forever).
    Content-addressed renders keep replay free of recompute, but the cache
    never holds more than ``max_files`` / ``max_bytes``: the OLDEST entries
    (least recently spoken) are removed together with their .json
    sidecars. Best-effort — eviction failure never fails a render."""
    try:
        entries: list[tuple[float, Path, int]] = []
        total = 0
        for wav in directory.glob("nlui-*.wav"):
            try:
                stat = wav.stat()
            except OSError:
                continue
            entries.append((stat.st_mtime, wav, stat.st_size))
            total += stat.st_size
        exceeded = len(entries) > max_files or total > max_bytes
        if not exceeded:
            return 0
        entries.sort()  # oldest first
        removed = 0
        for mtime, wav, size in entries:
            if len(entries) - removed <= max_files and total <= max_bytes:
                break
            try:
                wav.unlink()
                wav.with_suffix(".json").unlink(missing_ok=True)
            except OSError:
                continue
            total -= size
            removed += 1
        if removed:
            try:
                import activity

                activity.record("tts", "cache_evict", status="ok", removed=removed,
                                remaining=max(0, len(entries) - removed))
            except Exception:
                pass
        return removed
    except Exception:
        return 0


def _render_dir() -> Path:
    directory = output_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _read_record(path: Path) -> dict[str, Any]:
    """Rebuild one render's metadata from its sidecar, tolerating a missing one."""

    sidecar = path.with_suffix(".json")
    stored: dict[str, Any] = {}
    if sidecar.is_file():
        try:
            loaded = json.loads(sidecar.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                stored = loaded
        except (OSError, json.JSONDecodeError):
            stored = {}

    stat = path.stat()
    return {
        "name": path.name,
        "url": f"/api/audio/{path.name}",
        "provider": str(stored.get("provider") or ""),
        "voice": str(stored.get("voice") or ""),
        "text": str(stored.get("text") or ""),
        "sampleRate": int(stored.get("sampleRate") or 0),
        "durationMs": int(stored.get("durationMs") or 0),
        "createdAt": str(stored.get("createdAt") or time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime))),
        "bytes": stat.st_size,
    }


def _list_renders() -> list[dict[str, Any]]:
    directory = _render_dir()
    files = sorted(directory.glob("*.wav"), key=lambda item: item.stat().st_mtime, reverse=True)
    return [_read_record(path) for path in files[:RENDER_LIMIT]]


class VersionResponse(BaseModel):
    """What ``GET /api/version`` reports about this install."""

    project: str
    version: str
    engine: str
    frontend: str
    status: str


class SystemInfoResponse(BaseModel):
    """Runtime facts about the host process, for the dashboard's about panel."""

    python_version: str
    platform: str
    out_dir: str
    voices_dir: str
    tts_config: str
    providers_loaded: list[str]


class ProviderHealth(BaseModel):
    """One provider's liveness probe result."""

    id: str
    status: str
    latency_ms: float
    detail: str | None = None


class ProviderHealthResponse(BaseModel):
    providers: list[ProviderHealth]


class DeleteResponse(BaseModel):
    deleted: str
    status: str


class STTProviderBody(BaseModel):
    command: str


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Announce the bind address once at startup and preload STT model in background."""

    print("NLUI Vocal Synthesis Engine online — http://localhost:7860")
    stream_engine.preload_stt_model_background()
    # Register the global Alt+Win hands-free hotkey at startup (it used to be
    # registered lazily on the first GET /api/handsfree only).
    try:
        import handsfree as _hf
        _hf.start_hotkey()
    except Exception:
        pass
    yield


def create_app(dev_origin: str | None = None) -> FastAPI:
    ensure_config()

    # A reloader starts the server in a fresh process, so NLUI.py hands the dev
    # origin over in the environment rather than as a function argument.
    if dev_origin:
        os.environ.setdefault("NLUI_DEV_ORIGIN", dev_origin)

    app = FastAPI(
        title="NLUI",
        description="Voice Matrix text-to-speech interface",
        version="1.0.0",
        lifespan=lifespan,
    )

    # Browser origins allowed to call the API (SHADOW_ALLOWED_ORIGINS; the
    # dashboard dev server on 8443 and the built dashboard on 7860 by default).
    origins = app_config.allowed_origins()

    # ------------------------------------------------------------------
    # Security model + versioned API envelope.
    # Middleware added LATER wraps middleware added EARLIER, so the order
    # here matters: CORS stays outermost (browser preflight), then the
    # /api/v1 path rewrite, then auth/limit enforcement — security sees the
    # rewritten path. CORS is a browser protection only, never
    # authentication (see NLUI/security.py).
    from fastapi.exceptions import RequestValidationError

    import activity
    import security as shadow_security

    # The auto-generated service token lives in the gitignored runtime dir so
    # no new secret ever enters the tracked tree.
    _token_file = PROJECT_ROOT / ".runtime" / "api_token"
    shadow_security.init_policy(os.environ.get("SHADOW_BIND_HOST", "127.0.0.1"), _token_file)

    def _v1_envelope(body: bytes, status: int, path: str) -> bytes:
        """Wrap legacy JSON payloads in the v1 envelope; keep streaming raw."""
        try:
            data = json.loads(body) if body else None
        except Exception:
            data = None
        if isinstance(data, dict) and "ok" in data and ("data" in data or "error" in data):
            return body  # already envelope-shaped (auth/tools/traces routes)
        if 200 <= status < 300:
            return json.dumps({"ok": True, "data": data}).encode("utf-8")
        detail = None
        if isinstance(data, dict):
            detail = data.get("detail") or data.get("message")
        code = {401: "unauthenticated", 403: "forbidden", 404: "not_found",
                405: "method_not_supported", 413: "payload_too_large",
                422: "validation_failed", 429: "rate_limited"}.get(status, "request_failed")
        message = str(detail) if detail else f"Request failed with status {status}."
        return json.dumps({"ok": False, "error": {"code": code, "message": message}}).encode("utf-8")

    class ApiV1Middleware:
        """Serves the versioned API at /api/v1 by rewriting onto the real
        routes and wrapping JSON replies in one envelope. SSE/WebSocket and
        binary streams pass through untouched (they carry typed error events
        inside the stream instead)."""

        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http" or not scope.get("path", "").startswith("/api/v1"):
                await self.app(scope, receive, send)
                return
            rest = scope["path"][len("/api/v1"):] or "/"
            target = "/api" + rest
            scope = dict(scope)
            scope["path"] = target
            scope["raw_path"] = target.encode("utf-8")
            run_id = activity.new_run("api")
            started = time.monotonic()
            state: dict[str, Any] = {"status": None, "headers": None, "chunks": [], "passthrough": False, "done": False}

            async def send_wrapper(message):
                mtype = message["type"]
                if mtype == "http.response.start":
                    state["status"] = message["status"]
                    headers = list(message.get("headers", []))
                    ctype = next((v.decode("latin-1") for k, v in headers if k == b"content-type"), "")
                    state["passthrough"] = any(
                        t in ctype for t in ("text/event-stream", "octet-stream", "audio/", "image/", "websocket")
                    )
                    if state["passthrough"]:
                        headers.append((b"x-run-id", run_id.encode()))
                        await send({**message, "headers": headers})
                        return
                    state["headers"] = headers
                    return  # buffered; the wrapped start goes out with the body
                if mtype == "http.response.body":
                    if state["passthrough"] or state["done"]:
                        return  # stream passthrough, or trailing empty frames after wrap
                    state["chunks"].append(message.get("body", b""))
                    if message.get("more_body"):
                        return
                    state["done"] = True
                    body = b"".join(state["chunks"])
                    wrapped = _v1_envelope(body, state["status"] or 500, target)
                    headers = [
                        (k, v) for k, v in (state["headers"] or [])
                        if k not in (b"content-length", b"content-type")
                    ]
                    headers += [(b"content-type", b"application/json"), (b"x-run-id", run_id.encode())]
                    activity.record(
                        "api", "request", run_id=run_id,
                        status="ok" if (state["status"] or 0) < 400 else "error",
                        method=scope.get("method", ""), path=target,
                        http_status=state["status"], elapsed_ms=int((time.monotonic() - started) * 1000),
                    )
                    await send({"type": "http.response.start", "status": state["status"], "headers": headers})
                    await send({"type": "http.response.body", "body": wrapped, "more_body": False})
                    return
                await send(message)

            await self.app(scope, receive, send_wrapper)

    app.add_middleware(shadow_security.SecurityMiddleware)
    app.add_middleware(ApiV1Middleware)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,  # no cookies: credentials travel in headers only
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Shadow-Token", "X-Requested-With"],
        expose_headers=["X-Run-Id", "Content-Disposition"],
        max_age=600,
    )

    # One predictable error model. /api/v1 responses use the envelope for
    # every failure class; legacy paths keep FastAPI's {"detail": …} shape
    # so the existing dashboard is not broken.
    def _v1_error(status: int, code: str, message: str, request: Request, extra: dict[str, Any] | None = None):
        if request.url.path.startswith("/api/v1"):
            return shadow_security.error_response(status, code, message, extra)
        return JSONResponse(status_code=status, content={"detail": message})

    @app.exception_handler(HTTPException)
    async def http_exception_envelope(request: Request, exc: HTTPException):
        code = {401: "unauthenticated", 403: "forbidden", 404: "not_found",
                405: "method_not_supported", 413: "payload_too_large",
                422: "validation_failed", 429: "rate_limited"}.get(exc.status_code, "request_failed")
        return _v1_error(exc.status_code, code, str(exc.detail), request)

    @app.exception_handler(RequestValidationError)
    async def validation_envelope(request: Request, exc: RequestValidationError):
        # Only locations and messages: the submitted values ("input") are
        # never echoed back (they may contain keys).
        fields = [
            {"location": ".".join(str(x) for x in e.get("loc", [])), "message": e.get("msg", "")}
            for e in exc.errors()[:20]
        ]
        if request.url.path.startswith("/api/v1"):
            return shadow_security.error_response(422, "validation_failed", "Request validation failed.", {"fields": fields})
        return JSONResponse(status_code=422, content={"detail": "Some of the submitted values are not valid.",
                                                      "error": {"code": "validation_failed", "fields": fields}})

    @app.exception_handler(Exception)
    async def unhandled_exception(request: Request, exc: Exception):
        # Never send stack traces or exception text to the browser.
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return shadow_security.error_response(500, "internal_error", "Something went wrong on the server.")

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "providers": len(registry.provider_ids())}

    @app.get("/api/version", response_model=VersionResponse)
    def version() -> VersionResponse:
        return VersionResponse(
            project="NLUI",
            version="1.0.0",
            engine="Vocal Synthesis Engine — TTS",
            frontend="Vocal Matrix Dashboard",
            status="online",
        )

    @app.get("/api/system/info", response_model=SystemInfoResponse)
    def system_info() -> SystemInfoResponse:
        return SystemInfoResponse(
            python_version=sys.version,
            platform=platform.system(),
            out_dir=str(_render_dir()),
            voices_dir=str(VOICES_DIR),
            tts_config=str(CONFIG_PATH),
            providers_loaded=registry.provider_ids(),
        )

    @app.get("/api/health/providers", response_model=ProviderHealthResponse)
    def health_providers() -> ProviderHealthResponse:
        """Probe each provider's readiness and time how long the check takes.

        The probe is the provider's own ``missing_requirement`` rather than a
        throwaway synthesis, so a health poll never spends an API request.
        """

        reports: list[ProviderHealth] = []
        for provider_id in registry.provider_ids():
            started = time.perf_counter()
            detail: str | None
            try:
                provider = registry.get_provider(provider_id)
                missing = provider.missing_requirement()
                status = "online" if missing is None else "needs_setup"
                detail = missing
            except Exception as error:  # a broken provider must not sink the probe
                status = "error"
                detail = str(error)
            elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
            reports.append(
                ProviderHealth(id=provider_id, status=status, latency_ms=elapsed_ms, detail=detail)
            )
        return ProviderHealthResponse(providers=reports)

    @app.get("/api/providers")
    def providers() -> list[dict[str, Any]]:
        return registry.list_providers()

    @app.get("/api/providers/{provider_id}/voices")
    def voices(provider_id: str) -> list[dict[str, Any]]:
        try:
            provider = registry.get_provider(provider_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Unknown service: {provider_id}")
        try:
            return [voice.describe() for voice in provider.voices()]
        except ProviderError as error:
            raise HTTPException(status_code=400, detail=str(error))
        except Exception as error:
            raise HTTPException(status_code=500, detail=f"Could not list voices: {error}")

    @app.post("/api/providers/{provider_id}/settings")
    def save_settings(provider_id: str, body: SettingsBody) -> dict[str, Any]:
        try:
            registry.save_provider_settings(provider_id, body.updates, make_default=body.makeDefault)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Unknown service: {provider_id}")
        except OSError as error:
            raise HTTPException(status_code=500, detail=f"Could not write tts_config.json: {error}")

        provider = registry.get_provider(provider_id)
        payload = provider.describe()
        payload["isDefault"] = registry.default_provider_id() == provider_id
        return payload

    @app.post("/api/tts/toggle")
    def tts_toggle(body: TTSToggleBody) -> dict[str, Any]:
        import powerup

        return powerup.set_tts_provider(body.provider_id, make_active=bool(body.make_active),
                                        online_enabled=body.online_enabled)

    @app.post("/api/synthesize")
    def synthesize(body: SynthesisBody) -> dict[str, Any]:
        # Speakability filter (TTS boundary only — the transcript is untouched).
        try:
            from speakable import speakable as _speakable

            text = _speakable(body.text)
        except Exception:
            text = body.text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Nothing to speak: the text is empty.")
        if len(text) > MAX_TEXT_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"That line is {len(text)} characters; the limit for one render is {MAX_TEXT_CHARS}.",
            )

        try:
            provider = registry.get_provider(body.provider)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Unknown service: {body.provider}")

        if not provider.is_ready:
            raise HTTPException(
                status_code=409,
                detail=provider.missing_requirement() or f"{provider.info.label} is not set up yet.",
            )

        # Only pass through options this provider actually declares, so a stale
        # field in the browser cannot reach a backend that does not accept it.
        allowed = set(provider.info.tunable) | {"voice"}
        options = {
            key: value
            for key, value in (body.options or {}).items()
            if key in allowed and key != "voice" and value != ""
        }

        # Server-side audio synthesis cache: zero redundant tokens & sub-millisecond replay.
        # ONE file per unique render: the deterministic name doubles as the
        # cache key, so identical text+voice+provider never produces two WAVs
        # in NLUI/out (the old code wrote cache-<hash>.wav AND a timestamped
        # nlui-*.wav with byte-identical audio).
        directory = _render_dir()
        import hashlib
        cache_seed = f"{provider.info.id}|{body.voice or ''}|{text}|{sorted(options.items())}"
        # A cloned voice changes when its reference WAV does: key on that too.
        voice_tag = getattr(provider, "voice_cache_tag", lambda _v: "")(body.voice)
        if voice_tag:
            cache_seed += f"|{voice_tag}"
        cache_hash = hashlib.sha256(cache_seed.encode("utf-8")).hexdigest()[:20]
        cached_wav = directory / f"nlui-{provider.info.id}-{cache_hash}.wav"
        cached_json = cached_wav.with_suffix(".json")

        run_id = activity.new_run("tts")
        # F6 (round 4): measure the render so every tts admin row carries
        # the REAL elapsed_ms (they were all 0 — the call sites never
        # passed it).
        _tts_t0 = time.monotonic()
        _evict_render_cache(directory)
        activity.begin(run_id, "tts", provider=provider.info.id, voice=str(body.voice or ""), input_chars=len(text))
        try:
            import admin_log as _admin

            _admin.tts(run_id, provider=provider.info.id, voice=str(body.voice or ""),
                       text=text, status="running")
        except Exception:
            pass
        if cached_wav.is_file() and cached_json.is_file():
            try:
                # LRU touch: a replay is real reuse — refresh mtime so the
                # eviction below always keeps the renders people actually
                # replay, and never ones for text that has gone quiet.
                import os as _os

                _os.utime(cached_wav, None)
                rec = json.loads(cached_json.read_text(encoding="utf-8"))
                if not rec.get("bytes"):
                    rec["bytes"] = cached_wav.stat().st_size
                activity.end(run_id, "tts", status="completed", cached=True, render=cached_wav.name)
                try:
                    import admin_log as _admin

                    _admin.tts(run_id, provider=provider.info.id,
                               voice=str(body.voice or ""), text=text,
                               status="completed", cached=True,
                               render=cached_wav.name,
                               duration_ms=int(rec.get("durationMs", 0) or 0),
                               elapsed_ms=int((time.monotonic() - _tts_t0) * 1000))
                except Exception:
                    pass
                return {
                    "render": rec,
                    "sampleRate": rec.get("sampleRate", 24000),
                    "durationMs": rec.get("durationMs", 1200),
                    "cached": True,
                    "run_id": run_id,
                }
            except Exception:
                pass

        try:
            result = provider.synthesize(text, body.voice, **options)
        except ProviderError as error:
            activity.end(run_id, "tts", status="failed", reason=str(error)[:200])
            try:
                import admin_log as _admin

                _admin.tts(run_id, provider=provider.info.id, voice=str(body.voice or ""),
                           text=text, status="failed", error=str(error)[:200],
                           elapsed_ms=int((time.monotonic() - _tts_t0) * 1000))
            except Exception:
                pass
            raise HTTPException(status_code=400, detail=str(error))
        except Exception as error:
            activity.end(run_id, "tts", status="failed", reason=f"{type(error).__name__}")
            try:
                import admin_log as _admin

                _admin.tts(run_id, provider=provider.info.id, voice=str(body.voice or ""),
                           text=text, status="failed", error=f"{type(error).__name__}",
                           elapsed_ms=int((time.monotonic() - _tts_t0) * 1000))
            except Exception:
                pass
            raise HTTPException(status_code=500, detail=f"{provider.info.label} failed: {error}")

        # The render IS the cache entry: one deterministic file per unique
        # text+voice+provider, no duplicate timestamped copy.
        name = cached_wav.name
        path = cached_wav

        duration_ms = int(round(len(result.waveform) / max(1, result.sample_rate) * 1000))
        record = {
            "name": name,
            "url": f"/api/audio/{name}",
            "provider": provider.info.id,
            "voice": str(body.voice or ""),
            "text": text[:2000],
            "sampleRate": int(result.sample_rate),
            "durationMs": duration_ms,
            "createdAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "bytes": 0,
            "meta": {key: value for key, value in result.meta.items() if isinstance(value, (str, int, float, bool))},
        }

        try:
            wav_bytes = encode_wav_bytes(result.waveform, result.sample_rate)
            record["bytes"] = len(wav_bytes)
            path.write_bytes(wav_bytes)
            cached_json.write_text(json.dumps(record, indent=2), encoding="utf-8")
        except OSError as error:
            raise HTTPException(status_code=500, detail=f"Could not write the render to {directory}: {error}")
        except ProviderError as error:
            raise HTTPException(status_code=500, detail=str(error))

        activity.end(run_id, "tts", status="completed", cached=False, render=name, duration_ms=duration_ms)
        try:
            import admin_log as _admin

            _admin.tts(run_id, provider=provider.info.id, voice=str(body.voice or ""),
                       text=text, status="completed", cached=False,
                       render=name, duration_ms=duration_ms,
                       elapsed_ms=int((time.monotonic() - _tts_t0) * 1000))
        except Exception:
            pass
        return {"render": record, "sampleRate": int(result.sample_rate), "durationMs": duration_ms, "run_id": run_id}

    @app.post("/api/synthesize/stream")
    def synthesize_stream(body: SynthesisBody) -> FileResponse:
        """Low-latency streaming synthesis endpoint."""
        synth_result = synthesize(body)
        render_record = synth_result.get("render", {})
        file_name = render_record.get("name")
        if not file_name:
            raise HTTPException(status_code=500, detail="Synthesis failed to produce audio file.")
        path = _render_dir() / file_name
        return FileResponse(path, media_type="audio/wav", filename=file_name)

    @app.get("/api/renders")
    def renders() -> list[dict[str, Any]]:
        return _list_renders()

    # Round 5 (§3.1): browser audio lifecycle events, whitelisted. The
    # browser owns BOTH audio devices (getUserMedia in, HTMLAudioElement
    # out), so the AUDIO trace can only see a Bluetooth profile flip if the
    # browser reports it. Each accepted event becomes one AUDIO line on the
    # terminal + one admin-log kind=audio row, with the REAL data the
    # browser can see: device label, track settings, output sinks.
    _BROWSER_AUDIO_EVENTS = {
        "capture_start", "capture_stop", "track_enabled",
        "playback_start", "playback_stop", "player_stop_hard",
        "devicechange", "gum_ok", "gum_fail",
    }

    @app.post("/api/audio/event")
    def audio_event(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """Record one browser-side audio lifecycle event (additive)."""
        import audio_lifecycle

        ev = str(payload.get("event") or "").strip().lower()
        if ev not in _BROWSER_AUDIO_EVENTS:
            raise HTTPException(
                status_code=422, detail=f"Unknown audio event: {ev[:60]!r}"
            )
        direction = str(payload.get("dir") or payload.get("direction") or "in")
        direction = "out" if direction.strip().lower() == "out" else "in"
        device = str(payload.get("device") or "")[:80]
        note = str(payload.get("note") or "")[:160]
        if "enabled" in payload:
            note = f"enabled={bool(payload.get('enabled'))}" + (f"; {note}" if note else "")
        try:
            sr = int(payload.get("sr") or 0)
            ch = int(payload.get("ch") or 0)
        except (TypeError, ValueError):
            sr = ch = 0
        line = audio_lifecycle.trace(
            ev, direction=direction, device=device or "browser",
            sr=sr, ch=ch, note=note,
        )
        return {"ok": True, "event": ev, "traced": line is not None}

    @app.get("/api/audio/config")
    def audio_config() -> dict[str, Any]:
        """Effective audio-lifecycle config (round 4, additive).

        The browser fetches this once at boot for the output fade; the
        audio-probe command and the AUDIO trace lines read the same values.
        """
        import audio_lifecycle

        return {"ok": True, **audio_lifecycle.get_config()}

    @app.get("/api/audio/{name}")
    def audio(name: str) -> FileResponse:
        if not SAFE_NAME.match(name):
            raise HTTPException(status_code=400, detail="Invalid render name.")
        path = _render_dir() / name
        if not path.is_file():
            raise HTTPException(status_code=404, detail="That render is gone.")
        return FileResponse(path, media_type="audio/wav", filename=name)

    @app.delete("/api/renders/delete/{filename}", response_model=DeleteResponse)
    def delete_render(filename: str) -> DeleteResponse:
        """Remove one render: the WAV and its metadata sidecar, if present."""

        stem = filename[:-4] if filename.endswith(".wav") else filename
        if not SAFE_NAME.match(f"{stem}.wav"):
            raise HTTPException(status_code=400, detail="Invalid render name.")

        directory = _render_dir()
        wav = directory / f"{stem}.wav"
        sidecar = directory / f"{stem}.json"
        if not wav.is_file() and not sidecar.is_file():
            raise HTTPException(status_code=404, detail=f"No render named {filename}.")

        for path in (wav, sidecar):
            if path.is_file():
                try:
                    path.unlink()
                except OSError as error:
                    raise HTTPException(status_code=500, detail=f"Could not delete {path.name}: {error}")
        return DeleteResponse(deleted=f"{stem}.wav", status="ok")

    # -- Model Management routes ---------------------------------------------

    @app.get("/api/models/status")
    def models_status() -> list[dict[str, Any]]:
        return model_paths.get_model_status()

    @app.get("/api/models/progress")
    def models_progress() -> dict[str, Any]:
        return model_paths.get_download_progress()

    @app.get("/api/ui/state")
    def ui_state_get() -> dict[str, Any]:
        """Return the persisted dashboard view + active chat session."""
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.is_file() else {}
            ui = cfg.get("ui", {})
        except Exception:
            ui = {}
        raw_view = ui.get("view", "vox")
        # Normalize the legacy "focus" alias to the current "vox" name.
        if raw_view == "focus":
            raw_view = "vox"
        return {
            "view": raw_view,
            "active_session_id": ui.get("active_session_id", ""),
        }

    @app.post("/api/ui/state")
    def ui_state_save(body: UIStateBody) -> dict[str, Any]:
        """Persist the dashboard view + active chat session into config.json."""
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.is_file() else {}
            ui = cfg.setdefault("ui", {})
            # Accept the current "vox" name and the legacy "focus" alias
            # (normalized to "vox"); "conversation" = Proxy mode.
            if body.view in ("vox", "focus", "conversation"):
                ui["view"] = "vox" if body.view == "focus" else body.view
            if body.active_session_id:
                ui["active_session_id"] = body.active_session_id
            CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        except Exception as error:
            raise HTTPException(status_code=500, detail=f"Could not save UI state: {error}")
        return {"success": True, "view": body.view, "active_session_id": body.active_session_id}

    @app.post("/api/ui/render-error")
    def ui_render_error(body: RenderErrorBody) -> dict[str, Any]:
        """Receive a frontend render-crash report (error boundary fired).

        Logs at ERROR so the live monitor surfaces it, and records it in the
        activity trace for later inspection. Best-effort: never raises.
        """
        try:
            view = (body.view or "unknown")[:80]
            message = (body.message or "unknown error")[:500]
            stack = (body.stack or "")[:1200]
            comp = (body.component_stack or "")[:800]
            logger.error(
                "FRONTEND RENDER ERROR view=%s message=%s\ncomponent:%s\nstack:%s",
                view, message, comp, stack,
            )
            try:
                run_id = activity.new_run("render-error")
                activity.begin(run_id, "render-error", view=view)
                activity.end(run_id, "render-error", status="error",
                             message=message, component_stack=comp)
            except Exception:
                pass
            # Admin log keeps the FULL stack, not just the metadata line, so
            # the crash is readable in the Admin dashboard instead of only
            # in the terminal scrollback.
            try:
                import admin_log as _admin

                _admin.frontend_error(view=view, message=message,
                                      component=comp, stack=stack)
            except Exception:
                pass
        except Exception:
            logger.exception("render-error report handling failed")
        return {"success": True}

    # UI interaction beacons -> activity traces ("ui" kind) and shadow-trace.log.
    # Allow-listed events and metadata keys only; content never leaves the
    # browser through this endpoint (see UiEventItem docstring).
    _UI_EVENT_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")
    _UI_DETAIL_KEYS = {
        "panel", "target", "from", "category", "count", "size_bucket",
        "attachments", "audio_attached", "waited", "had_transcription_pending",
        "kind", "status",
    }

    @app.post("/api/ui/events")
    def ui_events(body: UiEventsBody) -> dict[str, Any]:
        accepted = 0
        for ev in body.events[:50]:
            name = (ev.event or "").strip().lower()
            if not _UI_EVENT_RE.match(name):
                continue
            detail: dict[str, Any] = {}
            for key, value in (ev.detail or {}).items():
                if key in _UI_DETAIL_KEYS and value is not None:
                    detail[key] = value if isinstance(value, (int, float, bool)) else str(value)[:80]
            try:
                activity.ui_record(name, view=(ev.view or "")[:40] or None, **detail)
                try:
                    import admin_log as _admin

                    _admin.ui_event(event=name, view=(ev.view or "")[:40], meta=detail)
                except Exception:
                    pass
                accepted += 1
            except Exception:
                pass  # observability must never break the UI
        return {"accepted": accepted}

    @app.post("/api/models/download")
    def models_download(body: ModelDownloadBody) -> dict[str, Any]:
        provider = (body.provider or "").lower().strip()
        # Validate before kicking off the background thread so removed or
        # unknown providers get an immediate, honest error.
        if provider == "vosk":
            raise HTTPException(
                status_code=400,
                detail=(
                    "Vosk has been removed from Shadow. The microphone uses RealtimeSTT "
                    "(WebRTC VAD + faster-whisper); attached audio files are transcribed "
                    "with openai/whisper (base.en)."
                ),
            )
        if provider not in model_paths.known_download_providers():
            raise HTTPException(status_code=400, detail=f"Automated download not supported for provider '{provider}'.")
        activity.record("download", "start", status="running", provider=body.provider, model=body.model, background=body.background)
        try:
            import admin_log as _admin

            _admin.download(provider=body.provider, model=body.model,
                            background=bool(body.background), status="running")
        except Exception:
            pass
        if body.background:
            model_paths.download_model_async(body.provider, body.model)
            return {"success": True, "status": "downloading", "provider": body.provider, "model": body.model}
        result = model_paths.download_model(body.provider, body.model)
        if not result.get("success"):
            activity.record("download", "failed", status="failed", provider=body.provider, model=body.model, reason=str(result.get("error"))[:200])
            raise HTTPException(status_code=400, detail=result.get("error") or "Download failed.")
        activity.record("download", "completed", status="completed", provider=body.provider, model=body.model)
        return result

    # -- Power Up credentials: see NLUI/powerup_api.py (mounted below) --------

    # -- Jarvis port: per-function providers, vision, hands-free -------------

    @app.get("/api/functions")
    def get_functions() -> dict[str, Any]:
        import function_providers as _fp
        return {"functions": _fp.public_settings()}

    @app.post("/api/functions/{fn}")
    def save_function(fn: str, body: FunctionSettingsBody) -> dict[str, Any]:
        import function_providers as _fp
        try:
            return {"function": fn, "settings": _fp.save(fn, body.model_dump(exclude_none=True))}
        except _fp.FunctionError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/classify")
    def classify_query(body: ClassifyBody) -> dict[str, Any]:
        import jarvis_classifier as _jc
        # The Power Up test box: local first, the Classifier provider when unsure.
        return _jc.classify_with_fallback(body.query).to_dict()

    @app.post("/api/screen/frame")
    def screen_frame(body: ScreenFrameBody) -> dict[str, Any]:
        import vision_tools as _vt
        if not body.image_b64:
            _vt.clear_frame()
            return {"ok": True, "cleared": True}
        _vt.set_frame(body.image_b64, body.mime)
        return {"ok": True}

    @app.post("/api/screen/analyze")
    async def screen_analyze(body: ScreenAnalyzeBody) -> dict[str, Any]:
        import vision_tools as _vt
        return await asyncio.to_thread(_vt.analyze_screen, body.question, body.image_b64 or None, body.mime)

    @app.get("/api/handsfree")
    def handsfree_state() -> dict[str, Any]:
        import handsfree as _hf
        _hf.start_hotkey()
        return _hf.get()

    @app.post("/api/handsfree")
    def handsfree_set(body: HandsfreeBody | None = None) -> dict[str, Any]:
        import handsfree as _hf
        if body is not None and body.enabled is not None:
            return _hf.set_enabled(body.enabled)
        return _hf.toggle()

    # -- WebRTC Media Transport routes ---------------------------------------

    @app.post("/api/webrtc/offer")
    async def webrtc_offer(body: WebRTCOfferBody) -> dict[str, Any]:
        try:
            import av
            from aiortc import RTCPeerConnection, RTCSessionDescription
        except ImportError:
            # The dashboard's mic audio travels over /ws/stt/stream; this
            # legacy WebRTC path is optional. Answer 200-with-deprecated
            # instead of 501 so stale clients log a quiet no-op rather than
            # a server-error retry storm on every mic start.
            return {"sdp": "", "type": "answer", "deprecated": True}

        pc = RTCPeerConnection()
        loop = asyncio.get_running_loop()
        data_channel_ref: list[Any] = []

        def on_stt_event(event: dict[str, Any]) -> None:
            if data_channel_ref and data_channel_ref[0].readyState == "open":
                try:
                    data_channel_ref[0].send(json.dumps(event))
                except Exception:
                    pass

        session = stream_engine.AudioStreamSession(on_stt_event)

        @pc.on("datachannel")
        def on_datachannel(channel):
            data_channel_ref.append(channel)

            @channel.on("message")
            def on_message(message):
                if isinstance(message, str):
                    try:
                        cmd = json.loads(message)
                        if cmd.get("action") == "stop":
                            session.stop()
                        elif cmd.get("action") == "cancel":
                            session.cancel()
                    except Exception:
                        pass
                elif isinstance(message, bytes):
                    session.feed_pcm_chunk(message)

        @pc.on("track")
        def on_track(track):
            if track.kind == "audio":
                async def recv_loop():
                    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
                    try:
                        while True:
                            frame = await track.recv()
                            out_frames = resampler.resample(frame)
                            for out_frame in out_frames:
                                pcm = out_frame.to_ndarray().tobytes()
                                session.feed_pcm_chunk(pcm)
                    except Exception:
                        session.stop()

                asyncio.create_task(recv_loop())

        @pc.on("connectionstatechange")
        async def on_connectionstatechange():
            if pc.connectionState in ("failed", "closed"):
                session.stop()
                await pc.close()

        offer = RTCSessionDescription(sdp=body.sdp, type=body.type)
        await pc.setRemoteDescription(offer)
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)

        return {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type}

    # -- STT routes ----------------------------------------------------------

    @app.get("/api/stt/status")
    def stt_status() -> dict[str, Any]:
        return auditory_engine.get_stt_status()

    @app.post("/api/stt/provider")
    def stt_set_provider(body: STTProviderBody) -> dict[str, Any]:
        result = auditory_engine.set_stt_provider(body.command)
        if not result["success"]:
            raise HTTPException(status_code=400, detail=result["message"])
        return result

    @app.post("/api/stt/toggle")
    def stt_toggle(body: STTToggleBody) -> dict[str, Any]:
        import powerup

        return powerup.set_stt_provider(body.provider_id, make_active=bool(body.make_active),
                                        online_enabled=body.online_enabled)

    @app.post("/api/stt/listen/start")
    def stt_listen_start() -> dict[str, Any]:
        # Round 5 (§3.5): while a browser mic session is live on
        # /ws/stt/stream the server-side mic (RealtimeSTTProvider
        # use_microphone=True) must NOT start — the two would fight over
        # one capture device (and on a Bluetooth headset, wedge it).
        if stream_engine.live_ws_sessions() > 0:
            raise HTTPException(
                status_code=409,
                detail="A browser microphone session is live on /ws/stt/stream; "
                       "the server-side mic would fight it for the device.",
            )
        result = auditory_engine.start_listening()
        if not result["success"]:
            raise HTTPException(status_code=409, detail=result["message"])
        return result

    @app.post("/api/stt/listen/stop")
    def stt_listen_stop() -> dict[str, Any]:
        return auditory_engine.stop_listening()

    #: Extensions accepted for file transcription. Anything that is not a
    #: plain RIFF/WAVE file is decoded to 16 kHz mono PCM WAV first, so an
    #: mp3/m4a/ogg upload is transcribed exactly like a wav one.
    AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".ogg", ".oga", ".opus", ".flac", ".webm", ".aac"}

    def _ensure_wav(content: bytes, extension: str) -> bytes:
        """Return WAV bytes, decoding mp3/m4a/ogg/flac/... with soundfile."""

        if extension == ".wav" and content.startswith(b"RIFF") and b"WAVE" in content[:16]:
            return content

        import io
        import wave

        import numpy as np
        import soundfile as sf

        raw, sample_rate = sf.read(io.BytesIO(content), dtype="float32", always_2d=True)
        mono = raw.mean(axis=1) if raw.shape[1] > 1 else raw[:, 0]

        # Downmix to the 16 kHz rate every STT engine expects.
        if sample_rate != 16000:
            try:
                import librosa

                mono = librosa.resample(mono, orig_sr=sample_rate, target_sr=16000)
            except Exception:
                # Linear resample fallback (good enough for speech).
                n_out = int(len(mono) * 16000 / sample_rate)
                idx = np.linspace(0.0, len(mono) - 1, n_out)
                mono = np.interp(idx, np.arange(len(mono)), mono)

        pcm16 = (np.clip(mono, -1.0, 1.0) * 32767).astype("<i2")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(16000)
            wav_file.writeframes(pcm16.tobytes())
        return buffer.getvalue()

    @app.post("/api/stt/transcribe")
    def stt_transcribe(file: UploadFile = File(...)) -> dict[str, Any]:
        stt_t0 = time.monotonic()

        def _stt_fail(status_code: int, message: str, reason: str, file_type: str = "") -> None:
            # Logged without the file name — category/type only (privacy).
            activity.record("stt", "transcribe_failed", status="failed", source="upload",
                            file_type=file_type, reason=reason,
                            elapsed_ms=int((time.monotonic() - stt_t0) * 1000))
            raise HTTPException(status_code=status_code, detail=message)

        if not file.filename:
            _stt_fail(400, "No file provided.", "no_file")

        extension = Path(file.filename).suffix.lower()
        file_type = extension.lstrip(".") or (file.content_type or "audio/x").split("/")[-1][:12]
        if extension not in AUDIO_EXTENSIONS and not file.content_type.startswith("audio/"):
            _stt_fail(400,
                      f"Unsupported audio format '{extension or 'unknown'}'. Accepted: wav, mp3, m4a, ogg, opus, flac, webm, aac.",
                      "unsupported_format", file_type)

        # Bounded read: never pull the whole upload into memory before the
        # size check (the middleware also rejects oversized Content-Length).
        content = b""
        while True:
            chunk = file.file.read(1024 * 1024)
            if not chunk:
                break
            content += chunk
            if len(content) > MAX_AUDIO_UPLOAD_SIZE:
                _stt_fail(413, "Audio file exceeds 25 MB limit.", "too_large", file_type)
        if len(content) < 200:
            _stt_fail(400, "Audio file is empty or too short to transcribe.", "too_short", file_type)

        # Trace: an upload arrived for transcription (type/size only, NO name,
        # NO content — the transcript itself is never persisted anywhere).
        activity.record("stt", "upload_received", status="running", source="upload",
                        file_type=file_type, size_bytes=len(content))

        try:
            content = _ensure_wav(content, extension)
        except Exception as error:
            _stt_fail(400,
                      f"Could not decode {extension or 'the audio file'} as audio: {error}",
                      "decode_failed", file_type)

        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp.write(content)
                tmp_path = tmp.name

            # Determine routing based on active STT provider & online_enabled configuration
            from tts_config import load_config
            cfg = load_config()
            stt_cfg = cfg.get("stt", {})
            active_stt = stt_cfg.get("active_provider", "whisper")
            allow_fallback = bool(stt_cfg.get("allow_fallback", cfg.get("allow_fallback", True)))
            stt_provs = stt_cfg.get("providers", {})

            # Online STT providers are groq-stt and gemini-stt
            is_online_target = active_stt in ("groq-stt", "gemini-stt")
            online_enabled = bool(stt_provs.get(active_stt, {}).get("online_enabled", False))

            transcript = ""
            selected_provider = active_stt
            selected_model = stt_provs.get(active_stt, {}).get("model", "default")
            produced_online = False
            fallback_used = False

            if is_online_target and online_enabled:
                # User has explicitly enabled online provider
                cmd = f"/{active_stt}"
                try:
                    res = auditory_engine.transcribe_file_with(cmd, tmp_path)
                    if res.get("success"):
                        data_res = res.get("data") or {}
                        transcript = data_res.get("text", "")
                        selected_provider = active_stt
                        selected_model = stt_provs.get(active_stt, {}).get("model", "default")
                        produced_online = True
                    else:
                        raise RuntimeError(res.get("message", "Online transcription failed"))
                except Exception as exc:
                    if allow_fallback:
                        fallback_used = True
                    else:
                        raise HTTPException(status_code=400, detail=f"Online STT failed: {exc}")

            # If offline target, or fallback needed:
            # attached files are transcribed with OpenAI Whisper base.en
            # (WhisperFileProvider) first, and the local faster-whisper model
            # stream model only as a last-resort fallback.
            if not transcript:
                produced_online = False
                selected_provider = "whisper-file"
                selected_model = "base.en"

                res = auditory_engine.transcribe_file_with("/whisper-file", tmp_path)
                if res.get("success"):
                    data_res = res.get("data") or {}
                    transcript = data_res.get("text", "")
                    selected_provider = data_res.get("provider", "whisper-file")
                else:
                    logger.warning("whisper-file provider failed, trying faster-whisper fallback: %s", res.get("message"))

                if not transcript:
                    try:
                        from faster_whisper import WhisperModel
                        # base.en is what the STT tab installs for the mic;
                        # tiny.en is the older, smaller download.
                        for _fw in ("base.en", "tiny.en"):
                            whisper_dir = model_paths.STT_WHISPER_DIR / _fw
                            hits = list(whisper_dir.glob("**/model.bin")) if whisper_dir.is_dir() else []
                            if not hits:
                                continue
                            m = WhisperModel(str(hits[0].parent), device="cpu", compute_type="int8")
                            segs, _ = m.transcribe(tmp_path, beam_size=1)
                            transcript = " ".join(s.text for s in segs).strip()
                            selected_provider = "faster-whisper"
                            selected_model = _fw
                            break
                    except Exception as exc:
                        logger.warning("faster-whisper fallback failed: %s", exc)

                if not transcript:
                    activity.record("stt", "transcribe_failed", status="failed", source="upload",
                                    file_type=file_type, reason="no_stt_model",
                                    elapsed_ms=int((time.monotonic() - stt_t0) * 1000))
                    raise HTTPException(status_code=400, detail="Transcription failed (no offline STT model available)")

            # Trace: transcription finished — provider/model/length/time only.
            activity.record(
                "stt", "transcribe_completed", status="completed", source="upload",
                file_type=file_type, provider=selected_provider, model=selected_model,
                transcript_chars=len(transcript), is_online=produced_online,
                fallback_used=fallback_used, elapsed_ms=int((time.monotonic() - stt_t0) * 1000),
            )

            return {
                "text": transcript,
                "provider": selected_provider,
                "model": selected_model,
                "is_online": produced_online,
                "fallback_used": fallback_used,
            }
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    @app.get("/api/stt/providers/health")
    def stt_providers_health() -> dict[str, Any]:
        """Probe each STT provider's readiness, mirroring /api/health/providers."""

        result = auditory_engine.get_provider_health()
        if not result["success"]:
            return {"providers": []}
        return result["data"]

    @app.websocket("/ws/stt/stream")
    async def stt_stream(websocket: WebSocket) -> None:
        _user, _subprotocol = shadow_security.ws_authenticate(websocket.scope)
        if _user is None:
            await websocket.close(code=4401)
            return
        await websocket.accept(subprotocol=_subprotocol)
        stream_engine.note_ws_session_open()
        loop = asyncio.get_running_loop()

        def event_forwarder(event: dict[str, Any]) -> None:
            try:
                future = asyncio.run_coroutine_threadsafe(websocket.send_json(event), loop)
                future.add_done_callback(lambda done: done.exception())
            except Exception:
                pass

        # Audio-lifecycle trace (round 4): the browser opened its capture
        # stream (getUserMedia) — one AUDIO line per WS mic session, so
        # open/close pairs can be counted per take in the admin log.
        try:
            import audio_lifecycle as _al

            _al.trace_with_snapshot(
                "open", direction="in", device="browser:getUserMedia",
                note="mic websocket connected (browser holds the capture stream)",
            )
        except Exception:
            pass

        session = stream_engine.AudioStreamSession(event_forwarder)
        unregister_legacy = auditory_engine.register_stream_listener(event_forwarder)

        try:
            status = stream_engine.get_stt_pipeline_status()
            await websocket.send_json({"type": "status", "listening": True, "stt": status})

            while True:
                message = await websocket.receive()
                if "bytes" in message and message["bytes"]:
                    session.feed_pcm_chunk(message["bytes"])
                elif "text" in message and message["text"]:
                    try:
                        data = json.loads(message["text"])
                        action = data.get("action")
                        if action == "stop":
                            session.stop()
                        elif action == "cancel":
                            session.cancel()
                    except Exception:
                        pass
        except WebSocketDisconnect:
            session.cancel()
        except Exception:
            session.cancel()
        finally:
            unregister_legacy()
            session.stop()
            stream_engine.note_ws_session_closed()
            # Audio-lifecycle trace: the browser closed the mic session. The
            # stop is only "full" when every getUserMedia track is stopped
            # client-side (App.tsx releaseMicHardware does that); this line
            # marks the moment the backend stopped receiving audio.
            try:
                import audio_lifecycle as _al

                _al.trace_with_snapshot(
                    "close", direction="in", device="browser:getUserMedia",
                    note="mic websocket closed",
                )
            except Exception:
                pass

    # -- Nexus LLM Brain routes ----------------------------------------------

    @app.get("/api/nexus/providers")
    def nexus_providers() -> dict[str, Any]:
        return {
            "providers": [p.model_dump() for p in nexus_registry.get_all_providers_info()],
            "active_provider": nexus_registry.active_provider_id,
            "allow_fallback": nexus_registry.allow_fallback,
        }

    @app.get("/api/nexus/providers/{provider_id}/models")
    async def nexus_provider_models(provider_id: str) -> dict[str, Any]:
        provider = nexus_registry.get_provider(provider_id)
        if not provider:
            raise HTTPException(status_code=404, detail=f"Unknown Nexus provider: {provider_id}")
        models = await provider.list_models()
        details = await provider.model_details()
        return {
            "provider": provider_id,
            "models": models,
            # Richer per-model metadata (free/paid flags for gateways like
            # xKiro) — the dashboard model picker shows Free-only lists for
            # providers that expose the information.
            "model_details": details,
            "current_model": provider.current_model,
            "default_model": provider.default_model,
        }

    @app.get("/api/nexus/status")
    def nexus_status() -> dict[str, Any]:
        active_prov = nexus_registry.get_provider(nexus_registry.active_provider_id)
        return {
            "active_provider": nexus_registry.active_provider_id,
            "allow_fallback": nexus_registry.allow_fallback,
            "active_ready": active_prov.is_ready() if active_prov else False,
            "is_online": active_prov.is_online if active_prov else False,
            "current_model": active_prov.current_model if active_prov else "",
            "providers": [p.model_dump() for p in nexus_registry.get_all_providers_info()],
        }

    # -- Query classification -------------------------------------------
    #
    # The classifier is deliberately SEPARATE from the brain: it has its
    # own key, its own enable switch and its own model, and it keeps
    # working whichever provider is active as the brain. Changing the
    # brain must never switch classification off.

    @app.get("/api/query-classification")
    def get_query_classification() -> dict[str, Any]:
        try:
            import query_classification as qc

            # `qc.module` is the live module. Read the live
            # attributes off it: the shim's top-level copies would go stale
            # as soon as the user saves a different model.
            live = getattr(qc, "module", qc)
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "error": str(exc)}

        cfg = {}
        try:
            from tts_config import load_config

            cfg = (load_config() or {}).get("query_classification", {}) or {}
        except Exception:  # noqa: BLE001
            pass

        return {
            "available": True,
            "enabled": bool(cfg.get("enabled", True)),
            "model": str(cfg.get("model") or live.CLASSIFIER_MODEL),
            "default_model": live.CLASSIFIER_MODEL,
            "configured": bool(live._cohere_api_key()),
            "timeout_s": live.CLASSIFIER_TIMEOUT_S,
            "max_tokens": live.CLASSIFIER_MAX_TOKENS,
            "intents": list(live.INTENTS),
            "tool_intents": sorted(live.TOOL_INTENTS),
            # Which brain is active — shown so the user can see at a glance
            # that the two are independent.
            "active_brain": nexus_registry.active_provider_id,
        }

    @app.post("/api/query-classification")
    def set_query_classification(body: QueryClassificationBody) -> dict[str, Any]:
        from tts_config import load_config, save_config

        cfg = load_config()
        section = cfg.setdefault("query_classification", {})
        if body.enabled is not None:
            section["enabled"] = bool(body.enabled)
        if body.model is not None:
            model = body.model.strip()
            if model:
                section["model"] = model
                try:
                    import query_classification as qc

                    # Mutate the REAL module in place so the running
                    # process picks up the change without a restart.
                    getattr(qc, "module", qc).CLASSIFIER_MODEL = model
                except Exception:  # noqa: BLE001
                    pass
        # Secrets live in api_keys only — this endpoint never writes one.
        save_config(cfg)
        return get_query_classification()

    @app.post("/api/query-classification/test")
    def test_query_classification(body: QueryClassificationTestBody) -> dict[str, Any]:
        """Classify one query live and report exactly what would happen."""

        try:
            import query_classification as qc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"classifier unavailable: {exc}")

        live = getattr(qc, "module", qc)
        if not live._cohere_api_key():
            raise HTTPException(
                status_code=400,
                detail="No Cohere key configured. Paste one in the Query Classifier section.",
            )

        plan = qc.route(body.query)
        return {
            "ok": True,
            "query": plan.query,
            "source": plan.source,
            "elapsed_ms": round(plan.elapsed_ms, 1),
            "opening_line": plan.opening_line,
            "intents": [i.as_dict() for i in plan.intents],
            "needs_live_data": plan.needs_live_data,
            "plan": plan.as_dict(),
        }

    @app.post("/api/nexus/provider")
    def nexus_set_provider(body: NexusProviderUpdateBody) -> dict[str, Any]:
        if body.make_active:
            if not nexus_registry.set_active_provider(body.provider_id):
                raise HTTPException(status_code=404, detail=f"Provider {body.provider_id} not found.")

        success, msg = nexus_registry.update_provider_settings(
            body.provider_id,
            model=body.model,
            online_enabled=body.online_enabled,
        )
        if not success:
            raise HTTPException(status_code=400, detail=msg or "Failed to update provider.")

        prov = nexus_registry.get_provider(body.provider_id)
        return {
            "success": True,
            "message": msg or f"Provider {body.provider_id} updated.",
            "provider": prov.get_info().model_dump() if prov else None,
            "active_provider": nexus_registry.active_provider_id,
        }

    def _derive_chat_mode(body: NexusChatRequest) -> None:
        """Fill in the Shadow-System mode when the caller did not send one.

        Proxy/VOX chat derives from the persisted dashboard view so the
        brain receives the right mode overlay without a frontend change.
        """
        if body.mode:
            return
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.is_file() else {}
            view = cfg.get("ui", {}).get("view", "vox")
        except Exception:
            view = "vox"
        body.mode = "proxy" if view == "conversation" else "vox"

    @app.post("/api/nexus/chat")
    async def nexus_chat(body: NexusChatRequest):
        # Context blocks and system messages are server-assembled only: a
        # client could otherwise inject trusted-looking instructions.
        body.context_blocks = []
        body.messages = [m for m in body.messages if m.role in ("user", "assistant")]
        if not body.messages:
            raise HTTPException(status_code=422, detail="The message is empty.")
        _derive_chat_mode(body)
        total_chars = sum(len(m.content) for m in body.messages)
        if total_chars > MAX_CHAT_CHARS:
            raise HTTPException(
                status_code=413,
                detail=f"Chat input is {total_chars} characters; the limit for one request is {MAX_CHAT_CHARS}.",
            )
        run_id = activity.new_run("chat")
        activity.begin(run_id, "chat",
                       provider=body.provider or nexus_registry.active_provider_id,
                       model=body.model or "", stream=body.stream, mode=body.mode or "",
                       messages=len(body.messages), input_chars=total_chars,
                       thinking_effort=body.thinking_effort or "")
        # ---- admin log: what the user actually asked -------------------
        # The last user turn is the query. Everything else here is the same
        # metadata activity already records; the query/response/thinking
        # content is what makes the Admin dashboard useful.
        try:
            import admin_log as _admin

            _user_turn = ""
            for _m in reversed(body.messages):
                if getattr(_m, "role", "") == "user":
                    _user_turn = getattr(_m, "content", "") or ""
                    break
            _admin.chat_start(
                run_id,
                provider=body.provider or nexus_registry.active_provider_id,
                model=body.model or "", mode=body.mode or "",
                query=_user_turn, messages=len(body.messages),
                thinking_effort=body.thinking_effort or "",
            )
        except Exception:
            pass

        if body.stream:
            async def event_generator():
                saw_error = None
                # Collected across the stream so the admin log records the
                # whole turn: reply text, model reasoning, and any tool the
                # model reached for.
                _text: list[str] = []
                _think: list[str] = []
                _tools: list[dict[str, Any]] = []
                _fns: list[str] = []
                _pipeline: str | None = None
                try:
                    async for ev in nexus_manager.stream_chat(body):
                        etype = getattr(ev, "type", "")
                        if etype == "error":
                            saw_error = ev.message
                        elif etype == "response.delta":
                            _text.append(getattr(ev, "text", "") or "")
                        elif etype == "thinking.delta":
                            _think.append(getattr(ev, "text", "") or "")
                        elif etype == "response.complete":
                            if getattr(ev, "text", ""):
                                _text = [ev.text]
                            _pipeline = getattr(ev, "pipeline", None)
                        elif etype.startswith("tool"):
                            _name = getattr(ev, "name", "") or etype
                            _tools.append({
                                "name": _name,
                                "args": getattr(ev, "arguments", None) or getattr(ev, "args", None),
                                "output": getattr(ev, "output", None) or getattr(ev, "result", None),
                            })
                            if _name and _name not in _fns:
                                _fns.append(_name)
                        data = ev.model_dump()
                        yield f"data: {json.dumps(data)}\n\n"
                finally:
                    if saw_error:
                        activity.end(run_id, "chat", status="failed", reason=str(saw_error)[:200])
                    else:
                        activity.end(run_id, "chat", status="completed")
                    try:
                        import admin_log as _admin

                        _admin.chat_end(
                            run_id,
                            response="".join(_text),
                            thinking="".join(_think),
                            tools=_tools, functions=_fns,
                            elapsed_ms=None,
                            status="failed" if saw_error else "completed",
                            error=str(saw_error)[:200] if saw_error else "",
                        )
                    except Exception:
                        pass
                    # Round 4: the per-turn pipeline line, printed to the
                    # terminal and recorded in the admin log (additive).
                    try:
                        if _pipeline:
                            import pipeline_trace

                            pipeline_trace.emit(_pipeline)
                    except Exception:
                        pass

            from fastapi.responses import StreamingResponse
            return StreamingResponse(
                event_generator(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                    "X-Run-Id": run_id,
                },
            )
        else:
            full_text = ""
            last_error = None
            _think: list[str] = []
            _tools: list[dict[str, Any]] = []
            _fns: list[str] = []
            _pipeline: str | None = None
            async for ev in nexus_manager.stream_chat(body):
                etype = getattr(ev, "type", "")
                if etype == "response.complete":
                    full_text = getattr(ev, "text", "") or ""
                    _pipeline = getattr(ev, "pipeline", None)
                elif etype == "thinking.delta":
                    _think.append(getattr(ev, "text", "") or "")
                elif etype.startswith("tool"):
                    _name = getattr(ev, "name", "") or etype
                    _tools.append({"name": _name,
                                   "args": getattr(ev, "arguments", None) or getattr(ev, "args", None),
                                   "output": getattr(ev, "output", None) or getattr(ev, "result", None)})
                    if _name and _name not in _fns:
                        _fns.append(_name)
                elif etype == "error":
                    last_error = ev.message
            if last_error and not full_text:
                activity.end(run_id, "chat", status="failed", reason=str(last_error)[:200])
                try:
                    import admin_log as _admin

                    _admin.chat_end(run_id, response="", thinking="".join(_think),
                                    tools=_tools, functions=_fns,
                                    status="failed", error=str(last_error)[:200])
                except Exception:
                    pass
                raise HTTPException(status_code=400, detail=last_error)
            activity.end(run_id, "chat", status="completed", output_chars=len(full_text))
            try:
                import admin_log as _admin

                _admin.chat_end(run_id, response=full_text, thinking="".join(_think),
                                tools=_tools, functions=_fns, status="completed")
            except Exception:
                pass
            try:
                if _pipeline:
                    import pipeline_trace

                    pipeline_trace.emit(_pipeline)
            except Exception:
                pass
            return {"text": full_text, "provider": body.provider or nexus_registry.active_provider_id, "run_id": run_id}

    @app.post("/api/nexus/chat/cancel")
    def nexus_chat_cancel(body: NexusCancelBody) -> dict[str, Any]:
        cancelled = nexus_manager.cancel(body.session_id)
        activity.record("chat", "cancelled", status="cancelled", session_id=body.session_id, cancelled=cancelled)
        return {"success": True, "cancelled": cancelled, "session_id": body.session_id}

    @app.websocket("/ws/nexus/chat")
    async def nexus_ws_chat(websocket: WebSocket) -> None:
        _user, _subprotocol = shadow_security.ws_authenticate(websocket.scope)
        if _user is None:
            await websocket.close(code=4401)
            return
        await websocket.accept(subprotocol=_subprotocol)
        from uuid import uuid4
        session_id = f"ws-{uuid4().hex[:8]}"
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    data = json.loads(raw)
                except Exception:
                    await websocket.send_text(json.dumps({"type": "error", "message": "Invalid JSON"}))
                    continue

                action = data.get("action", "chat")
                if action == "cancel":
                    target_sess = data.get("session_id", session_id)
                    nexus_manager.cancel(target_sess)
                    await websocket.send_text(json.dumps({"type": "status", "state": "cancelled"}))
                    continue

                if action == "chat":
                    try:
                        raw_messages = data.get("messages", [])[:50]
                        req_messages = [
                            NexusMessage(role=m.get("role", "user"), content=str(m.get("content", ""))[:MAX_CHAT_CHARS])
                            for m in raw_messages
                            if isinstance(m, dict) and m.get("role") in ("user", "assistant")
                        ]
                        chat_req = NexusChatRequest(
                            messages=req_messages,
                            provider=data.get("provider"),
                            model=data.get("model"),
                            stream=True,
                            session_id=data.get("session_id", session_id),
                            temperature=data.get("temperature", 0.7),
                            max_tokens=data.get("max_tokens", 2048),
                            mode=data.get("mode"),
                            user_name=data.get("user_name"),
                        )
                    except Exception:
                        await websocket.send_text(json.dumps({"type": "error", "message": "invalid_request"}))
                        continue
                    if sum(len(m.content) for m in chat_req.messages) > MAX_CHAT_CHARS:
                        await websocket.send_text(json.dumps({"type": "error", "message": "payload_too_large"}))
                        continue
                    _derive_chat_mode(chat_req)
                    async for ev in nexus_manager.stream_chat(chat_req):
                        await websocket.send_text(json.dumps(ev.model_dump()))
        except WebSocketDisconnect:
            nexus_manager.cancel(session_id)
        except Exception:
            logger.exception("WS nexus chat error")
            nexus_manager.cancel(session_id)

    # -- Tools/OCR adapter (all /api/tools/ocr endpoints) ---------------------
    # Thin bridge to the standalone Tools/OCR tool (Prompt 2, Task A).
    # /api is already proxied by Vite, so no proxy change is needed.
    from ocr_adapter import router as ocr_router

    # -- Typed tool protocol (discover + validated invoke) --------------------
    # Mounted BEFORE the OCR adapter: GET /api/tools (exact) and
    # POST /api/tools/{name}/invoke do not collide with /api/tools/ocr/*.
    import tool_api

    app.include_router(tool_api.create_tool_router(tool_api.default_builders()), prefix="/api/tools", tags=["Tools"])
    app.include_router(ocr_router)

    # PIRATE caption style layer (Shadow-System/pirate-style) — proxy/vox front
    from style_api import router as pirate_style_router
    app.include_router(pirate_style_router, prefix="/api", tags=["Pirate Style"])

    # Learning simulation: replay past queries, collect the owner's verdicts,
    # and teach the local query classifier (stored in .runtime/).
    from learning_api import router as learning_router
    app.include_router(learning_router, prefix="/api", tags=["Classifier learning"])

    # Power Up + first-run setup: the one place that stores keys, the Supabase
    # project and the system prompt (NLUI/powerup.py).
    from powerup_api import router as powerup_router
    app.include_router(powerup_router, prefix="/api", tags=["Power Up & setup"])

    # Pocket TTS voice cloning (Power Up -> Pocket TTS -> Clone a voice).
    from pocket_clone_api import router as pocket_clone_router
    app.include_router(pocket_clone_router, prefix="/api", tags=["Pocket TTS voice cloning"])

    # Admin API — the detailed operator log (in-memory ring, round 5)
    # and its dashboard.
    # Imported lazily so a problem here can never stop the app booting.
    try:
        import admin_api as _admin_api

        app.include_router(_admin_api.router, prefix="/api", tags=["Admin"])
    except Exception:
        logger.exception("admin API router not mounted")

    # -- Auth + version + observability endpoints ------------------------------

    import activity

    @app.get("/api/version")
    def api_version() -> dict[str, Any]:
        return {"app": "shadow", "api": "v1", "version": app.version}

    @app.get("/api/auth/config")
    def auth_config() -> dict[str, Any]:
        """Public, secret-free: whether server-side sign-in checks can work."""
        import powerup

        return {"app": "shadow", "auth": powerup.auth_mode(), "supabase_configured": shadow_security.VERIFIER.configured}

    @app.get("/api/auth/me")
    def auth_me(request: Request) -> dict[str, Any]:
        """Who the server thinks is calling (verifies the session end to end)."""
        user = shadow_security.current_user(request)
        return {"id": user.get("id"), "email": user.get("email"), "kind": user.get("kind")}

    @app.get("/api/traces")
    def traces_list(kind: str = "", run_id: str = "", limit: int = 200) -> dict[str, Any]:
        return {"records": activity.query(kind or None, run_id or None, limit), "retention": "2000 records in memory; JSONL only if SHADOW_TRACE_FILE is set"}

    @app.get("/api/traces/{run_id}")
    def traces_one(run_id: str) -> dict[str, Any]:
        return {"records": activity.query(run_id=run_id)}

    # -- Dashboard static mount ----------------------------------------------

    if DASHBOARD_DIST.is_dir():
        # Client-side routes (/login, /signup, /auth/callback, …) are served
        # the dashboard's index.html so a refresh or an auth redirect never
        # 404s. Real files and every /api route keep priority.
        _index_html = DASHBOARD_DIST / "index.html"
        _spa_routes = ("login", "signup", "verify-email", "onboarding", "forgot-password",
                       "reset-password", "auth", "setup", "local-access")

        @app.get("/{spa_path:path}", include_in_schema=False)
        def dashboard_spa(spa_path: str):
            first = spa_path.split("/", 1)[0]
            if first in _spa_routes and _index_html.is_file():
                return FileResponse(_index_html, media_type="text/html")
            candidate = (DASHBOARD_DIST / spa_path).resolve()
            if spa_path and candidate.is_file() and DASHBOARD_DIST.resolve() in candidate.parents:
                return FileResponse(candidate)
            if not spa_path and _index_html.is_file():
                return FileResponse(_index_html, media_type="text/html")
            raise HTTPException(status_code=404, detail="Not found.")
    else:
        @app.get("/")
        def missing_dashboard() -> dict[str, Any]:
            return {
                "message": "The dashboard has not been built yet.",
                "build": f'cd "{DASHBOARD_DIST.parent}" && npm install && npm run build',
                "api": "/api/providers",
            }

    # -- OpenAPI polish: versioned metadata, grouping, auth scheme -----------

    app.title = "Shadow API"
    app.description = """
Shadow is a local voice-driven AI dashboard. This document covers the whole
HTTP surface; the **versioned developer API** lives under `/api/v1/...`
(mapped onto the same handlers as the legacy `/api/...` paths, which stay
for the bundled dashboard).

## Security model
- Every `/api` and `/ws` route except `/api/health`, `/api/version`,
  `/api/auth/config` and `/api/setup/status` needs credentials — from
  localhost too:
  - the signed-in user's **Supabase access token** as
    `Authorization: Bearer <jwt>` (WebSockets: subprotocols
    `["shadow-auth", <jwt>]`), verified server-side; or
  - the **service token** for local scripts in the `X-Shadow-Token` header
    (`SHADOW_API_TOKEN`, or the generated `.runtime/api_token`). Without a
    Supabase project (local mode) browsers use this token too, as their
    local access token.
- Until first-run setup is finished, `/api/setup/*` also accepts requests
  without credentials from this computer only; afterwards those writes are
  refused and settings live in Power Up (`/api/credentials`, `/api/powerup/*`).
- `GET /api/auth/me` returns the authenticated caller.
- Credentials travel in headers only (no cookies). State-changing requests
  from browser origins outside `SHADOW_ALLOWED_ORIGINS` are refused.

## Envelope
`/api/v1/*` JSON responses use one envelope:
`{"ok": true, "data": ...}` on success,
`{"ok": false, "error": {"code", "message"[, "retry_after"|"fields"]}}`
on failure. Error codes are stable: `unauthenticated`, `session_expired`,
`forbidden`, `origin_not_allowed`, `validation_failed`, `not_found`,
`method_not_supported`, `length_required`, `payload_too_large`,
`rate_limited`, `request_failed`, `internal_error`.
SSE/WebSocket streams pass through raw and report failures as typed
`error` events inside the stream. Every v1 response carries `X-Run-Id`.

## Limits
- Request bodies: 2 MB default; 30 MB for audio uploads.
- TTS text ≤ 5 000 chars; Nexus chat ≤ 24 000 chars total.
- Rate limits are per client IP and per user, per minute, per route class
  (429 carries `retry_after`).

## Minimal developer example
```bash
TOKEN=$(cat .runtime/api_token)   # or the value of SHADOW_API_TOKEN
curl -s http://127.0.0.1:7860/api/v1/tools -H "X-Shadow-Token: $TOKEN" | jq
curl -s http://127.0.0.1:7860/api/v1/tools/tts.render/invoke \\
     -H "X-Shadow-Token: $TOKEN" -H 'Content-Type: application/json' \\
     -d '{"arguments": {"text": "Hello from Shadow."}}' | jq
```
"""

    tag_by_prefix = (
        ("/api/v1", "Versioned API"),
        ("/api/synthesize", "Speech (TTS)"), ("/api/audio", "Speech (TTS)"), ("/api/renders", "Speech (TTS)"),
        ("/api/stt", "Speech (STT)"), ("/ws/stt", "Speech (STT)"),
        ("/api/models", "Models"),
        ("/api/providers", "Providers"),
        ("/api/nexus", "Nexus LLM"), ("/ws/nexus", "Nexus LLM"),
        ("/api/credentials", "Credentials"),
        ("/api/setup", "Power Up & setup"), ("/api/powerup", "Power Up & setup"),
        ("/api/webrtc", "Legacy"),
        ("/api/auth", "Auth"), ("/api/health", "System"), ("/api/version", "System"), ("/api/ui", "System"),
        ("/api/tools", "Tools"),
        ("/api/traces", "Observability"),
    )
    for route in app.routes:
        path = getattr(route, "path", "")
        for prefix, tag in tag_by_prefix:
            if path.startswith(prefix):
                route.tags = [tag]
                break

    from fastapi.openapi.utils import get_openapi

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(title=app.title, version=app.version, routes=app.routes, description=app.description)
        schema.setdefault("components", {})["securitySchemes"] = {
            "ShadowToken": {"type": "apiKey", "in": "header", "name": "X-Shadow-Token",
                            "description": "Service token for local scripts (SHADOW_API_TOKEN or .runtime/api_token)."},
            "BearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT",
                           "description": "Supabase access token of the signed-in user."},
        }
        schema["security"] = [{"ShadowToken": []}, {"BearerAuth": []}]
        schema.setdefault("tags", [])
        seen = {t.get("name") for t in schema["tags"]}
        for _, tag in tag_by_prefix:
            if tag not in seen:
                schema["tags"].append({"name": tag})
                seen.add(tag)
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]

    return app


# Target for ``python -m uvicorn server:app``. ``create_app`` stays the factory
# NLUI.py uses so both entrypoints build the same application.
app = create_app()

try:
    import resource_tuning as _rtune
    _rtune.apply()
except Exception:
    pass


def _warm_pocket_tts_in_ram() -> None:
    """Preload the pocket-tts model into RAM at boot (owner directive:
    "use RAM so it works flash fast"). The model stays resident, so the
    FIRST spoken reply costs zero load latency. Only warms when the
    weights are ALREADY local — never downloads at boot; first use
    downloads on demand exactly as before."""
    import threading as _threading

    def _warm() -> None:
        try:
            try:
                from model_paths import TTS_POCKET_DIR
            except Exception:
                return
            try:
                if not any(TTS_POCKET_DIR.rglob("*.safetensors")):
                    return  # nothing installed yet — stay lazy
            except Exception:
                return
            from tts_providers.pocket_tts import PocketTTSProvider

            provider = PocketTTSProvider()
            model = provider._load_model()  # resident from here on
            rate = getattr(model, "sample_rate", "?")
            try:
                import activity

                activity.record(
                    "resources", "pocket_warm", status="resident",
                    sample_rate=rate,
                )
            except Exception:
                pass
        except Exception:
            pass  # warming is best-effort; the lazy path still works

    _threading.Thread(target=_warm, name="pocket-warm", daemon=True).start()


_warm_pocket_tts_in_ram()
