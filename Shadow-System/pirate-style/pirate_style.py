"""Shadow-System/pirate-style — the PIRATE CAPTION ML LAYER. Turns plain
text (user input or Shadow's reply) into the pirate caption front style:
dramatic all-caps cards, 1-3 short centered lines, key words carrying
glowing gradient emphasis (sun-gold / ember-red / dawn-blue / divine-white).

The style is fully specified INSIDE this stack — the color tokens live in
`Frontend/src/pirate.css`, the emphasis lexicon and layout constants in
THIS file, the visual spec in this folder's README.md. No external
assets or files are referenced; nothing here needs to exist elsewhere.

THIS IS THE MODEL — deterministic, local, ZERO tokens (house doctrine:
the smart layer decides locally; no LLM, no network). The Frontend
(proxy / vox conversation surfaces) renders the
stylecard this module emits.

Contract (suite-grepped):
  - lines are <= MAX_LINE_CHARS when measured in tokens-joined-with-space
  - at most MAX_LINES lines per card; long input fans into more cards
  - emphasis tones are only the four canonical ones
  - original text is always preserved verbatim in the payload
  - `is_caption_candidate` guards rendering: code fences / tables / urls
    / markdown headers fall back to the normal formatter (readability)
"""

from __future__ import annotations

import re
from typing import Any

MAX_LINE_CHARS = 22          # caption lines are short and punchy
MAX_LINES_PER_CARD = 3
MAX_CARDS = 6                # beyond this the tail collapses into one card
EMPHASIS_BUDGET = 2          # max emphasized tokens per line
TONES = ("sun", "ember", "dawn", "divine")

# The tiny learned lexicon — weights over four dramatic registers
# (divine / ember / sun / dawn, mapped in TONES) + general dramatic-register
# English. Local and inspectable on purpose (no hidden model file, no
# download); tune the weights here to retune the style.
LEXICON: dict[str, tuple[float, str]] = {
    # deity / myth register -> divine (white-blue radiance)
    "god": (3.0, "divine"), "gods": (3.0, "divine"), "sun": (2.6, "divine"),
    "sun god": (3.4, "divine"), "pirate": (3.5, "divine"), "legend": (2.4, "divine"),
    "prophecy": (2.4, "divine"), "ancient": (2.2, "dawn"), "myth": (2.2, "dawn"),
    # liberation / energy register -> ember (red-orange blaze)
    "liberation": (3.2, "ember"), "freedom": (2.8, "ember"), "warrior": (2.8, "ember"),
    "drums": (2.6, "ember"), "fire": (2.4, "ember"), "burn": (2.2, "ember"),
    "awakened": (2.6, "ember"), "awaken": (2.6, "ember"), "reborn": (2.6, "ember"),
    "returned": (2.6, "ember"), "return": (2.2, "ember"), "power": (2.0, "ember"),
    # time / destiny / question register -> sun (gold)
    "first": (2.4, "sun"), "years": (2.0, "sun"), "forever": (2.2, "sun"),
    "destiny": (2.6, "sun"), "form": (2.0, "sun"), "who": (1.8, "sun"),
    "what": (1.8, "sun"), "when": (1.8, "sun"), "why": (1.8, "sun"),
    "how": (1.8, "sun"), "today": (2.0, "sun"), "tomorrow": (2.0, "sun"),
    # mystery / knowledge register -> dawn (violet-blue)
    "secret": (2.6, "dawn"), "mystery": (2.6, "dawn"), "fruit": (2.2, "dawn"),
    "hidden": (2.4, "dawn"), "dream": (2.2, "dawn"), "old texts": (2.8, "dawn"),
    "knowledge": (2.2, "dawn"), "truth": (2.4, "dawn"),
}

TOKEN_RE = re.compile(r"[A-Za-z0-9']+")
SENT_RE = re.compile(r"[^.!?…]+[.!?…]*")


def _caps_ratio(w: str) -> float:
    letters = [c for c in w if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if c.isupper()) / len(letters)


def _score_token(tok: str, nxt: str | None, is_last: bool) -> tuple[float, str | None]:
    """The feature scorer: lexicon + caps + digits + punctuation + position."""
    low = tok.lower().strip(".,!?…:;\"'")
    score, tone = 0.6, None
    if low in LEXICON:
        s, t = LEXICON[low]
        score, tone = score + s, t
    if _caps_ratio(tok) >= 0.99 and len(tok) > 1:      # user SHOUTED it
        score += 1.4
        tone = tone or "sun"
    if any(c.isdigit() for c in tok):                  # numbers pop (800 YEARS)
        score += 1.6
        tone = tone or "sun"
    if nxt and nxt in "!?":                            # exclamation energy
        score += 0.9
        tone = tone or "ember"
    if len(low) >= 8:                                  # long dramatic words
        score += 0.4
    if is_last:                                        # sentence-final lands hardest
        score += 0.7
    return score, tone


def _plain_row(line: list[str]) -> list[dict[str, Any]]:
    """One collapsed-tail caption line as render-ready tokens, no emphasis.

    The contract is that a card's ``lines`` is ALWAYS a list of token rows
    (``list[list[{t, em}]]``). The tail-collapse branch used to append bare
    strings instead, which is what crashed PirateCard.tsx at
    ``line.map(...)``: a string has no ``.map``. Rows are always built here,
    and empty rows are dropped by the caller.
    """
    return [{"t": tok, "em": None} for tok in TOKEN_RE.findall(" ".join(line))]


