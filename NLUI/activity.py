"""Structured activity records ("traces") for Shadow runs and sessions.

Every user-facing run (TTS render, Nexus chat, transcription, model
download, tool invocation)
records metadata here: run id, decision made, provider/tool selected,
start/finish timestamps, elapsed time, state transitions, fallback and
cancellation events, failures and their reason code.

Deliberately NOT recorded: request bodies, terminal contents, attachments,
audio bytes, credentials, raw model reasoning. Fields go through
``redact_mapping`` and only a fixed metadata vocabulary is used, so traces
can be exposed through the API without leaking user input.

Retention: an in-memory ring of 2000 records (oldest dropped) PLUS a
persistent JSONL file at ``<repo root>/shadow-trace.log`` by default
(rotated at 5 MB, one ``.1`` backup kept). ``SHADOW_TRACE_FILE`` overrides
the path; ``SHADOW_TRACE_FILE=off`` disables the file sink. The file is
NOT named ``API.log`` any more: Windows/NTFS is case-insensitive, so it
merged with admin_log.py's ``api.log`` into one file on the owner's
machine and every HTTP row appeared twice.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

from security import redact_mapping

log = logging.getLogger("shadow.activity")

MAX_RECORDS = 2000
MAX_FILE_BYTES = 5 * 1024 * 1024

# Persistent privacy-safe trace log, at the Shadow repo root by default.
# Named shadow-trace.log, NOT "API.log": Windows/NTFS is case-insensitive,
# so "API.log" and admin_log.py's "api.log" were ONE file on the owner's
# machine — every HTTP row appeared in both sinks. Two files must never be
# separated by letter case alone.
DEFAULT_TRACE_FILE = str(Path(__file__).resolve().parents[1] / "shadow-trace.log")

_lock = threading.Lock()
_ring: deque[dict[str, Any]] = deque(maxlen=MAX_RECORDS)
_starts: dict[str, float] = {}


def new_run(kind: str) -> str:
    return f"{kind}-{uuid.uuid4().hex[:12]}"


def record(kind: str, event: str, run_id: str | None = None, status: str = "info", **fields: Any) -> dict[str, Any]:
    """Append one redacted trace record and return it."""
    entry: dict[str, Any] = {
        "ts": round(time.time(), 3),
        "run_id": run_id or "",
        "kind": kind,
        "event": event,
        "status": status,
    }
    if fields:
        entry["fields"] = redact_mapping({k: v for k, v in fields.items() if v is not None})
    with _lock:
        _ring.append(entry)
        _maybe_persist(entry)
    log.info("trace %s %s %s %s", kind, event, status, run_id or "-")
    return entry


def begin(run_id: str, kind: str, **fields: Any) -> None:
    with _lock:
        _starts[run_id] = time.monotonic()
    record(kind, "start", run_id=run_id, status="running", **fields)


def end(run_id: str, kind: str, status: str = "completed", **fields: Any) -> None:
    with _lock:
        started = _starts.pop(run_id, None)
    elapsed_ms = int((time.monotonic() - started) * 1000) if started is not None else None
    record(kind, "end", run_id=run_id, status=status, elapsed_ms=elapsed_ms, **fields)


def query(kind: str | None = None, run_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit or 200), MAX_RECORDS))
    with _lock:
        items = list(_ring)
    if kind:
        items = [e for e in items if e.get("kind") == kind]
    if run_id:
        items = [e for e in items if e.get("run_id") == run_id]
    return list(reversed(items[-limit:]))


def http_record(method: str, path: str, status: int, elapsed_ms: int, client_class: str) -> None:
    """One HTTP request line in shadow-trace.log (no query strings, no bodies)."""
    record(
        "http",
        "request",
        status="ok" if status < 400 else "error",
        method=method,
        path=path,
        http_status=status,
        elapsed_ms=elapsed_ms,
        client=client_class,
    )


def ui_record(kind: str, run_id: str | None = None, **meta: Any) -> None:
    """A frontend interaction (click / open / attach / shift) — metadata only."""
    record("ui", kind, run_id=run_id, status="info", **meta)


def _maybe_persist(entry: dict[str, Any]) -> None:
    path = os.environ.get("SHADOW_TRACE_FILE", "").strip() or DEFAULT_TRACE_FILE
    if not path or path.lower() == "off":
        return
    try:
        p = path
        if os.path.exists(p) and os.path.getsize(p) > MAX_FILE_BYTES:
            backup = p + ".1"
            if os.path.exists(backup):
                os.unlink(backup)
            os.replace(p, backup)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as exc:  # observability must never break the app
        log.debug("trace persistence failed: %s", exc)
