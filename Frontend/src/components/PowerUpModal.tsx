import { useState, useEffect, useRef, useCallback } from "react";
import {
  FUNCTION_TABS,
  FunctionProviderTab,
  SavedBlip,
  saveFunctionSettings,
  type FnDraft,
  type FunctionTabId,
} from "./FunctionProviderTab";
import {
  api,
  NexusProviderInfo,
  type QueryClassificationStatus,
  type QueryClassificationTest,
  type Voice,
} from "../api";
import { authHeaders } from "../auth";
import { useAuth } from "../auth/AuthProvider";
import { powerupApi } from "../setup/setupApi";
import { friendlyMessage } from "../lib/errors";
import ModelDownloadModal from "./ModelDownloadModal";
import { SignInTab } from "./powerup/SignInTab";
import { SystemPromptTab } from "./powerup/SystemPromptTab";
import { CLONE_VOICE_ID, PocketCloneWizard } from "./powerup/PocketCloneWizard";
import { VoiceChooserModal } from "./VoiceChooserModal";

export interface CredentialItem {
  id: string;
  name: string;
  env_var: string;
  description: string;
  configured: boolean;
  masked: string;
  get_key_url: string;
  tag: string;
  category?: "stt" | "tts" | "nexus";
}

interface ModelStatusItem {
  name: string;
  provider: string;
  category: "stt" | "tts";
  description: string;
  installed: boolean;
  ready: boolean;
  local_path: string;
  instruction: string;
}

interface PowerUpModalProps {
  open: boolean;
  onClose: () => void;
  onSaved?: () => void;
  onSelectTtsProvider?: (providerId: string) => void;
  onSelectTtsVoice?: (providerId: string, voiceId: string) => void;
}

