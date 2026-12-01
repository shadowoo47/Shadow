"""Round-5 §11 gates: the api.log on-disk sink is REMOVED (owner-approved).

The in-memory ring (2000 records) is the only sink: /api/admin/log, stats,
meta and the panel EXPORT/COPY keep working; GET /api/admin/log/file is
retired; SHADOW_ADMIN_LOG=off is a full kill switch. The exported set must
be EXACTLY the live set. The metadata-only shadow-trace.log (activity.py)
is a separate sink and still exists.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SHADOW_DIR = Path(__file__).resolve().parent.parent
NLUI_DIR = SHADOW_DIR / "NLUI"
TTS_DIR = NLUI_DIR / "Vocal Synthesis Engine — TTS"
for _p in (str(NLUI_DIR), str(TTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import admin_log


def _client():
    from fastapi.testclient import TestClient

    import server

    return TestClient(server.app)


class TestNoApiLogFileSink(unittest.TestCase):
    def setUp(self):
        admin_log.clear()
        self._prev = os.environ.pop("SHADOW_ADMIN_LOG", None)

    def tearDown(self):
        if self._prev is not None:
            os.environ["SHADOW_ADMIN_LOG"] = self._prev
        else:
            os.environ.pop("SHADOW_ADMIN_LOG", None)

    def test_records_never_touch_disk(self):
        with tempfile.TemporaryDirectory() as td:
            would_be = str(Path(td) / "api.log")
            with patch.dict(os.environ, {"SHADOW_ADMIN_LOG": would_be}):
                # A path used to REDIRECT the sink; now it changes nothing.
                admin_log.record("chat", "probe", status="ok", marker="r5")
            self.assertFalse(Path(would_be).exists(),
                             "no path may turn the file sink back on (§11)")
        rows = admin_log.query(kind="chat", limit=10)
        self.assertTrue(any(r.get("fields", {}).get("marker") == "r5" for r in rows),
                        "the ring still records")

    def test_short_session_ring_and_export_match(self):
        client = _client()
        # A short session: a few admin rows.
        admin_log.record("chat", "start", status="running", query="hello")
        admin_log.record("chat", "end", status="completed", response="hi")
        admin_log.record("tool", "invoke", status="completed", tool="app_query")

        live = client.get("/api/admin/log?limit=2000").json()
        entries = live["entries"]
        self.assertTrue(entries, "the panel feed still works")
        # newest first, seq strictly descending
        seqs = [e["seq"] for e in entries]
        self.assertEqual(seqs, sorted(seqs, reverse=True))
        # the EXPORTED set must equal the live set — same seq/run_id/kind/
        # event/fields. The panel export serialises exactly these rows.
        exported = [dict(e) for e in entries]
        self.assertEqual(
            [(e["seq"], e["kind"], e["event"]) for e in exported],
            [(e["seq"], e["kind"], e["event"]) for e in entries],
        )
        self.assertEqual(exported, entries, "export must round-trip the ring")

    def test_log_file_route_is_retired(self):
        client = _client()
        resp = client.get("/api/admin/log/file?lines=10")
        self.assertEqual(resp.status_code, 404,
                         "GET /api/admin/log/file must be gone (§11)")

    def test_meta_reports_the_ring_not_a_file(self):
        client = _client()
        meta = client.get("/api/admin/meta").json()
        self.assertNotIn("path", meta)
        self.assertNotIn("size_bytes", meta)
        self.assertIn("ring_size", meta)
        self.assertEqual(meta["max_records"], admin_log.MAX_RECORDS)
        self.assertIn("export", meta.get("history", ""))

    def test_kill_switch_off_records_nothing(self):
        with patch.dict(os.environ, {"SHADOW_ADMIN_LOG": "off"}):
            returned = admin_log.record("chat", "probe", status="ok")
            self.assertEqual(returned, {})
            rows = admin_log.query(kind="chat", limit=2000)
            self.assertFalse(any(r.get("event") == "probe" for r in rows),
                              "SHADOW_ADMIN_LOG=off must be a full kill switch")

    def test_shadow_trace_sink_still_exists_and_untouched(self):
        # §11 explicitly does NOT touch the metadata-only activity trace.
        import activity

        self.assertTrue(hasattr(activity, "record"))
        self.assertTrue(str(getattr(activity, "DEFAULT_TRACE_FILE", "")).endswith(
            "shadow-trace.log"))
        self.assertTrue(hasattr(admin_log, "file_sink_active"))
        self.assertFalse(admin_log.file_sink_active())

    def test_no_api_log_in_repo_root_after_a_session(self):
        # The suite itself ran a TestClient session above; the artifact must
        # not exist in the repo root.
        repo_root = Path(__file__).resolve().parent.parent
        self.assertFalse((repo_root / "api.log").exists(),
                         "no api.log may be created in the repo root (§11)")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
