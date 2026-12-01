/**
 * pirate.ts — client side of the PIRATE caption front style.
 *
 * The canonical layer lives in Shadow-System/pirate-style (served at
 * POST /api/style/pirate). This module mirrors ONLY the cheap guard
 * (isCaptionCandidate) so obvious non-prose never triggers a fetch,
 * and renders the backend stylecard; on any failure callers fall back
 * to the normal formatter. Proxy/vox surfaces only.
 */

export interface PirateToken { t: string; em: string | null }
export interface PirateCardShape {
  lines: PirateToken[][];
  fx: "drums" | "glow";
}
export interface PirateStyleCard {
  v: number;
  style: "pirate";
  original: string;
  caption_like: boolean;
  cards: PirateCardShape[];
}

/** Mirrors the layer's guard (keep in sync with pirate_style.py). */
export function isCaptionCandidate(text: string): boolean {
  const t = text || "";
  if (t.length < 4 || t.length > 1200) return false;
  if (t.includes("```") || t.includes("~~")) return false;
  if (/\|\s*.*\s*\|/.test(t) || /https?:\/\/\S+/.test(t)) return false;
  if (/^\s{0,3}#{1,6}\s/m.test(t)) return false;
  if ((t.match(/\*/g) || []).length >= 2 && t.includes("\n")) return false;
  return true;
}

const cache = new Map<string, PirateStyleCard | null>();
const CACHE_MAX = 120;

/**
 * Synchronous cache peek.
 *
 * MessageMode unmounts its whole tree when the view closes (`if (!open)
 * return null`), so switching vox<->proxy remounts every message. Without
 * a synchronous restore each one would drop back to the plain formatter
 * and re-convert after the debounce — the mode-change glitch. Callers use
 * this to seed state on mount and to skip the debounce on a cache hit.
 */
export function peekStyleCard(text: string): PirateStyleCard | null {
  if (!text) return null;
  return cache.get(text) ?? null;
}

// Round 4 (F7): the proxy boot burst — every message card fetched its own
// /api/style/pirate POST on first render (Log A seq 268-289: 22 POSTs in
// ~90 ms). Concurrent fetches within a short window are now coalesced
// into ONE /api/style/pirate/batch request; each caller still gets its
// own card (or null) resolved from the batch.
const BATCH_WINDOW_MS = 20;
type PendingEntry = {
  promise: Promise<PirateStyleCard | null>;
  resolve: (card: PirateStyleCard | null) => void;
};
let batchPending: Map<string, PendingEntry> | null = null;

function remember(text: string, card: PirateStyleCard | null): void {
  if (card && card.style !== "pirate") card = null;
  if (cache.size > CACHE_MAX) {
    const first = cache.keys().next().value;
    if (first !== undefined) cache.delete(first);
  }
  cache.set(text, card);
}

async function flushStyleBatch(): Promise<void> {
  const pending = batchPending;
  batchPending = null;
  if (!pending || pending.size === 0) return;
  try {
    const res = await fetch("/api/style/pirate/batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ texts: Array.from(pending.keys()) }),
    });
    if (!res.ok) throw new Error(String(res.status));
    const payload = (await res.json()) as { cards: Record<string, PirateStyleCard | null> };
    const cards = payload.cards ?? {};
    for (const [text, entry] of pending.entries()) {
      const card = cards[text] ?? null;
      remember(text, card);
      entry.resolve(card);
    }
  } catch {
    for (const [text, entry] of pending.entries()) {
      remember(text, null);
      entry.resolve(null);
    }
  }
}

export async function fetchStyleCard(text: string): Promise<PirateStyleCard | null> {
  if (!isCaptionCandidate(text)) return null;
  if (cache.has(text)) return cache.get(text) ?? null;
  const existing = batchPending?.get(text);
  if (existing) return existing.promise;
  if (!batchPending) {
    batchPending = new Map<string, PendingEntry>();
    setTimeout(() => void flushStyleBatch(), BATCH_WINDOW_MS);
  }
  let resolve!: (card: PirateStyleCard | null) => void;
  const promise = new Promise<PirateStyleCard | null>((r) => {
    resolve = r;
  });
  batchPending.set(text, { promise, resolve });
  return promise;
}
