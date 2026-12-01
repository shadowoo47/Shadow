/**
 * HudBootScreen — shared futuristic HUD activation sequence for mode
 * shifts (PROXY and VOX).
 *
 * A clean, forward-looking interface presentation:
 *   calibrate (0–1500ms)   rings spin in, one light-beam pass, sync bar fills
 *   lock      (1500–1950)  core flash, full-width lock line, "LINK ESTABLISHED"
 *   readout   (1950ms+)    headline glow-settle, staged telemetry lines, phrase
 *   handoff                hold → power flash → fade → onDone()
 *
 * No static, no scan artifacts, no channel metaphor — pure HUD language.
 * The root keeps the `proxy-overlay` class and lines keep `proxy-line-in`
 * for harness compatibility.
 */
import { useEffect, useRef, useState } from "react";

export interface HudBootLine {
  text: string;
  tag: string;
}

interface HudBootScreenProps {
  /** Short link label for the lock stamp, e.g. "VOX PROTOCOL". */
  label: string;
  /** Top-left status header line. */
  header: string;
  /** One or two headline lines. */
  headline: string[];
  /** Staged telemetry lines. */
  bootLines: readonly HudBootLine[];
  /** Randomly pre-selected mode-shift feedback line. */
  phrase: string;
  /** Footer line. */
  footer: string;
  /** Called once when the full sequence has finished. */
  onDone: () => void;
}

type Phase = "calibrate" | "lock" | "readout" | "handoff";

const CALIBRATE_MS = 1500;
const LOCK_MS = 1950;
const FIRST_LINE_MS = 280;
const LINE_INTERVAL_MS = 300;
const HOLD_MS = 750;
const HANDOFF_MS = 420;

export default function HudBootScreen({
  label,
  header,
  headline,
  bootLines,
  phrase,
  footer,
  onDone,
}: HudBootScreenProps) {
  const [phase, setPhase] = useState<Phase>("calibrate");
  const [linesShown, setLinesShown] = useState(0);
  const [flashOn, setFlashOn] = useState(false);
  const doneRef = useRef(false);
  const handoffStartedRef = useRef(false);
  const onDoneRef = useRef(onDone);
  onDoneRef.current = onDone;

  const allLinesShown = linesShown >= bootLines.length;

  // Phase timeline
  useEffect(() => {
    const lockId = window.setTimeout(() => setPhase("lock"), CALIBRATE_MS);
    const readoutId = window.setTimeout(() => setPhase("readout"), LOCK_MS);
    return () => {
      window.clearTimeout(lockId);
      window.clearTimeout(readoutId);
    };
  }, []);

  // Staged telemetry lines
  useEffect(() => {
    if (phase !== "readout") return;
    if (linesShown >= bootLines.length) return;
    const delay = linesShown === 0 ? FIRST_LINE_MS : LINE_INTERVAL_MS;
    const id = window.setTimeout(() => setLinesShown((n) => n + 1), delay);
    return () => window.clearTimeout(id);
  }, [phase, linesShown, bootLines.length]);

  // Handoff: power-flash then done. ONE-SHOT — the flash timer flips
  // `phase` to "handoff", and if that were a dep it would re-run this
  // effect, whose cleanup would kill the not-yet-fired onDone timer
  // (leaving the overlay stuck at opacity 0). So the timers are armed
  // exactly once, when the last line lands.
  useEffect(() => {
    if (!allLinesShown || handoffStartedRef.current) return;
    handoffStartedRef.current = true;
    window.setTimeout(() => {
      setFlashOn(true);
      setPhase("handoff");
    }, HOLD_MS);
    window.setTimeout(() => {
      if (!doneRef.current) {
        doneRef.current = true;
        onDoneRef.current();
      }
    }, HOLD_MS + HANDOFF_MS);
    // no cleanup: the component unmounts right after onDone
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [allLinesShown]);

  const locked = phase === "lock" || phase === "readout" || phase === "handoff";

  return (
    <div
      className="proxy-overlay hud-overlay fixed inset-0 z-[100] flex flex-col items-center justify-center transition-opacity duration-300"
      data-phase={phase}
      aria-live="polite"
    >
      <div className="hud-guides" aria-hidden="true">
        <i /><i /><i />
      </div>

      <div className="hud-core-wrap" aria-hidden="true">
        <div className="hud-rings">
          <div className="hud-ring hud-ring-outer" />
          <div className="hud-ring hud-ring-arcs" />
          <div className="hud-ring hud-ring-arcs2" />
          <div className="hud-ring hud-ring-inner" />
          <div className="hud-core" />
        </div>
        <div className="hud-beam" />
      </div>

      <div className="hud-lockline" aria-hidden="true" />

      <div className="hud-topbar">
        <span>{header}</span>
        <span className="hud-topstate">
          <span className="dot" />
          {locked ? label : "Calibrating"}
        </span>
      </div>

      <div className="hud-panel">
        <span className="corners" aria-hidden="true" />
        <div className="hud-panel-top">
          <span>Interface diagnostic sequence</span>
          <span className={`hud-panel-state${locked ? " linked" : ""}`}>
            {locked ? `Link established // ${label}` : "Sync in progress"}
          </span>
        </div>

        {locked && (
          <div className="hud-headline in">
            {headline.map((line) => (
              <div key={line}>{line}</div>
            ))}
          </div>
        )}

        {phase === "readout" || phase === "handoff" ? (
          <>
            {bootLines.slice(0, linesShown).map((line) => (
              <div key={line.text} className="proxy-line-in">
                <span>
                  <span className="prompt">&gt;</span> {line.text}
                </span>
                <span className="tag">[{line.tag}]</span>
              </div>
            ))}
            {allLinesShown && (
              <div className="hud-phrase">
                <span className="prompt">&gt;</span> {phrase}
              </div>
            )}
          </>
        ) : null}

        <div className="hud-panel-bottom">
          <div className="label-row">
            <span>{locked ? "Interface reconfigured" : "Synchronizing interface"}</span>
            <span>{locked ? "100%" : "…"}</span>
          </div>
          <div className="hud-sync-track">
            <div className="hud-sync-fill" />
          </div>
        </div>
      </div>

      <div className="hud-footer">{footer}</div>

      <div className={`hud-flash${flashOn ? " on" : ""}`} aria-hidden="true" />
    </div>
  );
}
