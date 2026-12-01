import { authHeaders } from "./auth";

// ---- Shared browser-audio plumbing (round 5, §3) ----------------------------
//
// ONE MIC POLICY (implemented in App.tsx; this module carries the shared
// pieces): capture is opened per take (getUserMedia when a take starts) and
// RELEASED at take end — before the reply speaks. If playback ever overlaps
// a still-open capture, the track is muted in software (track.enabled=false)
// as a belt-and-braces gate; the hardware is fully released only by
// releaseMicHardware() (stop / unmount).
//
// Why per-take and not "hold the mic open": on a Bluetooth headset every
// getUserMedia open flips A2DP (stereo sink) -> HFP (hands-free) and every
// close flips back. The target is EXACTLY ONE open/close pair per voice
// turn. An extra pair (double opens, probe opens) is what wedges a headset
// until it is power-cycled; holding capture open during playback is worse
// still — the output itself drops to 16 kHz hands-free quality.
//
// Everything in this module is best-effort: reporting or fading must never
// break capture or playback.

// Bluetooth-safe capture constraints (moved from App.tsx, unchanged).
//
// Plain `{ audio: true }` leaves Chrome's echoCancellation, noiseSuppression
// and autoGainControl switched ON. On Windows those processors are the usual
// reason a Bluetooth headset drops out of A2DP into hands-free mode and then
// wedges until it is power-cycled: AEC demands matched capture/render
// formats, which a headset cannot give while its input is 16 kHz mono HFP
// and its output is 48 kHz stereo A2DP.
//
// Mono keeps the request aligned with what a hands-free endpoint actually
// provides, and no sampleRate is forced so the browser never has to
// reconfigure the device to satisfy us.
//
// Self-transcription (hearing its own reply) is not a risk here: capture is
// released per take before the reply speaks, and any overlap is muted in
// software (see the ttsSpeaking effect in App.tsx).
export const BT_SAFE_AUDIO: MediaTrackConstraints = {
  echoCancellation: false,
  noiseSuppression: false,
  autoGainControl: false,
  channelCount: 1,
};

// ---- Audio lifecycle events (§3.1) -----------------------------------------
// POST /api/audio/event (additive). Fire-and-forget; never throws. Bursts of
// the same event name inside 250 ms coalesce into one report (a Bluetooth
// profile flip can fire devicechange several times in a row).
let lastEventAt = new Map<string, number>();

export function reportAudioEvent(
  event: string,
  data: Record<string, unknown> = {},
): void {
  if (typeof window === "undefined") return;
  try {
    const now = Date.now();
    const last = lastEventAt.get(event) ?? 0;
    if (now - last < 250) return;
    lastEventAt.set(event, now);
    void fetch("/api/audio/event", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ event, ...data }),
    }).catch(() => {});
  } catch {
    /* reporting must never break audio */
  }
}

// The REAL data the browser can see for an open capture stream: device
// label, track settings (sampleRate / channelCount) and the output sinks
// that exist right now. Packed into the note string so it lands in the
// AUDIO trace line verbatim.
export async function describeCapture(
  stream: MediaStream,
): Promise<{ device: string; sr: number; ch: number; note: string }> {
  const out = { device: "", sr: 0, ch: 0, note: "" };
  try {
    const track = stream.getAudioTracks()[0];
    if (track) {
      const s = track.getSettings() as MediaTrackSettings & {
        sampleRate?: number;
      };
      out.device = (track.label || "").slice(0, 80);
      out.sr = Number(s.sampleRate) || 0;
      out.ch = Number(s.channelCount) || 0;
    }
  } catch {
    /* settings are cosmetic for the trace */
  }
  const parts: string[] = [];
  if (out.device) parts.push(`mic=${out.device}`);
  if (out.sr) parts.push(`${out.sr} Hz`);
  if (out.ch) parts.push(`${out.ch} ch`);
  try {
    if (navigator.mediaDevices?.enumerateDevices) {
      const devs = await navigator.mediaDevices.enumerateDevices();
      const outputs = devs
        .filter((d) => d.kind === "audiooutput")
        .map((d) => d.label || "unnamed output")
        .slice(0, 3);
      if (outputs.length) parts.push(`outputs: ${outputs.join(" | ")}`);
    }
  } catch {
    /* enumerateDevices is allowed to fail */
  }
  out.note = parts.join("; ").slice(0, 160);
  return out;
}

