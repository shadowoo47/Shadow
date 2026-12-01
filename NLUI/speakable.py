"""Speakability filter: strip what a TTS engine would read out literally.

JARVIS Prompt Pack, note under Prompt 2: a TTS voice reads "asterisk" for
markdown and "hot beverage" for an emoji. Applied at the TTS sentence
boundary (``/api/synthesize``) for every backend; the chat transcript is
never touched.
"""

from __future__ import annotations

import re

# Markdown links/images keep their visible label.
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
# Fenced and inline code markers.
_FENCE = re.compile(r"```[\w-]*|~~~")
# Line-leading markdown furniture: headings, quotes, bullets, numbered lists.
_LINE_LEAD = re.compile(r"(?m)^\s*(?:#{1,6}\s+|>\s*|[-*+•]\s+|\d+[.)]\s+)")
# Remaining markdown punctuation that is never meant to be heard.
_MD_PUNCT = re.compile(r"[*_`#~|\\]+")
# Emoji, pictographs, dingbats, arrows, geometric shapes, variation selectors.
_UNSPEAKABLE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"   # emoji & pictographs (incl. ☕-style supplements)
    "\U00002190-\U000021FF"   # arrows
    "\U00002300-\U000023FF"   # misc technical (⌘, ⏰ ...)
    "\U000025A0-\U000027BF"   # geometric shapes, misc symbols, dingbats (☕ ✓ ➜)
    "\U00002900-\U00002BFF"   # supplemental arrows, misc symbols & arrows
    "\U0000FE00-\U0000FE0F"   # variation selectors
    "\U0000200D"              # zero-width joiner
    "]+"
)
_ASCII_ARROW = re.compile(r"\s*(?:-{1,2}>|<-{1,2}|={1,2}>|<=>)\s*")
_SPACES = re.compile(r"[ \t]{2,}")


def speakable(text: str) -> str:
    """Return ``text`` with markdown, emoji, arrows and dingbats removed."""
    if not text:
        return ""
    t = _MD_LINK.sub(r"\1", text)
    t = _FENCE.sub(" ", t)
    t = _LINE_LEAD.sub("", t)
    t = _ASCII_ARROW.sub(", ", t)
    t = _UNSPEAKABLE.sub(" ", t)
    t = _MD_PUNCT.sub("", t)
    t = _SPACES.sub(" ", t)
    t = re.sub(r"\s+([,.;:?!])", r"\1", t)
    return t.strip()
