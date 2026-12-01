/**
 * PhaseStrip — "what is SHADOW doing right now", just above the input box
 * in EVERY mode (VOX, PROXY).
 *
 * The owner asked for the working process — listening, thinking, searching,
 * speaking — to be visible everywhere, with colour grading. This is the
 * perceived-zero-latency pattern learned from the reference stack: a coarse,
 * always-on phase line that flips at every boundary, so the moment a key or
 * the mic is used the user SEES progress instead of silence. It is not a
 * spinner that waits for the answer; it narrates the step.
 *
 * Display-only by design: no handlers, no timers, no audio, and the row
 * keeps its height when idle so the composer never jumps.
 *
 * Colour grading (the owner's palette — cyan family for activity, amber for
 * alerts, the app's own red while recording):
 *   idle         slate   — everything calm
 *   listening    red     — matches the live mic button
 *   transcribing cyan    — turning speech into text
 *   thinking     sky     — the model is reasoning
 *   searching    cyan    — a lookup / browser / Wikipedia step
 *   working      light   — a local action (open, close, files, screen)
 *   speaking     cyan    — audio is playing
 *   error        amber   — something needs attention
 */
import { memo } from "react";
import { CATEGORY_COLOR, useActivity, useClassification, type Activity } from "../jarvis";

export type PhaseKind =
  | "idle"
  | "listening"
  | "transcribing"
  | "thinking"
  | "searching"
  | "working"
  | "speaking"
  | "error";

/** One phase: a coarse kind plus an optional short detail line. */
export type PhaseState = { kind: PhaseKind; detail?: string };

type PhaseMeta = { label: string; color: string; live: boolean };

const PHASE_META: Record<PhaseKind, PhaseMeta> = {
  idle: { label: "Ready", color: "#64748b", live: false },
  listening: { label: "Listening", color: "#ef4444", live: true },
  transcribing: { label: "Transcribing", color: "#38e1ff", live: true },
  thinking: { label: "Thinking", color: "#38bdf8", live: true },
  searching: { label: "Searching", color: "#22d3ee", live: true },
  working: { label: "Working", color: "#7dd3fc", live: true },
  speaking: { label: "Speaking", color: "#38e1ff", live: true },
  error: { label: "Attention", color: "#f59e0b", live: false },
};

/**
 * Map a Nexus tool name to the phase it should light up. Lookup-shaped tools
 * (browser, web search, Wikipedia, screen reads) read as "Searching";
 * everything else that Shadow does locally reads as "Working".
 */
export function phaseFromTool(name: string, ok = true): PhaseKind {
  if (!ok) return "error";
  const n = (name || "").toLowerCase();
  if (
    n.includes("browser") ||
    n.includes("search") ||
    n.includes("wikipedia") ||
    n.includes("knowledge") ||
    n.includes("web")
  ) {
    return "searching";
  }
  return "working";
}

/**
 * Signals every mode already has to hand. The resolver below turns them into
 * ONE phase, in priority order, so VOX and PROXY can never disagree
 * about the vocabulary.
 */
export type PhaseSignals = {
  /** the mic is live */
  listening?: boolean;
  /** speech is being turned into text */
  transcribing?: boolean;
  /** a chat turn is in flight */
  generating?: boolean;
  /** a tool event arrived during this turn */
  tool?: PhaseState | null;
  /** audio is playing */
  speaking?: boolean;
  /** the PROXY "compiling audio" status phrase */
  compilePhrase?: string | null;
  /** the last turn failed */
  error?: string | null;
};

/** Collapse live signals into the single phase shown above the input box. */
export function resolvePhase(s: PhaseSignals): PhaseState {
  if (s.listening) return { kind: "listening" };
  if (s.transcribing) return { kind: "transcribing" };
  if (s.generating && s.tool) return s.tool;
  if (s.generating) return { kind: "thinking" };
  if (s.speaking) return { kind: "speaking" };
  if (s.compilePhrase) return { kind: "working", detail: s.compilePhrase };
  if (s.error) return { kind: "error", detail: s.error };
  return { kind: "idle" };
}

function chipText(a: Activity, live: boolean): { icon: string; text: string; color: string } {
  switch (a.kind) {
    case "tool":
      return { icon: "⚙", text: `${a.label}${a.detail ? ` → ${a.detail}` : ""} · running…`, color: "#7dd3fc" };
    case "tool_done":
      return { icon: "✓", text: a.label, color: "#4ade80" };
    case "tool_fail":
      return { icon: "✗", text: a.label, color: "#f59e0b" };
    case "route":
      return { icon: "⇢", text: `${a.label}${live ? " · running…" : ""}`, color: "#22d3ee" };
    case "screen":
      return { icon: "👁", text: a.label, color: "#fbbf24" };
  }
}

export const PhaseStrip = memo(function PhaseStrip({
  phase,
  className = "",
}: {
  /** Omit / null to render nothing (opt-in surfaces). */
  phase?: PhaseState | null;
  className?: string;
}) {
  // The classifier's last reading, shown in its own colour.
  const reading = useClassification();
  const activity = useActivity();
  if (!phase) return null;
  const meta = PHASE_META[phase.kind] ?? PHASE_META.idle;
  const detail = phase.detail?.trim();
  const ghost = reading;
  const ghostColor = ghost ? CATEGORY_COLOR[ghost.category] ?? CATEGORY_COLOR.general : "";

  return (
    <div
      data-name="PhaseStrip"
      data-phase={phase.kind}
      aria-live="polite"
      className={`flex h-[18px] min-w-0 max-w-full items-center justify-center gap-1.5 overflow-hidden px-1 font-mono text-[10.5px] uppercase tracking-wider pointer-events-none select-none ${className}`}
      style={{ color: meta.color }}
    >
      <span className="relative flex size-1.5 shrink-0">
        {meta.live && (
          <span
            className="absolute inline-flex size-full rounded-full opacity-60 animate-ping"
            style={{ backgroundColor: meta.color }}
          />
        )}
        <span
          className="relative inline-flex size-1.5 rounded-full"
          style={{ backgroundColor: meta.color, boxShadow: `0 0 8px ${meta.color}` }}
        />
      </span>
      <span className="shrink-0">{meta.label}</span>
      {ghost && (
        <span
          className="hidden sm:inline min-w-0 truncate normal-case tracking-normal opacity-60"
          style={{ color: ghostColor }}
          title={`${ghost.category} → ${ghost.routed_to} · ${Math.round(ghost.confidence * 100)}% (${ghost.source})`}
        >
          {ghost.category}
          {ghost.entity ? ` · ${ghost.entity}` : ""}
          {` · ${Math.round(ghost.confidence * 100)}%`}
        </span>
      )}
      {detail && (
        <span className="min-w-0 truncate normal-case tracking-normal text-[#8ea3b5]">{detail}</span>
      )}
      {activity.map((a) => {
        const c = chipText(a, meta.live);
        return (
          <span
            key={a.id}
            className="min-w-0 max-w-[24ch] shrink truncate rounded-full border px-1.5 normal-case tracking-normal leading-[16px] animate-[shadowChipFade_6s_ease-out_forwards]"
            style={{ color: c.color, borderColor: `${c.color}55`, backgroundColor: `${c.color}12` }}
            title={a.detail ? `${a.label} — ${a.detail}` : a.label}
          >
            {c.icon} {c.text}
          </span>
        );
      })}
      <style>{`@keyframes shadowChipFade{0%{opacity:0;transform:translateY(2px)}8%{opacity:1;transform:none}75%{opacity:1}100%{opacity:0}}`}</style>
    </div>
  );
});
