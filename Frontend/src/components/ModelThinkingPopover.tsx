import React, { useEffect, useRef, useState } from "react";
import { friendlyMessage } from "../lib/errors";
import { api, type NexusProviderInfo } from "../api";

export type ThinkingEffort = "off" | "low" | "medium" | "high";

export interface ModelThinkingPopoverProps {
  currentProvider: string;
  currentModel: string;
  thinkingEffort: ThinkingEffort;
  onSelectModel: (provider: string, model: string) => void;
  onChangeThinkingEffort: (effort: ThinkingEffort) => void;
}

const PROVIDER_DEFAULT_MODELS: Record<string, string[]> = {
  ollama: ["llama3.2:latest", "mistral:latest", "deepseek-r1:latest", "qwen2.5:latest", "phi3:latest", "codellama:latest"],
  anthropic: [
    "claude-3-7-sonnet-20250219",
    "claude-3-5-sonnet-20241022",
    "claude-3-5-haiku-20241022",
    "claude-3-opus-20240229",
  ],
  openai: ["gpt-4o", "gpt-4o-mini", "o3-mini", "o1", "gpt-4.5-preview"],
  groq: [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "deepseek-r1-distill-llama-70b",
    "mixtral-8x7b-32768",
    "gemma2-9b-it",
  ],
  xai: ["grok-2-latest", "grok-beta", "grok-vision-beta"],
  nvidia: [
    "meta/llama-3.1-70b-instruct",
    "meta/llama-3.1-405b-instruct",
    "mistralai/mistral-large-2407",
    "nvidia/llama-3.1-nemotron-70b-instruct",
  ],
  openrouter: [
    "anthropic/claude-3.5-sonnet",
    "meta-llama/llama-3.3-70b-instruct",
    "deepseek/deepseek-r1",
    "openai/gpt-4o",
  ],
  // xkiro deliberately has NO fake fallback list: its models come from the
  // real catalog (free models only). The old "xkiro-default" / "xkiro-fast"
  // entries were invented strings that the picker showed even though PowerUp
  // saved a different model. The key exists (empty) so xkiro always appears
  // in the provider chips — it is one of the 8 Nexus providers.
  xkiro: [],
};

