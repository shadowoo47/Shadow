# SHADOW

A voice-first desktop butler: you talk, it answers out loud in a dry British
register, opens apps, searches the web and your files, and looks at your screen
when you ask. Built after the JARVIS Prompt Pack (`src/imports/JARVIS_Prompt_Pack.pdf`).

```
Mic ─► STT (RealtimeSTT / faster-whisper, adaptive endpointing)
     ─► Router: quick commands ─► classifier (1.2 s budget) ─► LLM tool loop
     ─► Tools: hands (shell/open/search/fetch) · apps · browser · files · screen
     ─► Speakable text ─► TTS (edge-tts / piper / pocket-tts …) ─► speaker
```

## Requirements

- Python 3.10+ (3.11+ recommended)
- Node.js 20.19+ or 22.12+ (Vite 8) and npm
- Optional: Tesseract (OCR tool), a microphone, an LLM provider key or a local Ollama
- Optional: a [Supabase](https://supabase.com) project for accounts (email, Google, GitHub, Discord)

## Install and run

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate      macOS/Linux:  source .venv/bin/activate
# CPU-only PyTorch first, so pip does not pull the CUDA build:
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
npm install            # also installs Frontend/ via postinstall
npm run dev            # backend on 127.0.0.1:7860 + dashboard on http://localhost:8443
```

Or separately: `npm run dev:backend` and `npm run dev:frontend`. Production
build: `npm run build`.

**First start:** open http://localhost:8443 on the same computer. A guided
setup asks, one step at a time and each skippable, for the AI brain, voice,
speech recognition and tool keys, then for your Supabase project. With Supabase
you create an account or log in next; without it Shadow runs in local mode.
Either way the last step is the AI system prompt (persona). Everything is saved
on the server in `.env.local` and can be changed later in **Power Up**.
The full walkthrough, the database SQL and the provider checklist are in
[`docs/SETUP.md`](docs/SETUP.md).

## Accounts and security

- **Supabase accounts:** email + password (with email verification),
  Google, GitHub and Discord. Sign-up is one step per screen: name, username
  (default `sir`, checked live), email and password, verification, done. Social
  sign-in users only confirm a username. Shadow addresses you by your username.
- **Local mode** (Supabase skipped): no accounts; the browser that finishes
  setup is paired, other browsers paste the local access token from
  `.runtime/api_token`.
- Every `/api` and `/ws` call is authenticated server-side (Supabase session or
  the local access token), origin-checked (CSRF), rate-limited and size-limited,
  with strict security headers. API keys never reach the browser.

## Project layout

| Path | What lives there |
|---|---|
| `NLUI/Nexus/` | Chat manager, providers, system prompt assembly, confirm gate, wake routing |
| `NLUI/app_config.py` | The one place that reads `.env` / `.env.local` (keys, URLs, persona, Supabase) |
| `NLUI/powerup.py`, `NLUI/powerup_api.py` | Power Up and the first-run setup: every key, the Supabase project and the system prompt are stored through here |
| `NLUI/security.py` | Authentication, setup window, CSRF, rate and size limits, security headers |
| `NLUI/hands.py` | The shell/open/search/fetch tool, with its deny list |
| `NLUI/quick_commands.py`, `NLUI/query_classification.py`, `NLUI/jarvis_classifier.py` | Fast regex tier, Cohere router and the local classifier |
| `NLUI/classifier_learning.py`, `NLUI/learning_api.py` | The learning simulation's store and API |
| `NLUI/stream_engine.py` | Streaming speech-to-text and endpointing |
| `NLUI/Vocal Synthesis Engine — TTS/` | FastAPI server and TTS providers |
| `Tools/` | App, browser, file-explorer, OCR and self-query tools |
| `Shadow-System/` | Mode and tool prompts (the persona itself is `SYSTEM_PROMPT`) |
| `Frontend/` | React/Vite dashboard: `src/setup/` (first-run setup), `src/auth/` (accounts), `src/lib/errors.ts` (all user-facing error wording) |
| `supabase/migrations/` | The SQL to run once in Supabase |
| `tests/` | pytest suite |

## Behaviour worth knowing

- **Persona:** the AI system prompt comes from `SYSTEM_PROMPT` (set in the
  first-run setup or Power Up → System prompt). `{{username}}` becomes the
  user's name.
- **Speech:** answers are read out in full, sentence by sentence, while the text
  streams; interrupt any time. Text-to-speech renders up to two sentences at
  once while playback stays in order.
- **Voice cloning:** Pocket-TTS can speak in a voice cloned from your own WAV
  (Power Up → Pocket-TTS → Clone a voice). The gated model needs a Hugging Face
  Read token (`HF_TOKEN`) and the accepted kyutai/pocket-tts licence; the
  wizard asks for both. See `docs/SETUP.md` section 7.
- **Confirmation:** deleting anything or sending anything to anyone is asked
  out loud first.
- **Secrets:** tokens and env secrets are never put in tool results, model
  context, logs or speech.
- **Latency:** the opening line ("Opening Spotify, sir.") is spoken before the
  tools run. A slow classifier falls through to the LLM, and live lookups get
  "I'll check, sir." straight away.
- **Endpointing:** after 0.45 s of silence the words so far are transcribed
  and they decide the wait. A finished sentence ends after about 1.1 s, one
  ending in "and/but/so/to" waits about 2 s, and "stop" ends at once.
- **Barge-in:** off by default. Set `localStorage.shadow_barge_in = "1"` in the
  dashboard to let your voice cut Shadow off.

## Jarvis features (classifier, screen, hands-free)

- **One classifier per turn.** `NLUI/jarvis_classifier.py` reads every turn locally (no API): general, realtime, automation, creation, personal or screen, with entity, intent and a confidence meter. "Not that", "wrong" or "I didn't say that" lowers the last category's confidence. The Cohere router (`NLUI/query_classification.py`, the only remote classifier) is called only when the local reading is unsure, the turn needs a tool plan (automation / realtime) or chains several asks ("open chrome and tell me about gandhi"). Plain questions go straight to the brain: one LLM call, not three.
- **Learning simulation.** Say "run learning sim" (or pick it in the account menu). Shadow replays your earlier questions one by one, asks whether it classified each correctly and learns from every answer. Verdicts are stored per account in `.runtime/classifier_learning.db` and can be exported as JSON lines for training.
- **Routing.**
  - With the wake word ("Hey Shadow, …") Nexus decides; the classifier's reading is advice only.
  - Without it: screen → Screen-Analysis, realtime → Tavily → DuckDuckGo → Wikipedia grounding, automation → quick commands then the Automation provider, the rest → Nexus.
- **Power Up.** One panel for every key and setting: STT, TTS, Nexus, the per-function tabs, **Sign-in** (Supabase or local mode) and the **System prompt**. A green dot marks a key that is already saved; pasting a new one replaces it. Offline STT installs with one button.
- **Screen share.** Sharing never sends a message by itself. Now and then (about one share in three, after a random pause) Shadow glances at the screen and makes one short remark in his own voice; otherwise he waits until you ask. Frames stay in memory only.
- **Status strip.** Beside the model chip: phase, the classifier reading, and chips for each tool Shadow called.
- **Transcription.** Uploaded audio uses the online STT provider when enabled, else Whisper `base.en`, else the local faster-whisper `base.en`/`tiny.en` model — without switching or stopping the live microphone.
- **Hands-free.** Alt+Win toggles it in VOX and PROXY. The global hotkey needs the optional `keyboard` package.

## Tuning (environment variables)

| Variable | Default | Effect |
|---|---|---|
| `SHADOW_ROUTE_BUDGET_S` | 1.2 | Classifier budget before falling through to the LLM |
| `SHADOW_GROUNDING_TIMEOUT` | 10.0 | Cap on realtime web grounding, fallbacks included |
| `SHADOW_SEARCH_TIMEOUT` | 3.0 | Timeout for DuckDuckGo and for Wikipedia |
| `SHADOW_WAKE_CLASSIFIER_TIMEOUT` | 1.5 | Cap on wake-phrase classification |
| `SHADOW_STT_PROBE_S` | 0.45 | Silence before the endpoint probe |
| `SHADOW_STT_HOLD_S` | 1.1 | Wait after a finished-sounding sentence |
| `SHADOW_STT_MIDTHOUGHT_S` | 2.0 | Wait after a trailing conjunction |
| `SHADOW_STT_PREROLL_S` | 0.35 | Audio kept from before speech onset |
| `SHADOW_STT_REUSE_PARTIAL` | 1 | Reuse the covering partial as the final transcript |
| `SHADOW_THINK_FILLER_S` | 1.0 | VOX: silence before "One moment, sir." while the brain thinks (0 turns it off) |
| `SHADOW_API_TOKEN` | generated | Service token for scripts; the local access token in local mode |
| `SHADOW_PORT` / `SHADOW_HOST` | 7860 / 127.0.0.1 | Backend address |
| `SHADOW_ALLOWED_ORIGINS` | localhost:8443 / :7860 | Browser origins allowed to call the API |
| `SHADOW_ALLOWED_EMAILS` | — | Restrict Supabase accounts |

Provider keys go in through the setup or Power Up (stored in `.env.local` on the
server) and never in source. See `.env.example` for every variable.

## Tests

```bash
pytest tests -q
cd Frontend && npx tsc --noEmit && npm run build
```

See [`CHANGELOG.md`](CHANGELOG.md) for what changed in this upgrade.
# Shadow