// ---- Output fade config (round 4, unchanged source of truth) ---------------
// GET /api/audio/config -> audio.output_fade_ms (default 10 ms), fetched once
// per page load.
let outputFadeMs = 10;
let fadeConfigLoaded = false;

export async function ensureAudioConfig(): Promise<void> {
  if (fadeConfigLoaded || typeof window === "undefined") return;
  fadeConfigLoaded = true;
  try {
    const res = await fetch("/api/audio/config", { headers: authHeaders() });
    if (!res.ok) return;
    const cfg = (await res.json()) as { output_fade_ms?: number };
    const fade = Number(cfg.output_fade_ms);
    if (Number.isFinite(fade) && fade >= 0) outputFadeMs = Math.min(fade, 100);
  } catch {
    /* default fade stays in force */
  }
}

export function getOutputFadeMs(): number {
  return outputFadeMs;
}

// ---- ~10 ms WebAudio output fade on BOTH players (§3.3) --------------------
// A bare `pause(); currentTime = 0` cuts the waveform mid-cycle — a
// full-scale click straight into a Bluetooth stack that may be re-negotiating
// its profile. stopWithFade() ramps a GainNode to zero over ~10 ms first.
//
// Elements are routed through a shared AudioContext + per-element GainNode
// ONLY while the context is actually running: routing an element through a
// suspended context would silence it outright. When no context is available
// the stop degrades to the old hard stop and reports player_stop_hard so
// the fallback is visible in the trace instead of silent.

let fadeCtx: AudioContext | null = null;
const fadeNodes = new WeakMap<HTMLAudioElement, GainNode>();

function fadeContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  try {
    if (!fadeCtx) {
      const AC =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext })
          .webkitAudioContext;
      if (!AC) return null;
      fadeCtx = new AC();
    }
    if (fadeCtx.state === "suspended") {
      void fadeCtx.resume().catch(() => {});
    }
    return fadeCtx.state === "running" ? fadeCtx : null;
  } catch {
    return null;
  }
}

export function attachOutputFade(audio: HTMLAudioElement): void {
  const ctx = fadeContext();
  if (!ctx || fadeNodes.has(audio)) return;
  try {
    const src = ctx.createMediaElementSource(audio);
    const gain = ctx.createGain();
    gain.gain.value = 1;
    src.connect(gain);
    gain.connect(ctx.destination);
    fadeNodes.set(audio, gain);
  } catch {
    /* cross-origin media or no WebAudio: the element keeps direct output */
  }
}

function hardStop(audio: HTMLAudioElement): void {
  try {
    audio.pause();
    audio.currentTime = 0;
  } catch {
    /* already detached */
  }
}

export function stopWithFade(audio: HTMLAudioElement, fadeMs: number): void {
  const gain = fadeNodes.get(audio);
  if (!gain || fadeMs <= 0 || !fadeCtx || fadeCtx.state !== "running") {
    reportAudioEvent("player_stop_hard", {
      dir: "out",
      note: `stop without fade (fade=${fadeMs} ms, webaudio=${Boolean(gain)})`,
    });
    hardStop(audio);
    return;
  }
  try {
    const t = fadeCtx.currentTime;
    const g = gain.gain;
    g.cancelScheduledValues(t);
    g.setValueAtTime(Math.max(g.value, 0.0001), t);
    g.linearRampToValueAtTime(0.0001, t + Math.max(fadeMs, 1) / 1000);
    window.setTimeout(() => hardStop(audio), fadeMs + 10);
  } catch {
    hardStop(audio);
  }
}

// Round-4 volume fade-in (kept as-is): a short ramp on every chunk start so
// the output device (often a headset mid profile-switch) never begins on a
// full-scale sample.
export function fadeIn(audio: HTMLAudioElement, fadeMs: number): void {
  if (fadeMs <= 0) return;
  try {
    audio.volume = 0;
    const t0 = performance.now();
    const step = () => {
      const k = Math.min(1, (performance.now() - t0) / fadeMs);
      audio.volume = k;
      if (k < 1 && !audio.paused) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  } catch {
    /* volume ramp must never break playback */
  }
}
