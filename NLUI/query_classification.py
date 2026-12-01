"""Query classification and tool routing for Shadow.

This is Shadow's *first layer*: before the brain writes a single word of
prose, this module decides **what kind of thing the user asked for** and
**which tool should service it**.

Design notes (ported from the JARVIS reference project, then hardened)
---------------------------------------------------------------------
The reference project classified *every* query with an LLM call. That costs
300-600 ms plus a round trip on each keystroke-grade interaction, and it
means "open chrome" waits on the network for an answer that was never in
doubt.

Shadow instead uses **two tiers**, cheapest first:

  Tier 0 — deterministic regex. Zero network calls, sub-millisecond.
           Handles the overwhelming majority of real commands
           ("open spotify", "play shape of you", "close notepad",
           "search for cats", "read my screen", "what's the time").

  Tier 1 — Cohere classification. Only reached when Tier 0 is unsure.
           Small model, hard token ceiling, strict timeout. This is where
           the interesting routing decisions happen: ambiguous phrasing,
           multi-part commands ("open chrome and tell me about gandhi"),
           and "does this need live data?".

The single most important latency trick borrowed from the reference is
that **the caller is told what is happening before the work starts** —
``opening_line()`` returns a spoken line immediately, so Shadow says
"Opening Spotify" while the app is still launching. Perceived latency is
dominated by *silence*, not by total work time.

Nothing here changes Shadow's file structure or UI. It is a pure
classifier: ``route(query)`` in, ``RoutePlan`` out.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import sys
from dataclasses import dataclass, field
from typing import Any, Iterable

logger = logging.getLogger("shadow.query_classification")

# --------------------------------------------------------------------------
# Intents
# --------------------------------------------------------------------------

#: Every intent the router can emit. ``general`` and ``realtime`` are
#: answered by the LLM brain (realtime additionally gets web grounding);
#: every other intent maps to a concrete tool in ``Tools/``.
INTENTS: tuple[str, ...] = (
    "general",          # knowledge question -> LLM, no live data
    "realtime",         # needs up-to-date information -> web + LLM
    "open_app",         # Tools/App-Query        launch()
    "close_app",        # Tools/App-Query        close_graceful()
    "play",             # Tools/Browser-Query    play video/audio
    "web_search",       # Tools/Browser-Query    google search
    "youtube_search",   # Tools/Browser-Query    youtube search
    "file",             # Tools/File-Explorer-Query perform()
    "screen",           # Tools/OCR              read_active_window()
    "system",           # volume / media keys
    "self",             # Tools/Self-Query       perform()
    "reminder",         # scheduled reminder
    "content",          # write a document/application
    "exit",             # end conversation
)

#: Intents that must be serviced by a tool rather than by prose.
TOOL_INTENTS: frozenset[str] = frozenset(INTENTS) - {"general", "realtime"}

#: Which tool services which intent.
INTENT_TOOL: dict[str, str] = {
    "open_app": "app_query",
    "close_app": "app_query",
    "play": "browser_query",
    "web_search": "browser_query",
    "youtube_search": "browser_query",
    "file": "file_explorer_query",
    "screen": "ocr",
    "system": "system",
    "self": "self_query",
    "reminder": "reminder",
    "content": "content",
}


@dataclass
class Intent:
    """One classified unit of intent. A query may produce several."""

    kind: str
    subject: str = ""
    tool: str = ""
    #: "regex" (Tier 0, free) or "cohere" (Tier 1, one small API call).
    source: str = "regex"
    confidence: float = 1.0

    def __post_init__(self) -> None:
        if self.kind not in INTENTS:
            self.kind = "general"
        if not self.tool:
            self.tool = INTENT_TOOL.get(self.kind, "")

    @property
    def needs_tool(self) -> bool:
        return self.kind in TOOL_INTENTS

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "subject": self.subject,
            "tool": self.tool,
            "source": self.source,
            "confidence": round(self.confidence, 3),
        }


@dataclass
class RoutePlan:
    """The router's verdict for one user query."""

    query: str
    intents: list[Intent] = field(default_factory=list)
    #: Seconds spent classifying. Useful for the admin log.
    elapsed_ms: float = 0.0
    #: "regex" when Tier 0 answered it, "cohere" when Tier 1 was needed.
    source: str = "regex"
    # JARVIS trick: a line Shadow can say *immediately*, before any tool
    # runs. Turning silence into acknowledgement is the whole game.
    opening_line: str = ""

    @property
    def needs_live_data(self) -> bool:
        return any(i.kind == "realtime" for i in self.intents)

    @property
    def tool_intents(self) -> list[Intent]:
        return [i for i in self.intents if i.needs_tool]

    @property
    def answer_intents(self) -> list[Intent]:
        return [i for i in self.intents if not i.needs_tool]

    def as_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "source": self.source,
            "elapsed_ms": round(self.elapsed_ms, 1),
            "opening_line": self.opening_line,
            "intents": [i.as_dict() for i in self.intents],
        }


