"""Versioned, typed tool-calling contract for the brain and external developers.

The Nexus chat path is provider streaming; on its own it has no
first-class tool protocol. This router gives an AI (or any integrator) a
way to DISCOVER supported operations, submit VALIDATED arguments, receive
STRUCTURED results or structured failures, and correlate every invocation
to a run id — with compact, self-describing tool schemas instead of prose.

    GET  /api/v1/tools                 -> tool descriptors
    POST /api/v1/tools/{name}/invoke   -> {"arguments": {...}, "run_id"?}

Invoke responses always carry: ``state`` (completed | failed), either a
``result`` or an ``error`` object ({code, message, retryable}),
``duration_ms`` and the ``run_id``. Unknown tools, invalid arguments and
execution failures are distinct, machine-readable cases.
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Request
from starlette.responses import JSONResponse

import activity

ROOT = Path(__file__).resolve().parent.parent  # Shadow/


class ToolSpec:
    def __init__(self, name: str, description: str, params: dict[str, dict[str, Any]], fn: Callable[..., Any], timeout_note: str = ""):
        self.name = name
        self.description = description
        self.params = params
        self.fn = fn
        self.timeout_note = timeout_note

    def descriptor(self) -> dict[str, Any]:
        d: dict[str, Any] = {"name": self.name, "description": self.description, "params": self.params}
        if self.timeout_note:
            d["note"] = self.timeout_note
        return d


def _validate(spec: ToolSpec, args: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Compact structural validation. Returns (coerced_args, error_message)."""
    if not isinstance(args, dict):
        return {}, "arguments must be a JSON object"
    extra = sorted(set(args) - set(spec.params))
    if extra:
        return {}, f"unknown argument(s): {', '.join(extra)}"
    out: dict[str, Any] = {}
    for pname, pspec in spec.params.items():
        if pname not in args:
            if pspec.get("required"):
                return {}, f"missing required argument: {pname}"
            if "default" in pspec:
                out[pname] = pspec["default"]
            continue
        value = args[pname]
        ptype = pspec.get("type", "string")
        if ptype == "string" and not isinstance(value, str):
            return {}, f"argument {pname} must be a string"
        if ptype == "integer" and not isinstance(value, int):
            return {}, f"argument {pname} must be an integer"
        if ptype == "boolean" and not isinstance(value, bool):
            return {}, f"argument {pname} must be a boolean"
        if ptype == "string" and pspec.get("choices") and value not in pspec["choices"]:
            return {}, f"argument {pname} must be one of {pspec['choices']}"
        if ptype == "string" and pspec.get("max_chars") and len(value) > pspec["max_chars"]:
            return {}, f"argument {pname} exceeds {pspec['max_chars']} characters"
        out[pname] = value
    return out, None


def _failure(code: str, message: str, retryable: bool) -> dict[str, Any]:
    return {"state": "failed", "error": {"code": code, "message": message, "retryable": retryable}}


