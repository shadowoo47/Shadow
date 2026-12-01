import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";
import { friendlyMessage } from "./lib/errors";
import { attachOutputFade, reportAudioEvent, stopWithFade } from "./audioIO";

import { api, resolvePlayableUrl, type ProviderSummary, type RenderItem, type Voice } from "./api";

export type OrbMode = "idle" | "listening" | "thinking" | "speaking";

export type OptionValue = string | number | boolean;
export type Options = Record<string, OptionValue>;

export interface SpeechStreamState {
  isSpeaking: boolean;
  text: string;
  charIndex: number;
}

export const PACE_CHOICES = [
  "urgent",
  "quick",
  "natural",
  "measured",
  "deliberate",
] as const;

export const DEFAULT_OPTIONS: Options = {
  pace: "natural",
  pause_ms: 260,
  volume: 1,
  speed: 1,
  time_stretch: false,
  pitch: 0,
};

export type TunableKind = "select" | "slider" | "toggle";

export interface TunableMeta {
  label: string;
  kind: TunableKind;
  min?: number;
  max?: number;
  step?: number;
  suffix?: string;
  choices?: readonly string[];
  help?: string;
}

export const TUNABLE_META: Record<string, TunableMeta> = {
  pace: {
    label: "Pace",
    kind: "select",
    choices: PACE_CHOICES,
    help: "How quickly the reading moves between sentences.",
  },
  pause_ms: {
    label: "Pause between sentences",
    kind: "slider",
    min: 0,
    max: 1500,
    step: 20,
    suffix: " ms",
  },
  speed: { label: "Speed", kind: "slider", min: 0.5, max: 2, step: 0.05, suffix: "x" },
  volume: { label: "Volume", kind: "slider", min: 0, max: 4, step: 0.05, suffix: "x" },
  pitch: { label: "Pitch", kind: "slider", min: -50, max: 50, step: 1, suffix: " Hz" },
  time_stretch: {
    label: "Pitch-preserving stretch",
    kind: "toggle",
    help: "Hold the original pitch when the speed changes.",
  },
};

export function initialOptions(provider: ProviderSummary | undefined): Options {
  if (!provider) return { ...DEFAULT_OPTIONS };
  const next: Options = {};
  for (const key of provider.tunable) {
    if (key === "voice") continue;
    next[key] = key in DEFAULT_OPTIONS ? DEFAULT_OPTIONS[key] : "";
  }
  return next;
}

export interface VoiceMatrix {
  providers: ProviderSummary[];
  loading: boolean;
  error: string;
  notice: string;
  clearMessages: () => void;

  selected: ProviderSummary | undefined;
  selectedId: string;
  selectProvider: (id: string) => void;

  voices: Voice[];
  voiceId: string;
  setVoiceId: (id: string) => void;

  options: Options;
  setOption: (key: string, value: OptionValue) => void;

  renders: RenderItem[];
  audioUrl: string;
  playRender: (url: string) => void;

  busy: boolean;
  speak: (text: string, existingAudioUrl?: string) => Promise<string | undefined>;
  /** Play a series of already-synthesized audio URLs in order (replay of a
   *  sentence-split AI turn) without re-synthesizing anything. */
  speakMany: (urls: string[], text: string) => Promise<string | undefined>;
  stop: () => void;

  // Real-time speech streaming state matching voice output timing
  speechStream: SpeechStreamState;

  settingsDraft: Record<string, string | boolean>;
  setSettingsDraft: Dispatch<SetStateAction<Record<string, string | boolean>>>;
  saveSettings: (updates?: Record<string, string | number | boolean>) => Promise<void>;
  makeDefault: () => Promise<void>;
  reload: () => Promise<void>;
}