# --------------------------------------------------------------------------
# Tier 0 — deterministic regex pass
# --------------------------------------------------------------------------

_RE_TIME = re.compile(r"\b(what'?s? (the )?time|what time is it|current time|tell me the time)\b", re.I)
_RE_DATE = re.compile(r"\b(what'?s? (the )?date|today'?s? date|what day is it|what'?s? today)\b", re.I)
_RE_WEATHER = re.compile(r"\b(weather|forecast|raining|temperature (outside|today))\b", re.I)

_RE_OPEN = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?(?:can you\s+|could you\s+|would you\s+)?"
    r"(open|launch|start|run|fire up)\s+(?P<subj>.+?)\s*$",
    re.I,
)
_RE_CLOSE = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?(?:can you\s+|could you\s+|would you\s+)?"
    r"(close|quit|exit out of|shut down|kill|terminate)\s+(?P<subj>.+?)\s*$",
    re.I,
)
_RE_PLAY = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?"
    r"(play|put on|stream)\s+(?P<subj>.+?)\s*$",
    re.I,
)
_RE_YT_SEARCH = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?"
    r"(youtube search|search youtube|search on youtube|look up on youtube)\s+(?:for\s+)?(?P<subj>.+?)\s*$",
    re.I,
)
_RE_WEB_SEARCH = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?"
    r"(google search|search google|search|look up|google|who is|what is|how to)\s+(?:for\s+)?(?P<subj>.+?)\s*$",
    re.I,
)
_RE_SCREEN = re.compile(
    r"\b(analyze|analyse|read|describe|what'?s? on)\s+(my\s+)?(screen|display|monitor)\b",
    re.I,
)
_RE_SELF = re.compile(
    r"\b(what can you do|your capabilities|show (my )?(logs|projects)|"
    r"live calls|troubleshoot|self (query|diagnos))\w*\b",
    re.I,
)
_RE_FILE = re.compile(
    r"^\s*(?:please\s+)?(?:open|show|reveal)\s+(?:the\s+)?(folder|directory|file)\s+(?P<subj>.+?)\s*$",
    re.I,
)
_RE_EXIT = re.compile(r"^\s*(bye|goodbye|see you|that'?s all|exit|stop|quit)\s*[.!]?\s*$", re.I)
_RE_SYSTEM = re.compile(
    r"\b(volume up|volume down|turn (the )?volume (up|down)|mute|unmute|"
    r"increase volume|decrease volume)\b",
    re.I,
)

# Words that make a "search ..." reading far more likely than an "open" one.
_SEARCH_HINTS = ("who is", "what is", "how to", "how do", "why", "when", "where", "news", "latest", "price of")

_TAIL_FILLER = re.compile(r"\s*(please|for me|thanks|thank you|now|kindly)\s*$", re.I)
_HEAD_FILLER = re.compile(r"^\s*(hey|ok|okay|so|well|now)\s+", re.I)

# Multi-part commands: "open chrome and tell me about gandhi",
# "close notepad, open spotify", "play x then close y".
_SPLIT_RE = re.compile(r"\s*(?:,|;)\s*|\s+and\s+|\s+then\s+|\s+also\s+|\s+after\s+that\s+", re.I)

