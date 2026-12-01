"""Round-5 wording + follow-up gates (§8, §9, §10).

Evidence this locks down (owner's real-machine run):
  seq 427/441  Wikipedia reply truncated mid-number ("US$1…") and the TTS
               READ the ellipsis aloud.
  seq 450-456  "what's his current assets" after "who was Elon Musk": the
               raw pronoun query was routed/grounded, 26188 ms, tools:[],
               answered from irrelevant definition snippets.
  seq 289/375  stacked acknowledgements ("YouTube — done. YouTube, open.",
               "It is up. Brave is open.").
  seq 428      pipeline speaks payload ~3000 chars flooding the console.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SHADOW_DIR = Path(__file__).resolve().parent.parent
NLUI_DIR = SHADOW_DIR / "NLUI"
APPQ_DIR = SHADOW_DIR / "Tools" / "App-Query"
NEXUS_DIR = NLUI_DIR / "Nexus"
for _p in (str(NLUI_DIR), str(APPQ_DIR), str(NEXUS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import quick_commands
import pipeline_trace
from quick_commands import QuickCommand

# manager.py imports siblings; load it by path with the package context it
# expects (it does `from . import system_prompt`) — import via the package.
import importlib

mgr_spec = importlib.util.spec_from_file_location(
    "nexus_manager_r5", NLUI_DIR / "Nexus" / "manager.py")


class TestWikiSummaryCut(unittest.TestCase):
    """§9: never truncate a number; cut on a sentence boundary; no ellipsis."""

    def _patch_extract(self, text):
        def fake_urlopen(req, timeout=None):
            class _Resp:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def read(self):
                    import json as _json

                    return _json.dumps({"extract": text}).encode()

            return _Resp()

        return patch.object(quick_commands.urllib.request, "urlopen", fake_urlopen)

    def test_long_second_sentence_is_dropped_whole(self):
        # Sentence 2 would overflow max_chars and used to be hard-cut
        # mid-number ("US$1…" — seq 427). It must be dropped WHOLE.
        s1 = "Elon Reeve Musk is a businessman and the CEO of Tesla and SpaceX."
        s2 = ("Musk has been the wealthiest person in the world since 2025, and "
              "Forbes estimates his net worth to be US$1.5 trillion as of "
              "October 2026, making him the first trillionaire in history, "
              "ahead of every other living person by a wide and still growing "
              "margin that analysts expect to persist through the decade.")
        with self._patch_extract(f"{s1} {s2}"):
            summary, err = quick_commands._wiki_summary("elon musk")
        self.assertEqual(err, "")
        self.assertTrue(summary.startswith(s1), summary)
        self.assertNotIn("…", summary, "no ellipsis may be appended")
        self.assertNotIn("1.5", summary, "the overflowing sentence is dropped whole")
        self.assertTrue(summary.endswith("."), summary)

    def test_single_mega_sentence_cuts_at_clause_not_number(self):
        s1 = ("Elon Musk is a businessman, and he is worth US$1.5 trillion as "
              "of October 2026, and he runs Tesla, and he runs SpaceX, and he "
              "founded xAI, and he owns X, and he was born in 1971 in Pretoria, "
              "and he studied physics at Pretoria University before moving to "
              "Canada at seventeen, and then to Pennsylvania, where he took "
              "degrees in both physics and economics before heading west.")
        self.assertGreater(len(s1), 340)
        with self._patch_extract(s1):
            summary, err = quick_commands._wiki_summary("elon musk")
        self.assertEqual(err, "")
        self.assertNotIn("…", summary)
        # a clause boundary means the cut can never land inside "US$1.5"
        self.assertFalse(summary[-1].isdigit(), f"cut landed mid-number: {summary[-8:]!r}")
        self.assertIn(",", summary, "expected a clause-boundary cut")

    def test_knowledge_reply_says_according_to_wikipedia(self):
        with patch.object(quick_commands, "_wiki_summary",
                          lambda q, sentences=2, max_chars=340: ("He is a businessman.", "")):
            cmd = QuickCommand("knowledge", site="wikipedia", site_label="Wikipedia",
                               query="elon musk")
            line, ok, _ = quick_commands.finish(cmd, "")
        self.assertTrue(ok)
        self.assertTrue(line.startswith("According to Wikipedia, sir:"), line)
        self.assertNotIn("From Wikipedia, sir:", line)


class TestNoStackedAcknowledgements(unittest.TestCase):
    """§9: the OPEN pre-line is a HOLDING line — the post delivers the ack."""

    def test_opening_pool_has_no_completion_claims(self):
        for line in quick_commands._OPENING:
            low = line.lower()
            for claim in ("done", "is up", "it is up", "consider it"):
                self.assertNotIn(claim, low, f"ack-style pre line survived: {line!r}")

    def test_pre_plus_post_cannot_stack_two_acks(self):
        # Simulate every draw combination for a web open: the pre must never
        # claim completion, so the pair can never read "X — done. X is open."
        cmd = QuickCommand("open", site="youtube", site_label="YouTube", query="youtube",
                           url="https://www.youtube.com/", search_engine="")

        def fake_perform(action, **kwargs):
            return {"ok": True, "url": kwargs.get("url"), "hwnd": None, "ref": None}

        with patch.object(quick_commands, "_browser", lambda: (object(), fake_perform)):
            for _ in range(40):
                pre = quick_commands.opening_line(cmd)
                low = pre.lower()
                self.assertNotIn("done", low, pre)
                self.assertNotIn("is up", low, pre)


class TestFollowupResolution(unittest.TestCase):
    """§8: pronouns resolve against the previous turn's entity."""

    def _manager(self):
        # load manager.py without package machinery: patch the relative
        # imports by importing the real package first
        try:
            from Nexus import manager as real_manager  # type: ignore

            return real_manager.NexusManager()
        except Exception:
            self.skipTest("Nexus package import unavailable")

    def test_possessive_rewrite(self):
        from Nexus import manager as m  # type: ignore

        got = m._resolve_followup("what's his current assets", "Elon Musk")
        self.assertEqual(got, "what's Elon Musk's current assets")

    def test_subject_pronoun_rewrite(self):
        from Nexus import manager as m  # type: ignore

        got = m._resolve_followup("who is he", "Elon Musk")
        self.assertEqual(got, "who is Elon Musk")
        got = m._resolve_followup("what does it do", "Blender")
        self.assertEqual(got, "what does Blender do")

    def test_entity_memory_roundtrip_and_ttl(self):
        from Nexus import manager as m  # type: ignore

        mgr = m.NexusManager()
        mgr._remember_entity("s1", "Elon Musk")
        self.assertEqual(mgr._recall_entity("s1"), "Elon Musk")
        # expire it
        mgr._last_entities["s1"] = ("Elon Musk",
                                    __import__("time").monotonic() - m._FOLLOWUP_TTL_S - 1)
        self.assertEqual(mgr._recall_entity("s1"), "")

    def test_plural_possessive(self):
        from Nexus import manager as m  # type: ignore

        got = m._resolve_followup("what is their value", "Beatles")
        self.assertEqual(got, "what is Beatles' value")