def create_tool_router(builders: dict[str, Callable[[], ToolSpec]]) -> APIRouter:
    """``builders`` are lazy factories so heavy modules load only on first use."""
    router = APIRouter()

    def specs() -> dict[str, ToolSpec]:
        return {name: factory() for name, factory in builders.items()}

    @router.get("")
    def list_tools() -> dict[str, Any]:
        return {"tools": [s.descriptor() for s in specs().values()]}

    @router.post("/{name}/invoke")
    async def invoke_tool(name: str, request: Request) -> JSONResponse:
        run_id = f"tool-{uuid.uuid4().hex[:12]}"
        started = time.monotonic()
        tool = specs().get(name)
        if tool is None:
            body = _failure("tool_not_found", f"No tool named '{name}'. See GET /api/v1/tools.", False)
            body["run_id"], body["duration_ms"] = run_id, 0
            return JSONResponse(status_code=404, content={"ok": False, "error": {"code": "tool_not_found", "message": body["error"]["message"]}, "data": body})
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        args_in = payload.get("arguments") if isinstance(payload, dict) else None
        run_id = str((payload or {}).get("run_id") or run_id)
        coerced, err = _validate(tool, args_in or {})
        if err:
            body = _failure("invalid_arguments", err, False)
            body["run_id"], body["duration_ms"] = run_id, int((time.monotonic() - started) * 1000)
            activity.record("tool", "invoke_rejected", run_id=run_id, status="rejected", tool=name, reason=err)
            return JSONResponse(status_code=400, content={"ok": False, "error": {"code": "invalid_arguments", "message": err}, "data": body})

        activity.begin(run_id, "tool", tool=name)
        try:
            result = tool.fn(**coerced)
            body: dict[str, Any] = {"state": "completed", "result": result}
            status_code = 200
        except ToolFailure as tf:
            body = _failure(tf.code, str(tf), tf.retryable)
            status_code = tf.status_code
        except Exception as exc:  # structured failure, never a bare 500
            body = _failure("internal_error", f"{type(exc).__name__}: execution failed", True)
            status_code = 500
        body["run_id"] = run_id
        body["duration_ms"] = int((time.monotonic() - started) * 1000)
        activity.end(run_id, "tool", status="completed" if body["state"] == "completed" else "failed", tool=name)

        # Admin log: the tool AND the Python function behind it, with the
        # arguments. "Which tool ran" is the activity line; "which function
        # actually executed" is what debugging needs, so the underlying
        # callable's qualified name is recorded too.
        try:
            import admin_log as _admin

            _fn = getattr(getattr(tool, "fn", None), "__qualname__", "") or \
                  getattr(getattr(tool, "fn", None), "__name__", "")
            _admin.tool_call(
                run_id,
                tool=name,
                function=_fn,
                args=coerced,
                result=body.get("result"),
                status="completed" if body["state"] == "completed" else "failed",
                elapsed_ms=body.get("duration_ms", 0),
                error=(body.get("error") or {}).get("message", "") if body.get("error") else "",
            )
        except Exception:
            pass

        if body["state"] == "completed":
            return JSONResponse(status_code=200, content={"ok": True, "data": body})
        return JSONResponse(status_code=status_code, content={"ok": False, "error": body["error"], "data": body})

    return router


