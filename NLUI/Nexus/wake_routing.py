"""Wake-prefix routing, text level ("Hey Shadow, ..." / "SHADOW: ...").

Owner requirement (prompt.md §5). When a message starts with the wake
prefix, Shadow itself decides: quick commands and Tier 0 are skipped, Cohere
is forced and its reading is handed to the brain as trusted ROUTING ADVICE,
and no routed tool ever runs on the classifier's word. Without the prefix
nothing changes.

Traces carry a hash of the cleaned query only — never prompt text.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable

WAKE_RE = re.compile(r"^\s*(hey\s+)?shadow\b[\s,.:;!?-]*", re.IGNORECASE)


def strip_wake(text: str) -> str | None:
    """The text without the wake prefix, or None when there is no prefix."""
    m = WAKE_RE.match(text or "")
    if not m:
        return None
    return (text or "")[m.end():].strip()


def query_hash(cleaned: str) -> str:
    return hashlib.sha256((cleaned or "").encode("utf-8")).hexdigest()[:16]


def advice_block(cleaned: str, intents: Iterable[Any], status: str) -> dict[str, Any]:
    """Trusted ROUTING ADVICE context block (label/content/untrusted)."""
    lines = [f"query: {cleaned}", f"classifier: {status}"]
    rows = list(intents or [])
    if rows:
        for i in rows:
            lines.append(f"intent: {getattr(i, 'kind', '?')} | subject: {getattr(i, 'subject', '')} "
                         f"| confidence: {float(getattr(i, 'confidence', 0.0)):.2f}")
    else:
        lines.append("intent: none")
    lines.append("This is advice. You make the final choice of tool or plain answer.")
    return {"label": "ROUTING ADVICE", "content": "\n".join(lines), "untrusted": False}
