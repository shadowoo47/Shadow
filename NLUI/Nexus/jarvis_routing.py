"""Direct routes picked by the local classifier (jarvis port).

Without the wake word the classifier decides where a turn goes:

* screen     → Screen-Analysis provider (answer spoken by Shadow's TTS)
* realtime   → Tavily → DuckDuckGo → Wikipedia grounding, then Nexus
* automation → quick commands; if none match, the Automation provider
               rewrites the request into a plain command and quick
               commands run it
* general / creation / personal → Nexus

With the wake word ("Hey Shadow, ...") Nexus commands: the classifier's
reading goes to it as advice and it calls analyze_screen itself.
"""

from __future__ import annotations

import asyncio
import random

import quick_commands

from .types import NexusCompleteEvent, NexusDeltaEvent, NexusStatusEvent, NexusToolEvent

_TARGETS = {"screen": "screen analysis", "realtime": "realtime search",
            "automation": "automation", "creation": "nexus", "personal": "nexus", "general": "nexus"}

_SCREEN_OPEN = ("Let me have a look, sir.", "One glance, sir.", "Looking now, sir.")

AUTOMATION_PROMPT = (
    "Rewrite the user's request as plain desktop commands, one per line, using ONLY these forms: "
    "'open <app or site>', 'close <app or site>', 'play <song or video>', 'google search <terms>', "
    "'youtube search <terms>'. If it cannot be expressed this way, reply with exactly: none"
)


def route_target(category: str) -> str:
    return _TARGETS.get(category, "nexus")


def advice(cls) -> str:
    return (f"The local classifier reads this as '{cls.category}' (intent: {cls.intent or '-'}, "
            f"entity: {cls.entity or '-'}, confidence {cls.confidence:.2f}). Advice only — you decide. "
            "For his screen call analyze_screen; "
            "for live facts the web results block, when present, is your source.")


async def direct(cls, query: str, handled: list):
    """Yield events for a turn the classifier can answer without Nexus.

    Appends True to ``handled`` when the turn is fully answered.
    """

    import vision_tools

    if cls.category == "screen":
        opening = random.choice(_SCREEN_OPEN)
        yield NexusStatusEvent(state="streaming")
        yield NexusDeltaEvent(text=f"{opening} ")
        res = await asyncio.to_thread(vision_tools.analyze_screen, query)
        ok = bool(res.get("ok"))
        line = res.get("answer") if ok else f"I couldn't see it, sir. {res.get('error', '')}".strip()
        yield NexusToolEvent(name="analyze_screen", ok=ok, summary=(res.get("provider") or "screen")[:60])
        yield NexusDeltaEvent(text=line)
        yield NexusCompleteEvent(text=f"{opening} {line}")
        handled.append(True)
        return


async def automation_fallback(query: str, handled: list):
    """Automation the quick commands missed: let the Automation provider rephrase it."""

    import function_providers as fp

    try:
        text = await asyncio.to_thread(fp.chat_once, "automation", AUTOMATION_PROMPT, query,
                                       max_tokens=120, temperature=0.0)
    except Exception:
        return
    if not text or text.strip().lower().startswith("none"):
        return
    cmds = []
    for line in text.splitlines()[:4]:
        cmds.extend(quick_commands.parse_multi(line.strip(" -•*")))
    if not cmds:
        return
    pre = quick_commands.opening_line(cmds[0])
    yield NexusStatusEvent(state="streaming")
    if pre:
        yield NexusDeltaEvent(text=f"{pre} ")
    post, ok, _results = await asyncio.to_thread(quick_commands.finish_all, cmds)
    yield NexusToolEvent(name="automation", ok=ok,
                         summary=" | ".join(f"{c.kind}: {c.subject}" for c in cmds)[:180])
    if post:
        yield NexusDeltaEvent(text=post)
    yield NexusCompleteEvent(text=f"{pre} {post}".strip())
    handled.append(True)
