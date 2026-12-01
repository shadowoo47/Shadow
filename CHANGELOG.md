# Changelog

Upgrade of [shadowoo47/Shadow](https://github.com/shadowoo47/Shadow), grouped by
the requested tasks. Paths are relative to the repository root; `TTS/` means
`NLUI/Vocal Synthesis Engine — TTS/` and `STT/` means `NLUI/Auditory Input — STT/`.

## 1. Supabase authentication

- Email + password, Google, GitHub and Discord sign-in (Supabase Auth, PKCE).
- Screens: Login, Sign up, Verify email, Onboarding, Forgot / Reset password,
  OAuth callback. Every dashboard route is protected; sessions persist across
  reloads and refresh automatically; Log out in the account menu.
- Sign-up is one step per screen with a progress bar, Back/Next and
  transitions: name (last name optional) → username (default `sir`, live
  availability, 3–20 `[A-Za-z0-9_]`) → email + password (strength meter,
  confirm field, show/hide) → verify email (link or 6-digit code, Resend with a
  60 s cooldown; the account stays inactive until verified) → "Account created".
  No phone number anywhere.
- New OAuth users only confirm a username (default `sir`).
- `profiles` table with sign-up trigger and row level security (own row only).
- Shadow addresses the user by username (default `sir`) in its replies and voice.
- The backend verifies every Supabase session itself (JWKS ES256/RS256, or
  HS256 secret; audience, issuer, expiry, role), optional `SHADOW_ALLOWED_EMAILS`.

**Added:** `Frontend/src/auth/AuthProvider.tsx`, `auth/guards.tsx`, `auth/ui.tsx`,
`auth/passwordStrength.ts`, `auth/useUsernameAvailability.ts`, `auth/VerifyEmailPanel.tsx`,
`auth/pages/LoginPage.tsx`, `SignUpPage.tsx`, `VerifyEmailPage.tsx`, `OnboardingPage.tsx`,
`ForgotPasswordPage.tsx`, `ResetPasswordPage.tsx`, `AuthCallbackPage.tsx`,
`Frontend/src/lib/supabase.ts`, `lib/username.ts`, `lib/config.ts`, `Frontend/src/routes.tsx`,
`supabase/migrations/0001_profiles.sql`, `docs/SETUP.md`, `tests/conftest.py`,
`tests/test_security_auth.py`.
**Changed:** `Frontend/src/main.tsx`, `App.tsx` (account menu, log out, username),
`auth.ts`, `useNexusVoice.ts` (sends the username), `Frontend/package.json`
(`@supabase/supabase-js`, `react-router`), `NLUI/security.py`, `TTS/server.py`
(`/api/auth/config`, `/api/auth/me`, SPA routes), `NLUI/Nexus/types.py`,
`NLUI/Nexus/system_prompt.py`, `NLUI/Nexus/manager.py`.

## 2. Agentic mode removed

Removed the UI, toggles, routes, hooks, state, prompts, tools, config, docs and
dependencies of agentic mode (coding-agent broker, terminals, project picker,
agent voice commands, supervisor mode). No commented-out code was left behind.

**Deleted:** `NLUI/Agentic/` (`__init__.py`, `broker.py`, `claude_config.py`,
`config_record.py`, `launch_env.py`, `lifecycle_guard.py`, `output_observer.py`,
`preflight.py`, `projects.py`, `pty_host.mjs`, `pty_host.py`, `router.py`,
`session_manager.py`, `shadow_bridge.py`, `supervisor.py`), `NLUI/Nexus/agent_spawn.py`,
`NLUI/Nexus/agentic_gate.py`, `Tools/Agentic-Query/` (`__init__.py`, `agentic_query.py`),
`Shadow-System/modes/agentic_supervisor.md`, `Frontend/src/components/agentic/`
(`AgentWindows.tsx`, `AgenticBootScreen.tsx`, `AgenticScreen.tsx`, `AgenticTerminal.tsx`,
`ClaudeSettingsModal.tsx`, `agenticApi.ts`), `Frontend/src/agentEvents.ts`,
`Frontend/src/components/ProjectsPickerModal.tsx`, `tests/test_agentic_gate.py`,
`tests/test_agentic_state.py`, `tests/test_broker.py`.
**Added:** `NLUI/redaction.py` (output redaction kept for `hands.py`),
`Frontend/src/lib/conversation.ts` (conversation id helper).
**Changed:** `NLUI/Nexus/confirm_gate.py`, `NLUI/Nexus/manager.py`, `NLUI/Nexus/types.py`,
`NLUI/Nexus/wake_routing.py`, `NLUI/tool_api.py`, `NLUI/query_classification.py`,
`NLUI/style_api.py`, `NLUI/activity.py`, `NLUI/hands.py`, `Tools/Self-Query/self_query.py`,
`TTS/server.py`, `server.py`, `Shadow-System/tools/tool_protocol.md`,
`Shadow-System/pirate-style/README.md`, `Shadow-System/pirate-style/pirate_style.py`,
`plans/follow-prompt-md-drive-link-delegated-lagoon.md`, `Frontend/src/App.tsx`,
`VoiceOrb.tsx`, `components/MessageMode.tsx`, `PhaseStrip.tsx`, `PirateCard.tsx`,
`SharedComposer.tsx`, `ThinkingBox.tsx`, `pirate.ts`, `jarvis.tsx`, `useNexusVoice.ts`,
`package.json` / `package-lock.json` (`node-pty`, `@xterm/headless` removed),
`Frontend/package.json` (`@xterm/*` removed), `tests/test_confirm_gate.py`,
`test_dialogue_register.py`, `test_jarvis_port.py`, `test_round6_fixes.py`,
`test_pirate_style.py`, `test_wake_routing.py`.

## 3. UI upgrade (same layout, no dashboards)

- Design tokens, Inter / JetBrains Mono wiring (the old Figma font classes did
  not resolve and silently fell back), refined spacing and type scale, visible
  focus rings, selection colour, reduced-motion support, micro-animations.
- The dark theme was polished (no light theme was added), responsive top bar
  and account menu.
- Auth and setup screens share one visual language with the dashboard (orb,
  grid backdrop, glass card, step transitions).

**Changed:** `Frontend/src/index.css`, `App.tsx`, `SettingsPanel.tsx`,
`components/AdminPanel.tsx`, `FileAttachmentView.tsx`, `MessageMode.tsx`, `Mic.tsx`,
`ModelDownloadModal.tsx`, `ModelThinkingPopover.tsx`, `PhaseStrip.tsx`, `SharedComposer.tsx`,
`ThinkingBox.tsx`, `VoiceChooserModal.tsx`; `Frontend/package.json` (`framer-motion`,
unused, removed).

## 4. Central error module

- `Frontend/src/lib/errors.ts` maps every failure (Supabase Auth codes, PostgREST
  codes, backend error codes, HTTP status, network failures, provider messages)
  to one friendly message: invalid login, wrong password, unverified email,
  email in use, username taken, weak password, rate limit, network, OAuth
  cancelled/failed, expired session, missing API key, quota exceeded, TTS
  failure, unknown, plus setup and Supabase configuration errors.
- No raw error, server text or stack trace is shown anywhere; the error
  boundary and unhandled rejections show friendly text; developers still get
  details in the console in dev builds.
- Backend failures use stable error codes and never include tracebacks.

**Added:** `Frontend/src/lib/errors.ts`.
**Changed:** `Frontend/src/api.ts`, `main.tsx`, `App.tsx`, `useNexusVoice.ts`,
`useVoiceMatrix.ts`, `SettingsPanel.tsx`, `components/PowerUpModal.tsx`,
`FunctionProviderTab.tsx`, `FileAttachmentView.tsx`, `VoiceChooserModal.tsx`,
`AdminPanel.tsx`, `ModelThinkingPopover.tsx`, `TTS/server.py`.

## 5. Image generation removed

**Changed:** `NLUI/function_providers.py` (image function, Hugging Face fallbacks),
`NLUI/vision_tools.py`, `NLUI/Nexus/jarvis_routing.py`, `NLUI/jarvis_classifier.py`
("image" category), `NLUI/tool_api.py` (`generate_image`), `TTS/server.py`
(`/api/images/*`), `Shadow-System/tools/tool_protocol.md`, `Frontend/src/jarvis.tsx`
(image panel), `useNexusVoice.ts`, `App.tsx`, `components/FunctionProviderTab.tsx`,
`PowerUpModal.tsx`, `tests/test_jarvis_port.py`.

## 6. Training removed from NLUI/TTS (TTS inference kept)

- Voice cloning and every training/data-collection path are gone (clone CLI,
  reference audio upload, consent flow, prosody blueprint collector, segment
  extraction, Pocket-TTS clone weights, ElevenLabs cloning). All TTS providers
  still synthesise; Pocket-TTS uses its built-in voices.
- Classifier learning kept and made interactive: "run learning sim" /
  "shadow run learning sim" opens the **learning simulation**: it replays earlier
  questions, asks for a verdict on each in a loop, learns at once (taught
  answers override the rules) and keeps a per-account database for future
  training (`.runtime/classifier_learning.db`, exportable as JSON lines).

**Deleted:** `TTS/main.py`, `TTS/prosody_dashboard.py`, `TTS/Vocal Matrix/segment_extractor.py`,
`TTS/Vocal Matrix/text_analyzer.py`.
**Added:** `NLUI/classifier_learning.py`, `NLUI/learning_api.py`,
`Frontend/src/components/LearningSimModal.tsx`, `tests/test_learning_sim.py`.
**Changed:** `TTS/vocal_matrix.py`, `TTS/engine_paths.py`, `TTS/tts_providers/pocket_tts.py`,
`elevenlabs.py`, `base.py`, `net.py`, `NLUI/model_paths.py`, `TTS/server.py`,
`NLUI/jarvis_classifier.py`, `NLUI/Nexus/manager.py`, `Frontend/src/components/PowerUpModal.tsx`,
`VoiceChooserModal.tsx`, `api.ts`, `useVoiceMatrix.ts`, `SettingsPanel.tsx`, `App.tsx`,
`tests/test_e2e.py`, `test_nexus.py`, `test_tts_cache.py`.

## 7. Configuration moved to `.env.local`

- `NLUI/app_config.py` is the one place that reads configuration: API keys,
  API URLs, `DEFAULT_USERNAME=sir`, the multiline-safe `SYSTEM_PROMPT` and the
  Supabase values. `.env.example` has placeholders only; `.env.local` is gitignored.
- `config.json` keeps only non-sensitive settings (keys and endpoints are
  stripped on every load and save).
- Secrets stay on the server; only the Supabase URL and publishable key are
  public, and the server hands them to the dashboard at runtime.
- The persona moved fully into `SYSTEM_PROMPT` (agent paragraphs removed) and
  the persona file was deleted.

**Added:** `NLUI/app_config.py`.
**Deleted:** `Shadow-System/persona/shadow_butler.md`.
**Changed:** `.env.example`, `.gitignore`, `config.json`, `NLUI/Nexus/providers/base.py`,
`anthropic_provider.py`, `cohere_provider.py`, `groq_provider.py`, `nvidia_provider.py`,
`ollama.py`, `openai_provider.py`, `openrouter_provider.py`, `xai_provider.py`,
`xkiro_provider.py`, `NLUI/Nexus/registry.py`, `NLUI/Nexus/system_prompt.py`,
`NLUI/function_providers.py`, `NLUI/query_classification.py`,
`STT/stt_providers/groq_stt_provider.py`, `gemini_stt_provider.py`,
`Tools/Browser-Query/tab_bridge.py`, `TTS/tts_providers/base.py`, `registry.py`, `gemini.py`,
`elevenlabs.py`, `TTS/tts_config.py`, `TTS/server.py`, `Shadow-System/README.md`,
`Shadow-System/01_role_and_identity.md` … `07_positive_framing.md`,
`Shadow-System/compact/shadow_compact.md`, `Frontend/vite.config.ts`,
`Frontend/src/vite-env.d.ts`, `tests/test_persona.py`, `test_config.py`, `test_nexus.py`,
`test_jarvis_port.py`.

## 8. Security and bug fixes

No real secrets were found in the repository or its history. Rotate any key
that an older Shadow saved into `config.json`, or that was ever shared.

| # | Problem | Fix |
|---|---|---|
| 1 | Loopback was trusted as an identity; any web page could drive the API (CSRF) | Every `/api` and `/ws` route authenticated (Supabase session or token); state changes from foreign origins refused |
| 2 | `tts_config` copied environment keys into `config.json` | Overlay removed; secret-shaped fields stripped on load and save |
| 3 | API keys stored in plain text in `config.json` | Keys live only in `.env.local` (owner-only permissions), written atomically |
| 4 | Gemini key sent in the URL query string | Sent in the `x-goog-api-key` header |
| 5 | Piper: `_VOICE_CACHE` undefined, every Piper render failed | Defined |
| 6 | Rate-limiter buckets never pruned (unbounded memory) | Expired windows pruned |
| 7 | Body size limits applied only to some requests | Limits on every route; chunked bodies without length refused (411) |
| 8 | Validation errors echoed submitted values (could echo keys) | Errors name fields only |
| 9 | Stack traces in 500 responses | Generic handler, details only in the server log |
| 10 | Clients could inject system messages / context blocks | Dropped server-side |
| 11 | Untyped request bodies | Pydantic models with length and pattern limits |
| 12 | CORS allowed every origin | Configured origins only, no credentials |
| 13 | No security headers | CSP, frame denial, nosniff, referrer and permissions policies, COOP/CORP, HSTS on HTTPS, `no-store` on API |
| 14 | Backend bound to `0.0.0.0` by default | `127.0.0.1` by default |
| 15 | `dev:backend` started uvicorn directly (broke RealtimeSTT's spawned worker on Windows) | Runs `scripts/serve_backend.py` |
| 16 | The built dashboard had no fallback for client-side routes (a refresh on /login or /setup would 404) | SPA fallback with a path-traversal check |
| 17 | The error boundary rendered raw error text | Friendly recovery screen |
| 18 | Unhandled promise rejections surfaced raw | Global handler |
| 19 | Raw backend / provider errors shown in the UI | Central error module (task 4) |
| 20 | WebSocket chat messages not validated or capped | Validated and capped |
| 21 | Production source maps shipped | Disabled |
| 22 | Generated service token stored where it could be committed | `.runtime/api_token`, gitignored, owner-only |
| 23 | AI / markdown rendering | Audited: all output is rendered as React text (no HTML sinks); avatar URLs limited to `https://` |
| 24 | Vulnerable dependency floors | FastAPI ≥ 0.116.1, Starlette ≥ 0.47.2, python-multipart ≥ 0.0.18, Pillow ≥ 10.3.0, torch/torchaudio ≥ 2.6.0; added python-dotenv, PyJWT[crypto]; Vite 8, @vitejs/plugin-react 6, Tailwind 4.1, TypeScript 5.7 |
| 25 | First-run setup must not open the server to others | Anonymous setup only from this computer (loopback client, no foreign `X-Forwarded-For` hop, `Host` / `X-Forwarded-Host` checks against DNS rebinding, allowed `Origin`); closes for good when setup finishes |
| 26 | The dev proxy hid the real client address | Vite proxy forwards it (`xfwd`) |
| 27 | A Supabase secret / service-role key could be pasted as the public key | Refused (`sb_secret_…` and `service_role` JWTs) |
| 28 | Writing a multiline value into `.env.local` could corrupt the lines after it | Values written as one escaped line; closing quotes detected correctly |

**Changed:** `NLUI/security.py`, `TTS/server.py`, `server.py`, `scripts/serve_backend.py`,
`scripts/dev.mjs`, `NLUI/NLUI.py`, `TTS/tts_providers/piper.py`, `TTS/tts_config.py`,
`TTS/tts_providers/gemini.py`, `requirements.txt`, `Frontend/vite.config.ts`,
`Frontend/src/main.tsx`, `NLUI/app_config.py`.

## Follow-up A. First-run setup and one Power Up for everything

- New guided setup on first start: Brain (any LLM provider) → Voice → Hearing →
  Tools, each skippable → Supabase URL + publishable key (verified live, or
  "Use without accounts"). With Supabase: create an account or log in (with a
  database check, Copy SQL and the redirect URLs to add), then the system
  prompt. Without: the system prompt, then this browser is paired (local mode).
- Power Up is the single place for every key and setting, now including
  **Sign-in** (change the Supabase project or turn accounts off) and the
  **System prompt**. All key storage on the server goes through one module.
- The dashboard no longer bakes in any env values; it reads the public settings
  from the server, so changes apply without a rebuild.

**Added:** `NLUI/powerup.py`, `NLUI/powerup_api.py`, `Frontend/src/setup/SetupProvider.tsx`,
`setup/setupApi.ts`, `setup/SetupPage.tsx`, `setup/SetupWizard.tsx`, `setup/AccountStep.tsx`,
`setup/PersonaStep.tsx`, `setup/LocalAccessPage.tsx`, `setup/parts.tsx`, `setup/steps.ts`,
`Frontend/src/components/powerup/SignInTab.tsx`, `components/powerup/SystemPromptTab.tsx`,
`tests/test_setup_powerup.py`.
**Changed:** `NLUI/app_config.py`, `NLUI/security.py`, `TTS/server.py` (credential routes
moved to `powerup_api.py`, TTS/STT toggles delegate to `powerup.py`),
`Frontend/src/auth.ts`, `auth/AuthProvider.tsx`, `auth/guards.tsx`, `auth/ui.tsx`,
`routes.tsx`, `main.tsx`, `lib/config.ts`, `lib/supabase.ts`, `lib/errors.ts`, `api.ts`,
`components/PowerUpModal.tsx`, `components/FunctionProviderTab.tsx`, `App.tsx`,
`Frontend/vite.config.ts`, `Frontend/src/vite-env.d.ts`, `.env.example`,
`.figma/make/dev.json`, `README.md`, `docs/SETUP.md`.

## Follow-up B. Long answers are spoken in full

Shadow used to stop speaking after two sentences / 250 characters and say
"The rest of the answer is on your screen". It now reads the whole answer,
sentence by sentence (you can still interrupt).

**Changed:** `Frontend/src/useNexusVoice.ts`, `Frontend/src/App.tsx`.

## Follow-up C. Pocket-TTS voice cloning (back, on request) and the account menu

Voice cloning returns for Pocket-TTS only (it was removed in section 6; the
owner asked for it back). Power Up → Vocal Synthesis Engine → Pocket-TTS →
**Clone a voice** opens a three-step wizard:

1. **Recording:** upload a `.wav` (any name). It is checked (real WAV, 3 s to
   10 min, up to 25 MB) and saved in the project root under its own name; an
   existing file with that name is never overwritten (`name (2).wav`).
2. **Model:** the gated `kyutai/pocket-tts` cloning weights. Without a Hugging
   Face token the wizard asks for one (saved as `HF_TOKEN` in `.env.local`);
   if the account has not accepted the model's licence it links to the model
   page and checks again; otherwise it downloads straight away with progress
   (into `Models/pockettts/`, resumable, renamed only when complete).
3. **Clone:** after the owner confirms they may clone the voice, builds the
   voice (`pocket:clone`), makes it Shadow's voice and offers a sample.

The catalog voices keep working, and use the cloning checkpoint once it is
installed. The token is sent to Hugging Face only (not to the CDN redirect),
never returned to the browser, and never logged.

**Account menu:** in Proxy mode the "sir" chip covered the conversation
sidebar's header (logo, collapse, New). It now sits in the sidebar's footer
(opening upward) and, with the sidebar collapsed, beside the expand button.

**Added:** `NLUI/Vocal Synthesis Engine — TTS/pocket_clone_api.py`,
`Frontend/src/components/powerup/PocketCloneWizard.tsx`, `tests/test_pocket_clone.py`.
**Changed:** `TTS/tts_providers/pocket_tts.py`, `TTS/tts_providers/registry.py`,
`TTS/server.py`, `NLUI/model_paths.py`, `NLUI/app_config.py`, `NLUI/security.py`,
`Frontend/src/components/PowerUpModal.tsx`, `Frontend/src/lib/errors.ts`,
`Frontend/src/api.ts`, `Frontend/src/App.tsx`, `Frontend/src/components/MessageMode.tsx`,
`.env.example`, `README.md`, `docs/SETUP.md`.

## Workspace

Figma Make project files: `.figma/make/install`, `dev`, `dev.json`, `site.json` (preview
runs the dashboard from `Frontend/`), `.figma/README.md`, `.figma/make/deploy.json`,
`.gitattributes`, `.mise.toml`, `AGENTS.md`, `CLAUDE.md`.
