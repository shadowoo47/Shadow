"""Local query classifier (jarvis port, ``classifyer_prompt.txt``).

Decides whether a query is ``general``, ``realtime``, ``automation``,
``creation`` or ``personal`` — plus one Shadow extra the router needs,
``screen`` (what's on my screen). Fully local: regex + keyword rules, no API, no LLM, so it cannot
hallucinate. It extracts an entity and an intent verb and keeps a
confidence meter per category:

* a classified turn the user lets stand nudges that category's confidence up;
* a correction ("not that", "wrong", "I didn't say that") pulls the previous
  turn's category down;
* labels taught in the learning simulation (``classifier_learning``) win over
  the rules for the same, or a nearly identical, query.

When the local verdict is weak AND the Query-Classifier function is set to
a remote provider, the jarvis few-shot prompt below is sent to it as a
fallback. The prompt lives here in code, not in a separate file.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

CATEGORIES = ("general", "realtime", "automation", "creation", "personal", "screen")

_STATE_PATH = Path(__file__).resolve().parent.parent / ".runtime" / "classifier_confidence.json"
_LOCK = threading.Lock()

# ---- Rules (first match wins, ordered most → least specific) ----------

_CORRECTION_RE = re.compile(
    r"^\s*(no[,.!]?\s+)?(not that|that'?s wrong|wrong|i did\s?n[o']?t say that|i didnot said that|"
    r"that'?s not what i (said|meant|asked)|no,? i meant|you misheard)\b", re.I)

_SCREEN_RE = re.compile(
    r"\b(what'?s|what is|whats)\s+on\s+(my|the)\s+screen\b|\bcan you see my screen\b|"
    r"\bscreen\s*(analysis|analyse|analyze|share|shot)\b|\b(look at|read|check|analy[sz]e|describe)\s+"
    r"(my|the|this)\s+(screen|display|window|tab)\b|\bon my screen\b", re.I)

_CREATION_RE = re.compile(
    r"^\s*(please\s+)?(write|compose|draft|create|make|code|build|generate)\b.{0,20}?\b(poem|story|essay|letter|"
    r"leave|email|speech|song|lyrics|code|script|program|function|application|article|summary)\b", re.I)

_AUTOMATION_RE = re.compile(
    r"^\s*(please\s+)?(open|launch|start|close|quit|exit|kill|play|pause|resume|stop|mute|unmute|"
    r"volume|turn (up|down|on|off)|google search|youtube search|search (google|youtube)|"
    r"minimi[sz]e|maximi[sz]e|shut ?down|restart|lock|screenshot|type|send|remind|set (an? )?(alarm|timer))\b",
    re.I)

_PERSONAL_RE = re.compile(
    r"\b(my (favou?rite|name|birthday|preferences?|address|age|wife|husband|mom|dad|job)|where do i live|"
    r"who am i|what do i like|about me|remember (that )?i)\b", re.I)

_TIME_RE = re.compile(r"\b(what'?s the|what is the|tell me the)\s+(time|day|date|month|year)\b", re.I)
_PRONOUN_ONLY_RE = re.compile(r"\b(he|she|him|her|his|they|them|it)\b", re.I)

_REALTIME_RE = re.compile(
    r"\b(news|headlines?|today'?s|tonight|current(ly)?|latest|recent|right now|live|score|stock|"
    r"price|weather|forecast|temperature|bitcoin|crypto|gold price|trending|election|this (week|month|year)|"
    r"who (is|are) (the )?(current |new )?(president|prime minister|ceo|pm|king|queen))\b|"
    r"\bwho is [A-Z][a-z]+|\bnet ?worth\b", re.I)

_INTENT_VERB_RE = re.compile(r"^\s*(?:please\s+|can you\s+|could you\s+)?([a-z]+)", re.I)

_ENTITY_STRIP_RE = re.compile(
    r"^\s*(please\s+|can you\s+|could you\s+|hey\s+|shadow[, ]+)*"
    r"(open|launch|start|close|play|generate|create|make|draw|write|search|google|youtube|tell me about|"
    r"who is|who was|what is|what's|show me|find)?\s*(\b(a|an|the|me)\b)?\s*"
    r"(\b(image|picture|pic|photo|song)\b)?\s*(\b(of|about|for)\b)?\s*", re.I)


@dataclass
class Classification:
    category: str
    query: str
    entity: str = ""
    intent: str = ""
    confidence: float = 0.6
    source: str = "local"
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# ---- Confidence meter ---------------------------------------------------

def _load_state() -> dict:
    try:
        data = json.loads(_STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(state: dict) -> None:
    try:
        _STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass


def _meter(category: str) -> float:
    with _LOCK:
        return float(_load_state().get("conf", {}).get(category, 0.7))


def _adjust(category: str, delta: float) -> None:
    with _LOCK:
        state = _load_state()
        conf = state.setdefault("conf", {})
        conf[category] = round(min(0.99, max(0.2, float(conf.get(category, 0.7)) + delta)), 3)
        _save_state(state)


def is_correction(text: str) -> bool:
    return bool(_CORRECTION_RE.search(text or ""))


def feedback(text: str) -> None:
    """Call once per user turn, before classifying it.

    A correction lowers the previous turn's category; otherwise the previous
    turn stood uninterrupted and its category gains a little.
    """

    with _LOCK:
        prev = _load_state().get("last")
    if not prev:
        return
    _adjust(prev, -0.12 if is_correction(text) else 0.02)


def _remember(category: str) -> None:
    with _LOCK:
        state = _load_state()
        state["last"] = category
        _save_state(state)


# ---- Extraction ---------------------------------------------------------

def _entity(text: str) -> str:
    rest = _ENTITY_STRIP_RE.sub("", text, count=1).strip(" ?.!,")
    return rest[:80]


def _intent(text: str, category: str) -> str:
    m = _INTENT_VERB_RE.match(text or "")
    verb = (m.group(1).lower() if m else "") or category
    return {"what": "ask", "who": "ask", "how": "ask", "why": "ask", "when": "ask",
            "where": "ask", "is": "ask", "are": "ask", "tell": "ask"}.get(verb, verb)


def classify(text: str, *, remember: bool = True) -> Classification:
    """Local, deterministic classification of one query."""

    q = (text or "").strip()
    tags: list[str] = []
    if not q:
        cat, base = "general", 0.5
    elif _SCREEN_RE.search(q):
        cat, base = "screen", 0.95
    elif _CREATION_RE.search(q):
        cat, base = "creation", 0.85
    elif _AUTOMATION_RE.search(q):
        cat, base = "automation", 0.88
    elif _PERSONAL_RE.search(q):
        cat, base = "personal", 0.85
    elif _TIME_RE.search(q):
        cat, base = "general", 0.9
        tags.append("time")
    elif _REALTIME_RE.search(q):
        # "what's his net worth?" with no proper noun stays general (prompt rule).
        if _PRONOUN_ONLY_RE.search(q) and not re.search(r"\b[A-Z][a-z]{2,}", q[1:]):
            cat, base = "general", 0.6
        else:
            cat, base = "realtime", 0.82
    elif re.match(r"^\s*(who|what|why|how|when|where|which|is|are|do|does|can|tell me|explain)\b", q, re.I):
        cat, base = "general", 0.74   # a plain question the brain can answer
    else:
        cat, base = "general", 0.55

    conf = round(base * 0.6 + _meter(cat) * 0.4, 3)
    source = "local"
    taught = _taught(q)
    if taught is not None:
        label, support = taught
        if label != cat:
            tags.append(f"rules:{cat}")
        cat, source = label, "learned"
        conf = round(max(conf, 0.75 + 0.2 * support), 3)
    if remember:
        _remember(cat)
    return Classification(category=cat, query=q, entity=_entity(q), intent=_intent(q, cat),
                          confidence=conf, source=source, tags=tags)


def _taught(query: str) -> tuple[str, float] | None:
    """The owner's taught label for this query (learning sim), if any."""

    if not query:
        return None
    try:
        import classifier_learning

        hit = classifier_learning.learned_label(query)
    except Exception:
        return None
    if hit is None or hit[0] not in CATEGORIES or hit[1] < 0.5:
        return None
    return hit