# Leading imperative verbs, longest-first so "fire up" beats "up".
_VERBS: tuple[str, ...] = (
    "open", "launch", "start", "run", "fire up", "close", "quit", "kill",
    "terminate", "play", "put on", "stream", "search", "google", "look up",
    "youtube search", "search youtube", "google search", "show", "reveal",
)

# Roles whose holder changes over time: "who is the X" needs live data.
_CURRENT_HOLDER_RE = re.compile(
    r"\b(prime minister|president|chancellor|ceo|cto|cfo|chief executive|"
    r"king|queen|pope|mayor|governor|captain|coach|manager of|"
    r"current (?:prime minister|president|ceo|holder|chair|leader))\b",
    re.I,
)

# Words that signal the answer changes with time.
_RECENCY_HINTS = (
    "news", "latest", "current", "currently", "today", "right now", "at the moment",
    "price", "stock", "score", "weather", "forecast", "update", "released",
    "who won", "winner", "nowadays", "these days", "this week", "this year",
    "2025", "2026",
)


def _clean(subject: str) -> str:
    """Trim politeness and wrappers so the tool gets a bare target."""
    s = (subject or "").strip()
    s = _HEAD_FILLER.sub("", s)
    s = _TAIL_FILLER.sub("", s)
    s = s.strip(" .!?\"'")
    s = re.sub(r"\s+", " ", s)
    return s


def _classify_one(fragment: str) -> Intent | None:
    """Classify a SINGLE imperative fragment. No splitting happens here."""

    q = (fragment or "").strip()
    if not q:
        return None
    ql = q.lower()

    # ---- things that are always about the assistant's own state ----------
    if _RE_SCREEN.search(ql):
        return Intent("screen", q, source="regex", confidence=0.95)
    if _RE_SELF.search(ql):
        return Intent("self", q, source="regex", confidence=0.9)
    if _RE_SYSTEM.search(ql):
        return Intent("system", q, source="regex", confidence=0.9)

    # ---- file/folder BEFORE open: "open the folder downloads" is a file
    #      request, not an app named "the folder downloads".
    m = _RE_FILE.match(ql)
    if m:
        return Intent("file", _clean(m.group("subj")), source="regex", confidence=0.85)

    m = _RE_OPEN.match(ql)
    if m:
        return Intent("open_app", _clean(m.group("subj")), source="regex", confidence=0.93)

    m = _RE_CLOSE.match(ql)
    if m:
        return Intent("close_app", _clean(m.group("subj")), source="regex", confidence=0.93)

    m = _RE_PLAY.match(ql)
    if m:
        return Intent("play", _clean(m.group("subj")), source="regex", confidence=0.95)

    m = _RE_YT_SEARCH.match(ql)
    if m:
        return Intent("youtube_search", _clean(m.group("subj")), source="regex", confidence=0.93)

    # ---- knowledge vs live data ------------------------------------------
    # A question about a *current office holder* can never be answered from
    # model knowledge, however confidently the model would try.
    if _CURRENT_HOLDER_RE.search(ql):
        return Intent("realtime", q, source="regex", confidence=0.9)

    m = _RE_WEB_SEARCH.match(ql)
    if m:
        subj = _clean(m.group("subj"))
        if not subj:
            return None
        if any(h in ql for h in _RECENCY_HINTS):
            return Intent("realtime", q, source="regex", confidence=0.85)
        if ql.startswith(("who is", "what is", "how to", "how do", "why", "when")):
            return Intent("general", q, source="regex", confidence=0.8)
        return Intent("web_search", subj, source="regex", confidence=0.8)

    # Bare "who is X" / "what is X" without a search verb.
    if re.match(r"^(who|what|why|when|where|how)\b", ql):
        if _CURRENT_HOLDER_RE.search(ql) or any(h in ql for h in _RECENCY_HINTS):
            return Intent("realtime", q, source="regex", confidence=0.8)
        return Intent("general", q, source="regex", confidence=0.75)

    return None


def _leading_verb(fragment: str) -> str | None:
    ql = (fragment or "").strip().lower()
    for v in _VERBS:
        if ql.startswith(v + " "):
            return v
    return None


