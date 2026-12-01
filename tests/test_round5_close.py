"""Round-5 close gates (§6): close what Shadow opened, honestly.

Evidence this locks down (owner's real-machine run, api log seq):
  seq 130/167/305/391  close_last failed after web opens with copy blaming
                       "this machine" / "your machine" — wrong: the user's
                       PC IS the machine. The true reason is ownership: the
                       open reused the user's browser window, which is never
                       Shadow's to close.
  seq 305 -> 326       a FAILED close removed the ledger entry anyway, so
                       the next "close youtube" denied owning it at all.
  seq 185/409/410      close ollama/brave -> "not on the roster" while the
                       system-first open had launched them minutes earlier.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SHADOW_DIR = Path(__file__).resolve().parent.parent
NLUI_DIR = SHADOW_DIR / "NLUI"
APPQ_DIR = SHADOW_DIR / "Tools" / "App-Query"
for _p in (str(NLUI_DIR), str(APPQ_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import app_query
import quick_commands
import open_ledger

open_ledger.ledger.clear()


def _browser_stub(perform_impl):
    return lambda: (object(), perform_impl)


class TestFailedCloseKeepsLedgerEntry(unittest.TestCase):
    """seq 305 -> 326: a failed close must not erase ownership."""

    def setUp(self):
        open_ledger.ledger.clear()

    def test_entry_survives_a_handle_less_close(self):
        # A web open in the user's browser window: no hwnd, no ref.
        open_ledger.ledger.add("web", "youtube", "YouTube",
                               url="https://www.youtube.com/",
                               hwnd=None, ref=None)

        def fake_perform(action, **kwargs):
            return {"ok": True, "url": kwargs.get("url"), "hwnd": None, "ref": None}

        class _BQ:
            @staticmethod
            def close_opened(hwnd):
                return {"ok": False, "reason": "no_surgical_handle"}

        cmd = quick_commands.match("close that")
        self.assertIsNotNone(cmd)
        with patch.object(quick_commands, "_browser", _browser_stub(fake_perform)):
            line, ok, result = quick_commands.finish(cmd, "")
        self.assertFalse(ok)
        self.assertEqual(result.get("reason"), "no_surgical_handle")
        # THE FIX: the entry is still owned — a later "close youtube"
        # finds it instead of denying the ledger.
        self.assertIsNotNone(open_ledger.ledger.find_all("youtube"),
                             "failed close must keep the ledger entry")

    def test_honest_copy_no_machine_blaming(self):
        """The three owner-quoted blame lines must be gone for good."""
        source = Path(quick_commands.__file__).read_text(encoding="utf-8")
        for blame in (
            "No surgical handle on this machine",
            "this seat can't reach that window's handle",
            "The close needs your machine",
        ):
            self.assertNotIn(blame, source, f"machine-blaming copy survived: {blame}")
        # Round 6: a handle-less tab is now closed by its title; a miss says
        # what to do next instead of blaming anything.
        self.assertIn("Bring its window forward", source)

    def test_unknown_app_close_refuses_honestly(self):
        r = app_query.close_graceful("definitely-not-an-app-xyz")
        self.assertFalse(r["ok"])
        self.assertIn("don't recognise that app", str(r.get("message")))
        self.assertNotIn("roster", str(r.get("message")))


class TestCloseByResolvedTarget(unittest.TestCase):
    """§6: a system-first launch stores its resolved target; close uses it."""

    def setUp(self):
        open_ledger.ledger.clear()

    def test_app_entry_closes_via_resolved_target(self):
        # "open lenovo vantage" via UWP: spoken name is NOT allowlisted, the
        # ledger url carries the shell:AppsFolder AppID.
        open_ledger.ledger.add("app", "lenovo vantage", "Lenovo Vantage",
                               url=r"shell:AppsFolder\E6957D3B.LenovoCompanion_k1t0vx0dhtc5j!App")
        seen = {"target": None}

        def fake_perform(action, **kwargs):
            return {"ok": True, "url": kwargs.get("url"), "hwnd": None, "ref": None}

        def fake_close_target(target, display=""):
            seen["target"] = target
            return {"ok": True, "action": "close_app", "app": display,
                    "closed": 1, "graceful": True}

        cmd = quick_commands.match("close that")
        with patch.object(quick_commands, "_browser", _browser_stub(fake_perform)), \
             patch.object(app_query, "close_target", fake_close_target):
            line, ok, result = quick_commands.finish(cmd, "")
        self.assertTrue(ok)
        self.assertEqual(
            seen["target"],
            r"shell:AppsFolder\E6957D3B.LenovoCompanion_k1t0vx0dhtc5j!App",
        )
        # success removes the entry again
        self.assertIsNone(open_ledger.ledger.latest())


class TestCloseTarget(unittest.TestCase):
    """close_target match semantics (WM_CLOSE core faked — the real core
    needs a Windows desktop; the owner's run is the hardware A/B)."""

    def setUp(self):
        self._win = app_query._IS_WINDOWS
        app_query._IS_WINDOWS = True

    def tearDown(self):
        app_query._IS_WINDOWS = self._win

    def _with_core(self, windows):
        """windows: [{"cls": ..., "path": ..., }] -> captured match calls."""
        captured = {"matches": []}

        def fake_core(want, include_hidden=False):
            for info in windows:
                if info["cls"] not in app_query._SHELL_CLASSES and want(info):
                    captured["matches"].append(info)
            return len(captured["matches"])

        return fake_core, captured

    def test_exe_path_matches_by_image_name(self):
        fake_core, captured = self._with_core([
            {"cls": "Chrome_WidgetWin_1",
             "path": r"c:\program files\brave\brave.exe".replace("\\", "\\"),
             "image": "brave.exe"},
            {"cls": "Chrome_WidgetWin_1",
             "path": r"c:\program files\google\chrome\chrome.exe",
             "image": "chrome.exe"},
        ])
        with patch.object(app_query, "_win_close_core", fake_core):
            r = app_query.close_target(r"C:\Program Files\Brave\brave.exe", "Brave")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["closed"], 1)
        self.assertEqual(captured["matches"][0]["image"], "brave.exe")

    def test_uwp_target_matches_package_family(self):
        fake_core, captured = self._with_core([
            {"cls": "Windows.UI.Core.CoreWindow",
             "path": r"c:\program files\windowsapps\e6957d3b.lenovocompanion_1.2.3_x64__k1t0vx0dhtc5j\lenovocompanion.exe",
             "image": "lenovocompanion.exe"},
            {"cls": "Chrome_WidgetWin_1",
             "path": r"c:\program files\google\chrome\chrome.exe",
             "image": "chrome.exe"},
        ])
        with patch.object(app_query, "_win_close_core", fake_core):
            r = app_query.close_target(
                r"shell:AppsFolder\E6957D3B.LenovoCompanion_k1t0vx0dhtc5j!App",
                "Lenovo Vantage")
        self.assertTrue(r["ok"], r)
        self.assertEqual(captured["matches"][0]["image"], "lenovocompanion.exe")

    def test_lnk_target_matches_by_stem(self):
        fake_core, captured = self._with_core([
            {"cls": "Chrome_WidgetWin_1",
             "path": "c:\\users\\me\\appdata\\local\\program\\ollama\\ollama.exe",
             "image": "ollama.exe"},
        ])
        with patch.object(app_query, "_win_close_core", fake_core):
            r = app_query.close_target(r"C:\Users\me\Start Menu\Ollama.lnk", "Ollama")
        self.assertTrue(r["ok"], r)

    def test_no_window_is_an_honest_not_running(self):
        fake_core, _ = self._with_core([])
        with patch.object(app_query, "_win_close_core", fake_core):
            r = app_query.close_target(r"C:\Program Files\Brave\brave.exe", "Brave")
        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "not_running")

    def test_unclosable_target_refuses(self):
        r = app_query.close_target("some-random.txt", "a text file")
        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "not_closable")

    def test_allowlisted_name_keeps_curated_path(self):
        from unittest.mock import MagicMock

        cg = MagicMock(return_value={"ok": True, "closed": 1})
        with patch.object(app_query, "close_graceful", cg):
            r = app_query.close_target("firefox", "Firefox")
        self.assertTrue(r["ok"])
        cg.assert_called_once_with("firefox")


