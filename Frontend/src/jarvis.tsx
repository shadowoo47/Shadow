/**
 * Jarvis port — the small shared pieces every mode uses:
 *
 *  - a window-event bus, so the SSE parser can announce the classifier's
 *    reading without threading props through modes;
 *  - useClassification(): the latest reading, for the ghost text beside READY;
 *  - <ScreenShareButton/>: shares a tab or the screen (getDisplayMedia) and
 *    streams frames to the Screen-Analysis model;
 *  - useHandsFree(): Alt+Win (Alt+Meta in the browser) toggles hands-free.
 */
import { memo, useCallback, useEffect, useRef, useState } from "react";
import { authHeaders } from "./auth";

// ---- Bus --------------------------------------------------------------------

export type Classification = {
  category: string;
  entity: string;
  intent: string;
  confidence: number;
  source: string;
  routed_to: string;
};

const EV_CLASS = "shadow:classification";
const EV_SEND = "shadow:send";

export const emitClassification = (c: Classification) =>
  window.dispatchEvent(new CustomEvent(EV_CLASS, { detail: c }));
/** Ask the visible mode to send this text as if he had typed it. */
export const emitSend = (text: string) =>
  window.dispatchEvent(new CustomEvent(EV_SEND, { detail: text }));

// ---- Activity (live "what is Shadow doing" chips) ---------------------------

export type ActivityKind = "tool" | "tool_done" | "tool_fail" | "route" | "screen";
export type Activity = { id: number; kind: ActivityKind; label: string; detail?: string; at: number };

const EV_ACTIVITY = "shadow:activity";
const EV_REMARK = "shadow:remark";
let activitySeq = 0;

/** Announce one thing Shadow is doing (tool call, route). */
export const emitActivity = (a: Omit<Activity, "id" | "at">) =>
  window.dispatchEvent(new CustomEvent(EV_ACTIVITY, { detail: { ...a, id: ++activitySeq, at: Date.now() } }));

/** Recent activity chips; each fades out after `ttl` ms. */
export function useActivity(ttl = 6000, max = 3): Activity[] {
  const [items, setItems] = useState<Activity[]>([]);
  useEffect(() => {
    const timers = new Set<number>();
    const on = (e: Event) => {
      const a = (e as CustomEvent<Activity>).detail;
      setItems((prev) => [...prev.filter((p) => !(p.label === a.label && p.kind === "tool")), a].slice(-max));
      const t = window.setTimeout(() => {
        timers.delete(t);
        setItems((prev) => prev.filter((p) => p.id !== a.id));
      }, ttl);
      timers.add(t);
    };
    window.addEventListener(EV_ACTIVITY, on);
    return () => {
      window.removeEventListener(EV_ACTIVITY, on);
      timers.forEach((t) => window.clearTimeout(t));
    };
  }, [ttl, max]);
  return items;
}

/** An unprompted remark Shadow makes on its own (spoken + shown, never sent as user text). */
export const emitRemark = (text: string) =>
  window.dispatchEvent(new CustomEvent(EV_REMARK, { detail: text }));

export function useBusRemark(handler: (text: string) => void) {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => {
    const on = (e: Event) => ref.current(String((e as CustomEvent).detail || ""));
    window.addEventListener(EV_REMARK, on);
    return () => window.removeEventListener(EV_REMARK, on);
  }, []);
}

/** App reports whether Shadow is generating/speaking, so idle remarks never interrupt. */
let shadowBusy = false;
export const setShadowBusy = (b: boolean) => {
  shadowBusy = b;
};

let lastKeyAt = 0;
if (typeof window !== "undefined") {
  window.addEventListener("keydown", () => (lastKeyAt = Date.now()), true);
}
function userIsTyping(): boolean {
  if (Date.now() - lastKeyAt < 5000) return true;
  const el = document.activeElement as HTMLInputElement | HTMLTextAreaElement | null;
  if (el && (el.tagName === "TEXTAREA" || el.tagName === "INPUT") && (el.value || "").trim()) return true;
  return false;
}

export function useBusSend(handler: (text: string) => void) {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => {
    const on = (e: Event) => ref.current(String((e as CustomEvent).detail || ""));
    window.addEventListener(EV_SEND, on);
    return () => window.removeEventListener(EV_SEND, on);
  }, []);
}