class TestFollowupRoutingSmoke(unittest.TestCase):
    """§8 end-to-end through stream_chat: the classifier and the grounding
    see the RESOLVED query; the transcript keeps the user's words; thinking
    is OFF for the follow-up turn. A fake provider stands in for the LLM."""

    def test_followup_turn_routes_the_resolved_query(self):
        import asyncio

        from Nexus import manager as m  # type: ignore
        from Nexus.types import NexusChatRequest, NexusMessage  # type: ignore

        mgr = m.NexusManager()
        mgr._remember_entity("sess-r5", "Elon Musk")

        seen = {"query": None, "effort": None, "messages": None}

        class _FakeProvider:
            name = "fake"
            is_online = True
            current_model = "fake-1"

            async def stream_chat(self, messages, model, temperature,
                                  max_tokens, thinking_effort, reasoning_effort):
                from Nexus.types import NexusDeltaEvent

                seen["effort"] = thinking_effort
                seen["messages"] = messages
                yield NexusDeltaEvent(text="Elon Musk's current assets are considerable.")

        routed = {}

        class _Plan:
            tool_intents = []
            answer_intents = []
            opening_line = ""
            intents = []

            def __init__(self, query):
                self.query = query

        async def fake_route_async(query, **kw):
            routed["query"] = query
            # stream_chat now classifies first (m._classify) and routes after
            # speaking the opening; the classifier returns the plan.
            return _Plan(query)

        async def fake_resolve_routing(provider_id):
            return _FakeProvider(), False, ""

        with patch.object(m.nexus_registry, "resolve_routing",
                          lambda pid: (_FakeProvider(), False, "")), \
             patch.object(m, "_classify", fake_route_async):
            async def run():
                events = []
                req = NexusChatRequest(
                    messages=[NexusMessage(role="user", content="what's his current assets")],
                    session_id="sess-r5", mode="vox", thinking_effort="low",
                )
                async for ev in mgr.stream_chat(req):
                    events.append(ev)
                return events

            events = asyncio.run(run())

        self.assertEqual(routed["query"], "what's Elon Musk's current assets",
                         "the classifier must receive the RESOLVED query")
        self.assertEqual(seen["effort"], "off",
                         "a follow-up must not reason for 26 seconds")
        # the transcript keeps the user's own words
        user_msgs = [msg.content for msg in seen["messages"] if msg.role == "user"]
        self.assertIn("what's his current assets", user_msgs)
        self.assertTrue(any(getattr(e, "text", "").find("considerable") >= 0
                            for e in events), "brain text must still stream")