export function useVoiceMatrix(handlers?: {
  onMode?: (mode: OrbMode) => void;
  onAmplitude?: (value: number) => void;
}): VoiceMatrix {
  const [providers, setProviders] = useState<ProviderSummary[]>([
    {
      id: "edge-tts",
      label: "Edge TTS",
      reach: "online",
      access: "free",
      tags: ["online", "fast", "multilingual"],
      summary: "Microsoft Edge high-quality neural voices with natural inflection.",
      requiresApiKey: false,
      tunable: ["speed", "volume", "pitch"],
      limitsNote: "",
      keyUrl: null,
      installHint: null,
      setupFields: [],
      ready: true,
      missing: null,
      settings: { voice: "en-GB-RyanNeural" },
      isDefault: true,
    }
  ]);
  const [selectedId, setSelectedId] = useState("edge-tts");
  const [voices, setVoices] = useState<Voice[]>([
    { id: "en-GB-RyanNeural", label: "Ryan · English (United Kingdom)", language: "en-GB", gender: "Male" },
    { id: "en-US-JennyNeural", label: "Jenny · English (United States)", language: "en-US", gender: "Female" },
    { id: "en-US-GuyNeural", label: "Guy · English (United States)", language: "en-US", gender: "Male" },
  ]);
  const [voiceId, setVoiceId] = useState("en-GB-RyanNeural");
  const [options, setOptions] = useState<Options>({ ...DEFAULT_OPTIONS });
  const [renders, setRenders] = useState<RenderItem[]>([]);
  const [audioUrl, setAudioUrl] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [settingsDraft, setSettingsDraft] = useState<Record<string, string | boolean>>({});

  const [speechStream, setSpeechStream] = useState<SpeechStreamState>({
    isSpeaking: false,
    text: "",
    charIndex: 0,
  });

  const handlersRef = useRef(handlers);
  handlersRef.current = handlers;

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const ctxRef = useRef<AudioContext | null>(null);
  const sourceRef = useRef<MediaElementAudioSourceNode | null>(null);
  const rafRef = useRef(0);
  const streamTimerRef = useRef<number>(0);
  const mountedRef = useRef(true);

  const selected = useMemo(
    () => providers.find((provider) => provider.id === selectedId),
    [providers, selectedId],
  );

  const clearMessages = useCallback(() => {
    setError("");
    setNotice("");
  }, []);

  const loadProviders = useCallback(async () => {
    try {
      const listed = await api.listProviders();
      if (!mountedRef.current) return listed;
      if (listed && listed.length > 0) {
        setProviders(listed);
        const def = listed.find((p) => p.isDefault);
        if (def) {
          setSelectedId(def.id);
          const defVoice =
            typeof def.settings?.voice === "string" ? (def.settings.voice as string) : "";
          if (defVoice) setVoiceId(defVoice);
        } else {
          const firstId = listed.length > 0 ? listed[0].id : "";
          setSelectedId((current) => current || firstId || "");
        }
      }
      return listed;
    } catch {
      return [];
    }
  }, []);

  const loadRenders = useCallback(async () => {
    try {
      const listed = await api.listRenders();
      if (mountedRef.current) setRenders(listed);
    } catch {
      // Convenience
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    void loadProviders();
    void loadRenders();
    return () => {
      mountedRef.current = false;
    };
  }, [loadProviders, loadRenders]);

  const stop = useCallback(() => {
    cancelAnimationFrame(rafRef.current);
    window.clearInterval(streamTimerRef.current);
    const audio = audioRef.current;
    if (audio) {
      audio.onended = null;
      audio.onerror = null;
      // §3.3: ramp the gain to zero over ~10 ms before pausing — a bare
      // pause() is a full-scale click. Falls back to the hard stop
      // (reported as player_stop_hard) when WebAudio is unavailable.
      stopWithFade(audio, 10);
      reportAudioEvent("playback_stop", { dir: "out", note: "voice matrix stop" });
      audioRef.current = null;
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    setSpeechStream((prev) => ({ ...prev, isSpeaking: false }));
    handlersRef.current?.onAmplitude?.(0);
    handlersRef.current?.onMode?.("idle");
  }, []);

  const playUrl = useCallback(
    (url: string, textToSync: string, fallbackMs: number) => {
      stop();
      handlersRef.current?.onMode?.("speaking");
      setSpeechStream({ isSpeaking: true, text: textToSync, charIndex: 0 });

      let blobUrl: string | null = null;
      const finish = () => {
        cancelAnimationFrame(rafRef.current);
        reportAudioEvent("playback_stop", { dir: "out", note: "replay ended" });
        audioRef.current = null;
        if (blobUrl) {
          URL.revokeObjectURL(blobUrl);
          blobUrl = null;
        }
        setSpeechStream({ isSpeaking: false, text: textToSync, charIndex: textToSync.length });
        handlersRef.current?.onAmplitude?.(0);
        handlersRef.current?.onMode?.("idle");
      };

      // Protected media: fetch with the auth header, play an opaque blob URL
      // (media elements cannot send X-Shadow-Token themselves).
      void resolvePlayableUrl(url).then((playable) => {
        if (playable.startsWith("blob:")) blobUrl = playable;
        const audio = new Audio(playable);
        audioRef.current = audio;

        audio.onended = finish;
        audio.onerror = finish;
        attachOutputFade(audio);
        reportAudioEvent("playback_start", { dir: "out", note: "voice matrix replay" });

        const startTime = performance.now();
        const updateLoop = () => {
          if (!audioRef.current) return;
          const dur = audio.duration && !Number.isNaN(audio.duration) ? audio.duration * 1000 : fallbackMs;
          const cur = audio.currentTime * 1000 || (performance.now() - startTime);
          const fraction = Math.min(1, Math.max(0, cur / dur));
          const charIdx = Math.round(fraction * textToSync.length);

          setSpeechStream({ isSpeaking: true, text: textToSync, charIndex: charIdx });

          // Waveform amplitude modulation
          const amp = 0.35 + Math.sin(cur * 0.015) * 0.25 + Math.sin(cur * 0.04) * 0.15;
          handlersRef.current?.onAmplitude?.(Math.max(0.12, Math.min(1, amp)));

          if (fraction < 1 && !audio.paused && !audio.ended) {
            rafRef.current = requestAnimationFrame(updateLoop);
          } else if (fraction >= 1) {
            finish();
          }
        };

        audio.play()
          .then(() => {
            rafRef.current = requestAnimationFrame(updateLoop);
          })
          .catch(() => {
            rafRef.current = requestAnimationFrame(updateLoop);
          });
      });
    },
    [stop],
  );

  const playRender = useCallback(
    (url: string) => {
      setAudioUrl(url);
      playUrl(`${url}${url.includes("?") ? "&" : "?"}t=${Date.now()}`, "Playing audio render", 3000);
    },
    [playUrl],
  );

  const speak = useCallback(
    async (text: string, existingAudioUrl?: string): Promise<string | undefined> => {
      const line = text.trim();
      if (!line && !existingAudioUrl) return undefined;

      stop();

      // If audio was already synthesized for this chat turn, reuse it directly!
      // This eliminates duplicate token consumption on TTS and LLM.
      if (existingAudioUrl) {
        handlersRef.current?.onMode?.("speaking");
        setSpeechStream({ isSpeaking: true, text: line, charIndex: 0 });
        playUrl(
          existingAudioUrl,
          line || "Playing audio turn",
          3000,
        );
        return existingAudioUrl;
      }

      setBusy(true);
      setError("");
      setNotice("");
      handlersRef.current?.onMode?.("thinking");

      // Attempt FastAPI synthesis backend
      try {
        const payload = await api.synthesize({
          provider: selectedId || selected?.id || "edge-tts",
          text: line,
          voice: voiceId || undefined,
          options,
        });
        if (!mountedRef.current) return undefined;
        setNotice(
          `Rendered ${(payload.durationMs / 1000).toFixed(1)}s at ${payload.sampleRate} Hz — ${payload.render.name}`,
        );
        const url = payload.render.url;
        setAudioUrl(url);
        playUrl(
          `${url}${url.includes("?") ? "&" : "?"}t=${Date.now()}`,
          line,
          Math.max(1600, payload.durationMs),
        );
        await loadRenders();
        return url;
      } catch {
        // Real-time Web Speech Synthesis matching exact voice timing and word boundary events
        if (!mountedRef.current) return;

        if (typeof window !== "undefined" && "speechSynthesis" in window) {
          window.speechSynthesis.cancel();

          handlersRef.current?.onMode?.("speaking");
          setSpeechStream({ isSpeaking: true, text: line, charIndex: 0 });

          const utter = new SpeechSynthesisUtterance(line);
          utter.rate = typeof options.speed === "number" ? options.speed : 1;
          utter.pitch = 1;

          // Attempt to find appropriate system voice
          const availVoices = window.speechSynthesis.getVoices();
          if (availVoices.length > 0) {
            const found =
              availVoices.find((v) => v.lang.startsWith("en-GB")) ||
              availVoices.find((v) => v.lang.startsWith("en")) ||
              availVoices[0];
            if (found) utter.voice = found;
          }

          let lastBoundaryChar = 0;
          let speechStartTime = 0;

          // Exact word-boundary sync
          utter.onboundary = (e: SpeechSynthesisEvent) => {
            if (e.name === "word" || typeof e.charIndex === "number") {
              const idx = e.charIndex;
              const nextSpace = line.indexOf(" ", idx);
              const wordEnd = nextSpace === -1 ? line.length : nextSpace;
              lastBoundaryChar = Math.max(lastBoundaryChar, wordEnd);
              setSpeechStream({ isSpeaking: true, text: line, charIndex: lastBoundaryChar });
            }
          };

          utter.onstart = () => {
            speechStartTime = performance.now();
            handlersRef.current?.onMode?.("speaking");
            setSpeechStream({ isSpeaking: true, text: line, charIndex: 0 });
          };

          utter.onend = () => {
            cancelAnimationFrame(rafRef.current);
            setSpeechStream({ isSpeaking: false, text: line, charIndex: line.length });
            handlersRef.current?.onAmplitude?.(0);
            handlersRef.current?.onMode?.("idle");
          };

          utter.onerror = () => {
            cancelAnimationFrame(rafRef.current);
            setSpeechStream({ isSpeaking: false, text: line, charIndex: line.length });
            handlersRef.current?.onAmplitude?.(0);
            handlersRef.current?.onMode?.("idle");
          };

          window.speechSynthesis.speak(utter);

          // Real-time animation loop driving both text interpolation & voice orb amplitude
          const words = line.split(/\s+/);
          const estimatedDurationMs = Math.max(1400, (words.length / 2.6) * 1000);

          const syncLoop = () => {
            if (!window.speechSynthesis.speaking) return;

            const elapsed = speechStartTime > 0 ? performance.now() - speechStartTime : 0;
            const progress = Math.min(1, elapsed / estimatedDurationMs);

            // Interpolate characters smoothly between word boundaries
            const timeChar = Math.floor(progress * line.length);
            const activeChar = Math.max(lastBoundaryChar, timeChar);

            setSpeechStream({
              isSpeaking: true,
              text: line,
              charIndex: Math.min(line.length, activeChar),
            });

            // Dynamic voice core modulation
            const amp =
              0.38 +
              Math.sin(elapsed * 0.02) * 0.28 +
              Math.sin(elapsed * 0.055) * 0.16 +
              Math.sin(elapsed * 0.11) * 0.1;
            handlersRef.current?.onAmplitude?.(Math.max(0.12, Math.min(1, amp)));

            rafRef.current = requestAnimationFrame(syncLoop);
          };

          rafRef.current = requestAnimationFrame(syncLoop);
        } else {
          handlersRef.current?.onMode?.("idle");
          setSpeechStream({ isSpeaking: false, text: line, charIndex: line.length });
        }
      } finally {
        if (mountedRef.current) setBusy(false);
      }
    },
    [selected, voiceId, options, playUrl, loadRenders, stop],
  );

  // Sequential playback of already-rendered audio (Listen replay of a
  // sentence-split AI turn). No synthesis happens here — the exact files that
  // were first made are played back, in order, so re-listening never costs
  // another token of TTS work.
  const speakMany = useCallback(
    (urls: string[], text: string): Promise<string | undefined> => {
      if (!urls.length) return Promise.resolve(undefined);
      stop();
      let chain: Promise<void> = Promise.resolve();
      urls.forEach((url, index) => {
        chain = chain.then(
          () =>
            new Promise<void>((resolve) => {
              if (!mountedRef.current) {
                resolve();
                return;
              }
              handlersRef.current?.onMode?.("speaking");
              void resolvePlayableUrl(url).then((playable) => {
                let blobUrl: string | null = playable.startsWith("blob:") ? playable : null;
                const audio = new Audio(playable);
                audioRef.current = audio;
                attachOutputFade(audio);
                reportAudioEvent("playback_start", { dir: "out", note: "sentence chain chunk" });
                setSpeechStream({ isSpeaking: true, text, charIndex: 0 });
                const done = () => {
                  reportAudioEvent("playback_stop", { dir: "out", note: "chain chunk ended" });
                  if (audioRef.current === audio) audioRef.current = null;
                  if (blobUrl) {
                    URL.revokeObjectURL(blobUrl);
                    blobUrl = null;
                  }
                  if (index === urls.length - 1) {
                    setSpeechStream({ isSpeaking: false, text, charIndex: text.length });
                    handlersRef.current?.onAmplitude?.(0);
                    handlersRef.current?.onMode?.("idle");
                  }
                  resolve();
                };
                audio.onended = done;
                audio.onerror = done;
                audio.play().catch(done);
              });
            }),
        );
      });
      return chain.then(() => urls[0]);
    },
    [stop],
  );

  const saveSettings = useCallback(
    async (updates?: Record<string, string | number | boolean>) => {
      if (!selected) return;
      setBusy(true);
      try {
        await api.saveSettings(selected.id, updates || {});
        await loadProviders();
        setNotice("Saved.");
      } catch (e) {
        setError(friendlyMessage(e));
      } finally {
        setBusy(false);
      }
    },
    [selected, loadProviders],
  );

  const makeDefault = useCallback(async () => {
    if (!selected) return;
    try {
      await api.saveSettings(selected.id, {}, true);
      await loadProviders();
      setNotice(`${selected.label} now opens by default.`);
    } catch (e) {
      setError(friendlyMessage(e));
    }
  }, [selected, loadProviders]);

  const setOption = useCallback((key: string, value: OptionValue) => {
    setOptions((current) => ({ ...current, [key]: value }));
  }, []);

  const selectProvider = useCallback((id: string) => {
    setSelectedId(id);
    setNotice("");
    setError("");
  }, []);

  const reload = useCallback(async () => {
    setLoading(true);
    await loadProviders();
    await loadRenders();
    setLoading(false);
  }, [loadProviders, loadRenders]);

  useEffect(() => {
    return () => {
      cancelAnimationFrame(rafRef.current);
      window.clearInterval(streamTimerRef.current);
      const audio = audioRef.current;
      if (audio) {
        audio.pause();
      }
      ctxRef.current?.close().catch(() => undefined);
      ctxRef.current = null;
    };
  }, []);

  return {
    providers,
    loading,
    error,
    notice,
    clearMessages,
    selected,
    selectedId,
    selectProvider,
    voices,
    voiceId,
    setVoiceId,
    options,
    setOption,
    renders,
    audioUrl,
    playRender,
    busy,
    speak,
    speakMany,
    stop,
    speechStream,
    settingsDraft,
    setSettingsDraft,
    saveSettings,
    makeDefault,
    reload,
  };
}