def _pick_bigram(tokens: list[str]) -> tuple[int, str] | None:
    """Two-word lexicon phrases (sun god, old texts) beat single tokens."""
    best: tuple[int, str] | None = None
    for i in range(len(tokens) - 1):
        phrase = (tokens[i].strip(".,!?…:;\"'") + " " +
                  tokens[i + 1].strip(".,!?…:;\"'")).lower()
        if phrase in LEXICON:
            s = LEXICON[phrase][0]
            if best is None or s > best[1]:
                best = (i, s)
    return best


def is_caption_candidate(text: str) -> bool:
    """Guard: only prose becomes caption cards. Code, tables, urls and
    markdown structure stay with the normal formatter (readability wins)."""
    t = text or ""
    if len(t.strip()) < 4 or len(t) > 1200:
        return False
    if "```" in t or "~~" in t or re.search(r"\|\s*.*\s*\|", t) or re.search(r"https?://\S+", t):
        return False
    if re.search(r"^\s{0,3}#{1,6}\s", t, re.MULTILINE):
        return False
    if t.count("*") >= 2 and "\n" in t:               # heavy markdown body
        return False
    return True


def to_stylecard(text: str) -> dict[str, Any]:
    """Plain text -> pirate stylecard. Deterministic; never mutates the
    original wording (case transforms happen at render time)."""
    original = text or ""
    out_cards: list[dict[str, Any]] = []
    sentences = [s.strip() for s in SENT_RE.findall(original) if s.strip()]
    if not sentences:
        return {"v": 1, "style": "pirate", "original": original,
                "cards": [], "caption_like": is_caption_candidate(original)}

    # sentence -> short lines (word wrap at MAX_LINE_CHARS)
    lines_by_sentence: list[list[str]] = []
    for sent in sentences:
        words = sent.split()
        cur: list[str] = []
        for w in words:
            cand = " ".join(cur + [w])
            if cur and len(cand) > MAX_LINE_CHARS:
                lines_by_sentence.append(cur)
                cur = [w]
            else:
                cur.append(w)
        if cur:
            lines_by_sentence.append(cur)

    # chunk lines into cards of <= MAX_LINES_PER_CARD
    for i in range(0, len(lines_by_sentence), MAX_LINES_PER_CARD):
        chunk = lines_by_sentence[i:i + MAX_LINES_PER_CARD]
        if len(out_cards) >= MAX_CARDS:                # tail collapse guard
            # These MUST be token rows, exactly like the normal path below.
            # They used to be plain strings (" ".join(l)), so the renderer
            # called .map() on a string and the whole conversation view
            # died — "TypeError: line.map is not a function" — on any reply
            # long enough to fan out past MAX_CARDS. See _plain_row().
            out_cards[-1]["lines"].extend(
                row for row in (_plain_row(l) for l in chunk) if row)
            break
        card_lines: list[list[dict[str, Any]]] = []
        for line in chunk:
            toks = TOKEN_RE.findall(" ".join(line))
            if not toks:
                continue
            # score every token against the original casing/neighbors
            scored: list[tuple[float, str | None, int]] = []
            for k, tok in enumerate(toks):
                nxt = None
                m = re.search(r"([!?])\s*$", " ".join(line))
                if k == len(toks) - 1 and m:
                    nxt = m.group(1)
                s, t = _score_token(tok, nxt, k == len(toks) - 1)
                scored.append((s, t, k))
            order = sorted(range(len(toks)),
                           key=lambda k: -scored[k][0])
            picks: dict[int, str] = {}
            bi = _pick_bigram(toks)
            if bi is not None:
                tone = LEXICON[(toks[bi[0]] + " " + toks[bi[0] + 1])
                               .lower().strip(".,!?…:;\"'")][1]
                picks[bi[0]] = tone
                picks[bi[0] + 1] = tone           # light BOTH bigram words
                scored = [x for x in scored
                          if x[2] not in (bi[0], bi[0] + 1)]
            budget = EMPHASIS_BUDGET - len(picks)
            bar = 2.4 if len(toks) <= 2 else 1.9        # tiny lines: strong words only
            for s, t, k in scored:
                if budget <= 0 or len(picks) >= EMPHASIS_BUDGET:
                    break
                if s < bar:
                    continue                            # only strong words pop
                picks[k] = t or "sun"
                budget -= 1
            # the video keeps terminal !/? (drop periods/commas for the look)
            flat = " ".join(line)
            term = "".join(ch for ch in flat[-2:] if ch in "!?")
            if toks and term:
                toks[-1] = toks[-1] + term
            card_lines.append([
                {"t": tok, "em": picks.get(k)} for k, tok in enumerate(toks)
            ])
        if card_lines:
            em_count = sum(1 for l in card_lines for tok in l if tok["em"])
            flat = " ".join(" ".join(l) for l in chunk)
            out_cards.append({
                "lines": card_lines,
                "fx": "drums" if ("!" in flat or "?" in flat or em_count >= 2) else "glow",
            })
    return {"v": 1, "style": "pirate", "original": original,
            "cards": out_cards, "caption_like": is_caption_candidate(original)}


if __name__ == "__main__":  # manual: python pirate_style.py "text here"
    import json
    import sys
    print(json.dumps(to_stylecard(" ".join(sys.argv[1:]) or
                                "He is here. I'm sure of it!"), indent=1))
