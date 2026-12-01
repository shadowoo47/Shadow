"""Round-4 open/play semantics: system-first resolution for the address-bar
fallback, search-flavoured confirmations, and the executed-URL recording."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SHADOW_DIR = Path(__file__).resolve().parent.parent
NLUI_DIR = SHADOW_DIR / "NLUI"
APPQ_DIR = SHADOW_DIR / "Tools" / "App-Query"
for _p in (str(NLUI_DIR), str(APPQ_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import quick_commands
from quick_commands import QuickCommand


def _address_bar_cmd(subject: str) -> QuickCommand:
    """The command the matcher builds for 'open <unknown single word>'."""
    # Exactly what match() builds for 'open <unknown single word>'
    # (quick_commands.py:1032-1034): site_label carries the raw target.
    return QuickCommand(
        "open", site=subject, site_label=subject, query=subject,
        url=f"https://www.google.com/search?q={subject}",
        search_engine="address_bar",
    )


def _stub_browser(url_sink: dict):
    """_browser() -> (bq, perform) with a recording, always-ok perform."""
    def fake_perform(action, **kwargs):
        url_sink["url"] = kwargs.get("url")
        return {"ok": True, "url": kwargs.get("url")}
    return lambda: (object(), fake_perform)


class TestSearchFlavouredConfirmation(unittest.TestCase):
    def test_address_bar_never_says_open(self):
        """Log A seq 129/130 regression: a search outcome must never speak
        'X is up. / X is open.' about the TARGET — the pool is
        search-flavoured and distinct from _CONFIRM."""
        import app_query

        cmd = _address_bar_cmd("codex")
        sink: dict = {}
        with patch.object(app_query, "find_installed",
                          lambda n: {"ok": False, "reason": "not_installed"}), \
             patch.object(quick_commands, "_browser", _stub_browser(sink)):
            for _ in range(30):  # every draw, not just one
                line, ok, _ = quick_commands.finish(cmd, "")
                self.assertTrue(ok)
                low = line.lower()
                self.assertNotIn("codex is open", low, f"OPEN line for a search: {line}")
                self.assertNotIn("codex is up", low, f"OPEN line for a search: {line}")

    def test_search_pool_is_distinct_and_full(self):
        self.assertGreaterEqual(len(quick_commands._SEARCH_CONFIRM), 20)
        self.assertIsNot(quick_commands._SEARCH_CONFIRM, quick_commands._CONFIRM)
        # No line may claim the TARGET is open/up — {site}/{query} is the
        # target placeholder. ("Search is up." is fine: it is about the
        # search, not the target.)
        for line in quick_commands._SEARCH_CONFIRM:
            low = line.lower()
            self.assertNotIn("{site} is open", low)
            self.assertNotIn("{site} is up", low)
            self.assertNotIn("{query} is open", low)
            self.assertNotIn("{query} is up", low)

    def test_real_site_open_keeps_open_flavour(self):
        """A KNOWN site open (youtube.com) keeps the normal open pool."""
        cmd = QuickCommand(
            "open", site="youtube", site_label="YouTube",
            query="youtube",
            url="https://www.youtube.com/", search_engine="",
        )
        sink: dict = {}
        with patch.object(quick_commands, "_browser", _stub_browser(sink)):
            for _ in range(30):
                line, ok, _ = quick_commands.finish(cmd, "")
                self.assertTrue(ok)
        self.assertIn("youtube.com", str(sink.get("url")))
        # the pool draws from _CONFIRM for real opens — any of its lines is valid


class TestSystemFirstResolution(unittest.TestCase):
    def test_installed_app_wins_over_search(self):
        """'open codex' with Codex installed on the system must LAUNCH the
        app, not open a Google search."""
        import app_query

        cmd = _address_bar_cmd("codex")
        calls = {}

        def fake_find(name):
            calls["found"] = name
            return {"ok": True, "app": "codex", "how": "start_menu",
                    "target": "C:/Start Menu/Codex.lnk"}

        def fake_launch(app, target):
            calls["launched"] = (app, target)
            return {"ok": True, "action": "open_app", "app": app,
                    "how": "system_resolved", "url": ""}

        with patch.object(app_query, "find_installed", fake_find), \
             patch.object(app_query, "launch_discovered", fake_launch):
            line, ok, result = quick_commands.finish(cmd, "")
        self.assertTrue(ok)
        self.assertEqual(calls.get("found"), "codex")
        self.assertEqual(calls.get("launched"), ("codex", "C:/Start Menu/Codex.lnk"))
        self.assertEqual(result.get("how"), "system_resolved")

    def test_nothing_installed_falls_to_search(self):
        import app_query

        cmd = _address_bar_cmd("definitely-not-an-app-xyz")
        opened = {}

        def fake_perform(action, **kwargs):
            opened["url"] = kwargs.get("url")
            return {"ok": True, "url": kwargs.get("url")}

        with patch.object(app_query, "find_installed",
                          lambda n: {"ok": False, "reason": "not_installed"}), \
             patch.object(quick_commands, "_browser",
                          lambda: (object(), fake_perform)):
            line, ok, result = quick_commands.finish(cmd, "")
        self.assertTrue(ok)
        self.assertIn("google.com/search", str(opened.get("url")))
        self.assertIn("google.com/search", result.get("url", ""))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
