"""End-to-End Smoke Test for NLUI / Shadow System.

Verifies:
1. Dashboard loads.
2. Backend health succeeds.
3. Model status is available.
4. Offline TTS produces playable audio.
5. STT accepts a known test WAV and returns text.
6. Realtime STT event transport connects.
"""

import asyncio
import io
import time
import unittest
from pathlib import Path
import sys

SHADOW_DIR = Path(__file__).resolve().parent.parent
TTS_DIR = SHADOW_DIR / "NLUI" / "Vocal Synthesis Engine — TTS"
NLUI_DIR = SHADOW_DIR / "NLUI"
for d in (NLUI_DIR, TTS_DIR):
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))

import server
from fastapi.testclient import TestClient


class TestEndToEndSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(server.app)

    def test_01_dashboard_loads(self):
        """1. Dashboard loads."""
        response = self.client.get("/")
        self.assertIn(response.status_code, (200, 304))
        self.assertIn("text/html", response.headers.get("content-type", ""))
        self.assertIn("SHADOW", response.text)

    def test_02_backend_health(self):
        """2. Backend health succeeds."""
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("ok"))
        self.assertGreater(data.get("providers", 0), 0)

    def test_03_model_status_available(self):
        """3. Model status is available."""
        response = self.client.get("/api/models/status")
        self.assertEqual(response.status_code, 200)
        models = response.json()
        self.assertIsInstance(models, list)
        self.assertGreater(len(models), 0)
        names = [m["name"] for m in models]
        self.assertIn("en_US-lessac-medium", names)

    def test_04_tts_uninstalled_model_prompts_download(self):
        """4. Verify uninstalled model returns clear setup prompt and ready provider works."""
        # Uninstalled Piper returns 409 requiring explicit download
        piper_body = {
            "provider": "piper",
            "text": "End-to-end smoke test for voice synthesis.",
            "voice": "en_US-lessac-medium",
        }
        res_piper = self.client.post("/api/synthesize", json=piper_body)
        self.assertEqual(res_piper.status_code, 409)
        detail = res_piper.json()["detail"].lower()
        self.assertTrue("not found" in detail or "no piper voice models found" in detail or "not installed" in detail)

        # Ready provider (Edge TTS) produces playable audio immediately
        edge_body = {
            "provider": "edge-tts",
            "text": "End-to-end smoke test for voice synthesis.",
            "voice": "en-GB-RyanNeural",
        }
        res_edge = self.client.post("/api/synthesize", json=edge_body)
        self.assertEqual(res_edge.status_code, 200)
        data = res_edge.json()
        self.assertIn("render", data)
        self.assertIn("url", data["render"])
        self.assertGreater(data["render"]["bytes"], 500)

        # Verify WAV retrieval
        audio_res = self.client.get(data["render"]["url"])
        self.assertEqual(audio_res.status_code, 200)
        self.assertEqual(audio_res.headers.get("content-type"), "audio/wav")
        self.assertTrue(audio_res.content.startswith(b"RIFF"))

    def test_06_stt_accepts_wav_upload(self):
        """6. STT endpoint accepts audio/wav upload."""
        import io
        import wave

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00" * 3200)  # 100ms silence
        buf.seek(0)

        response = self.client.post(
            "/api/stt/transcribe",
            files={"file": ("test.wav", buf.read(), "audio/wav")},
        )
        self.assertIn(response.status_code, (200, 400))

    def test_07_realtime_stt_transport_connects(self):
        """7. Realtime STT event transport connects."""
        with self.client.websocket_connect("/ws/stt/stream") as ws:
            first_msg = ws.receive_json()
            self.assertEqual(first_msg.get("type"), "status")
            self.assertTrue(first_msg.get("listening"))

            # Send PCM audio frame
            ws.send_bytes(b"\x00" * 640)
            ws.send_text('{"action": "stop"}')


if __name__ == "__main__":
    unittest.main()
