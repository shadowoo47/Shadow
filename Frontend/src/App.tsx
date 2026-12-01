import { Component, memo, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import VoiceOrb, { type OrbMode } from "./VoiceOrb";
import MouseEffects from "./click-effects";
import MessageMode, {
  type AttachedFile,
  type ChatSession,
  type Message,
} from "./components/MessageMode";
import AdminPanel from "./components/AdminPanel";
import MicDeviceSelector from "./components/Mic";
import {
  createAttachedFile,
  ClaudeFileCard,
  ModernDropOverlay,
  ImagePreviewModal,
  buildRichPromptWithAttachments,
  extractAttachmentImages,
} from "./components/FileAttachmentView";
import { Composer } from "./components/SharedComposer";
import { PhaseStrip, phaseFromTool, resolvePhase, type PhaseState } from "./components/PhaseStrip";
import SettingsPanel from "./SettingsPanel";
import { useVoiceMatrix } from "./useVoiceMatrix";
import ModelDownloadModal from "./components/ModelDownloadModal";
import PowerUpModal, { PowerUpButton } from "./components/PowerUpModal";
import { api, type NexusMessage } from "./api";
import { uiLog, attachmentCategory, sizeBucket } from "./uiLog";

import { authHeaders, wsProtocols } from "./auth";
import { useAuth } from "./auth/AuthProvider";
import { friendlyMessage } from "./lib/errors";
import { addressAs } from "./lib/username";
import { LearningSimModal } from "./components/LearningSimModal";
import { useNexusVoice } from "./useNexusVoice";
import { BT_SAFE_AUDIO, describeCapture, reportAudioEvent } from "./audioIO";
import { ModelThinkingPopover, type ThinkingEffort } from "./components/ModelThinkingPopover";
import { VoiceChooserModal } from "./components/VoiceChooserModal";
import ProxyBootScreen from "./components/ProxyBootScreen";
import VoxBootScreen from "./components/VoxBootScreen";
import { emitActivity, setShadowBusy, useBusRemark, useBusSend, useHandsFree } from "./jarvis";


// Short human labels for the phase strip (the raw tool names are internal).
const TOOL_PHASE_LABELS: Record<string, string> = {
  browser_query: "browser",
  self_query: "system",
  file_explorer_query: "files",
  screen_query: "screen",
  "shadow.ui": "interface",
};

// -- PROXY MODE -------------------------------------------------------------
// "Message Mode" is now PROXY MODE. Entering it plays a holographic CLI
// diagnostic boot screen, and inside it audio is strictly ON-DEMAND:
// zero auto-play, TTS only via the per-message Listen button (with a
// "compiling" status line shown while the audio file is generated).
//
// Random, non-repetitive feedback pools (one is picked per event).
const PROXY_MODE_SHIFT_PHRASES = [
  "System shifted. Proxy Mode is now operational.",
  "Interface reconfigured. Baseline Proxy protocols online.",
  "VOX Mode terminated. Initializing Proxy link.",
  "Decoupling visual streams. Proxy network active.",
  "Redirecting system focus. Proxy architecture deployed.",
  "Core operational matrix updated. Proxy Mode confirmed.",
  "Altering interface layout. Proxy status established.",
  "Clearing background telemetry. Proxy environment ready.",
  "Switching data lanes. Proxy communication channels open.",
  "Command suite modified. System running on Proxy parameters.",
] as const;

// -- VOX MODE ---------------------------------------------------------------
// "VOX Mode" is now VOX MODE — Voice-Operated Transmission. The default
// dashboard (voice orb + auto TTS). Entering it from PROXY Mode plays a
// dedicated holographic boot sequence. It is enforced ONLY on an explicit
// mode shift, a cold system restart, or a backend reconnection — never on a
// standard page refresh.
//
// Random, non-repetitive mode-shift feedback pool (one is picked per event).
const VOX_MODE_SHIFT_PHRASES = [
  "Frequency handshake established. VOX link online.",
  "Transition complete. Audio pipeline routed to VOX parameters.",
  "VOX architecture deployed. Shifting to voice-operated protocols.",
  "Proxy channels closed. Initializing vocal transmission stream.",
  "System synchronized. Audio-driven network active.",
  "Decoupling visual text layers. VOX environment verified.",
  "Core baseline adjusted. Listening on primary voice frequency.",
  "Altering communication matrix. VOX mode confirmed.",
  "Vocal synthesizer and recognition nodes engaged. Standby.",
  "Command suite running strictly on voice-operated parameters.",
] as const;

/** Voice barge-in: opt-in (localStorage shadow_barge_in = "1") because
 *  speaker echo on some setups clears the threshold. */
const BARGE_IN_RMS_SPEAKING = 0.055;
const BARGE_IN_HOLD_MS = 200;
function bargeInEnabled(): boolean {
  try {
    return localStorage.getItem("shadow_barge_in") === "1";
  } catch {
    return false;
  }
}

const PROXY_TTS_COMPILE_PHRASES = [
  "Reading it out now, sir. One moment.",
  "A moment, sir. Preparing the audio.",
  "Finding my voice, sir.",
  "Clearing my throat, sir.",
  "One moment, sir. I'll read it to you.",
  "Preparing the recording, sir.",
  "Very good, sir. Audio in a moment.",
  "Rendering that aloud, sir.",
  "Just a moment while I say it properly, sir.",
  "The audio is on its way, sir.",
] as const;

// Pick a random entry that is NOT the one shown last time, so consecutive
// clicks/entries never repeat the same line.
function pickPhrase(list: readonly string[], lastIdxRef: { current: number }): string {
  let idx = Math.floor(Math.random() * list.length);
  if (list.length > 1) while (idx === lastIdxRef.current) idx = Math.floor(Math.random() * list.length);
  lastIdxRef.current = idx;
  return list[idx];
}

// -- LLM context budget -----------------------------------------------------
// Every request used to carry the FULL session history with every attachment
// re-embedded (raw file content + base64 images), so simple questions burned
// 250,000+ tokens per call. History is now windowed and sanitized:
const HISTORY_WINDOW = 12; // recent messages sent with the request
const MAX_HISTORY_CHARS = 2500; // per-message ceiling (backend trims too)

function trimHistoryContent(text: string): string {
  if (!text) return text;
  if (text.length <= MAX_HISTORY_CHARS) return text;
  return `${text.slice(0, MAX_HISTORY_CHARS)}\n…[truncated for context budget]`;
}

/** Build the Nexus request history from a chat session.
 *
 *  - Keeps only the most recent HISTORY_WINDOW messages.
 *  - Past attachments are downgraded to short stubs (name/size/lines) —
 *    their raw content and base64 images are never re-sent.
 *  - Only the CURRENT user message may carry image payloads.
 */
function buildLlmHistory(
  sessionMessages: Message[] | undefined,
  currentPrompt: string,
  currentImages: string[],
): NexusMessage[] {
  const history: NexusMessage[] = [];
  if (sessionMessages && sessionMessages.length > 0) {
    for (const m of sessionMessages.slice(-HISTORY_WINDOW)) {
      if (m.role === "root") {
        const stubbed = m.attachments
          ? m.attachments.map((a) => ({ ...a, textContent: undefined, dataUrl: undefined }))
          : undefined;
        history.push({
          role: "user",
          content: trimHistoryContent(buildRichPromptWithAttachments(m.text, stubbed)),
          images: [],
        });
      } else if (m.role === "ai" && m.text.trim()) {
        history.push({ role: "assistant", content: trimHistoryContent(m.text), images: [] });
      }
    }
  }
  history.push({ role: "user", content: currentPrompt, images: currentImages });
  return history;
}


// Returns current time formatted as HH:MM AM/PM
function getFormattedTime(): string {
  const now = new Date();
  return now.toLocaleTimeString("en-US", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
  });
}

// Live Current Date & Time displayed at top center
function LiveDateTime() {
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const dateStr = now
    .toLocaleDateString("en-US", {
      weekday: "short",
      month: "short",
      day: "numeric",
      year: "numeric",
    })
    .toUpperCase();

  const timeStr = now
    .toLocaleTimeString("en-US", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: true,
    })
    .toUpperCase();

  return (
    <div className="fixed left-1/2 top-[22px] -translate-x-1/2 flex items-center gap-[8px] pointer-events-none select-none z-30">
      <span className="size-[5px] rounded-full bg-[#38e1ff] shadow-[0_0_8px_#38e1ff]" />
      <span className="font-mono text-[11px] font-normal tracking-[1.6px] text-[#8ea3b5]">
        {dateStr} <span className="text-[#3b4a59] mx-[2px]">•</span>{" "}
        <span className="text-[#e8f1f7]">{timeStr}</span>
      </span>
    </div>
  );
}

// Top navigation bar: PROXY Icon Button at top-right
/** `local`: no accounts (local mode) — the menu locks this browser instead of logging out. */
type MenuUser = { username: string; fullName: string; email: string; avatarUrl: string; local: boolean };

