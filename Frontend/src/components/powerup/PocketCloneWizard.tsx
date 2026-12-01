import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { api, apiRequest, resolvePlayableUrl } from "../../api";
import { AppError, ERROR_MESSAGES, friendlyMessage, type ErrorCode } from "../../lib/errors";

/* -------------------------------------------------------------------------- */
/* API: NLUI/Vocal Synthesis Engine — TTS/pocket_clone_api.py                 */
/* -------------------------------------------------------------------------- */

export const CLONE_VOICE_ID = "pocket:clone";
const TOKEN_URL = "https://huggingface.co/settings/tokens";
const MAX_WAV_BYTES = 25 * 1024 * 1024;

interface ReferenceInfo {
  name: string;
  bytes: number;
  seconds: number;
}

export interface CloneStatus {
  package_installed: boolean;
  reference: ReferenceInfo | null;
  consent: boolean;
  weights_installed: boolean;
  token_saved: boolean;
  voice_ready: boolean;
  voice_active: boolean;
  download: { status: string; progress: number; code: string | null } | null;
  voice_id: string;
  license_url: string;
}

type AccessState = "installed" | "ok" | "needs_token" | "invalid_token" | "needs_license" | "network";

const BASE = "/api/tts/pocket/clone";

export const pocketCloneApi = {
  status: () => apiRequest<CloneStatus>(`${BASE}/status`),
  upload: (file: File) => {
    const body = new FormData();
    body.append("file", file, file.name);
    return apiRequest<{ ok: true; reference: ReferenceInfo }>(`${BASE}/upload`, { method: "POST", body });
  },
  access: () => apiRequest<{ state: AccessState; license_url: string }>(`${BASE}/access`),
  download: () => apiRequest<{ ok: true; state: "installed" | "downloading" }>(`${BASE}/download`, { method: "POST" }),
  clone: (consent: boolean) =>
    apiRequest<{ ok: true; voiceId: string; label: string; status: CloneStatus }>(`${BASE}/clone`, {
      method: "POST",
      body: JSON.stringify({ consent, use: true }),
    }),
};

/* -------------------------------------------------------------------------- */
/* UI                                                                         */
/* -------------------------------------------------------------------------- */

type Step = 1 | 2 | 3;
const STEPS: Array<{ id: Step; label: string }> = [
  { id: 1, label: "Recording" },
  { id: 2, label: "Model" },
  { id: 3, label: "Clone" },
];

const BTN_PRIMARY =
  "inline-flex items-center justify-center gap-1.5 rounded-lg bg-[#38e1ff] px-3 py-1.5 font-mono text-[11px] font-bold uppercase tracking-wider text-[#04121a] transition hover:bg-[#7eeaff] disabled:cursor-not-allowed disabled:opacity-50";
const BTN_GHOST =
  "inline-flex items-center justify-center gap-1.5 rounded-lg border border-[rgba(56,189,248,0.3)] px-3 py-1.5 font-mono text-[11px] uppercase tracking-wider text-[#9fd8ea] transition hover:border-[#38e1ff] hover:text-[#e8f1f7] disabled:cursor-not-allowed disabled:opacity-50";
const LINK = "text-[#38e1ff] underline decoration-[rgba(56,225,255,0.4)] underline-offset-2 hover:decoration-[#38e1ff]";

