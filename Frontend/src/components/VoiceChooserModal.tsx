import React, { useEffect, useMemo, useState } from "react";
import { friendlyMessage } from "../lib/errors";
import { api, resolvePlayableUrl, type Voice } from "../api";

export interface VoiceChooserModalProps {
  open: boolean;
  onClose: () => void;
  currentProvider: string;
  currentVoiceId: string;
  onSelectVoice: (providerId: string, voiceId: string, voiceLabel?: string) => void;
}

const PROVIDER_OPTIONS = [
  { id: "edge-tts", label: "Edge TTS", badge: "Online Free", badgeColor: "border-[#38e1ff] text-[#38e1ff]" },
  { id: "piper", label: "Piper Neural", badge: "Offline Fast", badgeColor: "border-[#22c55e] text-[#22c55e]" },
  { id: "pocket-tts", label: "Pocket-TTS", badge: "Offline Neural", badgeColor: "border-[#22c55e] text-[#22c55e]" },
  { id: "elevenlabs", label: "ElevenLabs", badge: "Free Starter", badgeColor: "border-[#eab308] text-[#eab308]" },
  { id: "gemini", label: "Gemini 2.5", badge: "Online Neural", badgeColor: "border-[#38e1ff] text-[#38e1ff]" },
];

export const VoiceChooserModal: React.FC<VoiceChooserModalProps> = ({
  open,
  onClose,
  currentProvider,
  currentVoiceId,
  onSelectVoice,
}) => {
  const [selectedProvider, setSelectedProvider] = useState<string>(currentProvider || "edge-tts");
  const [voices, setVoices] = useState<Voice[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Filters
  const [genderFilter, setGenderFilter] = useState<"all" | "Female" | "Male" | "Custom">("all");
  const [toneFilter, setToneFilter] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [previewingId, setPreviewingId] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setSelectedProvider(currentProvider || "edge-tts");
    }
  }, [open, currentProvider]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    setError(null);

    api
      .listVoices(selectedProvider)
      .then((data) => {
        if (!cancelled) {
          setVoices(data || []);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(friendlyMessage(err));
          setVoices([]);
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [open, selectedProvider]);

  // Extract unique tone tags for current voice list
  const availableTones = useMemo(() => {
    const tones = new Set<string>();
    for (const v of voices) {
      if (v.tone) {
        tones.add(v.tone);
      }
    }
    return Array.from(tones);
  }, [voices]);

  // Filtered voice catalog
  const filteredVoices = useMemo(() => {
    return voices.filter((v) => {
      // Gender filter
      if (genderFilter !== "all") {
        if (genderFilter === "Custom" && v.gender !== "Custom") return false;
        if (genderFilter !== "Custom" && v.gender.toLowerCase() !== genderFilter.toLowerCase()) return false;
      }
      // Tone filter
      if (toneFilter !== "all" && v.tone !== toneFilter) {
        return false;
      }
      // Search query — FUZZY, case-insensitive, no strict/exact matching:
      // typing "e" shows every voice whose first word starts with "e"
      // (e.g. all English/Emma/Ellie voices); typing "E" is treated exactly
      // the same as "e". A substring match still works as a fallback for
      // longer queries.
      if (searchQuery.trim()) {
        const q = searchQuery.trim().toLowerCase(); // "E" → "e"
        const startsWithQ = (s: string) => {
          const ls = s.toLowerCase();
          if (ls.startsWith(q)) return true;
          return ls
            .split(/[\s\-_/+,()]+/)
            .filter(Boolean)
            .some((word) => word.startsWith(q));
        };
        const fields = [v.label, v.id, v.language || "", v.tone || "", v.gender || ""];
        const fuzzyMatch = fields.some((f) => startsWithQ(f));
        const anywhere = fields.some((f) => f.toLowerCase().includes(q));
        if (!fuzzyMatch && !anywhere) return false;
      }
      return true;
    });
  }, [voices, genderFilter, toneFilter, searchQuery]);

  const handlePreview = async (voice: Voice, e: React.MouseEvent) => {
    e.stopPropagation();
    if (previewingId === voice.id) {
      setPreviewingId(null);
      return;
    }
    setPreviewingId(voice.id);
    try {
      const phrase = `Hello, this is ${voice.label.split("·")[0].trim()} speaking with the ${selectedProvider} voice synthesizer.`;
      const res = await api.synthesize({
        provider: selectedProvider,
        voice: voice.id,
        text: phrase,
      });
      if (res?.render?.url) {
        const playable = await resolvePlayableUrl(res.render.url);
        const audio = new Audio(playable);
        const release = () => {
          if (playable.startsWith("blob:")) URL.revokeObjectURL(playable);
        };
        audio.onended = () => {
          setPreviewingId(null);
          release();
        };
        audio.onerror = () => {
          setPreviewingId(null);
          release();
        };
        await audio.play();
      } else {
        setPreviewingId(null);
      }
    } catch (err) {
      console.warn("Preview playback failed:", err);
      setPreviewingId(null);
    }
  };

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[120] flex items-center justify-center bg-black/75 backdrop-blur-md p-4 animate-in fade-in duration-200"
      onClick={onClose}
    >
      <div
        className="relative flex flex-col w-full max-w-4xl max-h-[88vh] rounded-2xl border border-[rgba(56,225,255,0.22)] bg-[#070c14] shadow-[0_16px_48px_rgba(0,0,0,0.85)] overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Modal Header */}
        <div className="flex items-center justify-between border-b border-[rgba(255,255,255,0.08)] px-6 py-4 bg-[#0a101b]">
          <div className="flex items-center gap-3">
            <div className="flex size-9 items-center justify-center rounded-xl bg-[rgba(56,225,255,0.12)] border border-[rgba(56,225,255,0.3)] text-[#38e1ff]">
              <svg className="size-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
                <path strokeLinecap="round" strokeLinejoin="round" d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 100-6 3 3 0 000 6z" />
              </svg>
            </div>
            <div>
              <h2 className="font-mono text-base font-bold text-[#f0f6fc] tracking-wide">VOICE CATALOG & CHOOSER</h2>
              <p className="font-sans text-xs text-[#8ea3b5]">
                Select natural AI voice with gender and personality tone classification
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex size-8 items-center justify-center rounded-lg text-[#8ea3b5] hover:text-[#f0f6fc] hover:bg-[rgba(255,255,255,0.08)] transition-all cursor-pointer"
          >
            ✕
          </button>
        </div>

        {/* Provider Switcher Bar */}
        <div className="flex flex-wrap items-center gap-2 border-b border-[rgba(255,255,255,0.06)] px-6 py-2.5 bg-[#080d16]">
          <span className="text-[11px] font-mono text-[#62778c] uppercase tracking-wider mr-1">Provider:</span>
          {PROVIDER_OPTIONS.map((prov) => {
            const isSelected = selectedProvider === prov.id;
            return (
              <button
                key={prov.id}
                type="button"
                onClick={() => {
                  setSelectedProvider(prov.id);
                  setToneFilter("all");
                }}
                className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-mono font-semibold transition-all cursor-pointer border ${
                  isSelected
                    ? "bg-[#102236] border-[#38e1ff] text-[#38e1ff] shadow-[0_0_12px_rgba(56,225,255,0.25)]"
                    : "bg-[#0b121e] border-[rgba(255,255,255,0.08)] text-[#8ea3b5] hover:text-[#f0f6fc] hover:border-[rgba(255,255,255,0.18)]"
                }`}
              >
                <span>{prov.label}</span>
                <span className={`text-[9.5px] px-1 py-0.2 rounded border ${prov.badgeColor}`}>
                  {prov.badge}
                </span>
              </button>
            );
          })}
        </div>

        {/* Filters & Search Row */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[rgba(255,255,255,0.06)] px-6 py-3 bg-[#070b13]">
          {/* Gender Filter Segment */}
          <div className="flex items-center gap-1 rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#0c1422] p-0.5">
            {(["all", "Female", "Male", "Custom"] as const).map((gender) => (
              <button
                key={gender}
                type="button"
                onClick={() => setGenderFilter(gender)}
                className={`rounded-md px-2.5 py-1 text-xs font-mono font-semibold transition-all cursor-pointer ${
                  genderFilter === gender
                    ? "bg-[#38e1ff] text-[#070b12] shadow"
                    : "text-[#8ea3b5] hover:text-[#f0f6fc]"
                }`}
              >
                {gender === "all" ? "All Voices" : gender}
              </button>
            ))}
          </div>

          {/* Tone Selector */}
          {availableTones.length > 0 && (
            <div className="flex items-center gap-1.5">
              <span className="text-[11px] font-mono text-[#62778c]">Tone:</span>
              <select
                value={toneFilter}
                onChange={(e) => setToneFilter(e.target.value)}
                className="rounded-lg border border-[rgba(255,255,255,0.1)] bg-[#0b121e] px-2.5 py-1 text-xs font-mono text-[#e8f1f7] outline-none cursor-pointer focus:border-[#38e1ff]"
              >
                <option value="all">All Personalities & Tones</option>
                {availableTones.map((tone) => (
                  <option key={tone} value={tone} className="bg-[#070c14]">
                    {tone}
                  </option>
                ))}
              </select>
            </div>
          )}

          {/* Search Box */}
          <div className="relative min-w-[200px] flex-1 max-w-xs">
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search voice, language, accent..."
              className="w-full rounded-lg border border-[rgba(255,255,255,0.1)] bg-[#0b121e] px-3 py-1 text-xs font-mono text-[#e8f1f7] placeholder:text-[#526375] outline-none focus:border-[#38e1ff]"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery("")}
                className="absolute right-2 top-1 text-xs text-[#718498] hover:text-[#f0f6fc]"
              >
                ✕
              </button>
            )}
          </div>
        </div>

        {/* ElevenLabs Free Tier Notice */}
        {selectedProvider === "elevenlabs" && (
          <div className="flex items-center gap-2 border-b border-[rgba(234,179,8,0.2)] bg-[rgba(234,179,8,0.06)] px-6 py-2 text-xs font-mono text-[#facc15]">
            <span className="text-sm">ℹ</span>
            <span>Displaying 24 official free-tier starter voices. Zero paid quota or credit card required.</span>
          </div>
        )}

        {/* Voice List Scroll Area */}
        <div className="flex-1 overflow-y-auto p-6 space-y-2.5">
          {loading ? (
            <div className="flex flex-col items-center justify-center py-16 text-[#8ea3b5]">
              <div className="size-7 border-2 border-[#38e1ff] border-t-transparent rounded-full animate-spin mb-3" />
              <p className="font-mono text-xs">Loading voice catalog for {selectedProvider}...</p>
            </div>
          ) : error ? (
            <div className="rounded-xl border border-[rgba(239,68,68,0.3)] bg-[rgba(239,68,68,0.08)] p-4 text-xs font-mono text-[#ef4444]">
              Failed to load voices: {error}
            </div>
          ) : filteredVoices.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-16 text-[#62778c]">
              <p className="font-mono text-sm">No voices matched the selected filters.</p>
              <button
                type="button"
                onClick={() => {
                  setGenderFilter("all");
                  setToneFilter("all");
                  setSearchQuery("");
                }}
                className="mt-2 text-xs font-mono text-[#38e1ff] underline cursor-pointer"
              >
                Reset filters
              </button>
            </div>
          ) : (
            (() => {
              // Gender sections: male and female voices are listed in
              // SEPARATE sections (the data from every provider is verified
              // correct — the old single flat grid just interleaved them,
              // which read as "male voice in the female list").
              const isMale = (v: Voice) => (v.gender || "").toLowerCase() === "male";
              const isFemale = (v: Voice) => (v.gender || "").toLowerCase() === "female";
              const groups = [
                { title: "MALE VOICES", accent: "#60a5fa", items: filteredVoices.filter(isMale) },
                { title: "FEMALE VOICES", accent: "#f472b6", items: filteredVoices.filter(isFemale) },
                {
                  title: "OTHER / CUSTOM VOICES",
                  accent: "#22c55e",
                  items: filteredVoices.filter((v) => !isMale(v) && !isFemale(v)),
                },
              ].filter((g) => g.items.length > 0);
              return groups.map((g) => (
                <div key={g.title}>
                  <div className="flex items-center gap-2 mb-2.5 mt-5 first:mt-0">
                    <span
                      className="size-2 rounded-full"
                      style={{ background: g.accent, boxShadow: `0 0 6px ${g.accent}` }}
                    />
                    <span className="font-mono text-[11px] font-bold tracking-widest text-[#cbd5e1]">
                      {g.title} · {g.items.length}
                    </span>
                    <div className="h-px flex-1 bg-[rgba(255,255,255,0.06)]" />
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {g.items.map((voice) => {

                const isActive =
                  selectedProvider === currentProvider &&
                  voice.id === currentVoiceId;
                const isFemale = voice.gender.toLowerCase() === "female";
                const isMale = voice.gender.toLowerCase() === "male";

                return (
                  <div
                    key={voice.id}
                    onClick={() => {
                      onSelectVoice(selectedProvider, voice.id, voice.label);
                      onClose();
                    }}
                    className={`group relative flex flex-col justify-between rounded-xl border p-3.5 transition-all cursor-pointer ${
                      isActive
                        ? "border-[#38e1ff] bg-[#0f2136] shadow-[0_0_16px_rgba(56,225,255,0.22)] ring-1 ring-[#38e1ff]"
                        : "border-[rgba(255,255,255,0.07)] bg-[#0b121e] hover:border-[rgba(56,225,255,0.4)] hover:bg-[#0d1727]"
                    }`}
                  >
                    <div>
                      {/* Top Row: Name and Badges */}
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span
                            className={`size-2.5 rounded-full ${
                              isActive ? "bg-[#38e1ff] animate-pulse" : "bg-[#425466]"
                            }`}
                          />
                          <span className="font-mono text-[13px] font-bold text-[#f0f6fc] group-hover:text-[#38e1ff] transition-colors">
                            {voice.label}
                          </span>
                        </div>

                        {isActive && (
                          <span className="rounded border border-[#38e1ff] bg-[rgba(56,225,255,0.15)] px-1.5 py-0.5 text-[9px] font-mono font-bold uppercase text-[#38e1ff]">
                            ACTIVE
                          </span>
                        )}
                      </div>

                      {/* Middle Row: Gender & Personality / Tone Badges */}
                      <div className="mt-2 flex flex-wrap items-center gap-1.5">
                        {voice.gender && (
                          <span
                            className={`rounded-md px-1.5 py-0.5 text-[10px] font-mono font-semibold border ${
                              isFemale
                                ? "border-[rgba(244,114,182,0.4)] bg-[rgba(244,114,182,0.1)] text-[#f472b6]"
                                : isMale
                                ? "border-[rgba(96,165,250,0.4)] bg-[rgba(96,165,250,0.1)] text-[#60a5fa]"
                                : "border-[rgba(34,197,94,0.4)] bg-[rgba(34,197,94,0.1)] text-[#22c55e]"
                            }`}
                          >
                            {voice.gender}
                          </span>
                        )}

                        {voice.tone && (
                          <span className="rounded-md border border-[rgba(255,255,255,0.1)] bg-[#121b2b] px-1.5 py-0.5 text-[10px] font-mono text-[#cbd5e1]">
                            🎭 {voice.tone}
                          </span>
                        )}

                        {voice.language && (
                          <span className="rounded-md border border-[rgba(255,255,255,0.08)] bg-[#080d16] px-1.5 py-0.5 text-[10px] font-mono text-[#8ea3b5]">
                            🌐 {voice.language}
                          </span>
                        )}

                      </div>
                    </div>

                    {/* Bottom Row: Actions */}
                    <div className="mt-3 flex items-center justify-between border-t border-[rgba(255,255,255,0.06)] pt-2.5">
                      <button
                        type="button"
                        onClick={(e) => handlePreview(voice, e)}
                        className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11px] font-mono transition-all cursor-pointer border ${
                          previewingId === voice.id
                            ? "border-[#ef4444] bg-[rgba(239,68,68,0.15)] text-[#ef4444]"
                            : "border-[rgba(56,225,255,0.3)] bg-[rgba(56,225,255,0.06)] text-[#38e1ff] hover:bg-[rgba(56,225,255,0.15)]"
                        }`}
                        title="Hear voice preview"
                      >
                        {previewingId === voice.id ? (
                          <>
                            <span className="size-2 rounded-full bg-[#ef4444] animate-ping" />
                            <span>Playing...</span>
                          </>
                        ) : (
                          <>
                            <svg className="size-3" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
                              <path strokeLinecap="round" strokeLinejoin="round" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z" />
                              <path strokeLinecap="round" strokeLinejoin="round" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                            </svg>
                            <span>Preview</span>
                          </>
                        )}
                      </button>

                      <span className="text-[11px] font-mono text-[#38e1ff] group-hover:underline">
                        {isActive ? "Currently Selected" : "Click to Select →"}
                      </span>
                    </div>
                  </div>
                );
                    })}
                  </div>
                </div>
              ));
            })()
          )}
        </div>

        {/* Modal Footer */}
        <div className="flex items-center justify-between border-t border-[rgba(255,255,255,0.08)] px-6 py-3 bg-[#0a101b] text-xs font-mono text-[#62778c]">
          <span>
            Showing {filteredVoices.length} voices for {selectedProvider}
          </span>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg bg-[#142030] px-4 py-1.5 text-xs font-mono font-semibold text-[#f0f6fc] hover:bg-[#1a2c44] transition-all cursor-pointer"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
};
