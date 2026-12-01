"""Round 2: latency budget and result-aware butler narration."""

import asyncio
import importlib.util
import re
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "NLUI", ROOT / "NLUI" / "Nexus"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import quick_commands  # type: ignore  # noqa: E402
from Nexus import manager as m  # type: ignore  # noqa: E402


def _intent(kind, subject=""):
    return types.SimpleNamespace(kind=kind, subject=subject)


def test_folder_listing_is_not_called_a_search():
    line = m._narrate_one(_intent("view_folder", "downloads"), "file_explorer_query", True,
                          {"action": "view", "folder": "Downloads", "count": 1, "entries": []})
    assert line == "Downloads has 1 item in it, sir."
    assert "match" not in line


def test_empty_folder():
    line = m._narrate_one(_intent("view_folder", "x"), "file_explorer_query", True,
                          {"action": "view", "folder": "Inbox", "count": 0})
    assert line == "Inbox is empty, sir."


def test_opened_folder_names_the_leaf():
    line = m._narrate_one(_intent("open_folder", "docs"), "file_explorer_query", True,
                          {"action": "open_folder", "opened": "C:\\Users\\me\\Documents"})
    assert line == "Documents is open, sir."


def test_missing_app_offers_web():
    line = m._narrate_one(_intent("open_app", "photoshop"), "app_query", False, {})
    assert "no Photoshop" in line and line.endswith("?")


def test_mixed_results_say_what_failed():
    results = [(_intent("open_app", "spotify"), "app_query", True, {}),
               (_intent("open_app", "notion"), "app_query", False, {})]
    assert m._narrate_routed(results) == "1 of the 2 went through; Notion didn't, sir."


def test_all_ok_names_everything():
    results = [(_intent("open_app", "spotify"), "app_query", True, {}),
               (_intent("open_app", "notion"), "app_query", True, {})]
    assert m._narrate_routed(results) == "Spotify and Notion are all done, sir."


def test_classifier_budget_falls_through(monkeypatch):
    async def slow_route(query):
        await asyncio.sleep(5)

    fake = types.SimpleNamespace(route_async=slow_route)
    monkeypatch.setitem(sys.modules, "query_classification", fake)
    monkeypatch.setattr(m, "ROUTE_BUDGET_S", 0.1)
    t0 = time.perf_counter()
    assert asyncio.run(m._classify("open spotify")) is None
    assert time.perf_counter() - t0 < 1.0


def test_fill_never_speaks_a_placeholder():
    out = quick_commands._fill("{app} is open, {who}.", app="Spotify")
    assert "{" not in out and "}" not in out


def _load_qc():
    spec = importlib.util.spec_from_file_location("qc_lat", ROOT / "NLUI" / "query_classification.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["qc_lat"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_openings_never_repeat_back_to_back():
    qc = _load_qc()
    for kind, pool in qc._OPENING_LINES.items():
        if len(pool) < 2:
            continue
        prev = None
        for _ in range(30):
            line = qc._pick_opening(kind, "spotify")
            assert line != prev and "{" not in line
            assert not re.search(r"!", line)
            prev = line


def test_endpointing_lets_the_words_choose_the_wait():
    pytest = __import__("pytest")
    se = pytest.importorskip("stream_engine")
    assert se.endpoint_silence_for("open spotify") == se.ENDPOINT_HOLD_SECONDS
    assert se.endpoint_silence_for("play something and") == se.ENDPOINT_MIDTHOUGHT_SECONDS
    assert se.endpoint_silence_for("remind me to") == se.ENDPOINT_MIDTHOUGHT_SECONDS
    assert se.endpoint_silence_for("stop") == se.ENDPOINT_PROBE_SECONDS
    assert se.endpoint_silence_for("hang up.") == se.ENDPOINT_PROBE_SECONDS
    assert se.ENDPOINT_PROBE_SECONDS < se.ENDPOINT_HOLD_SECONDS < se.ENDPOINT_MIDTHOUGHT_SECONDS
