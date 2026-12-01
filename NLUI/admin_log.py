"""Admin activity log — the DETAILED record of how Shadow is being used.

Distinct from ``NLUI/activity.py`` on purpose. That module is the
privacy-safe operational trace: metadata only, no request bodies, no user
text. This one is the admin/debug record the operator asked for, and it
keeps the CONTENT:

  - ``query``      what the user asked, verbatim
  - ``response``   Shadow's reply
  - ``thinking``   the model's reasoning, when the provider streams it
  - ``tools``      every tool invoked (name + arguments + outcome)
  - ``functions``  the underlying Python call behind each tool
  - HTTP calls, TTS renders, STT takes, errors and timings

Everything lands in the in-memory ring (served live to the admin
dashboard). Round 5 (owner-approved, 2026-10-06) REMOVED the on-disk JSONL
sink: no ``api.log`` is written anymore. The panel's EXPORT/COPY button is
the way to keep a session — **history does not survive a restart unless it
is exported**.

Privacy: this is a LOCAL, single-user assistant bound to loopback, and the
log is what makes a "why did it do that?" question answerable. Even so,
``security.redact_mapping`` runs over every record, so API keys, tokens and
anything key-shaped is masked before it is stored. Long fields are capped
so one huge reply cannot bloat the ring.

Retention: 2000 records in memory. ``SHADOW_ADMIN_LOG=off`` is a kill
switch: nothing is recorded at all (no ring, no stats). The metadata-only
operational trace (``shadow-trace.log``, activity.py) is a SEPARATE sink
and still exists.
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

log = logging.getLogger("shadow.admin")

MAX_RECORDS = 2000

# How much of any one text field we keep. Enough to read a reply, small
# enough that a 50 KB paste cannot swamp the log.
MAX_TEXT = 4000

_lock = threading.Lock()
_ring: deque[dict[str, Any]] = deque(maxlen=MAX_RECORDS)

# Monotonic sequence number stamped on every record.
#
# This is the record's IDENTITY. The admin dashboard keeps a row expanded
# by remembering that id; without a stable one it fell back to the array
# index, and because new entries are prepended (newest first) every live
# refresh shifted every index by one — so an expanded row silently
# collapsed a few seconds after being opened. Timestamps are not unique
# enough to key on (several records land in the same millisecond), so the
# counter is the id.
_seq = 0

# Live counters, so /api/admin/stats never has to rescan the ring.
_stats = {
    "total": 0,
    "errors": 0,
    "chat": 0,
    "tool_calls": 0,
    "http": 0,
    "started_at": time.time(),
}
_by_kind: dict[str, int] = {}
_by_path: dict[str, int] = {}
_by_tool: dict[str, int] = {}
_by_function: dict[str, int] = {}


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _trim(value: Any) -> Any:
    """Cap long strings; leave structure alone."""
    if isinstance(value, str):
        return value[:MAX_TEXT] + ("…" if len(value) > MAX_TEXT else "")
    if isinstance(value, (list, tuple)):
        return [_trim(v) for v in value[:200]]
    if isinstance(value, dict):
        return {k: _trim(v) for k, v in list(value.items())[:200]}
    return value


def record(
    kind: str,
    event: str,
    run_id: str | None = None,
    status: str = "info",
    **fields: Any,
) -> dict[str, Any]:
    """Append one detailed admin record and return it.

    Never raises: observability must not be able to break a request.

    Round 5: ``SHADOW_ADMIN_LOG=off`` is a FULL kill switch (nothing is
    recorded — no ring, no stats). The on-disk JSONL sink is gone.
    """
    if os.environ.get("SHADOW_ADMIN_LOG", "").strip().lower() == "off":
        return {}
    entry: dict[str, Any] = {
        "ts": round(time.time(), 3),
        "run_id": run_id or "",
        "kind": kind,
        "event": event,
        "status": status,
    }
    if fields:
        try:
            entry["fields"] = redact_mapping(
                {k: _trim(v) for k, v in fields.items() if v is not None}
            )
        except Exception:  # redaction itself must never be fatal
            entry["fields"] = {k: str(v)[:MAX_TEXT] for k, v in fields.items() if v is not None}

    with _lock:
        global _seq
        _seq += 1
        entry["seq"] = _seq
        _ring.append(entry)
        _bump(kind, status, fields)
    return entry


def _bump(kind: str, status: str, fields: dict[str, Any]) -> None:
    _stats["total"] += 1
    if status in ("error", "failed", "rejected", "cancelled"):
        _stats["errors"] += 1
    if kind == "chat":
        _stats["chat"] += 1
    elif kind == "tool":
        _stats["tool_calls"] += 1
    elif kind == "http":
        _stats["http"] += 1
    _by_kind[kind] = _by_kind.get(kind, 0) + 1

    path = fields.get("path")
    if path:
        _by_path[str(path)] = _by_path.get(str(path), 0) + 1
    tool = fields.get("tool")
    if tool:
        _by_tool[str(tool)] = _by_tool.get(str(tool), 0) + 1
    fn = fields.get("function")
    if fn:
        _by_function[str(fn)] = _by_function.get(str(fn), 0) + 1


def query(
    kind: str | None = None,
    limit: int = 200,
    search: str = "",
    status: str = "",
) -> list[dict[str, Any]]:
    """Newest first. ``search`` matches any text field, case-insensitive."""
    limit = max(1, min(int(limit or 200), MAX_RECORDS))
    needle = (search or "").strip().lower()
    with _lock:
        items = list(_ring)
    if kind:
        items = [e for e in items if e.get("kind") == kind]
    if status:
        items = [e for e in items if e.get("status") == status]
    if needle:
        items = [e for e in items if _matches(e, needle)]
    return list(reversed(items[-limit:]))


def _matches(entry: dict[str, Any], needle: str) -> bool:
    if needle in str(entry.get("kind", "")).lower():
        return True
    if needle in str(entry.get("event", "")).lower():
        return True
    if needle in str(entry.get("run_id", "")).lower():
        return True
    return any(needle in str(v).lower() for v in (entry.get("fields") or {}).values())


def stats() -> dict[str, Any]:
    """Aggregate counts for the dashboard header."""
    with _lock:
        return {
            "total": _stats["total"],
            "errors": _stats["errors"],
            "chat": _stats["chat"],
            "tool_calls": _stats["tool_calls"],
            "http": _stats["http"],
            "uptime_s": round(time.time() - _stats["started_at"], 1),
            "by_kind": dict(sorted(_by_kind.items(), key=lambda kv: -kv[1])),
            "by_path": dict(sorted(_by_path.items(), key=lambda kv: -kv[1])[:25]),
            "by_tool": dict(sorted(_by_tool.items(), key=lambda kv: -kv[1])),
            "by_function": dict(sorted(_by_function.items(), key=lambda kv: -kv[1])),
            "ring_size": len(_ring),
        }


def file_sink_active() -> bool:
    """False, always — the on-disk sink was removed in round 5 (§11)."""
    return False


def clear() -> None:
    """Drop the in-memory ring and counters."""
    with _lock:
        _ring.clear()
        _by_kind.clear()
        _by_path.clear()
        _by_tool.clear()
        _by_function.clear()
        for k in ("total", "errors", "chat", "tool_calls", "http"):
            _stats[k] = 0
        _stats["started_at"] = time.time()


# ---------------------------------------------------------------------------
# Typed helpers — one per thing the operator wants to see.
# ---------------------------------------------------------------------------

def http(method: str, path: str, status_code: int, elapsed_ms: int, client: str) -> None:
    record(
        "http", "request",
        status="ok" if status_code < 400 else "error",
        method=method, path=path, http_status=status_code,
        elapsed_ms=elapsed_ms, client=client,
    )


def chat_start(run_id: str, *, provider: str, model: str, mode: str,
               query: str, messages: int, thinking_effort: str = "") -> None:
    record(
        "chat", "start", run_id=run_id, status="running",
        provider=provider, model=model, mode=mode,
        query=query, messages=messages, thinking_effort=thinking_effort,
    )


def chat_end(run_id: str, *, response: str, thinking: str = "",
             tools: list[dict[str, Any]] | None = None,
             functions: list[str] | None = None,
             elapsed_ms: int = 0, status: str = "completed",
             error: str = "") -> None:
    record(
        "chat", "end", run_id=run_id, status=status,
        response=response, thinking=thinking,
        tools=tools or [], functions=functions or [],
        elapsed_ms=elapsed_ms, error=error,
    )


def tool_call(run_id: str, *, tool: str, function: str = "",
              args: dict[str, Any] | None = None, result: Any = None,
              status: str = "completed", elapsed_ms: int = 0,
              error: str = "") -> None:
    record(
        "tool", "invoke", run_id=run_id, status=status,
        tool=tool, function=function, args=args or {},
        result=result, elapsed_ms=elapsed_ms, error=error,
    )


def tts(run_id: str, *, provider: str, voice: str, text: str,
        status: str = "completed", cached: bool = False, render: str = "",
        duration_ms: int = 0, elapsed_ms: int = 0, error: str = "") -> None:
    """A speech render — including the TEXT being spoken, which is the
    thing you actually want when a reply came out garbled."""
    record(
        "tts", "render", run_id=run_id, status=status,
        provider=provider, voice=voice, text=text,
        cached=cached, render=render, duration_ms=duration_ms,
        elapsed_ms=elapsed_ms, error=error,
    )


def stt(run_id: str, *, provider: str = "", model: str = "",
        transcript: str = "", status: str = "completed",
        elapsed_ms: int = 0, error: str = "") -> None:
    """A transcription — what the mic actually heard."""
    record(
        "stt", "transcribe", run_id=run_id, status=status,
        provider=provider, model=model, transcript=transcript,
        elapsed_ms=elapsed_ms, error=error,
    )


def quick_command(*, kind: str, subject: str = "", url: str = "",
                  parse_url: str = "", multi: int = 1, matched: str = "",
                  status: str = "completed") -> None:
    """A fast-path command (play/open/search) that skipped the LLM.

    ``url`` is the URL that was ACTUALLY opened (post-resolution — the
    round-4 F5 fix); ``parse_url`` keeps what the matcher first resolved,
    for debugging. Both additive.
    """
    fields: dict[str, Any] = {
        "subject": subject, "url": url, "multi": multi, "matched": matched,
    }
    if parse_url:
        fields["parse_url"] = parse_url
    record("quick_command", kind, status=status, **fields)


def ui_event(*, event: str, view: str = "", meta: dict[str, Any] | None = None) -> None:
    """A frontend interaction beacon with its metadata."""
    record("ui", event, status="info", view=view, **(meta or {}))


def download(*, provider: str, model: str, background: bool = True,
             status: str = "started") -> None:
    record("download", "start", status=status,
           provider=provider, model=model, background=background)


def frontend_error(*, view: str, message: str, component: str = "",
                   stack: str = "") -> None:
    record(
        "render-error", "crash", status="error",
        view=view, message=message, component=component, stack=stack,
    )