export const ModelThinkingPopover: React.FC<ModelThinkingPopoverProps> = ({
  currentProvider,
  currentModel,
  thinkingEffort,
  onSelectModel,
  onChangeThinkingEffort,
}) => {
  const [isOpen, setIsOpen] = useState(false);
  const [providers, setProviders] = useState<NexusProviderInfo[]>([]);
  const [selectedProvider, setSelectedProvider] = useState<string>(currentProvider || "ollama");
  const [customModelInput, setCustomModelInput] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [loading, setLoading] = useState(false);
  // REAL models fetched from the backend per provider (same pattern as the
  // TTS voice catalog) — never a hard-coded fake list when the provider
  // answers.
  const [models, setModels] = useState<string[]>([]);
  const [modelFree, setModelFree] = useState<Record<string, boolean | null>>({});
  const [modelsLoading, setModelsLoading] = useState(false);
  const [modelsError, setModelsError] = useState<string>("");

  const popoverRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  // Sync selected provider with currentProvider prop
  useEffect(() => {
    if (currentProvider) {
      setSelectedProvider(currentProvider);
    }
  }, [currentProvider]);

  // Load Nexus provider list and dynamic models
  useEffect(() => {
    if (!isOpen) return;
    setLoading(true);
    api
      .getNexusProviders()
      .then((res) => {
        if (res?.providers) {
          setProviders(res.providers);
        }
      })
      .catch((err) => console.warn("Failed to load nexus providers:", err))
      .finally(() => setLoading(false));
  }, [isOpen]);

  // Fetch the REAL model catalog for the selected provider, every time the
  // popover opens and whenever the user switches provider tabs. xkiro is
  // filtered to FREE models (its catalog carries per-model `free` flags);
  // if the provider exposes no priced/free info at all, show everything.
  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setModelsLoading(true);
    setModelsError("");
    api
      .getNexusModels(selectedProvider)
      .then((res) => {
        if (cancelled) return;
        const list = Array.from(
          new Set((res?.models || []).filter((m) => m && m !== "default")),
        );
        const freeMap: Record<string, boolean | null> = {};
        (res?.model_details || []).forEach((d) => {
          freeMap[d.id] = d.free;
        });
        setModels(list);
        setModelFree(freeMap);
      })
      .catch((err) => {
        if (cancelled) return;
        setModels([]);
        setModelFree({});
        setModelsError(friendlyMessage(err));
      })
      .finally(() => {
        if (!cancelled) setModelsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen, selectedProvider]);

  // Click outside to close
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (
        popoverRef.current &&
        !popoverRef.current.contains(e.target as Node) &&
        triggerRef.current &&
        !triggerRef.current.contains(e.target as Node)
      ) {
        setIsOpen(false);
      }
    };
    if (isOpen) {
      document.addEventListener("mousedown", handleClickOutside);
    }
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
    };
  }, [isOpen]);

  // Models list for current provider — the REAL fetched catalog first, and
  // only when the backend gives nothing (offline / provider not configured)
  // do we fall back to the small static list.
  const availableModels = React.useMemo(() => {
    let list = models;
    if (selectedProvider === "xkiro" && models.length > 0) {
      // xkiro: FREE models only (when the catalog tells us which are free;
      // if none are marked free, show all instead of an empty list).
      const freeOnly = list.filter((m) => modelFree[m] === true);
      if (freeOnly.length > 0) list = freeOnly;
    }
    let out = list;
    if (out.length === 0) out = PROVIDER_DEFAULT_MODELS[selectedProvider] || [];
    if (!searchQuery.trim()) return out;
    return out.filter((m) => m.toLowerCase().includes(searchQuery.toLowerCase()));
  }, [models, modelFree, providers, selectedProvider, searchQuery]);
  const showingFreeOnly =
    selectedProvider === "xkiro" &&
    models.length > 0 &&
    models.filter((m) => modelFree[m] === true).length > 0;
  const usedFallback =
    availableModels.length > 0 &&
    models.length === 0 &&
    (PROVIDER_DEFAULT_MODELS[selectedProvider] || []).length > 0;

  const activeProviderInfo = providers.find((p) => p.id === currentProvider);
  const displayModel = currentModel || activeProviderInfo?.current_model || "default";

  const handleApplyModel = async (modelName: string) => {
    if (!modelName.trim()) return;
    try {
      await api.updateNexusProvider({
        provider_id: selectedProvider,
        model: modelName.trim(),
        online_enabled: true,
        make_active: true,
      });
      onSelectModel(selectedProvider, modelName.trim());
      setIsOpen(false);
    } catch (err) {
      console.warn("Failed to switch model:", err);
      onSelectModel(selectedProvider, modelName.trim());
      setIsOpen(false);
    }
  };

  const getEffortLabel = (effort: ThinkingEffort) => {
    switch (effort) {
      case "off":
        return "Thinking: Off";
      case "low":
        return "Thinking: Low";
      case "medium":
        return "Thinking: Med";
      case "high":
        return "Thinking: High";
    }
  };

  return (
    <div className="relative inline-block select-none">
      {/* Trigger Button (Claude Desktop style) */}
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setIsOpen((prev) => !prev)}
        className="flex items-center gap-1.5 rounded-full border border-[rgba(56,225,255,0.28)] bg-[#0a121e]/90 hover:bg-[#101c2e] hover:border-[#38e1ff] px-2.5 py-1 text-xs font-mono text-[#e8f1f7] transition-all cursor-pointer shadow-[0_2px_8px_rgba(0,0,0,0.4)]"
        title="Choose Model and Thinking Effort"
      >
        <span className="size-2 rounded-full bg-[#38e1ff] shadow-[0_0_6px_#38e1ff]" />
        <span className="font-semibold text-[#f0f6fc] max-w-[140px] truncate">{displayModel}</span>
        <span className="text-[10px] text-[#8ea3b5] px-1 py-0.2 rounded bg-[#070b12] border border-[rgba(255,255,255,0.08)]">
          {thinkingEffort === "off" ? "No thinking" : `🧠 ${thinkingEffort}`}
        </span>
        <svg
          className={`size-3 text-[#8ea3b5] transition-transform duration-150 ${isOpen ? "rotate-180" : ""}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth="2"
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M19 9l-7 7-7-7" />
        </svg>
      </button>

      {/* Popover Dropdown (Claude Desktop style) */}
      {isOpen && (
        <div
          ref={popoverRef}
          className="absolute bottom-full mb-2 left-0 z-[150] w-[340px] sm:w-[380px] rounded-2xl border border-[rgba(56,225,255,0.25)] bg-[#070d18] p-4 shadow-[0_16px_40px_rgba(0,0,0,0.9)] animate-in fade-in slide-in-from-bottom-2 duration-150 backdrop-blur-xl"
        >
          {/* Header */}
          <div className="flex items-center justify-between pb-3 border-b border-[rgba(255,255,255,0.07)]">
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs font-bold text-[#f0f6fc] tracking-wide uppercase">
                MODEL & REASONING CONTROL
              </span>
            </div>
            <span className="text-[10.5px] font-mono text-[#38e1ff] bg-[rgba(56,225,255,0.1)] px-2 py-0.5 rounded border border-[rgba(56,225,255,0.3)] uppercase">
              {currentProvider}
            </span>
          </div>

          {/* Section 1: Claude Desktop Thinking Effort Control */}
          <div className="py-3 border-b border-[rgba(255,255,255,0.07)]">
            <div className="flex items-center justify-between mb-1.5">
              <div className="flex items-center gap-1.5">
                <span className="text-sm">🧠</span>
                <span className="font-mono text-xs font-semibold text-[#f0f6fc]">Thinking Effort</span>
              </div>
              <span className="font-mono text-[10.5px] text-[#38e1ff]">
                {getEffortLabel(thinkingEffort)}
              </span>
            </div>
            <p className="text-[11px] font-sans text-[#8ea3b5] mb-2.5">
              Controls depth of step-by-step reasoning tokens before responding.
            </p>

            {/* Segmented Pill Selector (Off / Low / Medium / High) */}
            <div className="grid grid-cols-4 gap-1 rounded-xl border border-[rgba(255,255,255,0.08)] bg-[#040810] p-1">
              {(["off", "low", "medium", "high"] as const).map((lvl) => {
                const isActive = thinkingEffort === lvl;
                return (
                  <button
                    key={lvl}
                    type="button"
                    onClick={() => onChangeThinkingEffort(lvl)}
                    className={`rounded-lg py-1.5 text-xs font-mono font-semibold transition-all cursor-pointer capitalize ${
                      isActive
                        ? "bg-[#38e1ff] text-[#070d18] shadow-[0_0_12px_rgba(56,225,255,0.4)]"
                        : "text-[#8ea3b5] hover:text-[#f0f6fc] hover:bg-[rgba(255,255,255,0.05)]"
                    }`}
                  >
                    {lvl}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Section 2: Active Provider Picker — driven by the REAL backend
              provider registry (all 8, incl. xkiro). The static list is only
              a fallback for when the backend cannot be reached. */}
          <div className="py-3 border-b border-[rgba(255,255,255,0.07)]">
            <div className="flex items-center justify-between mb-1.5">
              <span className="font-mono text-xs font-semibold text-[#f0f6fc]">Brain Provider</span>
              <span className="text-[10px] font-mono text-[#62778c]">
                {(providers.length > 0 ? providers.length : Object.keys(PROVIDER_DEFAULT_MODELS).length)} available
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {(providers.length > 0
                ? providers.map((p) => p.id)
                : Object.keys(PROVIDER_DEFAULT_MODELS)
              ).map((provId) => {
                const isSelected = selectedProvider === provId;
                return (
                  <button
                    key={provId}
                    type="button"
                    onClick={() => setSelectedProvider(provId)}
                    className={`rounded-md px-2 py-0.5 text-[11px] font-mono uppercase transition-all cursor-pointer border ${
                      isSelected
                        ? "border-[#38e1ff] bg-[rgba(56,225,255,0.15)] text-[#38e1ff] font-bold"
                        : "border-[rgba(255,255,255,0.07)] bg-[#080f1a] text-[#718498] hover:text-[#f0f6fc]"
                    }`}
                  >
                    {provId}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Section 3: Model Search & Catalog */}
          <div className="pt-3">
            <div className="flex items-center justify-between mb-2">
              <span className="font-mono text-xs font-semibold text-[#f0f6fc]">Select Model</span>
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Filter models..."
                className="w-32 rounded-md border border-[rgba(255,255,255,0.1)] bg-[#040810] px-2 py-0.5 text-[11px] font-mono text-[#e8f1f7] placeholder:text-[#526375] outline-none focus:border-[#38e1ff]"
              />
            </div>

            {/* xkiro: free-only badge (catalog's real pricing) */}
            {showingFreeOnly && (
              <div className="mb-1.5 flex items-center gap-1.5 text-[10.5px] font-mono text-[#22c55e]">
                <span className="size-1.5 rounded-full bg-[#22c55e] shadow-[0_0_5px_#22c55e]" />
                Showing FREE models only (xkiro)
              </div>
            )}
            {usedFallback && (
              <div className="mb-1.5 text-[10.5px] font-mono text-[#8ea3b5]">
                Provider not reachable — showing common models
                {modelsError ? ` (${modelsError.slice(0, 40)})` : ""}
              </div>
            )}

            {/* Model List — real catalog from the backend */}
            <div className="max-h-[160px] overflow-y-auto space-y-1 pr-1 custom-scrollbar">
              {modelsLoading && (
                <div className="py-3 text-center text-xs font-mono text-[#62778c]">
                  Loading {selectedProvider} models…
                </div>
              )}
              {availableModels.map((m) => {
                const isActive = displayModel === m && currentProvider === selectedProvider;
                const free = modelFree[m] === true;
                return (
                  <div
                    key={m}
                    onClick={() => handleApplyModel(m)}
                    className={`flex items-center justify-between rounded-lg px-2.5 py-1.5 text-xs font-mono transition-all cursor-pointer ${
                      isActive
                        ? "bg-[#10243b] text-[#38e1ff] border border-[rgba(56,225,255,0.4)] font-bold shadow-[0_0_10px_rgba(56,225,255,0.2)]"
                        : "text-[#c2d3e2] hover:bg-[#0c1626] hover:text-[#f0f6fc] border border-transparent"
                    }`}
                  >
                    <span className="truncate flex items-center gap-1.5 min-w-0">
                      {free && (
                        <span className="shrink-0 rounded bg-[rgba(34,197,94,0.14)] border border-[rgba(34,197,94,0.4)] px-1 text-[8.5px] font-bold text-[#22c55e]">
                          FREE
                        </span>
                      )}
                      <span className="truncate">{m}</span>
                    </span>
                    {isActive ? (
                      <span className="text-[9.5px] uppercase text-[#38e1ff]">ACTIVE</span>
                    ) : (
                      <span className="text-[10px] text-[#526375] opacity-0 group-hover:opacity-100">Select</span>
                    )}
                  </div>
                );
              })}
              {!modelsLoading && availableModels.length === 0 && (
                <div className="py-3 text-center text-xs font-mono text-[#62778c]">
                  {modelsError ? `Could not load models: ${modelsError.slice(0, 60)}` : "No matching models found"}
                </div>
              )}
            </div>

            {/* Custom Model Input */}
            <div className="mt-2.5 pt-2 border-t border-[rgba(255,255,255,0.06)] flex items-center gap-1.5">
              <input
                type="text"
                value={customModelInput}
                onChange={(e) => setCustomModelInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && customModelInput.trim()) {
                    handleApplyModel(customModelInput.trim());
                    setCustomModelInput("");
                  }
                }}
                placeholder="Or type custom model..."
                className="flex-1 rounded-lg border border-[rgba(255,255,255,0.1)] bg-[#040810] px-2.5 py-1 text-xs font-mono text-[#e8f1f7] placeholder:text-[#526375] outline-none focus:border-[#38e1ff]"
              />
              <button
                type="button"
                onClick={() => {
                  if (customModelInput.trim()) {
                    handleApplyModel(customModelInput.trim());
                    setCustomModelInput("");
                  }
                }}
                className="rounded-lg bg-[#142338] border border-[rgba(56,225,255,0.4)] px-2.5 py-1 text-xs font-mono font-semibold text-[#38e1ff] hover:bg-[#1b314f] transition-all cursor-pointer"
              >
                Set
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
