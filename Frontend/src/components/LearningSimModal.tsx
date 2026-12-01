/**
 * Learning simulation — "Shadow, run learning sim".
 *
 * Replays the user's earlier chat queries, shows how the local classifier
 * reads each one now, and asks for a verdict: right, or which category it
 * should have been. Every answer is saved right away as a labelled example
 * (backend: NLUI/classifier_learning.py) and the classifier adapts at once.
 * The examples can be exported as JSON lines for training a model later.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { authFetch } from "../auth";
import { apiError } from "../api";
import { AppError, friendlyMessage } from "../lib/errors";
import type { ChatSession } from "./MessageMode";

type Prediction = { query: string; category: string; confidence: number; source: string };
type Verdict = { query: string; predicted: string; label: string | null };
type Stats = { total: number; correct: number; accuracy: number | null; corrections: number; sessions: number };

const MAX_QUERIES = 30;

const CATEGORY_INFO: Record<string, { label: string; hint: string; color: string }> = {
  general: { label: "General", hint: "A question Shadow can answer itself", color: "#94a3b8" },
  realtime: { label: "Realtime", hint: "Needs live information", color: "#22d3ee" },
  automation: { label: "Automation", hint: "Do something on the computer", color: "#a3e635" },
  creation: { label: "Creation", hint: "Write something", color: "#c084fc" },
  personal: { label: "Personal", hint: "About you", color: "#fb923c" },
  screen: { label: "Screen", hint: "About what's on screen", color: "#fbbf24" },
};

function pastQueries(sessions: ChatSession[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  const ordered = [...sessions].sort((a, b) => (b.updatedAt ?? 0) - (a.updatedAt ?? 0));
  for (const session of ordered) {
    for (const msg of [...session.messages].reverse()) {
      if (msg.role !== "root") continue;
      const text = (msg.text || "").replace(/\s+/g, " ").trim();
      if (text.length < 3 || /^Shared \d+ file\(s\)$/.test(text)) continue;
      const key = text.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(text.slice(0, 500));
      if (out.length >= MAX_QUERIES) return out;
    }
  }
  return out;
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  let res: Response;
  try {
    res = await authFetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch (err) {
    throw new AppError("server_unreachable", { cause: err });
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw apiError(data, res.status);
  return data as T;
}

async function getJson<T>(path: string): Promise<T> {
  let res: Response;
  try {
    res = await authFetch(path);
  } catch (err) {
    throw new AppError("server_unreachable", { cause: err });
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw apiError(data, res.status);
  return data as T;
}

function newSessionId(): string {
  return `sim-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
}

export const LearningSimModal = memo(function LearningSimModal({
  open,
  onClose,
  sessions,
  username,
}: {
  open: boolean;
  onClose: () => void;
  sessions: ChatSession[];
  username: string;
}) {
  const [phase, setPhase] = useState<"intro" | "loading" | "review" | "summary">("intro");
  const [items, setItems] = useState<Prediction[]>([]);
  const [categories, setCategories] = useState<string[]>(Object.keys(CATEGORY_INFO));
  const [index, setIndex] = useState(0);
  const [verdicts, setVerdicts] = useState<Verdict[]>([]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [exporting, setExporting] = useState(false);
  const sessionIdRef = useRef(newSessionId());
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const queries = useMemo(() => (open ? pastQueries(sessions) : []), [open, sessions]);

  const loadStats = useCallback(() => {
    getJson<Stats>("/api/classifier/learning/stats").then(setStats).catch(() => setStats(null));
  }, []);

  // Fresh run each time the window opens.
  useEffect(() => {
    if (!open) return;
    setPhase("intro");
    setItems([]);
    setIndex(0);
    setVerdicts([]);
    setError("");
    sessionIdRef.current = newSessionId();
    loadStats();
    const t = window.setTimeout(() => dialogRef.current?.focus(), 30);
    return () => window.clearTimeout(t);
  }, [open, loadStats]);

  const start = async () => {
    setError("");
    setPhase("loading");
    try {
      const res = await postJson<{ items: Prediction[]; categories: string[] }>("/api/classifier/learning/predict", { queries });
      if (res.categories?.length) setCategories(res.categories.filter((c) => c in CATEGORY_INFO));
      setItems(res.items);
      setIndex(0);
      setVerdicts([]);
      setPhase(res.items.length ? "review" : "summary");
    } catch (err) {
      setError(friendlyMessage(err));
      setPhase("intro");
    }
  };

  const answer = useCallback(
    async (label: string | null) => {
      const current = items[index];
      if (!current || saving) return;
      setError("");
      if (label) {
        setSaving(true);
        try {
          await postJson("/api/classifier/learning/feedback", {
            session_id: sessionIdRef.current,
            items: [{ query: current.query, predicted: current.category, label }],
          });
        } catch (err) {
          setSaving(false);
          setError(friendlyMessage(err));
          return;
        }
        setSaving(false);
      }
      setVerdicts((v) => [...v, { query: current.query, predicted: current.category, label }]);
      if (index + 1 >= items.length) {
        setPhase("summary");
        loadStats();
      } else {
        setIndex(index + 1);
      }
    },
    [items, index, saving, loadStats],
  );

  // Keyboard: Enter / Y = right, 1-6 = the correct category, S = skip.
  useEffect(() => {
    if (!open || phase !== "review") return;
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      const current = items[index];
      if (!current) return;
      if (e.key === "Enter" || e.key.toLowerCase() === "y") {
        e.preventDefault();
        void answer(current.category);
      } else if (e.key.toLowerCase() === "s") {
        e.preventDefault();
        void answer(null);
      } else if (/^[1-9]$/.test(e.key)) {
        const cat = categories[Number(e.key) - 1];
        if (cat) {
          e.preventDefault();
          void answer(cat);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, phase, items, index, categories, answer]);

  const exportDataset = async () => {
    setExporting(true);
    setError("");
    try {
      const res = await authFetch("/api/classifier/learning/export");
      if (!res.ok) throw apiError(await res.json().catch(() => null), res.status);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "shadow-classifier-examples.jsonl";
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(friendlyMessage(err));
    } finally {
      setExporting(false);
    }
  };

  if (!open) return null;

  const current = items[index];
  const reviewed = verdicts.filter((v) => v.label);
  const correct = reviewed.filter((v) => v.label === v.predicted).length;
  const corrected = reviewed.length - correct;
  const skipped = verdicts.length - reviewed.length;
  const info = (cat: string) => CATEGORY_INFO[cat] ?? { label: cat, hint: "", color: "#94a3b8" };

  return (
    <div className="fixed inset-0 z-[120] flex items-center justify-center bg-black/75 px-4 backdrop-blur-md animate-[authFadeIn_180ms_ease-out_both]" role="presentation" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="learning-sim-title"
        tabIndex={-1}
        className="relative flex max-h-[min(720px,92dvh)] w-full max-w-[560px] flex-col overflow-hidden rounded-[22px] border border-[rgba(56,225,255,0.18)] bg-[rgba(9,12,19,0.96)] shadow-[0_30px_90px_rgba(0,0,0,0.7),0_0_40px_rgba(56,225,255,0.08)] outline-none animate-[authCardIn_320ms_cubic-bezier(0.22,1,0.36,1)_both]"
      >
        <header className="flex items-start justify-between gap-4 border-b border-white/[0.06] px-6 py-4">
          <div>
            <p className="font-mono text-[10.5px] uppercase tracking-[0.28em] text-[var(--shadow-cyan)]">Learning simulation</p>
            <h2 id="learning-sim-title" className="mt-1 text-[18px] font-semibold text-[var(--shadow-text)]">
              Teach Shadow how to read you
            </h2>
          </div>
          <button type="button" onClick={onClose} aria-label="Close learning simulation" className="flex size-8 cursor-pointer items-center justify-center rounded-lg text-[var(--shadow-subtle)] transition-colors hover:bg-white/5 hover:text-white">
            <svg className="size-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <path strokeLinecap="round" d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </header>

        <div className="flex-1 overflow-y-auto px-6 py-5 scroll-thin">
          {error ? (
            <div role="alert" className="mb-4 rounded-xl border border-[rgba(255,143,143,0.35)] bg-[rgba(255,99,99,0.07)] px-3.5 py-2.5 text-[13px] text-[#ffc2c2]">
              {error}
            </div>
          ) : null}

          {phase === "intro" || phase === "loading" ? (
            <div>
              <p className="text-[14px] leading-relaxed text-[#cbd5e1]">
                I'll replay your recent requests, {username}, and show how I read each one. Tell me when I got it wrong and I'll
                remember. Every answer is saved for future training.
              </p>
              <dl className="mt-5 grid grid-cols-3 gap-3">
                <StatTile label="Past requests" value={queries.length} />
                <StatTile label="Examples saved" value={stats?.total ?? "—"} />
                <StatTile label="Accuracy" value={stats?.accuracy == null ? "—" : `${Math.round(stats.accuracy * 100)}%`} />
              </dl>
              {queries.length === 0 ? (
                <p className="mt-5 rounded-xl border border-white/[0.06] bg-white/[0.02] px-3.5 py-3 text-[13px] text-[var(--shadow-muted)]">
                  There's nothing to replay yet. Chat with Shadow for a while, then run the simulation again.
                </p>
              ) : null}
            </div>
          ) : null}

          {phase === "review" && current ? (
            <div key={index} className="auth-step-forward">
              <div className="mb-4 flex items-center gap-3">
                <div className="h-1 flex-1 overflow-hidden rounded-full bg-white/[0.07]">
                  <div className="h-full rounded-full bg-[var(--shadow-cyan)] transition-[width] duration-500" style={{ width: `${(index / items.length) * 100}%` }} />
                </div>
                <span className="font-mono text-[11px] text-[var(--shadow-subtle)]">
                  {index + 1}/{items.length}
                </span>
              </div>
              <blockquote className="rounded-2xl border border-white/[0.07] bg-[#070b12] px-4 py-3.5 text-[15px] leading-relaxed text-white">
                “{current.query}”
              </blockquote>
              <div className="mt-4 flex flex-wrap items-center gap-2 text-[13px] text-[var(--shadow-muted)]">
                I read this as
                <span className="rounded-full border px-2.5 py-0.5 font-mono text-[12px]" style={{ borderColor: `${info(current.category).color}66`, color: info(current.category).color, background: `${info(current.category).color}14` }}>
                  {info(current.category).label}
                </span>
                <span className="font-mono text-[11.5px] text-[var(--shadow-subtle)]">
                  {Math.round(current.confidence * 100)}% sure{current.source === "learned" ? " · learned" : ""}
                </span>
              </div>
              <p className="mt-5 text-[13px] font-medium text-[#cbd5e1]">Was that right?</p>
              <button
                type="button"
                disabled={saving}
                onClick={() => void answer(current.category)}
                className="mt-2 flex h-11 w-full cursor-pointer items-center justify-center gap-2 rounded-xl bg-[var(--shadow-cyan)] text-[14px] font-semibold text-[#05070c] shadow-[0_0_22px_rgba(56,225,255,0.25)] transition-all hover:bg-[#6ae9ff] active:scale-[0.98] disabled:opacity-50"
              >
                Yes, that's right <kbd className="rounded bg-black/15 px-1.5 font-mono text-[10.5px]">Enter</kbd>
              </button>
              <p className="mt-4 text-[12px] text-[var(--shadow-subtle)]">No, it was…</p>
              <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                {categories.map((cat, i) =>
                  cat === current.category ? null : (
                    <button
                      key={cat}
                      type="button"
                      disabled={saving}
                      onClick={() => void answer(cat)}
                      title={info(cat).hint}
                      className="group flex cursor-pointer flex-col items-start rounded-xl border border-white/[0.08] bg-white/[0.02] px-3 py-2 text-left transition-all hover:-translate-y-px hover:border-white/[0.18] hover:bg-white/[0.05] disabled:opacity-50"
                    >
                      <span className="flex w-full items-center justify-between text-[13px] font-medium" style={{ color: info(cat).color }}>
                        {info(cat).label}
                        <kbd className="font-mono text-[10px] text-[var(--shadow-subtle)]">{i + 1}</kbd>
                      </span>
                      <span className="mt-0.5 text-[11px] leading-snug text-[var(--shadow-subtle)]">{info(cat).hint}</span>
                    </button>
                  ),
                )}
              </div>
            </div>
          ) : null}

          {phase === "summary" ? (
            <div className="auth-step-forward">
              <p className="text-[14px] leading-relaxed text-[#cbd5e1]">
                {reviewed.length
                  ? `Thank you, ${username}. ${corrected ? `I've learned from ${corrected} correction${corrected === 1 ? "" : "s"}.` : "I read every one of those correctly."}`
                  : "Nothing was reviewed this time."}
              </p>
              <dl className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
                <StatTile label="Reviewed" value={reviewed.length} />
                <StatTile label="Right" value={correct} />
                <StatTile label="Corrected" value={corrected} />
                <StatTile label="Skipped" value={skipped} />
              </dl>
              <p className="mt-4 text-[12.5px] text-[var(--shadow-muted)]">
                {stats ? `${stats.total} labelled example${stats.total === 1 ? "" : "s"} saved for future training.` : null}
              </p>
            </div>
          ) : null}
        </div>

        <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-white/[0.06] px-6 py-4">
          {phase === "review" ? (
            <>
              <span className="font-mono text-[10.5px] uppercase tracking-[0.18em] text-[var(--shadow-subtle)]">Y right · 1–6 correct · S skip</span>
              <button type="button" onClick={() => void answer(null)} disabled={saving} className="h-9 cursor-pointer rounded-lg border border-white/[0.12] px-4 text-[13px] text-[#cbd5e1] transition-colors hover:bg-white/[0.05] disabled:opacity-50">
                Skip
              </button>
            </>
          ) : phase === "summary" ? (
            <>
              <button type="button" onClick={() => void exportDataset()} disabled={exporting || !stats?.total} className="h-9 cursor-pointer rounded-lg border border-white/[0.12] px-4 text-[13px] text-[#cbd5e1] transition-colors hover:bg-white/[0.05] disabled:cursor-not-allowed disabled:opacity-45">
                {exporting ? "Exporting…" : "Export dataset (.jsonl)"}
              </button>
              <div className="flex gap-2">
                <button type="button" onClick={() => void start()} disabled={!queries.length} className="h-9 cursor-pointer rounded-lg border border-white/[0.12] px-4 text-[13px] text-[#cbd5e1] transition-colors hover:bg-white/[0.05] disabled:opacity-45">
                  Run again
                </button>
                <button type="button" onClick={onClose} className="h-9 cursor-pointer rounded-lg bg-[var(--shadow-cyan)] px-4 text-[13px] font-semibold text-[#05070c] hover:bg-[#6ae9ff]">
                  Done
                </button>
              </div>
            </>
          ) : (
            <>
              <span className="text-[12px] text-[var(--shadow-subtle)]">Takes about a minute.</span>
              <button
                type="button"
                onClick={() => void start()}
                disabled={!queries.length || phase === "loading"}
                className="flex h-9 cursor-pointer items-center gap-2 rounded-lg bg-[var(--shadow-cyan)] px-4 text-[13px] font-semibold text-[#05070c] hover:bg-[#6ae9ff] disabled:cursor-not-allowed disabled:opacity-45"
              >
                {phase === "loading" ? <span className="size-3.5 animate-spin rounded-full border-2 border-current border-t-transparent" /> : null}
                Start simulation
              </button>
            </>
          )}
        </footer>
      </div>
    </div>
  );
});

function StatTile({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] px-3 py-2.5">
      <dt className="text-[11px] text-[var(--shadow-subtle)]">{label}</dt>
      <dd className="mt-0.5 font-mono text-[18px] text-white">{value}</dd>
    </div>
  );
}
