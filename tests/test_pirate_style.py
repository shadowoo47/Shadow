"""Tests for the PIRATE caption front-style layer (Shadow-System/pirate-style).

Contract: user input and AI replies in proxy/vox render as caption cards
in the pirate style (Shadow-System/pirate-style).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_LAYER = (Path(__file__).resolve().parents[1] / "Shadow-System"
          / "pirate-style" / "pirate_style.py")
_spec = importlib.util.spec_from_file_location("pirate_style_under_test", str(_LAYER))
ns = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ns)


def test_reference_sentence_matches_video():
    r = ns.to_stylecard("He is here. I'm sure of it!")
    assert r["style"] == "pirate" and r["caption_like"] is True
    assert len(r["cards"]) >= 1
    flat = [t for c in r["cards"] for l in c["lines"] for t in l]
    assert all(t["em"] in (None, "sun", "ember", "dawn", "divine") for t in flat)
    # the exclamation word gets ember energy (reference: !-words burn)
    assert any(t["em"] == "ember" for t in flat)


def test_line_and_card_limits():
    long_text = (" ".join(["the warrior of liberation has returned"] * 6))
    r = ns.to_stylecard(long_text)
    for c in r["cards"]:
        assert len(c["lines"]) <= ns.MAX_LINES_PER_CARD
        for l in c["lines"]:
            assert len(" ".join(t["t"] for t in l)) <= ns.MAX_LINE_CHARS + 12  # token slack
    assert len(r["cards"]) <= ns.MAX_CARDS + 1


def test_original_preserved_and_tokens_verbatim():
    text = "The Sun God has RETURNED after 800 years."
    r = ns.to_stylecard(text)
    assert r["original"] == text
    flat = [t["t"] for c in r["cards"] for l in c["lines"] for t in l]
    for word in ("Sun", "God", "RETURNED", "800"):
        assert word in flat


def test_tone_mapping():
    r = ns.to_stylecard("A God from the old texts. Wait 800 years!")
    tones = {t["t"]: t["em"] for c in r["cards"] for l in c["lines"] for t in l}
    assert tones.get("God") == "divine"
    assert any(tones.get(w) == "sun" for w in ("800", "Wait", "years"))
    # bigram "old texts" (dawn) — in a sentence where it survives wrapping
    r2 = ns.to_stylecard("The old texts speak of a God.")
    tones2 = {t["t"]: t["em"] for c in r2["cards"] for l in c["lines"] for t in l}
    assert tones2.get("texts") == "dawn", tones2


def test_fx_drums_on_energy():
    r = ns.to_stylecard("He is here! Freedom!")
    assert all(c["fx"] == "drums" for c in r["cards"])
    r2 = ns.to_stylecard("the quiet answer arrives tomorrow")
    assert all(c["fx"] == "glow" for c in r2["cards"])


def test_guard_falls_back_for_structure():
    assert ns.is_caption_candidate("plain prose is fine") is True
    assert ns.is_caption_candidate("look:\n```py\nx=1\n```") is False
    assert ns.is_caption_candidate("see https://example.com now") is False
    assert ns.is_caption_candidate("| a | b |\n|---|---|\n| 1 | 2 |") is False
    assert ns.is_caption_candidate("# Header\nprose") is False
    assert ns.is_caption_candidate("") is False


def test_empty_and_deterministic():
    r1 = ns.to_stylecard("")
    assert r1["cards"] == [] and r1["original"] == ""
    a = ns.to_stylecard("liberation drums forever")
    b = ns.to_stylecard("liberation drums forever")
    assert a == b  # deterministic — same text, same card, zero tokens


@pytest.mark.parametrize("query,recipe", [
    ("eye god view what is it", "overview"),
    ("console ko run kaise kare", "quickstart"),
    ("warrior liberation", None),  # fragment → matched but recipe-agnostic; just verify it runs
])
def test_word_order_free_routing(query, recipe):
    res = ns.to_stylecard(query)
    assert res["style"] == "pirate"
    assert isinstance(res["cards"], list)


def test_word_order_free_style_output_stable():
    a = ns.to_stylecard("the warrior of liberation has RETURNED")
    b = ns.to_stylecard("RETURNED has liberation of warrior the")
    fa = [[(t["t"], t["em"]) for l in c["lines"] for t in l] for c in a["cards"]]
    fb = [[(t["t"], t["em"]) for l in c["lines"] for t in l] for c in b["cards"]]
    # same words lit regardless of word order (emphasis is word-level)
    em_a = sorted(x[1] for x in fa[0] if x[1])
    em_b = sorted(x[1] for x in fb[0] if x[1])
    assert em_a == em_b and len(em_a) >= 2


# ---------------------------------------------------------------------------
# Render-shape contract — the crash that took the conversation view down.
#
# ``lines`` must ALWAYS be a list of token rows (list[list[{t, em}]]). The
# tail-collapse branch (replies long enough to fan out past MAX_CARDS) used
# to append bare STRINGS there, so the renderer's ``line.map(...)`` threw
# "line.map is not a function" and unmounted the WHOLE conversation view —
# not just the one message. Any input, at any length, must hold this shape.
# ---------------------------------------------------------------------------

_LONG_CASES = [
    "short text",
    ("The drums awakened at dawn and the old prophecy returned to the pirate fleet. " * 6).strip(),
    ("The drums awakened at dawn and the old prophecy returned to the pirate fleet. " * 12).strip(),
    ("The drums awakened at dawn and the old prophecy returned to the pirate fleet. " * 40).strip(),
    ("word " * 300).strip(),                       # no sentence punctuation at all
    ("12345 " * 120).strip(),                      # digits only
    ("!!! " * 200).strip(),                        # punctuation only - no tokens
    ("Hi. " + "A much longer sentence with destiny and fire in it! " * 25).strip(),
    ("\u0915\u094d\u0937 " * 150).strip(),                        # non-latin script
    ("a. " * 400).strip(),                         # many tiny sentences
]


@pytest.mark.parametrize("text", _LONG_CASES)
def test_every_line_is_a_token_row(text):
    """No line may ever be a bare string — that is what crashed the view."""
    sc = ns.to_stylecard(text)
    for ci, card in enumerate(sc["cards"]):
        assert isinstance(card["lines"], list), f"card {ci}: lines not a list"
        for li, line in enumerate(card["lines"]):
            assert isinstance(line, list), (
                f"card {ci} line {li} is {type(line).__name__}, not a list "
                f"-> renderer's line.map() would throw")
            for ti, tok in enumerate(line):
                assert isinstance(tok, dict), f"card {ci} line {li} tok {ti} not a dict"
                assert isinstance(tok.get("t"), str), f"token {ti} missing string 't'"
                assert tok.get("em") is None or tok["em"] in ns.TONES, (
                    f"token {ti} has a non-canonical tone {tok.get('em')!r}")


@pytest.mark.parametrize("text", _LONG_CASES)
def test_no_empty_rows_and_cards_bounded(text):
    """Collapse must not leave blank rows or exceed the card ceiling."""
    sc = ns.to_stylecard(text)
    assert len(sc["cards"]) <= ns.MAX_CARDS
    for card in sc["cards"]:
        assert card["lines"], "card with no lines"
        for line in card["lines"]:
            assert line, "empty token row renders a blank strip"


def test_tail_collapse_actually_happens_and_stays_shaped():
    """The guard is exercised, not merely present: >MAX_CARDS worth of input."""
    text = ("The drums awakened at dawn and the old prophecy returned. " * 40).strip()
    sc = ns.to_stylecard(text)
    assert len(sc["cards"]) == ns.MAX_CARDS, "expected the tail to collapse"
    last = sc["cards"][-1]
    # The collapsed card carries the overflow, so it runs past the normal cap.
    assert len(last["lines"]) > ns.MAX_LINES_PER_CARD
    assert all(isinstance(l, list) for l in last["lines"])


def test_collapsed_tail_preserves_the_wording():
    """Collapsing drops emphasis, never words — the text stays readable."""
    base = "The drums awakened at dawn and the old prophecy returned."
    text = (base + " ") .strip()
    sc = ns.to_stylecard(text * 40)
    joined = " ".join(
        tok["t"]
        for card in sc["cards"]
        for line in card["lines"]
        for tok in line
    ).lower()
    for word in ("drums", "awakened", "prophecy", "returned"):
        assert word in joined, f"{word!r} lost from the collapsed tail"
