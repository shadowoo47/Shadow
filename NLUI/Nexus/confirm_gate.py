"""Per-conversation confirmation gate for high-risk tool calls.

JARVIS Prompt Pack, "What breaks": deleting and sending are
not refused — Shadow asks in one sentence and the EXACT call is held until
he says yes. Keyed per conversation, so one tab's "yes" can never approve
another tab's action.

State is keyed by ``conversation_id or session_id``. Only a hash of the
call plus the call itself (in memory, never logged) is held, for 5 minutes.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

TTL_S = 300.0

DECLINE_LINE = "Very good, sir. I've left it alone."

_AFFIRM = frozenset("""
yes yea yep yup yah aye sure ok okay okey please do go ahead create make
launch proceed confirm confirmed affirmative sir the a an it that this
then now on thanks thank you haan ho hunxa
""".split())

_DECLINE = frozenset("""
no nope nah nay never dont cancel stop nevermind negative
""".split())


def parse_consent(text: str) -> str | None:
    """Deterministic yes/no parser for the message AFTER the ask.

    Returns "yes", "no", or None (not a consent verdict). Conservative by
    design: ONLY short, unambiguous replies count — a plain "yes", "no",
    "sure, go ahead" — while anything carrying new content ("yes but name
    it foo", "yes and also what time is it") returns None so the request is
    answered by the brain instead of silently running.
    """
    tokens = [t.strip(".,!?;:\"'()") for t in (text or "").lower().replace("'", "").replace("’", "").split()]
    tokens = [t for t in tokens if t]
    if not tokens or len(tokens) > 6:
        return None
    if any(t in _DECLINE for t in tokens):
        return "no"
    if all(t in _AFFIRM for t in tokens):
        return "yes"
    return None

_HIGH_RISK_RUN = [
    (re.compile(r"(^|[\s;&|(])(rm|rmdir|del|erase|rd|shred|unlink)(\s|$)", re.I), "delete files"),
    (re.compile(r"Remove-Item|\brm\s+-", re.I), "delete files"),
    (re.compile(r"(?<![>&0-9])>(?!>|&)\s*[^\s&|]"), "overwrite a file"),
    (re.compile(r"\bgit\s+push\b", re.I), "push to the remote"),
    (re.compile(r"\b(npm|pnpm|yarn|cargo|twine|gem|poetry)\s+publish\b|\bdeploy\b", re.I), "publish"),
    (re.compile(r"\bcurl\b.*(-X\s*(POST|PUT|DELETE|PATCH)|--data|-d\s|-F\s|--upload-file|-T\s)", re.I), "send data out"),
    (re.compile(r"\b(scp|rsync|sftp|ftp)\b|\bsend(mail)?\b|\bupload\b", re.I), "send data out"),
    (re.compile(r"\b(purchase|checkout|buy)\b", re.I), "make a purchase"),
    (re.compile(r"(^|[\s;&|])(sudo|doas|runas)\s", re.I), "run with elevated rights"),
]
def classify(tool: str, args: dict[str, Any]) -> str | None:
    """A short phrase for what a high-risk call would do, else None.
    Reads, searches, public fetches and foreground commands never gate."""
    if tool == "hands.run":
        cmd = str(args.get("command", ""))
        for rx, what in _HIGH_RISK_RUN:
            if rx.search(cmd):
                return what
    return None


def call_hash(tool: str, args: dict[str, Any]) -> str:
    raw = json.dumps({"tool": tool, "args": args}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def ask_line(tool: str, args: dict[str, Any], what: str) -> str:
    """One sentence: what it would do, then the question."""
    target = str(args.get("command") or tool).strip()
    if len(target) > 80:
        target = target[:77] + "..."
    return f"That would {what}: {target}. Shall I go ahead, sir?"


def narrate(tool: str, body: dict[str, Any]) -> str:
    """Truthful spoken line for a held call that has now run."""
    if body.get("state") != "completed":
        msg = str((body.get("error") or {}).get("message", "it did not go through"))
        return f"That didn't go through, sir: {msg}"
    res = body.get("result") if isinstance(body.get("result"), dict) else {}
    if res.get("denied"):
        return f"I won't run that, sir: {res.get('reason', '')}."
    code = res.get("exit_code")
    if res.get("timed_out"):
        return "That ran out of time and I stopped it, sir."
    if code not in (None, 0):
        return f"That finished with exit code {code}, sir."
    return "That's finished, sir."


@dataclass
class Pending:
    tool: str
    args: dict[str, Any]
    digest: str
    created: float


class ConfirmGate:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[str, Pending] = {}
        self._approved: dict[str, set[str]] = {}

    def _gc(self) -> None:
        now = time.monotonic()
        for k in [k for k, p in self._pending.items() if now - p.created > TTL_S]:
            self._pending.pop(k, None)

    def hold(self, conv: str, tool: str, args: dict[str, Any]) -> Pending:
        with self._lock:
            self._gc()
            p = Pending(tool, dict(args), call_hash(tool, args), time.monotonic())
            self._pending[conv] = p
            return p

    def pending(self, conv: str) -> Pending | None:
        with self._lock:
            self._gc()
            return self._pending.get(conv)

    def resolve(self, conv: str, utterance: str) -> tuple[str, Pending | None]:
        """At turn start: ``("yes", call)``, ``("no", call)`` or ``("none", None)``.
        Anything that is neither yes nor no drops the held call."""
        with self._lock:
            self._gc()
            p = self._pending.get(conv)
            if p is None:
                return "none", None
            self._pending.pop(conv, None)
            verdict = parse_consent(utterance)
            if verdict == "yes":
                return "yes", p
            if verdict == "no":
                return "no", p
            return "none", None

    def approve(self, conv: str, tool: str, args: dict[str, Any]) -> None:
        """Arm exactly one execution of this call (after a "yes")."""
        with self._lock:
            self._approved.setdefault(conv, set()).add(call_hash(tool, args))

    def consume_approval(self, conv: str, tool: str, args: dict[str, Any]) -> bool:
        """True once for exactly the approved call."""
        d = call_hash(tool, args)
        with self._lock:
            s = self._approved.get(conv)
            if s and d in s:
                s.discard(d)
                return True
            return False

    def clear(self, conv: str) -> None:
        with self._lock:
            self._pending.pop(conv, None)
            self._approved.pop(conv, None)


GATE = ConfirmGate()
