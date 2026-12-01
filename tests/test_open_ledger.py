"""Open-ledger unit tests — Shadow's ownership memory (turn-15).

Doctrine under test: Shadow closes ONLY what it opened. The ledger
groups opens by spoken sentence (batch), expires undo trust (UNDO_TTL)
before ownership trust (OWN_TTL), and never grows unbounded.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NLUI"))

from open_ledger import MAX_ENTRIES, OWN_TTL, UNDO_TTL, OpenLedger  # noqa: E402


def _frozen(led, t):
    led._now = lambda: t  # noqa: SLF001 — test seam by design


def test_batch_grouping_and_latest():
    led = OpenLedger()
    _frozen(led, 100.0)
    b = led.begin_batch()
    led.add("web", "youtube", "YouTube", hwnd=1, batch=b)
    led.add("web", "google", "Google", hwnd=2, batch=b)
    led.add("app", "notepad", "Notepad", batch=led.begin_batch())
    assert led.latest().target == "notepad"
    assert [e.target for e in led.latest_batch()] == ["notepad"]
    led.remove(led.latest())
    assert led.latest().target == "google"
    assert [e.target for e in led.latest_batch()] == ["youtube", "google"]


def test_ttl_windows_undo_vs_ownership():
    led = OpenLedger()
    _frozen(led, 0.0)
    led.add("web", "youtube", "YouTube", hwnd=1)
    led._now = lambda: UNDO_TTL + 1  # undo trust gone, ownership alive
    assert led.latest() is None and led.latest_batch() == []
    assert led.find("youtube") is not None
    led._now = lambda: OWN_TTL + 1  # ownership gone too
    assert led.find("youtube") is None


def test_find_is_case_and_space_insensitive():
    led = OpenLedger()
    _frozen(led, 0.0)
    led.add("web", "youtube", "You Tube", hwnd=1)
    assert led.find("YOUTUBE") is not None
    assert led.find("youtube") is not None
    assert led.find("youtube music") is None
    assert led.find("") is None


def test_ledger_bounded():
    led = OpenLedger()
    _frozen(led, 0.0)
    for i in range(MAX_ENTRIES + 6):
        led.add("web", f"site{i}", f"Site{i}", hwnd=i)
    snap = led.snapshot()
    assert len(snap) == MAX_ENTRIES
    assert snap[0].target == f"site{6}"      # oldest evicted
    assert snap[-1].target == f"site{MAX_ENTRIES + 5}"


def test_drop_app_and_remove_missing():
    led = OpenLedger()
    _frozen(led, 0.0)
    led.add("app", "notepad", "Notepad")
    led.add("web", "youtube", "YouTube", hwnd=1)
    led.drop_app("notepad")
    led.drop_app("ghost-app")  # no-op, never raises
    assert [e.target for e in led.snapshot()] == ["youtube"]


def test_find_all_newest_first():
    led = OpenLedger()
    _frozen(led, 0.0)
    led.add("web", "youtube", "YouTube", hwnd=1)
    led.add("web", "youtube", "YouTube", hwnd=2)
    hits = led.find_all("youtube")
    assert [e.hwnd for e in hits] == [2, 1]