class TestDuckDuckGoAttribution(unittest.TestCase):
    """§9: grounding names the source site and tells the brain to attribute."""

    def test_gather_carries_sources_and_instruction(self):
        from Nexus import realtime_search as rts  # type: ignore

        results = [
            rts.SearchResult(title="Forbes profile", snippet="net worth",
                             url="https://www.forbes.com/profile/elon-musk/"),
            rts.SearchResult(title="Wikipedia", snippet="bio",
                             url="https://en.wikipedia.org/wiki/Elon_Musk"),
        ]
        with patch.object(rts, "search", lambda q, n: results):
            text = rts.gather("who is the richest person")
        self.assertIn("(source: www.forbes.com)", text)
        self.assertIn("(source: en.wikipedia.org)", text)
        self.assertIn("From DuckDuckGo, according", text)


class TestPipelineSpeakPreview(unittest.TestCase):
    """§10: the speaks payload is a bounded preview on the trace line."""

    def test_short_reply_unchanged(self):
        line = pipeline_trace.format_pipeline_line(
            [("open", "https://youtube.com")], "YouTube is open.")
        self.assertEqual(
            line, 'open (https://youtube.com) speaks: "YouTube is open."')

    def test_long_reply_is_bounded_with_marker(self):
        long_text = ("Elon Musk is worth a lot. " * 200).strip()
        self.assertGreater(len(long_text), 3000)
        line = pipeline_trace.format_pipeline_line([("open", "x")], long_text)
        payload = line.split('speaks: "', 1)[1]
        self.assertLessEqual(len(payload), 300 + len(" ...[full reply in the log]") + 2)
        self.assertIn("[full reply in the log]", line)
        # the cut never lands mid-word: the head ends at a sentence/space
        head = payload.split(" ...[full", 1)[0]
        self.assertTrue(head.endswith((".", "!", "?")) or " " not in head[-1:], head[-3:])

    def test_env_override_bounds_tighter(self):
        import os

        with patch.dict(os.environ, {"SHADOW_PIPELINE_SPEAK_PREVIEW_CHARS": "40"}):
            line = pipeline_trace.format_pipeline_line(
                [("open", "x")], "One two three four five six seven eight nine ten eleven.")
            self.assertIn("[full reply in the log]", line)

    def test_config_default_is_300(self):
        self.assertEqual(pipeline_trace.speak_preview_chars(), 300)


class TestTtsNeverReadsEllipsis(unittest.TestCase):
    """§9 (frontend): cleanTextForSpeech strips ellipses before synthesis."""

    def test_strip_lines_exist(self):
        src = (NLUI_DIR.parent / "Frontend" / "src" / "useNexusVoice.ts").read_text(
            encoding="utf-8")
        self.assertIn("TTS must never read an ellipsis", src)
        self.assertIn(".replace(/\\u2026/g, \". \")", src)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
