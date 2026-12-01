"""Text-only pronunciation of compact algebraic formulas."""

from __future__ import annotations

import re


_FORMULA_CHARACTERS = re.compile(r"[0-9A-Za-z\s()+\-*/^=±√]+$")
_ONES = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
)
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_OPERATORS = {
    "+": "plus",
    "-": "minus",
    "*": "times",
    "/": "divided by",
    "=": "equals to",
    "±": "plus or minus",
    "√": "square root of",
}


def is_algebraic_formula(text: str) -> bool:
    """Return whether compact input is algebra notation rather than prose/settings."""

    compact = text.strip()
    if not compact or not _FORMULA_CHARACTERS.fullmatch(compact):
        return False
    # An equals sign alone may be a setting such as ``pace=deliberate``. A
    # formula additionally has mathematical structure such as a power, an
    # arithmetic operator, or a parenthesized expression.
    return any(symbol in compact for symbol in "+-*/^()±√")


def _number_to_words(value: int) -> str:
    if value < 20:
        return _ONES[value]
    if value < 100:
        return _TENS[value // 10] + (" " + _ONES[value % 10] if value % 10 else "")
    if value < 1_000:
        remainder = value % 100
        return _ONES[value // 100] + " hundred" + (" " + _number_to_words(remainder) if remainder else "")
    if value < 10_000:
        remainder = value % 1_000
        return _number_to_words(value // 1_000) + " thousand" + (" " + _number_to_words(remainder) if remainder else "")
    return str(value)


def _exponent_words(exponent: str) -> str:
    if exponent == "2":
        return "squared"
    if exponent == "3":
        return "cubed"
    return f"to the power of {_number_to_words(int(exponent))}" if exponent.isdigit() else f"to the power of {exponent.upper()}."


def _matching_parenthesis(expression: str, start: int) -> int:
    depth = 0
    for index in range(start, len(expression)):
        if expression[index] == "(":
            depth += 1
        elif expression[index] == ")":
            depth -= 1
            if depth == 0:
                return index
    raise ValueError("Unmatched parenthesis in algebraic formula.")


def _speak_expression(expression: str) -> str:
    parts: list[str] = []
    index = 0
    while index < len(expression):
        char = expression[index]
        if char.isspace():
            index += 1
            continue
        if char == "(":
            end = _matching_parenthesis(expression, index)
            inside = _speak_expression(expression[index + 1 : end])
            exponent_match = re.match(r"\^(\d+|[A-Za-z])", expression[end + 1 :])
            if exponent_match:
                parts.extend((inside, "whole", _exponent_words(exponent_match.group(1))))
                index = end + 1 + exponent_match.end()
            else:
                parts.extend(("open parenthesis", inside, "close parenthesis"))
                index = end + 1
            continue
        if char.isdigit():
            end = index
            while end < len(expression) and expression[end].isdigit():
                end += 1
            parts.append(_number_to_words(int(expression[index:end])))
            index = end
            continue
        if char.isalpha():
            # Adjacent characters in algebra (``ab``) mean A times B, but the
            # conventional spoken delivery says the variable names in order.
            parts.append(f"{char.upper()}.")
            index += 1
            continue
        if char == "^":
            exponent_match = re.match(r"\^(\d+|[A-Za-z])", expression[index:])
            if not exponent_match:
                raise ValueError("A power operator requires an exponent.")
            parts.append(_exponent_words(exponent_match.group(1)))
            index += exponent_match.end()
            continue
        if char in _OPERATORS:
            parts.append(_OPERATORS[char])
            index += 1
            continue
        raise ValueError(f"Unsupported formula character: {char!r}")
    return " ".join(parts)


def verbalize_formula(text: str) -> str:
    """Convert a compact formula to natural speech, or leave ordinary text unchanged."""

    if not is_algebraic_formula(text):
        return text
    try:
        return _speak_expression(text)
    except ValueError:
        # Preserve malformed input for normal text/symbol handling instead of
        # rejecting an entire TTS request because a formula was incomplete.
        return text


def _top_level_formula_terms(expression: str) -> list[str] | None:
    """Split an expression at top-level relation/addition operators only."""

    terms: list[str] = []
    start = 0
    depth = 0
    for index, char in enumerate(expression):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0 and char in "=+-" and index > start:
            terms.append(expression[start:index])
            terms.append(char)
            start = index + 1
    if depth != 0:
        return None
    final_term = expression[start:]
    if not final_term:
        return None
    terms.append(final_term)
    return terms


def formula_speech_chunks(text: str) -> list[str] | None:
    """Return short spoken formula turns to prevent Pocket TTS EOS overruns.

    A term is never split inside parentheses. Operators attach to the following
    term, yielding natural chunks such as ``equals to A. squared``.
    """

    if not is_algebraic_formula(text):
        return None
    terms = _top_level_formula_terms(text)
    if not terms:
        return None
    try:
        chunks = [_speak_expression(terms[0])]
        index = 1
        while index < len(terms):
            operator, term = terms[index], terms[index + 1]
            chunks.append(f"{_OPERATORS[operator]} {_speak_expression(term)}")
            index += 2
    except (KeyError, ValueError):
        return None
    return chunks
