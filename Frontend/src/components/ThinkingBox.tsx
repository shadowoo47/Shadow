/**
 * ThinkingBox — Claude-Desktop-style streaming chain-of-thought box.
 *
 * Collapsed by default: one COMPACT line showing the LATEST thinking
 * sentence plus a chevron (the box sizes to its content and truncates long
 * lines instead of stretching across — or outside — the message column).
 * Expanded: "Thought for Ns" label + the full thinking text (auto-scrolls
 * while streaming, contained with word-wrap). Collapses automatically when
 * the stream ends, keeping the last line visible — like Claude Desktop.
 *
 * The thinking text is process-only: it is never part of the answer and
 * never reaches TTS. Shown per AI message in PROXY mode.
 */
import { memo, useEffect, useRef, useState } from "react";

interface ThinkingBoxProps {
  /** Accumulated thinking text so far. */
  thinking: string;
  /** True while the model is still producing thinking for this turn. */
  active: boolean;
  /** Elapsed thinking duration in ms (drives "Thought for Ns"). */
  thoughtMs?: number;
  className?: string;
}

function lastSentence(text: string): string {
  const clean = text.trim();
  if (!clean) return "";
  // The last line is the most recent thought; fall back to a tail slice.
  const lines = clean.split(/\n+/).map((l) => l.trim()).filter(Boolean);
  let last = lines[lines.length - 1] || clean;
  // Strip raw markdown furniture so the collapsed header reads like a
  // sentence, not source ("1. **An" → "An", "> \"If you need…\"" → "If you need…").
  last = last
    .replace(/^\s*(?:[-*•]|\d+[.)])\s+/, "")
    .replace(/^>\s*/, "")
    .replace(/(\*\*|__|`|#)/g, "")
    .replace(/^["'“”]+/, "")
    .trim();
  if (!last) last = lines[lines.length - 1] || clean;
  return last.length > 110 ? `${last.slice(0, 110)}…` : last;
}

function formatThoughtMs(ms?: number): string {
  if (ms == null || ms < 0) return "";
  const s = Math.round(ms / 1000);
  if (s < 1) return "a moment";
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  return `${m}m ${s % 60}s`;
}

export const ThinkingBox = memo(function ThinkingBox({
  thinking,
  active,
  thoughtMs,
  className = "",
}: ThinkingBoxProps) {
  const [expanded, setExpanded] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);
  const collapsedRef = useRef<HTMLButtonElement>(null);

  // Auto-scroll the expanded body while new thinking arrives.
  useEffect(() => {
    if (expanded && bodyRef.current) {
      bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
    }
  }, [thinking, expanded]);

  // Collapse automatically when the stream finishes (Claude Desktop parity).
  useEffect(() => {
    if (!active) setExpanded(false);
  }, [active]);

  if (!thinking.trim() && !active) return null;

  const summary = lastSentence(thinking) || (active ? "Thinking…" : "");
  const dur = formatThoughtMs(thoughtMs);

  return (
    <div className={`select-text max-w-full min-w-0 ${className}`}>
      {/* Collapsed header (or expanded header) — compact: sizes to the
          summary, truncates overflow, never wider than the column. */}
      <button
        ref={collapsedRef}
        type="button"
        onClick={() => setExpanded((e) => !e)}
        className={`inline-flex max-w-full min-w-0 items-center gap-2 rounded-lg border border-[#38e1ff]/15 bg-[#0b111c]/70 px-3 py-1.5 text-left transition-all cursor-pointer hover:border-[#38e1ff]/40 hover:bg-[#0d1524]/80 ${
          active ? "border-[#38e1ff]/30" : ""
        }`}
        title={expanded ? "Collapse thinking" : "Expand thinking"}
        aria-expanded={expanded}
      >
        <span
          className={`min-w-0 truncate font-mono text-[12px] leading-snug text-[#8ea3b5] ${
            active ? "thinking-pulse" : ""
          }`}
        >
          {summary}
        </span>
        <svg
          className={`size-3 shrink-0 text-[#5d6f80] transition-transform duration-200 ${
            expanded ? "rotate-90" : ""
          } ${active ? "thinking-pulse" : ""}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth="2.4"
          aria-hidden="true"
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M9 5l7 7-7 7" />
        </svg>
      </button>

      {/* Expanded body — contained: long lines wrap inside the box. */}
      {expanded && (
        <div className="mt-1 max-w-full overflow-hidden rounded-lg border border-[#38e1ff]/15 bg-[#0a111c]/80">
          <div className="border-b border-[#38e1ff]/10 px-3 py-1.5 font-mono text-[10.5px] uppercase tracking-[0.14em] text-[#5d6f80]">
            {active ? "Thinking" : dur ? `Thought for ${dur}` : "Thought"}
          </div>
          <div
            ref={bodyRef}
            className="scroll-thin max-h-56 overflow-y-auto whitespace-pre-wrap break-words px-3 py-2 font-mono text-[12px] leading-relaxed text-[#9fb3c8]"
          >
            {thinking.trim() || (active ? "Thinking…" : "")}
            {active && <span className="thinking-pulse text-[#38e1ff]"> ▍</span>}
          </div>
        </div>
      )}
    </div>
  );
});
