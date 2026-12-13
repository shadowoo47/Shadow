"""Quick voice commands — instant, prerecorded, ZERO LLM tokens.

"open youtube" / "play <song>" / "google search cats" land here BEFORE the
Nexus brain: Shadow replies with a short prerecorded line IMMEDIATELY,
performs the browser action with the built-in browser_query tool,
then confirms with a second prerecorded line. The user hears an instant
"Opening YouTube, sir." — realtime feel, no model round-trip, no tokens.

Replies come from rotation pools (a shuffled "bag" per category): every
line plays once before any repeats, and {site}/{query} are interpolated,
so consecutive commands never sound identical.

Design rules honoured here:
  - Strict imperative matching only ("open youtube", "youtube search cats").
    Anything ambiguous ("why won't youtube open?") falls through to the LLM.
  - Metadata only: the action result is never spoken verbatim beyond the
    scripted confirmations; nothing is persisted (browser_query rules).
  - This module NEVER touches the model, TTS voices, or credentials.
"""

from __future__ import annotations

import datetime as _datetime
import json
import logging
import random
import re
import threading
import sys
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import quote_plus

import open_ledger
from pathlib import Path as _P
from typing import Any, Callable

logger = logging.getLogger("shadow.quick_commands")

# --------------------------------------------------------------------------
# Sites: "open X" targets. Keys are the spoken words; values are (label, url).
SITES: dict[str, tuple[str, str]] = {
    "youtube": ("YouTube", "https://www.youtube.com/"),
    "facebook": ("Facebook", "https://www.facebook.com/"),
    "instagram": ("Instagram", "https://www.instagram.com/"),
    "whatsapp": ("WhatsApp Web", "https://web.whatsapp.com/"),
    "twitter": ("Twitter", "https://twitter.com/"),
    "x": ("Twitter", "https://twitter.com/"),
    "gmail": ("Gmail", "https://mail.google.com/"),
    "mail": ("Gmail", "https://mail.google.com/"),
    "google": ("Google", "https://www.google.com/"),
    "wikipedia": ("Wikipedia", "https://www.wikipedia.org/"),
    "reddit": ("Reddit", "https://www.reddit.com/"),
    "netflix": ("Netflix", "https://www.netflix.com/"),
    "github": ("GitHub", "https://github.com/"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com/feed/"),
    "amazon": ("Amazon", "https://www.amazon.com/"),
    "spotify": ("Spotify", "https://open.spotify.com/"),
    "chatgpt": ("ChatGPT", "https://chatgpt.com/"),
    "gemini": ("Gemini", "https://gemini.google.com/app"),
    "maps": ("Google Maps", "https://maps.google.com/"),
    "telegram": ("Telegram Web", "https://web.telegram.org/"),
    "discord": ("Discord", "https://discord.com/channels/@me"),
    "pinterest": ("Pinterest", "https://www.pinterest.com/"),
    "snapchat": ("Snapchat", "https://web.snapchat.com/"),
    "tiktok": ("TikTok", "https://www.tiktok.com/"),
    "tik tok": ("TikTok", "https://www.tiktok.com/"),
    "tik-tok": ("TikTok", "https://www.tiktok.com/"),
}

_OPEN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?(?:could you |can you |would you )?"
    r"(?:please\s+)?open\s+(?:up\s+|the\s+)?(?P<target>.+?)\s*(?:for me\s*)?[.!]?\s*$",
    re.IGNORECASE,
)
_PLAY_RE = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?(?:could you |can you |would you )?"
    r"(?:please\s+)?play\s+(?:some\s+|a\s+)?(?P<query>.+?)\s*(?:for me\s*)?[.!]?\s*$",
    re.IGNORECASE,
)
# "youtube search X" / "search X on youtube" / "google X" / "wikipedia X" / "google search X"
_SEARCH_PATTERNS = (
    re.compile(
        r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?"
        r"(?P<engine>youtube|google|wikipedia|wiki)\s+(?P<kw>search|lookup)?\s*(?:for\s+|about\s+)?(?P<query>.+?)\s*[.!]?\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*(?:please\s+)?(?:could you |can you )?(?:search|look\s?up)\s+(?:for\s+|about\s+)?(?P<query>.+?)\s+"
        r"on\s+(?P<engine>youtube|google|wikipedia|wiki)\s*[.!]?\s*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*(?:please\s+)?(?:could you |can you )?(?:search|look\s?up)(?:\s+for)?\s+(?P<query>.+?)\s*[.!]?\s*$",
        re.IGNORECASE,
    ),
)

_POPULAR_RE = re.compile(r"\b(most\s+popular|trending|top\s+\d*\s*(songs?|hits?)?|viral|new\s+songs?)\b", re.IGNORECASE)

# "who is albert einstein" / "what was the manhattan project" — answered from
# Wikipedia's public REST summary API instantly (no LLM). Personal questions
# ("what is your name") never match — they belong to the brain.
_KNOWLEDGE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?"
    r"(?:who|what|when|where)\s+(?:is|was|are|were)\s+(?P<query>.+?)\s*[?.!]*\s*$",
    re.IGNORECASE,
)
_KNOWLEDGE_STOP = re.compile(
    r"\b(your|you|my|me|mine|our|we|us|i|myself|shadow|this|that|these|those|it|its)\b",
    re.IGNORECASE,
)

# ---- system quick families (all local / free public APIs, zero LLM)
_TIME_RE = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?"
    r"(?:what(?:'s| is)? (?:the )?time|what time is it|tell me the time"
    r"|current time)\s*[?.!]*\s*$",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?"
    r"(?:what(?:'s| is)? (?:the )?date(?: today)?|what(?:'s| is)? today's date"
    r"|what day is it(?: today)?|tell me (?:the|today's) date)\s*[?.!]*\s*$",
    re.IGNORECASE,
)
_WEATHER_RE = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?"
    r"(?:what(?:'s| is)? the weather(?: like)?|how(?:'s| is) the weather|"
    r"weather|what(?:'s| is)? the temperature)"
    r"(?:\s+(?:in|at|for|of)\s+(?P<place>.+?))?\s*(?:like\s*)?[?.!]*\s*$",
    re.IGNORECASE,
)
_FORECAST_RE = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?"
    r"(?:what(?:'s| is)? the |show me the |)(?:weather |temperature )?forecast"
    r"(?:\s+(?:in|at|for|of)\s+(?P<place>.+?))?\s*[?.!]*\s*$",
    re.IGNORECASE,
)
# Smart-layer machinery: free word order ("youtube open"), connectors, and
# multi-task sentences ("open youtube close firefox google search cow").
_VERBS = ("open", "close", "quit", "play", "search", "launch", "watch", "lookup", "look",
          "exit", "kill", "terminate", "start")
# engines that OWN the next verb ("google search" is one unit, not two tasks)
_ENGINE_BEFORE_VERB = {"google": "search", "youtube": "search", "wikipedia": "search", "wiki": "search"}
# sentence separators between tasks
_TASK_SPLIT_RE = re.compile(
    r"\s*(?:,|;|\band then\b|\bthen\b|\bafter that\b|\balso\b|\band\b|\bplus\b)\s*",
    re.IGNORECASE,
)
# generic domain: name.tld — any site the allowlist doesn't know
_DOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]*(\.[a-z0-9-]+)*\.[a-z]{2,}$", re.IGNORECASE)
# A URL anywhere in the utterance. Used to stop the "is this a question?"
# guard from firing on the '?' inside "watch?v=…".
_URL_IN_TEXT_RE = re.compile(r"https?://\S+", re.IGNORECASE)
# "play <artist> song(s)" → the artist's top-viewed; "my/our" stays a title
_ARTIST_SONG_RE = re.compile(r"^(?P<artist>.+?)\s+songs?(?:\s+please)?$", re.IGNORECASE)
_POSSESSIVE_RE = re.compile(r"\b(my|our)\b", re.IGNORECASE)
# Bare nouns with no artist and no title: "play song", "play a video",
# "play music". There is no meaningful "first" result for these, so they are
# resolved at random instead of always landing on the same video.
_PLAY_GENERIC_RE = re.compile(
    r"^\s*(?:a|an|some|any|the)?\s*"
    r"(?P<noun>song|songs|music|video|videos|something|anything|whatever)"
    r"\s*(?:please)?\s*[.!]?\s*$",
    re.IGNORECASE,
)
# "play something" would search the literal word "something"; aim it at a
# real pool instead so it actually plays a track.
_GENERIC_QUERY = {
    "something": "popular music", "anything": "popular music",
    "whatever": "popular music",
}
# Vague "play something good / play trending song" requests. The wording is
# not a title, so it is turned into a search term that returns the kind of
# thing the user meant, then one video is picked from it at random.
_POPULAR_TERMS = (
    (re.compile(r"\btrending\b", re.IGNORECASE), "trending songs"),
    (re.compile(r"\bviral\b", re.IGNORECASE), "viral songs"),
    (re.compile(r"\bnew\b", re.IGNORECASE), "new songs"),
    (re.compile(r"\btop\b", re.IGNORECASE), "top songs"),
    (re.compile(r"\bmost\s+popular\b", re.IGNORECASE), "most popular songs"),
)


def _popular_search_term(query: str) -> str:
    """Search term behind a vague 'play something good' request."""
    q = (query or "").strip()
    for pattern, term in _POPULAR_TERMS:
        if pattern.search(q):
            return term
    return q or "popular music"

_APP_OPEN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?(?:could you |can you |would you )?"
    r"(?:please\s+)?(?:open|launch|start)\s+(?:up\s+|the\s+)?(?P<name>.+?)\s*(?:app)?\s*(?:for me\s*)?[.!]?\s*$",
    re.IGNORECASE,
)
_APP_CLOSE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?(?:could you |can you |would you )?"
    r"(?:please\s+)?(?P<verb>close|quit|exit|kill|terminate)\s+(?:the\s+|my\s+|all\s+)?"
    r"(?P<name>.+?)\s*(?:app)?\s*(?:for me\s*)?[.!]?\s*$",
    re.IGNORECASE,
)
_KILL_VERBS = {"kill", "terminate"}

