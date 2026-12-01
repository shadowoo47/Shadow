"""Tests for audio file upload validation and size limits."""

import io
import unittest
from pathlib import Path
import sys

SHADOW_DIR = Path(__file__).resolve().parent.parent
TTS_DIR = SHADOW_DIR / "NLUI" / "Vocal Synthesis Engine — TTS"
if str(TTS_DIR) not in sys.path:
    sys.path.insert(0, str(TTS_DIR))

import server
from fastapi.testclient import TestClient


class TestAudioValidation(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(server.app)

    def test_reject_unsupported_extension(self):
        """Non-audio uploads are rejected with the accepted-format list."""
        r = self.client.post(
            "/api/stt/transcribe",
            files={"file": ("notes.txt", io.BytesIO(b"not audio at all"), "text/plain")},
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("Unsupported audio format", r.json()["detail"])

    def test_reject_undecodable_wav(self):
        """A .wav that fails to decode is rejected with a decode error."""
        r = self.client.post(
            "/api/stt/transcribe",
            files={"file": ("corrupt.wav", io.BytesIO(b"INVALID_HEADER_DATA" * 20), "audio/wav")},
        )
        self.assertEqual(r.status_code, 400)
        self.assertIn("Could not decode", r.json()["detail"])

    def test_reject_oversized_audio(self):
        large_header = b"RIFF" + (b"\x00" * 4) + b"WAVE" + (b"\x00" * (26 * 1024 * 1024))
        r = self.client.post(
            "/api/stt/transcribe",
            files={"file": ("huge.wav", io.BytesIO(large_header), "audio/wav")},
        )
        self.assertEqual(r.status_code, 413)
        self.assertIn("25 MB limit", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()
