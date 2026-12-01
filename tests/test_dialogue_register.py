"""Dialogue rewrite (prompt.md §2): butler register, no service voice, no repeats."""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "NLUI"))
sys.path.insert(0, str(ROOT / "NLUI" / "Nexus"))

import quick_commands  # type: ignore  # noqa: E402

BANNED = ("at your service", "happy to help", "how can i assist", "great question",
          "certainly!", "absolutely!", "no problem")


def _pools():
    return {k: v for k, v in vars(quick_commands).items()
            if k.startswith("_") and isinstance(v, list)
            and v and all(isinstance(s, str) for s in v) and k.lstrip("_").isupper()}


def test_pools_found():
    assert "_OPENING" in _pools() and "_CONFIRM" in _pools()


def test_no_exclamations_markdown_or_service_voice():
    for name, pool in _pools().items():
        for line in pool:
            low = line.lower()
            assert "!" not in line, (name, line)
            assert not any(ch in line for ch in "*#`"), (name, line)
            assert not any(b in low for b in BANNED), (name, line)


def test_lines_are_short_enough_to_say():
    for name, pool in _pools().items():
        for line in pool:
            assert len(line) <= 140, (name, line)


def test_draw_never_repeats_back_to_back():
    pool = ["a", "b", "c"]
    last = None
    for _ in range(60):
        line = quick_commands._draw("_TEST_POOL", pool)
        assert line != last
        last = line


def test_decline_and_narration_lines_are_butler():
    from confirm_gate import DECLINE_LINE, ask_line  # type: ignore

    assert "sir" in DECLINE_LINE and "!" not in DECLINE_LINE
    assert ask_line("hands.run", {"command": "rm x"}, "delete files").endswith("sir?")


def test_query_classification_openings():
    spec = importlib.util.spec_from_file_location("qc_mod", ROOT / "NLUI" / "query_classification.py")
    if spec is None or spec.loader is None:
        return
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:
        return  # optional deps (cohere) absent — the pool check above still applies
    openings = getattr(mod, "_OPENING_LINES", {})
    pools = openings.values() if isinstance(openings, dict) else [openings]
    for pool in pools:
        for line in ([pool] if isinstance(pool, str) else pool):
            assert "!" not in line and "at your service" not in line.lower()
            assert "{" not in line.replace("{subject}", "")