# trailing filler stripped from task segments before matching
_TAIL_FILLER = {"please", "for me", "thanks", "thank you", "now", "kindly"}
_HEAD_FILLER = {"please", "hey", "shadow", "could", "you", "would", "can"}

# app-name suffixes that carry no identity ("chrome browser" == "chrome")
_APP_SUFFIX_TOKENS = {"app", "application", "browser", "window", "windows", "program", "exe", "tab", "tabs"}
_EVERYTHING_RE = re.compile(r"^(all\s+)?(apps?|windows?|everything|them all)$", re.IGNORECASE)


def _clean_app_name(name: str) -> str:
    """Strip articles, 'all', and identity-free suffixes: 'all chrome
    windows' -> 'chrome', 'the spotify app' -> 'spotify'."""
    tokens = [t for t in re.split(r"\s+", (name or "").strip()) if t]
    while tokens and tokens[0].lower() in {"the", "my", "a", "an", "all"}:
        tokens.pop(0)
    while tokens and tokens[-1].lower() in _APP_SUFFIX_TOKENS:
        tokens.pop()
    return " ".join(tokens).lower()


# ---- ownership / anaphora (turn-15): "close that", "no need" ------------
# Shadow closes ONLY what it opened itself (the open ledger decides);
# the user's own tabs and windows are never candidates. Zero tokens.
_UNDO_ONE_NOUNS = {"that", "this", "it", "tab"}
_UNDO_BATCH_NOUNS = {"those", "them", "these", "tabs"}
_UNDO_ONE_PHRASES = {
    "close that", "close this", "close it", "close that tab", "close this tab",
    "close the tab", "close my tab", "close tab", "close that window",
    "close this window", "close the window", "quit that", "quit this", "quit it",
    "exit that", "exit this", "exit it", "kill that", "kill it", "kill this",
    "terminate that", "terminate it",
    "no need", "no need for that", "no need for it", "no need for this",
    "nevermind", "never mind", "not needed",
    "undo that", "undo it", "undo this", "cancel that", "cancel it", "cancel this",
    "drop that", "drop it", "scrub that", "scrub it", "forget that", "forget it",
    "don't need that", "dont need that", "don't need it", "dont need it",
    "don't need this", "dont need this", "i don't need that", "i don't need it",
}
_UNDO_BATCH_PHRASES = {
    "close those", "close them", "close these", "close them all",
    "close all of that", "close all of it", "close those tabs", "close the tabs",
    "close my tabs", "kill those", "kill them", "quit those", "exit those",
    "terminate them",
    "no need for those", "no need for them", "no need for any of that",
    "no need for any of it", "cancel all of that", "undo all of that",
    "don't need those", "dont need those", "don't need them", "dont need them",
}

# ---- Playwright tab tasks (turn-16): facts from the Shadow browser -------
# Tier 0 (zero tokens): tabs count/list, close tab by domain (URL compare).
# Tier 1 (ONE direct vision call): "what's in the tab / what do you see".
# Tier 2 (ONE tiny text call): fuzzy tab references. NEVER a tool loop.
_COPULA = {"is", "are", "was", "were", "be"}
_TAB_POLITE = (r"(?:please\s+)?(?:hey\s+)?(?:shadow[, ]+)?"
               r"(?:could you\s+|can you\s+|would you\s+)?(?:please\s+)?")
_TABS_COUNT_RE = re.compile(
    _TAB_POLITE + r"(?:how\s+many|count)\s+(?:of\s+)?(?:my\s+|the\s+)?(?:browser\s+)?tabs?\b",
    re.IGNORECASE)
_TABS_LIST_RE = re.compile(
    _TAB_POLITE + r"(?:list|name|show)\s+(?:my\s+|the\s+)?(?:browser\s+)?tabs?\b"
    r"|what\s+tabs\s+are\s+open|which\s+tabs\s+are\s+open", re.IGNORECASE)
_TAB_PEEK_RE = re.compile(
    _TAB_POLITE + r"what\s*'?s?\s+(?:is\s+)?(?:in|on)\s+(?:the\s+|that\s+|this\s+|my\s+|current\s+|active\s+)?"
    r"(?:(?P<target>[a-z0-9.\- ]+?)\s+)?(?:browser\s+)?tabs?\b", re.IGNORECASE)
_TAB_PEEK_SEE_RE = re.compile(
    _TAB_POLITE + r"(?:(?:check|look\s+at|see)\s+(?:the\s+|that\s+|this\s+|my\s+)?"
    r"(?:(?P<target>[a-z0-9.\- ]+?)\s+)?(?:browser\s+)?tabs?\s+"
    r"(?:and\s+)?(?:tell\s+me\s+)?what(?:'s|\s+is)?\s*(?:in\s+there|on\s+there|there|on\s+it)?"
    r"|what\s+do\s+you\s+see\b)", re.IGNORECASE)
_TAB_CLOSE_WHERE_RE = re.compile(
    _TAB_POLITE + r"(?:close|quit|exit|kill)\s+(?:the\s+|that\s+|my\s+)?(?:browser\s+)?tab\s+"
    r"(?:where|with|that\s+has|which\s+has|on\s+which)\s+(?P<desc>.+)$", re.IGNORECASE)
_TAB_CLOSE_NAME_RE = re.compile(
    _TAB_POLITE + r"(?:close|quit|exit|kill)\s+(?:the\s+|that\s+|my\s+)?"
    r"(?P<name>[a-z0-9.\- ']+?)\s*(?:'s)?\s+(?:browser\s+)?tabs?\b", re.IGNORECASE)
_TAB_STOPWORDS = {"tab", "tabs", "browser", "the", "a", "my", "that", "this",
                  "current", "active", "it", "one"}


def _close_tab_candidate(text: str) -> str:
    """The domain-ish part of a close description: 'x.com is open' → x.com;
    'youtube' → youtube; 'the recipe' → '' (genuinely fuzzy → LLM tier)."""
    text = (text or "").strip().strip(".,!?").lower()
    if not text:
        return ""
    if text in SITES:
        return text
    for token in reversed(text.split()):
        token = token.strip(".,!?'\"")
        if not token or token in _TAB_STOPWORDS or token in _COPULA:
            continue
        if re.match(r"^[a-z0-9\-]+(\.[a-z0-9\-]+)+$", token) or token in SITES:
            return token
        break
    return ""


def _strip_close_desc(text: str) -> str:
    text = re.sub(r"\s+(?:(?:is|are|was|were)\s+)?(?:open|opened|running)\s*$", "",
                  (text or "").strip(), flags=re.IGNORECASE)
    tokens = [t for t in text.split() if t.lower() not in {"the", "a", "an", "my"}]
    return " ".join(tokens).strip(".,!?")


def _tab_match_key(name: str) -> str:
    """URL substring for a domain/site word: 'youtube' → 'youtube.com'."""
    name = (name or "").strip().lower()
    if "." in name:
        return name
    hit = SITES.get(name)
    if hit:
        host = urllib.parse.urlparse(hit[1]).netloc
        return host[4:] if host.startswith("www.") else host
    return name

_ENGINES = {
    "youtube": ("YouTube", "https://www.youtube.com/results?search_query={q}"),
    "google": ("Google", "https://www.google.com/search?q={q}"),
    "wikipedia": ("Wikipedia", "https://en.wikipedia.org/w/index.php?search={q}"),
    "wiki": ("Wikipedia", "https://en.wikipedia.org/w/index.php?search={q}"),
}

# --------------------------------------------------------------------------
# Prerecorded reply pools. Two phases: OPENING (spoken while the page loads)
# and CONFIRM (spoken after the action reports success) — plus honest
# failure variants. ~20 lines per family so repeats stay rare; {site} and
# {query} are interpolated per command.

# Spoken a beat before the action, but HEARD after it lands — a URL opens in
# well under a second. Saying "opening {site}" was therefore a lie by the
# time it reached the user's ear, which read as the assistant lagging behind
# reality. These stay short and completed-tense so they are true when heard.
# "sir" appears only sometimes, not in every line.
# Round 5 (§9): the pre-line for an open is a HOLDING line, never an
# acknowledgement. The old pool mixed in success claims ('{site} — done.',
# 'It is up.', 'Done, sir.', 'Consider it done.') that stacked onto the
# post-confirmation — "YouTube — done. YouTube, open." (seq 289) and
# "It is up. Brave is open." (seq 375). The pre is spoken BEFORE the open
# even runs, so a completion claim there is also premature. The post
# (_CONFIRM / _APP_CONFIRM / _SEARCH_CONFIRM) delivers the single ack.
# Butler register (JARVIS Prompt Pack, Prompt 2): short, dry, "sir" where a
# butler puts it, no service voice, no exclamation marks, no markdown.
_OPENING = [
    'One moment.',
    'Right away.',
    'Very good.',
    'Bringing up {site}.',
    'Pulling up {site}.',
    'Of course.',
    '{site}, coming up.',
    'Fetching {site}.',
]

_CONFIRM = [
    '{site} is open, sir.',
    '{site} is open.',
    'In front of you, sir.',
    '{site}, as requested.',
    'There, sir.',
    '{site} is on your screen.',
    'It is in front of you.',
    '{site}, sir. Try not to lose it.',
]

_SEARCH_OPENING = [
    'Right away.',
    'Searching now.',
    'Asking {site}.',
    'One moment.',
    'Looking into it.',
    'Consulting {site}.',
]

# Round 4: the address-bar fallback pool. When the outcome is a WEB
# SEARCH the confirmation must be search-flavoured — never "X is open"
# (Log A seq 129/130: "open Codex" searched Google yet spoke "codex is
# up. codex is open."). This pool is deliberately distinct from _CONFIRM.
_SEARCH_CONFIRM = [
    'The results for {query} are on your screen, sir.',
    'Here is what {site} has on {query}, sir.',
    '{site} has a few opinions on {query}, sir.',
    'The {query} results are up, sir.',
    '{query} is on your screen, sir. Results, at least.',
    'Results for {query}, sir. Mostly relevant, I expect.',
    'There we are, sir. {query}, according to {site}.',
    'Searched, sir. The {query} results are in front of you.',
    'Here are the results for {query}, sir.',
    'The search for {query} is in front of you, sir.',
    '{site} has come back on {query}, sir.',
    'Done, sir. {query}, as {site} sees it.',
    'Your {query} results, sir.',
    'There you are, sir. Everything {site} knows about {query}.',
    'The {query} page is ready, sir. Read at your leisure.',
    '{site} has delivered on {query}, sir.',
    'Results on {query}, sir. Take them with salt.',
    'That search is on your screen, sir.',
    'Found plenty on {query}, sir.',
    'The {query} search is done, sir.',
    'Everything on {query}, sir, courtesy of {site}.',
]