// ---- Classification ghost text ---------------------------------------------

export const CATEGORY_COLOR: Record<string, string> = {
  general: "#94a3b8",
  realtime: "#22d3ee",
  automation: "#a3e635",
  creation: "#c084fc",
  screen: "#fbbf24",
  personal: "#fb923c",
};

export function useClassification(): Classification | null {
  const [c, setC] = useState<Classification | null>(null);
  useEffect(() => {
    const on = (e: Event) => setC((e as CustomEvent<Classification>).detail);
    window.addEventListener(EV_CLASS, on);
    return () => window.removeEventListener(EV_CLASS, on);
  }, []);
  return c;
}

// ---- Screen share -----------------------------------------------------------

type FnSettings = { realtime?: boolean; tts?: string; stt?: string; provider?: string };

async function postFrame(image_b64: string) {
  await fetch("/api/screen/frame", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({ image_b64, mime: "image/jpeg" }),
  }).catch(() => undefined);
}

function grabFrame(video: HTMLVideoElement): string | null {
  const w = video.videoWidth;
  const h = video.videoHeight;
  if (!w || !h) return null;
  const scale = Math.min(1, 1600 / w);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(w * scale);
  canvas.height = Math.round(h * scale);
  canvas.getContext("2d")?.drawImage(video, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", 0.72).split(",")[1] || null;
}

/**
 * Sits just outside the composer, to its right. First click shares a tab or
 * the screen silently (he can ask any time); occasionally, at random, Shadow
 * glances via /api/screen/analyze and speaks one unprompted remark. While sharing, a fresh frame is sent every few
 * seconds — every second with the realtime toggle on — so "what's on my
 * screen" and Nexus's analyze_screen always see the present. Second click stops.
 */
export const ScreenShareButton = memo(function ScreenShareButton({ className = "" }: { className?: string }) {
  const [sharing, setSharing] = useState(false);
  const streamRef = useRef<MediaStream | null>(null);
  const timerRef = useRef<number | null>(null);

  const remarkRef = useRef<number | null>(null);
  const sharingRef = useRef(false);

  const scheduleRemark = useCallback((first: boolean) => {
    if (remarkRef.current) window.clearTimeout(remarkRef.current);
    const delay = first ? 6000 + Math.random() * 19000 : 120000 + Math.random() * 240000;
    const chance = first ? 0.35 : 0.25;
    remarkRef.current = window.setTimeout(async () => {
      remarkRef.current = null;
      if (!sharingRef.current) return;
      if (Math.random() < chance && !shadowBusy && !userIsTyping() && document.visibilityState === "visible") {
        try {
          const r = await fetch("/api/screen/analyze", {
            method: "POST",
            headers: { "Content-Type": "application/json", ...authHeaders() },
            body: JSON.stringify({
              question:
                "Glance at the screen and make one short, natural, unprompted remark (one sentence). No preamble.",
            }),
          });
          const j = (await r.json().catch(() => null)) as { ok?: boolean; answer?: string } | null;
          const answer = (j?.ok && j.answer ? String(j.answer) : "").trim();
          if (answer && sharingRef.current && !shadowBusy && !userIsTyping()) emitRemark(answer);
        } catch {
          /* stay silent */
        }
      }
      if (sharingRef.current) scheduleRemark(false);
    }, delay);
  }, []);

  const stop = useCallback(() => {
    sharingRef.current = false;
    if (remarkRef.current) window.clearTimeout(remarkRef.current);
    remarkRef.current = null;
    if (timerRef.current) window.clearInterval(timerRef.current);
    timerRef.current = null;
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    setSharing(false);
    void fetch("/api/screen/frame", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ image_b64: "" }),
    }).catch(() => undefined);
  }, []);

  useEffect(() => stop, [stop]);

  const start = useCallback(async () => {
    if (!navigator.mediaDevices?.getDisplayMedia) return;
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
    } catch {
      return; // he cancelled the picker
    }
    let settings: FnSettings = {};
    try {
      const r = await fetch("/api/functions", { headers: authHeaders() });
      settings = ((await r.json())?.functions?.screen_analysis as FnSettings) || {};
    } catch {
      /* defaults */
    }
    streamRef.current = stream;
    sharingRef.current = true;
    setSharing(true);
    stream.getVideoTracks()[0]?.addEventListener("ended", stop);

    const video = document.createElement("video");
    video.muted = true;
    video.srcObject = stream;
    await video.play().catch(() => undefined);
    await new Promise((r) => setTimeout(r, 350));

    const push = async () => {
      const f = grabFrame(video);
      if (f) await postFrame(f);
    };
    await push();
    timerRef.current = window.setInterval(push, settings.realtime ? 1000 : 4000);
    // No automatic "what's on my screen?" — he can ask any time. Now and
    // then Shadow glances on its own and makes one short remark.
    scheduleRemark(true);
  }, [stop, scheduleRemark]);

  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        if (sharing) stop();
        else void start();
      }}
      title={sharing ? "Stop sharing your screen" : "Share a tab or your screen with Shadow"}
      aria-label={sharing ? "Stop screen share" : "Share screen"}
      aria-pressed={sharing}
      className={`flex size-9 items-center justify-center rounded-full border transition-all cursor-pointer ${
        sharing
          ? "border-[#fbbf24] bg-[rgba(251,191,36,0.14)] text-[#fbbf24] shadow-[0_0_14px_rgba(251,191,36,0.45)]"
          : "border-[rgba(255,255,255,0.12)] bg-[rgba(20,20,22,0.95)] text-[#8ea3b5] hover:border-[#38e1ff] hover:text-[#38e1ff]"
      } ${className}`}
    >
      <svg className="size-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.8">
        <rect x="3" y="4" width="18" height="12" rx="2" />
        <path strokeLinecap="round" d="M8 20h8M12 16v4" />
        {sharing ? (
          <circle cx="12" cy="10" r="2.2" fill="currentColor" stroke="none" className="animate-pulse" />
        ) : (
          <path strokeLinecap="round" strokeLinejoin="round" d="M12 13V7m0 0-2.5 2.5M12 7l2.5 2.5" />
        )}
      </svg>
    </button>
  );
});

