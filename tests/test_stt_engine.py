"""Tests for STT streaming engine, VAD, and event protocol."""

import time
import unittest
from pathlib import Path
import sys

SHADOW_DIR = Path(__file__).resolve().parent.parent
NLUI_DIR = SHADOW_DIR / "NLUI"
if str(NLUI_DIR) not in sys.path:
    sys.path.insert(0, str(NLUI_DIR))

import stream_engine


class TestSTTEngine(unittest.TestCase):
    def test_pipeline_status(self):
        status = stream_engine.get_stt_pipeline_status()
        self.assertIn("ready", status)
        self.assertIn("loading", status)
        self.assertIn("model", status)
        self.assertIn("vad_available", status)
        self.assertIsInstance(status["vad_available"], bool)

    def test_session_events_and_cancellation(self):
        events = []
        session = stream_engine.AudioStreamSession(lambda e: events.append(e))

        # Feed silence frames (320 samples = 640 bytes)
        silence_frame = b"\x00" * 640
        for _ in range(5):
            session.feed_pcm_chunk(silence_frame)

        # Cancel should immediately clear without emitting final text
        session.cancel()
        time.sleep(0.1)
        final_events = [e for e in events if e.get("type") == "final"]
        self.assertEqual(len(final_events), 0)


if __name__ == "__main__":
    unittest.main()