# "open X" when X is not installed: the web search is a fallback and the
# line says so, instead of pretending something opened.
_OPEN_FALLBACK = [
    "{query} isn't installed here, sir, so the web has it instead.",
    "No {query} on this machine, sir. The search results are up instead.",
    "I couldn't find {query} among your apps, sir. Here it is on the web.",
    "{query} isn't an app I can find, sir. The web, then.",
]

_PLAY_POPULAR_OPENING = [
    'Consulting the charts.',
    'The popular choice, then.',
    'Whatever everyone else is listening to.',
    'Right away.',
    'The charts. One moment.',
    'Trending it is. Brace yourself.',
]

_PLAY_OPENING = [
    'Finding {query}.',
    'Cueing {query}.',
    'Right away.',
    'Looking for {query}.',
    'One moment.',
    '{query}, coming up.',
]

_PLAY_CONFIRM = [
    'Now playing {query}, sir.',
    '{query} is playing, sir.',
    'Here is {query}, sir.',
    'Playing {query}, sir.',
    'On now, sir. {query}.',
    '{query}, sir. Volume is your department.',
]

# For "play <link>" — never echo the URL or the video title back; the user
# already knows what they asked for.
_PLAY_URL_CONFIRM = [
    'Playing, sir.',
    'It is playing.',
    'On, sir.',
    'Playing.',
    'There it goes, sir.',
]

# "play X" that could not be resolved to a single video. Honest failure:
# a results page is not "playing", so we say so instead of opening one.
_PLAY_FAILED = [
    "I couldn't pin that to one video, sir.",
    'Nothing playable came back, sir.',
    "That didn't resolve to a track, sir.",
    'No playable match, sir.',
    "I couldn't find it to play, sir.",
]

_PLAY_SEARCHED_CONFIRM = [
    'No single video stood out, sir. The {query} results are in front of you.',
    'YouTube would not commit, sir. The {query} results are showing.',
    'Several candidates, sir. The {query} results are yours to choose from.',
    'Nothing definitive, sir. The search page is up.',
]

_FAILED = [
    '{site} refused to open, sir.',
    'That failed, sir.',
    '{site} did not open.',
    '{site} declined, sir.',
    '{site} would not open.',
]

_KNOWLEDGE_OPENING = [
    'One moment.',
    'Consulting the encyclopedia.',
    'Looking it up.',
    'Checking the record.',
    'Right away.',
]

_KNOWLEDGE_MISSING = [
    "The encyclopedia has nothing on {query}, sir.",
    "Wikipedia drew a blank on {query}, sir.",
    "No record of {query}, sir. Try it another way.",
    "{query} has escaped the encyclopedists, sir.",
]

_KNOWLEDGE_FAILED = [
    "Wikipedia isn't answering, sir.",
    "The lookup died on the way, sir. The network, presumably.",
    "I couldn't reach the encyclopedia, sir.",
    "The reference desk is unreachable, sir.",
]

_APP_OPENING = [
    'Starting {app}.',
    'Right away.',
    'Opening {app}.',
    'One moment.',
    'Very good.',
    'Waking {app}.',
]

_APP_CONFIRM = [
    '{app} is open, sir.',
    '{app} is up and running, sir.',
    '{app} is in front of you, sir.',
    'There we are, sir. {app}.',
    '{app} is ready when you are, sir.',
    '{app}, as requested, sir.',
]

_APP_MISSING = [
    '{app} is not on this machine, sir.',
    'There is no {app} here, sir. I looked.',
    "{app} isn't installed, sir.",
    'No {app} on this machine, sir.',
]

_CLOSING = [
    'Closing {app}.',
    'Showing {app} out.',
    'Asking {app} to leave.',
    'Closing {app}. It may want to save first.',
    'Right away.',
]

_KILL_OPENING = [
    'Closing {app}. Gracefully, which is the only way I close things.',
    '{app} will be asked to leave. Nobody is killed here.',
    'Closing {app} politely. It may save its work.',
    'A graceful close for {app}, not an execution.',
]

_KILL_DONE = [
    '{app} is closed, sir.',
    '{app} has gone, sir. Quietly.',
    'Closed, sir. {app} went without a fuss.',
    '{app} is out, sir.',
]

_APP_CLOSE_MISSING = [
    "{app} isn't running, sir.",
    '{app} was never open, sir.',
    'There is no {app} window, sir.',
    '{app} had already gone, sir.',
]

# ---- ownership undo pools (turn-15) — command voice, zero tokens --------
_UNDO_OPENING = [
    'Of course.',
    'Tidying up.',
    'Right away.',
    'One moment.',
]

_UNDO_CONFIRM = [
    'Closed, sir.',
    'Gone, sir.',
    'Done. Out of your way, sir.',
    'It is closed, sir.',
    'Put away, sir.',
]

_UNDO_BATCH_CONFIRM = [
    "All tidied away, sir.",
    "Cleared, sir. Your own windows are just as you left them.",
    "That's the lot closed, sir.",
    "Done, sir. A clean desk again.",
    "All put away, sir.",
]

_UNDO_EMPTY = [
    "There's nothing of mine left open, sir.",
    "Nothing to tidy, sir.",
    "The desk is already clear, sir.",
    "Nothing to undo, sir.",
]

_UNDO_YOURS = [
    "You opened that one yourself, sir. I'd rather not shut it on you.",
    "That's one of yours, sir. Say the word and I'll close it by name.",
    "I'll leave that one to you, sir. It was yours before I arrived.",
    "That window is yours, sir. Name it and I will close it.",
]

_UNDO_GONE = [
    "Already gone, sir.",
    "It was already closed, sir.",
    "You beat me to it, sir.",
    "That window had already gone, sir.",
]

# Round 5 (§6): the TRUTH about a handle-less close. The old lines blamed
# "this machine" / "your machine" — wrong: the user's PC IS the machine
# Shadow runs on (owner report, seq 130/167/305/391). The real reason is
# ownership: the open reused the user's browser window as a tab, and a
# user's window is never Shadow's to close. open.own_window (config.json)
# makes Shadow open its own closable window instead.
_UNDO_HANDLE = [
    "I couldn't find that tab to close it, sir. It may already be behind another one.",
    'That one has slipped my grip, sir. Its window is no longer in front.',
    "I can't reach that tab, sir. Bring its window forward and I'll try again.",
    'The tab is out of my reach, sir. Turn on own window in the settings and I can always close mine.',
]

_CLOSE_OK = [
    "{app} is closed, sir.",
    "{app} has been shown out, sir.",
    "{app} is shut, sir.",
    "{app} left quietly, sir.",
    "{app} is gone, sir.",
    "Closed, sir. {app} went without a fuss.",
]

# "I'll check, sir." — spoken before a live lookup (weather, news, prices).
_CHECK_ACK = [
    "I'll check, sir.",
    "Let me look, sir.",
    "One moment, sir. Checking.",
    "Looking now, sir.",
]


def check_ack() -> str:
    return _draw("_CHECK_ACK", _CHECK_ACK)


# Spoken in VOX when the brain is still thinking (no words after ~1 s).
_THINK_FILLER = [
    "One moment, sir.",
    "Just a moment, sir.",
    "Bear with me, sir.",
    "Give me a second, sir.",
    "Working on it, sir.",
    "Let me see, sir.",
    "A moment's thought, sir.",
]


def think_filler() -> str:
    return _draw("_THINK_FILLER", _THINK_FILLER)

# ---- Playwright tab-task pools (turn-16) — command voice ----
_TABTASK_OPENING = [
    'Looking at my browser.',
    'Counting the tabs.',
    'One moment.',
    'Checking the tabs.',
]

_BRIDGE_DOWN = [
    "My browser isn't running on this machine, sir.",
    "There is no browser of mine here, sir. That needs your desktop.",
    "No browser bridge here, sir.",
    "That only works on your machine, sir.",
]

_TAB_NOT_OPEN = [
    "No such tab in my browser, sir.",
    "Nothing like that is open, sir.",
    "There is no tab by that name, sir.",
    "No matching tab, sir.",
]

_TAB_CLOSE_CONFIRM = [
    "Closed, sir. The rest are untouched.",
    "That tab is gone, sir.",
    "Tab closed.",
    "Closed, sir. One tab, nothing else.",
    "Gone, sir.",
]

_TAB_PEEK_FAIL = [
    "The screenshot failed, sir. I won't guess at it.",
    "Nothing came back from that tab, sir.",
    "The tab wouldn't show itself, sir. It may still be loading.",
    "No picture, sir, so no description.",
]



_TIME_TEMPLATES = [
    "It's {value}, sir.",
    "{value}, sir.",
    "The time is {value}.",
    "{value}. Later than you think, sir.",
]

_DATE_TEMPLATES = [
    "Today is {value}, sir.",
    "It's {value}, sir.",
    "{value}, sir.",
    "The date is {value}.",
]

_WEATHER_TEMPLATES = [
    "It's {value} in {place}, sir.",
    "{value} in {place}, sir.",
    "{place} reports {value}.",
    "Currently {value} in {place}, sir.",
]

_WEATHER_OPENING = [
    'Checking the weather.',
    'One moment.',
    'The forecast, one moment.',
    'Looking outside, figuratively.',
]

_WEATHER_FAILED = [
    "The weather service isn't answering, sir.",
    "I couldn't reach the forecast, sir. The network, presumably.",
    "No weather data, sir.",
    "The forecast is unreachable at the moment, sir.",
]