function formatBytes(bytes: number): string {
  return bytes >= 1024 * 1024 ? `${(bytes / (1024 * 1024)).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function Notice({ tone, children }: { tone: "error" | "ok" | "info"; children: ReactNode }) {
  const styles = {
    error: "border-[rgba(239,68,68,0.4)] bg-[rgba(239,68,68,0.1)] text-[#fca5a5]",
    ok: "border-[rgba(34,197,94,0.4)] bg-[rgba(34,197,94,0.1)] text-[#86efac]",
    info: "border-[rgba(56,189,248,0.25)] bg-[rgba(56,189,248,0.06)] text-[#9fb4c6]",
  }[tone];
  return (
    <div className={`rounded-lg border px-2.5 py-1.5 text-[11px] leading-relaxed ${styles}`} role={tone === "error" ? "alert" : "status"}>
      {children}
    </div>
  );
}

function ErrorNotice({ error }: { error: unknown }) {
  const appError = error instanceof AppError ? error : null;
  return (
    <Notice tone="error">
      {appError ? <span className="font-semibold">{appError.title}. </span> : null}
      {friendlyMessage(error, "tts")}
    </Notice>
  );
}

function Stepper({ step, done }: { step: Step; done: (s: Step) => boolean }) {
  return (
    <ol className="flex items-center gap-1.5" aria-label="Voice cloning steps">
      {STEPS.map((s, index) => {
        const current = s.id === step;
        const complete = done(s.id) && !current;
        return (
          <li key={s.id} className="flex items-center gap-1.5" aria-current={current ? "step" : undefined}>
            {index > 0 ? <span className="h-px w-4 bg-[rgba(56,189,248,0.2)]" aria-hidden /> : null}
            <span
              className={`flex size-4 items-center justify-center rounded-full font-mono text-[9px] font-bold ${
                current
                  ? "bg-[#38e1ff] text-[#04121a]"
                  : complete
                    ? "bg-[rgba(34,197,94,0.2)] text-[#22c55e]"
                    : "border border-[rgba(56,189,248,0.25)] text-[#5d6f80]"
              }`}
            >
              {complete ? "\u2713" : s.id}
            </span>
            <span className={`font-mono text-[10px] uppercase tracking-wider ${current ? "text-[#e8f1f7]" : "text-[#5d6f80]"}`}>
              {s.label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

/**
 * Power Up → Pocket-TTS → Clone a voice.
 *
 * 1. Recording: upload a .wav (saved in the project root on the server).
 * 2. Model: the gated kyutai/pocket-tts cloning weights. Asks for a Hugging
 *    Face token when needed and sends the owner to the licence page when the
 *    account has not accepted it yet; otherwise downloads straight away.
 * 3. Clone: with the owner's permission confirmed, builds the voice and makes
 *    it Shadow's voice.
 */
export function PocketCloneWizard({ onClose, onCloned }: { onClose: () => void; onCloned: () => void }) {
  const [status, setStatus] = useState<CloneStatus | null>(null);
  const [step, setStep] = useState<Step>(1);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<string | null>("load");
  const fileInput = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);

  // Step 2
  const [access, setAccess] = useState<{ state: AccessState; license_url: string } | null>(null);
  const [token, setToken] = useState("");
  const [progress, setProgress] = useState<number | null>(null);
  const pollTimer = useRef<number | null>(null);

  // Step 3
  const [consent, setConsent] = useState(false);
  const [cloned, setCloned] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const refresh = useCallback(async () => {
    const next = await pocketCloneApi.status();
    setStatus(next);
    return next;
  }, []);

  useEffect(() => {
    let active = true;
    pocketCloneApi
      .status()
      .then((next) => {
        if (!active) return;
        setStatus(next);
        setConsent(next.consent);
        if (next.download?.status === "downloading") {
          setStep(2);
          setProgress(next.download.progress);
        } else if (next.reference && next.weights_installed) setStep(3);
        else if (next.reference) setStep(2);
      })
      .catch((err) => active && setError(err))
      .finally(() => active && setBusy(null));
    return () => {
      active = false;
      if (pollTimer.current) window.clearTimeout(pollTimer.current);
      audioRef.current?.pause();
    };
  }, []);

  /* -- step 1: recording -------------------------------------------------- */

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setError(null);
    if (!/\.wav$/i.test(file.name)) return setError(new AppError("wav_required"));
    if (file.size > MAX_WAV_BYTES) return setError(new AppError("wav_too_large"));
    setBusy("upload");
    try {
      await pocketCloneApi.upload(file);
      await refresh();
      setConsent(false);
      setCloned(false);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
      if (fileInput.current) fileInput.current.value = "";
    }
  };

  /* -- step 2: model ------------------------------------------------------ */

  const checkAccess = useCallback(async () => {
    setError(null);
    setBusy("access");
    try {
      const next = await pocketCloneApi.access();
      setAccess(next);
      if (next.state === "invalid_token") setError(new AppError("hf_token_invalid"));
      if (next.state === "network") setError(new AppError("hf_unreachable"));
      return next;
    } catch (err) {
      setError(err);
      return null;
    } finally {
      setBusy(null);
    }
  }, []);

  const poll = useCallback(() => {
    pollTimer.current = window.setTimeout(async () => {
      pollTimer.current = null;
      try {
        const next = await refresh();
        const dl = next.download;
        if (next.weights_installed && dl?.status !== "downloading") {
          setProgress(null);
          setAccess({ state: "installed", license_url: next.license_url });
          return;
        }
        if (dl?.status === "failed") {
          setProgress(null);
          const code = dl.code && dl.code in ERROR_MESSAGES ? (dl.code as ErrorCode) : "download_failed";
          setError(new AppError(code));
          if (dl.code === "hf_license_required" || dl.code === "hf_token_invalid") void checkAccess();
          return;
        }
        setProgress(dl?.progress ?? 1);
        poll();
      } catch (err) {
        setProgress(null);
        setError(err);
      }
    }, 1000);
  }, [refresh, checkAccess]);

  // Entering step 2: read the server's state afresh (the model may have been
  // installed meanwhile), then resume a running download, skip ahead when
  // installed, or check access to the gated model.
  useEffect(() => {
    if (step !== 2) return;
    let active = true;
    refresh()
      .then((next) => {
        if (!active) return;
        if (next.download?.status === "downloading") {
          setProgress(next.download.progress);
          if (!pollTimer.current) poll();
        } else if (next.weights_installed) {
          setAccess({ state: "installed", license_url: next.license_url });
        } else {
          void checkAccess();
        }
      })
      .catch((err) => active && setError(err));
    return () => {
      active = false;
    };
  }, [step, refresh, poll, checkAccess]);

  const saveToken = async () => {
    const value = token.trim();
    if (!value) return;
    setError(null);
    setBusy("token");
    try {
      await api.saveCredentials({ huggingface: value });
      setToken("");
      await refresh();
    } catch (err) {
      setError(err);
      setBusy(null);
      return;
    }
    setBusy(null);
    await checkAccess();
  };

  const startDownload = async () => {
    setError(null);
    setBusy("download");
    try {
      const res = await pocketCloneApi.download();
      if (res.state === "installed") {
        await refresh();
        setAccess({ state: "installed", license_url: access?.license_url ?? "" });
      } else {
        setProgress(1);
        poll();
      }
    } catch (err) {
      setError(err);
      // A refusal (token or licence) moves the panel to the matching prompt.
      void pocketCloneApi.access().then(setAccess).catch(() => {});
    } finally {
      setBusy(null);
    }
  };

  /* -- step 3: clone ------------------------------------------------------ */

  const clone = async () => {
    setError(null);
    setBusy("clone");
    try {
      const res = await pocketCloneApi.clone(consent);
      setStatus(res.status);
      setCloned(true);
      onCloned();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
    }
  };

  const playSample = async () => {
    setError(null);
    setBusy("sample");
    try {
      const res = await api.synthesize({
        provider: "pocket-tts",
        voice: CLONE_VOICE_ID,
        text: "Hello. This is my cloned voice, speaking through Shadow.",
      });
      audioRef.current?.pause();
      const audio = new Audio(await resolvePlayableUrl(res.render.url));
      audioRef.current = audio;
      await audio.play();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
    }
  };

  /* -- render ------------------------------------------------------------- */

  const reference = status?.reference ?? null;
  const installed = Boolean(status?.weights_installed);
  const done = (s: Step) => (s === 1 ? Boolean(reference) : s === 2 ? installed : cloned || Boolean(status?.voice_ready));
  const downloading = progress !== null;

  return (
    <section
      className="mt-3 rounded-xl border border-[rgba(56,189,248,0.22)] bg-[#081019] p-3"
      aria-label="Clone a voice with Pocket-TTS"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="font-mono text-[11px] font-bold uppercase tracking-wider text-[#f0f6fc]">Clone a voice</h3>
          <p className="text-[10px] text-[#5d6f80]">Runs on this computer. The recording stays in the Shadow folder.</p>
        </div>
        <button type="button" onClick={onClose} className="font-mono text-[10px] uppercase tracking-wider text-[#8ea3b5] hover:text-[#e8f1f7]">
          Close
        </button>
      </div>

      <div className="mt-3">
        <Stepper step={step} done={done} />
      </div>

      <div className="mt-3 flex flex-col gap-2.5">
        {busy === "load" ? <p className="text-[11px] text-[#8ea3b5]">Checking voice cloning…</p> : null}

        {/* 1. Recording -------------------------------------------------- */}
        {busy !== "load" && step === 1 && (
          <>
            <p className="text-[11px] leading-relaxed text-[#9fb4c6]">
              Upload a WAV recording of the voice to clone. Any file name works; it is saved in the Shadow folder.
            </p>
            <button
              type="button"
              onClick={() => fileInput.current?.click()}
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragging(false);
                void upload(e.dataTransfer.files?.[0]);
              }}
              disabled={busy !== null}
              className={`flex flex-col items-center justify-center gap-1 rounded-lg border border-dashed px-3 py-4 text-center transition disabled:opacity-60 ${
                dragging ? "border-[#38e1ff] bg-[rgba(56,225,255,0.08)]" : "border-[rgba(56,189,248,0.3)] bg-[#070b12] hover:border-[#38e1ff]"
              }`}
            >
              <span className="font-mono text-[11px] font-bold uppercase tracking-wider text-[#e8f1f7]">
                {busy === "upload" ? "Uploading…" : reference ? "Replace recording" : "Choose a .wav file"}
              </span>
              <span className="text-[10px] text-[#5d6f80]">or drop it here · WAV only · up to 25 MB</span>
            </button>
            <input
              ref={fileInput}
              type="file"
              accept=".wav,audio/wav,audio/x-wav,audio/wave"
              className="hidden"
              onChange={(e) => void upload(e.target.files?.[0])}
            />
            {reference ? (
              <div className="flex items-center justify-between gap-2 rounded-lg border border-[rgba(34,197,94,0.3)] bg-[rgba(34,197,94,0.06)] px-2.5 py-1.5">
                <span className="truncate font-mono text-[11px] text-[#e8f1f7]" title={reference.name}>
                  {reference.name}
                </span>
                <span className="shrink-0 font-mono text-[10px] text-[#86efac]">
                  {reference.seconds.toFixed(1)} s · {formatBytes(reference.bytes)}
                </span>
              </div>
            ) : null}
            <ul className="list-disc space-y-0.5 pl-4 text-[10px] leading-relaxed text-[#718498]">
              <li>10 to 30 seconds of one person speaking naturally.</li>
              <li>A quiet room: no music, echo or other voices.</li>
            </ul>
          </>
        )}

        {/* 2. Model ------------------------------------------------------ */}
        {busy !== "load" && step === 2 && (
          <>
            {installed && !downloading ? (
              <Notice tone="ok">The voice-cloning model is installed.</Notice>
            ) : downloading ? (
              <div className="flex flex-col gap-1.5" role="status" aria-live="polite">
                <div className="flex items-center justify-between font-mono text-[10px] text-[#9fb4c6]">
                  <span>Downloading the voice-cloning model…</span>
                  <span>{progress}%</span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-[#0f1b2a]">
                  <div className="h-full rounded-full bg-[#38e1ff] transition-[width] duration-500" style={{ width: `${progress}%` }} />
                </div>
                <p className="text-[10px] text-[#5d6f80]">You can close this panel; the download continues on the server.</p>
              </div>
            ) : busy === "access" && !access ? (
              <p className="text-[11px] text-[#8ea3b5]">Checking access to the model on Hugging Face…</p>
            ) : access?.state === "needs_token" || access?.state === "invalid_token" ? (
              <form
                className="flex flex-col gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  void saveToken();
                }}
              >
                <p className="text-[11px] leading-relaxed text-[#9fb4c6]">
                  The voice-cloning model is hosted on Hugging Face and needs a free account token.{" "}
                  <a href={TOKEN_URL} target="_blank" rel="noreferrer" className={LINK}>
                    Create a Read token
                  </a>{" "}
                  and paste it here. It is stored on the server only, as HF_TOKEN in .env.local.
                </p>
                <input
                  type="password"
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                  placeholder="hf_..."
                  aria-label="Hugging Face token"
                  className="w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1.5 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                />
                <div>
                  <button type="submit" className={BTN_PRIMARY} disabled={!token.trim() || busy !== null}>
                    {busy === "token" ? "Saving…" : busy === "access" ? "Checking…" : "Save token and continue"}
                  </button>
                </div>
              </form>
            ) : access?.state === "needs_license" ? (
              <div className="flex flex-col gap-2">
                <p className="text-[11px] leading-relaxed text-[#9fb4c6]">
                  Kyutai asks every user to accept the Pocket TTS licence before downloading the voice-cloning model. Open
                  the model page, sign in with the account that owns your token, and accept the terms.
                </p>
                <div className="flex flex-wrap gap-2">
                  <a href={access.license_url} target="_blank" rel="noreferrer" className={BTN_PRIMARY}>
                    Open the licence page
                  </a>
                  <button type="button" className={BTN_GHOST} onClick={() => void checkAccess()} disabled={busy !== null}>
                    {busy === "access" ? "Checking…" : "I've accepted it, continue"}
                  </button>
                </div>
              </div>
            ) : access?.state === "ok" ? (
              <div className="flex flex-col gap-2">
                <p className="text-[11px] leading-relaxed text-[#9fb4c6]">
                  Your Hugging Face account has access. Download the voice-cloning model into Models/pockettts.
                </p>
                <div>
                  <button type="button" className={BTN_PRIMARY} onClick={() => void startDownload()} disabled={busy !== null}>
                    {busy === "download" ? "Starting…" : "Download the model"}
                  </button>
                </div>
              </div>
            ) : access?.state === "network" ? (
              <div>
                <button type="button" className={BTN_GHOST} onClick={() => void checkAccess()} disabled={busy !== null}>
                  Try again
                </button>
              </div>
            ) : null}
          </>
        )}

        {/* 3. Clone ------------------------------------------------------ */}
        {busy !== "load" && step === 3 && (
          <>
            {cloned ? (
              <>
                <Notice tone="ok">Shadow now speaks with your cloned voice. Pick another voice above at any time.</Notice>
                <div className="flex flex-wrap gap-2">
                  <button type="button" className={BTN_PRIMARY} onClick={() => void playSample()} disabled={busy !== null}>
                    {busy === "sample" ? "Rendering…" : "Play a sample"}
                  </button>
                  <button type="button" className={BTN_GHOST} onClick={onClose}>
                    Done
                  </button>
                </div>
              </>
            ) : (
              <>
                {reference ? (
                  <p className="text-[11px] text-[#9fb4c6]">
                    Recording: <span className="font-mono text-[#e8f1f7]">{reference.name}</span>
                  </p>
                ) : null}
                {status && !status.package_installed ? <ErrorNotice error={new AppError("pocket_tts_missing")} /> : null}
                <label className="flex cursor-pointer items-start gap-2 text-[11px] leading-relaxed text-[#c9d6e2]">
                  <input
                    type="checkbox"
                    checked={consent}
                    onChange={(e) => setConsent(e.target.checked)}
                    className="mt-0.5 size-3.5 accent-[#38e1ff]"
                  />
                  <span>This is my voice, or I have the speaker's permission to clone it.</span>
                </label>
                <div>
                  <button
                    type="button"
                    className={BTN_PRIMARY}
                    onClick={() => void clone()}
                    disabled={!consent || busy !== null || !status?.package_installed}
                  >
                    {busy === "clone" ? "Cloning… this can take a minute" : "Clone the voice"}
                  </button>
                </div>
              </>
            )}
          </>
        )}

        {error ? <ErrorNotice error={error} /> : null}

        {/* Navigation ----------------------------------------------------- */}
        {busy !== "load" && !cloned && (
          <div className="flex items-center justify-between gap-2 border-t border-[rgba(56,189,248,0.1)] pt-2.5">
            <button
              type="button"
              className={BTN_GHOST}
              onClick={() => {
                setError(null);
                setStep((s) => (s > 1 ? ((s - 1) as Step) : s));
              }}
              disabled={step === 1 || busy !== null}
            >
              Back
            </button>
            {step < 3 ? (
              <button
                type="button"
                className={BTN_PRIMARY}
                onClick={() => {
                  setError(null);
                  setStep((s) => (s + 1) as Step);
                }}
                disabled={busy !== null || (step === 1 ? !reference : !installed || downloading)}
              >
                Continue
              </button>
            ) : null}
          </div>
        )}
      </div>
    </section>
  );
}
