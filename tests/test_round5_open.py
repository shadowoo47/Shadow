"""Round-5 open gates (§4 system-first for EVERY name, §5 executed target).

Evidence this locks down (owner's real-machine run, api log seq):
  seq 343  "open lenovo vantage" -> "couldn't find on this machine or the
           web" — a UWP/Store app invisible to App Paths/Start Menu/PATH.
  seq 355  "open tiktok"         -> tiktok.com website (SITES hit won
           without consulting the system).
  seq 374  "open brave"          -> the app launched on the owner's machine
           but the admin record carried the parse-time Google URL because
           launch results had no url field (§5 gap, reproduced in-repo).
"""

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

import app_query
import quick_commands
from quick_commands import QuickCommand

import open_ledger

open_ledger.ledger.clear()


def _reset_uwp_cache():
    app_query._uwp_cache["apps"] = []
    app_query._uwp_cache["ts"] = 0.0


class TestUwpResolution(unittest.TestCase):
    """§4: UWP/Store apps resolve via Get-StartApps + shell:AppsFolder."""

    def setUp(self):
        self._win = app_query._IS_WINDOWS
        app_query._IS_WINDOWS = True
        _reset_uwp_cache()
        self.calls = {"n": 0}

        def fake_start_apps():
            self.calls["n"] += 1
            return [
                {"name": "Lenovo Vantage",
                 "appid": "E6957D3B.LenovoCompanion_k1t0vx0dhtc5j!App"},
                {"name": "TikTok",
                 "appid": "BytedancePte.Ltd.TikTok_9h1kw0fzvrrhp!App"},
                {"name": "Notepad",
                 "appid": r"C:\Windows\system32\notepad.exe"},
            ]

        self._orig = app_query._get_start_apps
        app_query._get_start_apps = fake_start_apps

    def tearDown(self):
        app_query._IS_WINDOWS = self._win
        app_query._get_start_apps = self._orig
        _reset_uwp_cache()

    def test_lenovo_vantage_resolves_to_appsfolder(self):
        r = app_query.find_uwp_app("lenovo vantage")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["how"], "uwp_startapps")
        self.assertEqual(
            r["target"],
            r"shell:AppsFolder\E6957D3B.LenovoCompanion_k1t0vx0dhtc5j!App",
        )

    def test_get_start_apps_list_is_cached(self):
        # Exercise the REAL _get_start_apps cache: fake the PowerShell
        # subprocess and count spawns — one per cache lifetime, not per
        # lookup.
        import subprocess as sp

        payloads = [
            {"Name": "Lenovo Vantage",
             "AppID": "E6957D3B.LenovoCompanion_k1t0vx0dhtc5j!App"},
            {"Name": "TikTok", "AppID": "BytedancePte.Ltd.TikTok_9h1kw0fzvrrhp!App"},
        ]
        spawns = {"n": 0}

        class _FakeProc:
            returncode = 0
            stdout = __import__("json").dumps(payloads).encode()

        def fake_run(args, **kw):
            spawns["n"] += 1
            return _FakeProc()

        app_query._get_start_apps = self._orig  # restore the real one
        _reset_uwp_cache()
        with patch.object(sp, "run", fake_run):
            for _ in range(3):
                a = app_query.find_uwp_app("lenovo vantage")
                b = app_query.find_uwp_app("tiktok")
                self.assertTrue(a["ok"] and b["ok"], (a, b))
            self.assertEqual(spawns["n"], 1, "Get-StartApps must be cached")
        _reset_uwp_cache()

    def test_spoken_punctuation_folds(self):
        r = app_query.find_uwp_app("Lenovo Vantage!")
        self.assertTrue(r["ok"], r)

    def test_find_installed_falls_through_to_uwp(self):
        r = app_query.find_installed("tiktok")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["how"], "uwp_startapps")
        self.assertIn("BytedancePte.Ltd.TikTok", r["target"])

    def test_classic_apps_are_not_matched_by_appid(self):
        # A classic .exe AppID must not satisfy a UWP name lookup.
        r = app_query.find_uwp_app("notepad")
        self.assertFalse(r["ok"], r)

    def test_uwp_launch_uses_explorer_with_list_args(self):
        seen = {}

        import subprocess as sp

        def fake_popen(args, **kw):
            seen["args"] = args
            return object()

        with patch.object(sp, "Popen", fake_popen):
            r = app_query.launch_discovered(
                "tiktok", r"shell:AppsFolder\BytedancePte.Ltd.TikTok_9h1kw0fzvrrhp!App")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["how"], "uwp_startapps")
        self.assertEqual(seen["args"][0], "explorer.exe")
        # §5: the executed target is carried in the result.
        self.assertEqual(
            r["url"], r"shell:AppsFolder\BytedancePte.Ltd.TikTok_9h1kw0fzvrrhp!App"
        )
        # the whole command is a 2-element list — never a shell string
        self.assertEqual(len(seen["args"]), 2)