# Non-repeating draw: shuffle-bag per pool. Every line plays once before any
# repeat; reshuffled when exhausted, and a fresh bag never opens with the
# line spoken last (hearing the same dry line twice kills the character).
_bags: dict[str, list[str]] = {}
_last_drawn: dict[str, str] = {}
_bag_lock = threading.Lock()


def _draw(pool_name: str, pool: list[str]) -> str:
    with _bag_lock:
        bag = _bags.get(pool_name)
        if not bag:
            bag = random.sample(pool, len(pool))
            last = _last_drawn.get(pool_name)
            if len(bag) > 1 and bag[-1] == last:
                bag[0], bag[-1] = bag[-1], bag[0]
            _bags[pool_name] = bag
        line = bag.pop()
        _last_drawn[pool_name] = line
        return line


def _fill(template: str, **fields: str) -> str:
    out = template
    for key, value in fields.items():
        out = out.replace("{" + key + "}", str(value or ""))
    # A field that wasn't supplied (or came in empty) must never be read
    # aloud as "{site}" — fall back to a neutral word.
    out = re.sub(r"\{[a-z_]+\}", "it", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    return out[:1].upper() + out[1:]


# --------------------------------------------------------------------------
# Matching


class QuickCommand:
    """A resolved instant command (no LLM involved)."""

    __slots__ = ("kind", "site", "site_label", "url", "query", "search_engine", "scope",
                 "question")

    def __init__(self, kind: str, *, site: str = "", site_label: str = "",
                 url: str = "", query: str = "", search_engine: str = "",
                 scope: str = "one", question: bool = False) -> None:
        self.kind = kind              # open | search | play_popular | play | youtube_search
        self.site = site
        self.site_label = site_label
        self.url = url
        self.query = query
        self.search_engine = search_engine
        self.scope = scope            # close_last: one | batch | name
        self.question = question      # asked as "who/what is ...", not a command

    @property
    def subject(self) -> str:
        """What the confirmations talk about."""
        if self.kind in ("open_app", "close_app"):
            return self.site_label  # app display name rides in site_label
        if self.kind in ("search", "knowledge"):
            return self.query or self.site_label
        if self.kind in ("play", "play_popular"):
            return self.query or "your music"
        return self.site_label


def _clean_target(raw: str) -> str:
    return re.sub(r"\s+", " ", (raw or "").strip()).strip(".,!?").lower()


_app_query_mod: list[Any] = []


def _app_query():
    """Lazy handle on Tools/App-Query (allowlisted launch/graceful close)."""
    if _app_query_mod:
        return _app_query_mod[0]
    try:
        root = _P(__file__).resolve().parent.parent
        path = str(root / "Tools" / "App-Query")
        if path not in sys.path:
            sys.path.insert(0, path)
        import app_query as aq

        _app_query_mod.append(aq)
        return aq
    except Exception:
        return None


def match(text: str) -> QuickCommand | None:
    """Return a QuickCommand when the text is an unambiguous imperative.

    Anything questionable returns None and the request flows to the LLM as
    usual — this path must never swallow a real conversation.
    """
    raw = (text or "").strip()
    if not raw or len(raw) > 120:
        return None
    # Questions / negations are conversation — never hijack them.
    # A '?' that is part of a URL is NOT a question: "play
    # https://www.youtube.com/watch?v=ID" contains one, and the old check
    # bailed on any '?' at all, silently dropping every watch?v= link and
    # letting it fall through to the LLM.
    _has_url = bool(_URL_IN_TEXT_RE.search(raw))
    if not _has_url:
        if raw.rstrip(".!?").lower().rstrip().endswith(("?",)) or "?" in raw:
            return None
    if re.search(r"\b(why|how come|what if|should|could you tell|do you think|would you say)\b", raw, re.IGNORECASE):
        return None

    # ---- anaphora undo: "close that" / "no need" — MY last open (turn-15)
    norm = re.sub(r"\s+", " ", _strip_filler(raw)).strip(" ,.!?").lower()
    if norm in _UNDO_ONE_PHRASES:
        return QuickCommand("close_last", site="last", site_label="my last open", scope="one")
    if norm in _UNDO_BATCH_PHRASES:
        return QuickCommand("close_last", site="batch", site_label="my last batch", scope="batch")

    # ---- open <site>  ("open spotify APP" belongs to the desktop apps below)
    m = _OPEN_RE.match(raw)
    if m and not re.search(r"\bapp\b", raw, re.IGNORECASE):
        target = _clean_target(m.group("target"))
        target = re.sub(r"^(the|my|a|an)\s+", "", target)
        # "open a new tab" and friends are not site opens — let the LLM/tool path decide
        if target in {"new tab", "a new tab", "tab", "window", "new window", "browser"}:
            return None  # "chrome" graduated to the desktop-app allowlist below
        hit = SITES.get(target)
        if hit:
            return QuickCommand("open", site=target, site_label=hit[0], url=hit[1])
        # "open youtube music" style — prefix match on a known site
        for key, val in SITES.items():
            if target.startswith(key + " ") or target.startswith(key + "'s"):
                return QuickCommand("open", site=key, site_label=val[0], url=val[1])
        # not a known site: any explicit domain opens directly — the smart
        # layer is NOT limited to the hard-coded list ("open mydev.io").
        if _DOMAIN_RE.match(target):
            return QuickCommand("open", site=target, site_label=target, url=f"https://{target}")
        # a single unknown word: the desktop-app allowlist gets first say
        # ("open chrome" is an app), otherwise it behaves like typing the
        # word in Chrome's address bar — the browser lands on the search.
        if " " not in target and len(target) > 2:
            aq = _app_query()
            if aq is not None:
                key = aq.resolve(target)
                if key:
                    return QuickCommand("open_app", site=key,
                                         site_label=aq.APPS[key]["display"])
            return QuickCommand("open", site=target, site_label=target,
                                 url=f"https://www.google.com/search?q={quote_plus(target)}",
                                 search_engine="address_bar")
        # not a site: fall through — the desktop-app allowlist gets its turn
        pass

    # ---- open/close <app> — desktop apps (allowlist; SITES win on ties,
    # "open spotify" → web, "open spotify app" → the desktop app)
    m = _APP_OPEN_RE.match(raw)
    if m:
        name = _clean_app_name(m.group("name"))
        if name and name not in {"new tab", "tab", "window"}:
            aq = _app_query()
            if aq is not None:
                key = aq.resolve(name)
                if key:
                    return QuickCommand("open_app", site=key, site_label=aq.APPS[key]["display"])
        return None

    # ---- Playwright tab tasks (turn-16): Shadow-browser facts ----
    if _TABS_COUNT_RE.match(raw) or _TABS_LIST_RE.match(raw):
        return QuickCommand("tabs_count", site="tabs", site_label="the tab list")
    m = _TAB_PEEK_RE.match(raw) or _TAB_PEEK_SEE_RE.match(raw)
    if m:
        target = (m.groupdict().get("target") or "").strip().strip(".,!?").lower()
        if target in {"", "that", "this", "the", "current", "active", "my"}:
            target = ""
        return QuickCommand("tab_peek", site=target or "active", site_label="the tab",
                            query=target)
    m = _TAB_CLOSE_WHERE_RE.match(raw)
    if m:
        desc = _strip_close_desc(m.group("desc"))
        cand = _close_tab_candidate(desc)
        aq0 = _app_query()
        if not (aq0 is not None and cand and aq0.resolve(cand)):
            if cand:
                return QuickCommand("tab_close_ref", site=cand, site_label=cand, query=cand)
            if desc:
                return QuickCommand("tab_close_smart", site="tab", site_label="the tab",
                                    query=desc)
    m = _TAB_CLOSE_NAME_RE.match(raw)
    if m:
        name = (m.group("name") or "").strip().strip(".,!?").lower()
        aq0 = _app_query()
        if (name and name not in _TAB_STOPWORDS
                and not (aq0 is not None and aq0.resolve(name))):
            cand = _close_tab_candidate(name)
            if cand:
                return QuickCommand("tab_close_ref", site=cand, site_label=cand, query=cand)
            return QuickCommand("tab_close_smart", site=name, site_label=name, query=name)

    m = _APP_CLOSE_RE.match(raw)
    if m:
        name = _clean_app_name(m.group("name"))
        if not name:
            return None  # "close everything" is never done by reflex — the brain answers
        verb = m.group("verb").lower()
        # anaphora first: "close that tab" → what I opened, never user windows
        if name in _UNDO_ONE_NOUNS:
            return QuickCommand("close_last", site="last", site_label="my last open", scope="one")
        if name in _UNDO_BATCH_NOUNS:
            return QuickCommand("close_last", site="batch", site_label="my last batch", scope="batch")
        # ownership: a name in MY ledger is closed surgically — the user's
        # identical tab next to it is unreachable by construction
        mine = open_ledger.ledger.find(name)
        if mine is not None:
            return QuickCommand("close_last", site=name, site_label=mine.label, scope="name")
        aq = _app_query()
        if aq is not None:
            key = aq.resolve(name)
            if key:
                return QuickCommand("close_app", site=key, site_label=aq.APPS[key]["display"],
                                     search_engine="kill" if verb in _KILL_VERBS else "")
        # a known site I did NOT open → deterministic refusal, zero tokens:
        # I close what I opened; the user's own tab predates me
        if name in SITES or _DOMAIN_RE.match(name) or any(
                key_ in name.split() for key_ in SITES):
            return QuickCommand("close_last", site=name, site_label=name, scope="name")
        return None

    # ---- time / date — pure local clock, zero network
    if _TIME_RE.match(raw):
        return QuickCommand("time", site="clock", site_label="the clock")
    if _DATE_RE.match(raw):
        return QuickCommand("date", site="calendar", site_label="the calendar")

    # ---- weather / forecast — free public service, no key, no LLM
    m = _FORECAST_RE.match(raw)
    if m:
        place = _clean_target(m.group("place") or "")
        return QuickCommand("weather", query=place, site="weather", site_label="the forecast",
                             url="https://wttr.in/" + urllib.parse.quote(place) if place else "https://wttr.in/")
    m = _WEATHER_RE.match(raw)
    if m:
        place = _clean_target(m.group("place") or "")
        return QuickCommand("weather", query=place, site="weather", site_label="the weather")

    # ---- who/what is <topic> — instant Wikipedia summary (no LLM)
    m = _KNOWLEDGE_RE.match(raw)
    if m:
        query = _clean_target(m.group("query"))
        if not query or len(query) > 80:
            return None
        # Personal / deictic questions are conversation — the brain answers.
        if _KNOWLEDGE_STOP.search(query):
            return None
        return QuickCommand("knowledge", query=query, search_engine="wikipedia",
                            site="wikipedia", site_label="Wikipedia", question=True)

    # ---- play ...
    m = _PLAY_RE.match(raw)
    if m:
        # A pasted link must NOT go through _clean_target: that lowercases,
        # and YouTube video IDs are case-sensitive (…?v=XNv-2O7kLDE ≠
        # …?v=xnv-2o7klde), so the link would resolve to the wrong video.
        raw_query = (m.group("query") or "").strip()
        if _URL_IN_TEXT_RE.fullmatch(raw_query):
            return QuickCommand("play", query=raw_query, site="youtube",
                                site_label="YouTube")
        query = _clean_target(raw_query)
        if not query:
            return None
        if _POPULAR_RE.search(query) or query in {
            "something good", "something nice", "music", "songs", "song",
            "good music", "nice music", "good songs", "nice songs",
            "something good music", "some music", "a song", "beats",
        }:
            return QuickCommand("play_popular", query=query, site="youtube",
                                site_label="YouTube",
                                url="https://www.youtube.com/results?search_query="
                                    + urllib.parse.quote_plus(query) + "&sp=CAMSAhAB")  # view count sorted
        return QuickCommand("play", query=query, site="youtube", site_label="YouTube")

    # ---- <engine> search <q> / search <q> on <engine> / plain "search for X"
    for pattern_no, pattern in enumerate(_SEARCH_PATTERNS):
        m = pattern.match(raw)
        if m:
            gd = m.groupdict()
            engine = _clean_target(gd.get("engine") or "")
            query = _clean_target(gd.get("query") or "")
            kw = (gd.get("kw") or "").strip().lower()
            if not query:
                continue
            # Bare "wikipedia X" asks FOR the answer, not a results page.
            # (Only the "<engine> X" grammar — "search … on wikipedia" is
            # always a search, it says so in the sentence.)
            if pattern_no == 0 and engine in {"wikipedia", "wiki"} and not kw:
                return QuickCommand("knowledge", query=query, search_engine="wikipedia",
                                    site="wikipedia", site_label="Wikipedia")
            # Plain "search X" (no engine) routes to Google.
            engine_key = engine or "google"
            label, url_tmpl = _ENGINES.get(engine_key, _ENGINES["google"])
            kind = "youtube_search" if engine_key == "youtube" else "search"
            return QuickCommand(kind, query=query, search_engine=engine_key,
                                site=engine_key, site_label=label,
                                url=url_tmpl.format(q=urllib.parse.quote_plus(query)))
    return None


# --------------------------------------------------------------------------
# Execution — the BUILT-IN browser tool only (no external automation
# libraries anywhere in the project, by owner decision 2026-09-23).
# Returns (pre_line, post_line, ok, result).


def _browser() -> tuple[Any, Any]:
    import sys as _sys
    from pathlib import Path as _P

    root = _P(__file__).resolve().parent.parent
    _sys.path.insert(0, str(root / "Tools" / "Browser-Query"))
    import browser_query as bq

    return bq, bq.perform


def _split_on_verbs(tokens: list[str]) -> list[list[str]]:
    """Cut a token stream into task parts at verb positions. A glued
    engine+verb pair ("google search") heads its own part; the same pair
    mid-stream CUTS there ("close firefox | google search cow")."""
    parts: list[list[str]] = []
    start = 0
    i = 0
    while i < len(tokens):
        clean = tokens[i].strip(".,!?").lower()
        prev = tokens[i - 1].strip(".,!?").lower() if i > 0 else ""
        if clean in _VERBS:
            glued = prev in _ENGINE_BEFORE_VERB and clean == _ENGINE_BEFORE_VERB[prev]
            if prev in _COPULA:
                i += 1  # "where x.com is open" — a state, not a task boundary
                continue
            if i == start or (glued and i - 1 == start):
                i += 1  # verb (or its glued pair) heads the current part
                continue
            cut = i - 1 if glued else i
            if cut > start:
                parts.append(tokens[start:cut])
            start = cut
        i += 1
    parts.append(tokens[start:])
    return parts


def _segment_commands(segment: str) -> list[QuickCommand]:
    """All quick commands inside ONE connector-free segment. Free word
    order: "youtube open" is reordered to "open youtube"."""
    tokens = segment.strip().split()
    if not tokens:
        return []
    parts = _split_on_verbs(tokens)
    # a leading verb-less part is the TARGET of the next part ("youtube open")
    merged: list[list[str]] = []
    pending: list[str] = []
    for part in parts:
        has_verb = any(
            tok.strip(".,!?").lower() in _VERBS
            and not (k > 0 and part[k - 1].strip(".,!?").lower() in _ENGINE_BEFORE_VERB
                     and tok.strip(".,!?").lower() == _ENGINE_BEFORE_VERB[part[k - 1].strip(".,!?").lower()])
            and not (k > 0 and part[k - 1].strip(".,!?").lower() in _COPULA)
            for k, tok in enumerate(part)
        )
        if has_verb:
            merged.append(pending + part if pending else part)
            pending = []
        else:
            pending = pending + part  # accumulates into the next verb part
    if pending:
        merged.append(pending)  # trailing target words — match() will judge

    commands: list[QuickCommand] = []
    for part in merged:
        verb_at = 0
        for k, tok in enumerate(part):
            clean = tok.strip(".,!?").lower()
            prev = part[k - 1].strip(".,!?").lower() if k > 0 else ""
            if (clean in _VERBS
                    and not (prev in _ENGINE_BEFORE_VERB and clean == _ENGINE_BEFORE_VERB[prev])
                    and prev not in _COPULA):
                verb_at = k
                break
        verb = part[verb_at].strip(".,!?").lower() if part else ""
        tail = part[verb_at + 1:]
        # Shared-verb noun lists: "close vlc notepad", "open chrome spotify" —
        # ONLY for app-ish verbs and when EVERY tail token resolves on its
        # own (never splits titles like "shape of you" or search queries).
        if verb in {"open", "close", "quit", "exit", "kill", "terminate", "launch", "start"} and len(tail) >= 2:
            resolved = _resolve_noun_list(tail, verb)
            if resolved is not None:
                commands.extend(resolved)
                continue
        ordered = [part[verb_at]] + part[:verb_at] + part[verb_at + 1:] if verb_at > 0 else part
        cmd = match(" ".join(ordered).strip(" ,.!?"))
        if cmd is not None:
            commands.append(cmd)
    return commands


def _resolve_noun_list(tail: list[str], verb: str) -> list[QuickCommand] | None:
    """One command per tail noun when ALL resolve (apps, sites, domains).
    None when any fails — the phrase is then judged as a whole. The
    caller's verb decides the kind (open… vs close-family)."""
    aq = _app_query()
    close_family = verb in {"close", "quit", "exit", "kill", "terminate"}
    commands: list[QuickCommand] = []
    for tok in tail:
        noun = _clean_app_name(tok)
        if not noun:
            return None
        key = aq.resolve(noun) if aq else None
        if key:
            commands.append(QuickCommand(
                "close_app" if close_family else "open_app",
                site=key, site_label=aq.APPS[key]["display"],
                search_engine="kill" if verb in _KILL_VERBS else ""))
            continue
        if not close_family:
            hit = SITES.get(noun)
            if hit:
                commands.append(QuickCommand("open", site=noun, site_label=hit[0], url=hit[1]))
                continue
            if _DOMAIN_RE.match(noun):
                commands.append(QuickCommand("open", site=noun, site_label=noun, url=f"https://{noun}"))
                continue
        return None
    return commands


def parse_multi(text: str) -> list[QuickCommand]:
    """The smart layer's front door: ONE sentence → MANY commands.

    "open youtube for me" → open youtube ("for me" politeness → spoken
    lines say "for you, sir"). "open youtube close firefox google search
    cow" → three tasks in one breath. Returns [] when nothing here is
    confidently a quick command (the request flows to the LLM)."""
    raw = (text or "").strip()
    if not raw or len(raw) > 200 or "?" in raw:
        return []
    if re.search(r"\b(why|how come|what if|should|do you think)\b", raw, re.IGNORECASE):
        return []
    commands: list[QuickCommand] = []
    last_verb = ""
    for part in _TASK_SPLIT_RE.split(raw):
        part = _strip_filler(part)
        if not part:
            continue
        got = _segment_commands(part)
        if not got and last_verb and last_verb in {"open", "close", "quit", "exit",
                                                    "kill", "terminate", "launch", "start", "search"}:
            # verb-less continuation inherits the previous verb:
            # "open chrome and spotify" → "open spotify". Inside a list the
            # APP allowlist gets first say (same rule as noun lists).
            if last_verb in {"open", "close", "quit", "exit", "kill", "terminate", "launch", "start"}:
                aq = _app_query()
                key = aq.resolve(_clean_app_name(part)) if aq else None
                if key and _clean_app_name(part):
                    got = [QuickCommand(
                        "close_app" if last_verb in {"close", "quit", "exit", "kill", "terminate"} else "open_app",
                        site=key, site_label=aq.APPS[key]["display"],
                        search_engine="kill" if last_verb in _KILL_VERBS else "")]
            if not got:
                got = _segment_commands(f"{last_verb} {part}")
        if not got:
            return []  # an unresolvable fragment → the whole sentence goes to the LLM
        commands.extend(got)
        last_verb = _segment_verb(part) or last_verb
    seen: set[tuple] = set()
    unique: list[QuickCommand] = []
    for cmd in commands:
        sig = (cmd.kind, cmd.site, cmd.url, cmd.query)
        if sig not in seen:
            seen.add(sig)
            unique.append(cmd)
    return unique


def _strip_filler(part: str) -> str:
    """Drop head/tail politeness tokens: 'please open youtube for me' →
    'open youtube' (both inside regexes and between task splits)."""
    tokens = [t for t in (part or "").strip().split() if t]
    while tokens and " ".join(tokens[-1:]).lower().strip(".,!?") in _TAIL_FILLER:
        tokens.pop()
    while tokens and tokens[0].lower().strip(".,!?") in _HEAD_FILLER:
        tokens.pop(0)
    return " ".join(tokens).strip(" ,.!?")


def _segment_verb(part: str) -> str:
    for tok in part.split():
        clean = tok.strip(".,!?").lower()
        if clean in _VERBS:
            return clean
    return ""


def _wiki_summary(query: str, sentences: int = 2, max_chars: int = 340) -> tuple[str, str]:
    """(spoken_summary, error_kind) from Wikipedia's public REST API.

    Returns ("", "not_found") when the topic has no entry and ("", "error…")
    on network failure — the caller speaks an honest prerecorded line."""
    slug = urllib.parse.quote((query or "").strip().replace(" ", "_"), safe="")
    if not slug:
        return "", "empty"
    url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        )
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as http_err:
            return "", "not_found" if http_err.code == 404 else f"error: HTTP {http_err.code}"
    except Exception as exc:  # noqa: BLE001 — honest failure, never a crash
        return "", f"error: {type(exc).__name__}"
    if data.get("missing") or str(data.get("type", "")).endswith("not_found"):
        return "", "not_found"
    text = str(data.get("extract") or "").strip()
    if not text:
        return "", "not_found"
    parts = [p.strip() for p in text.split(". ") if p.strip()]
    # split(". ") strips the periods — restore them so packing joins real
    # sentences ("A. B." not "A B").
    for i, part in enumerate(parts):
        if not part.endswith((".", "!", "?")):
            parts[i] = part + "."
    # Round 5 (§9): pack WHOLE sentences up to max_chars. The old hard cut
    # at a space could land mid-number ("US$1…" — owner's run seq 427/441)
    # and its trailing "…" was READ ALOUD by TTS. A sentence boundary can
    # never truncate a number, and nothing is appended when cutting there.
    short = ""
    for part in parts[:sentences]:
        candidate = f"{short} {part}".strip() if short else part
        if len(candidate) > max_chars:
            break
        short = candidate
    if not short and parts:
        # Even ONE sentence is too long: keep its head up to the last
        # clause mark before the budget — still no ellipsis, never
        # mid-number (numbers contain no clause marks).
        head = parts[0][:max_chars]
        for mark in (", ", "; ", ": ", " — ", " - "):
            if mark in head:
                head = head.rsplit(mark, 1)[0]
                break
        short = head.rstrip(",;: ")
    return short, ""