def _split_multi(query: str) -> list[str]:
    """Split "open chrome and firefox" into fragments, carrying the verb.

    "open chrome and firefox" would naively split into ["open chrome",
    "firefox"], and "firefox" alone has no verb. We remember the previous
    fragment's verb and lend it forward, which is exactly how the reference
    project handled its multi-app example.
    """

    raw = [p.strip() for p in _SPLIT_RE.split(query) if p and p.strip()]
    if len(raw) <= 1:
        return raw

    out: list[str] = []
    carried: str | None = None
    for part in raw:
        verb = _leading_verb(part)
        if verb:
            carried = verb
            out.append(part)
        elif carried and not re.match(
            # Only lend the verb forward to a bare noun phrase. Anything
            # starting with its own verb (or a question word) is a new clause
            # and must keep its own wording for the next tier to read.
            r"^(who|what|why|when|where|how|the|a|an|it|that|this|tell|explain|"
            r"write|remind|give|make|send|call|check|find|read|describe|summar)\w*\b",
            part.strip().lower(),
        ):
            out.append(f"{carried} {part}")
        else:
            # A genuinely new clause ("... and tell me about gandhi") —
            # keep it verbatim so the next tier can read it.
            out.append(part)
            carried = None
    return out or raw


def _tier0(query: str) -> list[Intent] | None:
    """Deterministic classification. Returns None when it is not confident.

    Returning None (rather than guessing ``general``) is what lets Tier 1
    handle genuinely ambiguous input instead of Shadow mis-filing it.
    """

    q = (query or "").strip()
    if not q:
        return None
    ql = q.lower()

    # Whole-utterance cases that must never be split or re-read.
    if _RE_EXIT.match(ql):
        return [Intent("exit", "", source="regex")]
    if _RE_TIME.search(ql):
        return [Intent("general", q, source="regex", confidence=0.95)]
    if _RE_DATE.search(ql):
        return [Intent("general", q, source="regex", confidence=0.95)]
    if _RE_WEATHER.search(ql):
        return [Intent("realtime", q, source="regex", confidence=0.9)]

    fragments = _split_multi(q)

    if len(fragments) > 1:
        intents: list[Intent] = []
        for frag in fragments:
            got = _classify_one(frag)
            if got:
                intents.append(got)
        # Only trust the split if it explained everything. Otherwise let
        # Tier 1 read the whole sentence rather than guessing at half of it.
        if intents and len(intents) == len(fragments):
            return _dedupe(intents)
        return None

    got = _classify_one(q)
    return [got] if got else None


