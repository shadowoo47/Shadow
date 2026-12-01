"""Round 6: automation replies, tab/app close, thinking filler."""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "NLUI", ROOT / "NLUI" / "Nexus"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import quick_commands as qc  # type: ignore  # noqa: E402
from Nexus import manager as m  # type: ignore  # noqa: E402

OPENING_POOLS = ("_OPENING", "_SEARCH_OPENING", "_PLAY_OPENING", "_PLAY_POPULAR_OPENING",
                 "_APP_OPENING", "_KNOWLEDGE_OPENING", "_CLOSING", "_KILL_OPENING",
                 "_UNDO_OPENING", "_TABTASK_OPENING", "_WEATHER_OPENING")


def test_openings_leave_sir_to_the_confirm():
    # "If you must, sir. Firefox is open, sir." said "sir" twice.
    for name in OPENING_POOLS:
        for line in getattr(qc, name):
            assert "sir" not in line.lower(), (name, line)


def test_search_opening_does_not_echo_the_query():
    assert not any("{query}" in line for line in qc._SEARCH_OPENING)


def test_youtube_titles_are_sayable():
    assert qc._clean_title("Lofi Girl | beats to relax/study to") == "Lofi Girl"
    assert qc._clean_title("Tum Hi Ho (Official Video) | Aashiqui 2 | #arijit") == "Tum Hi Ho"
    assert qc._clean_title("तुम ही हो") == ""
    assert "|" not in qc._play_line(qc._clean_title("A | B | C"))


def test_untitled_play_does_not_say_it():
    assert qc._play_line("") in qc._PLAY_URL_CONFIRM


def test_time_is_said_once():
    cmd = qc.match("what time is it")
    assert cmd is not None and qc.opening_line(cmd) == ""


def test_missing_app_fallback_is_honest():
    for line in qc._OPEN_FALLBACK:
        assert "{query}" in line and "sir" in line


def test_think_filler_varies():
    seen = {qc.think_filler() for _ in range(len(qc._THINK_FILLER))}
    assert len(seen) == len(qc._THINK_FILLER)


def test_filler_fires_when_the_brain_is_silent():
    async def slow():
        await asyncio.sleep(0.3)
        yield type("E", (), {"type": "response.delta", "text": "Hi"})()

    async def run():
        return [x async for x in m._with_filler(slow(), 0.05)]

    out = asyncio.run(run())
    assert out[0] is m._FILLER_TICK and out[1].type == "response.delta"


def test_no_filler_when_words_arrive_quickly():
    async def quick():
        yield type("E", (), {"type": "response.delta", "text": "Hi"})()

    async def run():
        return [x async for x in m._with_filler(quick(), 0.5)]

    assert m._FILLER_TICK not in asyncio.run(run())
