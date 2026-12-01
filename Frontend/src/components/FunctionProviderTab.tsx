/**
 * One Power Up tab per Shadow function (jarvis port): Query-Classifier,
 * Automation, Screen-Analysis, Realtime-Search.
 *
 * Each function keeps its own provider and model in config.json["functions"]
 * and its own key on the server in .env.local (FN_<FUNCTION>_API_KEY), so two
 * keys from the same provider (say Groq for automation and Groq for the
 * classifier) never overwrite each other. A function with no key of its own
 * falls back to the provider's shared key.
 */
import { apiError } from "../api";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { authHeaders } from "../auth";

export const FUNCTION_TABS = [
  { id: "classifier", label: "Query-Classifier", short: "Classifier", hint: "Local rules first; this provider only settles unsure turns." },
  { id: "automation", label: "Automation", short: "Automation", hint: "Turns requests quick commands miss into plain commands." },
  { id: "screen_analysis", label: "Screen-Analysis", short: "Screen", hint: "Reads your shared tab or screen. Gemini recommended." },
  { id: "realtime_search", label: "Realtime-Search", short: "Search", hint: "Tavily first, then DuckDuckGo, then Wikipedia." },
] as const;

export type FunctionTabId = (typeof FUNCTION_TABS)[number]["id"];

type FnState = {
  label: string;
  providers: string[];
  default_models: Record<string, string>;
  provider: string;
  model: string;
  has_key: boolean;
  has_own_key: boolean;
  realtime: boolean;
  tts: string;
  stt: string;
};

const KEY_URL: Record<string, string> = {
  gemini: "https://aistudio.google.com/apikey",
  groq: "https://console.groq.com/keys",
  cohere: "https://dashboard.cohere.com/api-keys",
  xkiro: "https://xkiro.com",
  openrouter: "https://openrouter.ai/keys",
  openai: "https://platform.openai.com/api-keys",
  tavily: "https://app.tavily.com",
};

const field =
  "w-full rounded-lg border border-[rgba(255,255,255,0.12)] bg-[#05070c] px-2.5 py-1.5 text-xs font-mono text-[#f0f6fc] outline-none focus:border-[#38e1ff]";

/** Pending, unsaved edits for one function. Lives in PowerUpModal so the
 *  footer "SAVE SETTINGS & KEYS" can persist every dirty function. */
export type FnDraft = Partial<{
  provider: string;
  model: string;
  api_key: string;
  realtime: boolean;
  tts: string;
  stt: string;
}>;

/** Small glowing green dot + "saved" shown next to a key slot that already
 *  holds a saved key. */
export function SavedBlip({ show, className = "" }: { show: boolean; className?: string }) {
  if (!show) return null;
  return (
    <span
      className={`inline-flex items-center gap-1 font-mono text-[9.5px] normal-case tracking-normal text-[#22c55e] ${className}`}
      title="A key is already saved on the server (.env.local) — paste a new one to replace it"
    >
      <span className="size-1.5 rounded-full bg-[#22c55e] shadow-[0_0_6px_2px_rgba(34,197,94,0.75)] animate-pulse" />
      saved
    </span>
  );
}

