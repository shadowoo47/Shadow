"""Round-5 audio gates (§3): browser audio-event endpoint + server-mic guard.

The browser owns BOTH audio devices (getUserMedia in, HTMLAudioElement out),
so §3.1 adds an additive POST /api/audio/event the browser uses to report
its own lifecycle boundaries (capture pair, track mutes, playback pair,
player_stop_hard fallback, devicechange, gum ok/fail) into the AUDIO trace
(terminal + admin log kind=audio). §3.5 refuses the legacy server-side mic
(/api/stt/listen/start) with 409 while any /ws/stt/stream session is live,
so the two can never fight over one capture device.
"""

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SHADOW_DIR = Path(__file__).resolve().parent.parent
NLUI_DIR = SHADOW_DIR / "NLUI"
TTS_DIR = NLUI_DIR / "Vocal Synthesis Engine — TTS"
for _p in (str(NLUI_DIR), str(TTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import admin_log  # noqa: E402
import stream_engine  # noqa: E402


def _client():
    from fastapi.testclient import TestClient

    import server

    return TestClient(server.app)


class TestBrowserAudioEventEndpoint(unittest.TestCase):
    def test_capture_start_event_lands_in_trace_and_admin_log(self):
        client = _client()
        before = len(admin_log.query(kind="audio", limit=2000))
        buf = io.StringIO()
        with redirect_stdout(buf):
            resp = client.post(
                "/api/audio/event",
                json={
                    "event": "capture_start",
                    "dir": "in",
                    "device": "Jabra Elite 75t (Headset)",
                    "sr": 48000,
                    "ch": 1,
                    "note": "getUserMedia ok; label via enumerateDevices",
                },
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["event"], "capture_start")
        self.assertTrue(body["traced"])
        self.assertIn("AUDIO seq=", buf.getvalue())
        self.assertIn('ev=capture_start', buf.getvalue())
        self.assertIn('dev="Jabra Elite 75t (Headset)"', buf.getvalue())
        self.assertIn("sr=48000", buf.getvalue())
        rows = admin_log.query(kind="audio", limit=2000)
        self.assertGreater(len(rows), before)
        newest = rows[0]
        self.assertEqual(newest["event"], "capture_start")
        self.assertEqual(
            newest.get("fields", {}).get("dev"), "Jabra Elite 75t (Headset)"
        )
        self.assertEqual(newest.get("fields", {}).get("sr"), 48000)

    def test_track_enabled_event_carries_the_enabled_flag(self):
        client = _client()
        buf = io.StringIO()
        with redirect_stdout(buf):
            resp = client.post(
                "/api/audio/event",
                json={"event": "track_enabled", "enabled": False,
                      "note": "TTS speaking — mic muted in software"},
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertIn("enabled=False", buf.getvalue())

    def test_unknown_event_is_refused(self):
        client = _client()
        resp = client.post("/api/audio/event", json={"event": "random_thing"})
        self.assertEqual(resp.status_code, 422)

    def test_every_spec_event_name_is_whitelisted(self):
        client = _client()
        for ev in ("capture_start", "capture_stop", "track_enabled",
                   "playback_start", "playback_stop", "player_stop_hard",
                   "devicechange", "gum_ok", "gum_fail"):
            resp = client.post("/api/audio/event", json={"event": ev})
            self.assertEqual(resp.status_code, 200, f"{ev} must be accepted")


class TestServerMicGuard(unittest.TestCase):
    def test_listen_start_refused_409_while_ws_session_live(self):
        client = _client()
        stream_engine.note_ws_session_open()
        try:
            resp = client.post("/api/stt/listen/start")
            self.assertEqual(resp.status_code, 409, resp.text)
            self.assertIn("/ws/stt/stream", resp.text)
        finally:
            stream_engine.note_ws_session_closed()

    def test_counter_pairs_and_never_goes_negative(self):
        self.assertEqual(stream_engine.live_ws_sessions(), 0)
        stream_engine.note_ws_session_open()
        stream_engine.note_ws_session_open()
        self.assertEqual(stream_engine.live_ws_sessions(), 2)
        stream_engine.note_ws_session_closed()
        stream_engine.note_ws_session_closed()
        stream_engine.note_ws_session_closed()  # clamped at zero
        self.assertEqual(stream_engine.live_ws_sessions(), 0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
