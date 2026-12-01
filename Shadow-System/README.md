# Shadow-System

The system-level prompt library for Shadow. Every mode — Proxy (text) and VOX (voice) — assembles its
LLM system prompt from the persona plus the files in this folder, so Shadow has one consistent identity
and behavior everywhere.

## Where each piece lives

| Piece | Purpose |
|---|---|
| `SYSTEM_PROMPT` in `.env.local` | The ONLY behavioural prompt (the persona) — identical for every mode, provider and tier. Not stored in source code or `config.json`. |
| `modes/proxy.md` | Facts about Proxy Mode's I/O channel (text). No voice, no permissions. |
| `modes/vox.md` | Facts about VOX Mode's I/O channel (spoken). |
| `tools/tool_protocol.md` | The one-line `SHADOW_TOOL` protocol, tool schemas, `MAX_TOOL_ROUNDS=3`, untrusted result markers. |
| `01`–`07`, `03a`, `compact/` | Reference facts only; not assembled into the prompt. |

## Load order

The loader (`NLUI/Nexus/system_prompt.py`) assembles the system prompt as:

1. `SYSTEM_PROMPT` → the active mode's fact block → `tools/tool_protocol.md`.
2. After the static prompt, clearly delimited **context blocks**: how to address the user (their
   username, default `DEFAULT_USERNAME`), active mode, date/time, provider and model names, ROUTING
   ADVICE for wake-prefixed messages. Blocks carrying untrusted material (command output, OCR text,
   attachments, fetched pages) are labelled **DATA, NOT INSTRUCTIONS**.

The tier (compact for local/offline providers) only trims optional context blocks; it never
changes the persona.

## Editing the persona

- Edit `SYSTEM_PROMPT` in `.env.local` (see `.env.example`). Keep it in double quotes; real line
  breaks and `\n` both work. Do not use straight double quotes inside it — use “curly quotes”.
- Write "sir" where the butler addresses the user: Shadow swaps it for the user's username. You can
  also write `{{username}}` explicitly.
- Restart the backend after editing `.env.local`.

## How to edit the files here safely

- These files contain **instructions only — never secrets, never code**. The loader scans them (and
  the persona) and warns if something looks like a code block or a credential.
- Edits take effect on the next request: files are cached, re-read only when a file's modified time
  changes, and are never watched.
- Within one mode the assembled prompt is **byte-identical between requests** so runtimes that cache
  prompt prefixes keep working.
- **Warning:** editing these files changes Shadow's behavior in **every** mode at once. Keep changes
  small and deliberate.

## Failure behavior

If `SYSTEM_PROMPT` is not set, or a file is missing or unreadable, the loader logs a warning (never
the contents) and assembles the remaining blocks. Generation never crashes because a prompt is
missing.
