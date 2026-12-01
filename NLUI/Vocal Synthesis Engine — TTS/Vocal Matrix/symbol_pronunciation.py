"""Turn common typed symbols into words before they are sent to Pocket TTS."""

from __future__ import annotations

import re


SYMBOL_WORDS = {
    "=": "equal to",
    "#": "hash",
    "@": "at",
    "%": "percent",
    "&": "and",
    "*": "asterisk",
    "/": "slash",
    "<": "less than",
    ">": "greater than",
    "|": "pipe",
    "\\": "backslash",
    "{": "open curly brace",
    "}": "close curly brace",
    "[": "open square bracket",
    "]": "close square bracket",
    "~": "tilde",
    "+": "plus",
    "_": "underscore",
}


def verbalize_symbols(text: str) -> str:
    """Replace speakable symbols while preserving sentence punctuation.

    Question marks and exclamation marks are deliberately left unchanged. They
    are delivery cues, not words to announce. A hyphen becomes ``minus`` only
    when it is not joining ordinary alphabetic words, so ``real-time`` remains
    natural while ``3-1`` is read as "three minus one".
    """

    for symbol, spoken in SYMBOL_WORDS.items():
        text = text.replace(symbol, f" {spoken} ")
    text = re.sub(r"(?<![A-Za-z])-(?![A-Za-z])", " minus ", text)
    return " ".join(text.split())
