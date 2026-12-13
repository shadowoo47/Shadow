"""Regression tests for realtime search URL extraction, encoding, ack dedup, and app catalog."""

from __future__ import annotations

import ast
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "NLUI") not in sys.path:
    sys.path.insert(0, str(ROOT / "NLUI"))


def _load_realtime_search():
    """Import NLUI/Nexus/realtime_search.py even in environments without httpx."""
    fake_httpx = types.ModuleType("httpx")
    fake_httpx.get = lambda *a, **kw: None
    fake_httpx.post = lambda *a, **kw: None
    had_httpx = "httpx" in sys.modules
    if not had_httpx:
        sys.modules["httpx"] = fake_httpx
    try:
        spec = importlib.util.spec_from_file_location(
            "shadow_realtime_search_test",
            ROOT / "NLUI" / "Nexus" / "realtime_search.py",
        )
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        if not had_httpx:
            sys.modules.pop("httpx", None)


class TestSearchUrlAndAckFixes(unittest.TestCase):
    def test_duckduckgo_extracts_and_unwraps_result_urls(self):
        rts = _load_realtime_search()
        sample_html = (
            '<div class="result">'
            '<a rel="nofollow" class="result__a" '
            'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.reuters.com%2Fworld%2Fstory-1&amp;rut=abc">'
            'Reuters <b>Headline</b></a>'
            '<a class="result__snippet" href="#">Breaking update.</a>'
            '</div>'
            '<div class="result">'
            '<a href="https://docs.python.org/3/" class="result__a">Python Docs</a>'
            '<a class="result__snippet" href="#">Official documentation.</a>'
            '</div>'
        )
        fake_resp = mock.Mock(status_code=200, text=sample_html)
        with mock.patch.object(rts.httpx, "post", return_value=fake_resp):
            results = rts._duckduckgo("test query", 5)

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].title, "Reuters Headline")
        self.assertEqual(results[0].url, "https://www.reuters.com/world/story-1")
        self.assertEqual(results[0].engine, "DuckDuckGo")
        self.assertEqual(results[1].url, "https://docs.python.org/3/")

        rts._cache.clear()
        with mock.patch.object(rts, "_tavily", return_value=[]), \
             mock.patch.object(rts, "_duckduckgo", return_value=results):
            block = rts.gather("test query")
        self.assertIn("(source: www.reuters.com)", block)
        self.assertIn("(source: docs.python.org)", block)

    def test_wikipedia_percent_encodes_special_title_characters(self):
        rts = _load_realtime_search()
        search_resp = mock.Mock(
            status_code=200,
            json=lambda: {
                "query": {
                    "search": [
                        {"title": "C#", "snippet": "C sharp language"},
                        {"title": "AC/DC", "snippet": "Australian rock band"},
                    ]
                }
            },
        )
        requested_urls: list[str] = []

        def fake_get(url, **kwargs):
            requested_urls.append(url)
            if "w/api.php" in url:
                return search_resp
            return mock.Mock(status_code=200, json=lambda: {"extract": "Summary text."})

        with mock.patch.object(rts.httpx, "get", side_effect=fake_get):
            results = rts._wikipedia("C# and AC/DC", 2)

        self.assertEqual(len(results), 2)
        self.assertIn("https://en.wikipedia.org/api/rest_v1/page/summary/C%23", requested_urls)
        self.assertIn("https://en.wikipedia.org/api/rest_v1/page/summary/AC%2FDC", requested_urls)
        self.assertEqual(results[0].url, "https://en.wikipedia.org/wiki/C%23")
        self.assertEqual(results[1].url, "https://en.wikipedia.org/wiki/AC%2FDC")

    def test_quick_commands_escapes_special_search_and_wiki_characters(self):
        import quick_commands

        cmd_cpp = quick_commands.match("google search C++ tutorial")
        self.assertIsNotNone(cmd_cpp)
        self.assertIn("q=c%2B%2B+tutorial", cmd_cpp.url)

        cmd_rb = quick_commands.match("search R&B music")
        self.assertIsNotNone(cmd_rb)
        self.assertIn("q=r%26b+music", cmd_rb.url)

        cmd_csharp = quick_commands.match("search C# basics")
        self.assertIsNotNone(cmd_csharp)
        self.assertIn("q=c%23+basics", cmd_csharp.url)

        captured_urls: list[str] = []

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"extract": "AC/DC are an Australian rock band."}'

        def fake_urlopen(req, timeout=6):
            captured_urls.append(req.full_url)
            return _FakeResp()

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            summary, err = quick_commands._wiki_summary("AC/DC")

        self.assertEqual(err, "")
        self.assertIn("AC/DC", summary)
        self.assertEqual(
            captured_urls,
            ["https://en.wikipedia.org/api/rest_v1/page/summary/AC%2FDC"],
        )

    def test_realtime_check_ack_marks_spoke_any_ack(self):
        mgr_src = (ROOT / "NLUI" / "Nexus" / "manager.py").read_text(encoding="utf-8")
        marker = "if not _spoke_any_ack:\n                    # \"I'll check, sir.\""
        idx = mgr_src.find(marker)
        self.assertGreater(idx, -1, "realtime check_ack guard not found in manager.py")
        snippet = mgr_src[idx:idx + 360]
        self.assertIn("_spoke_any_ack = True", snippet)
        self.assertIn("quick_commands.check_ack()", snippet)

    def test_app_query_web_apps_has_no_duplicate_keys(self):
        src = (ROOT / "Tools" / "App-Query" / "app_query.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                seen: set[str] = set()
                for k in node.keys:
                    if isinstance(k, ast.Constant) and isinstance(k.value, str):
                        self.assertNotIn(k.value, seen, f"Duplicate dict key: {k.value!r}")
                        seen.add(k.value)


if __name__ == "__main__":
    unittest.main()
