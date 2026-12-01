/**
 * AdminPanel.tsx — the operator dashboard over Shadow's detailed log.
 *
 * Shows, per turn: what the user asked, Shadow's reply, the model's
 * reasoning when the provider streams it, which tools ran and which Python
 * function each one executed — plus every HTTP call, TTS render,
 * transcription, quick command, download, error and timing.
 *
 * Backed by NLUI/admin_log.py (ring + api.log) via /api/admin/*.
 * Reachable from the ADMIN icon under the PROXY icon, in vox or proxy mode.
 *
 * Look: a heads-up display — thin cyan rules, corner brackets, monospace
 * readouts, amber reserved for anything that failed. Scrolling uses the
 * dashboard's own `.scroll-thin` bar so it is not an alien widget.
 */

import { friendlyMessage } from "../lib/errors";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  adminApi,
  type AdminEntry,
  type AdminMeta,
  type AdminStats,
} from "../api";

const REFRESH_MS = 4000;

/* Cyan is the HUD's working colour; amber is reserved for breakage so a
   failure reads instantly without colouring the whole panel. */
const KIND_COLOR: Record<string, string> = {
  chat: "#38e1ff",
  tool: "#a78bfa",
  http: "#7f96ab",
  "render-error": "#ffb020",
  tts: "#34d399",
  stt: "#ffb020",
  "quick_command": "#38e1ff",
  ui: "#5b6b7d",
  download: "#60a5fa",
};

const AMBER = "#ffb020";
const CYAN = "#38e1ff";
const RED = "#ff5f56";

/** HTTP verbs, so a verb reads at a glance the way `chat` does. */
const METHOD_COLOR: Record<string, string> = {
  GET: "#38e1ff",
  POST: "#a78bfa",
  PUT: "#60a5fa",
  PATCH: "#60a5fa",
  DELETE: "#ffb020",
  HEAD: "#7f96ab",
  OPTIONS: "#7f96ab",
};

