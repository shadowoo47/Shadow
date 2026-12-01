# Shadow

Voice-first desktop assistant: a Python/FastAPI backend (`NLUI/`) and a
React 19 + Vite 8 + Tailwind CSS v4 dashboard (`Frontend/`). Inside Figma Make
only the dashboard runs; the Python backend needs a local Python toolchain.

## Development Server

A Vite development server for `Frontend/` is **already running** on `$PORT`
(default 8443), started by `.figma/make/dev`. Do not start it manually.

- `/api` and `/ws` are proxied to the backend on `127.0.0.1:7860`. Without a
  running backend the dashboard shows the first-run setup with a
  "server isn't running" banner — that is expected in the Make preview.
- Dependencies install with `pnpm --dir Frontend install` (`.figma/make/install`).

## Project Structure

Start with the task-relevant entries; follow imports only when needed.

- `Frontend/src/main.tsx` — entry: `SetupProvider` → `AuthProvider` → router
- `Frontend/src/routes.tsx` — routes (`/` dashboard, `/setup`, `/local-access`, auth pages)
- `Frontend/src/App.tsx` — the dashboard (voice orb, chat, Power Up, account menu)
- `Frontend/src/setup/` — first-run setup screens and the setup status provider
- `Frontend/src/auth/` — Supabase accounts (pages, guards, shared form UI in `ui.tsx`)
- `Frontend/src/lib/` — runtime config, Supabase client, `errors.ts` (all user-facing error wording)
- `Frontend/src/components/PowerUpModal.tsx` — Power Up (every key and setting)
- `Frontend/src/index.css` — Tailwind import, design tokens, global styles
- `Frontend/vite.config.ts` — Vite config (no env values are baked in; backend proxy)
- `NLUI/app_config.py` — the only reader of `.env` / `.env.local`
- `NLUI/powerup.py`, `NLUI/powerup_api.py` — key / Supabase / system-prompt storage and the setup API
- `NLUI/security.py` — auth, setup window, CSRF, limits, headers
- `NLUI/Vocal Synthesis Engine — TTS/server.py` — the FastAPI app
- `supabase/migrations/` — SQL for the Supabase project
- `tests/` — pytest suite (`cd tests && python -m pytest -q`)
- `docs/SETUP.md`, `CHANGELOG.md`, `README.md`

## Rules

- Secrets never reach the browser: only the Supabase URL and publishable key
  are public, served at runtime by `GET /api/setup/status`.
- User-facing errors go through `Frontend/src/lib/errors.ts`; never show raw
  server or provider text.
- Typecheck the dashboard with `cd Frontend && pnpm exec tsc --noEmit`.

## Styling

Tailwind CSS v4 through `@tailwindcss/vite`; `Frontend/src/index.css` imports
Tailwind and holds the `--shadow-*` design tokens. Use utility classes in JSX;
put global element styles inside `@layer base { ... }` so utilities still apply.
Fonts: Inter (`font-sans`) and JetBrains Mono (`font-mono`), wired in `index.css`.