// Custom Toggle Switch
// Off: Dark grey pill (#2c3138), white circle knob on left
// On: Vibrant blue pill (#2563eb), white circle knob on right
export function ToggleSwitch({
  checked,
  onChange,
  disabled = false,
  title,
}: {
  checked: boolean;
  onChange: (val: boolean) => void;
  disabled?: boolean;
  title?: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      title={title}
      disabled={disabled}
      onClick={(e) => {
        e.stopPropagation();
        if (!disabled) onChange(!checked);
      }}
      className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full transition-colors duration-200 ease-in-out focus:outline-none select-none ${
        checked ? "bg-[#2563eb]" : "bg-[#2c3138]"
      } ${disabled ? "opacity-40 cursor-not-allowed" : "hover:brightness-110 active:scale-95"}`}
    >
      <span
        className={`pointer-events-none inline-block size-4 transform rounded-full bg-white shadow-md ring-0 transition duration-200 ease-in-out ${
          checked ? "translate-x-[18px]" : "translate-x-0.5"
        }`}
      />
    </button>
  );
}

export function PowerUpButton({
  waitingCount,
  onClick,
  className = "",
}: {
  waitingCount: number;
  onClick: () => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label="Provider settings and API credentials"
      title="Configure online API keys and providers"
      className={`inline-flex items-center gap-2 h-[34px] px-2.5 sm:px-3.5 rounded-lg border border-[rgba(56,189,248,0.35)] bg-[#070e17]/95 hover:bg-[#0c1827] hover:border-[#38e1ff] shadow-[0_0_12px_rgba(0,0,0,0.6)] hover:shadow-[0_0_18px_rgba(56,225,255,0.35)] transition-all duration-200 cursor-pointer active:scale-95 select-none shrink-0 ${className}`}
    >
      <svg
        className="size-3.5 text-[#38e1ff] shrink-0 drop-shadow-[0_0_6px_rgba(56,225,255,0.8)]"
        viewBox="0 0 24 24"
        fill="currentColor"
      >
        <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z" />
      </svg>
      <span className="font-mono text-[11px] font-semibold tracking-wider text-[#d3e5f5] whitespace-nowrap hidden sm:inline">
        {waitingCount > 0 ? `POWER UP · ${waitingCount} KEYS WAITING` : "POWER UP · ALL ACTIVE"}
      </span>
      <span className="font-mono text-[11px] font-semibold tracking-wider text-[#d3e5f5] whitespace-nowrap inline sm:hidden">
        {waitingCount > 0 ? `${waitingCount}` : "✓"}
      </span>
    </button>
  );
}

type TabType = "stt" | "tts" | "nexus" | FunctionTabId | "signin" | "persona";

const STT_PROVIDERS = [
  { id: "realtimestt", name: "Offline (RealtimeSTT)" },
  { id: "groq-stt", name: "Groq STT" },
  { id: "gemini-stt", name: "Gemini STT" },
];
const TTS_PROVIDERS = [
  { id: "edge-tts", name: "Edge-TTS" },
  { id: "piper", name: "Piper" },
  { id: "pocket-tts", name: "Pocket-TTS" },
  { id: "elevenlabs", name: "ElevenLabs" },
  { id: "gemini", name: "Gemini TTS" },
];
/** Providers that need no API key. */
const KEYLESS = new Set(["realtimestt", "edge-tts", "piper", "pocket-tts", "ollama", "local"]);

/** Lucide icon paths (inline so no extra dependency is needed). */
const ICONS: Record<string, string[]> = {
  stt: ["M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z", "M19 10v2a7 7 0 0 1-14 0v-2", "M12 19v3"],
  tts: ["M11 4.7a.7.7 0 0 0-1.2-.5L6.4 7.6A1.4 1.4 0 0 1 5.4 8H3a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2.4a1.4 1.4 0 0 1 1 .4l3.4 3.4a.7.7 0 0 0 1.2-.5Z", "M16 9a5 5 0 0 1 0 6", "M19.4 18.4a9 9 0 0 0 0-12.8"],
  nexus: ["M12 5a3 3 0 1 0-6 .1 4 4 0 0 0-2.5 5.8 4 4 0 0 0 .6 6.6A4 4 0 1 0 12 18Z", "M12 5a3 3 0 1 1 6 .1 4 4 0 0 1 2.5 5.8 4 4 0 0 1-.6 6.6A4 4 0 1 1 12 18Z", "M12 5v13"],
  classifier: ["M3 6h18", "M7 12h10", "M10 18h4"],
  automation: ["M13 2 3 14h9l-1 8 10-12h-9l1-8z"],
  screen_analysis: ["M2 3h20v14H2z", "M8 21h8", "M12 17v4"],
  realtime_search: ["M11 11m-8 0a8 8 0 1 0 16 0a8 8 0 1 0-16 0", "m21 21-4.3-4.3"],
  signin: ["M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4", "M10 17l5-5-5-5", "M15 12H3"],
  persona: ["M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z", "M8 9h8", "M8 13h5"],
};
function TabIcon({ id }: { id: string }) {
  return (
    <svg viewBox="0 0 24 24" className="size-4 shrink-0" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      {(ICONS[id] || ICONS.automation).map((d, i) => (
        <path key={i} d={d} />
      ))}
    </svg>
  );
}

/** Automation-style PROVIDER dropdown: picks which provider's details show. */
function providerPicker(
  value: string,
  onChange: (v: string) => void,
  options: { id: string; name: string }[],
  active: string,
) {
  return (
    <label className="block space-y-1">
      <span className="font-mono text-[10.5px] uppercase tracking-wider text-[#8ea3b5]">Provider</span>
      <select
        className="w-full rounded-lg border border-[rgba(255,255,255,0.12)] bg-[#05070c] px-2.5 py-1.5 text-xs font-mono text-[#f0f6fc] outline-none focus:border-[#38e1ff]"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        {options.map((o) => (
          <option key={o.id} value={o.id}>
            {o.name}
            {o.id === active ? "  ● active" : ""}
          </option>
        ))}
      </select>
    </label>
  );
}

export default function PowerUpModal({
  open,
  onClose,
  onSaved,
  onSelectTtsProvider,
  onSelectTtsVoice,
}: PowerUpModalProps) {
  const auth = useAuth();
  const [activeTab, setActiveTab] = useState<TabType>("stt");
  // System prompt size for its tab card (the tab itself loads the text).
  const [promptChars, setPromptChars] = useState<number | null>(null);
  const [credentials, setCredentials] = useState<CredentialItem[]>([]);
  const [inputValues, setInputValues] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");
  // Pending (unsaved) edits for every function tab, keyed by function id.
  // The footer save persists all of them; tabs reload via fnReload.
  const [fnDrafts, setFnDrafts] = useState<Partial<Record<FunctionTabId, FnDraft>>>({});
  const [fnReload, setFnReload] = useState(0);
  // Window controls
  const [minimized, setMinimized] = useState(false);
  const [maximized, setMaximized] = useState(false);
  // Combined offline-STT installer progress
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [sttInstall, setSttInstall] = useState<{ running: boolean; label: string } | null>(null);
  const [successMsg, setSuccessMsg] = useState("");
  const [voiceChooserOpen, setVoiceChooserOpen] = useState(false);

  // Offline model statuses & live download percentages
  const [modelStatuses, setModelStatuses] = useState<ModelStatusItem[]>([]);
  const [downloadProgress, setDownloadProgress] = useState<
    Record<string, { status: string; progress: number; message: string; error?: string }>
  >({});
  const progressPollRef = useRef<number | null>(null);

  // Download confirmation modal state
  const [confirmModal, setConfirmModal] = useState<{
    open: boolean;
    provider: string;
    modelName: string;
    sizeEstimate?: string;
  }>({
    open: false,
    provider: "",
    modelName: "",
    sizeEstimate: "",
  });

  // Active providers
  const [activeSttProvider, setActiveSttProvider] = useState<string>("realtimestt");
  const [activeTtsProvider, setActiveTtsProvider] = useState<string>("edge-tts");
  const [activeNexusProvider, setActiveNexusProvider] = useState<string>("ollama");

  // Nexus State
  const [nexusProviders, setNexusProviders] = useState<NexusProviderInfo[]>([]);
  const [nexusDraftModels, setNexusDraftModels] = useState<Record<string, string>>({});
  const [nexusDiscoveredModels, setNexusDiscoveredModels] = useState<Record<string, string[]>>({});
  const [nexusAdvisories, setNexusAdvisories] = useState<Record<string, string>>({});

  // ---- Query classifier (separate from the brain) ------------------------
  const [qcStatus, setQcStatus] = useState<QueryClassificationStatus | null>(null);
  const [qcModelDraft, setQcModelDraft] = useState<string>("");
  const [qcTestQuery, setQcTestQuery] = useState(
    "open chrome and tell me about mahatma gandhi",
  );
  const [qcTest, setQcTest] = useState<QueryClassificationTest | null>(null);
  const [qcBusy, setQcBusy] = useState(false);
  const [qcMsg, setQcMsg] = useState<string>("");

  // ElevenLabs TTS State
  const [elevenLabsVoiceId, setElevenLabsVoiceId] = useState("nPczCjzI2devNBz1zQrb");

  // Inline voice bars (Edge-TTS / ElevenLabs / Piper / Pocket-TTS)
  const [edgeVoices, setEdgeVoices] = useState<Voice[]>([]);
  const [edgeVoice, setEdgeVoice] = useState("");
  const [elevenVoices, setElevenVoices] = useState<Voice[]>([]);
  const [piperVoices, setPiperVoices] = useState<Voice[]>([]);
  const [piperVoice, setPiperVoice] = useState("");
  const [pocketVoices, setPocketVoices] = useState<Voice[]>([]);
  const [pocketVoice, setPocketVoice] = useState("pocket:stuart_bell");
  const [cloneOpen, setCloneOpen] = useState(false);

  // Groq STT State
  const [groqSttModel, setGroqSttModel] = useState("whisper-large-v3");
  const [groqSttValidationMsg, setGroqSttValidationMsg] = useState<string | null>(null);

  // Provider dropdown per tab: which provider's details are shown. Purely a
  // view choice — activating is still the toggle inside the details.
  const [sttView, setSttView] = useState("realtimestt");
  const [ttsView, setTtsView] = useState("edge-tts");
  const [nexusView, setNexusView] = useState("ollama");
  useEffect(() => setSttView(activeSttProvider), [activeSttProvider]);
  useEffect(() => setTtsView(activeTtsProvider), [activeTtsProvider]);
  useEffect(() => setNexusView(activeNexusProvider), [activeNexusProvider]);
  // Function summaries for the tab cards (provider + key status).
  const [fnSummary, setFnSummary] = useState<Record<string, { provider: string; has_key: boolean; providers: string[] }>>({});
  useEffect(() => {
    if (!open) return;
    fetch("/api/functions", { headers: authHeaders() })
      .then((r) => r.json())
      .then((j) => setFnSummary(j.functions || {}))
      .catch(() => {});
  }, [open, fnReload]);
  useEffect(() => {
    if (!open) return;
    powerupApi
      .getSystemPrompt()
      .then((p) => setPromptChars(p.chars))
      .catch(() => setPromptChars(null));
  }, [open]);

  const loadAll = async () => {
    setLoading(true);
    setErrorMsg("");
    try {
      const [credsData, nexusData, modelsData, providersData, sttData] = await Promise.all([
        api.getCredentials().catch(() => ({ credentials: [], waiting_count: 0 })),
        api.getNexusProviders().catch(() => ({ providers: [], active_provider: "ollama", allow_fallback: true })),
        api.getModelsStatus().catch(() => []),
        api.listProviders().catch(() => []),
        api.getSttStatus().catch(() => null),
      ]);

      setCredentials(credsData.credentials);
      try {
        const qc = await api.getQueryClassification().catch(() => null);
        if (qc) {
          setQcStatus(qc);
          setQcModelDraft(qc.model || qc.default_model || "");
        }
      } catch {
        /* classifier status is optional */
      }
      // Classifier-only providers (Cohere) are NOT brains: they stay
      // visible in settings but must never appear in the brain picker,
      // so picking another brain cannot switch classification off.
      setNexusProviders(
        (nexusData.providers || []).filter((p) => !p.classifier_only),
      );
      setActiveNexusProvider(nexusData.active_provider || "ollama");
      setModelStatuses(modelsData);

      // Restore the STT tab from the persisted config. The runtime active
      // provider is preferred, but if that provider cannot be built (model
      // not downloaded) the saved choice from config.json wins — this is
      // what stopped the mic-engine toggles from resetting on re-open.
      const runtimeStt = sttData?.data?.active?.id;
      const savedStt = sttData?.data?.config?.active_provider;
      if (runtimeStt) {
        setActiveSttProvider(runtimeStt);
      } else if (savedStt) {
        setActiveSttProvider(savedStt);
      }

      const defaultTts = providersData.find((p) => p.isDefault)?.id || "edge-tts";
      setActiveTtsProvider(defaultTts);

      // Inline voice bars: load the Edge-TTS catalogue and the ElevenLabs
      // free-tier starter voices (the backend already filters out paid ones).
      const edgeCfg = providersData.find((p) => p.id === "edge-tts");
      if (edgeCfg?.settings?.voice) setEdgeVoice(String(edgeCfg.settings.voice));
      api.listVoices("edge-tts").then((v) => setEdgeVoices(v || [])).catch(() => {});
      api.listVoices("elevenlabs").then((v) => setElevenVoices(v || [])).catch(() => {});
      const piperCfg = providersData.find((p) => p.id === "piper");
      if (piperCfg?.settings?.voice) setPiperVoice(String(piperCfg.settings.voice));
      api.listVoices("piper").then((v) => setPiperVoices(v || [])).catch(() => {});
      api.listVoices("pocket-tts").then((v) => setPocketVoices(v || [])).catch(() => {});
      const pocketCfg = providersData.find((p) => p.id === "pocket-tts");
      if (pocketCfg?.settings?.voice) setPocketVoice(String(pocketCfg.settings.voice));

      const drafts: Record<string, string> = {};
      for (const p of nexusData.providers) {
        drafts[p.id] = p.current_model || p.default_model;
      }
      setNexusDraftModels(drafts);

      if (nexusData.active_provider) {
        loadNexusModels(nexusData.active_provider);
      }

      // A download may still be running in the backend (started before a
      // page refresh, or before the modal was reopened). Resume live
      // progress polling so the bar never looks frozen and an in-flight
      // install stays visible until it finishes.
      const liveProg = await api.getModelsProgress().catch(() => null);
      if (
        liveProg &&
        Object.values(liveProg).some((i) => i && (i as { status?: string }).status === "downloading")
      ) {
        setDownloadProgress(liveProg);
        pollProgress();
      }
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    } finally {
      setLoading(false);
    }
  };

  const loadNexusModels = async (providerId: string) => {
    try {
      const data = await api.getNexusModels(providerId);
      if (data && data.models) {
        setNexusDiscoveredModels((prev) => ({ ...prev, [providerId]: data.models }));
      }
    } catch {}
  };

  const pollProgress = useCallback(async () => {
    try {
      const prog = await api.getModelsProgress();
      setDownloadProgress(prog);

      let isAnyDownloading = false;
      for (const [, info] of Object.entries(prog)) {
        if (info.status === "downloading") {
          isAnyDownloading = true;
          break;
        }
      }

      if (isAnyDownloading) {
        progressPollRef.current = window.setTimeout(pollProgress, 1000);
      } else {
        progressPollRef.current = null;
        api.getModelsStatus().then(setModelStatuses).catch(() => {});
        // A Piper voice may have just been installed — refresh the catalog so
        // the newly downloaded voice flips from "not installed" to installed.
        api.listVoices("piper").then(setPiperVoices).catch(() => {});
        api.listVoices("pocket-tts").then(setPocketVoices).catch(() => {});
      }
    } catch {
      progressPollRef.current = null;
    }
  }, []);

  useEffect(() => {
    if (open) {
      loadAll();
      setInputValues({});
      setSuccessMsg("");
      setErrorMsg("");
    }
    return () => {
      if (progressPollRef.current) {
        clearTimeout(progressPollRef.current);
        progressPollRef.current = null;
      }
    };
  }, [open]);

  // Keyboard shortcut: ESC to close
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && open && !confirmModal.open) {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose, confirmModal.open]);

  if (!open) return null;

  // Save all settings; API keys go to the server's .env.local (never config.json)
  const handleSaveKeys = async () => {
    setSaving(true);
    setErrorMsg("");
    setSuccessMsg("");
    try {
      const keysToSave: Record<string, string> = {};
      for (const [id, val] of Object.entries(inputValues)) {
        if (val.trim()) {
          keysToSave[id] = val.trim();
        }
      }
      const data = await api.saveCredentials(keysToSave);
      setCredentials(data.credentials);
      setInputValues({});

      // Persist every dirty function tab (provider/model/key/realtime...).
      const fnErrors: string[] = [];
      const pending = Object.entries(fnDrafts).filter(([, d]) => d && Object.keys(d).length);
      if (pending.length) {
        const r = await fetch("/api/functions", { headers: authHeaders() }).catch(() => null);
        const current = r && r.ok ? ((await r.json()).functions as Record<string, FnDraft>) : {};
        for (const [fn, d] of pending) {
          const base = current[fn] || {};
          try {
            await saveFunctionSettings(fn, {
              provider: d!.provider ?? base.provider,
              model: d!.model ?? base.model,
              api_key: d!.api_key ?? "",
              realtime: d!.realtime ?? base.realtime,
              tts: d!.tts ?? (base.tts || "shadow"),
              stt: d!.stt ?? (base.stt || "shadow"),
            });
          } catch (e) {
            fnErrors.push(`${fn}: ${friendlyMessage(e)}`);
          }
        }
        setFnDrafts((prev) => {
          const next = { ...prev };
          for (const [fn] of pending) if (!fnErrors.some((x) => x.startsWith(`${fn}:`))) delete next[fn as FunctionTabId];
          return next;
        });
        setFnReload((n) => n + 1);
      }

      // Classifier model (enabled toggles save instantly).
      if (qcStatus && qcModelDraft.trim() && qcModelDraft.trim() !== qcStatus.model) {
        try {
          setQcStatus(await api.saveQueryClassification({ model: qcModelDraft.trim() }));
        } catch (e) {
          fnErrors.push(`classifier: ${friendlyMessage(e)}`);
        }
      } else if (Object.keys(keysToSave).length) {
        api.getQueryClassification().then(setQcStatus).catch(() => {});
      }
      if (fnErrors.length) throw new Error(`Keys saved, but: ${fnErrors.join("; ")}`);

      // Also persist the TTS voices the user configured in this modal so
      // they survive closing and reopening the tab.
      try {
        if (edgeVoice) {
          await api.saveSettings("edge-tts", { voice: edgeVoice });
        }
        await api.saveSettings("elevenlabs", {
          voice: elevenLabsVoiceId,
          voice_id: elevenLabsVoiceId,
        });
      } catch {
        // Voice persistence is best-effort; keys above are the main event.
      }

      setSuccessMsg("Settings saved. API keys are stored on the Shadow server in .env.local.");
      if (onSaved) onSaved();
      setTimeout(() => setSuccessMsg(""), 3500);
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    } finally {
      setSaving(false);
    }
  };

  // Toggle STT provider using modern switch
  const handleToggleStt = async (providerId: string, turnOn: boolean) => {
    setErrorMsg("");
    try {
      if (turnOn) {
        setActiveSttProvider(providerId);
        await api.toggleStt({
          provider_id: providerId,
          online_enabled: true,
          make_active: true,
        });
        setSuccessMsg(`STT Engine set to ${providerId.toUpperCase()}`);
      } else {
        // Turning off switches to offline default realtimestt
        setActiveSttProvider("realtimestt");
        await api.toggleStt({
          provider_id: "realtimestt",
          online_enabled: false,
          make_active: true,
        });
      }
      setTimeout(() => setSuccessMsg(""), 2000);
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    }
  };

  // Toggle TTS provider using modern switch
  const handleToggleTts = async (providerId: string, turnOn: boolean) => {
    setErrorMsg("");
    try {
      const targetId = turnOn ? providerId : "edge-tts";
      setActiveTtsProvider(targetId);
      await api.toggleTts({
        provider_id: targetId,
        online_enabled: true,
        make_active: true,
      });
      if (onSelectTtsProvider) {
        onSelectTtsProvider(targetId);
      }
      setSuccessMsg(`Voice Synthesis set to ${targetId.toUpperCase()}`);
      setTimeout(() => setSuccessMsg(""), 2000);
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    }
  };

  // Inline Edge-TTS voice bar: pick a voice, persist it, apply it live.
  const handleEdgeVoiceChange = async (voiceId: string) => {
    setEdgeVoice(voiceId);
    setErrorMsg("");
    try {
      await api.saveSettings("edge-tts", { voice: voiceId });
      if (onSelectTtsVoice) onSelectTtsVoice("edge-tts", voiceId);
      setSuccessMsg(`Edge-TTS voice set to ${voiceId}`);
      setTimeout(() => setSuccessMsg(""), 2500);
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    }
  };

  // Inline ElevenLabs voice bar (free-tier voices only — backend filtered).
  const handleElevenLabsVoiceChange = async (voiceId: string) => {
    setElevenLabsVoiceId(voiceId);
    setErrorMsg("");
    try {
      await api.saveSettings("elevenlabs", { voice: voiceId, voice_id: voiceId });
      if (onSelectTtsVoice) onSelectTtsVoice("elevenlabs", voiceId);
      setSuccessMsg(`ElevenLabs voice set to ${voiceId}`);
      setTimeout(() => setSuccessMsg(""), 2500);
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    }
  };

  // Inline Piper voice bar: installed voices plus the downloadable catalog.
  const handlePiperVoiceChange = async (voiceId: string) => {
    setPiperVoice(voiceId);
    setErrorMsg("");
    try {
      await api.saveSettings("piper", { voice: voiceId });
      if (onSelectTtsVoice) onSelectTtsVoice("piper", voiceId);
      setSuccessMsg(`Piper voice set to ${voiceId}`);
      setTimeout(() => setSuccessMsg(""), 2500);
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    }
  };

  // Inline Pocket-TTS voice bar: the predefined catalog.
  const handlePocketVoiceChange = async (voiceId: string) => {
    setPocketVoice(voiceId);
    setErrorMsg("");
    try {
      await api.saveSettings("pocket-tts", { voice: voiceId });
      if (onSelectTtsVoice) onSelectTtsVoice("pocket-tts", voiceId);
      setSuccessMsg(`Pocket-TTS voice set to ${voiceId}`);
      setTimeout(() => setSuccessMsg(""), 2500);
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    }
  };

  // Toggle Nexus provider using modern switch
  const handleToggleNexus = async (providerId: string, turnOn: boolean) => {
    setErrorMsg("");
    try {
      const draftModel = nexusDraftModels[providerId];
      if (turnOn) {
        setActiveNexusProvider(providerId);
        await api.updateNexusProvider({
          provider_id: providerId,
          model: draftModel,
          online_enabled: true,
          make_active: true,
        });
        setSuccessMsg(`Nexus Brain set to ${providerId.toUpperCase()}`);
      } else {
        setActiveNexusProvider("ollama");
        await api.updateNexusProvider({
          provider_id: "ollama",
          online_enabled: false,
          make_active: true,
        });
      }
      const nData = await api.getNexusProviders();
      setNexusProviders(nData.providers);
      setTimeout(() => setSuccessMsg(""), 2000);
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    }
  };

  const handleUpdateNexusModel = async (providerId: string) => {
    const draftModel = nexusDraftModels[providerId];
    try {
      // make_active: true — the saved model must become the ACTIVE model.
      // Without it the picker kept showing the previous model (the "saved
      // in PowerUp but the picker still shows the old one" bug) because the
      // backend only stored the model string without switching to it.
      const res = await api.updateNexusProvider({
        provider_id: providerId,
        model: draftModel,
        make_active: true,
      });
      // The provider the user just saved is the one they are configuring:
      // activate it, so the in-chat model picker reflects it immediately.
      if (draftModel) {
        setActiveNexusProvider(providerId);
      }
      if (res.message && res.message.includes("Warning")) {
        setNexusAdvisories((prev) => ({ ...prev, [providerId]: res.message }));
      } else {
        setNexusAdvisories((prev) => {
          const next = { ...prev };
          delete next[providerId];
          return next;
        });
      }
      setSuccessMsg(`Model identifier updated: ${draftModel}`);
      setTimeout(() => setSuccessMsg(""), 2500);
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    }
  };

  const handlePromptDownload = (provider: string, modelName: string, sizeEstimate: string) => {
    setConfirmModal({
      open: true,
      provider,
      modelName,
      sizeEstimate,
    });
  };

  const handleConfirmDownload = async () => {
    const { provider, modelName } = confirmModal;
    setConfirmModal((prev) => ({ ...prev, open: false }));
    try {
      await api.downloadModel(provider, modelName, true);
      setSuccessMsg(`Started downloading ${modelName}...`);
      pollProgress();
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    }
  };

  const handleGroqSttModelChange = (modelName: string) => {
    setGroqSttModel(modelName);
    const validModels = ["whisper-large-v3", "whisper-large-v3-turbo", "distil-whisper-large-v3-en"];
    if (modelName.trim() && !validModels.includes(modelName.trim())) {
      setGroqSttValidationMsg(
        `'${modelName}' may not support STT. Supported Groq models: ${validModels.join(", ")}`,
      );
    } else {
      setGroqSttValidationMsg(null);
    }
  };

  // ---- Combined offline STT installer -----------------------------------
  // One function (offline STT) needs several pieces; install them as one.
  const OFFLINE_STT_PIECES: { provider: string; model: string; label: string }[] = [
    { provider: "realtimestt", model: "base.en", label: "RealtimeSTT mic model (faster-whisper base.en)" },
    { provider: "vad", model: "silero-vad", label: "Silero VAD" },
    { provider: "whisper-file", model: "base.en", label: "File model (openai base.en)" },
  ];
  const pieceInstalled = (provider: string, model: string) => {
    const st =
      modelStatuses.find((m) => m.provider === provider) ||
      modelStatuses.find((m) => m.name === model && !m.provider);
    return !!st?.installed;
  };
  const pieceProgress = (provider: string, model: string) =>
    downloadProgress[`${provider}/${model}`] || downloadProgress[provider];
  // RealtimeSTT/WebRTC VAD row and the mic-model row are the same weights,
  // so the user-visible count is 4 rows backed by 3 downloads.
  const sttRows = [
    OFFLINE_STT_PIECES[0],
    OFFLINE_STT_PIECES[1],
    OFFLINE_STT_PIECES[0],
    OFFLINE_STT_PIECES[2],
  ];
  const sttInstalledCount = sttRows.filter((r) => pieceInstalled(r.provider, r.model)).length;

  const installOfflineStt = async () => {
    setErrorMsg("");
    const missing = OFFLINE_STT_PIECES.filter((p) => !pieceInstalled(p.provider, p.model));
    try {
      for (let i = 0; i < missing.length; i++) {
        const p = missing[i];
        setSttInstall({ running: true, label: `${i + 1}/${missing.length} · ${p.label}` });
        await api.downloadModel(p.provider, p.model, true);
        // Wait for this piece before starting the next (sequential).
        for (;;) {
          await new Promise((r) => setTimeout(r, 1200));
          const prog = await api.getModelsProgress().catch(() => ({}) as Record<string, { status: string; progress: number; message: string; error?: string }>);
          setDownloadProgress(prog);
          const info = prog[`${p.provider}/${p.model}`] || prog[p.provider];
          if (!info || info.status === "completed") break;
          if (info.status === "failed") throw new Error(`${p.label}: ${info.error || "download failed"}`);
          setSttInstall({ running: true, label: `${i + 1}/${missing.length} · ${p.label} ${info.progress ?? 0}%` });
        }
      }
      const statuses = await api.getModelsStatus().catch(() => null);
      if (statuses) setModelStatuses(statuses);
      setSuccessMsg("Offline STT installed.");
      setTimeout(() => setSuccessMsg(""), 3500);
    } catch (err) {
      setErrorMsg(friendlyMessage(err));
    } finally {
      setSttInstall(null);
    }
  };

  const renderSttStatus = (provider: string, model: string) => {
    const ok = pieceInstalled(provider, model);
    const prog = pieceProgress(provider, model);
    const dl = prog?.status === "downloading";
    return (
      <span
        className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-mono text-[9.5px] font-semibold ${
          ok
            ? "text-[#22c55e] bg-[rgba(34,197,94,0.1)]"
            : dl
            ? "text-[#38e1ff] bg-[rgba(56,225,255,0.1)]"
            : "text-[#eab308] bg-[rgba(234,179,8,0.08)]"
        }`}
      >
        {ok ? "✓ installed" : dl ? `${prog?.progress ?? 0}%` : "missing"}
      </span>
    );
  };

  const credOk = (prov: string) => {
    if (KEYLESS.has(prov)) return true;
    const base = prov.replace(/-(stt|tts)$/, "").toLowerCase();
    const c = credentials.find((x) => x.id.toLowerCase() === base || x.id.toLowerCase() === prov.toLowerCase());
    return c ? c.configured : true;
  };
  const credDirty = (cat: "stt" | "tts" | "nexus") =>
    credentials.some((c) => c.category === cat && (inputValues[c.id] || "").trim());
  const nameOf = (list: { id: string; name: string }[], id: string) => list.find((x) => x.id === id)?.name || id;
  const tabCards: { id: TabType; label: string; sub: string; ok: boolean; dirty: boolean }[] = [
    { id: "stt", label: "Auditory Input — STT", sub: nameOf(STT_PROVIDERS, activeSttProvider), ok: credOk(activeSttProvider), dirty: credDirty("stt") },
    { id: "tts", label: "Vocal Synthesis Engine — TTS", sub: nameOf(TTS_PROVIDERS, activeTtsProvider), ok: credOk(activeTtsProvider), dirty: credDirty("tts") },
    {
      id: "nexus",
      label: "Nexus",
      sub: nexusProviders.find((p) => p.id === activeNexusProvider)?.name || `${nexusProviders.length} providers`,
      ok: credOk(activeNexusProvider),
      dirty: credDirty("nexus"),
    },
    ...FUNCTION_TABS.map((t) => {
      const f = fnSummary[t.id];
      return {
        id: t.id as TabType,
        label: t.label,
        sub: f ? `${f.provider || "—"} · ${f.providers?.length ?? 0} providers` : t.short,
        ok: !!f?.has_key,
        dirty: !!fnDrafts[t.id],
      };
    }),
    {
      id: "signin",
      label: "Sign-in — Supabase",
      sub: auth.mode === "supabase" ? "Supabase accounts" : "Local mode · no accounts",
      ok: true,
      dirty: false,
    },
    {
      id: "persona",
      label: "System prompt",
      sub: promptChars ? `${promptChars.toLocaleString()} characters` : "Not set",
      ok: Boolean(promptChars),
      dirty: false,
    },
  ];

  const renderInstallButton = (provider: string, defaultModel: string, sizeEstimate: string) => {
    const st = modelStatuses.find((m) => m.provider === provider || m.name === defaultModel);
    const prog =
      downloadProgress[provider] ||
      downloadProgress[`${provider}/${defaultModel}`] ||
      downloadProgress[defaultModel];
    const isDownloading = prog?.status === "downloading";
    const percent = prog?.progress ?? 0;
    const isInstalled = st ? st.installed : false;

    if (isInstalled && !isDownloading) {
      return (
        <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-[rgba(34,197,94,0.12)] border border-[rgba(34,197,94,0.35)] text-[10px] font-mono font-semibold text-[#22c55e]">
          <svg className="size-3" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2.5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
          </svg>
          INSTALLED
        </span>
      );
    }

    if (isDownloading) {
      return (
        <div className="inline-flex items-center gap-2 px-2 py-1 rounded bg-[rgba(56,225,255,0.15)] border border-[#38e1ff]">
          <div className="w-14 h-1.5 rounded-full bg-[#081525] overflow-hidden border border-[#38e1ff]/40">
            <div
              className="h-full bg-[#38e1ff] transition-all duration-300"
              style={{ width: `${Math.max(5, percent)}%` }}
            />
          </div>
          <span className="text-[10px] font-mono font-bold text-[#38e1ff]">{percent}%</span>
        </div>
      );
    }

    return (
      <button
        type="button"
        onClick={() => handlePromptDownload(provider, defaultModel, sizeEstimate)}
        className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#132338] border border-[rgba(56,225,255,0.4)] hover:border-[#38e1ff] hover:bg-[#1a334f] text-[10px] font-mono font-bold text-[#38e1ff] transition-all cursor-pointer"
        title="Download model weights locally"
      >
        <svg className="size-3" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2.2">
          <path strokeLinecap="round" strokeLinejoin="round" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
        </svg>
        INSTALL
      </button>
    );
  };

  return (
    <>
      {minimized && (
        <button
          type="button"
          onClick={() => setMinimized(false)}
          title="Restore Neural Engines & Credentials"
          className="fixed bottom-4 right-4 z-[100] inline-flex items-center gap-2 rounded-lg border border-[rgba(56,189,248,0.45)] bg-[#090e17]/95 px-3 py-2 font-mono text-[11px] font-semibold tracking-wider text-[#d3e5f5] shadow-[0_0_18px_rgba(56,225,255,0.3)] hover:border-[#38e1ff] cursor-pointer select-none"
        >
          <svg className="size-3.5 text-[#38e1ff]" viewBox="0 0 24 24" fill="currentColor">
            <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z" />
          </svg>
          POWER UP
          {Object.keys(fnDrafts).length + Object.values(inputValues).filter((v) => v.trim()).length > 0 && (
            <span className="text-[#f59e0b]">● unsaved</span>
          )}
          <span className="text-[#38e1ff]">▢</span>
        </button>
      )}
      <div
        role="dialog"
        aria-modal="true"
        className={`fixed inset-0 z-[100] flex items-center justify-center bg-black/85 backdrop-blur-md px-4 animate-in fade-in duration-200 select-none ${
          minimized ? "hidden" : ""
        }`}
      >
        <div
          ref={panelRef}
          className={`relative flex flex-col overflow-hidden rounded-2xl border border-[rgba(56,189,248,0.25)] bg-[#090e17] p-5 sm:p-6 shadow-[0_24px_70px_rgba(0,0,0,0.9),0_0_35px_rgba(56,189,248,0.15)] animate-in zoom-in-95 duration-200 ${
            maximized
              ? "w-[98vw] h-[96vh]"
              : "w-[720px] max-w-[98vw] h-[86vh] max-h-[96vh] min-w-[360px] min-h-[320px] resize"
          }`}
        >
          {/* Top Header */}
          <div className="flex items-center justify-between pb-2 border-b border-[rgba(255,255,255,0.06)]">
            <span className="font-mono text-[10.5px] font-semibold tracking-widest text-[#38e1ff] uppercase truncate">
              SHADOW · PROVIDER CONTROLS & API KEYS
            </span>
            <div className="flex items-center gap-0.5 shrink-0">
              <button
                type="button"
                onClick={() => setMinimized(true)}
                aria-label="Minimise"
                title="Minimise"
                className="text-[#8ea3b5] hover:text-[#f0f6fc] hover:bg-[rgba(255,255,255,0.06)] font-mono text-base leading-none w-7 h-7 rounded transition-colors cursor-pointer"
              >
                −
              </button>
              <button
                type="button"
                onClick={() => {
                  // Drop any manual resize so maximise/restore always applies.
                  if (panelRef.current) {
                    panelRef.current.style.width = "";
                    panelRef.current.style.height = "";
                  }
                  setMaximized((m) => !m);
                }}
                aria-label={maximized ? "Restore" : "Maximise"}
                title={maximized ? "Restore" : "Maximise"}
                className="text-[#8ea3b5] hover:text-[#f0f6fc] hover:bg-[rgba(255,255,255,0.06)] font-mono text-sm leading-none w-7 h-7 rounded transition-colors cursor-pointer"
              >
                {maximized ? "❐" : "▢"}
              </button>
              <button
                type="button"
                onClick={onClose}
                aria-label="Close"
                title="Close (Esc)"
                className="text-[#8ea3b5] hover:text-[#f0f6fc] hover:bg-[rgba(239,68,68,0.25)] font-mono text-base leading-none w-7 h-7 rounded transition-colors cursor-pointer"
              >
                ✕
              </button>
            </div>
          </div>

          {/* Modal Title */}
          <div className="mt-2.5 mb-2">
            <h2 className="font-mono text-lg font-bold tracking-tight text-[#f0f6fc]">
              Neural Engines & Credentials
            </h2>
            <p className="text-[11.5px] text-[#8ea3b5]">
              Use toggle switches to activate providers. API keys, sign-in and the system prompt are saved on the Shadow server in <code className="text-[#38e1ff]">.env.local</code>, never in the browser.
            </p>
          </div>

          {/* Tabs — artifact cards in a responsive grid (no horizontal scroll) */}
          <div className="grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-2 pb-3 border-b border-[rgba(255,255,255,0.08)] mb-3 max-h-[34%] overflow-y-auto scroll-thin shrink-0">
            {tabCards.map((t) => {
              const on = activeTab === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  title={t.label}
                  onClick={() => setActiveTab(t.id)}
                  className={`relative flex items-start gap-2 rounded-xl border p-2 text-left transition-all cursor-pointer ${
                    on
                      ? "border-[#38e1ff] bg-[rgba(56,225,255,0.09)] text-[#38e1ff] -translate-y-0.5 shadow-[0_6px_18px_rgba(0,0,0,0.5),0_0_14px_rgba(56,225,255,0.28)]"
                      : "border-[rgba(255,255,255,0.09)] bg-[#0c1320] text-[#8ea3b5] hover:text-[#f0f6fc] hover:border-[rgba(56,225,255,0.35)]"
                  }`}
                >
                  <span className={`mt-0.5 rounded-md p-1 ${on ? "bg-[rgba(56,225,255,0.15)]" : "bg-[rgba(255,255,255,0.04)]"}`}>
                    <TabIcon id={t.id} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className={`block font-mono text-[11px] font-semibold leading-tight ${on ? "text-[#38e1ff]" : "text-[#f0f6fc]"}`}>
                      {t.label}
                    </span>
                    <span className="block truncate text-[10px] text-[#8ea3b5]">{t.sub}</span>
                  </span>
                  <span
                    className={`absolute top-1.5 right-1.5 size-1.5 rounded-full ${
                      t.dirty
                        ? "bg-[#f59e0b] shadow-[0_0_6px_rgba(245,158,11,0.8)]"
                        : t.ok
                          ? "bg-[#22c55e] shadow-[0_0_6px_rgba(34,197,94,0.8)]"
                          : "bg-[#3a4553]"
                    }`}
                    title={t.dirty ? "unsaved edits" : t.ok ? "configured" : "not configured"}
                  />
                </button>
              );
            })}
          </div>

          {/* Status Alerts */}
          {errorMsg && (
            <div className="mb-2 rounded-lg border border-[rgba(239,68,68,0.4)] bg-[rgba(239,68,68,0.1)] px-3 py-1.5 text-xs text-[#ef4444]">
              {errorMsg}
            </div>
          )}
          {successMsg && (
            <div className="mb-2 rounded-lg border border-[rgba(34,197,94,0.4)] bg-[rgba(34,197,94,0.1)] px-3 py-1.5 text-xs text-[#22c55e]">
              {successMsg}
            </div>
          )}

          {/* Tab Content */}
          <div className="flex-1 overflow-y-auto pr-1 space-y-2.5 my-1 scroll-thin">
            {loading ? (
              <div className="flex items-center justify-center py-12">
                <span className="size-6 rounded-full border-2 border-[#38e1ff] border-t-transparent animate-spin" />
              </div>
            ) : activeTab === "signin" ? (
              <SignInTab />
            ) : activeTab === "persona" ? (
              <SystemPromptTab onSaved={setPromptChars} />
            ) : FUNCTION_TABS.some((t) => t.id === activeTab) ? (
              activeTab === "classifier" ? (
                /* ONE classifier card: Cohere primary + fallback provider */
                <div className="space-y-3 rounded-xl border border-[rgba(56,189,248,0.16)] bg-[#0c1320] p-3">
                {/* ---- QUERY CLASSIFIER ---------------------------------- */}
                {/* Separate from the brain on purpose: its own key, its own
                    model, and it keeps running whichever brain is active. */}
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="size-2 rounded-full bg-[#a78bfa]" />
                      <span className="font-mono text-xs font-bold uppercase tracking-wider text-[#e8f1f7]">
                        Query Classifier
                      </span>
                      <span className="rounded bg-[#08101a] px-1.5 py-0.5 font-mono text-[9px] uppercase text-[#5d6f80]">
                        primary · not a brain
                      </span>
                    </div>
                    <ToggleSwitch
                      checked={qcStatus?.enabled ?? true}
                      onChange={async (val) => {
                        try {
                          const next = await api.saveQueryClassification({ enabled: val });
                          setQcStatus(next);
                          setQcMsg(val ? "Classification on." : "Classification off.");
                        } catch (e) {
                          setQcMsg(friendlyMessage(e));
                        }
                      }}
                      title="Enable query classification"
                    />
                  </div>

                  <p className="mt-1.5 font-mono text-[10px] leading-relaxed text-[#6f8894]">
                    Decides what each message is and routes it to the right tool
                    before the brain writes anything. Runs whichever brain you
                    pick in Nexus — changing the brain does not switch this off.
                  </p>

                  {qcStatus && (
                    <div className="mt-2 font-mono text-[10px] text-[#6f8894]">
                      brain in use:{" "}
                      <span className="text-[#38e1ff]">{qcStatus.active_brain}</span>
                      {"  ·  "}
                      key:{" "}
                      <span className={qcStatus.configured ? "text-[#4ade80]" : "text-[#ffb020]"}>
                        {qcStatus.configured ? "configured" : "missing"}
                      </span>
                    </div>
                  )}

                  {/* Cohere key — saved with the other credentials */}
                  {(() => {
                    const cred = credentials.find((c) => c.id.toLowerCase() === "cohere");
                    if (!cred) return null;
                    return (
                      <div className="mt-2">
                        <div className="mb-1 flex items-center gap-2 font-mono text-[10px] uppercase tracking-wider text-[#8ea3b5]">
                          Cohere API key
                          <SavedBlip show={cred.configured} />
                        </div>
                        <input
                          type="password"
                          autoComplete="off"
                          value={inputValues[cred.id] ?? ""}
                          onChange={(e) =>
                            setInputValues((prev) => ({ ...prev, [cred.id]: e.target.value }))
                          }
                          placeholder={
                            cred.configured
                              ? `Configured (${cred.env_var}) — paste to change`
                              : `Paste ${cred.env_var}`
                          }
                          className="w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                        />
                      </div>
                    );
                  })()}

                  {/* Model */}
                  <div className="mt-2 font-mono text-[10px] uppercase tracking-wider text-[#8ea3b5]">Cohere model</div>
                  <div className="mt-1 flex items-center gap-1.5">
                    <input
                      value={qcModelDraft}
                      onChange={(e) => setQcModelDraft(e.target.value)}
                      placeholder={qcStatus?.default_model || "command-a-03-2025"}
                      className="min-w-0 flex-1 rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                    />
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          const next = await api.saveQueryClassification({
                            model: qcModelDraft,
                          });
                          setQcStatus(next);
                          setQcMsg("Model saved.");
                        } catch (e) {
                          setQcMsg(friendlyMessage(e));
                        }
                      }}
                      className="shrink-0 rounded-lg bg-[#142338] px-2.5 py-1 font-mono text-[10px] font-bold text-[#38e1ff] hover:bg-[#1c304d] border border-[rgba(56,225,255,0.3)] cursor-pointer"
                    >
                      SAVE
                    </button>
                  </div>

                  {/* Live test */}
                  <div className="mt-2 flex items-center gap-1.5">
                    <input
                      value={qcTestQuery}
                      onChange={(e) => setQcTestQuery(e.target.value)}
                      placeholder="Try a query…"
                      className="min-w-0 flex-1 rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                    />
                    <button
                      type="button"
                      disabled={qcBusy}
                      onClick={async () => {
                        setQcBusy(true);
                        setQcMsg("");
                        try {
                          setQcTest(await api.testQueryClassification(qcTestQuery));
                        } catch (e) {
                          setQcTest(null);
                          setQcMsg(friendlyMessage(e));
                        } finally {
                          setQcBusy(false);
                        }
                      }}
                      className="shrink-0 rounded-lg bg-[#142338] px-2.5 py-1 font-mono text-[10px] font-bold text-[#38e1ff] hover:bg-[#1c304d] border border-[rgba(56,225,255,0.3)] cursor-pointer disabled:opacity-40"
                    >
                      {qcBusy ? "…" : "TEST"}
                    </button>
                  </div>

                  {qcTest && (
                    <div className="mt-2 rounded-lg bg-[#08101a] border border-[rgba(56,225,255,0.14)] p-2 font-mono text-[10px]">
                      <div className="text-[#5d6f80]">
                        {qcTest.elapsed_ms} ms · via {qcTest.source}
                        {qcTest.needs_live_data ? " · needs live data" : ""}
                      </div>
                      {qcTest.intents.map((i, idx) => (
                        <div key={`${i.kind}-${idx}`} className="mt-0.5">
                          <span className="text-[#a78bfa]">{i.kind}</span>
                          {i.subject ? (
                            <span className="text-[#8ea3b5]"> ({i.subject})</span>
                          ) : null}
                          {i.tool ? (
                            <span className="text-[#5d6f80]"> → {i.tool}</span>
                          ) : null}
                        </div>
                      ))}
                      {qcTest.opening_line ? (
                        <div className="mt-1 text-[#4ade80]">
                          speaks: “{qcTest.opening_line}”
                        </div>
                      ) : null}
                    </div>
                  )}

                  {qcMsg ? (
                    <div className="mt-1.5 font-mono text-[10px] text-[#ffb020]">{qcMsg}</div>
                  ) : null}
                </div>

                  <FunctionProviderTab
                    fn="classifier"
                    embedded
                    title="Fallback provider"
                    hint="Local rules run first; Cohere (above) settles unsure turns. This provider is used when Cohere is off or unavailable."
                    sharedKeyProviders={["cohere"]}
                    draft={fnDrafts.classifier}
                    onDraft={(d) =>
                      setFnDrafts((prev) => {
                        const next = { ...prev };
                        if (d) next.classifier = d;
                        else delete next.classifier;
                        return next;
                      })
                    }
                    reloadKey={fnReload}
                  />
                </div>
              ) : (
                <FunctionProviderTab
                  key={activeTab}
                  fn={activeTab as FunctionTabId}
                  draft={fnDrafts[activeTab as FunctionTabId]}
                  onDraft={(d) =>
                    setFnDrafts((prev) => {
                      const next = { ...prev };
                      if (d) next[activeTab as FunctionTabId] = d;
                      else delete next[activeTab as FunctionTabId];
                      return next;
                    })
                  }
                  reloadKey={fnReload}
                />
              )
            ) : activeTab === "stt" ? (
              /* TAB 1: STT */
              <div className="space-y-2.5">
                {providerPicker(sttView, setSttView, STT_PROVIDERS, activeSttProvider)}
                {sttView === "realtimestt" && (<>
                {/* Combined offline-STT installer (one function, one button) */}
                <div className="flex items-center justify-between gap-3 rounded-xl border border-[rgba(56,225,255,0.25)] bg-[rgba(56,225,255,0.05)] p-3">
                  <div className="min-w-0">
                    <div className="font-mono text-xs font-bold uppercase tracking-wider text-[#f0f6fc]">
                      Offline STT
                    </div>
                    <p className="text-[11px] text-[#8ea3b5] truncate">
                      {sttInstall
                        ? sttInstall.label
                        : "RealtimeSTT + Silero VAD + faster-whisper mic model + Whisper file model (~290 MB)."}
                    </p>
                  </div>
                  {sttInstalledCount === sttRows.length ? (
                    <span className="shrink-0 inline-flex items-center gap-1.5 px-2 py-1 rounded bg-[rgba(34,197,94,0.12)] border border-[rgba(34,197,94,0.35)] text-[10px] font-mono font-semibold text-[#22c55e]">
                      INSTALLED ✓
                    </span>
                  ) : (
                    <button
                      type="button"
                      disabled={!!sttInstall}
                      onClick={() => void installOfflineStt()}
                      className="shrink-0 inline-flex items-center gap-1.5 px-2.5 py-1 rounded bg-[#132338] border border-[rgba(56,225,255,0.4)] hover:border-[#38e1ff] hover:bg-[#1a334f] text-[10px] font-mono font-bold text-[#38e1ff] transition-all cursor-pointer disabled:opacity-60"
                      title="Install every missing offline STT piece, one after another"
                    >
                      {sttInstall ? (
                        <span className="size-3 rounded-full border-2 border-[#38e1ff] border-t-transparent animate-spin" />
                      ) : null}
                      {sttInstall ? "INSTALLING" : "INSTALL OFFLINE STT"} · {sttInstalledCount}/{sttRows.length}
                    </button>
                  )}
                </div>

                {/* 1. RealtimeSTT */}
                <div
                  className={`rounded-xl border p-3 transition-all ${
                    activeSttProvider === "realtimestt"
                      ? "border-[#38e1ff] bg-[#0c1626]"
                      : "border-[rgba(56,189,248,0.16)] bg-[#0c1320]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="size-2 rounded-full bg-[#22c55e]" />
                      <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wider uppercase">
                        REALTIMESTT / WEBRTC VAD
                      </span>
                      <span className="rounded border border-[rgba(34,197,94,0.4)] px-1.5 py-0.2 font-mono text-[9px] uppercase tracking-wider text-[#22c55e] bg-[rgba(34,197,94,0.08)]">
                        OFFLINE DEFAULT
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      {renderSttStatus("realtimestt", "base.en")}
                      <ToggleSwitch
                        checked={activeSttProvider === "realtimestt"}
                        onChange={(val) => handleToggleStt("realtimestt", val)}
                        title="Toggle RealtimeSTT"
                      />
                    </div>
                  </div>
                  <p className="mt-1 text-[11px] text-[#718498]">
                    The microphone engine — RealtimeSTT (WebRTC VAD) with a faster-whisper model,
                    running entirely on CPU.
                  </p>
                </div>

                {/* 2. Silero VAD (the endpoint-detector model RealtimeSTT needs) */}
                <div className="rounded-xl border border-[rgba(56,189,248,0.16)] bg-[#0c1320] p-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        className={`size-2 rounded-full ${
                          modelStatuses.find((m) => m.provider === "vad")?.installed
                            ? "bg-[#22c55e]"
                            : "bg-[#eab308]"
                        }`}
                      />
                      <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wider uppercase">
                        SILERO VAD (ENDPOINTING)
                      </span>
                      <span className="rounded border border-[rgba(34,197,94,0.4)] px-1.5 py-0.2 font-mono text-[9px] uppercase tracking-wider text-[#22c55e] bg-[rgba(34,197,94,0.08)]">
                        OFFLINE · ~2 MB
                      </span>
                    </div>
                    {renderSttStatus("vad", "silero-vad")}
                  </div>
                  <p className="mt-1 text-[11px] text-[#718498]">
                    Speech-endpointing model (silero_vad.onnx) installed to{" "}
                    <code className="text-[#38e1ff]">Models/serilo vad</code> — detects when you stop
                    talking so RealtimeSTT can finalize each phrase.
                  </p>
                </div>

                {/* 3. Attached-file transcription (no toggle — always on) */}
                <div className="rounded-xl border border-[rgba(56,189,248,0.16)] bg-[#0c1320] p-3">
                  <div className="flex items-center gap-2">
                    <span className="size-2 rounded-full bg-[#22c55e]" />
                    <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wider uppercase">
                      ATTACHED FILE TRANSCRIPTION
                    </span>
                    <span className="rounded border border-[rgba(34,197,94,0.4)] px-1.5 py-0.2 font-mono text-[9px] uppercase tracking-wider text-[#22c55e] bg-[rgba(34,197,94,0.08)]">
                      OPENAI WHISPER · ALWAYS ON
                    </span>
                  </div>
                  <p className="mt-1 text-[11px] text-[#718498]">
                    Audio files dropped into the chat are transcribed offline with OpenAI Whisper
                    base.en. The microphone above uses faster-whisper — install both for full offline STT.
                  </p>
                  <div className="mt-2 flex flex-wrap items-center gap-3">
                    <span className="flex items-center gap-1.5 font-mono text-[10px] text-[#8ea3b5]">
                      Mic model (faster-whisper base.en):
                      {renderSttStatus("realtimestt", "base.en")}
                    </span>
                    <span className="flex items-center gap-1.5 font-mono text-[10px] text-[#8ea3b5]">
                      File model (openai base.en):
                      {renderSttStatus("whisper-file", "base.en")}
                    </span>
                  </div>
                </div>

                </>)}
                {sttView === "groq-stt" && (<>
                {/* 3. Groq STT */}
                <div
                  className={`rounded-xl border p-3 transition-all ${
                    activeSttProvider === "groq-stt"
                      ? "border-[#38e1ff] bg-[#0c1626]"
                      : "border-[rgba(56,189,248,0.16)] bg-[#0c1320]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        className={`size-2 rounded-full ${
                          credentials.find((c) => c.id === "groq")?.configured
                            ? "bg-[#22c55e]"
                            : "bg-[#eab308]"
                        }`}
                      />
                      <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wider uppercase">
                        GROQ STT (CLOUD LPU)
                      </span>
                      <span className="rounded border border-[rgba(56,225,255,0.4)] px-1.5 py-0.2 font-mono text-[9px] uppercase tracking-wider text-[#38e1ff] bg-[rgba(56,225,255,0.08)]">
                        ONLINE
                      </span>
                    </div>
                    <ToggleSwitch
                      checked={activeSttProvider === "groq-stt"}
                      onChange={(val) => handleToggleStt("groq-stt", val)}
                      title="Toggle Groq STT"
                    />
                  </div>

                  <p className="mt-1 text-[11px] text-[#718498]">
                    Sub-second cloud Whisper transcription running on Groq LPUs.
                  </p>

                  <div className="mt-2">
                    <label className="block text-[10px] font-mono text-[#8ea3b5] mb-0.5">
                      Groq Speech Model Name
                    </label>
                    <input
                      type="text"
                      value={groqSttModel}
                      onChange={(e) => handleGroqSttModelChange(e.target.value)}
                      placeholder="whisper-large-v3"
                      className="w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                    />
                    {groqSttValidationMsg && (
                      <p className="mt-1 text-[10px] font-mono text-[#eab308]">
                        {groqSttValidationMsg}
                      </p>
                    )}
                  </div>

                  <div className="mt-2 relative">
                    <SavedBlip
                      show={!!credentials.find((c) => c.id === "groq")?.configured}
                      className="absolute right-2 top-1/2 -translate-y-1/2 pointer-events-none"
                    />
                    <input
                      type="password"
                      value={inputValues["groq"] ?? ""}
                      onChange={(e) => setInputValues((prev) => ({ ...prev, groq: e.target.value }))}
                      placeholder={
                        credentials.find((c) => c.id === "groq")?.configured
                          ? "Saved on the server (GROQ_API_KEY) — paste to replace"
                          : "Paste GROQ_API_KEY"
                      }
                      className="pr-20 w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                    />
                  </div>
                </div>

                </>)}
                {sttView === "gemini-stt" && (<>
                {/* 5. Gemini STT */}
                <div
                  className={`rounded-xl border p-3 transition-all ${
                    activeSttProvider === "gemini-stt"
                      ? "border-[#38e1ff] bg-[#0c1626]"
                      : "border-[rgba(56,189,248,0.16)] bg-[#0c1320]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        className={`size-2 rounded-full ${
                          credentials.find((c) => c.id === "gemini")?.configured
                            ? "bg-[#22c55e]"
                            : "bg-[#718498]"
                        }`}
                      />
                      <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wider uppercase">
                        GEMINI MULTIMODAL STT
                      </span>
                      <span className="rounded border border-[rgba(56,225,255,0.4)] px-1.5 py-0.2 font-mono text-[9px] uppercase tracking-wider text-[#38e1ff] bg-[rgba(56,225,255,0.08)]">
                        ONLINE
                      </span>
                    </div>
                    <ToggleSwitch
                      checked={activeSttProvider === "gemini-stt"}
                      onChange={(val) => handleToggleStt("gemini-stt", val)}
                      title="Toggle Gemini STT"
                    />
                  </div>
                  <div className="mt-2 relative">
                    <SavedBlip
                      show={!!credentials.find((c) => c.id === "gemini")?.configured}
                      className="absolute right-2 top-1/2 -translate-y-1/2 pointer-events-none"
                    />
                    <input
                      type="password"
                      value={inputValues["gemini"] ?? ""}
                      onChange={(e) => setInputValues((prev) => ({ ...prev, gemini: e.target.value }))}
                      placeholder={
                        credentials.find((c) => c.id === "gemini")?.configured
                          ? "Saved on the server (GEMINI_API_KEY) — paste to replace"
                          : "Paste GEMINI_API_KEY"
                      }
                      className="pr-20 w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                    />
                  </div>
                </div>
                </>)}
              </div>
            ) : activeTab === "tts" ? (
              /* TAB 2: TTS */
              <div className="space-y-2.5">
                {/* Voice Catalog & Chooser Banner */}
                <div className="flex items-center justify-between p-3 rounded-xl border border-[rgba(56,225,255,0.25)] bg-[rgba(56,225,255,0.06)]">
                  <div>
                    <h3 className="font-mono text-xs font-bold text-[#f0f6fc]">VOICE CATALOG & CHOOSER</h3>
                    <p className="font-sans text-[11px] text-[#8ea3b5]">
                      Choose from Male / Female categorized voices with personality and tone filters.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setVoiceChooserOpen(true)}
                    className="rounded-lg bg-[#10243b] border border-[#38e1ff] px-3 py-1.5 font-mono text-xs font-semibold text-[#38e1ff] hover:bg-[#183556] transition-all cursor-pointer whitespace-nowrap shadow-[0_0_12px_rgba(56,225,255,0.2)]"
                  >
                    Browse Voices →
                  </button>
                </div>

                {providerPicker(ttsView, setTtsView, TTS_PROVIDERS, activeTtsProvider)}
                {ttsView === "edge-tts" && (<>
                {/* 1. Edge-TTS */}
                <div
                  className={`rounded-xl border p-3 transition-all ${
                    activeTtsProvider === "edge-tts"
                      ? "border-[#38e1ff] bg-[#0c1626]"
                      : "border-[rgba(56,189,248,0.16)] bg-[#0c1320]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="size-2 rounded-full bg-[#22c55e]" />
                      <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wider uppercase">
                        MICROSOFT EDGE-TTS
                      </span>
                      <span className="rounded border border-[rgba(56,225,255,0.4)] px-1.5 py-0.2 font-mono text-[9px] uppercase tracking-wider text-[#38e1ff] bg-[rgba(56,225,255,0.08)]">
                        ONLINE DEFAULT
                      </span>
                    </div>
                    <ToggleSwitch
                      checked={activeTtsProvider === "edge-tts"}
                      onChange={(val) => handleToggleTts("edge-tts", val)}
                      title="Toggle Edge-TTS"
                    />
                  </div>
                  <p className="mt-1 text-[11px] text-[#718498]">
                    High-quality Microsoft neural voices with natural inflection. No API key required.
                  </p>

                  {/* Voice chooser bar for Edge-TTS: pick any catalogue voice,
                      grouped by gender with personality/tone in the label. */}
                  <div className="mt-2">
                    <label className="block text-[10px] font-mono text-[#8ea3b5] mb-0.5">
                      Edge-TTS Voice (Male / Female · tone)
                    </label>
                    {edgeVoices.length > 0 ? (
                      <select
                        value={edgeVoice}
                        onChange={(e) => handleEdgeVoiceChange(e.target.value)}
                        className="w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] focus:border-[#38e1ff] focus:outline-none cursor-pointer"
                      >
                        {!edgeVoices.some((v) => v.id === edgeVoice) && (
                          <option value={edgeVoice || ""} disabled>
                            {edgeVoice || "Select a voice..."}
                          </option>
                        )}
                        {["Male", "Female"].map((gender) => (
                          <optgroup key={gender} label={gender}>
                            {edgeVoices
                              .filter((v) => (v.gender || "").toLowerCase() === gender.toLowerCase())
                              .map((v) => (
                                <option key={v.id} value={v.id} className="bg-[#070c14]">
                                  {v.label} · {v.id}
                                  {v.tone ? ` · ${v.tone}` : ""}
                                </option>
                              ))}
                          </optgroup>
                        ))}
                        {edgeVoices
                          .filter((v) => !["Male", "Female"].includes((v.gender || "").toLowerCase()))
                          .map((v) => (
                            <option key={v.id} value={v.id} className="bg-[#070c14]">
                              {v.label} · {v.id}
                              {v.tone ? ` · ${v.tone}` : ""}
                            </option>
                          ))}
                      </select>
                    ) : (
                      <input
                        type="text"
                        value={edgeVoice}
                        onChange={(e) => setEdgeVoice(e.target.value)}
                        onBlur={() => edgeVoice && handleEdgeVoiceChange(edgeVoice)}
                        placeholder="en-GB-RyanNeural (type any voice id)"
                        className="w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                      />
                    )}
                  </div>
                </div>

                </>)}
                {ttsView === "piper" && (<>
                {/* 2. Piper */}
                <div
                  className={`rounded-xl border p-3 transition-all ${
                    activeTtsProvider === "piper"
                      ? "border-[#38e1ff] bg-[#0c1626]"
                      : "border-[rgba(56,189,248,0.16)] bg-[#0c1320]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="size-2 rounded-full bg-[#22c55e]" />
                      <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wider uppercase">
                        PIPER NEURAL TTS
                      </span>
                      <span className="rounded border border-[rgba(34,197,94,0.4)] px-1.5 py-0.2 font-mono text-[9px] uppercase tracking-wider text-[#22c55e] bg-[rgba(34,197,94,0.08)]">
                        OFFLINE
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      {renderInstallButton("piper", "en_US-lessac-medium", "~65 MB")}
                      <ToggleSwitch
                        checked={activeTtsProvider === "piper"}
                        onChange={(val) => handleToggleTts("piper", val)}
                        title="Toggle Piper TTS"
                      />
                    </div>
                  </div>
                  <p className="mt-1 text-[11px] text-[#718498]">
                    Fast on-device neural voice generator optimized for CPU inference with zero cloud dependency.
                  </p>

                  {/* Piper voice chooser: installed voices + downloadable catalog
                      (always at least one male and one female). */}
                  <div className="mt-2">
                    <label className="block text-[10px] font-mono text-[#8ea3b5] mb-0.5">
                      Piper Voice (Male / Female · tone)
                    </label>
                    <div className="flex items-center gap-2">
                      <select
                        value={piperVoice}
                        onChange={(e) => handlePiperVoiceChange(e.target.value)}
                        className="w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] focus:border-[#38e1ff] focus:outline-none cursor-pointer"
                      >
                        {!piperVoices.some((v) => v.id === piperVoice) && (
                          <option value={piperVoice || ""} disabled>
                            {piperVoice || "Select a voice..."}
                          </option>
                        )}
                        {["Male", "Female"].map((gender) => (
                          <optgroup key={gender} label={gender}>
                            {piperVoices
                              .filter((v) => (v.gender || "").toLowerCase() === gender.toLowerCase())
                              .map((v) => (
                                <option key={v.id} value={v.id} className="bg-[#070c14]">
                                  {v.label}
                                  {v.tone ? ` · ${v.tone}` : ""}
                                  {v.installed === false ? "  (not installed)" : ""}
                                </option>
                              ))}
                          </optgroup>
                        ))}
                        {piperVoices
                          .filter((v) => !["Male", "Female"].includes((v.gender || "").toLowerCase()))
                          .map((v) => (
                            <option key={v.id} value={v.id} className="bg-[#070c14]">
                              {v.label}
                              {v.tone ? ` · ${v.tone}` : ""}
                              {v.installed === false ? "  (not installed)" : ""}
                            </option>
                          ))}
                      </select>
                      {piperVoices.find((v) => v.id === piperVoice && v.installed === false) && (
                        <button
                          type="button"
                          onClick={() =>
                            handlePromptDownload("piper", piperVoice || "en_US-lessac-medium", "~65 MB")
                          }
                          className="inline-flex items-center gap-1 px-2 py-1 rounded bg-[#132338] border border-[rgba(56,225,255,0.4)] hover:border-[#38e1ff] hover:bg-[#1a334f] text-[10px] font-mono font-bold text-[#38e1ff] transition-all cursor-pointer whitespace-nowrap"
                          title="Download this Piper voice model"
                        >
                          INSTALL
                        </button>
                      )}
                    </div>
                  </div>
                </div>

                </>)}
                {ttsView === "pocket-tts" && (<>
                {/* 3. Pocket-TTS */}
                <div
                  className={`rounded-xl border p-3 transition-all ${
                    activeTtsProvider === "pocket-tts"
                      ? "border-[#38e1ff] bg-[#0c1626]"
                      : "border-[rgba(56,189,248,0.16)] bg-[#0c1320]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="size-2 rounded-full bg-[#22c55e]" />
                      <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wider uppercase">
                        POCKET-TTS (LOCAL)
                      </span>
                      <span className="rounded border border-[rgba(34,197,94,0.4)] px-1.5 py-0.2 font-mono text-[9px] uppercase tracking-wider text-[#22c55e] bg-[rgba(34,197,94,0.08)]">
                        OFFLINE
                      </span>
                    </div>

                    <div className="flex items-center gap-2">
                      {renderInstallButton("pocket-tts", "pocket-tts-v1", "~150 MB")}
                      <ToggleSwitch
                        checked={activeTtsProvider === "pocket-tts"}
                        onChange={(val) => handleToggleTts("pocket-tts", val)}
                        title="Toggle Pocket-TTS"
                      />
                    </div>
                  </div>

                  {/* Pocket-TTS voice chooser: the predefined male/female catalog. */}
                  <div className="mt-2">
                    <label className="block text-[10px] font-mono text-[#8ea3b5] mb-0.5">
                      Pocket-TTS Voice (Male / Female catalog)
                    </label>
                    <select
                      value={pocketVoice}
                      onChange={(e) => handlePocketVoiceChange(e.target.value)}
                      className="w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] focus:border-[#38e1ff] focus:outline-none cursor-pointer"
                    >
                      {!pocketVoices.some((v) => v.id === pocketVoice) && (
                        <option value={pocketVoice || ""} disabled>
                          {pocketVoice || "Select a voice..."}
                        </option>
                      )}
                      {["Male", "Female"].map((gender) => (
                        <optgroup key={gender} label={gender}>
                          {pocketVoices
                            .filter((v) => (v.gender || "").toLowerCase() === gender.toLowerCase())
                            .map((v) => (
                              <option key={v.id} value={v.id} className="bg-[#070c14]">
                                {v.label}
                                {v.tone ? ` · ${v.tone}` : ""}
                              </option>
                            ))}
                        </optgroup>
                      ))}
                      {pocketVoices
                        .filter(
                          (v) => !["Male", "Female"].includes((v.gender || "").toLowerCase())
                        )
                        .map((v) => (
                          <option key={v.id} value={v.id} className="bg-[#070c14]">
                            {v.label}
                            {v.tone ? ` · ${v.tone}` : ""}
                          </option>
                        ))}
                    </select>
                  </div>

                  {/* Voice cloning: Power Up -> Pocket-TTS -> Clone a voice. */}
                  {!cloneOpen ? (
                    <div className="mt-2 flex items-center justify-between gap-2 rounded-lg border border-[rgba(56,189,248,0.12)] bg-[#070b12] px-2.5 py-1.5">
                      <span className="text-[10px] text-[#8ea3b5]">
                        {pocketVoices.some((v) => v.id === CLONE_VOICE_ID)
                          ? "Your cloned voice is in the list above."
                          : "Clone a voice from your own WAV recording."}
                      </span>
                      <button
                        type="button"
                        onClick={() => setCloneOpen(true)}
                        className="shrink-0 rounded-md border border-[rgba(56,189,248,0.3)] px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider text-[#9fd8ea] transition hover:border-[#38e1ff] hover:text-[#e8f1f7]"
                      >
                        {pocketVoices.some((v) => v.id === CLONE_VOICE_ID) ? "Clone again" : "Clone a voice"}
                      </button>
                    </div>
                  ) : (
                    <PocketCloneWizard
                      onClose={() => setCloneOpen(false)}
                      onCloned={() => {
                        // The server made the cloned voice Shadow's voice.
                        api.listVoices("pocket-tts").then(setPocketVoices).catch(() => {});
                        setPocketVoice(CLONE_VOICE_ID);
                        setActiveTtsProvider("pocket-tts");
                        if (onSelectTtsProvider) onSelectTtsProvider("pocket-tts");
                        if (onSelectTtsVoice) onSelectTtsVoice("pocket-tts", CLONE_VOICE_ID);
                      }}
                    />
                  )}
                </div>

                </>)}
                {ttsView === "elevenlabs" && (<>
                {/* 4. ElevenLabs */}
                <div
                  className={`rounded-xl border p-3 transition-all ${
                    activeTtsProvider === "elevenlabs"
                      ? "border-[#38e1ff] bg-[#0c1626]"
                      : "border-[rgba(56,189,248,0.16)] bg-[#0c1320]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        className={`size-2 rounded-full ${
                          credentials.find((c) => c.id === "elevenlabs")?.configured
                            ? "bg-[#22c55e]"
                            : "bg-[#eab308]"
                        }`}
                      />
                      <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wider uppercase">
                        ELEVENLABS
                      </span>
                      <span className="rounded border border-[rgba(56,225,255,0.4)] px-1.5 py-0.2 font-mono text-[9px] uppercase tracking-wider text-[#38e1ff] bg-[rgba(56,225,255,0.08)]">
                        ONLINE
                      </span>
                    </div>

                    <div className="flex items-center gap-2">
                      <ToggleSwitch
                        checked={activeTtsProvider === "elevenlabs"}
                        onChange={(val) => handleToggleTts("elevenlabs", val)}
                        title="Toggle ElevenLabs"
                      />
                    </div>
                  </div>

                  <div className="mt-2">
                    <label className="block text-[10px] font-mono text-[#8ea3b5] mb-0.5">
                      ElevenLabs Voice — free tier only (Male / Female · tone)
                    </label>
                    {elevenVoices.length > 0 ? (
                      <select
                        value={elevenLabsVoiceId}
                        onChange={(e) => handleElevenLabsVoiceChange(e.target.value)}
                        className="w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] focus:border-[#38e1ff] focus:outline-none cursor-pointer"
                      >
                        {!elevenVoices.some((v) => v.id === elevenLabsVoiceId) && (
                          <option value={elevenLabsVoiceId} disabled>
                            {elevenLabsVoiceId} (custom)
                          </option>
                        )}
                        {["Male", "Female"].map((gender) => (
                          <optgroup key={gender} label={gender}>
                            {elevenVoices
                              .filter((v) => (v.gender || "").toLowerCase() === gender.toLowerCase())
                              .map((v) => (
                                <option key={v.id} value={v.id} className="bg-[#070c14]">
                                  {v.label}
                                  {v.tone ? ` · ${v.tone}` : ""}
                                </option>
                              ))}
                          </optgroup>
                        ))}
                        {elevenVoices
                          .filter((v) => !["Male", "Female"].includes((v.gender || "").toLowerCase()))
                          .map((v) => (
                            <option key={v.id} value={v.id} className="bg-[#070c14]">
                              {v.label}
                              {v.tone ? ` · ${v.tone}` : ""}
                            </option>
                          ))}
                      </select>
                    ) : (
                      <input
                        type="text"
                        value={elevenLabsVoiceId}
                        onChange={(e) => setElevenLabsVoiceId(e.target.value)}
                        placeholder="nPczCjzI2devNBz1zQrb (Brian / custom voice ID)"
                        className="w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                      />
                    )}
                  </div>

                  <div className="mt-2 relative">
                    <SavedBlip
                      show={!!credentials.find((c) => c.id === "elevenlabs")?.configured}
                      className="absolute right-2 top-1/2 -translate-y-1/2 pointer-events-none"
                    />
                    <input
                      type="password"
                      value={inputValues["elevenlabs"] ?? ""}
                      onChange={(e) => setInputValues((prev) => ({ ...prev, elevenlabs: e.target.value }))}
                      placeholder={
                        credentials.find((c) => c.id === "elevenlabs")?.configured
                          ? "Saved on the server (ELEVENLABS_API_KEY) — paste to replace"
                          : "Paste ELEVENLABS_API_KEY"
                      }
                      className="pr-20 w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                    />
                  </div>
                </div>

                </>)}
                {ttsView === "gemini" && (<>
                {/* 5. Gemini TTS */}
                <div
                  className={`rounded-xl border p-3 transition-all ${
                    activeTtsProvider === "gemini"
                      ? "border-[#38e1ff] bg-[#0c1626]"
                      : "border-[rgba(56,189,248,0.16)] bg-[#0c1320]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        className={`size-2 rounded-full ${
                          credentials.find((c) => c.id === "gemini")?.configured
                            ? "bg-[#22c55e]"
                            : "bg-[#718498]"
                        }`}
                      />
                      <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wider uppercase">
                        GEMINI 2.5 FLASH TTS
                      </span>
                      <span className="rounded border border-[rgba(56,225,255,0.4)] px-1.5 py-0.2 font-mono text-[9px] uppercase tracking-wider text-[#38e1ff] bg-[rgba(56,225,255,0.08)]">
                        ONLINE
                      </span>
                    </div>
                    <ToggleSwitch
                      checked={activeTtsProvider === "gemini"}
                      onChange={(val) => handleToggleTts("gemini", val)}
                      title="Toggle Gemini TTS"
                    />
                  </div>
                </div>
                </>)}
              </div>
            ) : (
              /* TAB 3: Nexus Brain */
              <div className="space-y-2.5">

                {providerPicker(nexusView, setNexusView, nexusProviders.map((p) => ({ id: p.id, name: p.name || p.id })), activeNexusProvider)}
                {nexusProviders.filter((p) => p.id === nexusView).map((prov) => {
                  const isActive = activeNexusProvider === prov.id;
                  const draftModel = nexusDraftModels[prov.id] ?? prov.current_model;
                  const discovered = nexusDiscoveredModels[prov.id] ?? [];
                  const advisory = nexusAdvisories[prov.id];
                  const credItem = credentials.find((c) => c.id.toLowerCase() === prov.id.toLowerCase());

                  return (
                    <div
                      key={prov.id}
                      className={`rounded-xl border p-3 transition-all ${
                        isActive
                          ? "border-[#38e1ff] bg-[#0c1626]"
                          : "border-[rgba(56,189,248,0.16)] bg-[#0c1320]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span
                            className={`size-2 rounded-full ${
                              !prov.is_online
                                ? "bg-[#22c55e]"
                                : credItem?.configured
                                ? "bg-[#38e1ff]"
                                : "bg-[#718498]"
                            }`}
                          />
                          <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wider uppercase">
                            {prov.name}
                          </span>

                          <span
                            className={`rounded px-1.5 py-0.2 font-mono text-[9px] uppercase tracking-wider border ${
                              !prov.is_online
                                ? "border-[rgba(34,197,94,0.4)] text-[#22c55e] bg-[rgba(34,197,94,0.08)]"
                                : "border-[rgba(56,225,255,0.4)] text-[#38e1ff] bg-[rgba(56,225,255,0.08)]"
                            }`}
                          >
                            {!prov.is_online ? "OFFLINE" : "ONLINE"}
                          </span>
                        </div>

                        <ToggleSwitch
                          checked={isActive}
                          onChange={(val) => handleToggleNexus(prov.id, val)}
                          title={`Toggle ${prov.name}`}
                        />
                      </div>

                      <p className="mt-1 text-[11px] text-[#718498]">{prov.description}</p>

                      {advisory && (
                        <div className="mt-1 text-[10.5px] text-[#eab308] font-mono bg-[rgba(234,179,8,0.1)] p-1 rounded">
                          {advisory}
                        </div>
                      )}

                      <div className="mt-2 flex items-center gap-2">
                        <div className="flex-1">
                          <input
                            type="text"
                            value={draftModel}
                            onChange={(e) =>
                              setNexusDraftModels((prev) => ({ ...prev, [prov.id]: e.target.value }))
                            }
                            placeholder={prov.default_model}
                            className="w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                          />
                        </div>
                        <button
                          type="button"
                          onClick={() => handleUpdateNexusModel(prov.id)}
                          className="rounded-lg bg-[#142338] px-2.5 py-1 text-[10px] font-mono font-bold text-[#38e1ff] hover:bg-[#1c304d] border border-[rgba(56,225,255,0.3)] cursor-pointer"
                        >
                          SAVE
                        </button>
                      </div>

                      {discovered.length > 0 && (
                        <div className="mt-1.5 flex flex-wrap gap-1 items-center">
                          <span className="text-[10px] font-mono text-[#5d6f80]">Discovered:</span>
                          {discovered.slice(0, 5).map((m) => (
                            <button
                              key={m}
                              type="button"
                              onClick={() => {
                                setNexusDraftModels((prev) => ({ ...prev, [prov.id]: m }));
                              }}
                              className="rounded bg-[#08101a] border border-[rgba(255,255,255,0.06)] px-1.5 py-0.2 text-[9.5px] font-mono text-[#8ea3b5] hover:text-[#38e1ff] cursor-pointer"
                            >
                              {m}
                            </button>
                          ))}
                        </div>
                      )}

                      {prov.requires_api_key && credItem && (
                        <div className="mt-2 relative">
                          <SavedBlip
                            show={credItem.configured}
                            className="absolute right-2 top-1/2 -translate-y-1/2 pointer-events-none"
                          />
                          <input
                            type="password"
                            value={inputValues[credItem.id] ?? ""}
                            onChange={(e) =>
                              setInputValues((prev) => ({ ...prev, [credItem.id]: e.target.value }))
                            }
                            placeholder={
                              credItem.configured
                                ? `Saved on the server (${credItem.env_var}) — paste to replace`
                                : `Paste ${credItem.env_var}`
                            }
                            className="pr-20 w-full rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#070b12] px-2.5 py-1 font-mono text-xs text-[#e8f1f7] placeholder:text-[#425466] focus:border-[#38e1ff] focus:outline-none"
                          />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Footer */}
          <div className="mt-2.5 pt-2.5 border-t border-[rgba(255,255,255,0.06)] flex items-center justify-between">
            <button
              type="button"
              onClick={handleSaveKeys}
              disabled={saving}
              className="rounded-lg bg-[#2563eb] hover:bg-[#1d4ed8] px-4 py-1.5 font-mono text-xs font-bold uppercase text-white shadow-[0_0_14px_rgba(37,99,235,0.4)] active:scale-95 transition-all cursor-pointer disabled:opacity-40"
            >
              {saving ? "SAVING..." : "SAVE SETTINGS & KEYS"}
            </button>
            <span className="font-mono text-[10px] uppercase tracking-widest text-[#5d6f80]">
              ESC TO CLOSE
            </span>
          </div>
        </div>
      </div>

      <ModelDownloadModal
        open={confirmModal.open}
        provider={confirmModal.provider}
        modelName={confirmModal.modelName}
        sizeEstimate={confirmModal.sizeEstimate}
        onClose={() => setConfirmModal((prev) => ({ ...prev, open: false }))}
        onConfirm={handleConfirmDownload}
        downloading={downloadProgress[confirmModal.provider]?.status === "downloading"}
        progress={downloadProgress[confirmModal.provider]?.progress ?? 0}
      />

      <VoiceChooserModal
        open={voiceChooserOpen}
        onClose={() => setVoiceChooserOpen(false)}
        currentProvider={activeTtsProvider}
        currentVoiceId={elevenLabsVoiceId}
        onSelectVoice={(provId, vId) => {
          setActiveTtsProvider(provId);
          if (provId === "elevenlabs") {
            setElevenLabsVoiceId(vId);
          }
          if (onSelectTtsVoice) {
            onSelectTtsVoice(provId, vId);
          }
          setSuccessMsg(`Voice selected: ${vId}`);
          setTimeout(() => setSuccessMsg(""), 2500);
        }}
      />
    </>
  );
}
