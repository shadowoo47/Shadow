"""Round-4 P2 fixes: F2 casual fast path, F6 real tts elapsed_ms."""

from __future__ import annotations

import asyncio
import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SHADOW_DIR = Path(__file__).resolve().parent.parent
NLUI_DIR = SHADOW_DIR / "NLUI"
TTS_DIR = NLUI_DIR / "Vocal Synthesis Engine — TTS"
for _p in (str(NLUI_DIR), str(TTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from Nexus import NexusChatRequest
from Nexus import manager as nexus_manager_mod
from Nexus.manager import _CASUAL_RE, _casual_fast_path_enabled

_TASK_SHAPE = re.compile(
    r"\b(and|then|also|open|close|play|search|start|launch|create|write|show|find)\b",
    re.IGNORECASE,
)


def _is_casual(text: str) -> bool:
    return bool(_CASUAL_RE.match(text.strip())) and not _TASK_SHAPE.search(text)


class TestF2CasualFastPath(unittest.TestCase):
    """Log A seq 262: 'tell me a joke' -> elapsed_ms 22157, ~3 KB thinking
    at effort low, first TTS at +20 s. Casual utterances must run with
    thinking OFF for that turn only."""

    def test_casual_matches(self):
        for text in ("tell me a joke", "tell me a joke about doctors",
                     "hey", "hi", "hello", "thanks", "thank you",
                     "how are you", "another one", "what's up", "good night"):
            self.assertTrue(_is_casual(text), f"should be casual: {text!r}")

    def test_real_work_never_hijacked(self):
        for text in (
            "tell me a joke about physics and then open youtube",
            "hey can you open youtube please",
            "who is elon musk",
            "open chrome",
            "play a song",
            "write me a joke generator in python",
            "find me a joke",
        ):
            self.assertFalse(_is_casual(text), f"must NOT be casual: {text!r}")

    def test_effort_override_applied_in_stream(self):
        """The shipped stream_chat forces effort OFF for a casual turn."""
        seen: dict = {}

        class _Prov:
            id = "stub"
            name = "Stub"
            description = ""
            is_online = True
            online_enabled = True
            current_model = "stub-model"
            default_model = "stub-model"
            requires_api_key = False

            async def stream_chat(self, messages, model=None, temperature=0.7,
                                  max_tokens=None, **kwargs):
                seen["effort"] = kwargs.get("thinking_effort")
                from Nexus.types import NexusCompleteEvent

                yield NexusCompleteEvent(text="A joke, sir.")

        class _Reg:
            allow_fallback = False

            def resolve_routing(self, provider_id):
                return _Prov(), False, None

        events = []

        async def run():
            async for ev in nexus_manager_mod.nexus_manager.stream_chat(
                NexusChatRequest(
                    messages=[{"role": "user", "content": "tell me a joke"}],
                    stream=True, mode="proxy", thinking_effort="low"),
            ):
                events.append(ev)

        with patch.object(nexus_manager_mod, "nexus_registry", _Reg()):
            asyncio.run(run())
        self.assertEqual(seen.get("effort"), "off",
                         "casual turn must run with thinking OFF")

    def test_config_and_env_switch(self):
        self.assertTrue(_casual_fast_path_enabled())
        with patch.dict(os.environ, {"SHADOW_CASUAL_FAST_PATH": "0"}):
            self.assertFalse(_casual_fast_path_enabled())


class TestF6TtsElapsed(unittest.TestCase):
    """Every completed/failed tts admin row must carry a REAL elapsed_ms
    (Log C: every tts row logged elapsed_ms: 0 — the call sites never
    passed it)."""

    def test_synthesize_records_elapsed(self):
        import admin_log
        import server

        class _Info:
            id = "edge-tts"
            label = "Edge TTS"
            tunable: tuple = ()

        import numpy as np

        class _Result:
            waveform = np.zeros(24000, dtype=np.float32)
            sample_rate = 24000
            meta: dict = {}

        class _Provider:
            info = _Info()
            is_ready = True

            def synthesize(self, text, voice=None, **opts):
                import time as _time

                _time.sleep(0.02)  # a real render is 1-2 s; 20 ms keeps the
                # measured elapsed reliably above zero without slowing the
                # suite meaningfully.
                return _Result()

        with patch.object(server.registry, "get_provider", lambda pid: _Provider()):
            client = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(server.app)
            before = len(admin_log.query(kind="tts", limit=2000))
            import uuid

            resp = client.post(
                "/api/synthesize",
                json={"provider": "edge-tts",
                      "text": f"elapsed check {uuid.uuid4().hex[:8]}",
                      "voice": "x"},
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        rows = admin_log.query(kind="tts", limit=2000)
        self.assertGreater(len(rows), before)
        newest = rows[0]
        self.assertEqual(newest["event"], "render")
        self.assertNotEqual(newest.get("status"), "running")
        self.assertGreater(
            int(newest.get("fields", {}).get("elapsed_ms", 0) or 0), 0,
            f"completed tts row must carry a real elapsed_ms: {newest}",
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
