// Privacy-safe UI activity beacons: WHAT happened, never WHAT was said.
//
// These are the "where did the user click / what opened" trail the operator
// asked for. Events carry allow-listed metadata only — file NAMES, message
// text, transcripts, and audio content must NEVER be passed here (the
// backend rejects unknown keys anyway, and this file is the frontend guard).
// Batched and fire-and-forget: logging must never break or lag the UI.
import { authHeaders } from "./auth";

export type UiDetail = Record<string, string | number | boolean>;

interface UiEvent {
  event: string;
  view?: string;
  detail?: UiDetail;
}

const FLUSH_MS = 1200;
let queue: UiEvent[] = [];
let timer: number | null = null;

function flush(): void {
  timer = null;
  const batch = queue.splice(0, queue.length);
  if (batch.length === 0) return;
  try {
    void fetch("/api/ui/events", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ events: batch }),
      keepalive: true,
    }).catch(() => {});
  } catch {
    // never surface logging failures to the user
  }
}

export function uiLog(event: string, detail?: UiDetail, view?: string): void {
  try {
    queue.push({ event, ...(view ? { view } : {}), ...(detail ? { detail } : {}) });
    if (queue.length > 60) flush(); // bound the queue
    if (timer === null) timer = window.setTimeout(flush, FLUSH_MS);
  } catch {
    // ignore
  }
}

// File category WITHOUT the name — mirrors the backend's classification so
// traces read "attached audio (<1.2mb)" instead of any file identity.
const IMAGE_EXTS = ["png", "jpg", "jpeg", "webp", "gif", "svg", "bmp"];
const AUDIO_EXTS = ["wav", "mp3", "m4a", "ogg", "oga", "opus", "flac", "aac", "webm"];
const TEXT_EXTS = [
  "md", "txt", "json", "csv", "yml", "yaml", "xml", "html", "css",
  "ts", "tsx", "js", "jsx", "py", "sh", "c", "cpp", "h", "java", "rs", "go",
];

export function attachmentCategory(name: string, type: string): string {
  const ext = name.includes(".") ? (name.split(".").pop() || "").toLowerCase() : "";
  if (type.startsWith("image/") || IMAGE_EXTS.includes(ext)) return "image";
  if (type.startsWith("audio/") || AUDIO_EXTS.includes(ext)) return "audio";
  if (ext === "pdf") return "pdf";
  if (type.startsWith("text/") || TEXT_EXTS.includes(ext)) return "text";
  if (["zip", "tar", "gz", "rar", "7z"].includes(ext)) return "archive";
  return "other";
}

export function sizeBucket(bytes: number): string {
  if (bytes < 1024) return "<1kb";
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)}kb`;
  return `${(bytes / (1024 * 1024)).toFixed(1)}mb`;
}
