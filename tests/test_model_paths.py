"""Tests for model-path resolution and management."""

import unittest
from pathlib import Path
import sys

SHADOW_DIR = Path(__file__).resolve().parent.parent
NLUI_DIR = SHADOW_DIR / "NLUI"
if str(NLUI_DIR) not in sys.path:
    sys.path.insert(0, str(NLUI_DIR))

import model_paths


class TestModelPaths(unittest.TestCase):
    def test_directories_exist(self):
        self.assertTrue(model_paths.MODELS_DIR.is_dir())
        self.assertTrue(model_paths.STT_DIR.is_dir())
        self.assertTrue(model_paths.STT_WHISPER_DIR.is_dir())
        self.assertTrue(model_paths.TTS_DIR.is_dir())
        self.assertTrue(model_paths.TTS_PIPER_DIR.is_dir())

    def test_model_status_structure(self):
        statuses = model_paths.get_model_status()
        self.assertIsInstance(statuses, list)
        self.assertGreater(len(statuses), 0)
        for s in statuses:
            self.assertIn("name", s)
            self.assertIn("provider", s)
            self.assertIn("category", s)
            self.assertIn("installed", s)
            self.assertIn("ready", s)
            self.assertIn("local_path", s)
            self.assertIn("instruction", s)

    def test_piper_voice_not_installed_by_default_saves_space(self):
        statuses = model_paths.get_model_status()
        piper_voice = next((s for s in statuses if s["name"] == "en_US-lessac-medium"), None)
        self.assertIsNotNone(piper_voice)
        # Model is not pre-installed by default to stay within disk budget
        self.assertFalse(piper_voice["installed"])
        self.assertIn("download", piper_voice["instruction"].lower())


if __name__ == "__main__":
    unittest.main()