_WTTR_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def _weather_now(place: str) -> tuple[str, str, bool]:
    """(spoken_value, display_place, ok) from wttr.in's free JSON — no key,
    no account, place defaults to the network's own geolocation."""
    slug = urllib.parse.quote(place) if place else ""
    url = f"https://wttr.in/{slug}?format=j1"
    try:
        req = urllib.request.Request(url, headers=_WTTR_UA)
        with urllib.request.urlopen(req, timeout=7) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return "", "", False
    try:
        cur = data["current_condition"][0]
        desc = str(cur["weatherDesc"][0]["value"]).strip()
        temp_c = int(cur.get("temp_C", "?"))
        feels_c = int(cur.get("FeelsLikeC", temp_c))
        area = (data.get("nearest_area") or [{}])[0]
        where = (place or str((area.get("areaName") or [{"value": "your area"}])[0].get("value", "your area"))).strip().title()
        value = f"{temp_c} degrees and {desc.lower()}"
        if feels_c != temp_c:
            value += f", feeling like {feels_c}"
        return value, where, True
    except Exception:
        return "", "", False


def _time_value() -> str:
    now = _datetime.datetime.now()
    hour = now.strftime("%I").lstrip("0")
    minute = now.strftime("%M")
    h = now.hour
    daypart = "in the morning" if 5 <= h < 12 else "in the afternoon" if 12 <= h < 17 else "in the evening" if 17 <= h < 21 else "at night"
    return f"{hour}:{minute} {daypart}"


