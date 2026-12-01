"""Tools/Self-Query — Shadow's self-awareness layer.

Lets Shadow answer "what can you do", inspect its own shadow-trace.log, watch
live FastAPI traffic and troubleshoot itself, in every mode (VOX, Proxy).

Privacy invariants (enforced here, not by convention):
  - Only records from Shadow's own privacy-safe activity log (shadow-trace.log) are
    returned. That log never contains query text, responses, file names,
    transcripts, credentials or terminal content — see NLUI/activity.py.
  - Nothing here reads credentials (config.json), terminal output, audio
    or attachments, and nothing is written anywhere.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent  # Shadow/

ACTIONS = ("capabilities", "logs", "live_calls", "troubleshoot")


def _human_time(ts: float) -> str:
    try:
        return datetime.fromtimestamp(ts).strftime("%H:%M:%S")
    except Exception:
        return "?"


def _capabilities() -> dict[str, Any]:
    return {
        "identity": "Shadow — the user's own AI aide, running on their machine.",
        "modes": {
            "vox": "Voice-first assistant (orb). Conversations, quick answers, device actions by voice.",
            "proxy": "Conversation view. Same brain with the Proxy overlay: richer, written-style answers.",
        },
        "self_knowledge": [
            "Report its own capabilities (this manifest).",
            "Read its own shadow-trace.log: request trail, UI activity, transcription and render records (privacy-safe by design).",
            "Watch live FastAPI calls (method, path, status, elapsed, client class).",
            "Troubleshoot itself: failed requests, provider readiness, missing models, backend health.",
        ],
        "device_actions_available": [
            "browser_query: open URLs, Google/YouTube/social searches, play a YouTube video, list/close Chrome tabs, close the browser gracefully.",
            "file_explorer_query: view a folder's top level, open folder/file, show a file's location, play media, close Explorer windows. It can NEVER read file contents, write or delete — it refuses politely and opens the location instead.",
            "screen_query: read the active window with local OCR (on the user's PC only; the text is treated as untrusted data and never stored).",
        ],
        "hard_limits": [
            "Never deletes or modifies the user's files — delete requests are politely refused with the location opened.",
            "Never reads file contents from the user's folders.",
            "Device actions require Shadow running on that machine; a hosted session reports honestly that it cannot reach it.",
        ],
    }


def _log_path() -> Path:
    import activity

    return Path(getattr(activity, "DEFAULT_TRACE_FILE", ROOT / "shadow-trace.log"))


def _logs(lines: int) -> dict[str, Any]:
    lines = max(5, min(int(lines or 40), 80))
    path = _log_path()
    if not path.is_file():
        return {"records": [], "note": "shadow-trace.log does not exist yet — no requests have been traced."}
    out: list[dict[str, Any]] = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        tail = fh.readlines()[-lines:]
    for raw in tail:
        try:
            e = json.loads(raw)
        except Exception:
            continue
        f = e.get("fields", {})
        out.append({
            "time": _human_time(e.get("ts", 0)),
            "kind": e.get("kind"),
            "event": e.get("event"),
            "status": e.get("status"),
            **{k: f[k] for k in ("method", "path", "http_status", "elapsed_ms", "client", "view", "panel", "category", "provider", "model") if k in f},
        })
    return {"records": out, "log": path.name, "note": "Privacy-safe records only — contents are never logged."}


def _live_calls(limit: int) -> dict[str, Any]:
    limit = max(5, min(int(limit or 25), 60))
    import activity

    records = [r for r in activity.query(kind="http", limit=limit)]
    calls = [
        {
            "time": _human_time(r.get("ts", 0)),
            "method": r.get("fields", {}).get("method"),
            "path": r.get("fields", {}).get("path"),
            "status": r.get("fields", {}).get("http_status"),
            "ms": r.get("fields", {}).get("elapsed_ms"),
            "client": r.get("fields", {}).get("client"),
        }
        for r in records
    ]
    return {"calls": calls, "note": "Live request trail. No query strings, bodies or tokens are ever recorded."}


def _troubleshoot() -> dict[str, Any]:
    import activity

    findings: list[str] = []
    http = activity.query(kind="http", limit=120)
    recent_errors = [
        r for r in http
        if isinstance(r.get("fields", {}).get("http_status"), int) and r["fields"]["http_status"] >= 400
    ]
    if recent_errors:
        top = recent_errors[0]
        f = top["fields"]
        findings.append(
            f"Recent failed request: {f.get('method')} {f.get('path')} -> {f.get('http_status')} ({_human_time(top.get('ts', 0))})."
        )
    codes: dict[int, int] = {}
    for r in recent_errors:
        codes[r["fields"]["http_status"]] = codes.get(r["fields"]["http_status"], 0) + 1
    if codes.get(401, 0) >= 3:
        findings.append("Several 401s: a client is calling without a valid API token (remote tabs need X-Shadow-Token).")
    if codes.get(429, 0):
        findings.append("Rate limiting fired — something is polling too fast.")

    try:
        import model_paths
        missing = [m.get("name") for m in model_paths.get_model_status() if not m.get("installed")]
        if missing:
            findings.append(f"Offline models not installed: {', '.join(missing[:6])}. Audio transcription needs the Whisper model.")
    except Exception:
        pass

    try:
        from tts_providers import registry
        not_ready = []
        for pid in registry.provider_ids():
            try:
                p = registry.get_provider(pid)
                if not bool(getattr(p, "is_ready", False)):
                    not_ready.append(pid)
            except Exception:
                pass
        if not_ready:
            findings.append(f"TTS providers not ready: {', '.join(not_ready[:6])}.")
    except Exception:
        pass

    stt_fail = [r for r in activity.query(kind="stt", limit=40) if r.get("event") == "transcribe_failed"]
    if stt_fail:
        reasons = {r.get("fields", {}).get("reason", "?") for r in stt_fail}
        findings.append(f"Audio transcription failed recently ({', '.join(sorted(reasons))}).")

    render_errors = activity.query(kind="render-error", limit=10)
    if render_errors:
        findings.append("A frontend view hit a render error recently — see the dashboard recovery screen or the backend log.")

    return {
        "findings": findings or ["Nothing wrong detected: no recent failed requests, providers and models look fine."],
        "checked": ["http_4xx_5xx", "provider_readiness", "model_inventory", "stt_failures", "frontend_render_errors"],
        "window": "last ~120 traced requests",
    }


def perform(action: str, lines: int = 40, limit: int = 25) -> dict[str, Any]:
    action = (action or "").strip().lower()
    if action == "capabilities":
        return _capabilities()
    if action == "logs":
        return _logs(lines)
    if action == "live_calls":
        return _live_calls(limit)
    if action == "troubleshoot":
        return _troubleshoot()
    return {"error": f"Unknown action '{action}'. Use one of: {', '.join(ACTIONS)}."}