// ---- Hands-free -------------------------------------------------------------

/**
 * Hands-free state. The backend owns it (so the global Alt+Win hotkey can
 * flip it even when the dashboard is not focused); the dashboard polls it and
 * also toggles on Alt+Meta while focused.
 */
export function useHandsFree(): [boolean, () => void, string] {
  const [on, setOn] = useState(false);
  const [hotkey, setHotkey] = useState("checking…");
  // A poll that left before a toggle can land after it with the old state
  // and flip hands-free straight back; ignore polls for a moment after a toggle.
  const toggledAt = useRef(0);

  const apply = useCallback((s: { enabled?: boolean; hotkey?: string } | null) => {
    if (!s) return;
    setOn(Boolean(s.enabled));
    if (typeof s.hotkey === "string") setHotkey(s.hotkey);
  }, []);

  const toggle = useCallback(() => {
    toggledAt.current = Date.now();
    void fetch("/api/handsfree", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: "{}",
    })
      .then((r) => r.json())
      .then((s) => {
        toggledAt.current = Date.now();
        apply(s);
      })
      .catch(() => setOn((v) => !v));
  }, [apply]);

  useEffect(() => {
    let alive = true;
    const poll = () => {
      const sentAt = Date.now();
      return fetch("/api/handsfree", { headers: authHeaders() })
        .then((r) => r.json())
        .then((s) => {
          if (!alive || sentAt - toggledAt.current < 1000) return;
          apply(s);
        })
        .catch(() => undefined);
    };
    void poll();
    const id = window.setInterval(poll, 1500);
    // Windows usually swallows the Win key (Start menu), so Alt+Meta is
    // caught either way round, and Alt+H is the reliable fallback.
    const onKey = (e: KeyboardEvent) => {
      if (e.repeat) return;
      const metaCombo =
        (e.altKey && (e.key === "Meta" || e.key === "OS")) || (e.metaKey && e.key === "Alt");
      const altH = e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && (e.code === "KeyH" || e.key.toLowerCase() === "h");
      if (metaCombo || altH) {
        e.preventDefault();
        toggle();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      alive = false;
      window.clearInterval(id);
      window.removeEventListener("keydown", onKey);
    };
  }, [toggle, apply]);

  const tip = `Hands-free: Alt+Win or Alt+H. Global hotkey: ${hotkey}`;
  return [on, toggle, tip];
}
