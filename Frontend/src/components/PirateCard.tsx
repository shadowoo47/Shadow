/**
 * PirateCard.tsx — renders a message in the PIRATE front style (proxy/vox
 * surfaces). Falls back to the normal formatter
 * while loading, on failure, or for non-prose content.
 *
 * The layer that DECIDES the cards is Shadow-System/pirate-style
 * (zero tokens, local); this component only draws what it receives.
 *
 * Layout is a NORMAL chat message (left-aligned, wrapping text), not a
 * stack of centred caption cards — see pirate.css.
 */

import { useEffect, useState } from "react";
import { fetchStyleCard, peekStyleCard, type PirateStyleCard, type PirateToken } from "../pirate";
import "../pirate.css";

/**
 * Texts that have already been drawn once.
 *
 * MessageMode returns null when the view closes, so every vox<->proxy
 * switch remounts all messages. Pop is an ENTRANCE animation: it plays
 * the first time a message appears and never on a later remount,
 * otherwise the whole transcript re-animates on every mode change.
 */
const settled = new Set<string>();

type PirateState = {
  /** the text this state belongs to */
  forText: string;
  card: PirateStyleCard | null;
  done: boolean;
};

function stateFor(text: string): PirateState {
  const cached = peekStyleCard(text);
  return {
    forText: text,
    card: cached && cached.cards.length > 0 ? cached : null,
    done: !!cached,
  };
}

/**
 * Coerce one card's ``lines`` into rows the renderer can trust.
 *
 * The contract is ``lines: {t, em}[][]``. A long reply once came back with
 * bare STRINGS in that array (the backend's tail-collapse branch joined
 * each line instead of tokenising it), and `line.map(...)` threw
 * "line.map is not a function" — which unmounted the entire conversation
 * view, not just the one message.
 *
 * That bug is fixed at the source, but a malformed card must never again
 * be able to take the whole view down, so rows are normalised here too:
 * a string becomes one token, anything else unusable is dropped, and a
 * card left with no rows is skipped. Worst case a message renders plain,
 * never a blank screen.
 */
function normaliseLines(lines: unknown): PirateToken[][] {
  if (!Array.isArray(lines)) return [];
  const rows: PirateToken[][] = [];
  for (const raw of lines) {
    if (Array.isArray(raw)) {
      const row = raw
        .filter((t): t is PirateToken => !!t && typeof t === "object" && typeof (t as PirateToken).t === "string")
        .map((t) => ({ t: (t as PirateToken).t, em: (t as PirateToken).em ?? null }));
      if (row.length) rows.push(row);
    } else if (typeof raw === "string" && raw.trim()) {
      // Salvage the old broken shape: the whole line as a single token.
      rows.push([{ t: raw, em: null }]);
    }
  }
  return rows;
}

function CardView({ card, text }: { card: PirateStyleCard; text: string }) {
  // Decided once per mount, so a later re-render can never cut the
  // entrance animation off half-way.
  const [animate] = useState(() => {
    if (settled.has(text)) return false;
    settled.add(text);
    return true;
  });

  return (
    <div className="pirate-wrap">
      {card.cards.map((c, ci) => {
        const lines = normaliseLines(c.lines);
        if (!lines.length) return null;   // nothing renderable: skip the card
        return (
        <div
          key={ci}
          className={`pirate-card${c.fx === "drums" ? " fx-drums" : ""}${animate ? "" : " is-settled"}`}
        >
          {/* Lines are INLINE, not block divs. Rendering each stylecard line
              as a block stacked them one above another ("word over word"),
              so a message read as a column of strips instead of a reply.
              Inline spans let the browser reflow the whole message as one
              wrapping paragraph, the way normal chat text behaves. */}
          {lines.map((line, li) => (
            <span key={li} className="pirate-line">
              {line.map((tok, ti) => (
                <span key={ti}>
                  <span
                    className={tok.em ? `pirate-t pirate-em pirate-em-${tok.em}` : "pirate-t"}
                    data-t={tok.em ? tok.t : undefined}
                  >
                    {tok.t}
                  </span>
                  {ti < line.length - 1 ? " " : null}
                </span>
              ))}
              {li < lines.length - 1 ? " " : null}
            </span>
          ))}
        </div>
        );
      })}
    </div>
  );
}

export default function PirateText({
  text,
  fallback,
}: {
  text: string;
  fallback: React.ReactNode;
}) {
  // Seed from the module cache SYNCHRONOUSLY. MessageMode unmounts the
  // whole transcript on a vox<->proxy switch; without this every message
  // would flash back to the plain formatter and re-convert after the
  // debounce. A cached message renders in its final form immediately.
  const [state, setState] = useState<PirateState>(() => stateFor(text));

  useEffect(() => {
    if (!text) {
      setState({ forText: text, card: null, done: true });
      return;
    }
    // Cache hit: resolve at once, no debounce, no fallback flash.
    const cached = peekStyleCard(text);
    if (cached) {
      setState(stateFor(text));
      return;
    }
    // Cache miss: only now do we wait for the text to settle and fetch.
    setState((s) => (s.forText === text ? s : { forText: text, card: null, done: false }));
    let alive = true;
    const timer = window.setTimeout(async () => {
      const c = await fetchStyleCard(text);
      if (!alive) return;
      setState(stateFor(text));
    }, 420);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [text]);

  if (!state.done || !state.card || state.forText !== text) return <>{fallback}</>;
  return <CardView card={state.card} text={text} />;
}
