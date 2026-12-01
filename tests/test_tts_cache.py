"""Tests for TTS caching, performance, voices, and synthesis."""

import time
import unittest
from pathlib import Path
import sys

SHADOW_DIR = Path(__file__).resolve().parent.parent
TTS_DIR = SHADOW_DIR / "NLUI" / "Vocal Synthesis Engine — TTS"
NLUI_DIR = SHADOW_DIR / "NLUI"
for p in [str(TTS_DIR), str(NLUI_DIR)]:
    if p not in sys.path:
        sys.path.insert(0, p)

import server
from fastapi.testclient import TestClient


class TestTTSCache(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(server.app)

    def test_edge_tts_synthesis_and_caching(self):
        body = {
            "provider": "edge-tts",
            "text": "Testing text to speech caching mechanism.",
            "voice": "en-GB-RyanNeural",
        }
        # First call: renders or caches
        r1 = self.client.post("/api/synthesize", json=body)
        self.assertEqual(r1.status_code, 200)
        data1 = r1.json()
        self.assertIn("render", data1)
        self.assertGreater(data1["render"]["bytes"], 500)

        # Second call: must hit cache instantly
        t0 = time.time()
        r2 = self.client.post("/api/synthesize", json=body)
        elapsed = time.time() - t0
        self.assertEqual(r2.status_code, 200)
        data2 = r2.json()
        self.assertEqual(data1["render"]["name"], data2["render"]["name"])
        self.assertLess(elapsed, 0.5)

    def test_elevenlabs_starter_voices_only(self):
        r = self.client.get("/api/providers/elevenlabs/voices")
        self.assertEqual(r.status_code, 200)
        voices = r.json()
        self.assertGreater(len(voices), 0)
        # Ensure voices have gender and tone tags
        for v in voices:
            self.assertIn("gender", v)
            self.assertIn("tone", v)
            self.assertIn(v["gender"], ["Male", "Female", "Custom", ""])
            # Ensure no blocked library voice category
            self.assertNotEqual(v.get("category"), "library")


if __name__ == "__main__":
    unittest.main()