/** `hex` + alpha -> rgba(), for glows tinted by the row's own colour. */
function rgba(hex: string, alpha: number): string {
  const h = hex.replace("#", "");
  const full = h.length === 3 ? h.split("").map((c) => c + c).join("") : h;
  const n = Number.parseInt(full, 16);
  if (Number.isNaN(n)) return `rgba(127,150,171,${alpha})`;
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

/**
 * The tag colour for one row: the KIND colour normally, but for HTTP the
 * VERB colours it and the STATUS overrides that — a 5xx burns red and a
 * 4xx amber no matter which verb was used, so breakage is unmissable.
 */
function toneFor(e: AdminEntry): string {
  const f = e.fields ?? {};
  if (e.status === "error" || e.status === "failed" || e.status === "rejected") {
    return AMBER;
  }
  if (e.kind === "http") {
    const code = f.http_status;
    if (typeof code === "number") {
      if (code >= 500) return RED;
      if (code >= 400) return AMBER;
    }
    return METHOD_COLOR[String(f.method ?? "").toUpperCase()] ?? "#7f96ab";
  }
  return KIND_COLOR[e.kind] ?? "#7f96ab";
}

/** What the coloured tag actually says. */
function tagLabel(e: AdminEntry): string {
  if (e.kind === "http") {
    const m = String((e.fields ?? {}).method ?? "").toUpperCase();
    return m || "HTTP";
  }
  return e.kind;
}

/** True when the row is a failure — drives the stronger alert glow. */
function isAlert(e: AdminEntry): boolean {
  const f = e.fields ?? {};
  const code = f.http_status;
  return (
    isBad(e.status) ||
    (typeof code === "number" && code >= 400)
  );
}

/* Fields worth reading first. Everything else still renders — below them,
   in the order it arrived — so a newly instrumented field is never hidden
   just because nobody added it to this list. */
const CURATED_FIELDS = [
  "query", "response", "thinking",
  "tools", "functions", "tool", "function", "args", "result",
  "text", "transcript",
  "subject", "url", "matched",
  "error", "message", "stack", "component", "reason",
  "provider", "model", "voice", "mode", "thinking_effort",
  "method", "path", "http_status", "client",
  "elapsed_ms", "duration_ms", "messages", "input_chars",
  "cached", "render", "background", "multi", "view",
];

function isEmptyValue(v: unknown): boolean {
  return (
    v === undefined || v === null || v === "" || v === false ||
    (Array.isArray(v) && v.length === 0) ||
    (typeof v === "object" && !Array.isArray(v) && Object.keys(v as object).length === 0)
  );
}

/** Every populated field: curated order first, then whatever else exists. */
function detailKeys(f: Record<string, unknown>): string[] {
  const present = Object.keys(f).filter((k) => !isEmptyValue(f[k]));
  const head = CURATED_FIELDS.filter((k) => present.includes(k));
  const tail = present.filter((k) => !CURATED_FIELDS.includes(k)).sort();
  return [...head, ...tail];
}

/** `input_chars` -> "input chars"; acronyms stay uppercase. */
function prettyLabel(key: string): string {
  const acronyms = new Set(["url", "id", "tts", "stt", "api"]);
  return key
    .split("_")
    .map((w) => (acronyms.has(w.toLowerCase()) ? w.toUpperCase() : w))
    .join(" ")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .toLowerCase();
}

/* Hover / open glow. Colours come from the row's own --tone, set inline,
   so one rule covers every kind without a hover state per row. */
const ROW_GLOW_CSS = `
.admin-row { transition: box-shadow .18s ease, border-color .18s ease, transform .18s ease, background-color .18s ease; }
.admin-row:hover {
  border-color: var(--tone);
  background-color: var(--tone-wash);
  box-shadow: 0 0 0 1px var(--tone), 0 0 22px -6px var(--tone);
  transform: translateX(2px);
}
.admin-row.is-open {
  border-color: var(--tone);
  box-shadow: 0 0 0 1px var(--tone), 0 0 30px -10px var(--tone),
              inset 0 0 30px -14px var(--tone);
}
.admin-row.is-alert:hover,
.admin-row.is-alert.is-open {
  box-shadow: 0 0 0 1px var(--tone), 0 0 26px -4px var(--tone),
              inset 0 0 30px -14px var(--tone);
}
.admin-tag { text-shadow: 0 0 9px currentColor; }
.admin-tag-glow { box-shadow: 0 0 10px -2px currentColor; }
.admin-row:hover .admin-tag-glow,
.admin-row.is-open .admin-tag-glow { box-shadow: 0 0 14px -1px currentColor; }
`;

function isBad(status: string): boolean {
  return ["error", "failed", "rejected", "cancelled"].includes(status);
}

function clockOf(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString("en-GB", { hour12: false });
}

function stampOf(ts: number): string {
  return new Date(ts * 1000).toISOString().replace("T", " ").slice(0, 23);
}

/** The human one-liner for a row. */
function summarize(e: AdminEntry): string {
  const f = e.fields ?? {};
  const pick = (...keys: string[]) => {
    for (const k of keys) {
      const v = f[k];
      if (typeof v === "string" && v.trim()) return v.trim();
    }
    return "";
  };
  if (e.kind === "chat") {
    return pick("query") || pick("response") || pick("error") ||
      (e.event === "start" ? "request dispatched" : "reply complete");
  }
  if (e.kind === "tool") {
    const tool = pick("tool");
    const fn = pick("function");
    return fn ? `${tool} → ${fn}` : tool || "tool invoked";
  }
  if (e.kind === "tts") return pick("text") || pick("render") || "speech render";
  if (e.kind === "stt") return pick("transcript") || "transcription";
  if (e.kind === "quick_command") {
    return `${pick("subject") || e.event} · ${e.event}`;
  }
  if (e.kind === "http") {
    // The verb lives in the coloured tag, so the line stays about the
    // endpoint and its outcome — no "GET … GET" duplication.
    const code = f.http_status;
    return `${pick("path")}${code !== undefined ? ` · ${code}` : ""}`;
  }
  return pick("message", "error", "view", "provider", "model") || `${e.kind} · ${e.event}`;
}

/* ------------------------------------------------------------------ export */

type ExportFormat = "md" | "json" | "txt" | "log";

const FORMATS: { id: ExportFormat; label: string; ext: string; mime: string }[] = [
  { id: "md", label: "Markdown", ext: "md", mime: "text/markdown" },
  { id: "json", label: "JSON", ext: "json", mime: "application/json" },
  { id: "txt", label: "Plain text", ext: "txt", mime: "text/plain" },
  { id: "log", label: "Log lines", ext: "log", mime: "text/plain" },
];

function oneLine(e: AdminEntry): string {
  // Exports are plain text, so the verb is spelled out here — the row's
  // coloured tag cannot carry it into a file.
  const tag = tagLabel(e);
  const lead = e.kind === "http" ? `${tag} ` : "";
  return `${stampOf(e.ts)} [${e.kind}/${e.event}] ${e.status} — ${lead}${summarize(e)}`;
}

/** Render one field's value: scalars inline, structure as a fenced block. */
function mdValue(v: unknown): string {
  if (typeof v === "string") return v;
  // A plain number/bool reads better as text than inside a json fence.
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return "```json\n" + JSON.stringify(v, null, 2) + "\n```";
}

function entryMarkdown(e: AdminEntry): string {
  const f = e.fields ?? {};
  const rows: string[] = [];
  rows.push(`### ${stampOf(e.ts)} — \`${e.kind}.${e.event}\` · **${e.status}**`);
  if (e.run_id) rows.push(`- **run:** \`${e.run_id}\``);
  const order = [
    "query", "response", "thinking", "tools", "functions", "tool", "function",
    "args", "result", "text", "transcript", "subject", "url", "matched",
    "error", "provider", "model", "voice", "mode", "method", "path",
    "http_status", "elapsed_ms", "cached", "render", "duration_ms",
  ];
  const empty = (v: unknown) =>
    v === undefined || v === null || v === "" || v === false ||
    (Array.isArray(v) && v.length === 0) ||
    (typeof v === "object" && !Array.isArray(v) && Object.keys(v as object).length === 0);

  for (const k of order) {
    const v = f[k];
    if (empty(v)) continue;
    rows.push(`- **${k}:** ${mdValue(v)}`);
  }
  // Anything not in the ordered list still matters for debugging.
  for (const [k, v] of Object.entries(f)) {
    if (order.includes(k) || empty(v)) continue;
    rows.push(`- **${k}:** ${mdValue(v)}`);
  }
  return rows.join("\n");
}

function serialize(entries: AdminEntry[], fmt: ExportFormat): string {
  const ordered = [...entries].sort((a, b) => a.ts - b.ts); // oldest first: reads like a log
  if (fmt === "json") return JSON.stringify(ordered, null, 2);
  if (fmt === "log") return ordered.map(oneLine).join("\n") + "\n";
  if (fmt === "md") {
    const head = [
      "# Shadow — admin activity log",
      "",
      `**Exported:** ${new Date().toISOString()}`,
      `**Records:** ${ordered.length}`,
      "",
      "---",
      "",
    ];
    return head.join("\n") + ordered.map(entryMarkdown).join("\n\n") + "\n";
  }
  // txt
  const head = [
    "SHADOW — ADMIN ACTIVITY LOG",
    `Exported: ${new Date().toISOString()}`,
    `Records:  ${ordered.length}`,
    "=".repeat(72),
    "",
  ].join("\n");
  const body = ordered
    .map((e) => {
      const f = e.fields ?? {};
      const lines = [oneLine(e)];
      for (const [k, v] of Object.entries(f)) {
        if (v === undefined || v === null || v === "" || v === false) continue;
        lines.push(`    ${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`);
      }
      return lines.join("\n");
    })
    .join("\n");
  return head + body + "\n";
}

function download(filename: string, text: string, mime: string) {
  const blob = new Blob([text], { type: `${mime};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* ------------------------------------------------------------------- parts */

function Field({ label, value }: { label: string; value: unknown }) {
  if (value === null || value === undefined || value === "" || value === false) return null;
  if (Array.isArray(value) && value.length === 0) return null;
  if (typeof value === "object" && Object.keys(value as object).length === 0) return null;
  return (
    <div className="mb-[9px]">
      <div className="mb-[3px] font-mono text-[9px] uppercase tracking-[1.5px] text-[#4d5f72]">
        {label}
      </div>
      <pre className="whitespace-pre-wrap break-words rounded-md border border-[rgba(56,225,255,0.12)] bg-[rgba(6,10,16,0.75)] p-[9px] font-mono text-[11px] leading-[1.55] text-[#b8cadb] m-0">
        {typeof value === "string" ? value : JSON.stringify(value, null, 2)}
      </pre>
    </div>
  );
}

/** Corner brackets — the HUD frame motif. */
function Brackets({ tone = CYAN }: { tone?: string }) {
  const common = "pointer-events-none absolute size-[9px]";
  return (
    <>
      <span className={`${common} left-0 top-0 border-l border-t`} style={{ borderColor: tone }} />
      <span className={`${common} right-0 top-0 border-r border-t`} style={{ borderColor: tone }} />
      <span className={`${common} bottom-0 left-0 border-b border-l`} style={{ borderColor: tone }} />
      <span className={`${common} bottom-0 right-0 border-b border-r`} style={{ borderColor: tone }} />
    </>
  );
}

function StatCell({
  label,
  value,
  tone,
}: {
  label: string;
  value: number | string;
  tone: string;
}) {
  return (
    <div className="relative min-w-[64px] px-[10px] py-[5px]">
      <div
        className="font-mono text-[16px] leading-none tabular-nums"
        style={{ color: tone, textShadow: `0 0 12px ${rgba(tone, 0.55)}` }}
      >
        {value}
      </div>
      <div className="mt-[3px] font-mono text-[8px] uppercase tracking-[1.4px] text-[#4d5f72]">
        {label}
      </div>
      <span className="absolute left-0 top-[6px] h-[calc(100%-12px)] w-px bg-[rgba(56,225,255,0.16)]" />
    </div>
  );
}

/** COPY with an icon that becomes a check for a beat. */
function CopyButton({
  getText,
  label = "copy",
  title,
  compact = false,
}: {
  getText: () => string;
  label?: string;
  title?: string;
  compact?: boolean;
}) {
  const [done, setDone] = useState(false);
  const timer = useRef<number>(0);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  const run = useCallback(() => {
    const text = getText();
    // execCommand is the fallback that still works on non-secure origins
    // (the dashboard is often served over plain http:// on localhost).
    const fallback = () => {
      try {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
        return true;
      } catch {
        return false;
      }
    };
    const finish = () => {
      setDone(true);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setDone(false), 1400);
    };
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).then(finish, () => {
        if (fallback()) finish();
      });
    } else if (fallback()) {
      finish();
    }
  }, [getText]);

  return (
    <button
      type="button"
      onClick={run}
      data-name="AdminCopy"
      title={title ?? "Copy to clipboard"}
      className={`group flex items-center gap-[5px] rounded-md border transition-all duration-200 cursor-pointer ${
        compact ? "px-[6px] py-[3px]" : "px-[9px] py-[5px]"
      } ${
        done
          ? "border-[#34d399]/70 bg-[rgba(52,211,153,0.14)] text-[#34d399]"
          : "border-[rgba(56,225,255,0.28)] bg-[rgba(56,225,255,0.06)] text-[#7f96ab] hover:border-[rgba(56,225,255,0.65)] hover:bg-[rgba(56,225,255,0.13)] hover:text-[#38e1ff]"
      }`}
    >
      <span className="relative flex size-[11px] items-center justify-center">
        {/* stacked: clipboard + check, cross-faded on success */}
        <svg
          className={`absolute transition-all duration-300 ${done ? "scale-50 opacity-0" : "scale-100 opacity-100"}`}
          width="11" height="11" viewBox="0 0 24 24" fill="none"
          stroke="currentColor" strokeWidth="2" aria-hidden="true"
        >
          <rect x="9" y="9" width="11" height="11" rx="2" />
          <path d="M5 15V5a2 2 0 0 1 2-2h8" strokeLinecap="round" />
        </svg>
        <svg
          className={`absolute transition-all duration-300 ${done ? "scale-100 opacity-100" : "scale-50 opacity-0"}`}
          width="11" height="11" viewBox="0 0 24 24" fill="none"
          stroke="currentColor" strokeWidth="3" aria-hidden="true"
        >
          <path d="M20 6L9 17l-5-5" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </span>
      {!compact && (
        <span className="font-mono text-[9px] uppercase tracking-[1.3px]">
          {done ? "copied" : label}
        </span>
      )}
    </button>
  );
}

/* ------------------------------------------------------------------- panel */

export default function AdminPanel({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const [entries, setEntries] = useState<AdminEntry[]>([]);
  const [stats, setStats] = useState<AdminStats | null>(null);
  const [meta, setMeta] = useState<AdminMeta | null>(null);
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [live, setLive] = useState(true);
  const [format, setFormat] = useState<ExportFormat>("md");
  const scrollRef = useRef<HTMLDivElement>(null);

  /**
   * A row's identity across refreshes.
   *
   * This MUST NOT involve the array index. The log is newest-first, so
   * every incoming record shifts every index by one; keying on the index
   * meant an expanded row lost its id on the next live refresh and
   * silently collapsed — the "it closes itself" bug. `seq` is stamped
   * server-side and never changes; the index is only a last-resort
   * fallback for records written before `seq` existed.
   */
  const key = (e: AdminEntry, i: number) =>
    e.seq !== undefined ? `s${e.seq}` : `${e.ts}-${e.run_id}-${e.kind}-${i}`;

  const load = useCallback(async () => {
    try {
      const res = await adminApi.log({
        kind: kind || undefined,
        status: status || undefined,
        q: search || undefined,
        limit: 500,
      });
      setEntries(res.entries);
      setStats(res.stats);
      setError("");
    } catch (err) {
      setError(friendlyMessage(err));
    }
  }, [kind, status, search]);

  const loadMeta = useCallback(async () => {
    try {
      setMeta(await adminApi.meta());
    } catch {
      /* the path line just stays blank */
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    void load();
    void loadMeta();
    if (!live) return;
    const t = window.setInterval(() => void load(), REFRESH_MS);
    return () => window.clearInterval(t);
  }, [open, live, load, loadMeta]);

  // Follow new records, but never fight the user.
  //
  // Jumping to the top on every refresh was fine while reading the head of
  // the log and maddening otherwise: scroll down to something, wait four
  // seconds, and you were back at the top. Now we only snap up when you
  // are already near the top (so new entries still stream in), and we do
  // not move at all while a record is expanded — you are reading it.
  useEffect(() => {
    if (!open || !live) return;
    const el = scrollRef.current;
    if (!el || expanded !== null) return;
    if (el.scrollTop < 80) el.scrollTop = 0;
  }, [entries, open, live, expanded]);

  useEffect(() => {
    if (!open) return;
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const exportName = useMemo(() => {
    const d = new Date();
    const pad = (n: number) => String(n).padStart(2, "0");
    const stamp = `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
    const ext = FORMATS.find((f) => f.id === format)?.ext ?? "txt";
    return `shadow-admin-log-${stamp}.${ext}`;
  }, [format]);

  const doExport = useCallback(async () => {
    // Export the WHOLE log, not just the filtered view: a debugging bundle
    // with holes in it is worse than no bundle.
    let all: AdminEntry[] = [];
    try {
      all = (await adminApi.log({ limit: 2000 })).entries;
    } catch {
      all = entries;
    }
    const fmt = FORMATS.find((f) => f.id === format) ?? FORMATS[0];
    download(exportName, serialize(all, fmt.id), fmt.mime);
  }, [entries, format, exportName]);

  const copyAll = useCallback(
    () => entries.map((e) => oneLine(e)).join("\n"),
    [entries],
  );

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[90] flex flex-col bg-[#04070c]/97 backdrop-blur-[3px]"
      data-name="AdminPanel"
      role="dialog"
      aria-modal="true"
      aria-label="Admin panel"
    >
      {/* Row hover/open glow, tinted per row by its own --tone. */}
      <style>{ROW_GLOW_CSS}</style>

      {/* Faint HUD grid, so the panel reads as an instrument surface
          rather than a flat dark sheet. */}
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.35]"
        style={{
          backgroundImage:
            "linear-gradient(rgba(56,225,255,0.045) 1px, transparent 1px)," +
            "linear-gradient(90deg, rgba(56,225,255,0.045) 1px, transparent 1px)",
          backgroundSize: "44px 44px",
        }}
      />

      {/* ---------------------------------------------------------- header */}
      <div className="relative shrink-0 border-b border-[rgba(56,225,255,0.18)] px-[18px] py-[11px]">
        <div
          className="pointer-events-none absolute inset-0 opacity-[0.5]"
          style={{
            background:
              "radial-gradient(900px 120px at 12% 0%, rgba(56,225,255,0.10), transparent 70%)",
          }}
        />
        <div className="relative flex items-center gap-[11px]">
          <span className="relative flex size-[8px] items-center justify-center">
            <span className="absolute size-[8px] rounded-full bg-[#38e1ff] shadow-[0_0_10px_#38e1ff]" />
            <span className="absolute size-[14px] animate-ping rounded-full border border-[#38e1ff]/50" />
          </span>
          <h2 className="font-mono text-[14px] uppercase tracking-[4px] text-[#dbe9f4] m-0">
            Admin
          </h2>
          <span className="font-mono text-[10px] tracking-[1.4px] text-[#4d5f72]">
            activity telemetry
          </span>

          <div className="ml-auto flex flex-wrap items-center gap-[7px]">
            <button
              type="button"
              onClick={() => setLive((v) => !v)}
              className={`flex items-center gap-[6px] rounded-md border px-[9px] py-[5px] font-mono text-[9px] uppercase tracking-[1.3px] transition-all duration-200 cursor-pointer ${
                live
                  ? "border-[#38e1ff]/50 bg-[rgba(56,225,255,0.1)] text-[#38e1ff]"
                  : "border-[rgba(127,150,171,0.22)] bg-[rgba(6,10,16,0.85)] text-[#7f96ab] hover:text-[#38e1ff]"
              }`}
              title="Toggle live refresh"
            >
              <span
                className={`size-[6px] rounded-full ${live ? "bg-[#38e1ff] shadow-[0_0_7px_#38e1ff]" : "bg-[#4d5f72]"}`}
              />
              {live ? "live" : "paused"}
            </button>
            <button
              type="button"
              onClick={() => void load()}
              className="rounded-md border border-[rgba(127,150,171,0.22)] bg-[rgba(6,10,16,0.85)] px-[9px] py-[5px] font-mono text-[9px] uppercase tracking-[1.3px] text-[#7f96ab] transition-all duration-200 hover:border-[rgba(56,225,255,0.6)] hover:text-[#38e1ff] cursor-pointer"
            >
              refresh
            </button>

            <CopyButton getText={copyAll} label="copy all" title="Copy the whole log to the clipboard" />

            <div className="flex items-center overflow-hidden rounded-md border border-[rgba(56,225,255,0.28)] bg-[rgba(56,225,255,0.06)]">
              <button
                type="button"
                onClick={() => void doExport()}
                data-name="AdminExport"
                className="flex items-center gap-[5px] px-[9px] py-[5px] font-mono text-[9px] uppercase tracking-[1.3px] text-[#7f96ab] transition-colors hover:bg-[rgba(56,225,255,0.13)] hover:text-[#38e1ff] cursor-pointer"
                title={`Download the whole log as .${format}`}
              >
                <svg width="11" height="11" viewBox="0 0 24 24" fill="none"
                     stroke="currentColor" strokeWidth="2" aria-hidden="true">
                  <path d="M12 3v12" strokeLinecap="round" />
                  <path d="M7 11l5 5 5-5" strokeLinecap="round" strokeLinejoin="round" />
                  <path d="M4 20h16" strokeLinecap="round" />
                </svg>
                export
              </button>
              <select
                value={format}
                onChange={(e) => setFormat(e.target.value as ExportFormat)}
                aria-label="Export format"
                className="border-l border-[rgba(56,225,255,0.22)] bg-transparent px-[6px] py-[5px] font-mono text-[9px] uppercase tracking-[1px] text-[#7f96ab] outline-none cursor-pointer"
              >
                {FORMATS.map((f) => (
                  <option key={f.id} value={f.id} className="bg-[#0a0f16]">
                    .{f.ext}
                  </option>
                ))}
              </select>
            </div>

            <button
              type="button"
              onClick={async () => {
                try {
                  await adminApi.clear();
                  await load();
                } catch {
                  /* ignore */
                }
              }}
              className="rounded-md border border-[rgba(255,176,32,0.32)] bg-[rgba(255,176,32,0.07)] px-[9px] py-[5px] font-mono text-[9px] uppercase tracking-[1.3px] text-[#ffb020] transition-colors hover:bg-[rgba(255,176,32,0.16)] cursor-pointer"
              title="Clear the in-memory log. The api.log file is kept."
            >
              clear
            </button>
            <button
              type="button"
              onClick={onClose}
              data-name="AdminClose"
              className="rounded-md border border-[rgba(127,150,171,0.22)] bg-[rgba(6,10,16,0.85)] px-[9px] py-[5px] font-mono text-[9px] uppercase tracking-[1.3px] text-[#7f96ab] transition-all duration-200 hover:border-[rgba(56,225,255,0.6)] hover:text-[#38e1ff] cursor-pointer"
            >
              close
            </button>
          </div>
        </div>
      </div>

      {/* ----------------------------------------------------------- stats */}
      {stats && (
        <div className="flex shrink-0 flex-wrap items-center border-b border-[rgba(56,225,255,0.1)] px-[18px] py-[8px]">
          <StatCell label="records" value={stats.total} tone="#dbe9f4" />
          <StatCell label="errors" value={stats.errors} tone={stats.errors ? AMBER : "#4d5f72"} />
          <StatCell label="chat" value={stats.chat} tone={CYAN} />
          <StatCell label="tools" value={stats.tool_calls} tone="#a78bfa" />
          <StatCell label="http" value={stats.http} tone="#7f96ab" />
          <StatCell label="uptime" value={`${Math.floor(stats.uptime_s / 60)}m`} tone="#4d5f72" />

          {Object.keys(stats.by_tool).length > 0 && (
            <div className="ml-auto flex flex-wrap items-center gap-[6px]">
              {Object.entries(stats.by_tool).slice(0, 6).map(([t, n]) => (
                <span
                  key={t}
                  className="rounded border border-[rgba(167,139,250,0.3)] bg-[rgba(167,139,250,0.08)] px-[7px] py-[2px] font-mono text-[9px] text-[#a78bfa]"
                >
                  {t} ×{n}
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      {/* --------------------------------------------------------- filters */}
      <div className="flex shrink-0 flex-wrap items-center gap-[8px] border-b border-[rgba(56,225,255,0.1)] px-[18px] py-[8px]">
        <div className="relative min-w-[240px] flex-1">
          <svg
            className="absolute left-[9px] top-1/2 -translate-y-1/2 text-[#4d5f72]"
            width="12" height="12" viewBox="0 0 24 24" fill="none"
            stroke="currentColor" strokeWidth="2" aria-hidden="true"
          >
            <circle cx="11" cy="11" r="7" />
            <path d="M20 20l-3.5-3.5" strokeLinecap="round" />
          </svg>
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="search query, reply, tool, path…"
            className="w-full rounded-md border border-[rgba(56,225,255,0.16)] bg-[rgba(6,10,16,0.85)] py-[6px] pl-[28px] pr-[10px] font-mono text-[11px] text-[#dbe9f4] placeholder:text-[#3f5061] outline-none focus:border-[rgba(56,225,255,0.55)]"
          />
        </div>
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value)}
          className="rounded-md border border-[rgba(56,225,255,0.16)] bg-[rgba(6,10,16,0.85)] px-[8px] py-[6px] font-mono text-[11px] text-[#dbe9f4] outline-none focus:border-[rgba(56,225,255,0.55)]"
        >
          <option value="">all kinds</option>
          {Object.keys(stats?.by_kind ?? {}).map((k) => (
            <option key={k} value={k}>
              {k} ({stats?.by_kind[k]})
            </option>
          ))}
        </select>
        <select
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          className="rounded-md border border-[rgba(56,225,255,0.16)] bg-[rgba(6,10,16,0.85)] px-[8px] py-[6px] font-mono text-[11px] text-[#dbe9f4] outline-none focus:border-[rgba(56,225,255,0.55)]"
        >
          <option value="">all statuses</option>
          <option value="completed">completed</option>
          <option value="running">running</option>
          <option value="error">error</option>
          <option value="failed">failed</option>
          <option value="cancelled">cancelled</option>
        </select>
      </div>

      {error && (
        <div className="shrink-0 border-b border-[rgba(255,176,32,0.25)] bg-[rgba(255,176,32,0.07)] px-[18px] py-[7px] font-mono text-[11px] text-[#ffb020]">
          {error}
        </div>
      )}

      {/* ------------------------------------------------------------- log */}
      <div
        ref={scrollRef}
        className="scroll-thin min-h-0 flex-1 overflow-y-auto px-[18px] py-[11px]"
      >
        {entries.length === 0 ? (
          <div className="py-[46px] text-center font-mono text-[12px] tracking-[1px] text-[#3f5061]">
            No records yet — ask Shadow something.
          </div>
        ) : (
          entries.map((e, i) => {
            const id = key(e, i);
            const isOpen = expanded === id;
            const f = e.fields ?? {};
            const tone = toneFor(e);
            const bad = isAlert(e);
            const alert = bad ? " is-alert" : "";
            return (
              <div
                key={id}
                data-name="AdminRow"
                data-kind={e.kind}
                data-expanded={isOpen ? "true" : "false"}
                className={`admin-row relative mb-[5px] overflow-hidden rounded-md border bg-[rgba(6,10,16,0.55)] pl-[3px]${isOpen ? " is-open" : ""}${alert}`}
                style={
                  {
                    "--tone": tone,
                    "--tone-wash": rgba(tone, 0.07),
                    borderColor: bad ? rgba(tone, 0.42) : "rgba(56,225,255,0.12)",
                  } as React.CSSProperties
                }
              >
                {/* kind/status accent rail */}
                <span
                  className="absolute left-0 top-0 h-full w-[2px]"
                  style={{ background: tone, opacity: bad ? 0.95 : 0.6 }}
                />
                {isOpen && <Brackets tone={tone} />}

                <div className="flex items-center gap-[9px] px-[11px] py-[7px]">
                  <button
                    type="button"
                    onClick={() => setExpanded(isOpen ? null : id)}
                    data-name="AdminRowToggle"
                    className="flex min-w-0 flex-1 items-center gap-[9px] text-left cursor-pointer"
                  >
                    <span className="shrink-0 font-mono text-[10px] tabular-nums text-[#4d5f72]">
                      {clockOf(e.ts)}
                    </span>
                    <span
                      data-name="AdminTag"
                      className={`admin-tag admin-tag-glow shrink-0 rounded px-[6px] py-[2px] font-mono text-[9px] uppercase tracking-[0.9px] transition-shadow duration-200`}
                      style={{ color: tone, background: rgba(tone, 0.13) }}
                    >
                      {tagLabel(e)}
                    </span>
                    <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-[#b8cadb]">
                      {summarize(e)}
                    </span>
                    {typeof f.elapsed_ms === "number" && (
                      <span className="shrink-0 font-mono text-[10px] tabular-nums text-[#3f5061]">
                        {f.elapsed_ms}ms
                      </span>
                    )}
                    <span
                      className="shrink-0 font-mono text-[10px] transition-transform duration-200"
                      style={{ color: tone, transform: isOpen ? "rotate(90deg)" : "none" }}
                    >
                      ▸
                    </span>
                  </button>

                  {/* per-entry copy */}
                  <CopyButton
                    compact
                    title="Copy this record"
                    getText={() =>
                      isOpen
                        ? entryMarkdown(e)
                        : oneLine(e)
                    }
                  />
                </div>

                {isOpen && (
                  <div
                    data-name="AdminRowDetail"
                    className="border-t px-[12px] py-[10px]"
                    style={{ borderColor: rgba(tone, 0.18) }}
                  >
                    {/* EVERY field, nothing hidden. The curated order puts
                        the fields you actually read first; anything a
                        future instrumentation adds still shows up below,
                        so a new field can never be invisible. */}
                    {detailKeys(f).map((k) => (
                      <Field key={k} label={prettyLabel(k)} value={f[k]} />
                    ))}
                    <div
                      className="mt-[8px] flex flex-wrap gap-[10px] border-t pt-[8px] font-mono text-[10px] text-[#4d5f72]"
                      style={{ borderColor: rgba(tone, 0.16) }}
                    >
                      <span>kind {e.kind}</span>
                      <span>event {e.event}</span>
                      <span>status {e.status}</span>
                      <span>run {e.run_id || "—"}</span>
                      <span>{stampOf(e.ts)}</span>
                    </div>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* ---------------------------------------------------------- footer */}
      <div className="relative flex shrink-0 items-center gap-[12px] border-t border-[rgba(56,225,255,0.14)] px-[18px] py-[8px] font-mono text-[10px] text-[#3f5061]">
        <span className="text-[#38e1ff]">▚</span>
        <span>
          ring {meta ? `${meta.ring_size}/${meta.max_records}` : "—"} · in-memory
        </span>
        {meta && <span>{meta.history}</span>}
        <span className="ml-auto tabular-nums">
          {entries.length} shown · export .{format}
        </span>
      </div>
    </div>
  );
}