class TestLaunchAnySystemFirst(unittest.TestCase):
    """§4 in the tool path: the app never loses to a website."""

    def test_installed_app_beats_known_website(self):
        # "tiktok" is a KNOWN_WEBSITES/SITES name — with the app installed
        # (find_installed hit) launch_any must launch the app.
        with patch.object(app_query, "find_installed",
                          lambda n: {"ok": True, "app": "tiktok", "how": "uwp_startapps",
                                     "target": r"shell:AppsFolder\TikTok!App"}), \
             patch.object(app_query, "launch_discovered",
                          lambda app, target: {"ok": True, "action": "open_app",
                                               "app": app, "how": "uwp_startapps",
                                               "url": target}):
            r = app_query.launch_any("tiktok")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["how"], "uwp_startapps")
        self.assertNotIn("http", str(r.get("url", "")))

    def test_web_fallback_survives_a_resolution_miss(self):
        with patch.object(app_query, "find_installed",
                          lambda n: {"ok": False, "reason": "not_installed"}), \
             patch.object(app_query, "_os_open_app",
                          lambda n: {"ok": False, "reason": "not_found"}), \
             patch.object(app_query, "KNOWN_WEBSITES",
                          {"canva": "https://www.canva.com"}), \
             patch.object(app_query, "_open_website",
                          lambda url, display: {"ok": True, "action": "open_app",
                                                "app": display, "how": "website",
                                                "url": url}):
            r = app_query.launch_any("canva")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["how"], "website")


class TestSystemFirstForEveryOpen(unittest.TestCase):
    """§4 in the quick-command path: EVERY 'open' consults the system
    first — including SITES hits (TikTok) and address-bar names."""

    def _browser_stub(self, sink):
        def fake_perform(action, **kwargs):
            sink["url"] = kwargs.get("url")
            sink["own_window"] = kwargs.get("own_window")
            return {"ok": True, "url": kwargs.get("url"), "hwnd": None, "ref": None}
        return lambda: (object(), fake_perform)

    def setUp(self):
        open_ledger.ledger.clear()

    def test_open_tiktok_launches_installed_app_not_website(self):
        sink: dict = {}
        cmd = quick_commands.match("open tiktok")
        self.assertEqual(cmd.kind, "open")
        with patch.object(app_query, "find_installed",
                          lambda n: {"ok": True, "app": "tiktok",
                                     "how": "uwp_startapps",
                                     "target": r"shell:AppsFolder\TikTok!App"}), \
             patch.object(app_query, "launch_discovered",
                          lambda app, target: {"ok": True, "action": "open_app",
                                               "app": app, "how": "uwp_startapps",
                                               "url": target}), \
             patch.object(quick_commands, "_browser", self._browser_stub(sink)):
            line, ok, result = quick_commands.finish(cmd, "")
        self.assertTrue(ok)
        self.assertEqual(result["how"], "uwp_startapps")
        # the website was never opened
        self.assertFalse(sink.get("url"), sink)
        # §5: the EXECUTED target (AppID), not the website URL
        self.assertTrue(str(result.get("url", "")).startswith("shell:AppsFolder\\"))
        # the ledger entry keeps the resolved target for §6 close
        entry = open_ledger.ledger.latest()
        self.assertEqual(entry.kind, "app")
        self.assertEqual(entry.url, r"shell:AppsFolder\TikTok!App")

    def test_open_youtube_without_app_still_opens_the_website(self):
        sink: dict = {}
        cmd = quick_commands.match("open youtube")
        with patch.object(app_query, "find_installed",
                          lambda n: {"ok": False, "reason": "not_installed"}), \
             patch.object(quick_commands, "_browser", self._browser_stub(sink)):
            line, ok, result = quick_commands.finish(cmd, "")
        self.assertTrue(ok)
        self.assertIn("youtube.com", str(sink.get("url")))
        entry = open_ledger.ledger.latest()
        self.assertEqual(entry.kind, "web")

    def test_domain_open_skips_the_system_lookup(self):
        # "open mydev.io" is an explicit domain — a Get-StartApps spawn
        # cannot help; the site opens directly.
        sink: dict = {}
        cmd = quick_commands.match("open mydev.io")
        self.assertEqual(cmd.kind, "open")
        find_calls = []

        def fake_find(name):
            find_calls.append(name)
            return {"ok": False, "reason": "not_installed"}

        with patch.object(app_query, "find_installed", fake_find), \
             patch.object(quick_commands, "_browser", self._browser_stub(sink)):
            line, ok, result = quick_commands.finish(cmd, "")
        self.assertTrue(ok)
        self.assertEqual(find_calls, [], "a domain open must not hit the system lookup")
        self.assertIn("mydev.io", str(sink.get("url")))

    def test_launch_results_carry_the_executed_target(self):
        # §5 for the allowlist: launch() must report the exe it startfile'd.
        with patch.object(app_query, "_IS_WINDOWS", True), \
             patch.object(app_query, "APPS",
                          {"firefox": {"display": "Firefox", "win_exe": "firefox.exe",
                                       "win_local": "", "linux_bin": []}}), \
             patch.object(app_query, "_ALIASES", {"firefox": "firefox"}), \
             patch("os.startfile", lambda p: None, create=True):
            r = app_query.launch("firefox")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["url"], "firefox.exe",
                         "allowlist launch must carry the executed target")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
