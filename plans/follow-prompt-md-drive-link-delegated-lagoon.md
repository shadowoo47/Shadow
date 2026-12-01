# Plan: Shadow speed + butler dialogue upgrade (round 2)

## Context
The goal is to make Shadow feel as fast as the JARVIS in the video and to make the hardcoded automation lines (web search, apps, files) sound like that persona and carry real results, without changing Shadow's base architecture. The round-1 work (persona, hands, gate, wake routing) stays as it is. The Drive PDF can't be read (it needs a login), so the source is the video transcript plus the earlier prompt spec. Note: the code search couldn't find `src/imports/prompt.md` in this tree, so I'll locate it before editing and report it if it's missing. Nothing is committed.

The transcript shows the target style. Shadow speaks an acknowledgement before the work ("I'll check, sir." then the result). The result line names concrete facts ("Bangkok is 31 degrees… feels like 36"). When an action was only partly done, the line says what was done, what was left out, and ends with a yes/no question ("Committed… hasn't been pushed. Shall it push?").

## A. Latency (biggest wins first, all behind env flags with current values as fallback)
1. **Speak the routed opening line before the work runs.** In `NLUI/Nexus/manager.py` `_classify_and_route` (~226–260), the opening line is currently returned after the tools finish. Split it so the classifier result is yielded first: send the opening `response.delta`, then run the tools with `asyncio.gather`. This matches the code's own comment at :226.
2. **Don't block the first token on Cohere.** Today the regex tier runs first, and when it isn't confident `route_async` awaits Cohere for up to 6 s. Change this so the LLM stream starts at once and the classification runs in parallel as an `asyncio.Task`. If it finishes before prompt assembly, its advice is injected; otherwise it's dropped (it's advisory only). For the wake path (:594), lower the timeout with a new `SHADOW_WAKE_CLASSIFIER_TIMEOUT` (default 1.5 s) and keep the existing fallback to "unavailable".
3. **Realtime grounding** (:798): cap it at `SHADOW_GROUNDING_TIMEOUT` (default 3 s, down from 10). Before it starts, send a short acknowledgement from the draw pool ("I'll check, sir.").
4. **STT end of speech** (`NLUI/stream_engine.py:200`): make `SILENCE_TIMEOUT_SECONDS` env-tunable (`SHADOW_STT_SILENCE_S`) and lower the default from 0.85 to 0.55. In `_finalize_utterance`, when the last partial is under 350 ms old and covers the clip, reuse it instead of re-transcribing the whole clip.
5. **TTS first audio** (`Frontend/src/useNexusVoice.ts`):
   - Flush the first chunk early, at a clause boundary (`,` `—` `:`) once there are at least 4 words, or at a word boundary after 450 ms of buffered text, instead of waiting for a full sentence.
   - Pipeline synthesis. Requests start in parallel (at most 2 in flight) and only playback stays in order. Today `synthesisChainRef` serialises the HTTP requests.
   - Use the existing `/api/synthesize/stream` (`server.py:930`) for the first chunk, falling back to `/api/synthesize`.
6. **Voice barge-in (optional, flag `SHADOW_BARGE_IN`, off by default):** today mic audio is dropped while Shadow speaks (`App.tsx` ~2014). With the flag on, an energy gate above the threshold for 200 ms calls `nexusVoice.interrupt()`. It's off by default because speaker echo would trigger it.
7. Every step keeps its existing fallback; nothing changes the provider, model or persona.

## B. Dialogue, matching the persona: dynamic and result-aware
1. **`_narrate_routed`** (manager.py:357–371) becomes per-tool narrators that weave results in:
   - app: "{App} is open, sir."
   - app not installed: "There's no {App} on this machine, sir. Shall I find it on the web?"
   - file search: "I found {n} matches for {q}, sir; the closest is {name}." or "Nothing called {q}, sir."
   - search: "{site} has results for {q}, sir."
   - mixed results: "{ok} of {n} went through; {failed} didn't, sir."
   These read the tool's own result fields (`count`, `hits`, `app`, `url`, `message`), and the tool's message is used only when it's already in the butler voice.
2. **`Query-Classification.py` `_OPENING_LINES`** (614–630): one fixed line per kind becomes a pool of 3–5 per kind, drawn through `quick_commands._draw` (no back-to-back repeats). `str.format` becomes the safe `_fill`. "Noted, sir." for reminders becomes "I'll set that, sir." so nothing claims success before the action.
3. **`quick_commands.py`:**
   - Remove the inline `app_close_ok` list (~1471) and use `_KILL_DONE`; drop the em dashes.
   - Fix `_UNDO_HANDLE`, which reads "open.own_window" aloud.
   - Add count-aware lines for the tab count.
   - Guard `_fill` so a missing `{field}` falls back to the generic line instead of being spoken literally.
4. **Tool messages:**
   - `Tools/Browser-Query/browser_query.py` (674, 728, 790): rewrite in the butler voice.
   - `Tools/File-Explorer-Query/file_explorer_query.py`: "window(s)" becomes a proper singular or plural.
   - `Tools/App-Query/app_query.py` messages: drop the em dashes.
5. **Frontend:**
   - `App.tsx` ~100–125 boot/compile phrases: butler voice, and fix the "Stand standby" typo.
6. **Dynamic automation:** keep the three tiers (regex, then classifier, then LLM tool loop). Improvement: when a quick command or routed tool fails (app missing, no match), hand over to the LLM tool loop with the failure as context, rather than speaking a dead-end line, so Shadow can try `hands.search` or `hands.open` with a URL.

## Files
`NLUI/Nexus/manager.py`, `NLUI/Query-Classification.py`, `NLUI/quick_commands.py`, `NLUI/stream_engine.py`, `NLUI/Vocal Synthesis Engine — TTS/server.py` (read-only check of the stream endpoint), `Tools/{Browser,File-Explorer,App}-Query/*.py`, `Frontend/src/useNexusVoice.ts`, `Frontend/src/App.tsx`. New tests: `tests/test_latency_paths.py`, which checks:
- the opening line is sent before the tools run;
- the LLM isn't blocked on a slow classifier (a monkeypatched 5 s classifier still gives a first token in under 0.5 s);
- the narrators include counts and names.
It also extends `tests/test_dialogue_register.py`, which checks the pools have no `{` left after `_fill`.

## Verification
- `pytest tests -q` (new tests plus the full suite; report counts, separate from the two known TTS failures).
- `cd Frontend && npx tsc --noEmit && npm run build`.
- Manual timing with the dev server: log the time from `final` STT to the first `response.delta` and to the first audio `play`, before and after. Target: an opening line within about 300 ms of the end of speech, and first audio within about 1 s.
- Note: in round 1 the sandbox blocked python, pytest and npm. If it still does, I'll say so and leave these commands for you to run.
