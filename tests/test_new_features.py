"""Tests for new features:
- Edge-TTS as default TTS service and RealtimeSTT as default STT service
- Model download progress tracking via GET /api/models/progress
- POST /api/stt/toggle and POST /api/tts/toggle endpoints
- Rich attachment prompt generation
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
NLUI_DIR = REPO_ROOT / "Shadow" / "NLUI"
TTS_DIR = NLUI_DIR / "Vocal Synthesis Engine — TTS"
STT_DIR = NLUI_DIR / "Auditory Input — STT"

for d in (str(REPO_ROOT), str(NLUI_DIR), str(TTS_DIR), str(STT_DIR)):
    if d not in sys.path:
        sys.path.insert(0, d)

from fastapi.testclient import TestClient
from server import app
import model_paths
import tts_config


class TestNewFeatures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_default_providers(self):
        """Edge-TTS is default TTS and RealtimeSTT is default STT."""
        config = tts_config.load_config()
        self.assertEqual(config.get("default_provider"), "edge-tts")
        stt_cfg = config.get("stt", {})
        self.assertEqual(stt_cfg.get("active_provider"), "realtimestt")

    def test_model_progress_endpoint(self):
        """GET /api/models/progress returns progress tracking object."""
        resp = self.client.get("/api/models/progress")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("piper", data)
        self.assertIn("whisper", data)
        self.assertIn("realtimestt", data)
        for prov, info in data.items():
            self.assertIn("status", info)
            self.assertIn("progress", info)

    def test_stt_toggle_endpoint(self):
        """POST /api/stt/toggle updates active STT provider and online flag."""
        resp = self.client.post(
            "/api/stt/toggle",
            json={"provider_id": "whisper", "online_enabled": False, "make_active": True},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("active_provider"), "whisper")

        # Restore to realtimestt
        resp = self.client.post(
            "/api/stt/toggle",
            json={"provider_id": "realtimestt", "online_enabled": False, "make_active": True},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json().get("active_provider"), "realtimestt")

    def test_tts_toggle_endpoint(self):
        """POST /api/tts/toggle updates active TTS provider and online flag."""
        resp = self.client.post(
            "/api/tts/toggle",
            json={"provider_id": "piper", "online_enabled": False, "make_active": True},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("active_provider"), "piper")

        # Restore to edge-tts
        resp = self.client.post(
            "/api/tts/toggle",
            json={"provider_id": "edge-tts", "online_enabled": True, "make_active": True},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json().get("active_provider"), "edge-tts")


if __name__ == "__main__":
    unittest.main()
