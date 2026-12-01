# Setting up Shadow

This guide takes a fresh checkout to a working Shadow: install, the first-run
setup screens, the optional Supabase accounts, and where every setting lives
afterwards.

## 1. Requirements

- Python 3.10+ (3.11+ recommended)
- Node.js 20.19+ or 22.12+ (the dashboard uses Vite 8), with npm
- Optional: a microphone, Tesseract (OCR tool), [Ollama](https://ollama.com) for a local brain

## 2. Install

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate      macOS/Linux:  source .venv/bin/activate
# CPU-only PyTorch first, so pip does not pull the CUDA build:
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
npm install            # also installs Frontend/ via postinstall
```

You do **not** need to create `.env.local` by hand: the first-run setup writes
it. (To configure by hand instead, `cp .env.example .env.local` and fill it in;
see the reference in section 8.)

## 3. Start

```bash
npm run dev            # backend on 127.0.0.1:7860 + dashboard on http://localhost:8443
```

Open **http://localhost:8443 on the computer running Shadow**. For safety, the
first-run setup only accepts that computer (not another device on your network).

## 4. The first-run setup

The dashboard opens the setup on the first start. One step per screen, with
Back, Skip and a progress bar:

| Step | What it asks | Skip? |
|---|---|---|
| 1 · Brain | The AI provider that does the thinking (OpenAI, Anthropic, Groq, OpenRouter, xAI, NVIDIA NIM, xKiro, or Ollama on this computer), its API key and optionally a model | Yes |
| 2 · Voice | The text-to-speech engine (Edge-TTS is free and needs no key; ElevenLabs, Gemini, Piper, Pocket-TTS) | Yes |
| 3 · Hearing | Speech recognition (offline RealtimeSTT, Groq Whisper, Gemini) | Yes |
| 4 · Tools | Optional keys: query classifier (Cohere), web search (Tavily), screen analysis, automation | Yes |
| 5 · Sign-in | Your Supabase project URL and publishable key (`VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY`) | Yes: "Use without accounts" |
| 6 · Personality | The AI system prompt (persona). Paste it; it is required | No |

- Each key is sent once to your own Shadow server and saved in `.env.local`
  (never in the browser, never in `config.json`). The screens only ever learn
  whether a key is saved.
- The Supabase step checks the URL and key against Supabase before saving. A
  secret or service-role key is refused: that value is sent to browsers.
- **With Supabase:** the next screen is "Create your Shadow account". It checks
  the database (with a **Copy SQL** button, see 5.2) and lists the redirect URLs
  to add (5.3). Create the account or log in. Social sign-in users confirm a
  username (default `sir`). Then paste the system prompt, and you're in.
- **Without Supabase (local mode):** paste the system prompt, finish, and this
  browser is paired automatically (section 6).
- Setup closes for good once finished; from then on everything is in **Power
  Up**. To run it again: stop Shadow, delete `.runtime/setup.json`, start again.

## 5. Supabase accounts (optional)

### 5.1 Project and keys

1. Create a project at [supabase.com](https://supabase.com/dashboard).
2. **Project URL:** Project Settings → Data API (`https://<ref>.supabase.co`).
3. **Publishable key:** Project Settings → API Keys → *Publishable key*
   (`sb_publishable_…`; legacy projects: the `anon` key). It is public by design.
   Never use the *secret* / `service_role` key anywhere in Shadow.

### 5.2 Database: run the SQL once

Open **SQL Editor → New query**, paste
[`supabase/migrations/0001_profiles.sql`](../supabase/migrations/0001_profiles.sql)
(the setup's **Copy SQL** button copies it) and **Run**. It is safe to run again.
It creates:

- `public.profiles` (`id` → `auth.users.id`, `username`, `full_name`,
  `avatar_url`, `created_at`) with format checks and case-insensitive unique
  usernames (so only one account can be `sir`);
- row level security: a user can read, create and update **only their own row**,
  and may write only `username`, `full_name` and `avatar_url`;
- `public.username_available(candidate)` for the live username check;
- the `on_auth_user_created` trigger that creates the profile for every new
  account (an invalid or taken username is left empty and picked at onboarding).

### 5.3 Authentication settings

In **Authentication**:

- **Sign In / Providers → Email:** enabled, with **Confirm email** on
  (accounts stay inactive until the address is verified).
- **URL Configuration:**
  - *Site URL:* `http://localhost:8443`
  - *Redirect URLs:* add each of
    - `http://localhost:8443/auth/callback`
    - `http://localhost:8443/reset-password`
    - `http://127.0.0.1:8443/auth/callback`
    - `http://127.0.0.1:8443/reset-password`
    - the same two paths on any other address you open Shadow from (for
      example `http://localhost:7860/...` for the built dashboard served by the
      backend, a LAN address, or a hosted preview origin).
- **Emails → Confirm signup (optional):** add `{{ .Token }}` to the template to
  let people type the 6-digit code instead of clicking the link. The sign-up
  screen accepts both.
- For real use, configure **custom SMTP** (Authentication → Emails → SMTP).
  Supabase's built-in sender is heavily rate-limited.

### 5.4 Google, GitHub and Discord

Every provider uses the same callback URL:

```
https://<ref>.supabase.co/auth/v1/callback
```

For this project that is `https://dylugrthykaukemjpoif.supabase.co/auth/v1/callback`.

| Provider | Create the app | Then in Supabase |
|---|---|---|
| Google | Google Cloud Console → APIs & Services → OAuth consent screen (set it up), then Credentials → Create credentials → OAuth client ID → *Web application*. Authorised redirect URI: the callback URL | Authentication → Providers → Google: enable, paste Client ID and Client secret |
| GitHub | GitHub → Settings → Developer settings → OAuth Apps → New OAuth App. Homepage: your Site URL. Authorization callback URL: the callback URL. Generate a client secret | Providers → GitHub: enable, paste Client ID and secret |
| Discord | Discord Developer Portal → Applications → New Application → OAuth2 → Redirects: add the callback URL. Copy Client ID and reset/copy Client Secret | Providers → Discord: enable, paste Client ID and secret |

Until a provider is enabled, its button shows "Sign-in didn't work". Email
sign-in works without any of them.

### 5.5 Who may use Shadow

Any verified account in your project can sign in. To restrict it, set
`SHADOW_ALLOWED_EMAILS=you@example.com,partner@example.com` in `.env.local`.

## 6. Local mode (no accounts)

If you skip Supabase, Shadow still refuses every request without credentials.
The browser that finishes setup is paired automatically. Another browser shows
**Unlock Shadow**: paste the *local access token*, which is

- the contents of `.runtime/api_token` (created on first start, readable only by
  you), or
- `SHADOW_API_TOKEN` from `.env.local` if you set one.

The same token works for your own scripts (`X-Shadow-Token` header). "Lock this
browser" in the account menu forgets the pairing. You can switch to accounts
later in Power Up → Sign-in.

## 7. Power Up (after setup)

The Power Up panel is the one place for every key and setting:

- **STT / TTS / Nexus / function tabs:** provider keys, models, voices, offline
  model downloads. Keys are saved to `.env.local` on the server.
- **Sign-in — Supabase:** change the project, or turn accounts off (local mode).
  Changing the project signs everyone out.
- **System prompt:** edit Shadow's persona; it applies from the next message.
- **Voice cloning (Pocket-TTS):** TTS tab → Pocket-TTS → *Clone a voice*. Upload
  a WAV of the voice (10 to 30 s of one clean speaker works best; it is saved in
  the Shadow folder). The cloning model is gated on Hugging Face: create a free
  account, accept the licence on https://huggingface.co/kyutai/pocket-tts, and
  paste a *Read* token from https://huggingface.co/settings/tokens when the
  wizard asks. The wizard downloads the model, then clones the voice once you
  confirm you have permission to use it.

## 8. Environment reference (`.env.local`)

| Variable | Written by | Purpose |
|---|---|---|
| `VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY` | Setup / Power Up → Sign-in | Supabase project (public values; empty = local mode) |
| `SYSTEM_PROMPT` | Setup / Power Up → System prompt | The persona, stored as one line with `\n` escapes |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY`, `XAI_API_KEY`, `XKIRO_API_KEY`, `OPENROUTER_API_KEY`, `NVIDIA_API_KEY`, `COHERE_API_KEY`, `GEMINI_API_KEY`, `ELEVENLABS_API_KEY`, `TAVILY_API_KEY` | Setup / Power Up | Provider keys (server only) |
| `HF_TOKEN` | Power Up → Pocket-TTS → Clone a voice | Hugging Face Read token for the gated cloning model (server only) |
| `FN_*_API_KEY` | Power Up function tabs | A key for one function only |
| `*_API_URL`, `OLLAMA_HOST` | By hand | Provider endpoints (defaults are the public APIs) |
| `DEFAULT_USERNAME` | By hand | How Shadow addresses users without a username (default `sir`) |
| `SHADOW_ALLOWED_EMAILS` | By hand | Restrict accounts |
| `SHADOW_HOST`, `SHADOW_PORT` | By hand | Backend address (default `127.0.0.1:7860`) |
| `SHADOW_ALLOWED_ORIGINS` | By hand | Browser origins allowed to call the API |
| `SHADOW_API_TOKEN` | By hand | Service / local access token (else `.runtime/api_token`) |
| `SHADOW_SITE_URL` | By hand | Public dashboard URL for auth redirects |
| `SUPABASE_JWT_SECRET` | By hand | Only for legacy HS256 projects |

## 9. Using Shadow from another device

Finish setup on the Shadow computer first. Then add the device's dashboard
origin to `SHADOW_ALLOWED_ORIGINS` (and, with Supabase, its `/auth/callback` and
`/reset-password` URLs to the redirect list). The dev dashboard already listens
on your network; set `SHADOW_HOST=0.0.0.0` only if you serve the built
dashboard from the backend directly.

## 10. Troubleshooting

| You see | Do this |
|---|---|
| "Shadow's server isn't running" | Start it with `npm run dev` (or `npm run dev:backend`); the page reconnects by itself |
| "Finish setup on the Shadow computer" | Open `http://localhost:8443` on the machine running Shadow |
| "Run the SQL" / "Database not ready" | Run `supabase/migrations/0001_profiles.sql` (5.2) |
| "Supabase rejected that key" | Copy the *publishable* key again (Project Settings → API Keys) |
| "Sign-in didn't work" on a social button | Enable that provider in Supabase (5.4) and add the redirect URLs (5.3) |
| No confirmation email | Check spam, wait out the rate limit, or set up custom SMTP |
| "That token didn't work" | Copy `.runtime/api_token` again (local mode) |
| "Accept the model licence first" (voice cloning) | Accept the terms on https://huggingface.co/kyutai/pocket-tts with the account that owns the token, then press *I've accepted it, continue* |

## 11. Security notes

- Rotate any API key that was ever stored in `config.json` by an older Shadow,
  pasted into chat, or committed anywhere. New keys only live in `.env.local`.
- `.env.local` and `.runtime/` are gitignored and written with owner-only
  permissions; back up your system prompt, it exists only there.
- Every `/api` and `/ws` call is authenticated (Supabase session or the local
  access token), origin-checked, rate-limited and size-limited.