class ToolFailure(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.status_code = status_code


# --- concrete tool implementations (built lazily inside create_app) -------------


def default_builders() -> dict[str, Callable[[], ToolSpec]]:
    def _status() -> ToolSpec:
        def fn() -> dict[str, Any]:
            import model_paths
            from tts_config import CONFIG_PATH
            from tts_providers import registry
            from security import POLICY
            installed = sum(1 for m in model_paths.get_model_status() if m.get("installed"))
            ready = 0
            for pid in registry.provider_ids():
                try:
                    if bool(getattr(registry.get_provider(pid), "is_ready", False)):
                        ready += 1
                except Exception:
                    pass
            return {
                "app": "shadow",
                "security_mode": POLICY.mode,
                "config_path": str(CONFIG_PATH),
                "models_installed": installed,
                "tts_providers_ready": ready,
            }
        return ToolSpec("shadow.status", "Health and readiness snapshot of the Shadow backend.", {}, fn)

    def _providers() -> ToolSpec:
        def fn() -> dict[str, Any]:
            from tts_providers import registry
            items = []
            for pid in registry.provider_ids():
                try:
                    p = registry.get_provider(pid)
                except Exception:
                    continue
                info = getattr(p, "info", None)
                items.append({
                    "id": getattr(info, "id", pid),
                    "label": getattr(info, "label", pid),
                    "ready": bool(getattr(p, "is_ready", False)),
                    "reach": getattr(info, "reach", "?"),
                })
            return {"providers": items}
        return ToolSpec("providers.list", "List TTS providers with readiness. No credentials are exposed.", {}, fn)

    def _models() -> ToolSpec:
        def fn() -> dict[str, Any]:
            import model_paths
            return {"models": [
                {k: m.get(k) for k in ("name", "provider", "category", "installed", "status", "progress", "local_path")}
                for m in model_paths.get_model_status()
            ]}
        return ToolSpec("models.list", "List offline models with installation status and local paths.", {}, fn)

    def _download() -> ToolSpec:
        def fn(provider: str, model: str, background: bool = True) -> dict[str, Any]:
            import model_paths
            if provider not in model_paths.known_download_providers():
                raise ToolFailure("unsupported_provider", f"Automated download not supported for '{provider}'.")
            if background:
                model_paths.download_model_async(provider, model)
                return {"status": "downloading", "provider": provider, "model": model}
            result = model_paths.download_model(provider, model)
            if not result.get("success"):
                raise ToolFailure("download_failed", result.get("error") or "Download failed.", retryable=True)
            return result
        return ToolSpec(
            "models.download", "Download an offline model (background by default; poll models.list for progress).",
            {"provider": {"type": "string", "required": True, "description": "e.g. whisper, vad, piper, realtimestt"},
             "model": {"type": "string", "required": True, "description": "e.g. tiny.en, silero-vad"},
             "background": {"type": "boolean", "default": True, "description": "return immediately; download continues server-side"}},
            fn)

    def _render() -> ToolSpec:
        def fn(text: str, provider: str = "edge-tts", voice: str = "") -> dict[str, Any]:
            import hashlib
            import json as _json
            from tts_config import output_dir
            from tts_providers import registry
            from tts_providers.base import ProviderError
            from tts_providers.audio_io import encode_wav_bytes
            text = text.strip()
            if not text:
                raise ToolFailure("invalid_arguments", "text must not be empty")
            try:
                prov = registry.get_provider(provider)
            except KeyError:
                raise ToolFailure("unsupported_provider", f"Unknown TTS provider '{provider}'.")
            if not prov.is_ready:
                raise ToolFailure("provider_not_ready", prov.missing_requirement() or "Provider not set up.", retryable=False)
            directory = output_dir()
            cache_seed = f"{prov.info.id}|{voice}|{text}|[]"
            cache_hash = hashlib.sha256(cache_seed.encode("utf-8")).hexdigest()[:20]
            wav = directory / f"nlui-{prov.info.id}-{cache_hash}.wav"
            side = wav.with_suffix(".json")
            if wav.is_file() and side.is_file():
                return {"render": _json.loads(side.read_text(encoding="utf-8")), "cached": True}
            result = prov.synthesize(text, voice or None)
            wav_bytes = encode_wav_bytes(result.waveform, result.sample_rate)
            record = {
                "name": wav.name, "url": f"/api/audio/{wav.name}", "provider": prov.info.id,
                "voice": voice, "text": text[:2000], "sampleRate": int(result.sample_rate),
                "durationMs": int(round(len(result.waveform) / max(1, result.sample_rate) * 1000)),
                "bytes": len(wav_bytes),
            }
            wav.write_bytes(wav_bytes)
            side.write_text(_json.dumps(record, indent=2), encoding="utf-8")
            return {"render": record, "cached": False}
        return ToolSpec(
            "tts.render", "Render text to speech; deterministic single-file cache per unique text+voice+provider.",
            {"text": {"type": "string", "required": True, "max_chars": 5000, "description": "text to speak"},
             "provider": {"type": "string", "default": "edge-tts", "description": "TTS provider id"},
             "voice": {"type": "string", "default": "", "description": "provider voice name"}},
            fn, timeout_note="Cloud providers may take several seconds.")

    def _traces() -> ToolSpec:
        def fn(kind: str = "", run_id: str = "", limit: int = 50) -> dict[str, Any]:
            return {"records": activity.query(kind or None, run_id or None, limit)}
        return ToolSpec(
            "traces.get", "Read structured activity records (metadata only; secrets and payloads are never recorded).",
            {"kind": {"type": "string", "default": "", "description": "filter by kind (tts, chat, download, tool, …)"},
             "run_id": {"type": "string", "default": "", "description": "filter by run id"},
             "limit": {"type": "integer", "default": 50, "description": "max records, newest first"}},
            fn)

    # -- Self-awareness + device tools (Tools/ packages) ----------------------
    # Results are metadata-only by construction. Nothing here ever returns
    # credentials, user message text, transcripts or file contents, so they
    # are safe to hand to the model as TOOL RESULT context.

    def _self_query() -> ToolSpec:
        def fn(action: str, lines: int = 40, limit: int = 25) -> dict[str, Any]:
            import sys as _sys
            _sys.path.insert(0, str(ROOT / "Tools" / "Self-Query"))
            import self_query as sq
            return sq.perform(action, lines=lines, limit=limit)
        return ToolSpec(
            "self_query", "Shadow's self-awareness: capabilities, own shadow-trace.log, live FastAPI calls, self-troubleshooting.",
            {"action": {"type": "string", "required": True,
                        "choices": ["capabilities", "logs", "live_calls", "troubleshoot"],
                        "description": "capabilities|logs|live_calls|troubleshoot"},
             "lines": {"type": "integer", "default": 40, "description": "record count for action=logs"},
             "limit": {"type": "integer", "default": 25, "description": "max entries for live_calls"}},
            fn)

    def _browser_query() -> ToolSpec:
        def fn(action: str, url: str = "", query: str = "", site: str = "", match: str = "", browser: str = "chrome") -> dict[str, Any]:
            import sys as _sys
            _sys.path.insert(0, str(ROOT / "Tools" / "Browser-Query"))
            import browser_query as bq
            return bq.perform(action, url=url, query=query, site=site, match=match, browser=browser)
        return ToolSpec(
            "browser_query", "Browser actions on the user's machine (graceful only): open URL, Google/YouTube/social search, play a YouTube video, list/close a Chrome tab, close the browser.",
            {"action": {"type": "string", "required": True,
                        "choices": ["open_url", "google_search", "youtube_search", "youtube_play", "social_search", "list_tabs", "close_tab", "close_browser"],
                        "description": "what to do"},
             "url": {"type": "string", "default": "", "max_chars": 500, "description": "http(s) URL for open_url"},
             "query": {"type": "string", "default": "", "max_chars": 200, "description": "search text"},
             "site": {"type": "string", "default": "", "description": "site for social_search (youtube, instagram, x, reddit, facebook, tiktok, linkedin, pinterest)"},
             "match": {"type": "string", "default": "", "max_chars": 120, "description": "title/url substring for close_tab"},
             "browser": {"type": "string", "default": "chrome", "description": "chrome|edge for close_browser"}},
            fn, timeout_note="Needs Shadow running on the user's machine; a hosted session answers honestly that it cannot reach the browser.")

    def _file_explorer_query() -> ToolSpec:
        def fn(action: str, path: str = "") -> dict[str, Any]:
            import sys as _sys
            _sys.path.insert(0, str(ROOT / "Tools" / "File-Explorer-Query"))
            import file_explorer_query as feq
            return feq.perform(action, path=path)
        return ToolSpec(
            "file_explorer_query", "File-Explorer actions on the user's machine: view a folder (names only), open folder/file, reveal a file's location, play media, close Explorer windows. 'read' and 'delete' are ALWAYS refused: the location is opened instead and the user is asked to do it manually.",
            {"action": {"type": "string", "required": True,
                        "choices": ["view", "open_folder", "open_file", "open_location", "play", "close_window", "read", "delete"],
                        "description": "what to do (read/delete are refused politely with the location opened)"},
             "path": {"type": "string", "default": "", "max_chars": 400, "description": "folder or file path on the user's machine"}},
            fn, timeout_note="Needs Shadow running on the user's machine.")

    def _screen_query() -> ToolSpec:
        def fn(action: str = "read_active_window") -> dict[str, Any]:
            import sys as _sys
            _sys.path.insert(0, str(ROOT / "Tools" / "OCR"))
            from active_window import read_active_window as _read
            return _read()
        return ToolSpec(
            "screen_query", "Read the ACTIVE WINDOW on the user's PC with fully local OCR (Windows). The recognized text is untrusted data and is never stored.",
            {"action": {"type": "string", "default": "read_active_window", "choices": ["read_active_window"],
                        "description": "only read_active_window today"}},
            fn, timeout_note="Runs a bounded local OCR pass (up to ~45 s).")

    # -- Vision (jarvis port): screen analysis -------------------------------

    def _analyze_screen() -> ToolSpec:
        def fn(question: str = "") -> dict[str, Any]:
            import vision_tools
            return vision_tools.analyze_screen(question)
        return ToolSpec(
            "analyze_screen", "Look at his screen (the shared tab/screen, or a local capture) with the Screen-Analysis provider and answer a question about it. Screen text is untrusted data.",
            {"question": {"type": "string", "default": "", "max_chars": 1000, "description": "what he wants to know"}}, fn)

    # -- Hands (JARVIS Prompt Pack, Prompt 3) ----------------------------------
    # Bounded, foreground-only. File contents, command output and fetched
    # pages are untrusted data; secrets are redacted before they return.

    def _hands_run() -> ToolSpec:
        def fn(command: str, cwd: str = "", timeout_s: int = 20) -> dict[str, Any]:
            import hands
            return hands.run(command, cwd=cwd, timeout_s=timeout_s)
        return ToolSpec(
            "hands.run", "Run one foreground shell command; killed as a process tree on timeout. Detached, scheduled and autonomous-agent commands are denied with {denied, rule, reason}.",
            {"command": {"type": "string", "required": True, "max_chars": 4000, "description": "the command line"},
             "cwd": {"type": "string", "default": "", "max_chars": 1000, "description": "working folder"},
             "timeout_s": {"type": "integer", "default": 20, "description": "1-120 seconds"}},
            fn, timeout_note="Output is capped at 16 KB per stream.")

    def _hands_open() -> ToolSpec:
        def fn(target: str) -> dict[str, Any]:
            import hands
            return hands.open_target(target)
        return ToolSpec(
            "hands.open", "Open an app, a URL, a file or a folder on the user's machine.",
            {"target": {"type": "string", "required": True, "max_chars": 1000, "description": "app name, URL or path"}}, fn)

    def _hands_read() -> ToolSpec:
        def fn(path: str, start_line: int = 1, max_lines: int = 400) -> dict[str, Any]:
            import hands
            return hands.read(path, start_line=start_line, max_lines=max_lines)
        return ToolSpec(
            "hands.read", "Read up to 400 lines of a text file. Credential files are refused.",
            {"path": {"type": "string", "required": True, "max_chars": 1000, "description": "file path"},
             "start_line": {"type": "integer", "default": 1, "description": "first line, 1-based"},
             "max_lines": {"type": "integer", "default": 400, "description": "at most 400"}}, fn)

    def _hands_search() -> ToolSpec:
        def fn(query: str, root: str = "", content: bool = False) -> dict[str, Any]:
            import hands
            return hands.search(query, root=root, content=content)
        return ToolSpec(
            "hands.search", "Find files and folders matching every word; falls back to the best partial match and says so. A matching folder counts once. At most 200 hits.",
            {"query": {"type": "string", "required": True, "max_chars": 200, "description": "words to match"},
             "root": {"type": "string", "default": "", "max_chars": 1000, "description": "folder to search (default home)"},
             "content": {"type": "boolean", "default": False, "description": "also match inside text files"}}, fn)

    def _hands_fetch() -> ToolSpec:
        def fn(url: str) -> dict[str, Any]:
            import hands
            return hands.fetch(url)
        return ToolSpec(
            "hands.fetch", "Fetch a public http(s) page as plain text. Private and local addresses are refused.",
            {"url": {"type": "string", "required": True, "max_chars": 2000, "description": "http(s) URL"}}, fn)

    return {
        "hands.run": _hands_run,
        "hands.open": _hands_open,
        "hands.read": _hands_read,
        "hands.search": _hands_search,
        "hands.fetch": _hands_fetch,
        "shadow.status": _status,
        "providers.list": _providers,
        "models.list": _models,
        "models.download": _download,
        "tts.render": _render,
        "traces.get": _traces,
        "self_query": _self_query,
        "browser_query": _browser_query,
        "file_explorer_query": _file_explorer_query,
        "screen_query": _screen_query,
        "analyze_screen": _analyze_screen,
    }


def resolve_spec(name: str) -> ToolSpec | None:
    """Resolve a tool by name through the lazy builder registry (or None)."""
    factory = default_builders().get(name)
    return factory() if factory else None


def run_tool(name: str, arguments: dict[str, Any] | None = None, run_id: str = "") -> dict[str, Any]:
    """Validate + execute one tool IN-PROCESS and return the response body.

    Shared by the HTTP invoke route and the Nexus chat tool-loop so both get
    identical validation, activity traces and failure shapes. The body is
    {state, result|error, run_id, duration_ms}.
    """
    started = time.monotonic()
    tool = resolve_spec(name)
    if tool is None:
        body = _failure("tool_not_found", f"No tool named '{name}'. See GET /api/v1/tools.", False)
        body["run_id"], body["duration_ms"] = run_id or f"tool-{uuid.uuid4().hex[:12]}", 0
        return body
    coerced, err = _validate(tool, arguments or {})
    if err:
        body = _failure("invalid_arguments", err, False)
        body["run_id"] = run_id or f"tool-{uuid.uuid4().hex[:12]}"
        body["duration_ms"] = int((time.monotonic() - started) * 1000)
        activity.record("tool", "invoke_rejected", run_id=body["run_id"], status="rejected", tool=name, reason=err)
        return body
    run_id = run_id or f"tool-{uuid.uuid4().hex[:12]}"
    activity.begin(run_id, "tool", tool=name)
    try:
        result = tool.fn(**coerced)
        body: dict[str, Any] = {"state": "completed", "result": result}
    except ToolFailure as tf:
        body = _failure(tf.code, str(tf), tf.retryable)
    except Exception:
        body = _failure("internal_error", "execution failed", True)
    body["run_id"] = run_id
    body["duration_ms"] = int((time.monotonic() - started) * 1000)
    activity.end(run_id, "tool", status="completed" if body["state"] == "completed" else "failed", tool=name)
    return body