def _date_value() -> str:
    return _datetime.datetime.now().strftime("%A, %d %B %Y").lstrip("0").replace(" 0", " ")


_TITLE_NOISE = re.compile(
    r"[\(\[][^\)\]]*(official|video|audio|lyric|lyrics|hd|4k|full|song|visuali[sz]er|mv)[^\)\]]*[\)\]]",
    re.I)


def _clean_title(title: str) -> str:
    """A YouTube title fit to be said aloud: cut at "|" / "//" / " - Topic",
    drop "(Official Video)" style tags and hashtags, keep it short. Returns
    "" when nothing sayable is left (a title in a script TTS can't read)."""
    t = re.split(r"\s*(?:\||//|\u2016|\uff5c)\s*", title or "")[0]
    t = _TITLE_NOISE.sub("", t)
    t = re.sub(r"#\S+", "", t)
    t = re.sub(r"\s+(?:ft\.?|feat\.?)\s.*$", "", t, flags=re.I)
    t = "".join(ch for ch in t if ord(ch) < 0x0250 or ch in "\u2019")
    t = re.sub(r"[\"“”]", "", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" -:,.")
    words = t.split()
    if len(words) > 7:
        t = " ".join(words[:7])
    return t if sum(ch.isalpha() for ch in t) >= 3 else ""


def opening_line(cmd: QuickCommand) -> str:
    """The instant reply — spoken BEFORE any browser action runs."""
    fields = {"site": cmd.site_label, "query": cmd.subject,
              "app": cmd.site_label, "value": "", "place": cmd.query}
    if cmd.kind in ("play", "play_popular") and cmd.query:
        # spoken polish: "justin bieber song" → "Justin Bieber's songs"
        artist = _ARTIST_SONG_RE.match(cmd.query)
        if artist and not _POSSESSIVE_RE.search(cmd.query):
            fields["query"] = artist.group("artist").title() + "'s songs"
        else:
            fields["query"] = cmd.query[0].upper() + cmd.query[1:]
    if cmd.kind == "open":
        return _fill(_draw("opening", _OPENING), **fields)
    if cmd.kind in ("search", "youtube_search"):
        return _fill(_draw("search_opening", _SEARCH_OPENING), **fields)
    if cmd.kind == "play_popular":
        return _fill(_draw("play_popular", _PLAY_POPULAR_OPENING), **fields)
    if cmd.kind == "knowledge":
        return _fill(_draw("knowledge_opening", _KNOWLEDGE_OPENING), **fields)
    if cmd.kind == "close_last":
        return _fill(_draw("undo_opening", _UNDO_OPENING), **fields)
    if cmd.kind in ("tabs_count", "tab_peek", "tab_close_ref", "tab_close_smart"):
        return _fill(_draw("tabtask", _TABTASK_OPENING), **fields)
    if cmd.kind == "open_app":
        return _fill(_draw("app_opening", _APP_OPENING), **fields)
    if cmd.kind == "close_app":
        if cmd.search_engine == "kill":
            return _fill(_draw("kill_opening", _KILL_OPENING), **fields)
        return _fill(_draw("closing", _CLOSING), **fields)
    if cmd.kind in ("time", "date"):
        return ""  # the answer itself is instant; an opening would say it twice
    if cmd.kind == "weather":
        return _fill(_draw("weather_open", _WEATHER_OPENING), **fields)
    return _fill(_draw("play_opening", _PLAY_OPENING), **fields)


def _finish_close_last(cmd: QuickCommand, bq: Any, fields: dict) -> tuple[str, bool, dict]:
    """Execute an ownership undo: close MY artifact, never user windows.

    scope "one" → my newest open; "batch" → everything my last sentence
    opened; "name" → my open of that site (a miss on a known site speaks
    the refusal: the user's own tab predates me)."""
    scope = cmd.scope
    if scope == "name":
        entries = open_ledger.ledger.find_all(cmd.site)
        if not entries:
            known = cmd.site in SITES or bool(_DOMAIN_RE.match(cmd.site)) or any(
                key_ in cmd.site.split() for key_ in SITES)
            if known:
                return (_fill(_draw("undo_yours", _UNDO_YOURS), **fields), False,
                        {"ok": False, "reason": "not_mine", "target": cmd.site})
            return (_fill(_draw("undo_empty", _UNDO_EMPTY), **fields), False,
                    {"ok": False, "reason": "empty"})
    elif scope == "batch":
        entries = open_ledger.ledger.latest_batch()
    else:
        only = open_ledger.ledger.latest()
        entries = [only] if only is not None else []
    if not entries:
        return (_fill(_draw("undo_empty", _UNDO_EMPTY), **fields), False,
                {"ok": False, "reason": "empty"})
    aq = _app_query()
    closed = gone = failed = 0
    for entry in entries:
        if entry.kind == "app":
            result = aq.close_graceful(entry.target) if aq is not None else {"ok": False}
            # Round 5 (§6): a system-first launch (round-4/§4) stores the
            # RESOLVED target (exe path or shell:AppsFolder AppID) in the
            # ledger url — when the spoken name is not allowlisted, close
            # by what actually launched.
            if (not result.get("ok")) and aq is not None and getattr(entry, "url", None):
                try:
                    result = aq.close_target(entry.url, getattr(entry, "label", "") or entry.target)
                except Exception:
                    result = {"ok": False}
        elif getattr(entry, "ref", None) is not None and hasattr(bq, "bridge_close_tab"):
            result = bq.bridge_close_tab(entry.ref)  # surgical CDP close
        else:
            try:
                result = bq.close_opened(entry.hwnd)
            except Exception:
                result = {"ok": False, "reason": "error"}
            # A tab in the user's window has no handle, but it still has
            # the title Shadow put there: focus that window and close just
            # its active tab, re-checked after focusing.
            if not result.get("ok") and getattr(entry, "title", "") and \
                    hasattr(bq, "close_tab_by_title"):
                try:
                    result = bq.close_tab_by_title(entry.title)
                except Exception:
                    result = {"ok": False, "reason": "error"}
        if result.get("ok"):
            if result.get("reason") == "already_gone":
                gone += 1
            else:
                closed += 1
            open_ledger.ledger.remove(entry)
        else:
            failed += 1
            # Round 5 (§6): a FAILED close keeps the ledger entry — the
            # open is still Shadow's. Removing it anyway made the next
            # "close <name>" deny ownership ("not in my ledger", seq 326
            # right after the failed close at seq 305).
    if failed and not closed and not gone:
        return (_fill(_draw("undo_handle", _UNDO_HANDLE), **fields), False,
                {"ok": False, "reason": "no_surgical_handle"})
    if gone and not closed and not failed:
        pool, key = _UNDO_GONE, "undo_gone"
    elif scope == "batch":
        pool, key = _UNDO_BATCH_CONFIRM, "undo_batch"
    else:
        pool, key = _UNDO_CONFIRM, "undo_confirm"
    return (_fill(_draw(key, pool), **fields), True,
            {"ok": True, "closed": closed, "gone": gone, "failed": failed})