def _dedupe(intents: Iterable[Intent]) -> list[Intent]:
    """Drop exact duplicates while preserving order."""

    seen: set[tuple[str, str]] = set()
    out: list[Intent] = []
    for i in intents:
        key = (i.kind, i.subject.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(i)
    return out


# --------------------------------------------------------------------------
# Tier 1 — Cohere classification
# --------------------------------------------------------------------------

CLASSIFIER_MODEL = os.environ.get("SHADOW_CLASSIFIER_MODEL", "command-a-03-2025")
CLASSIFIER_TIMEOUT_S = float(os.environ.get("SHADOW_CLASSIFIER_TIMEOUT", "6"))
CLASSIFIER_MAX_TOKENS = int(os.environ.get("SHADOW_CLASSIFIER_TOKENS", "120"))

_PREAMBLE = """You are a routing classifier for a desktop AI assistant called Shadow.
Your ONLY job is to label what the user asked for. You never answer the question.

Reply with one or more comma-separated tags. Each tag is `<intent> <subject>`.
Available intents:
  general <question>       - answerable from model knowledge, NO live data needed
  realtime <question>      - needs up-to-date information (news, prices, current holders of an office, today's scores)
  open_app <name>          - launch an application
  close_app <name>         - quit an application
  play <song or video>     - play media
  web_search <topic>       - search the web
  youtube_search <topic>   - search YouTube
  file <folder or file>    - open a folder or file in the file manager
  screen <question>        - read/describe what is on the user's screen
  system <task>            - volume up / volume down / mute / unmute
  self <question>          - questions about Shadow itself: capabilities, logs, projects, status
  content <topic>          - write a document, letter, or application
  reminder <when and what> - set a reminder
  exit                     - the user is ending the conversation

Rules:
- If the user asks several things at once, emit several tags separated by commas.
  Example: "open chrome and tell me about gandhi" -> `open_app chrome, general tell me about gandhi`
- Questions about a CURRENT office-holder, price, score, release, or news are `realtime`, not `general`.
- Time, date, and "what is X" definitions are `general`.
- If you cannot decide, use `general <the user's question>`.
- Output NOTHING except the tags. No explanation, no punctuation beyond commas.
"""

_EXAMPLES: list[dict[str, str]] = [
    {"role": "User", "message": "how are you?"},
    {"role": "Chatbot", "message": "general how are you?"},
    {"role": "User", "message": "open chrome and firefox"},
    {"role": "Chatbot", "message": "open_app chrome, open_app firefox"},
    {"role": "User", "message": "who is the prime minister of india"},
    {"role": "Chatbot", "message": "realtime who is the prime minister of india"},
    {"role": "User", "message": "what is python programming language"},
    {"role": "Chatbot", "message": "general what is python programming language"},
    {"role": "User", "message": "play shape of you and close spotify"},
    {"role": "Chatbot", "message": "play shape of you, close_app spotify"},
    {"role": "User", "message": "what's on my screen"},
    {"role": "Chatbot", "message": "screen what's on my screen"},
    {"role": "User", "message": "open chrome and tell me about mahatma gandhi"},
    {"role": "Chatbot", "message": "open_app chrome, general tell me about mahatma gandhi"},
    {"role": "User", "message": "what can you do"},
    {"role": "Chatbot", "message": "self what can you do"},
]

# Cohere v1 chat_history uses "User"/"Chatbot" roles.
_HISTORY = [{"role": m["role"], "message": m["message"]} for m in _EXAMPLES]

# Cache: identical or near-identical queries are common in voice use.
_CACHE: dict[str, tuple[float, list[Intent]]] = {}
_CACHE_MAX = 256
_CACHE_TTL_S = 300.0


def _cohere_base() -> str:
    import app_config

    return app_config.provider_url("cohere")


def _cohere_api_key() -> str:
    """The classifier's Cohere key, from COHERE_API_KEY (.env.local)."""

    import app_config

    return app_config.provider_key("cohere")


def _parse_tags(raw: str) -> list[Intent]:
    """Turn Cohere's comma-separated tag string into Intent objects."""

    text = (raw or "").replace("\n", " ").strip()
    if not text:
        return []
    # Strip any accidental preamble the model may have emitted.
    text = re.sub(r"^(tags?|output|answer|classification)\s*[:\-]\s*", "", text, flags=re.I)

    out: list[Intent] = []
    for chunk in text.split(","):
        chunk = chunk.strip().strip(".`\"'")
        if not chunk:
            continue
        parts = chunk.split(None, 1)
        if not parts:
            continue
        kind = parts[0].strip().lower()
        subject = parts[1].strip() if len(parts) > 1 else ""
        if kind not in INTENTS:
            # Try to salvage: "open chrome" -> open_app if the verb was "open".
            alias = {"open": "open_app", "close": "close_app", "search": "web_search",
                     "youtube": "youtube_search", "app": "open_app"}
            kind = alias.get(kind, "")
            if not kind:
                continue
        out.append(Intent(kind, _clean(subject), source="cohere", confidence=0.85))
    return out


async def _classify_with_cohere(query: str, use_cache: bool = True) -> list[Intent]:
    """One small, strictly time-boxed Cohere call. Never raises."""

    cached = _CACHE.get(query) if use_cache else None
    if cached:
        ts, intents = cached
        if time.time() - ts < _CACHE_TTL_S:
            return [Intent(i.kind, i.subject, source="cohere-cached", confidence=i.confidence)
                    for i in intents]
        _CACHE.pop(query, None)

    key = _cohere_api_key()
    if not key:
        logger.debug("query classification: no COHERE_API_KEY, falling back to general")
        return []

    import httpx  # local import: the router must never slow module import

    payload = {
        "model": CLASSIFIER_MODEL,
        "message": query,
        "temperature": 0.0,          # routing must be deterministic
        "max_tokens": CLASSIFIER_MAX_TOKENS,
        "chat_history": _HISTORY,
        "preamble": _PREAMBLE,
    }
    try:
        async with httpx.AsyncClient(timeout=CLASSIFIER_TIMEOUT_S) as client:
            res = await client.post(
                f"{_cohere_base()}/v1/chat",
                headers={"Authorization": f"Bearer {key}",
                         "Content-Type": "application/json"},
                json=payload,
            )
        if res.status_code != 200:
            logger.warning("classifier HTTP %s: %s", res.status_code, res.text[:200])
            return []
        data = res.json()
        # v1 non-streaming returns {"text": "..."}
        text = data.get("text") or ""
        if not text:
            gen = (data.get("generations") or [{}])[0]
            text = gen.get("text") or ""
        intents = _parse_tags(text)
    except Exception as exc:
        # Routing must never be the reason a message fails.
        logger.warning("classifier failed (%s), defaulting to general", exc)
        return []

    if intents:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[query] = (time.time(), intents)
    return intents


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

# Butler register (video: "I'll check, sir." before the work). Openings
# never claim the work is done — the result line does that.
_OPENING_LINES: dict[str, list[str]] = {
    "open_app": ["Opening {subject}, sir.", "{subject}, sir. One moment.", "Starting {subject}.", "{subject}. Right away, sir."],
    "close_app": ["Closing {subject}, sir.", "Showing {subject} out.", "{subject}, sir. Closing it now."],
    "play": ["Finding {subject}, sir.", "Cueing {subject}.", "{subject}, sir. A moment."],
    "web_search": ["Looking up {subject}, sir.", "I'll check {subject}, sir.", "Searching for {subject}."],
    "youtube_search": ["Asking YouTube about {subject}, sir.", "{subject} on YouTube. A moment.", "Searching YouTube for {subject}."],
    "file": ["Looking for {subject}, sir.", "Searching your files for {subject}.", "{subject}. I'll find it, sir."],
    "screen": ["Having a look at your screen, sir.", "Let me see, sir.", "Looking now, sir."],
    "system": ["A moment, sir.", "One moment.", "Right away, sir."],
    "self": ["Checking, sir.", "Let me look, sir."],
    "content": ["A moment, sir.", "One moment, sir."],
    "reminder": ["I'll set that, sir.", "Setting the reminder, sir."],
    "realtime": ["I'll check, sir.", "Let me look, sir.", "Checking now, sir."],
    "general": [],
    "exit": [],
}
_last_opening: dict[str, str] = {}


def _pick_opening(kind: str, subject: str) -> str:
    """Random line per kind, never the same one twice in a row."""
    import random

    pool = _OPENING_LINES.get(kind) or []
    if not pool:
        return ""
    choices = [p for p in pool if p != _last_opening.get(kind)] or pool
    tmpl = random.choice(choices)
    _last_opening[kind] = tmpl
    line = tmpl.replace("{subject}", subject or "that")
    return line[:1].upper() + line[1:]


def opening_line(plan: RoutePlan) -> str:
    """A line Shadow can speak BEFORE the work starts.

    This is the highest-leverage latency trick in the reference project:
    the assistant acknowledges instantly, then does the slow work. The user
    perceives the response as immediate even though the tool is still busy.
    """

    tool_intents = plan.tool_intents
    if not tool_intents:
        return ""
    parts: list[str] = []
    if len(tool_intents) > 1:
        # Several jobs: one sentence naming them, not a stack of openers.
        subjects = [str(i.subject or "").strip() for i in tool_intents if str(i.subject or "").strip()]
        if len(subjects) >= 2:
            return f"{', '.join(subjects[:-1])} and {subjects[-1]}, sir. One moment."
    for i in tool_intents:
        line = _pick_opening(i.kind, str(i.subject or ""))
        if line:
            parts.append(line)
    return parts[0] if parts else ""


async def route_async(query: str, *, allow_llm: bool = True) -> RoutePlan:
    """Classify ``query`` and return a :class:`RoutePlan`.

    Tier 0 (regex) runs first and costs nothing. Tier 1 (Cohere) runs only
    when Tier 0 is not confident. Any failure degrades to a single
    ``general`` intent so the brain still answers.
    """

    started = time.perf_counter()
    plan = RoutePlan(query=query or "")

    intents: list[Intent] | None = _tier0(query)
    if intents:
        plan.source = "regex"
        plan.intents = intents
    elif allow_llm:
        got = await _classify_with_cohere(query)
        plan.source = "cohere" if got else "fallback"
        plan.intents = got or [Intent("general", query, source="fallback", confidence=0.5)]
    else:
        plan.source = "skipped"
        plan.intents = [Intent("general", query, source="skipped", confidence=0.5)]

    if not plan.intents:
        plan.intents = [Intent("general", query, source="fallback", confidence=0.5)]

    plan.elapsed_ms = (time.perf_counter() - started) * 1000.0
    plan.opening_line = opening_line(plan)
    return plan


async def classify_wake(query: str) -> tuple[list[Intent], str]:
    """Wake-prefix path ("Hey Shadow, ..."): Cohere only — no Tier 0, no
    cache. Returns ``(intents, "ok"|"unavailable")``; a timeout or bad
    output is ``unavailable`` and NEVER falls back to a regex action."""

    try:
        intents = await asyncio.wait_for(
            _classify_with_cohere(query, use_cache=False), timeout=CLASSIFIER_TIMEOUT_S + 1.0
        )
    except Exception:
        return [], "unavailable"
    return (intents, "ok") if intents else ([], "unavailable")


def route(query: str, *, allow_llm: bool = True) -> RoutePlan:
    """Synchronous wrapper around :func:`route_async`.

    Safe to call from a running event loop (it hops to a worker thread).
    """

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(route_async(query, allow_llm=allow_llm))
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(asyncio.run, route_async(query, allow_llm=allow_llm)).result()


def route_sync_fast(query: str) -> RoutePlan:
    """Tier 0 only — no network, guaranteed. For hot paths and tests."""

    started = time.perf_counter()
    plan = RoutePlan(query=query or "")
    plan.intents = _tier0(query) or [Intent("general", query, source="skipped", confidence=0.5)]
    plan.source = "regex" if plan.intents and plan.intents[0].source == "regex" else "skipped"
    plan.elapsed_ms = (time.perf_counter() - started) * 1000.0
    plan.opening_line = opening_line(plan)
    return plan


# --------------------------------------------------------------------------
# Dispatch — run the tools a plan asks for
# --------------------------------------------------------------------------


def _import(name: str) -> Any:
    import importlib

    return importlib.import_module(name)


async def execute(plan: RoutePlan) -> list[dict[str, Any]]:
    """Run every tool intent in ``plan`` and return their results.

    Tool calls are dispatched **concurrently** — the reference project's
    ``asyncio.gather`` pattern. Opening three apps should take as long as
    opening one, not three times as long. Answer intents are skipped here;
    the brain handles those.
    """

    tasks = [(_run_one(i), i) for i in plan.tool_intents]
    if not tasks:
        return []
    coros = [t[0] for t in tasks]
    results = await asyncio.gather(*coros, return_exceptions=True)

    out: list[dict[str, Any]] = []
    for intent, res in zip([t[1] for t in tasks], results):
        if isinstance(res, BaseException):
            out.append({"intent": intent.as_dict(), "ok": False, "error": str(res)})
        else:
            merged = {"intent": intent.as_dict()}
            merged.update(res if isinstance(res, dict) else {"ok": True, "result": res})
            out.append(merged)
    return out


async def _run_one(intent: Intent) -> dict[str, Any]:
    """Dispatch a single intent to its tool."""

    subject = intent.subject
    kind = intent.kind

    if kind == "open_app":
        try:
            app_query = _import("app_query")
            return await asyncio.to_thread(app_query.launch, subject)
        except Exception as exc:
            return {"ok": False, "error": f"app_query launch failed: {exc}"}

    if kind == "close_app":
        try:
            app_query = _import("app_query")
            return await asyncio.to_thread(app_query.close_graceful, subject)
        except Exception as exc:
            return {"ok": False, "error": f"app_query close failed: {exc}"}

    if kind in ("play", "web_search", "youtube_search"):
        try:
            browser_query = _import("browser_query")
            if kind == "play":
                fn = getattr(browser_query, "play", None) or getattr(browser_query, "_open_via_bridge_or_window", None)
                url = f"https://www.youtube.com/results?search_query={subject.replace(' ', '+')}"
                return await asyncio.to_thread(fn, url) if fn else {"ok": False, "error": "browser_query unavailable"}
            base = "https://www.youtube.com/results?search_query=" if kind == "youtube_search" else "https://www.google.com/search?q="
            target = base + subject.replace(" ", "+")
            fn = getattr(browser_query, "_open_via_bridge_or_window", None) or getattr(browser_query, "_open_target", None)
            return await asyncio.to_thread(fn, target) if fn else {"ok": False, "error": "browser_query unavailable"}
        except Exception as exc:
            return {"ok": False, "error": f"browser_query failed: {exc}"}

    if kind == "file":
        try:
            feq = _import("file_explorer_query")
            return await asyncio.to_thread(feq.perform, "open", subject)
        except Exception as exc:
            return {"ok": False, "error": f"file_explorer_query failed: {exc}"}

    if kind == "screen":
        try:
            aw = _import("active_window")
            return await asyncio.to_thread(aw.read_active_window)
        except Exception as exc:
            return {"ok": False, "error": f"screen read failed: {exc}"}

    if kind == "self":
        try:
            sq = _import("self_query")
            return await asyncio.to_thread(sq.perform, "capabilities")
        except Exception as exc:
            return {"ok": False, "error": f"self_query failed: {exc}"}

    return {"ok": False, "error": f"no dispatcher for intent '{kind}'"}


__all__ = [
    "INTENTS",
    "TOOL_INTENTS",
    "INTENT_TOOL",
    "Intent",
    "RoutePlan",
    "route",
    "route_async",
    "route_sync_fast",
    "opening_line",
    "execute",
]


# --------------------------------------------------------------------------
# Self-test:  python "NLUI/query_classification.py"
# --------------------------------------------------------------------------

if __name__ == "__main__":  # pragma: no cover
    import sys

    logging.basicConfig(level=logging.WARNING)
    samples = [
        "open chrome",
        "close notepad and open spotify",
        "play shape of you",
        "what is the time",
        "who is the prime minister of india",
        "what is python programming language",
        "google search cats",
        "youtube search lo-fi beats",
        "what's on my screen",
        "what can you do",
        "mute the volume",
        "open the folder downloads",
        "bye",
        "open chrome and tell me about mahatma gandhi",
    ]
    print("TIER 0 (regex, zero network)")
    print("=" * 74)
    t0 = time.perf_counter()
    for s in samples:
        p = route_sync_fast(s)
        tags = ", ".join(f"{i.kind}({i.subject})" if i.subject else i.kind for i in p.intents)
        print(f"  {p.elapsed_ms:5.2f}ms  {s[:44]:46} -> {tags}")
    print(f"  total {time.perf_counter()-t0:.4f}s for {len(samples)} queries")

    if "--llm" in sys.argv:
        print()
        print("TIER 1 (Cohere, only where Tier 0 was unsure)")
        print("=" * 74)
        ambiguous = [
            "open chrome and tell me about mahatma gandhi",
            "can you remind me about the thing we discussed",
            "is it going to rain later",
            "how's the stock market doing",
        ]
        for s in ambiguous:
            p = route(s)
            tags = ", ".join(f"{i.kind}({i.subject})" if i.subject else i.kind for i in p.intents)
            print(f"  {p.elapsed_ms:6.0f}ms [{p.source:8}] {s[:40]:42} -> {tags}")
            if p.opening_line:
                print(f"{'':>23}speaks immediately: {p.opening_line!r}")


# Callers that change a setting in place (the settings endpoint sets
# CLASSIFIER_MODEL) used the old import shim's ``module`` handle.
module = sys.modules[__name__]
