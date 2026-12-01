# Shadow-System / pirate-style — the Pirate Caption ML Layer

This stack turns **user input and Shadow's replies** into the pirate
caption front style — **in the Proxy / Vox conversation surfaces**. The style is fully self-contained: every token below
lives in this repo (colors/gradients in `Frontend/src/pirate.css`,
lexicon and layout limits in `pirate_style.py`).

## The style (specified by this stack)

- **Type**: all-caps uncial/gothic display caps — curved "Ɛ" forms,
  skull-motif "O" glyphs. **Pirata One** carries the letterforms
  (`Frontend/src/assets/fonts/PirataOne-Regular.ttf`, SIL OFL 1.1,
  license at `Frontend/src/assets/fonts/OFL-PirataOne.txt`).
  An earlier revision listed a bundled **ONE PIECE** display font as the
  primary face, but `OnePieceFont.ttf` was never committed, so the
  reference never resolved and all text fell through to Pirata One.
  The dangling `@font-face` is gone; Pirata One is now the declared
  primary and the only bundled face.
- **Base text**: off-white `#f2ede2`, heavy black outline (8-way
  text-shadow) + soft drop shadow.
- **Emphasis gradients** (per key word): the token carries the gradient
  (`background-clip: text`, transparent fill); its **outline + outer glow**
  are drawn by a `::before` copy of the word (`content: attr(data-t)`)
  layered BEHIND it. Filters are never applied to background-clipped text
  (Chromium breaks the clip and the word turns into a dark silhouette):
  - `sun` — `#fff7d6 → #ffd75e → #ff9d1c` (gold; numbers, time, questions)
  - `ember` — `#ffe9c9 → #ff8a3d → #e6301c` (red-orange; liberation/
    energy words)
  - `dawn` — `#eaf6ff → #7fc4ff → #6a5bff` (violet-blue; mystery/
    knowledge words)
  - `divine` — `#ffffff 0% → #ffffff 40% → #cfe6ff 70% → #9ecbff 95%`
    (white radiance; deity words)
- **Layout**: horizontally centered cards, 1–3 short lines
  (≤ 22 chars), tight leading; cards pop in with a beat-scale animation.

## The "model" (zero tokens, fully local)

`pirate_style.py` is an inspectable feature scorer — no LLM, no network,
no model files:

- sentence split → word-wrap at 22 chars → cards of ≤ 3 lines
- per-token score = lexicon weight (the four dramatic registers above,
  incl. two-word phrases like "sun god", "old texts") + ALL-CAPS ratio
  + digits + exclamation adjacency + sentence-final position
- top ≤ 2 tokens/line get emphasis; weak lines get none
- `fx`: `drums` when the card is hot (exclamations / ≥2 emphasis),
  else `glow`
- `is_caption_candidate()` guard: code fences, tables, URLs, markdown
  headers/leaves render through the normal formatter (readability wins)

## Surfaces

| piece | file | role |
|---|---|---|
| canonical layer | `Shadow-System/pirate-style/pirate_style.py` | text → stylecard JSON |
| backend endpoint | `NLUI/style_api.py` → `POST /api/style/pirate` | serves the layer to the Frontend |
| render | `Frontend/src/components/PirateCard.tsx` + `Frontend/src/pirate.css` + `Frontend/src/pirate.ts` | draws cards (proxy/vox `FormattedContent` only) |
| fonts | `Frontend/src/assets/fonts/PirataOne-Regular.ttf` + `Frontend/src/assets/fonts/OFL-PirataOne.txt` | Pirata One, SIL OFL 1.1 — sole bundled face + license |

Stylecard schema (v1):

```json
{"v":1, "style":"pirate", "original":"…", "caption_like":true,
 "cards":[{"fx":"drums",
           "lines":[[{"t":"HE","em":null},{"t":"IS","em":null},
                     {"t":"HERE","em":"ember"}]]}]}
```

Mode gating is structural: only `MessageMode.tsx` (proxy/vox chat) uses
the Pirate renderer.