def _play_line(title: str) -> str:
    """Name what is playing when the title is sayable; otherwise don't."""
    if title:
        return _fill(_draw("play_confirm", _PLAY_CONFIRM), **{"query": title, "site": "YouTube"})
    return _draw("play_url_confirm", _PLAY_URL_CONFIRM)


def _short_title(t: dict) -> str:
    label = (t.get("title") or "").strip()
    if not label:
        url = (t.get("url") or "").lower()
        label = url.split("//")[-1].split("/")[0] or "a blank tab"
    return label[:34] + ("…" if len(label) > 34 else "")


_CONFIG_PATH = _P(__file__).resolve().parents[1] / "config.json"


def _own_window_enabled() -> bool:
    """config.json "open": {"own_window": true} (default false, §6).

    When true, Shadow's web opens use the bridge/own-window path so the
    window is Shadow's — and closable by "close that". Additive: absent
    config keeps the existing tab-in-your-browser behaviour.
    """
    try:
        data = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        return bool((data.get("open") or {}).get("own_window", False))
    except Exception:
        return False


def finish(cmd: QuickCommand, pre: str) -> tuple[str, bool, dict]:
    """Perform the action (built-in browser only); draw the confirmation.

    Returns (confirmation_line, ok, raw_result). The pre line is accepted
    for signature symmetry (it was already spoken)."""
    bq, perform = _browser()
    fields = {"site": cmd.site_label, "query": cmd.subject,
              "app": cmd.site_label, "value": "", "place": cmd.query}

    def _open() -> dict:
        target = cmd.url
        # No play_popular search-page case here any more: "play" resolves to
        # a video and opens that, so this path only ever carries a real URL.
        # Default: reuse the browser the user already has open (a tab in
        # the window on screen — no second browser instance). Trade-off:
        # a tab in the user's window has no handle Shadow may close, so
        # "close that" states that honestly instead of closing a user
        # window. Round 5 (§6) adds config "open": {"own_window": true}
        # for owners who want Shadow's opens in a window of its own — the
        # bridge/own-window path returns a hwnd/ref "close that" CAN close.
        return perform("open_url", url=target, own_window=_own_window_enabled())

    if cmd.kind in ("time", "date"):
        value = _time_value() if cmd.kind == "time" else _date_value()
        pool = _TIME_TEMPLATES if cmd.kind == "time" else _DATE_TEMPLATES
        key = "time_tpl" if cmd.kind == "time" else "date_tpl"
        return _fill(_draw(key, pool), **{"value": value}), True, {"ok": True, "value": value}

    if cmd.kind == "weather":
        value, where, ok = _weather_now(cmd.query)
        if ok:
            answer = _fill(_draw("weather_tpl", _WEATHER_TEMPLATES), **{"value": value, "place": where})
            if cmd.url:  # a forecast request also opens the full sky chart
                try:
                    bq, perform = _browser()
                    perform("open_url", url=cmd.url)
                except Exception:
                    pass
            return answer, True, {"ok": True, "place": where, "value": value}
        return _fill(_draw("weather_failed", _WEATHER_FAILED), **fields), False, {"ok": False, "reason": "weather_unavailable"}

    if cmd.kind == "open_app":
        aq = _app_query()
        if aq is None:
            return "I can't reach the app launcher on this machine, sir.", False, {"ok": False}
        result = aq.launch(cmd.site)
        if result.get("ok"):
            open_ledger.ledger.add("app", cmd.site, cmd.site_label, batch=_batch_id())
            return _fill(_draw("app_confirm", _APP_CONFIRM), **fields), True, result
        if result.get("reason") == "not_installed":
            return _fill(_draw("app_missing", _APP_MISSING), **fields), False, result
        return result.get("message", "That didn't open, sir."), False, result

    if cmd.kind == "close_app":
        aq = _app_query()
        if aq is None:
            return "I can't reach the window manager on this machine, sir.", False, {"ok": False}
        result = aq.close_graceful(cmd.site)
        if result.get("ok"):
            open_ledger.ledger.drop_app(cmd.site)  # the app took my windows with it
        if result.get("ok") and cmd.search_engine == "kill":
            return _fill(_draw("kill_done", _KILL_DONE), **fields), True, result
        if result.get("ok"):
            return _fill(_draw("app_close_ok", _CLOSE_OK), **fields), True, result
        if result.get("reason") in ("not_running", "not_installed"):
            return _fill(_draw("app_close_missing", _APP_CLOSE_MISSING), **fields), False, result
        return result.get("message", "That didn't close, sir."), False, result

    if cmd.kind == "close_last":
        return _finish_close_last(cmd, bq, fields)
    if cmd.kind == "tabs_count":
        inv = bq.bridge_tabs()
        if not inv.get("ok"):
            return (_fill(_draw("bridge_down", _BRIDGE_DOWN), **fields), False,
                    {"ok": False, "reason": "no_bridge"})
        tabs = inv.get("tabs") or []
        if not tabs:
            return "The Shadow browser holds no tabs, sir.", True, {"ok": True, "count": 0}
        names = [_short_title(t) for t in tabs]
        listed = ", ".join(names[:4]) + (", and others" if len(names) > 4 else "")
        if len(tabs) == 1:
            line = f"Just the one tab, sir: {listed}."
        else:
            line = f"{len(tabs)} tabs in my browser, sir: {listed}."
        return line, True, {"ok": True, "count": len(tabs), "tabs": names}

    if cmd.kind == "tab_peek":
        inv = bq.bridge_tabs()
        if not inv.get("ok"):
            return (_fill(_draw("bridge_down", _BRIDGE_DOWN), **fields), False,
                    {"ok": False, "reason": "no_bridge"})
        tabs = inv.get("tabs") or []
        target = cmd.query or ""
        ref = None
        if target:
            key = _tab_match_key(target)
            for t in tabs:
                if key in (t.get("url") or "").lower():
                    ref = t.get("ref")
                    break
            if ref is None:
                try:
                    import tab_bridge as _tb
                    ref = _tb.pick_tab_by_description(target, tabs)  # ONE tiny call
                except Exception:
                    ref = None
        else:
            for t in tabs:
                if t.get("active"):
                    ref = t.get("ref")
                    break
        shot = bq.bridge_screenshot(ref)
        if not shot.get("ok") or not shot.get("b64"):
            return (_fill(_draw("peek_fail", _TAB_PEEK_FAIL), **fields), False,
                    {"ok": False, "reason": shot.get("reason", "no_bridge")})
        try:
            import tab_bridge as _tb
            described = _tb.vision_describe(
                shot["b64"],
                f"What is on this screen? ({shot.get('title') or shot.get('url', '')})")
        except Exception:
            described = {"ok": False, "reason": "vision_failed"}
        if not described.get("ok"):
            return (_fill(_draw("peek_fail", _TAB_PEEK_FAIL), **fields), False,
                    {"ok": False, "reason": described.get("reason", "vision_failed")})
        return described["text"], True, {"ok": True, "ref": shot.get("ref")}

    if cmd.kind == "tab_close_ref":
        inv = bq.bridge_tabs()
        if not inv.get("ok"):
            return (_fill(_draw("bridge_down", _BRIDGE_DOWN), **fields), False,
                    {"ok": False, "reason": "no_bridge"})
        tabs = inv.get("tabs") or []
        key = _tab_match_key(cmd.site)
        hits = [t for t in tabs if key in (t.get("url") or "").lower()]
        if not hits:
            return (_fill(_draw("tab_not_open", _TAB_NOT_OPEN), **fields), False,
                    {"ok": False, "reason": "not_open"})
        closed = 0
        for t in hits:
            if bq.bridge_close_tab(t.get("ref")).get("ok"):
                closed += 1
            for entry in open_ledger.ledger.snapshot():
                if entry.kind == "web" and entry.ref == t.get("ref"):
                    open_ledger.ledger.remove(entry)
        return (_fill(_draw("tab_close_confirm", _TAB_CLOSE_CONFIRM), **fields), True,
                {"ok": True, "closed": closed})

    if cmd.kind == "tab_close_smart":
        inv = bq.bridge_tabs()
        if not inv.get("ok"):
            return (_fill(_draw("bridge_down", _BRIDGE_DOWN), **fields), False,
                    {"ok": False, "reason": "no_bridge"})
        tabs = inv.get("tabs") or []
        try:
            import tab_bridge as _tb
            ref = _tb.pick_tab_by_description(cmd.query, tabs)  # ONE tiny call, no tools
        except Exception:
            ref = None
        if ref is None:
            return (_fill(_draw("tab_not_open", _TAB_NOT_OPEN), **fields), False,
                    {"ok": False, "reason": "no_match"})
        got = bq.bridge_close_tab(ref)
        for entry in open_ledger.ledger.snapshot():
            if entry.kind == "web" and entry.ref == ref:
                open_ledger.ledger.remove(entry)
        if not got.get("ok"):
            return (_fill(_draw("peek_fail", _TAB_PEEK_FAIL), **fields), False, dict(got))
        return (_fill(_draw("tab_close_confirm", _TAB_CLOSE_CONFIRM), **fields), True,
                {"ok": True, "closed": 1})

    if cmd.kind == "knowledge":
        summary, err = _wiki_summary(cmd.query)
        if summary:
            # §9 (owner wording): Wikipedia replies open with
            # "According to Wikipedia, ..." — attribution first.
            return f"According to Wikipedia, sir: {summary}", True, {"ok": True, "topic": cmd.query}
        if err == "not_found":
            return (_fill(_draw("knowledge_missing", _KNOWLEDGE_MISSING), **fields), False,
                    {"ok": False, "reason": "not_found"})
        return (_fill(_draw("knowledge_failed", _KNOWLEDGE_FAILED), **fields), False,
                {"ok": False, "reason": err or "error"})

    if cmd.kind == "play_popular":
        # "play trending song" / "play something good" → a RANDOM video from
        # the view-sorted results for what they actually meant. Played.
        #
        # This used to fall back to a YouTube results page whenever
        # /feed/trending came back empty — and for an anonymous request it
        # always does (the feed serves no video data without a session), so
        # "play trending song" reliably ended up as a search page. A results
        # page is not playing, and never was: play now resolves to a real
        # video, or fails honestly.
        term = _popular_search_term(cmd.query or "")
        picked = None
        try:
            picked = bq._youtube_random_result(term, sort_by_views=True, pool=8)
        except Exception:
            picked = None
        if not (picked and picked.get("url")):
            try:
                picked = bq._youtube_first_result(term, sort_by_views=True)
            except Exception:
                picked = None
        if picked and picked.get("url"):
            result = perform("open_url", url=picked["url"])
            if result.get("ok"):
                title = _clean_title(picked.get("title") or "")
                open_ledger.ledger.add("web", "youtube", "YouTube",
                                       url=picked["url"], hwnd=result.get("hwnd"),
                                       ref=result.get("ref"), batch=_batch_id(),
                                       title=title)
                return _play_line(title), True, result
            return _fill(_draw("failed", _FAILED), **fields), False, result
        # No search-page fallback. "play" either plays a video or says it
        # could not — it never dumps a results list for the user to click.
        return (_fill(_draw("play_failed", _PLAY_FAILED), **fields), False,
                {"ok": False, "reason": "unresolved", "query": cmd.query})

    if cmd.kind == "play":
        # "play <artist> song" → the artist's TOP VIEWED (YouTube's own
        # view-count sort, one page GET). Possessives ("play my first
        # video") and plain titles stay exact-title searches.
        # A pasted link plays THAT video — never a search page, and never
        # echoed back (the user knows what they sent).
        link = re.match(r"^https?://[^\s]+$", (cmd.query or "").strip(), re.I)
        if link:
            result = perform("open_url", url=link.group(0))
            if result.get("ok"):
                open_ledger.ledger.add("web", "youtube", "YouTube", url=link.group(0),
                                       hwnd=result.get("hwnd"), ref=result.get("ref"),
                                       batch=_batch_id())
                return (_fill(_draw("play_url_confirm", _PLAY_URL_CONFIRM), **fields),
                        True, result)
            return _fill(_draw("failed", _FAILED), **fields), False, result

        query = cmd.query
        artist = _ARTIST_SONG_RE.match(query)
        possessive = _POSSESSIVE_RE.search(cmd.query or "")
        bare = _PLAY_GENERIC_RE.match(cmd.query or "")
        if bare and not possessive:
            # "play a song" must search "song", not "a songs".
            noun = bare.group("noun").lower()
            query = _GENERIC_QUERY.get(noun, noun)
        elif artist and not possessive:
            query = f"{artist.group('artist')} songs"
        # Vague requests get a random video; specific titles get the top hit.
        #   "play justin bieber song"  -> random Justin Bieber video
        #   "play song" / "play video" -> random video
        #   "play my first video"      -> first result for that title
        # Randomising also means a single unplayable video (age gate, region
        # block, deleted) can never stall the command.
        generic = not possessive and (
            bool(_PLAY_GENERIC_RE.match(cmd.query or "")) or bool(artist)
        )
        first = None
        if generic:
            try:
                first = bq._youtube_random_result(query, sort_by_views=bool(artist), pool=8)
            except Exception:
                first = None
        if not (first and first.get("url")):
            try:
                first = bq._youtube_first_result(query, sort_by_views=bool(artist) and not possessive)
            except Exception:
                first = None
        # Second attempt without the view-count sort before giving up, so a
        # plain-title request ("play this is what running a $2b ai startup
        # looks like") still lands on the first matching video.
        if not (first and first.get("url")):
            try:
                first = bq._youtube_first_result(cmd.query or "", sort_by_views=False)
            except Exception:
                first = None
        if first and first.get("url"):
            result = perform("open_url", url=first["url"])
            if result.get("ok"):
                title = _clean_title(first.get("title") or "")
                open_ledger.ledger.add("web", "youtube", "YouTube",
                                       url=first["url"], hwnd=result.get("hwnd"),
                                       ref=result.get("ref"), batch=_batch_id(),
                                       title=title)
                return _play_line(title), True, result
            return _fill(_draw("failed", _FAILED), **fields), False, result
        # No search page fallback. "play X" that cannot be resolved to a
        # single video fails honestly rather than dumping a results list for
        # the user to click through — a search page is not "playing".
        return (_fill(_draw("play_failed", _PLAY_FAILED), **fields), False,
                {"ok": False, "reason": "unresolved", "query": cmd.query})

    # ---- Round 5 (§4): open = SYSTEM FIRST for EVERY name.
    # Round 4 limited system-first to the address-bar fallback; the owner's
    # run proved every open needs it: "open tiktok" went to the website
    # (seq 355) and "open lenovo vantage" failed outright (seq 343 — a UWP
    # app invisible to classic lookups). Now the SYSTEM is always searched
    # first — installed app (App Paths -> Start Menu -> PATH -> UWP/Store
    # via Get-StartApps) — and THE APP NEVER LOSES TO A WEBSITE. Only a
    # genuine miss falls through to the web path below (SITES website,
    # domain, or address-bar search confirmed with a SEARCH-flavoured
    # line). The launched result carries the EXECUTED target in its url
    # field (§5) so the admin record logs what actually opened — on the
    # owner's machine "open brave" launched the app while the log showed
    # the parse-time Google URL (seq 374).
    if cmd.kind == "open":
        candidates: list[str] = []
        for _name in (cmd.subject, cmd.site):
            _name = (_name or "").strip()
            if _name and _name not in candidates and not _DOMAIN_RE.match(_name):
                candidates.append(_name)
        aq = _app_query()
        if aq is not None:
            for _name in candidates:
                try:
                    found = aq.find_installed(_name)
                except Exception:
                    found = {"ok": False}
                if found.get("ok") and found.get("target"):
                    try:
                        launched = aq.launch_discovered(found.get("app", _name),
                                                        found["target"])
                    except Exception:
                        launched = {"ok": False}
                    if launched.get("ok"):
                        # The ledger keeps BOTH the spoken name (target, for
                        # allowlisted graceful close) and the RESOLVED
                        # executed target (url — exe path or
                        # shell:AppsFolder AppID) so §6 close can act on
                        # what actually launched.
                        open_ledger.ledger.add(
                            "app", _name,
                            found.get("app", cmd.site_label).title(),
                            url=launched.get("url") or found["target"],
                            batch=_batch_id())
                        sys_fields = dict(fields)
                        sys_fields["app"] = found.get("app", _name).title()
                        return (_fill(_draw("app_confirm", _APP_CONFIRM), **sys_fields),
                                True, launched)

    result = _open()
    if result.get("ok"):
        searched = cmd.kind in ("search", "youtube_search") or cmd.search_engine == "address_bar"
        open_ledger.ledger.add("web", cmd.site, cmd.site_label,
                               url=result.get("url") or cmd.url,
                               hwnd=result.get("hwnd"), ref=result.get("ref"),
                               batch=_batch_id(),
                               title=(cmd.query or cmd.subject) if searched else cmd.site_label)
        if cmd.kind == "open" and cmd.search_engine == "address_bar":
            pool, key = _OPEN_FALLBACK, "open_fallback"
        elif searched:
            pool, key = _SEARCH_CONFIRM, "search_confirm"
        else:
            pool, key = _CONFIRM, "confirm"
        return _fill(_draw(key, pool), **fields), True, result
    return _fill(_draw("failed", _FAILED), **fields), False, result


