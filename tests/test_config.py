"""Tests for configuration resolution and security."""

import os
import unittest
from pathlib import Path
import sys

SHADOW_DIR = Path(__file__).resolve().parent.parent
TTS_DIR = SHADOW_DIR / "NLUI" / "Vocal Synthesis Engine — TTS"
if str(TTS_DIR) not in sys.path:
    sys.path.insert(0, str(TTS_DIR))

import tts_config


class TestConfig(unittest.TestCase):
    def test_config_path_resolution(self):
        self.assertTrue(tts_config.CONFIG_PATH.is_file())
        self.assertEqual(tts_config.CONFIG_PATH.name, "config.json")

    def test_no_raw_secrets_in_tracked_file(self):
        content = tts_config.CONFIG_PATH.read_text(encoding="utf-8")
        # Ensure dummy or placeholder keys are used, not leaked live tokens
        self.assertNotIn("sk_9aab", content)
        self.assertNotIn("AQ.Ab8", content)

    def test_env_keys_never_enter_config(self):
        """Regression: env keys used to be merged into the config dict, so the
        next save wrote them into the tracked config.json."""
        os.environ["GEMINI_API_KEY"] = "test_gemini_override_123"
        try:
            cfg = tts_config.load_config()
            self.assertNotIn("api_key", cfg["providers"]["gemini"])
        finally:
            del os.environ["GEMINI_API_KEY"]

    def test_tracked_config_holds_no_secrets_or_urls(self):
        import json

        data = json.loads(tts_config.CONFIG_PATH.read_text(encoding="utf-8"))
        flat = json.dumps(data)
        self.assertNotIn("api_key", flat)
        self.assertNotIn("api_keys", data)
        self.assertNotIn("http://", flat)
        self.assertNotIn("https://", flat)


if __name__ == "__main__":
    unittest.main()
