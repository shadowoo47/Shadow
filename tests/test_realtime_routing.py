"""Spoken questions must reach Tavily → DuckDuckGo → Wikipedia.

Regression: "who is the father of computer" (no "?") was taken by the
Wikipedia quick command, which looked for a page with that exact title and
answered "... has escaped the encyclopedists, sir." without ever searching.
"""

from __future__ import annotations

import asyncio
import time

import pytest

import function_providers as fp
import quick_commands
from Nexus import manager as m
from Nexus import realtime_search as rts
from Nexus.types import NexusChatRequest, NexusDeltaEvent, NexusMessage


class _Brain:
    name = "fake"
    is_online = True
    current_model = "fake-1"

    async def stream_chat(self, messages, model, temperature, max_tokens,
                          thinking_effort, reasoning_effort):
        grounded = "Charles Babbage" in messages[0].content
        yield NexusDeltaEvent(text="Charles Babbage, sir." if grounded else "From memory, sir.")


@pytest.fixture
def world(monkeypatch):
    """A fake brain, a fake Tavily and a Wikipedia title lookup that misses."""
    seen = {"tavily": [], "titles": [], "title_hit": ""}

    def tavily(query, n=5):
        seen["tavily"].append(query)
        return [{"title": "Charles Babbage", "snippet": "Charles Babbage designed it.",
                 "url": "https://example.org/babbage"}]

    def title_lookup(query, **_):
        seen["titles"].append(query)
        return (seen["title_hit"], "") if seen["title_hit"] else ("", "not_found")

    monkeypatch.setattr(fp, "tavily_search", tavily)
    monkeypatch.setattr(quick_commands, "_wiki_summary", title_lookup)
    monkeypatch.setattr(m.nexus_registry, "resolve_routing", lambda p: (_Brain(), False, ""))
    rts._cache.clear()
    return seen


def _say(manager, text):
    async def run():
        request = NexusChatRequest(messages=[NexusMessage(role="user", content=text)],
                                   session_id="realtime-routing", mode="vox")
        return "".join([ev.text async for ev in manager.stream_chat(request)
                        if ev.type == "response.delta"])

    return asyncio.run(run())


@pytest.mark.parametrize("question", [
    "who is the father of computer",
    "what is the latest news in Nepal",
])
def test_live_question_goes_to_search_not_the_title_lookup(world, question):
    said = _say(m.NexusManager(), question)
    assert "Charles Babbage" in said
    assert world["tavily"] and not world["titles"]


def test_title_miss_falls_through_to_search(world):
    said = _say(m.NexusManager(), "what is the capital of Nepal")
    assert world["titles"] and world["tavily"]
    assert "Charles Babbage" in said
    assert "Nepal, sir" not in said and "encyclopedists" not in said


def test_title_hit_still_answers_instantly(world):
    world["title_hit"] = "Mercury is a planet."
    said = _say(m.NexusManager(), "what is mercury")
    assert "According to Wikipedia" in said
    assert not world["tavily"]


def test_explicit_wikipedia_command_is_unchanged():
    cmd = quick_commands.match("wikipedia Charles Babbage")
    assert cmd.kind == "knowledge" and not cmd.question


def test_followup_still_knows_who_he_is(world):
    manager = m.NexusManager()
    _say(manager, "who is Elon Musk")
    _say(manager, "what is his net worth")
    assert world["tavily"][-1].lower() == "what is elon musk's net worth"
    assert not world["titles"]


def test_slow_tavily_still_falls_back(monkeypatch):
    def slow_tavily(query, n):
        time.sleep(4.2)  # just past Tavily's own timeout
        return []

    monkeypatch.setattr(rts, "_tavily", slow_tavily)
    monkeypatch.setattr(rts, "_duckduckgo", lambda q, n: [rts.SearchResult("DDG", "answer")])
    rts._cache.clear()

    async def run():
        return await asyncio.wait_for(rts.gather_async("slow"), m.GROUNDING_TIMEOUT_S)

    assert "DDG" in asyncio.run(run())


def test_attribution_names_the_engine_that_answered(world):
    text = rts.gather("who is the father of computer")
    assert "From Tavily, according to" in text
    assert "From DuckDuckGo" not in text