_BATCH = threading.local()


def _batch_id() -> int | None:
    """Batch of the sentence currently executing (None outside one)."""
    return getattr(_BATCH, "id", None)


def finish_all(commands: list[QuickCommand]) -> tuple[str, bool, list[dict]]:
    """Multi-task entry: ONE spoken sentence → ONE ledger batch, so
    "close those" / "no need" revokes exactly what that sentence opened."""
    _BATCH.id = open_ledger.ledger.begin_batch()
    try:
        return _finish_all_locked(commands)
    finally:
        _BATCH.id = None


def _finish_all_locked(commands: list[QuickCommand]) -> tuple[str, bool, list[dict]]:
    """Multi-task: speak the FIRST opening instantly, then perform every
    task sequentially. Returns (joined confirmations, all_ok, results)."""
    posts: list[str] = []
    results: list[dict] = []
    ok_all = True
    for idx, cmd in enumerate(commands):
        # task #1's opening was already spoken by the caller; finish() only
        # needs `pre` for its signature — the confirmation is what matters.
        post, ok, result = finish(cmd, "" if idx else "")
        posts.append(post)
        results.append(result)
        ok_all = ok_all and bool(ok)
    return " ".join(p for p in posts if p), ok_all, results


def execute(cmd: QuickCommand) -> tuple[str, str, bool, dict]:
    """Convenience: (opening, confirmation, ok, result) in one call."""
    pre = opening_line(cmd)
    _BATCH.id = open_ledger.ledger.begin_batch()
    try:
        post, ok, result = finish(cmd, pre)
    finally:
        _BATCH.id = None
    return pre, post, ok, result


def _warm() -> None:
    """Warm the Store-app list at import so "open <store app>" is instant."""
    aq = _app_query()
    if aq is not None and hasattr(aq, "warm_start_apps"):
        aq.warm_start_apps()


threading.Thread(target=_warm, name="qc-warm", daemon=True).start()