class TestOwnWindowConfig(unittest.TestCase):
    """§6: open.own_window (default false) — additive config."""

    def _config(self, content: str):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        tmp.write(content)
        tmp.close()
        self.addCleanup(Path(tmp.name).unlink)
        return Path(tmp.name)

    def test_default_is_off(self):
        with patch.object(quick_commands, "_CONFIG_PATH",
                          self._config('{"audio": {}}')):
            self.assertFalse(quick_commands._own_window_enabled())

    def test_opt_in_is_respected(self):
        with patch.object(quick_commands, "_CONFIG_PATH",
                          self._config('{"open": {"own_window": true}}')):
            self.assertTrue(quick_commands._own_window_enabled())

    def test_own_window_flows_to_the_open(self):
        sink: dict = {}

        def fake_perform(action, **kwargs):
            sink.update(kwargs)
            return {"ok": True, "url": kwargs.get("url"), "hwnd": None, "ref": None}

        cmd = quick_commands.match("open youtube")
        with patch.object(quick_commands, "_CONFIG_PATH",
                          self._config('{"open": {"own_window": true}}')), \
             patch.object(app_query, "find_installed",
                          lambda n: {"ok": False, "reason": "not_installed"}), \
             patch.object(quick_commands, "_browser", _browser_stub(fake_perform)):
            quick_commands.finish(cmd, "")
        self.assertIs(sink.get("own_window"), True)

    def test_default_keeps_tab_in_user_browser(self):
        sink: dict = {}

        def fake_perform(action, **kwargs):
            sink.update(kwargs)
            return {"ok": True, "url": kwargs.get("url"), "hwnd": None, "ref": None}

        cmd = quick_commands.match("open youtube")
        with patch.object(quick_commands, "_CONFIG_PATH",
                          self._config("{}")), \
             patch.object(app_query, "find_installed",
                          lambda n: {"ok": False, "reason": "not_installed"}), \
             patch.object(quick_commands, "_browser", _browser_stub(fake_perform)):
            quick_commands.finish(cmd, "")
        self.assertIs(sink.get("own_window"), False)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