def teach(query: str, predicted: str, label: str, *, user_id: str = "local",
          session_id: str = "", source: str = "sim") -> dict:
    """Record the owner's verdict on one classification and adapt.

    Stores the labelled example (future training data) and moves the
    confidence meter: a confirmed category gains a little, a corrected one
    loses some and the right one gains.
    """

    if label not in CATEGORIES:
        raise ValueError(f"unknown category: {label}")
    if predicted not in CATEGORIES:
        predicted = "general"
    import classifier_learning

    row = classifier_learning.record(user_id, query, predicted, label,
                                     session_id=session_id, source=source)
    if predicted == label:
        _adjust(label, 0.02)
    else:
        _adjust(predicted, -0.06)
        _adjust(label, 0.03)
    return row


# ---- LLM fallback (jarvis few-shot prompt, kept in code) -----------------

CLASSIFIER_PROMPT = """*** Do not answer any query, just decide what kind of query is given. ***
-> Respond with 'general (query)' if a query can be answered by an llm model and doesn't require up to date information, e.g. 'who was akbar?' -> 'general who was akbar?', 'how can i study more effectively?' -> 'general how can i study more effectively?', 'thanks, i really liked it.' -> 'general thanks, i really liked it.'. Respond 'general (query)' if the query has no proper noun or is incomplete, e.g. 'who is he?', "what's his networth?", 'tell me more about him.', even if it needs up-to-date information. Respond 'general (query)' for time, day, date, month or year questions.
-> Respond with 'realtime (query)' if it needs up to date information, e.g. 'who is indian prime minister', "tell me about facebook's recent update.", 'tell me news about coronavirus.', 'who is akshay kumar', "what is today's news?", 'current bitcoin price', 'gold price current'.
-> Respond with 'automation (query)' if it needs an automation task, e.g. 'play a song' -> 'automation play a random song', 'open youtube', 'launch microsoft word', 'close the current application.', 'open the download folder', 'google search ai', 'youtube search john wick movie'.
-> Respond with 'screen (query)' if the user asks what is on their screen or to look at / analyse their screen, e.g. "what's on my screen", 'can you see my screen'.
-> Respond with 'creation (query)' for other creative writing, e.g. 'write a poem on wind', 'write a story about john', 'write a sick leave', 'write a simple speech to text python code'.
-> Respond with 'personal (query)' if it needs the user's personal information, e.g. 'what is my favorite color?', 'tell me about my preferences', 'where do i live?'.
*** Respond with 'general (query)' if you can't decide or the task is not mentioned above. Reply with exactly one line. ***"""

