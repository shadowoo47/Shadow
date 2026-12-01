"""Wake-prefix routing (prompt.md §5)."""

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "NLUI" / "Nexus"))

from wake_routing import advice_block, query_hash, strip_wake  # type: ignore  # noqa: E402


def test_prefix_forms_are_stripped():
    assert strip_wake("Hey Shadow, open three tabs") == "open three tabs"
    assert strip_wake("SHADOW: delete /tmp/x") == "delete /tmp/x"
    assert strip_wake("shadow what time is it") == "what time is it"
    assert strip_wake("  hey shadow!  play music") == "play music"


def test_no_prefix_means_unchanged_path():
    for text in ("what time is it", "open shadow", "shadowing a colleague", "", "the shadow knows"):
        assert strip_wake(text) is None, text


def test_advice_block_is_trusted_advice_only():
    intents = [SimpleNamespace(kind="app", subject="spotify", confidence=0.91)]
    block = advice_block("open spotify", intents, "ok")
    assert block["label"] == "ROUTING ADVICE"
    assert block["untrusted"] is False
    assert "intent: app" in block["content"] and "0.91" in block["content"]
    assert "advice" in block["content"].lower()


def test_unavailable_classifier_still_advises():
    block = advice_block("do a thing", [], "unavailable")
    assert "classifier: unavailable" in block["content"]
    assert "intent: none" in block["content"]


def test_trace_hash_never_contains_text():
    h = query_hash("delete my secret folder")
    assert len(h) == 16 and "secret" not in h
    assert h == query_hash("delete my secret folder")
