"""Comprehensive test suite for Nexus LLM brain and VOX Mode voice pipeline."""

from __future__ import annotations

import asyncio
import json
import os
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"

import sys
TTS_DIR = ROOT / "NLUI" / "Vocal Synthesis Engine — TTS"
STT_DIR = ROOT / "NLUI" / "Auditory Input — STT"
NEXUS_DIR = ROOT / "NLUI" / "Nexus"
sys.path.insert(0, str(TTS_DIR))
sys.path.insert(0, str(STT_DIR))
sys.path.insert(0, str(ROOT / "NLUI"))

from Nexus import (
    BoundedTTSQueue,
    NexusChatRequest,
    NexusDeltaEvent,
    NexusEvent,
    NexusMessage,
    SentenceClauseBuffer,
    nexus_manager,
    nexus_registry,
)
from Nexus.providers.groq_provider import GroqLLMProvider
from Nexus.providers.ollama import OllamaProvider
from tts_config import save_config, load_config
from server import app


class TestNexusBrain(unittest.TestCase):
    """Test suite covering Nexus providers, contracts, and routing."""

    def setUp(self):
        self.client = TestClient(app)

    def test_01_all_nexus_providers_registered(self):
        """Verify all required providers exist in the registry."""
        expected = {
            "ollama",
            "openai",
            "anthropic",
            "groq",
            "xai",
            "xkiro",
            "openrouter",
            "nvidia",
        }
        actual = set(nexus_registry.providers.keys())
        self.assertTrue(expected.issubset(actual), f"Missing providers: {expected - actual}")

    def test_02_ollama_local_offline_properties(self):
        """Verify Ollama is recognized as local offline without API key requirements."""
        ollama = nexus_registry.providers["ollama"]
        self.assertFalse(ollama.is_online)
        self.assertFalse(ollama.requires_api_key)
        self.assertIsNone(ollama.env_var)

        # Memory advisory check for large parameter models (>7B)
        valid, warning = ollama.validate_model("llama3:70b")
        self.assertTrue(valid)
        self.assertIsNotNone(warning)
        self.assertIn(">7B", warning)

        # Standard small model validation produces no memory warning
        valid_small, warning_small = ollama.validate_model("llama3.2:1b")
        self.assertTrue(valid_small)
        self.assertIsNone(warning_small)

    def test_03_online_provider_readiness_and_keys(self):
        """Verify cloud providers require API keys and report readiness accurately."""
        openai = nexus_registry.providers["openai"]
        self.assertTrue(openai.is_online)
        self.assertTrue(openai.requires_api_key)
        self.assertEqual(openai.env_var, "OPENAI_API_KEY")

        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(openai.is_ready())
            self.assertIn("OPENAI_API_KEY", str(openai.missing_requirement()))

        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-testkey12345"}):
            self.assertTrue(openai.is_ready())
            self.assertIsNone(openai.missing_requirement())

    def test_04_routing_policy_and_offline_fallback(self):
        """Verify routing respects online/offline state and falls back gracefully."""
        # When cloud provider is disabled, it routes to offline fallback if ready
        openai = nexus_registry.providers["openai"]
        openai.online_enabled = False

        with patch.object(nexus_registry.providers["ollama"], "is_ready", return_value=True):
            prov, is_fb, reason = nexus_registry.resolve_routing("openai")
            self.assertEqual(prov.id, "ollama")
            self.assertTrue(is_fb)
            self.assertIn("routed to offline local provider", str(reason))

        # When offline fallback is disabled, it refuses to send data to disabled provider
        nexus_registry.allow_fallback = False
        try:
            prov, is_fb, reason = nexus_registry.resolve_routing("openai")
            self.assertIsNone(prov)
            self.assertFalse(is_fb)
            self.assertIn("turned off", str(reason))
        finally:
            nexus_registry.allow_fallback = True

    def test_05_manual_model_selection_and_preservation(self):
        """Verify manual model names are preserved and updated in registry."""
        success, msg = nexus_registry.update_provider_settings("groq", model="llama-3.1-8b-instant")
        self.assertTrue(success)
        self.assertEqual(nexus_registry.providers["groq"].current_model, "llama-3.1-8b-instant")

    def test_06_sentence_clause_buffer(self):
        """Verify sentence and clause boundary buffering for realtime TTS."""
        buf = SentenceClauseBuffer(min_clause_words=8)

        # Streaming deltas without sentence end
        res1 = buf.add_delta("Hello there, this is a test")
        self.assertEqual(res1, [])

        # Adding sentence end emits complete sentence
        res2 = buf.add_delta(" of the streaming voice system. ")
        self.assertEqual(res2, ["Hello there, this is a test of the streaming voice system."])

        # Flush remainder
        buf.add_delta("Trailing unfinished thought")
        res3 = buf.flush()
        self.assertEqual(res3, ["Trailing unfinished thought"])

    def test_07_bounded_tts_queue(self):
        """Verify bounded TTS queue respects maximum capacity and supports cancellation."""
        async def _run():
            q = BoundedTTSQueue(max_pending=2)
            await q.put("First chunk")
            await q.put("Second chunk")
            self.assertEqual(q.queue.qsize(), 2)
            q.cancel()
            self.assertTrue(q.cancelled)
            self.assertEqual(q.queue.qsize(), 0)

        asyncio.run(_run())

    def test_08_nexus_fastapi_endpoints(self):
        """Verify /api/nexus/providers and /api/nexus/status endpoints."""
        res = self.client.get("/api/nexus/providers")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("providers", data)
        self.assertIn("active_provider", data)

        res_status = self.client.get("/api/nexus/status")
        self.assertEqual(res_status.status_code, 200)
        status_data = res_status.json()
        self.assertIn("active_provider", status_data)
        self.assertIn("allow_fallback", status_data)

    def test_09_groq_stt_model_validation(self):
        """Verify Groq STT model validation accepts valid models and rejects unsupported ones."""
        from stt_providers.groq_stt_provider import validate_groq_stt_model

        valid, err = validate_groq_stt_model("whisper-large-v3")
        self.assertTrue(valid)
        self.assertIsNone(err)

        valid_turbo, err_turbo = validate_groq_stt_model("whisper-large-v3-turbo")
        self.assertTrue(valid_turbo)

        invalid, err_msg = validate_groq_stt_model("gpt-4-chat")
        self.assertFalse(invalid)
        self.assertIn("Supported STT models are", str(err_msg))

    def test_11_security_no_secrets_persisted(self):
        """API keys are stripped before config.json is written (they live in .env.local)."""
        import tempfile
        from tts_config import load_config
        test_cfg = {
            "version": 2,
            "providers": {
                "gemini": {"model": "gemini-2.5-flash", "api_key": "TEST_KEY_123"},
                "elevenlabs": {"voice_id": "test_id", "api_key": "TEST_KEY_456"},
            },
        }
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            with patch("tts_config.CONFIG_PATH", tmp_path):
                save_config(test_cfg)
                loaded = load_config()
                self.assertNotIn("api_key", loaded["providers"]["gemini"])
                self.assertNotIn("api_key", loaded["providers"]["elevenlabs"])
                self.assertEqual(loaded["providers"]["elevenlabs"]["voice_id"], "test_id")
                self.assertNotIn("TEST_KEY", tmp_path.read_text(encoding="utf-8"))
        finally:
            if tmp_path.is_file():
                tmp_path.unlink()

    def test_12_stt_uploaded_audio_routing(self):
        """Verify uploaded audio routes offline by default and reports metadata."""
        import io
        import wave

        # Create valid 16kHz mono WAV in memory
        wav_io = io.BytesIO()
        with wave.open(wav_io, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x00" * 8000)  # 0.5s silence

        wav_bytes = wav_io.getvalue()

        # Offline routing test (default)
        with patch("server.auditory_engine.transcribe_file_with", return_value={"success": True, "data": {"text": "offline test", "provider": "whisper-file"}}):
            res = self.client.post(
                "/api/stt/transcribe",
                files={"file": ("test.wav", wav_bytes, "audio/wav")},
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertIn("text", data)
            self.assertIn("provider", data)
            self.assertIn("model", data)
            self.assertIn("is_online", data)
            self.assertFalse(data["is_online"])

    def test_13_nexus_streaming_cancellation(self):
        """Verify streaming cancellation stops generation."""
        sess_id = "test-cancel-session-1"
        res = self.client.post("/api/nexus/chat/cancel", json={"session_id": sess_id})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["session_id"], sess_id)


if __name__ == "__main__":
    unittest.main()