LOW_CONFIDENCE = 0.62


def needs_router(c: Classification) -> bool:
    """Whether the remote router (Cohere, query_classification) is worth a call.

    The local verdict is the only classifier on most turns. The router is
    consulted when the local reading is unsure, names a tool it may need
    to plan (automation / realtime), or the turn chains several asks.
    """

    if not c.query:
        return False
    if c.category in ("automation", "realtime"):
        return True
    if re.search(r"\b(and then|and also|then)\b|\band\s+(open|play|tell|search|close|launch)\b", c.query, re.I):
        return True
    return c.confidence < LOW_CONFIDENCE


def _parse_llm(line: str, query: str) -> str | None:
    first = (line or "").strip().lower().split("\n", 1)[0]
    for cat in CATEGORIES:
        if first.startswith(cat):
            return cat
    return None


def classify_with_fallback(text: str) -> Classification:
    """Local first; ask the configured Query-Classifier provider only when unsure."""

    result = classify(text)
    if result.confidence >= LOW_CONFIDENCE or not result.query or result.source == "learned":
        return result
    try:
        import function_providers as fp

        if fp.settings("classifier")["provider"] == "local":
            return result
        line = fp.chat_once("classifier", CLASSIFIER_PROMPT, result.query,
                            max_tokens=60, temperature=0.0)
        cat = _parse_llm(line, result.query)
        if cat:
            result.category = cat
            result.source = fp.settings("classifier")["provider"]
            result.confidence = max(result.confidence, 0.75)
            result.intent = _intent(result.query, cat)
            _remember(cat)
    except Exception:
        pass  # the local verdict stands
    return result