/** POST a function's merged settings. Used by the card and the modal footer. */
export async function saveFunctionSettings(fn: string, body: FnDraft) {
  const r = await fetch(`/api/functions/${fn}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw apiError(await r.json().catch(() => null), r.status);
  return r.json();
}

export function FunctionProviderTab({
  fn,
  draft = {},
  onDraft,
  reloadKey = 0,
  sharedKeyProviders = [],
  embedded = false,
  title,
  hint,
  children,
}: {
  fn: FunctionTabId;
  draft?: FnDraft;
  /** null = clear the draft (after a successful save) */
  onDraft?: (patch: FnDraft | null) => void;
  reloadKey?: number;
  /** Providers whose key + model are configured elsewhere in the same card
   *  (e.g. Cohere in the classifier card) — their fields are hidden here. */
  sharedKeyProviders?: string[];
  embedded?: boolean;
  title?: string;
  hint?: string;
  children?: ReactNode;
}) {
  const meta = FUNCTION_TABS.find((t) => t.id === fn)!;
  const [state, setState] = useState<FnState | null>(null);
  // Local fallback when no parent draft store is supplied.
  const [localDraft, setLocalDraft] = useState<FnDraft>({});
  const d = onDraft ? draft : localDraft;
  const patch = (p: FnDraft) => (onDraft ? onDraft({ ...draft, ...p }) : setLocalDraft((x) => ({ ...x, ...p })));
  const clear = () => (onDraft ? onDraft(null) : setLocalDraft({}));
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await fetch("/api/functions", { headers: authHeaders() });
      setState((await r.json()).functions[fn]);
    } catch {
      setMsg({ ok: false, text: "Couldn't load function settings." });
    }
  }, [fn]);

  useEffect(() => {
    setMsg(null);
    void load();
  }, [load, reloadKey]);

  const provider = d.provider ?? state?.provider ?? "";
  const model = d.model ?? state?.model ?? "";
  const key = d.api_key ?? "";
  const realtime = d.realtime ?? state?.realtime ?? false;
  const tts = d.tts ?? (state?.tts || "shadow");
  const stt = d.stt ?? (state?.stt || "shadow");
  const setProvider = (v: string) => patch({ provider: v, model: state?.default_models[v] || "" });
  const setModel = (v: string) => patch({ model: v });
  const setKey = (v: string) => patch({ api_key: v });
  const setRealtime = (v: boolean) => patch({ realtime: v });
  const setTts = (v: string) => patch({ tts: v });
  const setStt = (v: string) => patch({ stt: v });

  const save = async () => {
    setSaving(true);
    setMsg(null);
    try {
      await saveFunctionSettings(fn, { provider, model, api_key: key, realtime, tts, stt });
      clear();
      await load();
      setMsg({ ok: true, text: `${meta.label} saved. Keys stay on the server in .env.local.` });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : "Save failed." });
    } finally {
      setSaving(false);
    }
  };

  if (!state) {
    return (
      <div className="flex items-center justify-center py-12">
        <span className="size-6 rounded-full border-2 border-[#38e1ff] border-t-transparent animate-spin" />
      </div>
    );
  }

  const isLocal = provider === "local";
  const isScreen = fn === "screen_analysis";
  const isShared = sharedKeyProviders.includes(provider);
  const dirty = Object.keys(d).length > 0;

  return (
    <div
      className={
        embedded
          ? "space-y-3 border-t border-[rgba(255,255,255,0.08)] pt-3"
          : "space-y-3 rounded-xl border border-[rgba(255,255,255,0.08)] bg-[rgba(255,255,255,0.02)] p-3.5"
      }
    >
      {children}
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="font-mono text-xs font-semibold text-[#f0f6fc]">
            {title ?? meta.label}
            {dirty && <span className="ml-2 font-mono text-[9.5px] text-[#f59e0b]">● unsaved</span>}
          </div>
          <p className="mt-0.5 text-[11.5px] text-[#8ea3b5]">{hint ?? meta.hint}</p>
        </div>
        <span
          className={`shrink-0 rounded-full px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider ${
            state.has_key ? "bg-[rgba(34,197,94,0.12)] text-[#22c55e]" : "bg-[rgba(245,158,11,0.12)] text-[#f59e0b]"
          }`}
        >
          {state.has_key ? (state.has_own_key ? "own key" : isLocal ? "local" : "shared key") : "key waiting"}
        </span>
      </div>

      <label className="block space-y-1">
        <span className="font-mono text-[10.5px] uppercase tracking-wider text-[#8ea3b5]">Provider</span>
        <select
          className={field}
          value={provider}
          onChange={(e) => setProvider(e.target.value)}
        >
          {state.providers.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
      </label>

      {isShared && (
        <p className="font-mono text-[10.5px] text-[#8ea3b5]">
          Uses the {provider} key and model configured above.
        </p>
      )}

      {!isLocal && !isShared && (
        <>
          <label className="block space-y-1">
            <span className="font-mono text-[10.5px] uppercase tracking-wider text-[#8ea3b5]">Model</span>
            <input className={field} value={model} onChange={(e) => setModel(e.target.value)} placeholder={state.default_models[provider] || "model id"} />
          </label>
          <label className="block space-y-1">
            <span className="flex items-center justify-between font-mono text-[10.5px] uppercase tracking-wider text-[#8ea3b5]">
              <span className="flex items-center gap-2">
                API key for this function only
                <SavedBlip show={state.has_own_key} />
              </span>
              {KEY_URL[provider] && (
                <a href={KEY_URL[provider]} target="_blank" rel="noreferrer" className="normal-case tracking-normal text-[#38e1ff] hover:underline">
                  get key
                </a>
              )}
            </span>
            <input
              className={field}
              type="password"
              autoComplete="off"
              value={key}
              onChange={(e) => setKey(e.target.value)}
              placeholder={state.has_own_key ? "•••••• saved — paste a new key to replace" : "blank = use the shared provider key"}
            />
          </label>
        </>
      )}

      {isScreen && (
        <div className="space-y-2 rounded-lg border border-[rgba(251,191,36,0.2)] bg-[rgba(251,191,36,0.04)] p-2.5">
          <label className="flex items-center justify-between gap-3 cursor-pointer">
            <span className="text-xs text-[#f0f6fc]">
              Realtime
              <span className="block text-[11px] text-[#8ea3b5]">Stream a frame every second while sharing.</span>
            </span>
            <input type="checkbox" checked={realtime} onChange={(e) => setRealtime(e.target.checked)} className="size-4 accent-[#fbbf24]" />
          </label>
          {realtime && (
            <div className="grid grid-cols-2 gap-2">
              {[
                ["Voice in (STT)", stt, setStt],
                ["Voice out (TTS)", tts, setTts],
              ].map(([label, val, set]) => (
                <label key={label as string} className="block space-y-1">
                  <span className="font-mono text-[10px] uppercase tracking-wider text-[#8ea3b5]">{label as string}</span>
                  <select className={field} value={val as string} onChange={(e) => (set as (v: string) => void)(e.target.value)}>
                    <option value="shadow">Shadow</option>
                    <option value="gemini">Gemini Live (saved, not wired yet)</option>
                  </select>
                </label>
              ))}
            </div>
          )}
        </div>
      )}

      {msg && <div className={`text-xs ${msg.ok ? "text-[#22c55e]" : "text-[#ef4444]"}`}>{msg.text}</div>}

      <button
        type="button"
        onClick={() => void save()}
        disabled={saving}
        className="w-full rounded-lg bg-[#38e1ff] py-1.5 font-mono text-xs font-semibold text-[#05070c] transition-all hover:brightness-110 disabled:opacity-50 cursor-pointer"
      >
        {saving ? "Saving…" : `Save ${meta.label}`}
      </button>
    </div>
  );
}
