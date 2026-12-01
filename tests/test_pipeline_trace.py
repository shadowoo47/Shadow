"""Round-4 pipeline trace gates: the exact per-turn line format, the
manager's quick-command assembly (with EXECUTED urls), and the silence
switch."""

from __future__ import annotations

import asyncio
import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SHADOW_DIR = Path(__file__).resolve().parent.parent
NLUI_DIR = SHADOW_DIR / "NLUI"
TTS_DIR = NLUI_DIR / "Vocal Synthesis Engine — TTS"
for _p in (str(NLUI_DIR), str(TTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pipeline_trace
from Nexus import NexusChatRequest, NexusCompleteEvent
from Nexus import manager as nexus_manager_mod


class TestFormatter(unittest.TestCase):
    def test_exact_spec_string(self):
        """The canned turn from the round-4 spec, byte for byte."""
        line = pipeline_trace.format_pipeline_line(
            [("open_app", "chrome"),
             ("app_query general", "tell me about mahatma gandhi")],
            "Opening chrome.",
        )
        self.assertEqual(
            line,
            'open_app (chrome) -> app_query general (tell me about mahatma gandhi)'
            ' speaks: "Opening chrome."',
        )

    def test_no_steps_is_speaks_only(self):
        self.assertEqual(
            pipeline_trace.format_pipeline_line([], "Hello, sir."),
            'speaks: "Hello, sir."',
        )

    def test_multi_step_chain(self):
        line = pipeline_trace.format_pipeline_line(
            [("open", "youtube"), ("close_app", "vlc")], "Done, sir.")
        self.assertEqual(
            line, 'open (youtube) -> close_app (vlc) speaks: "Done, sir."')

    def test_arg_str_prefers_meaningful_keys(self):
        self.assertEqual(pipeline_trace.arg_str({"action": "projects"}), "projects")
        self.assertEqual(pipeline_trace.arg_str({"url": "https://x.test/1"}), "https://x.test/1")
        self.assertEqual(pipeline_trace.arg_str("plain"), "plain")
        self.assertEqual(pipeline_trace.arg_str(None), "")


class TestEmission(unittest.TestCase):
    def test_emit_prints_and_silences(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            pipeline_trace.emit('open (x) speaks: "y."')
        self.assertIn("open (x) speaks", buf.getvalue())
        buf = io.StringIO()
        with patch.dict("os.environ", {"SHADOW_PIPELINE_TRACE": "0"}):
            with redirect_stdout(buf):
                pipeline_trace.emit('open (x) speaks: "y."')
        self.assertEqual(buf.getvalue(), "")


class _FakeCmd:
    def __init__(self, kind, subject, url=""):
        self.kind = kind
        self.subject = subject
        self.url = url
        self.site_label = subject.title()
        self.query = subject
        self.site = subject
        self.search_engine = ""
        self.scope = "one"


class TestManagerQuickCommandPipeline(unittest.TestCase):
    def test_pipeline_carries_executed_url(self):
        """The completion event's pipeline uses the EXECUTED url (F5),
        never the parse-time one."""
        import quick_commands

        fake = _FakeCmd("open", "youtube", url="https://parse-time.test/results")
        events = []

        async def run():
            async for ev in nexus_manager_mod.nexus_manager.stream_chat(
                NexusChatRequest(
                    messages=[{"role": "user", "content": "open youtube"}],
                    stream=True, mode="vox"),
            ):
                events.append(ev)

        with patch.object(quick_commands, "parse_multi",
                          lambda text: [fake]), \
             patch.object(quick_commands, "opening_line",
                          lambda cmd: "On your screen, sir."), \
             patch.object(quick_commands, "finish_all",
                          lambda cmds: ("YouTube, open.", True,
                                        [{"ok": True,
                                          "url": "https://www.youtube.com/watch?v=EXECUTED"}])), \
             patch.object(nexus_manager_mod.quick_commands, "parse_multi",
                          lambda text: [fake]), \
             patch.object(nexus_manager_mod.quick_commands, "opening_line",
                          lambda cmd: "On your screen, sir."), \
             patch.object(nexus_manager_mod.quick_commands, "finish_all",
                          lambda cmds: ("YouTube, open.", True,
                                        [{"ok": True,
                                          "url": "https://www.youtube.com/watch?v=EXECUTED"}])):
            asyncio.run(run())

        completes = [e for e in events if isinstance(e, NexusCompleteEvent)]
        self.assertTrue(completes, "quick-command turn must complete")
        pipe = completes[0].pipeline
        self.assertIsNotNone(pipe)
        self.assertIn("https://www.youtube.com/watch?v=EXECUTED", pipe)
        self.assertNotIn("parse-time", pipe)
        self.assertTrue(pipe.startswith("open ("), pipe)
        self.assertTrue(pipe.endswith('speaks: "On your screen, sir. YouTube, open."'), pipe)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
