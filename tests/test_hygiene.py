"""Hygiene gates for the 2026-10-05 round-2 log fixes.

Each gate locks one behaviour from that round:

  1. ``get_info()`` asks ``missing_requirement()`` exactly ONCE per
     descriptor (``is_ready()`` used to ask a second time, and probing
     providers — Ollama's daemon ping — paid their probe twice).
  2. Building the real Ollama descriptor probes the daemon exactly once.
  3. Ollama's daemon-probe answer is cached for ``DAEMON_CACHE_TTL``.
  4. ``check_daemon_alive(force=True)`` bypasses that cache.
  5. ``stream_chat`` probes FRESH (``force=True``) — a just-started or
     just-died daemon is never masked by a cached answer.
  6. The rich admin log has NO file sink at all (round 5, §11): the
     Windows/NTFS "API.log"/"api.log" case-collision of round 2 is gone
     BY REMOVAL — nothing is ever written next to shadow-trace.log.
  7. ``SHADOW_TRACE_FILE`` still redirects the trace sink.
  8. ``SHADOW_TRACE_FILE=off`` still disables the file sink.
  9. The edge-tts voice catalogue is fetched once per TTL window, not on
     every dashboard poll.
  10. A failed edge-tts listing is never cached (fallback served, next
      call fetches again); a cached success is served while fresh.

All network-touching paths are monkeypatched: nothing here reaches the
network, and no edge-tts/Ollama daemon needs to exist.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SHADOW_DIR = Path(__file__).resolve().parent.parent
NLUI_DIR = SHADOW_DIR / "NLUI"
TTS_DIR = NLUI_DIR / "Vocal Synthesis Engine — TTS"
for _p in (str(NLUI_DIR), str(TTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import activity
import admin_log
from Nexus import NexusMessage
from Nexus.providers import ollama as ollama_module
from Nexus.providers.base import BaseLLMProvider
from Nexus.providers.ollama import OllamaProvider
import tts_providers.edge_tts as edge_module
from tts_providers.base import TTSProvider
from tts_providers.edge_tts import EdgeTTSProvider, FALLBACK_VOICES


class _CountingProvider(BaseLLMProvider):
    """Minimal concrete provider that counts missing_requirement() calls."""

    id = "counting"
    name = "Counting"
    description = "counts missing_requirement() calls per get_info()"
    is_online = False
    requires_api_key = False
    env_var = None
    default_model = "count-1"

    def __init__(self) -> None:
        super().__init__(current_model=None, online_enabled=False)
        self.missing_calls = 0

    def missing_requirement(self) -> str | None:
        self.missing_calls += 1
        return None

    async def list_models(self) -> list[str]:
        return [self.default_model]

    async def stream_chat(self, messages, model=None, temperature=0.7,
                          max_tokens=2048, **kwargs):  # pragma: no cover
        raise NotImplementedError
        yield  # make this an async generator for signature parity


class TestRound2LogHygiene(unittest.TestCase):
    # -- provider descriptor: one requirement probe per build ------------

    def test_get_info_asks_missing_requirement_once(self):
        ready = _CountingProvider()
        info = ready.get_info()
        self.assertEqual(ready.missing_calls, 1,
                         "get_info() must ask missing_requirement() exactly once")
        self.assertTrue(info.is_ready)
        self.assertIsNone(info.missing_requirement)

        class _Missing(_CountingProvider):
            def missing_requirement(self) -> str | None:
                self.missing_calls += 1
                return "api key not set"

        not_ready = _Missing()
        info2 = not_ready.get_info()
        self.assertEqual(not_ready.missing_calls, 1)
        self.assertFalse(info2.is_ready)
        self.assertEqual(info2.missing_requirement, "api key not set")

    def test_get_info_ollama_probes_daemon_once(self):
        provider = OllamaProvider()
        calls = {"n": 0}

        def fake_check(_self, timeout=1.5, force=False):
            calls["n"] += 1
            return True

        with patch.object(OllamaProvider, "check_daemon_alive", fake_check):
            info = provider.get_info()

        self.assertEqual(calls["n"], 1,
                         "one descriptor build must mean one daemon probe")
        self.assertTrue(info.is_ready)
        self.assertIsNone(info.missing_requirement)

    # -- ollama daemon probe cache ----------------------------------------

    def test_ollama_daemon_probe_cached_within_ttl(self):
        ttl = getattr(ollama_module, "DAEMON_CACHE_TTL", 0)
        self.assertGreater(ttl, 0, "DAEMON_CACHE_TTL must exist and be positive")

        provider = OllamaProvider()
        calls = {"n": 0}

        def fake_probe(_self, timeout):
            calls["n"] += 1
            return True

        with patch.object(OllamaProvider, "_probe_daemon", fake_probe):
            first = provider.check_daemon_alive()
            second = provider.check_daemon_alive()

        self.assertTrue(first)
        self.assertTrue(second)
        self.assertEqual(calls["n"], 1,
                         "a poll inside the TTL window must not pay the probe again")

    def test_ollama_daemon_probe_force_bypasses_cache(self):
        provider = OllamaProvider()
        calls = {"n": 0}

        def fake_probe(_self, timeout):
            calls["n"] += 1
            return True

        with patch.object(OllamaProvider, "_probe_daemon", fake_probe):
            provider.check_daemon_alive()               # primes the cache
            fresh = provider.check_daemon_alive(force=True)  # must ignore it

        self.assertTrue(fresh)
        self.assertEqual(calls["n"], 2,
                         "force=True must bypass the cache and probe again")

    def test_ollama_stream_chat_probes_fresh(self):
        provider = OllamaProvider()
        seen = {}

        def fake_check(timeout=1.5, force=False):
            seen["force"] = force
            return False  # offline -> honest error event, no network below

        with patch.object(provider, "check_daemon_alive", fake_check):

            async def collect():
                return [ev async for ev in provider.stream_chat(
                    [NexusMessage(role="user", content="hello")])]

            events = asyncio.run(collect())

        self.assertIs(seen.get("force"), True,
                       "stream_chat must probe FRESH (force=True), never the cached answer")
        self.assertTrue(events, "an offline daemon must yield an error event")
        self.assertEqual(getattr(events[0], "type", ""), "error")

    # -- trace file vs admin log file --------------------------------------

    def test_admin_log_has_no_file_sink(self):
        # Round 5 (§11): the on-disk api.log sink was removed. The admin
        # log records ONLY into the in-memory ring — the old NTFS
        # "API.log"/"api.log" case-collision cannot exist anymore.
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            sentinel = str(Path(td) / "api.log")
            before = os.path.exists(sentinel)
            admin_log.record("hygiene", "probe", status="ok", marker="no-file-sink")
            self.assertFalse(before or os.path.exists(sentinel),
                             "admin_log must never write a file (§11)")
        self.assertFalse(admin_log.file_sink_active())
        self.assertFalse(hasattr(admin_log, "DEFAULT_LOG_FILE"),
                         "the file-sink constant is retired")

    def test_shadow_trace_file_override_redirects(self):
        with tempfile.TemporaryDirectory() as td:
            target = str(Path(td) / "custom-trace.jsonl")
            with patch.dict(os.environ, {"SHADOW_TRACE_FILE": target}):
                activity.record("hygiene", "probe", status="ok",
                                marker="override-check")
            self.assertTrue(os.path.exists(target),
                            "SHADOW_TRACE_FILE must redirect the file sink")
            with open(target, "r", encoding="utf-8") as fh:
                entries = [json.loads(line) for line in fh if line.strip()]
            self.assertTrue(any(e.get("kind") == "hygiene" for e in entries))

    def test_shadow_trace_file_off_disables_sink(self):
        with tempfile.TemporaryDirectory() as td:
            would_be = str(Path(td) / "should-not-exist.log")
            with patch.object(activity, "DEFAULT_TRACE_FILE", would_be), \
                 patch.dict(os.environ, {"SHADOW_TRACE_FILE": "off"}):
                activity.record("hygiene", "probe", status="ok")
            self.assertFalse(os.path.exists(would_be),
                             "SHADOW_TRACE_FILE=off must disable the file sink")

    # -- edge-tts voice catalogue cache ------------------------------------

    def _reset_edge_cache(self) -> None:
        edge_module._VOICES_CACHE = None
        edge_module._VOICES_CACHE_AT = 0.0

    def test_edge_voice_catalogue_fetched_once(self):
        self._reset_edge_cache()
        self.addCleanup(self._reset_edge_cache)
        ttl = getattr(edge_module, "VOICES_CACHE_TTL", 0)
        self.assertGreater(ttl, 0, "VOICES_CACHE_TTL must exist and be positive")

        calls = {"n": 0}
        sample = [edge_module.Voice(id="en-X-A", label="A", language="en-X",
                                    gender="Male", tone="t")]

        async def fake_list(_self):
            calls["n"] += 1
            return list(sample)

        with patch.object(TTSProvider, "missing_requirement", return_value=None), \
             patch.object(EdgeTTSProvider, "_list_voices", fake_list):
            provider = EdgeTTSProvider()
            first = provider.voices()
            second = provider.voices()

        self.assertEqual(calls["n"], 1,
                         "the catalogue must be fetched once per TTL window, not per poll")
        self.assertEqual([v.id for v in first], ["en-X-A"])
        self.assertEqual([v.id for v in second], ["en-X-A"])
        self.assertIsNotNone(edge_module._VOICES_CACHE)

    def test_edge_voice_failure_not_cached(self):
        self._reset_edge_cache()
        self.addCleanup(self._reset_edge_cache)
        calls = {"n": 0}

        async def failing(_self):
            calls["n"] += 1
            raise RuntimeError("service unreachable")

        async def working(_self):
            calls["n"] += 1
            return [edge_module.Voice(id="en-X-B", label="B", language="en-X",
                                      gender="Female", tone="t")]

        with patch.object(TTSProvider, "missing_requirement", return_value=None), \
             patch.object(EdgeTTSProvider, "_list_voices", failing):
            provider = EdgeTTSProvider()
            fallback = provider.voices()

        self.assertEqual(len(fallback), len(FALLBACK_VOICES),
                         "a failed listing must serve the fallback list")
        self.assertIsNone(edge_module._VOICES_CACHE,
                          "a failed listing must NEVER be cached")

        with patch.object(TTSProvider, "missing_requirement", return_value=None), \
             patch.object(EdgeTTSProvider, "_list_voices", working):
            primed = provider.voices()
            self.assertEqual(primed[0].id, "en-X-B")

        # The cached success is served while fresh — even if the service
        # goes down mid-window, the poll must not pay (or fall back from)
        # another fetch.
        with patch.object(TTSProvider, "missing_requirement", return_value=None), \
             patch.object(EdgeTTSProvider, "_list_voices", failing):
            served = provider.voices()

        self.assertEqual(calls["n"], 2,
                         "after a failure the next call must fetch again (not serve a cached failure)")
        self.assertEqual(served[0].id, "en-X-B",
                         "a cached success is served while fresh")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
