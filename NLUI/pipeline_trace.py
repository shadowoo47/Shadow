"""Per-turn pipeline trace — one readable line per user turn.

Format (owner-specified, round 4):

    open_app (chrome) -> app_query general (tell me about mahatma gandhi) speaks: "Opening chrome."

- Steps are chained with `` -> ``; each step is ``tool_name (argument)``.
- The final step is always ``speaks: "<exact spoken text>"``.
- The line is emitted TWICE: into the admin activity log (the in-memory
  admin ring — the content-bearing sink, so the query text belongs there
  by design; the on-disk api.log sink was removed in round 5) and to the
  backend terminal, matching the plain-print console style of the
  human-written jarvis reference (Main.py:100-102,
  ``print(f"Decision : {Decision}")`` — one readable line per step).

Privacy: this line contains the user's query and Shadow's spoken reply, so
it goes ONLY to the admin log and stdout — never to the metadata-only
activity trace (shadow-trace.log).

Config (additive): config.json ``"pipeline_trace": true`` (default on);
env ``SHADOW_PIPELINE_TRACE=0`` silences it.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger("shadow.pipeline")

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.json"

# Round 5 (§10): the speaks payload on the CONSOLE/admin line is a PREVIEW,
# bounded so a 3000-character reply cannot flood the terminal (owner's run
# seq 428). The full text still lives in the chat response/admin chat row.
# config "pipeline_trace_speak_preview_chars" (default 300), env
# SHADOW_PIPELINE_SPEAK_PREVIEW_CHARS.
DEFAULT_SPEAK_PREVIEW_CHARS = 300


def speak_preview_chars() -> int:
    raw = os.environ.get("SHADOW_PIPELINE_SPEAK_PREVIEW_CHARS", "").strip()
    if raw:
        try:
            return max(20, min(int(raw), 2000))
        except ValueError:
            pass
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        val = int(data.get("pipeline_trace_speak_preview_chars",
                           DEFAULT_SPEAK_PREVIEW_CHARS))
        return max(20, min(val, 2000))
    except Exception:
        return DEFAULT_SPEAK_PREVIEW_CHARS


def enabled() -> bool:
    if os.environ.get("SHADOW_PIPELINE_TRACE", "").strip() in ("0", "false", "off"):
        return False
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return bool(data.get("pipeline_trace", True))
    except Exception:
        return True


def format_pipeline_line(steps: list[tuple[str, str]], spoken: str) -> str:
    """Assemble the exact line: ``tool (arg) -> tool (arg) speaks: "..."``.

    The speaks payload is a bounded preview (§10): the console/admin line
    shows at most speak_preview_chars() characters plus a marker; the full
    spoken text stays in the chat response and admin chat row.
    """
    parts = [f"{name} ({(arg or '').strip()})" for name, arg in steps if name]
    text = (spoken or "").replace('"', "'").strip()
    limit = speak_preview_chars()
    if len(text) > limit:
        # Cut on a sentence boundary when one fits the budget, else a space —
        # never mid-word/mid-number (same rule as the Wikipedia summary).
        head = text[:limit]
        cut_at = -1
        for mark in (". ", "! ", "? "):
            cut_at = head.rfind(mark)
            if cut_at > limit // 2:
                break
        if cut_at > limit // 2:
            head = head[: cut_at + 1]
        else:
            head = head.rsplit(" ", 1)[0]
        text = head.rstrip() + " ...[full reply in the log]"
    chain = " -> ".join(parts)
    return f'{chain} speaks: "{text}"' if chain else f'speaks: "{text}"'


def arg_str(args: object) -> str:
    """A compact human argument for one tool step (never a JSON dump)."""
    if args is None:
        return ""
    if isinstance(args, str):
        return args.strip()[:120]
    if isinstance(args, dict):
        for key in ("action", "url", "query", "name", "subject", "project", "path", "text"):
            val = args.get(key)
            if val:
                return str(val).strip()[:120]
        for val in args.values():
            if val:
                return str(val).strip()[:120]
        return ""
    return str(args).strip()[:120]


def emit(line: str) -> None:
    """Print + record one pipeline line. Never raises.

    When the config switch is off, the line is fully silenced (no print,
    no admin row).
    """
    if not line or not enabled():
        return
    try:
        print(line, flush=True)
        import admin_log

        admin_log.record("pipeline", "turn", status="info", line=line[:2000])
    except Exception:
        logger.debug("pipeline trace emit failed", exc_info=True)
