"""Normalize pasted dialogue and known acronyms into natural spoken text."""

from __future__ import annotations

import html
import re


_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\((?:[^()]+|\([^()]*\))*\)")
_EMPHASIS = re.compile(r"(?<!\w)(\*{1,3}|_{1,3})(?=\S)(.*?\S)\1(?!\w)")
_SHIELD = re.compile(
    r"(?<![A-Za-z0-9])S\.?\s*H\.?\s*I\.?\s*E\.?\s*L\.?\s*D\.?(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_CPU = re.compile(r"(?<![A-Za-z0-9])C\.?\s*P\.?\s*U\.?(?![A-Za-z0-9])", re.IGNORECASE)
_SPACED_LETTERS = re.compile(r"(?<![A-Za-z])(?:[A-Za-z]\s+){1,}[A-Za-z](?![A-Za-z])")


def normalize_for_speech(text: str) -> str:
    """Remove presentation markup and expand terms with fixed pronunciations.

    This handles copied Markdown such as ``[*S.H.I.E.L.D.*](https://...)``.
    The link URL and emphasis markers are presentation-only, so they must not
    reach the symbol verbalizer or the speech model.
    """

    text = html.unescape(text)
    text = _MARKDOWN_LINK.sub(r"\1", text)
    # Re-run to unwrap nested emphasis introduced by a Markdown link label.
    while _EMPHASIS.search(text):
        text = _EMPHASIS.sub(r"\2", text)
    text = _SHIELD.sub("Shield", text)
    # Preserve short forms as short forms. Removing dots gives CPU a compact
    # spoken token rather than turning it into its long technical definition.
    text = _CPU.sub("cpu", text)
    # A run of separate one-letter tokens is intentional spelling, not a word.
    # The renderer synthesizes each dotted letter separately, avoiding the
    # Pocket TTS end-of-speech issue seen with one long dotted-initial string.
    text = _SPACED_LETTERS.sub(
        lambda match: " ".join(f"{letter.upper()}." for letter in match.group(0).split()),
        text,
    )
    return " ".join(text.split())