// Account menu: who is signed in, the learning sim, and log out (local mode:
// lock this browser). `chip` sits top-left on the dashboard (or beside the
// collapsed conversation sidebar) and opens downward; `row` fills the
// conversation sidebar's footer and opens upward.
const UserMenu = memo(function UserMenu({
  user,
  onSignOut,
  onOpenLearningSim,
  variant = "chip",
}: {
  user: MenuUser;
  onSignOut: () => void;
  onOpenLearningSim: () => void;
  variant?: "chip" | "row";
}) {
  const row = variant === "row";
  const [open, setOpen] = useState(false);
  const [avatarFailed, setAvatarFailed] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const initial = (user.fullName || user.username || "?").trim().slice(0, 1).toUpperCase();
  return (
    <div ref={rootRef} className={`relative pointer-events-auto ${row ? "w-full" : ""}`}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Account menu for ${user.username}`}
        className={
          row
            ? `group flex w-full items-center gap-2.5 rounded-xl border px-2 py-1.5 text-left transition-all duration-200 cursor-pointer ${
                open ? "border-[#38e1ff]/50 bg-[#181e2b]" : "border-transparent hover:bg-[#181e2b]"
              }`
            : `group flex h-9 items-center gap-2 rounded-xl border pl-1 pr-2.5 backdrop-blur-md transition-all duration-200 cursor-pointer shadow-[0_4px_16px_rgba(0,0,0,0.4)] ${
                open
                  ? "border-[#38e1ff]/60 bg-[rgba(56,225,255,0.1)]"
                  : "border-[rgba(142,163,181,0.22)] bg-[rgba(9,12,19,0.85)] hover:border-[#38e1ff]/50 hover:bg-[rgba(56,225,255,0.06)]"
              }`
        }
      >
        {user.avatarUrl && !avatarFailed ? (
          <img src={user.avatarUrl} alt="" referrerPolicy="no-referrer" onError={() => setAvatarFailed(true)} className="size-7 rounded-lg object-cover" />
        ) : (
          <span className="flex size-7 items-center justify-center rounded-lg bg-[rgba(56,225,255,0.14)] text-[12px] font-semibold text-[#38e1ff]">{initial}</span>
        )}
        {row ? (
          <span className="flex min-w-0 flex-1 flex-col">
            <span className="truncate text-[13px] text-[#e8f1f7] group-hover:text-white">{user.local ? user.username : user.fullName || user.username}</span>
            <span className="truncate font-mono text-[10.5px] text-[#5d6f80]">{user.local ? "Local mode" : `@${user.username}`}</span>
          </span>
        ) : (
          <span className="hidden max-w-[140px] truncate font-mono text-[11.5px] text-[#cbd5e1] group-hover:text-white sm:inline">{user.username}</span>
        )}
        <svg className={`${row ? "size-3 shrink-0" : "hidden size-3 sm:block"} text-[#64788a] transition-transform ${open !== row ? "rotate-180" : ""}`} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" aria-hidden="true">
          <path strokeLinecap="round" strokeLinejoin="round" d="M6 9l6 6 6-6" />
        </svg>
      </button>
      {open ? (
        <div
          role="menu"
          className={`hud-menu absolute left-0 z-50 overflow-hidden rounded-2xl border border-[rgba(142,163,181,0.18)] bg-[rgba(10,14,22,0.97)] shadow-[0_18px_50px_rgba(0,0,0,0.6)] backdrop-blur-xl ${
            row ? "bottom-full mb-2 w-full" : "top-11 w-[248px]"
          }`}
          style={{ transformOrigin: row ? "bottom left" : "top left" }}
        >
          <div className="border-b border-white/[0.06] px-4 py-3">
            <p className="truncate text-[13.5px] font-medium text-white">{user.local ? "Local mode" : user.fullName || user.username}</p>
            <p className="truncate font-mono text-[11.5px] text-[#38e1ff]">{user.local ? `Shadow calls you “${user.username}”` : `@${user.username}`}</p>
            {user.local ? (
              <p className="mt-0.5 truncate text-[11.5px] text-[#64788a]">No accounts · this browser is paired</p>
            ) : user.email ? (
              <p className="mt-0.5 truncate text-[11.5px] text-[#64788a]">{user.email}</p>
            ) : null}
          </div>
          <div className="p-1.5">
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setOpen(false);
                onOpenLearningSim();
              }}
              className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left text-[13px] text-[#cbd5e1] transition-colors hover:bg-white/[0.05] hover:text-white"
            >
              <svg className="size-4 text-[#c084fc]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
                <path strokeLinecap="round" strokeLinejoin="round" d="M12 3l1.8 4.6L18.5 9l-4.7 1.4L12 15l-1.8-4.6L5.5 9l4.7-1.4L12 3zM18 15l.9 2.1L21 18l-2.1.9L18 21l-.9-2.1L15 18l2.1-.9L18 15z" />
              </svg>
              Learning simulation
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setOpen(false);
                onSignOut();
              }}
              className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left text-[13px] text-[#ffb4b4] transition-colors hover:bg-[rgba(255,99,99,0.08)]"
            >
              <svg className="size-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
                <path strokeLinecap="round" strokeLinejoin="round" d="M15 17l5-5-5-5M20 12H9M12 21H5a2 2 0 01-2-2V5a2 2 0 012-2h7" />
              </svg>
              {user.local ? "Lock this browser" : "Log out"}
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
});

const TopNavBar = memo(function TopNavBar({
  onOpenConversation,
  messageCount,
  proxyActive,
  onOpenAdmin,
  adminActive,
  user,
  onSignOut,
  onOpenLearningSim,
}: {
  onOpenConversation: () => void;
  messageCount: number;
  proxyActive: boolean;
  onOpenAdmin: () => void;
  adminActive: boolean;
  user: MenuUser;
  onSignOut: () => void;
  onOpenLearningSim: () => void;
}) {
  return (
    <header
      className="content-stretch flex items-center justify-between px-[clamp(1rem,3vw,2rem)] pt-[20px] pb-[8px] relative shrink-0 w-full z-[70] pointer-events-none"
      data-name="TopNavBar"
    >
      {/* Top Left: account menu. In Proxy mode the conversation view shows
          it in its sidebar instead (here it covered the sidebar header). */}
      {proxyActive ? (
        <span aria-hidden="true" />
      ) : (
        <UserMenu user={user} onSignOut={onSignOut} onOpenLearningSim={onOpenLearningSim} />
      )}

      {/* Top Right: PROXY Icon Button with the ADMIN icon stacked directly
          beneath it — PROXY switches the conversation mode, ADMIN opens the
          operator log (api.log). Both stay visible in vox and proxy mode. */}
      <div className="flex flex-col items-center gap-[8px] pointer-events-auto">
        <button
          type="button"
          onClick={onOpenConversation}
          className={`group relative flex size-9 items-center justify-center rounded-xl border backdrop-blur-md transition-all duration-200 cursor-pointer shadow-[0_4px_16px_rgba(0,0,0,0.4)] ${
            proxyActive
              ? "proxy-icon-active"
              : "border-[rgba(142,163,181,0.22)] bg-[rgba(9,12,19,0.85)] text-[#8ea3b5] hover:text-[#38e1ff] hover:border-[#38e1ff]/60 hover:bg-[rgba(56,225,255,0.08)]"
          }`}
          title={proxyActive ? "Proxy Mode — active (click to exit)" : "Proxy Mode"}
          aria-label={proxyActive ? "Exit Proxy Mode" : "Open Proxy Mode"}
        >
          {/* Proxy / terminal-link glyph: window frame + prompt "_>" */}
          <svg
            className={`size-[18px] transition-transform group-hover:scale-110 ${proxyActive ? "text-[#05070c]" : "text-[#38e1ff]"}`}
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth="1.9"
            aria-hidden="true"
          >
            <rect x="2.5" y="4.5" width="19" height="15" rx="3" />
            <path strokeLinecap="round" strokeLinejoin="round" d="M7 9.5l3.2 2.8L7 15.1" />
            <path strokeLinecap="round" d="M12.8 15h4.4" />
          </svg>
          {messageCount > 0 && !proxyActive && (
            <span className="absolute -top-1 -right-1 flex size-3.5 items-center justify-center rounded-full bg-[#38e1ff] text-[8px] font-bold text-[#05070c] shadow-[0_0_6px_#38e1ff]">
              {messageCount > 9 ? "9+" : messageCount}
            </span>
          )}
        </button>

        {/* ADMIN icon — directly below PROXY. Opens the activity dashboard
            (user query / reply / thinking / tools / functions over api.log). */}
        <button
          type="button"
          onClick={onOpenAdmin}
          data-name="AdminIcon"
          className={`group relative flex size-9 items-center justify-center rounded-xl border backdrop-blur-md transition-all duration-200 cursor-pointer shadow-[0_4px_16px_rgba(0,0,0,0.4)] ${
            adminActive
              ? "border-[#c084fc]/70 bg-[rgba(192,132,252,0.16)] text-[#c084fc] shadow-[0_0_18px_rgba(192,132,252,0.45)]"
              : "border-[rgba(142,163,181,0.22)] bg-[rgba(9,12,19,0.85)] text-[#8ea3b5] hover:text-[#c084fc] hover:border-[#c084fc]/60 hover:bg-[rgba(192,132,252,0.08)]"
          }`}
          title={adminActive ? "Admin — open (click to close)" : "Admin — activity log"}
          aria-label={adminActive ? "Close Admin panel" : "Open Admin panel"}
        >
          {/* Shield-with-sliders glyph: operator / admin controls. */}
          <svg
            className="size-[18px] transition-transform group-hover:scale-110"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth="1.9"
            aria-hidden="true"
          >
            <path strokeLinecap="round" strokeLinejoin="round" d="M12 2.8l7.2 2.6v6.2c0 4.3-3 8.1-7.2 9.6-4.2-1.5-7.2-5.3-7.2-9.6V5.4L12 2.8z" />
            <path strokeLinecap="round" d="M9.4 11.6h5.2M9.4 14.4h5.2" />
            <circle cx="14.9" cy="11.6" r="1.15" fill="currentColor" stroke="none" />
            <circle cx="11.1" cy="14.4" r="1.15" fill="currentColor" stroke="none" />
          </svg>
        </button>
      </div>
    </header>
  );
});

function MicPermissionModal({
  open,
  onClose,
  onGrant,
  deniedInBrowser,
}: {
  open: boolean;
  onClose: () => void;
  onGrant: () => void;
  deniedInBrowser?: boolean;
}) {
  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-[100] flex items-center justify-center bg-black/80 backdrop-blur-md px-4 animate-in fade-in duration-200 select-none"
    >
      <div className="relative w-full max-w-[420px] rounded-2xl border border-[rgba(56,225,255,0.3)] bg-[#0d111a] p-6 shadow-[0_24px_60px_rgba(0,0,0,0.85),0_0_30px_rgba(56,225,255,0.2)] text-center animate-in zoom-in-95 duration-200">
        <div
          className={`mx-auto mb-4 flex size-14 items-center justify-center rounded-2xl ${
            deniedInBrowser
              ? "bg-[rgba(239,68,68,0.14)] text-[#ef4444] border border-[rgba(239,68,68,0.3)] shadow-[0_0_20px_rgba(239,68,68,0.35)]"
              : "bg-[rgba(56,225,255,0.14)] text-[#38e1ff] border border-[rgba(56,225,255,0.3)] shadow-[0_0_20px_rgba(56,225,255,0.35)]"
          }`}
        >
          {deniedInBrowser ? (
            <svg className="size-7" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
              <path strokeLinecap="round" strokeLinejoin="round" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
            </svg>
          ) : (
            <svg className="size-7" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
              <path strokeLinecap="round" strokeLinejoin="round" d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 01-3-3V5a3 3 0 116 0v6a3 3 0 01-3 3z" />
            </svg>
          )}
        </div>

        <h3 className="text-lg font-semibold text-[#f0f6fc] tracking-tight">
          {deniedInBrowser ? "Microphone Blocked in Browser" : "Allow Microphone Access"}
        </h3>
        <p className="mt-2 text-[13px] leading-relaxed text-[#8ea3b5]">
          {deniedInBrowser ? (
            <>
              Microphone access is currently blocked by your browser settings.
              Click the lock icon (🔒) or site settings icon in your browser's address bar,
              set Microphone to <span className="text-[#38e1ff] font-semibold">Allow</span>,
              then click below — <span className="text-[#f0f6fc]">no page reload required</span>.
            </>
          ) : (
            "To speak to SHADOW and see the voice orb react to your voice in real time, enable microphone access. No page reload required."
          )}
        </p>

        <div className="mt-6 flex flex-col gap-2">
          <button
            type="button"
            onClick={onGrant}
            className="w-full rounded-xl bg-[#38e1ff] py-2.5 text-sm font-semibold text-[#05070c] hover:bg-[#68e8ff] shadow-[0_0_16px_rgba(56,225,255,0.4)] transition-all cursor-pointer active:scale-95"
          >
            {deniedInBrowser ? "I Allowed It — Re-check Access" : "Allow Microphone"}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="w-full rounded-xl border border-[rgba(255,255,255,0.08)] bg-transparent py-2 text-xs font-medium text-[#8ea3b5] hover:text-[#f0f6fc] hover:bg-[rgba(255,255,255,0.05)] transition-all cursor-pointer"
          >
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}

function Container1() {
  return (
    <div
      className="absolute h-full left-0 top-0 w-full pointer-events-none"
      style={{
        backgroundImage:
          "linear-gradient(180deg, rgba(255, 255, 255, 0.02) 0.14741%, rgba(0, 0, 0, 0) 0.14741%), linear-gradient(89.99999999999999deg, rgba(255, 255, 255, 0.02) 0%, rgba(0, 0, 0, 0) 0%)",
      }}
      data-name="Container"
    />
  );
}

function Toast({ text }: { text: string }) {
  if (!text) return null;
  return (
    <div
      role="status"
      className="pointer-events-none fixed left-1/2 top-[24px] z-50 -translate-x-1/2 rounded-[12px] border border-[rgba(217,161,124,0.35)] bg-[rgba(9,12,19,0.94)] px-[16px] py-[10px] backdrop-blur-[16px] shadow-[0px_12px_36px_rgba(3,5,9,0.5)] animate-in fade-in slide-in-from-top-2 duration-200"
    >
      <p className="font-mono text-[13px] tracking-[-0.3px] text-[#e8f1f7]">
        {text}
      </p>
    </div>
  );
}

// Voice Orb container in VOX Mode:
// Decreased global container glow (filter: none) so background stays seamless,
// while individual elements inside VoiceOrb glow with vibrant electric life!
function Container5({
  amplitude,
  mode,
  isVoxMode,
}: {
  amplitude: number;
  mode: OrbMode;
  isVoxMode?: boolean;
}) {
  return (
    <div
      style={{
        filter: "none",
      }}
      className="orb-size content-stretch flex shrink-0 flex-col items-center justify-center relative cursor-default pointer-events-auto select-none"
      data-name="Container"
    >
      <div className="orb-size relative shrink-0" data-name="Canvas">
        <VoiceOrb amplitude={amplitude} mode={mode} isVoxMode={isVoxMode} />
      </div>
    </div>
  );
}

// Main dashboard body: Centered voice orb with individual element glow in VOX mode
const Container2 = memo(function Container2({
  amplitude,
  mode,
  isVoxMode,
}: {
  amplitude: number;
  mode: OrbMode;
  isVoxMode: boolean;
}) {
  return (
    <div
      className="relative flex min-h-0 w-full flex-1 overflow-hidden px-[clamp(1rem,3vw,2rem)] items-center justify-center pointer-events-none"
      data-name="Container"
    >
      <div className="flex items-center justify-center relative z-10 pointer-events-auto">
        <Container5
          amplitude={amplitude}
          mode={mode}
          isVoxMode={isVoxMode}
        />
      </div>
    </div>
  );
});

// Clean Dashboard input container
const Dashboard1 = memo(function Dashboard1({
  value,
  onChange,
  onKeyDown,
  onSend,
  listening,
  onToggleMic,
  inputRef,
  micShake,
  isVoxMode,
  attachedFiles,
  onRemoveFile,
  onAddFiles,
  onPreviewImage,
  isWindowDragging,
  selectedMicDeviceId,
  onSelectMicDevice,
  waitingKeysCount,
  onOpenPowerUp,
  activeNexusProvider,
  activeNexusModel,
  thinkingEffort,
  onSelectNexusModel,
  onChangeThinkingEffort,
  onOpenVoiceChooser,
  phase,
}: {
  value: string;
  onChange: (value: string) => void;
  onKeyDown: (event: React.KeyboardEvent<HTMLTextAreaElement>) => void;
  onSend: () => void;
  listening: boolean;
  onToggleMic: () => void;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  micShake: boolean;
  isVoxMode: boolean;
  attachedFiles: AttachedFile[];
  onRemoveFile: (id: string) => void;
  onAddFiles: (files: FileList | File[]) => void;
  onPreviewImage: (file: AttachedFile) => void;
  isWindowDragging: boolean;
  selectedMicDeviceId?: string;
  onSelectMicDevice?: (deviceId: string, label: string) => void;
  waitingKeysCount?: number;
  onOpenPowerUp?: () => void;
  activeNexusProvider?: string;
  activeNexusModel?: string;
  thinkingEffort?: ThinkingEffort;
  onSelectNexusModel?: (provider: string, model: string) => void;
  onChangeThinkingEffort?: (effort: ThinkingEffort) => void;
  onOpenVoiceChooser?: () => void;
  /** Working phase for the strip above the composer (all modes). */
  phase?: PhaseState | null;
}) {
  const [isHovered, setIsHovered] = useState(false);
  const [isFocused, setIsFocused] = useState(false);

  const isRevealed =
    !isVoxMode ||
    isHovered ||
    isFocused ||
    isWindowDragging ||
    Boolean(value.trim()) ||
    attachedFiles.length > 0;

  return (
    <div
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
      onFocusCapture={() => setIsFocused(true)}
      onBlurCapture={() => setIsFocused(false)}
      className="content-stretch flex flex-col gap-[12px] items-center justify-end pb-[24px] pt-[8px] px-[clamp(1rem,4vw,3rem)] relative shrink-0 w-full z-20 pointer-events-none transition-all duration-300"
      data-name="Dashboard"
    >
      <div
        className={`w-full max-w-[min(640px,calc(100vw-230px))] max-sm:max-w-[calc(100vw-65px)] pointer-events-auto transition-all duration-300 relative ${
          isRevealed ? "opacity-100 translate-y-0" : "opacity-30 translate-y-1 hover:opacity-100"
        }`}
      >
        {/* Window Drag Hint Pill in VOX Mode */}
        {isWindowDragging && (
          <div className="flex items-center justify-center gap-2 mb-2 animate-in fade-in slide-in-from-bottom-2 duration-200">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[#38e1ff]/40 bg-[rgba(56,225,255,0.12)] px-3 py-1 text-[11.5px] font-medium text-[#38e1ff] shadow-[0_0_12px_rgba(56,225,255,0.3)]">
              <span className="size-2 rounded-full bg-[#38e1ff] animate-ping" />
              Drop file anywhere to attach
            </span>
          </div>
        )}

        {/* Model & effort (left) · working phase (centre) · Voice Catalog
            (right): one row, the same in VOX and PROXY, so READY sits on
            the pill line instead of floating between it and the box. */}
        <div className="flex items-center gap-2 sm:gap-3 mb-2 px-1 min-w-0">
          {onSelectNexusModel && onChangeThinkingEffort && activeNexusProvider && thinkingEffort ? (
            <div className="shrink-0">
              <ModelThinkingPopover
                currentProvider={activeNexusProvider}
                currentModel={activeNexusModel || ""}
                thinkingEffort={thinkingEffort}
                onSelectModel={onSelectNexusModel}
                onChangeThinkingEffort={onChangeThinkingEffort}
              />
            </div>
          ) : (
            <div />
          )}
          <PhaseStrip phase={phase} className="flex-1 basis-0" />
          {onOpenVoiceChooser ? (
            <button
              type="button"
              onClick={onOpenVoiceChooser}
              className="shrink-0 flex items-center gap-1.5 rounded-full border border-[rgba(255,255,255,0.12)] bg-[#0a121e]/85 hover:bg-[#101c2e] hover:border-[#38e1ff] px-2.5 py-1 text-xs font-mono text-[#cbd5e1] transition-all cursor-pointer shadow-[0_2px_8px_rgba(0,0,0,0.4)]"
              title="Choose TTS voice"
            >
              <span>🗣 Voice Catalog</span>
            </button>
          ) : (
            <div />
          )}
        </div>

        <div className="relative w-full">
          <Composer
            value={value}
            onChange={onChange}
            onKeyDown={onKeyDown}
            listening={listening}
            onToggleMic={onToggleMic}
            onSend={onSend}
            inputRef={inputRef}
            micShake={micShake}
            attachedFiles={attachedFiles}
            onRemoveFile={onRemoveFile}
            onAddFiles={onAddFiles}
            onPreviewImage={onPreviewImage}
            isWindowDragging={isWindowDragging}
            selectedMicDeviceId={selectedMicDeviceId}
            onSelectMicDevice={onSelectMicDevice}
            // VOX input uses the same ONE PIECE face as the proxy input
            // box — type only, no all-caps, so typing stays natural.
            pirateFont
            phase={null}
          />
        </div>
      </div>

      {/* Power Up Button placed at the exact same height as the input box in VOX Mode */}
      {onOpenPowerUp && (
        <div
          className={`fixed right-3 sm:right-6 bottom-[24px] h-[52px] z-30 pointer-events-auto transition-all duration-300 flex items-center ${
            isRevealed ? "opacity-100 translate-y-0" : "opacity-30 translate-y-1 hover:opacity-100"
          }`}
        >
          <PowerUpButton
            waitingCount={waitingKeysCount || 0}
            onClick={onOpenPowerUp}
            className="shrink-0"
          />
        </div>
      )}
    </div>
  );
});

const INITIAL_SESSIONS: ChatSession[] = [];

function convertTo16kPcm(inputData: Float32Array, inputSampleRate: number): Int16Array {
  if (inputSampleRate === 16000) {
    const pcm = new Int16Array(inputData.length);
    for (let i = 0; i < inputData.length; i++) {
      const s = Math.max(-1, Math.min(1, inputData[i]));
      pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return pcm;
  }
  const ratio = inputSampleRate / 16000;
  const newLength = Math.round(inputData.length / ratio);
  const pcm = new Int16Array(newLength);
  for (let i = 0; i < newLength; i++) {
    const origIndex = Math.min(Math.round(i * ratio), inputData.length - 1);
    const s = Math.max(-1, Math.min(1, inputData[origIndex]));
    pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return pcm;
}

async function acquireMicrophoneStream(preferredDeviceId?: string): Promise<MediaStream> {
  if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
    throw new Error("Microphone API is not supported in this browser.");
  }
  // §3.1: every getUserMedia outcome is reported to the backend AUDIO
  // trace (gum_ok / gum_fail) with the REAL data the browser can see —
  // device label, track settings, output sinks — so a Bluetooth profile
  // flip is visible in the admin log instead of invisible.
  let stream: MediaStream;
  if (preferredDeviceId && preferredDeviceId !== "default" && preferredDeviceId !== "internal-mic") {
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { ...BT_SAFE_AUDIO, deviceId: { ideal: preferredDeviceId } },
      });
    } catch {
      stream = await navigator.mediaDevices.getUserMedia({ audio: BT_SAFE_AUDIO });
    }
  } else {
    stream = await navigator.mediaDevices.getUserMedia({ audio: BT_SAFE_AUDIO });
  }
  const info = await describeCapture(stream);
  reportAudioEvent("gum_ok", { dir: "in", ...info });
  return stream;
}

// View-level error boundary: if a mode's view fails to render, the user
// gets a visible recovery message (and the error is logged) instead of a
// silently blank screen.
class ViewErrorBoundary extends Component<
  { children: ReactNode },
  { error: Error | null }
> {
  state = { error: null as Error | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    if (import.meta.env.DEV) console.error("[SHADOW] view render error (recovery screen shown):", error, info?.componentStack);
    // Report to the backend so the crash is visible in server logs / the live
    // monitor — the browser console is not reachable by the operator here.
    try {
      void fetch("/api/ui/render-error", {
        method: "POST",
        keepalive: true,
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({
          view: window.location.hash || window.location.pathname || "unknown",
          message: String(error?.message || error || "unknown error"),
          stack: String(error?.stack || "").slice(0, 1200),
          component_stack: String(info?.componentStack || "").slice(0, 800),
          url: window.location.href.slice(0, 400),
        }),
      }).catch(() => {});
    } catch {
      /* best effort */
    }
  }

  render() {
    if (this.state.error) {
      return (
        <div
          data-name="ViewErrorRecovery"
          className="flex h-[100dvh] w-screen flex-col items-center justify-center gap-4 bg-[#05070c] px-8 text-center"
        >
          <div className="font-mono text-sm uppercase tracking-[0.2em] text-[#ff8f8f]">
            View render error
          </div>
          <p className="max-w-xl font-mono text-[12.5px] leading-relaxed text-[#8ea3b5]">
            A screen failed to render. The error was reported to the backend for diagnosis.
            Reloading restores the dashboard.
          </p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="mt-2 cursor-pointer rounded-lg border border-[#38e1ff]/50 px-6 py-2.5 font-mono text-[12px] font-semibold uppercase tracking-wider text-[#38e1ff] hover:bg-[#38e1ff]/10"
          >
            Reload Shadow
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

export default function App() {
  // The signed-in account (routes guarantee a session here). Shadow
  // addresses the user by `username` (profile, else DEFAULT_USERNAME).
  const auth = useAuth();
  const { username, signOut } = auth;
  const menuUser = useMemo<MenuUser>(() => {
    const meta = (auth.user?.user_metadata ?? {}) as Record<string, unknown>;
    const avatar = auth.profile?.avatar_url || (typeof meta.avatar_url === "string" ? meta.avatar_url : "");
    return {
      username,
      fullName: auth.profile?.full_name || String(meta.full_name || meta.name || ""),
      email: auth.user?.email || "",
      avatarUrl: avatar.startsWith("https://") ? avatar : "",
      local: auth.mode === "local",
    };
  }, [auth.user, auth.profile, auth.mode, username]);
  const [learningSimOpen, setLearningSimOpen] = useState(false);
  const [amplitude, setAmplitude] = useState(0);
  const [mode, setMode] = useState<OrbMode>("idle");
  const matrix = useVoiceMatrix({ onMode: setMode, onAmplitude: setAmplitude });
  // Thinking effort survives refresh (the user's choice is remembered across
  // reloads and applies to every provider, matching the model persistence).
  // Default LOW: reasoning tokens are billed as output on every turn, and
  // MEDIUM burned thousands of tokens on simple questions; users who want
  // deeper reasoning still raise it in the popover.
  const [thinkingEffort, setThinkingEffortState] = useState<ThinkingEffort>(() => {
    try {
      const saved = localStorage.getItem("shadow_thinking_effort_v1");
      if (saved === "off" || saved === "low" || saved === "medium" || saved === "high") return saved;
    } catch {
      /* storage unavailable */
    }
    return "low";
  });
  const setThinkingEffort = useCallback((effort: ThinkingEffort) => {
    setThinkingEffortState(effort);
    try {
      localStorage.setItem("shadow_thinking_effort_v1", effort);
    } catch {
      /* storage unavailable */
    }
  }, []);
  // Nexus selection survives refresh: restore from localStorage instantly,
  // then reconcile against the backend (config.json is the source of truth).
  const [activeNexusProvider, setActiveNexusProvider] = useState<string>(() => {
    try {
      const saved = localStorage.getItem("shadow_nexus_selection_v1");
      if (saved) {
        const parsed = JSON.parse(saved) as { provider?: string; model?: string };
        if (parsed.provider) return parsed.provider;
      }
    } catch {
      /* corrupted storage — fall through */
    }
    return "ollama";
  });
  const [activeNexusModel, setActiveNexusModel] = useState<string>(() => {
    try {
      const saved = localStorage.getItem("shadow_nexus_selection_v1");
      if (saved) {
        const parsed = JSON.parse(saved) as { provider?: string; model?: string };
        if (parsed.model) return parsed.model;
      }
    } catch {
      /* corrupted storage — fall through */
    }
    return "llama3.2:latest";
  });
  useEffect(() => {
    try {
      localStorage.setItem(
        "shadow_nexus_selection_v1",
        JSON.stringify({ provider: activeNexusProvider, model: activeNexusModel })
      );
    } catch {
      /* storage unavailable */
    }
  }, [activeNexusProvider, activeNexusModel]);
  // Reconcile the model chip against the backend (config.json is the source
  // of truth). Used on mount AND whenever PowerUp saves settings, so a model
  // chosen in PowerUp immediately shows up in the composer's model picker.
  const refreshNexusSelection = useCallback(() => {
    api
      .getNexusStatus()
      .then((st) => {
        if (st?.active_provider) {
          setActiveNexusProvider(st.active_provider);
          if (st.current_model) setActiveNexusModel(st.current_model);
        }
      })
      .catch(() => {});
  }, []);
  useEffect(() => {
    refreshNexusSelection();
  }, [refreshNexusSelection]);
  const [isVoiceChooserOpen, setIsVoiceChooserOpen] = useState(false);

  // ---- PROXY MODE (formerly "Message Mode") / VOX MODE (formerly "Focus") --
  // Declared BEFORE useNexusVoice so the auto-TTS lock can see the mode.
  // isConversationOpen === true  →  PROXY Mode (text + documents, audio on
  // demand).  false  →  VOX Mode (Voice-Operated Transmission, auto TTS).
  const [isConversationOpen, setIsConversationOpen] = useState(false);
  // The random transition phrase shown on the holographic boot screen while
  // it plays (null = not playing) — one per mode.
  const [proxyBoot, setProxyBoot] = useState<string | null>(null);
  const [voxBoot, setVoxBoot] = useState<string | null>(null);
  // "Compiling audio" status for the on-demand Listen flow (TTS delay
  // protocol): { turnId, phrase } while the audio file is being generated.
  const [ttsCompile, setTtsCompile] = useState<{
    turnId: number;
    phrase: string;
    since: number;
  } | null>(null);
  const lastModePhraseIdx = useRef(-1);
  const lastTtsPhraseIdx = useRef(-1);
  const lastVoxPhraseIdx = useRef(-1);

  // ---- Working-phase strip state -----------------------------------------
  // The "what is Shadow doing right now" line above the input box, in every
  // mode. `toolPhase` is set when a Nexus tool event arrives mid-turn
  // (searching / working) and cleared at the start of the next send; the
  // rest of the phase is derived from live signals at render time.
  const [toolPhase, setToolPhase] = useState<PhaseState | null>(null);
  const [turnError, setTurnError] = useState<string | null>(null);

  // Alt+Win hands-free (jarvis port): continuous listening + spoken replies
  // in every mode while on.
  const [handsFree, , handsFreeHotkey] = useHandsFree();
  const nexusVoice = useNexusVoice({
    provider: matrix.selectedId || "edge-tts",
    voiceId: matrix.voiceId || undefined,
    model: activeNexusModel,
    thinkingEffort: thinkingEffort,
    // Sent with every chat request so the backend logs the REAL mode
    // (round 4 F1) — the persisted-view derivation stays as fallback.
    mode: isConversationOpen ? "proxy" : "vox",
    userName: username,
    // PROXY MODE LOCK — inside proxy mode, incoming text is never
    // auto-synthesized or auto-played; TTS is exclusively on-demand (the
    // per-message Listen button).
    autoTts: !isConversationOpen || handsFree,
    onMode: setMode,
    onAmplitude: setAmplitude,
  });
  const [value, setValue] = useState("");
  const [attachedFiles, setAttachedFiles] = useState<AttachedFile[]>([]);
  const [isWindowDragging, setIsWindowDragging] = useState(false);
  const windowDragCounter = useRef(0);
  const [previewModalFile, setPreviewModalFile] = useState<AttachedFile | null>(null);

  const [listening, setListening] = useState(false);
  // ---- Live transcript state ---------------------------------------------
  // COMMITTED text is final: once a sentence is finalized (by the browser
  // recognizer or by the backend STT) it is NEVER removed again. The old
  // behaviour replaced the whole box with the latest sentence, so saying
  // "you're on the old bundle", pausing, then "don't you want to become new"
  // erased the first sentence. Interim (in-progress) text lives alongside
  // the committed text and is freely replaced while the user is talking.
  const committedRef = useRef<string>("");
  const interimRef = useRef<string>("");
  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const speechRecRef = useRef<any>(null);
  const rafRef = useRef<number>(0);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const nextMsgId = useRef(10);

  const wsRef = useRef<WebSocket | null>(null);
  const pcRef = useRef<RTCPeerConnection | null>(null);
  const dcRef = useRef<RTCDataChannel | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);

  // Microphone lifecycle is deliberately plain: live from the moment the
  // user clicks the mic until they click stop. Nothing closes the stream
  // behind their back.
  const wantsMicRef = useRef(false);
  // True while startListening() is awaiting getUserMedia — a second start in
  // that window would open a second stream/WebSocket and fight the first.
  const micStartingRef = useRef(false);
  const ttsSpeakingRef = useRef(false);
  // True while SHADOW is speaking. The capture stream stays OPEN, but audio
  // is not forwarded and transcripts are dropped, so a reply can never be
  // transcribed back as the user's next instruction.
  const speakingGateRef = useRef(false);
  const bargeMsRef = useRef(0);
  // Bumped on every mic start. Handlers capture the value they were created
  // with, so any event that arrives after the take it belongs to has ended
  // is dropped instead of being written into the input box. Without this, a
  // late speech result resurrected text the user had already deleted, and
  // the next take started by appending to that ghost text.
  const sttSessionRef = useRef(0);

  const [micShake, setMicShake] = useState(false);
  const [selectedMicDeviceId, setSelectedMicDeviceId] = useState<string>(() => {
    const saved = localStorage.getItem("shadow_mic_device_id");
    return saved && saved !== "default" ? saved : "";
  });
  const [showMicPermissionModal, setShowMicPermissionModal] = useState(false);
  const [micDeniedInBrowser, setMicDeniedInBrowser] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [powerUpOpen, setPowerUpOpen] = useState(false);
  // ADMIN panel — the operator dashboard over the detailed api.log.
  // Independent of vox/proxy so it opens over either mode.
  const [adminOpen, setAdminOpen] = useState(false);
  const [waitingKeysCount, setWaitingKeysCount] = useState(4);
  const [toast, setToast] = useState("");
  const toastTimer = useRef<number>(0);

  const refreshWaitingKeys = useCallback(async () => {
    try {
      const data = await api.getCredentials();
      setWaitingKeysCount(data.waiting_count);
    } catch {}
  }, []);

  useEffect(() => {
    refreshWaitingKeys();
  }, [refreshWaitingKeys]);

  // Real-time listener for browser permission changes
  useEffect(() => {
    if (typeof navigator !== "undefined" && navigator.permissions?.query) {
      navigator.permissions.query({ name: "microphone" as PermissionName }).then((status) => {
        const handleStatus = () => {
          if (status.state === "granted") {
            setMicDeniedInBrowser(false);
            setShowMicPermissionModal(false);
            try {
              localStorage.setItem("shadow_mic_permission_granted", "true");
            } catch {}
          } else if (status.state === "denied") {
            setMicDeniedInBrowser(true);
            try {
              localStorage.removeItem("shadow_mic_permission_granted");
            } catch {}
          }
        };
        handleStatus();
        status.onchange = handleStatus;
      }).catch(() => {});
    }
  }, []);

  // Model Download Confirmation Dialog (Yes/No prompt before downloading large models)
  const [downloadModal, setDownloadModal] = useState<{
    open: boolean;
    provider: string;
    modelName: string;
    sizeEstimate?: string;
  }>({ open: false, provider: "", modelName: "" });
  const [downloading, setDownloading] = useState(false);

  useEffect(() => {
    if (matrix.error && (matrix.error.toLowerCase().includes("not found") || matrix.error.toLowerCase().includes("not downloaded"))) {
      const prov = matrix.selectedId || "piper";
      setDownloadModal({
        open: true,
        provider: prov,
        modelName: prov === "piper" ? "en_US-lessac-medium" : "tiny.en",
        sizeEstimate: prov === "piper" ? "~63 MB" : "~75 MB",
      });
      matrix.clearMessages();
    }
  }, [matrix.error, matrix.selectedId]);

  const handleModelDownloadConfirm = async () => {
    setDownloading(true);
    try {
      await api.downloadModel(downloadModal.provider, downloadModal.modelName);
      await matrix.reload();
      showToast(`${downloadModal.modelName} downloaded successfully!`);
      setDownloadModal({ open: false, provider: "", modelName: "" });
    } catch (err) {
      showToast(friendlyMessage(err, "tts"));
    } finally {
      setDownloading(false);
    }
  };

  // VOX Mode state (default dashboard starts in VOX mode)
  const [isVoxMode, setIsVoxMode] = useState(true);

  // Real workable conversation sessions
  const [sessions, setSessions] = useState<ChatSession[]>(() => {
    try {
      const saved = localStorage.getItem("shadow_sessions_v2");
      if (saved) {
        const parsed = JSON.parse(saved);
        if (Array.isArray(parsed) && parsed.length > 0) return parsed;
      }
    } catch {}
    return INITIAL_SESSIONS;
  });

  const [activeSessionId, setActiveSessionId] = useState<string>(() => {
    return sessions[0]?.id || "session-init";
  });

  useEffect(() => {
    try {
      localStorage.setItem("shadow_sessions_v2", JSON.stringify(sessions));
    } catch {}
  }, [sessions]);

  // Restore the persisted dashboard view + chat session from the backend
  // (config.json via /api/ui/state). A page refresh used to ALWAYS drop the
  // user back into VOX mode — now they land in the same view (Proxy mode
  // or VOX mode) on the same conversation they were working in.
  //
  // VOX BOOT TRIGGER RULES: this restore path must NEVER play a boot
  // sequence (a refresh is not a mode shift). The VOX boot is instead
  // enforced by: (1) explicit Proxy→VOX mode shift, (2) a cold system
  // restart (fresh tab/session landing in VOX), (3) a backend reconnect.
  useEffect(() => {
    let cancelled = false;
    // COLD SYSTEM RESTART detection: sessionStorage survives a page refresh
    // in the same tab but is wiped when the tab/browser restarts. A refresh
    // must NEVER play a boot sequence; a cold restart landing in VOX Mode
    // must.
    // The token is CONSUMED only when the decision actually fires (not on
    // effect entry) — React StrictMode runs effects twice in dev, and a
    // token set on entry would be consumed by the cancelled first run.
    const wasColdStart = !sessionStorage.getItem("shadow_vox_cold_boot_done");
    api
      .getUIState()
      .then((st) => {
        if (cancelled || !st) return;
        sessionStorage.setItem("shadow_vox_cold_boot_done", "1"); // consume
        if (st.view === "conversation") {
          setIsConversationOpen(true);
        } else if (wasColdStart) {
          // Cold restart into VOX Mode → play the VOX boot sequence.
          setVoxBoot(pickPhrase(VOX_MODE_SHIFT_PHRASES, lastVoxPhraseIdx));
        }
        if (
          st.active_session_id &&
          sessions.some((s) => s.id === st.active_session_id)
        ) {
          setActiveSessionId(st.active_session_id);
        }
      })
      .catch(() => {
        // Backend unreachable at startup: the app defaults to VOX Mode, so a
        // cold start still plays the VOX boot (the reconnect monitor only
        // fires on an offline→online flip, so no double boot).
        if (cancelled) return;
        sessionStorage.setItem("shadow_vox_cold_boot_done", "1"); // consume
        if (wasColdStart) {
          setVoxBoot(pickPhrase(VOX_MODE_SHIFT_PHRASES, lastVoxPhraseIdx));
        }
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Debounced save of the current view + active session to the backend.
  const uiSaveTimer = useRef<number | null>(null);
  useEffect(() => {
    if (uiSaveTimer.current) window.clearTimeout(uiSaveTimer.current);
    uiSaveTimer.current = window.setTimeout(() => {
      api
        .saveUIState({
          view: isConversationOpen ? "conversation" : "vox",
          active_session_id: activeSessionId,
        })
        .catch(() => {});
    }, 400);
    return () => {
      if (uiSaveTimer.current) window.clearTimeout(uiSaveTimer.current);
    };
  }, [isConversationOpen, activeSessionId]);

  // Flush the view state IMMEDIATELY when the page goes away (reload / tab
  // close). The debounced save above can still be pending 400ms after a
  // mode flip — a reload inside that window would otherwise restore the
  // STALE view (e.g. re-enter Proxy right after a PROXY → VOX boot).
  // sendBeacon on pagehide is the reliable way to persist across a reload.
  // Deleted/previous conversation memory must not leak across sessions:
  // when the active session changes, the mic transcript state is dropped.
  // (The typed composer draft survives a switch deliberately — it is fresh
  // user content, not old conversation memory; it IS cleared on delete/new.)
  useEffect(() => {
    committedRef.current = "";
    interimRef.current = "";
    setSttTranscript("");
  }, [activeSessionId]);

  const uiStateRef = useRef({ view: "vox" as "vox" | "conversation", activeSessionId });
  uiStateRef.current = {
    view: isConversationOpen ? "conversation" : "vox",
    activeSessionId,
  };
  useEffect(() => {
    const flush = () => {
      try {
        const payload = JSON.stringify(uiStateRef.current);
        // keepalive fetch survives page unload like sendBeacon but CAN carry
        // the auth header (sendBeacon cannot — it 401s in network mode).
        void fetch("/api/ui/state", {
          method: "POST",
          keepalive: true,
          headers: { "Content-Type": "application/json", ...authHeaders() },
          body: payload,
        }).catch(() => {});
      } catch {
        /* best effort */
      }
    };
    window.addEventListener("pagehide", flush);
    window.addEventListener("beforeunload", flush);
    return () => {
      window.removeEventListener("pagehide", flush);
      window.removeEventListener("beforeunload", flush);
    };
  }, []);

  // ---- BACKEND RECONNECT MONITOR (VOX boot trigger #3) ---------------------
  // Polls the lightweight health endpoint. A full backend server
  // reconnection (offline → online flip) while in VOX Mode re-plays the VOX
  // boot sequence. The very first successful contact is an initial
  // connection, NOT a reconnect, so it never triggers.
  const modeRef = useRef({ isProxy: false, booting: false });
  modeRef.current = {
    isProxy: isConversationOpen,
    booting: proxyBoot !== null || voxBoot !== null,
  };
  useEffect(() => {
    let cancelled = false;
    const conn = { online: false, everOnline: false };
    const check = async () => {
      let ok = false;
      try {
        const res = await fetch("/api/health", { signal: AbortSignal.timeout(3000) });
        ok = res.ok;
      } catch {
        ok = false;
      }
      if (cancelled) return;
      if (ok) {
        if (!conn.everOnline) {
          conn.everOnline = true; // initial connection — not a reconnect
        } else if (!conn.online) {
          // Complete backend server reconnection event.
          if (!modeRef.current.isProxy && !modeRef.current.booting) {
            setVoxBoot(pickPhrase(VOX_MODE_SHIFT_PHRASES, lastVoxPhraseIdx));
          }
        }
        conn.online = true;
      } else {
        conn.online = false;
      }
    };
    const id = window.setInterval(check, 5000);
    check();
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const showToast = useCallback((text: string) => {
    setToast(text);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(""), 3800);
  }, []);

  // Mode toggle via the top-right Proxy icon. BOTH directions play a
  // holographic diagnostic sequence (random, non-repeating transition
  // phrase) before the interface swaps:
  //   VOX → PROXY : ProxyBootScreen   PROXY → VOX : VoxBootScreen
  const handleModeToggle = useCallback(() => {
    if (proxyBoot || voxBoot) return; // a diagnostic sequence is already playing
    if (isConversationOpen) {
      // PROXY → VOX (Voice-Operated Transmission)
      setVoxBoot(pickPhrase(VOX_MODE_SHIFT_PHRASES, lastVoxPhraseIdx));
    } else {
      // VOX → PROXY
      setProxyBoot(pickPhrase(PROXY_MODE_SHIFT_PHRASES, lastModePhraseIdx));
    }
  }, [isConversationOpen, proxyBoot, voxBoot]);

  // PROXY TTS DELAY PROTOCOL cleanup: the "compiling audio" status stays up
  // for a MINIMUM of 1s (warm local TTS can finish in ~150ms — too fast for a
  // human to read, and the protocol exists precisely so the user sees the
  // status). Audio itself starts the instant the file is ready; only the
  // status label lingers. Cleared once playback has started AND the minimum
  // display has elapsed, or after a 20s stall/timeout.
  const proxySpeaking = matrix.speechStream.isSpeaking || nexusVoice.isSpeaking;

  // ---- Working phase, shown just above the input box in EVERY mode -------
  // Coarse by design: it flips the instant the user acts (mic on → Listening,
  // speech settling → Transcribing, request in flight → Thinking, a tool
  // lands → Searching/Working, audio → Speaking). Perceived zero latency
  // comes from seeing the step, not from the step being faster.
  const anyTranscribing = attachedFiles.some((f) => f.isTranscribing);
  const phase: PhaseState = useMemo(() => resolvePhase({
    listening,
    transcribing: anyTranscribing,
    generating: nexusVoice.isGenerating,
    tool: toolPhase,
    speaking: proxySpeaking,
    compilePhrase: ttsCompile?.phrase,
    error: turnError,
  }), [
    listening,
    anyTranscribing,
    nexusVoice.isGenerating,
    toolPhase,
    proxySpeaking,
    ttsCompile,
    turnError,
  ]);

  const TTS_COMPILE_MIN_MS = 1000;
  const TTS_COMPILE_STALL_MS = 20000;
  useEffect(() => {
    if (!ttsCompile) return;
    const tick = () => {
      const age = Date.now() - ttsCompile.since;
      if ((proxySpeaking && age >= TTS_COMPILE_MIN_MS) || age >= TTS_COMPILE_STALL_MS) {
        setTtsCompile(null);
      }
    };
    tick();
    const id = window.setInterval(tick, 100);
    return () => window.clearInterval(id);
  }, [proxySpeaking, ttsCompile]);

  const triggerMicShake = useCallback(() => {
    setMicShake(true);
    window.setTimeout(() => setMicShake(false), 500);
  }, []);

  // Audio transcriptions in flight, keyed by attachment id. A SEND waits for
  // these to finish, then sends the message WITH the transcript — the user's
  // "send before transcription completes" used to ship an empty stub.
  const transcriptsRef = useRef<Map<string, Promise<string>>>(new Map());

  const handleAddFiles = useCallback((fileList: FileList | File[]) => {
    const newItems: AttachedFile[] = Array.from(fileList).map((f) =>
      createAttachedFile(
        f,
        (id, updates) => {
          setAttachedFiles((prev) =>
            prev.map((item) => (item.id === id ? { ...item, ...updates } : item)),
          );
        },
        (id, promise) => {
          transcriptsRef.current.set(id, promise);
          promise.finally(() => transcriptsRef.current.delete(id)).catch(() => {});
        },
      ),
    );
    setAttachedFiles((prev) => [...prev, ...newItems]);
    for (const f of newItems) {
      // Metadata only: category + size bucket, never the file name.
      uiLog("attach_file", { category: attachmentCategory(f.name, f.type), size_bucket: sizeBucket(f.size) }, "vox");
    }
    const names = newItems.map((f) => f.name).join(", ");
    showToast(`Attached ${newItems.length} file(s): ${names.length > 32 ? names.slice(0, 32) + "..." : names}`);
    setTimeout(() => inputRef.current?.focus(), 50);
  }, [showToast]);

  const handleRemoveFile = useCallback(
    (id: string) => {
      const removed = attachedFiles.find((f) => f.id === id);
      if (removed) {
        uiLog(
          "detach_file",
          { category: attachmentCategory(removed.name, removed.type), was_transcribing: !!removed.isTranscribing },
          "vox",
        );
      }
      setAttachedFiles((prev) => prev.filter((f) => f.id !== id));
    },
    [attachedFiles],
  );

  // Window-level drag & drop detection for VOX Mode (works ANYWHERE on screen)
  useEffect(() => {
    const handleWindowDragEnter = (e: DragEvent) => {
      e.preventDefault();
      windowDragCounter.current++;
      if (e.dataTransfer?.types?.includes("Files")) {
        setIsWindowDragging(true);
      }
    };

    const handleWindowDragLeave = (e: DragEvent) => {
      e.preventDefault();
      windowDragCounter.current--;
      if (windowDragCounter.current <= 0) {
        windowDragCounter.current = 0;
        setIsWindowDragging(false);
      }
    };

    const handleWindowDragOver = (e: DragEvent) => {
      e.preventDefault();
      if (e.dataTransfer) {
        e.dataTransfer.dropEffect = "copy";
      }
    };

    const handleWindowDrop = (e: DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      windowDragCounter.current = 0;
      setIsWindowDragging(false);
      if (e.dataTransfer?.files && e.dataTransfer.files.length > 0) {
        handleAddFiles(e.dataTransfer.files);
      }
    };

    window.addEventListener("dragenter", handleWindowDragEnter);
    window.addEventListener("dragleave", handleWindowDragLeave);
    window.addEventListener("dragover", handleWindowDragOver);
    window.addEventListener("drop", handleWindowDrop);

    return () => {
      window.removeEventListener("dragenter", handleWindowDragEnter);
      window.removeEventListener("dragleave", handleWindowDragLeave);
      window.removeEventListener("dragover", handleWindowDragOver);
      window.removeEventListener("drop", handleWindowDrop);
    };
  }, [handleAddFiles]);

  const activeSession = sessions.find((s) => s.id === activeSessionId) ?? sessions[0];
  const totalMessages = activeSession?.messages.length ?? 0;

  const pushMessage = useCallback(
    (role: "root" | "ai", text: string, attachments?: AttachedFile[]): number => {
      const timestamp = getFormattedTime();
      const msgId = nextMsgId.current++;
      const newMsg: Message = {
        id: msgId,
        role,
        text,
        timestamp,
        align: "left",
        attachments,
      };

      setSessions((prev) => {
        let found = false;
        const next = prev.map((s) => {
          if (s.id === activeSessionId) {
            found = true;
            const updatedMessages = [...s.messages, newMsg];
            let title = s.title;
            if (role === "root" && (s.title === "New Conversation" || s.title === "Voice Matrix Session" || !s.title)) {
              title = text.length > 36 ? `${text.slice(0, 36).trim()}...` : text;
            }
            return {
              ...s,
              title,
              date: "Just now",
              updatedAt: Date.now(),
              messages: updatedMessages,
            };
          }
          return s;
        });

        if (!found) {
          const newSession: ChatSession = {
            id: activeSessionId,
            title: text.length > 36 ? `${text.slice(0, 36).trim()}...` : text,
            date: "Just now",
            updatedAt: Date.now(),
            messages: [newMsg],
          };
          return [newSession, ...next];
        }
        return next;
      });

      return msgId;
    },
    [activeSessionId],
  );

  // Unprompted screen remarks (ScreenShareButton): shown as an assistant
  // message and spoken through the normal TTS queue — never sent as user text.
  useBusRemark((text) => {
    if (!text) return;
    pushMessage("ai", text);
    nexusVoice.speakQueued(text);
    emitActivity({ kind: "screen", label: "glanced at screen" });
  });
  useEffect(() => {
    setShadowBusy(nexusVoice.isGenerating || nexusVoice.isSpeaking);
  }, [nexusVoice.isGenerating, nexusVoice.isSpeaking]);

  const updateAiMessage = useCallback(
    (
      msgId: number,
      text: string | undefined,
      audioUrl?: string,
      audioUrls?: string[],
      thinking?: string,
      thinkingMs?: number,
    ) => {
      setSessions((prev) =>
        prev.map((s) => {
          if (s.id === activeSessionId) {
            return {
              ...s,
              messages: s.messages.map((m) =>
                m.id === msgId
                  ? {
                      ...m,
                      ...(text !== undefined ? { text } : {}),
                      ...(audioUrl ? { audioUrl } : {}),
                      ...(audioUrls ? { audioUrls } : {}),
                      ...(thinking !== undefined ? { thinking } : {}),
                      ...(thinkingMs !== undefined ? { thinkingMs } : {}),
                    }
                  : m,
              ),
            };
          }
          return s;
        }),
      );
    },
    [activeSessionId],
  );

  const handleNewSession = useCallback(() => {
    const newId = `session-${Date.now()}`;
    setActiveSessionId(newId);
    // A fresh conversation starts with EMPTY memory: drop the previous
    // conversation's mic transcript state so it can never be seeded into
    // the next take and billed as context of a conversation that is gone.
    committedRef.current = "";
    interimRef.current = "";
    setSttTranscript("");
    setValue("");
  }, []);

  const handleDeleteSession = useCallback((id: string) => {
    setSessions((prev) => {
      const filtered = prev.filter((s) => s.id !== id);
      if (filtered.length === 0) {
        const draftId = `session-${Date.now()}`;
        setActiveSessionId(draftId);
        return [];
      }
      if (id === activeSessionId) {
        setActiveSessionId(filtered[0].id);
      }
      return filtered;
    });
    if (id === activeSessionId) {
      // Deleting the active conversation purges EVERYTHING that could
      // re-enter a future payload: mic transcript state AND the composer
      // draft (which may quote the deleted conversation).
      committedRef.current = "";
      interimRef.current = "";
      setSttTranscript("");
      setValue("");
    }
  }, [activeSessionId]);

  const handleRenameSession = useCallback((id: string, newTitle: string) => {
    setSessions((prev) =>
      prev.map((s) => (s.id === id ? { ...s, title: newTitle.trim() || s.title } : s)),
    );
  }, []);

  const handleTogglePinSession = useCallback((id: string) => {
    setSessions((prev) =>
      prev.map((s) => (s.id === id ? { ...s, isPinned: !s.isPinned } : s)),
    );
  }, []);

  useEffect(() => {
    if (listening) {
      setMode("listening");
      return;
    }
    if (matrix.speechStream.isSpeaking) {
      setMode("speaking");
      setAmplitude(0.35 + Math.sin(Date.now() / 120) * 0.25);
      return;
    }
    setMode("idle");
    setAmplitude(0);
  }, [listening, matrix.speechStream.isSpeaking]);

  // §3.1: report device-list changes to the AUDIO trace — on a Bluetooth
  // headset a profile flip fires this event, so the trace can be aligned
  // with capture/playback pairs. LISTEN ONLY: this must never open the
  // microphone (that self-feeding loop is what used to wedge headsets).
  useEffect(() => {
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.addEventListener) return;
    const onChange = () => {
      reportAudioEvent("devicechange", { note: "browser device list changed" });
    };
    navigator.mediaDevices.addEventListener("devicechange", onChange);
    return () => {
      try {
        navigator.mediaDevices.removeEventListener("devicechange", onChange);
      } catch {}
    };
  }, []);

  // MUTE the live mic track in SOFTWARE while any TTS audio plays over a
  // still-open capture (Listen replay overlapping a take). This is the
  // belt-and-braces gate of the ONE mic policy — it is NOT a release:
  // release happens per take in releaseMicHardware() (App.tsx owns the
  // policy; see audioIO.ts for the rationale). Without the mute, the
  // speaker output feeds back into the microphone → the STT transcribes
  // SHADOW's own voice and the mic chain lags during playback.
  const ttsSpeaking = matrix.speechStream.isSpeaking || nexusVoice.isSpeaking;
  useEffect(() => {
    streamRef.current?.getAudioTracks().forEach((track) => {
      // Barge-in keeps the track live so the owner's voice can cut SHADOW off.
      track.enabled = !ttsSpeaking || bargeInEnabled();
    });
    reportAudioEvent("track_enabled", {
      enabled: !ttsSpeaking,
      note: ttsSpeaking ? "TTS speaking — mic muted in software" : "TTS done — mic live",
    });
  }, [ttsSpeaking]);

  // Tears down every audio resource. Deliberately does NOT clear the user's
  // intent, so the playback-suspend path can reuse it and re-arm afterwards.
  const releaseMicHardware = () => {
    cancelAnimationFrame(rafRef.current);
    if (speechRecRef.current) {
      const rec = speechRecRef.current;
      speechRecRef.current = null;
      try {
        rec.stop();
      } catch {}
      // Give the recognizer a bounded moment to deliver its final sentence,
      // then cut every handler so nothing from this take can write into the
      // box later. Without this the recognizer can outlive the take and
      // still hold the microphone open, which keeps a Bluetooth headset
      // pinned in hands-free mode long after the user stopped speaking.
      window.setTimeout(() => {
        try {
          rec.abort();
        } catch {}
        try {
          rec.onresult = null;
          rec.onerror = null;
          rec.onend = null;
        } catch {}
      }, 1500);
    }
    if (processorRef.current) {
      processorRef.current.disconnect();
      processorRef.current = null;
    }
    if (dcRef.current?.readyState === "open") {
      try {
        dcRef.current.send(JSON.stringify({ action: "stop" }));
      } catch {}
      dcRef.current.close();
      dcRef.current = null;
    }
    if (pcRef.current) {
      pcRef.current.close();
      pcRef.current = null;
    }
    if (wsRef.current) {
      if (wsRef.current.readyState === WebSocket.OPEN) {
        try {
          wsRef.current.send(JSON.stringify({ action: "stop" }));
        } catch {}
      }
      wsRef.current.close();
      wsRef.current = null;
    }
    // Stopping EVERY track is what actually hands a Bluetooth headset back
    // to A2DP. One live track is enough to pin it in hands-free mode
    // forever — which is why the mic used to stay "on" in the background
    // after the toggle was switched off.
    if (streamRef.current) {
      reportAudioEvent("capture_stop", { dir: "in", note: "releaseMicHardware — all tracks stopped" });
    }
    streamRef.current?.getTracks().forEach((tr) => tr.stop());
    streamRef.current = null;
    audioCtxRef.current?.close().catch(() => {});
    audioCtxRef.current = null;
    analyserRef.current = null;
    // Drop the in-progress tail; the committed transcript stays in the box.
    interimRef.current = "";
  };

  const stopListening = () => {
    // Explicit user action: stop wanting the mic at all.
    wantsMicRef.current = false;
    releaseMicHardware();
    setListening(false);
    setAmplitude(0);
    setMode("idle");
  };

  // The user edited the dictation box — typed, deleted, or sent it.
  //
  // PROXY keeps the transcript in two places: here (so the next take can
  // append to it) and in the composer's own state (what is on screen). They
  // were only ever synced one way, while the mic was live, so deleting the
  // text updated the screen but left the copy here intact — and the next
  // take seeded itself from that stale copy, resurrecting the deleted text.
  // Mirroring every user edit keeps the two in step.
  const handleTranscriptEdit = (next: string) => {
    setSttTranscript(next);
    // The append-cache follows the box: emptied box, emptied cache.
    committedRef.current = next.trim();
    interimRef.current = "";
  };

  // PCM gate while SHADOW is speaking: while a reply plays over a
  // still-open capture, we stop feeding PCM and discard whatever is
  // transcribed — the software half of the ONE mic policy (the ttsSpeaking
  // effect above mutes the track; the hardware half is the per-take
  // open/release in acquireMicrophoneStream/releaseMicHardware). This stops
  // SHADOW transcribing itself, which is the job echo cancellation would
  // normally do — and AEC is exactly what upsets Bluetooth headsets, which
  // is why it is disabled in BT_SAFE_AUDIO instead.
  useEffect(() => {
    ttsSpeakingRef.current = ttsSpeaking;
    speakingGateRef.current = ttsSpeaking;
  }, [ttsSpeaking]);

  const [sttTranscript, setSttTranscript] = useState("");

  const startListening = async (preExistingStream?: MediaStream) => {
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      showToast("Microphone unavailable on this device.");
      triggerMicShake();
      return;
    }
    if (micStartingRef.current || streamRef.current) return;
    micStartingRef.current = true;
    try {
      let stream = preExistingStream;
      if (!stream) {
        try {
          stream = await acquireMicrophoneStream(selectedMicDeviceId);
        } catch (err) {
          reportAudioEvent("gum_fail", {
            dir: "in",
            note: err instanceof Error ? err.message.slice(0, 140) : "getUserMedia failed",
          });
          throw err;
        }
      }
      // §3.1: the take's capture pair starts here (capture_stop is emitted
      // by releaseMicHardware) — exactly one pair per take is the target.
      {
        const capInfo = await describeCapture(stream);
        reportAudioEvent("capture_start", { dir: "in", ...capInfo });
      }
      streamRef.current = stream;
      // Every take gets its own session number. Anything still in flight
      // from the previous take (a speech result the browser delivers after
      // stop(), a late WebSocket final) is discarded: it belongs to a take
      // the user has already moved on from, and writing it back is what
      // made deleted text reappear.
      const session = ++sttSessionRef.current;
      const alive = () => sttSessionRef.current === session;
      // New take: seed the committed text from what is already in the box
      // (leftover transcript or the user's own edits) so new sentences
      // APPEND to it instead of erasing what is on screen.
      committedRef.current = (isConversationOpen ? sttTranscript : value).trim();
      interimRef.current = "";
      try {
        localStorage.setItem("shadow_mic_permission_granted", "true");
      } catch {}
      setMicDeniedInBrowser(false);
      setShowMicPermissionModal(false);

      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      const ctx = new AudioCtx();
      if (ctx.state === "suspended") {
        await ctx.resume().catch(() => {});
      }
      audioCtxRef.current = ctx;
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      analyser.smoothingTimeConstant = 0.75;
      source.connect(analyser);
      analyserRef.current = analyser;
      const data = new Uint8Array(analyser.frequencyBinCount);

      const tick = () => {
        if (!alive()) return;
        analyser.getByteFrequencyData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i++) sum += data[i] * data[i];
        const rms = Math.sqrt(sum / data.length) / 255;
        setAmplitude(Math.min(1, rms * 3.2));
        rafRef.current = requestAnimationFrame(tick);
      };

      // Write committed + interim text into whichever input is visible.
      const pushTranscript = () => {
        if (!alive()) return;
        const full = (committedRef.current + (interimRef.current ? " " + interimRef.current : "")).trim();
        if (isConversationOpen) {
          setSttTranscript(full);
        } else {
          setValue(full);
        }
      };

      // A finalized sentence: committed forever — later sentences append
      // after it instead of erasing it.
      const commitTranscript = (trans: string) => {
        if (!alive()) return;
        // Drop anything recognised while SHADOW was speaking — that is its
        // own reply coming back through the headphones, not the user.
        if (speakingGateRef.current) return;
        const clean = (trans || "").trim();
        if (!clean) return;
        committedRef.current = committedRef.current
          ? `${committedRef.current.replace(/[,\s]+$/, "")} ${clean}`
          : clean;
        pushTranscript();
      };

      // An in-progress sentence: shown live, replaced as words land.
      const setLiveInterim = (trans: string) => {
        if (!alive()) return;
        if (speakingGateRef.current) return;
        interimRef.current = (trans || "").trim();
        pushTranscript();
      };

      // Native browser speech recognition for instant live word-by-word streaming
      const SpeechRec =
        typeof window !== "undefined"
          ? (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
          : null;
      if (SpeechRec) {
        try {
          const rec = new SpeechRec();
          rec.continuous = true;
          rec.interimResults = true;
          rec.lang = "en-US";
          rec.onresult = (e: any) => {
            // A result delivered after this take ended belongs to a session
            // the user already discarded — drop it rather than writing it
            // back into a box they have since cleared.
            if (!alive()) return;
            // Only read results since the last event (e.resultIndex). Final
            // results are COMMITTED (survive even if Chrome restarts the
            // recognition mid-sentence, which used to wipe the transcript);
            // the in-flight result is shown as interim.
            let newFinal = "";
            let interim = "";
            const start = typeof e.resultIndex === "number" ? e.resultIndex : 0;
            for (let i = start; i < e.results.length; i++) {
              const r = e.results[i];
              if (r.isFinal) {
                newFinal += r[0].transcript;
              } else {
                interim += r[0].transcript;
              }
            }
            if (newFinal.trim()) commitTranscript(newFinal);
            setLiveInterim(interim);
          };
          rec.onerror = () => {};
          // Detach everything once the recognizer has genuinely finished, so
          // a discarded recognizer cannot keep a capture stream alive behind
          // our back (a Bluetooth headset stays in hands-free mode for as
          // long as anything holds the mic open).
          rec.onend = () => {
            try {
              rec.onresult = null;
              rec.onerror = null;
              rec.onend = null;
            } catch {}
          };
          rec.start();
          speechRecRef.current = rec;
        } catch {}
      }

      // Realtime Audio Streaming via WebSocket PCM. The legacy WebRTC offer
      // hop was removed: the backend's aiortc path is optional, and every
      // mic start produced a 501 error storm in the logs before the WS
      // transport took over anyway. WS is the transport, unconditionally.
      {
        const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
        const wsUrl = `${protocol}//${window.location.host}/ws/stt/stream`;
        // The session token rides in the subprotocol list (browsers cannot set
        // headers on a WebSocket); the backend verifies it before accepting.
        const ws = new WebSocket(wsUrl, wsProtocols());
        wsRef.current = ws;

        ws.onmessage = (event) => {
          if (!alive()) return;
          try {
            const msg = JSON.parse(event.data);
            if (msg.type === "final" && msg.text) {
              // Completed sentence → committed (never erased later)
              commitTranscript(msg.text);
            } else if (msg.type === "partial") {
              setLiveInterim(msg.text);
            } else if (msg.type === "error" && msg.message) {
              showToast(friendlyMessage(String(msg.message), "stt"));
            }
          } catch {}
        };

        const processor = ctx.createScriptProcessor(4096, 1, 1);
        processorRef.current = processor;
        processor.onaudioprocess = (e) => {
          if (!alive()) return;
          // While a reply is playing, hold the stream open but forward
          // nothing — sending it would have the backend transcribe SHADOW's
          // own voice.
          if (speakingGateRef.current) {
            // Opt-in barge-in (prompt pack, prompt 4): while he talks the
            // threshold rises from ~0.012 to ~0.055 so his own voice over the
            // speakers does not cut him off, but the owner's still does.
            // ~200 ms above it (consecutive buffers) interrupts the reply.
            if (bargeInEnabled()) {
              const d = e.inputBuffer.getChannelData(0);
              let sum = 0;
              for (let i = 0; i < d.length; i++) sum += d[i] * d[i];
              const rms = Math.sqrt(sum / d.length);
              bargeMsRef.current = rms > BARGE_IN_RMS_SPEAKING
                ? bargeMsRef.current + (d.length / ctx.sampleRate) * 1000
                : 0;
              if (bargeMsRef.current >= BARGE_IN_HOLD_MS) {
                bargeMsRef.current = 0;
                nexusVoice.interrupt();
                speakingGateRef.current = false;
              }
            }
            return;
          }
          bargeMsRef.current = 0;
          if (ws.readyState === WebSocket.OPEN) {
            const inputData = e.inputBuffer.getChannelData(0);
            const pcm = convertTo16kPcm(inputData, ctx.sampleRate);
            ws.send(pcm.buffer);
          }
        };
        source.connect(processor);
        // A ScriptProcessorNode is only pulled while it reaches a
        // destination — but ctx.destination IS the hardware output, so
        // terminating the capture graph there holds a render path open on
        // the headset at the same time as the capture path. Running A2DP
        // output and HFP input together is what makes Bluetooth audio
        // stutter and drop. A MediaStream destination is a real destination
        // (the graph still runs) that never touches the output device.
        const sink = ctx.createMediaStreamDestination();
        processor.connect(sink);
      }

      wantsMicRef.current = true;
      setListening(true);
      setMode("listening");
      tick();
      micStartingRef.current = false;
    } catch (err: unknown) {
      micStartingRef.current = false;
      try {
        localStorage.removeItem("shadow_mic_permission_granted");
      } catch {}
      const isDenied =
        (err as { name?: string })?.name === "NotAllowedError" ||
        (err as { name?: string })?.name === "PermissionDeniedError" ||
        String((err as { message?: string })?.message || "").toLowerCase().includes("denied");

      if (isDenied) {
        setMicDeniedInBrowser(true);
      }
      setShowMicPermissionModal(true);
      triggerMicShake();
    }
  };

  const toggleMic = async () => {
    nexusVoice.interrupt();
    if (micStartingRef.current) return; // a start is already in flight
    if (listening || streamRef.current) {
      stopListening();
      return;
    }

    // Check if permission already granted across all sessions
    let hasStoredPermission = false;
    try {
      hasStoredPermission = localStorage.getItem("shadow_mic_permission_granted") === "true";
    } catch {}

    let isBrowserGranted = false;
    if (typeof navigator !== "undefined" && navigator.permissions?.query) {
      try {
        const status = await navigator.permissions.query({ name: "microphone" as PermissionName });
        if (status.state === "granted") {
          isBrowserGranted = true;
        } else if (status.state === "denied") {
          setMicDeniedInBrowser(true);
          try {
            localStorage.removeItem("shadow_mic_permission_granted");
          } catch {}
        }
      } catch {}
    }

    if (hasStoredPermission || isBrowserGranted) {
      // Permission already recorded/granted: don't ask every time
      startListening();
    } else {
      // Not yet granted or previously denied: popup permission modal
      setShowMicPermissionModal(true);
    }
  };

  const handleGrantMicPermission = async () => {
    try {
      const stream = await acquireMicrophoneStream(selectedMicDeviceId);
      try {
        localStorage.setItem("shadow_mic_permission_granted", "true");
      } catch {}
      setMicDeniedInBrowser(false);
      setShowMicPermissionModal(false);
      startListening(stream);
    } catch (err: unknown) {
      try {
        localStorage.removeItem("shadow_mic_permission_granted");
      } catch {}
      const isDenied =
        (err as { name?: string })?.name === "NotAllowedError" ||
        (err as { name?: string })?.name === "PermissionDeniedError" ||
        String((err as { message?: string })?.message || "").toLowerCase().includes("denied");

      if (isDenied) {
        setMicDeniedInBrowser(true);
        setShowMicPermissionModal(true);
      } else {
        showToast("Microphone could not be started. Check connection.");
        setShowMicPermissionModal(false);
        triggerMicShake();
      }
    }
  };

  const handleCloseMicPermission = () => {
    setShowMicPermissionModal(false);
    setMicDeniedInBrowser(false);
    try {
      localStorage.removeItem("shadow_mic_permission_granted");
    } catch {}
  };

  const resetComposerHeight = () => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "22px";
    el.style.overflowY = "hidden";
  };

  // Wait for any in-flight audio transcriptions and return the attachments
  // with their final transcripts. Sending is BLOCKED until this resolves
  // (max 2 min), so the AI always receives the real transcript text.
  const TRANSSCRIBE_TIMEOUT_MS = 120000;
  const settleAttachments = useCallback(
    async (files: AttachedFile[]): Promise<AttachedFile[]> => {
      const pending = files.filter((f) => f.isTranscribing && transcriptsRef.current.has(f.id));
      if (pending.length === 0) return files;
      // Trace: a send had to WAIT for audio transcription to finish.
      uiLog("transcribe_wait", { count: pending.length });
      showToast(
        `Transcribing ${pending.length} audio file(s) — sending as soon as it finishes…`,
      );
      const results = await Promise.all(
        pending.map((f) => {
          const p = transcriptsRef.current.get(f.id);
          if (!p) return Promise.resolve({ id: f.id, text: "" });
          return new Promise<{ id: string; text: string }>((resolve) => {
            const to = window.setTimeout(() => resolve({ id: f.id, text: "" }), TRANSSCRIBE_TIMEOUT_MS);
            p
              .then((text) => {
                window.clearTimeout(to);
                resolve({ id: f.id, text });
              })
              .catch(() => {
                window.clearTimeout(to);
                resolve({ id: f.id, text: "" });
              });
          });
        }),
      );
      const byId = new Map(results.map((r) => [r.id, r.text]));
      return files.map((f) =>
        byId.has(f.id)
          ? {
              ...f,
              audioTranscription:
                byId.get(f.id) || f.audioTranscription || "(No speech detected in audio file)",
              isTranscribing: false,
            }
          : f,
      );
    },
    [showToast],
  );

  // VOX mode send: handles text and drag-and-drop attachments.
  // If an audio attachment is still transcribing, WAIT for the transcript
  // and then send — the AI always gets the real words, never an empty stub.
  const handleSend = async () => {
    const q = value.trim();
    if (!q && attachedFiles.length === 0) return;
    uiLog(
      "send_query",
      {
        attachments: attachedFiles.length,
        audio_attached: attachedFiles.filter((f) => attachmentCategory(f.name, f.type) === "audio").length,
        had_transcription_pending: attachedFiles.some((f) => f.isTranscribing),
      },
      "vox",
    );
    if (listening) stopListening();
    nexusVoice.interrupt();
    // New turn: drop the previous turn's tool phase / error line.
    setToolPhase(null);
    setTurnError(null);
    inputRef.current?.focus();
    resetComposerHeight();

    const currentAttachments = attachedFiles.length > 0 ? await settleAttachments([...attachedFiles]) : undefined;
    const textToSend = q || `Shared ${currentAttachments?.length || attachedFiles.length} file(s)`;
    const richPrompt = buildRichPromptWithAttachments(q, currentAttachments);
    const images = extractAttachmentImages(currentAttachments);

    setValue("");
    setAttachedFiles([]);
    // The take just left the building: drop the mic transcript state too.
    // committedRef/sttTranscript previously survived the send, so the NEXT
    // mic press re-seeded itself from them and the previous take respawned
    // in the composer ("What's going on your end? open YouTube for me").
    committedRef.current = "";
    interimRef.current = "";
    setSttTranscript("");
    matrix.clearMessages();

    // Push root user message
    pushMessage("root", textToSend, currentAttachments);

    // Push AI placeholder message
    const aiMsgId = pushMessage("ai", "");

    // Windowed + sanitized context (see buildLlmHistory): this is what stops
    // long sessions from ballooning every request to hundreds of k tokens.
    const currentSession = sessions.find((s) => s.id === activeSessionId);
    const history = buildLlmHistory(currentSession?.messages, richPrompt, images);

    // Sentence audio URLs made for THIS turn — stored on the message so
    // Listen replays the FIRST-made voice instead of re-synthesizing.
    const spokenUrls: string[] = [];
    // Tool results for THIS turn (shown when the model streams no text).
    const toolNotes: string[] = [];

    // Chain-of-thought for THIS turn (display-only, in the thinking box).
    let thinkingAcc = "";
    const thoughtStart = Date.now();

    // Realtime streaming Nexus LLM response + Sentence/Clause buffer + Bounded TTS queue
    void nexusVoice.sendPrompt(
      history,
      {
        onDelta: (_delta, accumulated) => {
          updateAiMessage(aiMsgId, accumulated);
        },
        onThinking: (delta, accumulatedThinking) => {
          thinkingAcc = accumulatedThinking;
          updateAiMessage(aiMsgId, undefined, undefined, undefined, thinkingAcc, Date.now() - thoughtStart);
        },
        onComplete: (fullText) => {
          // A tool can answer entirely on its own, leaving the model
          // nothing to stream. Showing a first-turn greeting there was
          // nonsense ("play <link>" -> "I'm here to help") — surface
          // what the tool actually did instead.
          const fallback = toolNotes.filter(Boolean).join("\n")
            || "I'm here to help. What would you like to explore?";
          updateAiMessage(aiMsgId, fullText || fallback);
        },
        onError: (err) => {
          setTurnError(err);
          updateAiMessage(aiMsgId, err);
        },
        onTtsUrl: (url) => {
          spokenUrls.push(url);
          updateAiMessage(aiMsgId, undefined, url, [...spokenUrls]);
        },
        onTool: (ev) => {
          handleToolEvent(ev);
          if (ev?.summary) toolNotes.push(ev.summary);
        },
      },
    );
  };

  // Handler for messages sent from MessageMode view — same transcript
  // wait-and-send behaviour as the VOX-mode composer.
  const handleSendFromMessageMode = async (q: string, attachments?: AttachedFile[]) => {
    const trimmed = q.trim();
    if (!trimmed && (!attachments || attachments.length === 0)) return;
    uiLog(
      "send_query",
      {
        attachments: attachments?.length ?? 0,
        audio_attached: (attachments ?? []).filter((f) => attachmentCategory(f.name, f.type) === "audio").length,
        had_transcription_pending: (attachments ?? []).some((f) => f.isTranscribing),
      },
      "conversation",
    );
    if (listening) stopListening();
    nexusVoice.interrupt();
    // New turn: drop the previous turn's tool phase / error line.
    setToolPhase(null);
    setTurnError(null);
    // Sent = gone: never re-seed the next take with this take's transcript.
    committedRef.current = "";
    interimRef.current = "";
    setSttTranscript("");
    matrix.clearMessages();

    const settled = attachments && attachments.length > 0 ? await settleAttachments([...attachments]) : attachments;
    const textToSend = trimmed || `Shared ${settled?.length || 0} file(s)`;
    const richPrompt = buildRichPromptWithAttachments(trimmed, settled);
    const images = extractAttachmentImages(settled);
    pushMessage("root", textToSend, settled);

    const aiMsgId = pushMessage("ai", "");

    // Windowed + sanitized context (see buildLlmHistory) — same token-saver
    // as the VOX-mode path.
    const currentSession = sessions.find((s) => s.id === activeSessionId);
    const history = buildLlmHistory(currentSession?.messages, richPrompt, images);

    // Sentence audio URLs made for THIS turn (Listen replays, never regenerates).
    const spokenUrls: string[] = [];
    // Tool results for THIS turn (shown when the model streams no text).
    const toolNotes: string[] = [];

    // Chain-of-thought for THIS turn (display-only, in the thinking box).
    let thinkingAcc = "";
    const thoughtStart = Date.now();

    void nexusVoice.sendPrompt(
      history,
      {
        onDelta: (_delta, accumulated) => {
          updateAiMessage(aiMsgId, accumulated);
        },
        onThinking: (delta, accumulatedThinking) => {
          thinkingAcc = accumulatedThinking;
          updateAiMessage(aiMsgId, undefined, undefined, undefined, thinkingAcc, Date.now() - thoughtStart);
        },
        onComplete: (fullText) => {
          // A tool can answer entirely on its own, leaving the model
          // nothing to stream. Showing a first-turn greeting there was
          // nonsense ("play <link>" -> "I'm here to help") — surface
          // what the tool actually did instead.
          const fallback = toolNotes.filter(Boolean).join("\n")
            || "I'm here to help. What would you like to explore?";
          updateAiMessage(aiMsgId, fullText || fallback);
        },
        onError: (err) => {
          setTurnError(err);
          updateAiMessage(aiMsgId, err);
        },
        onTtsUrl: (url) => {
          spokenUrls.push(url);
          updateAiMessage(aiMsgId, undefined, url, [...spokenUrls]);
        },
        onTool: (ev) => {
          handleToolEvent(ev);
          if (ev?.summary) toolNotes.push(ev.summary);
        },
      },
    );
  };

  // Shadow tool events (from the Nexus tool-loop): trace the action, light
  // up the phase strip, and carry out UI navigation (shadow.ui) across modes.
  const handleToolEvent = useCallback(
    (ev: { name: string; ok: boolean; summary: string; navigate_to?: string | null }) => {
      uiLog("tool_call", { kind: ev.name, status: ev.ok ? "ok" : "failed" });
      setToolPhase({
        kind: phaseFromTool(ev.name, ev.ok),
        detail: TOOL_PHASE_LABELS[ev.name] || ev.name || "",
      });
      const target = ev.navigate_to;
      if (!target) return;
      if (target === "learning_sim") {
        uiLog("open_view", { target: "learning_sim", from: "shadow_ui" });
        setLearningSimOpen(true);
        return;
      }
      if (target === "proxy" && !isConversationOpen) {
        uiLog("open_view", { target: "proxy", from: "shadow_ui" });
        setIsConversationOpen(true);
      } else if (target === "vox" && isConversationOpen) {
        uiLog("open_view", { target: "vox", from: "shadow_ui" });
        setIsConversationOpen(false);
      }
    },
    [isConversationOpen],
  );

  // ---- Jarvis port: bus sends + hands-free loop ---------------------------
  // The screen-share button (and anything else on the bus) sends a line as
  // if he had typed it, into whichever mode is visible.
  const pendingBusSendRef = useRef<string | null>(null);
  useBusSend((text) => {
    if (!text) return;
    if (isConversationOpen) {
      void handleSendFromMessageMode(text);
    } else {
      pendingBusSendRef.current = text;
      setValue(text);
    }
  });
  useEffect(() => {
    if (pendingBusSendRef.current !== null && value === pendingBusSendRef.current) {
      pendingBusSendRef.current = null;
      void handleSend();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);

  // Hands-free: open the mic whenever Shadow is idle, send a take once he
  // pauses (1.4 s with no new words), and close the mic when it turns off.
  //
  // The mic must only be closed on the hands-free ON -> OFF transition. This
  // used to run `if (!handsFree && listening) stopListening()` on every
  // render, so with hands-free off every manual mic click was torn down the
  // moment `listening` flipped true (gum_ok -> capture_start -> capture_stop
  // churn in the real-machine log) and the mic button never stayed on.
  const handsFreeBusy = nexusVoice.isGenerating || nexusVoice.isSpeaking || matrix.speechStream.isSpeaking;
  const prevHandsFreeRef = useRef(handsFree);
  useEffect(() => {
    const wasOn = prevHandsFreeRef.current;
    prevHandsFreeRef.current = handsFree;
    if (wasOn !== handsFree) showToast(handsFree ? "Hands-free ON — listening" : "Hands-free OFF");
    if (!handsFree) {
      if (wasOn && listening) stopListening();
      return;
    }
    if (!listening && !handsFreeBusy) {
      // Start directly (not toggleMic: that also interrupts TTS and would
      // stop a capture already being opened).
      const id = window.setTimeout(() => {
        if (!micStartingRef.current && !streamRef.current) void startListening();
      }, 450);
      return () => window.clearTimeout(id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [handsFree, listening, handsFreeBusy]);
  const handsFreeTake = isConversationOpen ? sttTranscript : value;
  useEffect(() => {
    if (!handsFree || !listening || !handsFreeTake.trim()) return;
    const id = window.setTimeout(() => {
      if (isConversationOpen) {
        const take = handsFreeTake.trim();
        stopListening();
        setSttTranscript("");
        void handleSendFromMessageMode(take);
      } else {
        void handleSend();
      }
    }, 1400);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [handsFree, listening, handsFreeTake, isConversationOpen]);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      handleSend();
    }
  };

  useEffect(() => {
    return () => {
      cancelAnimationFrame(rafRef.current);
      streamRef.current?.getTracks().forEach((tr) => tr.stop());
      audioCtxRef.current?.close().catch(() => {});
      window.clearTimeout(toastTimer.current);
    };
  }, []);

  useEffect(() => {
    const handleGlobalKey = (e: KeyboardEvent) => {
      const isEscape = e.key === "Escape";
      const isCtrlDelete =
        (e.ctrlKey || e.metaKey) && (e.key === "Delete" || e.key === "Backspace");

      // Auto-repeated Escape (held key) must never reach mode-switch or
      // interrupt logic again — only the initial keypress counts, and the
      // branch that triggers a switch consumes it (returns before the
      // destination mode's handlers could see a second event).
      if (isEscape && e.repeat) return;

      if (isEscape || isCtrlDelete) {
        nexusVoice.interrupt();
        if (learningSimOpen) {
          setLearningSimOpen(false);
          return;
        }
        if (powerUpOpen) {
          setPowerUpOpen(false);
          return;
        }
        if (downloadModal.open) {
          setDownloadModal({ open: false, provider: "", modelName: "" });
          return;
        }
        if (showMicPermissionModal) {
          handleCloseMicPermission();
          return;
        }
        if (previewModalFile) {
          setPreviewModalFile(null);
          return;
        }
        if (isConversationOpen) {
          setIsConversationOpen(false);
          return;
        }
        if (settingsOpen) {
          setSettingsOpen(false);
          return;
        }
      }
    };
    window.addEventListener("keydown", handleGlobalKey);
    return () => window.removeEventListener("keydown", handleGlobalKey);
  }, [isConversationOpen, previewModalFile, settingsOpen, showMicPermissionModal, downloadModal.open, powerUpOpen, learningSimOpen]);

  return (
    <div className="bg-[#05070c] flex h-[100dvh] w-screen flex-col overflow-hidden select-none relative" data-name="SHADOW Dashboard">
      <ViewErrorBoundary>
      <Toast text={toast} />
      {handsFree && (
        <div title={handsFreeHotkey} className="fixed left-1/2 top-3 z-[60] -translate-x-1/2 rounded-full border border-[#ef4444]/50 bg-[#0a0d14]/90 px-3 py-1 font-mono text-[10.5px] uppercase tracking-wider text-[#ef4444] shadow-[0_0_14px_rgba(239,68,68,0.35)]">
          Hands-free · Alt+Win / Alt+H to stop
        </div>
      )}

      {/* Background with pitch-black cosmos depth so Voice Orb elements look alive */}
      <div
        className="content-stretch flex h-full min-h-0 flex-col items-start overflow-clip relative w-full bg-[#05070c]"
        data-name="Dashboard"
      >
        {/* Top Center Live Clock */}
        <LiveDateTime />

        {/* Top Navigation Bar: PROXY Icon Button at top RIGHT */}
        <TopNavBar
          onOpenConversation={handleModeToggle}
          messageCount={totalMessages}
          proxyActive={isConversationOpen}
          onOpenAdmin={() => setAdminOpen((v) => !v)}
          adminActive={adminOpen}
          user={menuUser}
          onSignOut={() => {
            nexusVoice.interrupt();
            if (listening) stopListening();
            void signOut();
          }}
          onOpenLearningSim={() => setLearningSimOpen(true)}
        />

        <Container1 />

        {/* Main View: Centered Voice Orb in VOX Mode (increased individual element glow, no global background haze) */}
        <Container2
          amplitude={amplitude}
          mode={mode}
          isVoxMode={isVoxMode}
        />

        {/* Bottom Input Dashboard: Claude Desktop File Card style, centered cursor beside + */}
        <Dashboard1
          value={value}
          onChange={setValue}
          onKeyDown={handleKeyDown}
          onSend={handleSend}
          listening={listening}
          onToggleMic={toggleMic}
          inputRef={inputRef}
          micShake={micShake}
          isVoxMode={isVoxMode}
          attachedFiles={attachedFiles}
          onRemoveFile={handleRemoveFile}
          onAddFiles={handleAddFiles}
          onPreviewImage={(f) => setPreviewModalFile(f)}
          isWindowDragging={isWindowDragging}
          selectedMicDeviceId={selectedMicDeviceId}
          onSelectMicDevice={(id, label) => {
            setSelectedMicDeviceId(id);
            showToast(`Microphone: ${label}`);
          }}
          waitingKeysCount={waitingKeysCount}
          onOpenPowerUp={() => setPowerUpOpen(true)}
          activeNexusProvider={activeNexusProvider}
          activeNexusModel={activeNexusModel}
          thinkingEffort={thinkingEffort}
          onSelectNexusModel={(prov, model) => {
            setActiveNexusProvider(prov);
            setActiveNexusModel(model);
            showToast(`Nexus model set to ${model} (${prov})`);
          }}
          onChangeThinkingEffort={(effort) => {
            setThinkingEffort(effort);
            showToast(`Thinking effort: ${effort.toUpperCase()}`);
          }}
          onOpenVoiceChooser={() => setIsVoiceChooserOpen(true)}
          phase={phase}
        />
      </div>

      {/* Message Mode Conversation Interface */}
      <MessageMode
        open={isConversationOpen}
        renderAccountMenu={(variant) => (
          <UserMenu
            user={menuUser}
            variant={variant}
            onSignOut={() => {
              nexusVoice.interrupt();
              if (listening) stopListening();
              void signOut();
            }}
            onOpenLearningSim={() => setLearningSimOpen(true)}
          />
        )}
        phase={phase}
        onClose={() => setIsConversationOpen(false)}
        sessions={sessions}
        activeSessionId={activeSessionId}
        onSelectSession={setActiveSessionId}
        onNewSession={handleNewSession}
        onDeleteSession={handleDeleteSession}
        onRenameSession={handleRenameSession}
        onTogglePinSession={handleTogglePinSession}
        onSendMessage={handleSendFromMessageMode}
        speechStream={matrix.speechStream}
        onSpeak={(text, msg) => {
          // PROXY TTS DELAY PROTOCOL — never stream instantly: surface a
          // random "compiling audio" status line immediately; playback starts
          // only once the file is ready (status auto-clears on playback).
          if (msg?.id != null) {
            setTtsCompile({
              turnId: msg.id,
              phrase: addressAs(pickPhrase(PROXY_TTS_COMPILE_PHRASES, lastTtsPhraseIdx), username),
              since: Date.now(),
            });
          }
          // REPLAY the audio that was FIRST made for this turn — across all
          // sessions, never re-synthesized (the old Listen burned new TTS
          // tokens on every click and regenerated the same sentences).
          if (msg?.audioUrls && msg.audioUrls.length > 0) {
            void matrix.speakMany(msg.audioUrls, text);
          } else if (msg?.audioUrl) {
            void matrix.speak(text, msg.audioUrl);
          } else {
            // First time this message is spoken: synthesize once, then store
            // the URL(s) on the message so every future Listen is free.
            void matrix.speak(text).then((url) => {
              if (url && msg?.id) {
                updateAiMessage(msg.id, text, url, [url]);
              }
            });
          }
        }}
        onStopSpeak={() => {
          matrix.stop();
          nexusVoice.interrupt();
          setTtsCompile(null);
        }}
        ttsCompile={ttsCompile}
        isSpeaking={matrix.speechStream.isSpeaking || nexusVoice.isSpeaking}
        isGenerating={nexusVoice.isGenerating}
        listening={listening}
        onToggleMic={toggleMic}
        amplitude={amplitude}
        mode={mode}
        selectedMicDeviceId={selectedMicDeviceId}
        onSelectMicDevice={(id, label) => {
          setSelectedMicDeviceId(id);
          showToast(`Microphone: ${label}`);
        }}
        transcript={sttTranscript}
        onTranscriptEdit={handleTranscriptEdit}
        waitingKeysCount={waitingKeysCount}
        onOpenPowerUp={() => setPowerUpOpen(true)}
        activeNexusProvider={activeNexusProvider}
        activeNexusModel={activeNexusModel}
        thinkingEffort={thinkingEffort}
        onSelectNexusModel={(prov, model) => {
          setActiveNexusProvider(prov);
          setActiveNexusModel(model);
          showToast(`Nexus model set to ${model} (${prov})`);
        }}
        onChangeThinkingEffort={(effort) => {
          setThinkingEffort(effort);
          showToast(`Thinking effort: ${effort.toUpperCase()}`);
        }}
        onOpenVoiceChooser={() => setIsVoiceChooserOpen(true)}
      />

      {/* PROXY MODE BOOT — holographic CLI diagnostic sequence, played when
          the Proxy icon is activated from VOX Mode. */}
      {proxyBoot && (
        <ProxyBootScreen
          phrase={proxyBoot}
          onDone={() => {
            setProxyBoot(null);
            uiLog("open_view", { target: "proxy", from: "boot" });
            setIsConversationOpen(true);
          }}
        />
      )}

      {/* VOX MODE BOOT — voice-protocol diagnostic sequence, played on an
          explicit PROXY → VOX shift, a cold restart landing in VOX, or a
          backend reconnection. Never on a page refresh. */}
      {voxBoot && (
        <VoxBootScreen
          phrase={voxBoot}
          onDone={() => {
            setVoxBoot(null);
            setIsConversationOpen(false);
          }}
        />
      )}

      <SettingsPanel matrix={matrix} open={settingsOpen} onClose={() => setSettingsOpen(false)} />

      {/* ADMIN PANEL — operator dashboard over the detailed activity log
          (user query / reply / thinking / tools / functions / api.log).
          Rendered last so it sits above the conversation surfaces; opened
          from the ADMIN icon under the PROXY icon, in vox or proxy mode. */}
      <AdminPanel open={adminOpen} onClose={() => setAdminOpen(false)} />

      {/* Lightbox Modal for Image Previews */}
      <ImagePreviewModal
        file={previewModalFile}
        onClose={() => setPreviewModalFile(null)}
      />

      {/* Permission Modal for Microphone Access */}
      <MicPermissionModal
        open={showMicPermissionModal}
        deniedInBrowser={micDeniedInBrowser}
        onClose={handleCloseMicPermission}
        onGrant={handleGrantMicPermission}
      />

      {/* Confirmation Modal for Model Downloads (Yes/No dialog to save disk space) */}
      <ModelDownloadModal
        open={downloadModal.open}
        provider={downloadModal.provider}
        modelName={downloadModal.modelName}
        sizeEstimate={downloadModal.sizeEstimate}
        downloading={downloading}
        onClose={() => setDownloadModal({ open: false, provider: "", modelName: "" })}
        onConfirm={handleModelDownloadConfirm}
      />

      {/* Power Up / Provider Credentials Settings Modal */}
      <PowerUpModal
        open={powerUpOpen}
        onClose={() => {
          setPowerUpOpen(false);
          refreshNexusSelection();
        }}
        onSaved={() => {
          refreshWaitingKeys();
          refreshNexusSelection();
          void matrix.reload();
        }}
        onSelectTtsProvider={(id) => {
          matrix.selectProvider(id);
        }}
        onSelectTtsVoice={(provId, voiceId) => {
          matrix.selectProvider(provId);
          matrix.setVoiceId(voiceId);
        }}
      />

      {/* Global Voice Chooser Modal */}
      <VoiceChooserModal
        open={isVoiceChooserOpen}
        onClose={() => setIsVoiceChooserOpen(false)}
        currentProvider={matrix.selectedId || "edge-tts"}
        currentVoiceId={matrix.voiceId || ""}
        onSelectVoice={(provId, voiceId, voiceLabel) => {
          void (async () => {
            // PERSIST the choice globally (the old behavior only set in-memory
            // state, so any reload — PowerUp save, model download, page
            // refresh — reverted to the default provider's default voice).
            // Same persistence path as PowerUp's "pick voice + save": the
            // voice is stored on the provider and the provider is made the
            // active/default one, so every mode (VOX, Proxy) speaks with it
            // from now on.
            try {
              if (provId !== matrix.selectedId) {
                await api.toggleTts({ provider_id: provId, online_enabled: true, make_active: true });
              }
              await api.saveSettings(provId, { voice: voiceId });
            } catch {
              /* persistence failed — the in-memory selection below still
                  applies for this session */
            }
            matrix.selectProvider(provId);
            matrix.setVoiceId(voiceId);
            showToast(`Voice set to: ${voiceLabel || voiceId}`);
            void matrix.reload();
          })();
        }}
      />

      {/* Learning simulation ("Shadow, run learning sim" or the account menu). */}
      <LearningSimModal
        open={learningSimOpen}
        onClose={() => setLearningSimOpen(false)}
        sessions={sessions}
        username={username}
      />

      <div className="fixed inset-0 z-50 pointer-events-none">
        <MouseEffects
          color="#38e1ff"
          strokeWidth={2}
          effectSize={90}
          duration={0.35}
        />
      </div>
      </ViewErrorBoundary>
    </div>
  );
}
