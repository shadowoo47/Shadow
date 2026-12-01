import { useCallback, useRef, useState } from "react";
import { api, apiError, NexusMessage, resolvePlayableUrl } from "./api";
import { authHeaders } from "./auth";
import { emitActivity, emitClassification } from "./jarvis";
import { AppError, friendlyMessage } from "./lib/errors";
import { getConversationId } from "./lib/conversation";
import {
  attachOutputFade,
  ensureAudioConfig,
  fadeIn,
  getOutputFadeMs,
  reportAudioEvent,
  stopWithFade,
} from "./audioIO";

const SENTENCE_SPLIT_REGEX = /([.!?;\n]+)\s*/;

// First audio fast: the FIRST chunk of a reply may break at a clause
// (, : — ;) once it has this many words, instead of waiting for a full
// sentence. Later chunks keep the longer comma rule below.
const FIRST_CHUNK_MIN_WORDS = 4;
const FIRST_CHUNK_SPLIT = /[,:—]\s/;

// Synthesis requests allowed in flight at once (pipelining).
const SYNTH_PARALLEL = 2;
let synthInFlight = 0;
const synthWaiters: Array<() => void> = [];
function withSynthSlot<T>(fn: () => Promise<T>): Promise<T> {
  const start = (): Promise<T> => {
    synthInFlight += 1;
    return fn().finally(() => {
      synthInFlight -= 1;
      synthWaiters.shift()?.();
    });
  };
  if (synthInFlight < SYNTH_PARALLEL) return start();
  return new Promise<void>((r) => synthWaiters.push(r)).then(start);
}

function cleanTextForSpeech(raw: string): string {
  return raw
    // §9: TTS must never read an ellipsis ("dot dot dot" — owner's
    // run seq 441 spoke the "…" the truncation appended).
    .replace(/\u2026/g, ". ")
    .replace(/\.\.\./g, ". ")
    .replace(/```[\s\S]*?```/g, " ") // code blocks
    .replace(/`([^`]+)`/g, "$1") // inline code
    .replace(/\*\*([^*]+)\*\*/g, "$1") // bold
    .replace(/\*([^*]+)\*/g, "$1") // italic
    .replace(/#{1,6}\s+/g, "") // headers
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1") // markdown links
    .replace(/[<>{}[\]]/g, " ") // brackets
    .replace(/\s+/g, " ")
    .trim();
}

export interface UseNexusVoiceOptions {
  provider?: string;
  /**
   * The dashboard mode this hook is used from ("vox" | "proxy" | ...).
   * Sent explicitly on every chat request so the backend logs the REAL
   * mode (round 4 F1: every chat/start said mode:"proxy" until the ui
   * state was written, because the client never sent one and the backend
   * derived it from the persisted view). The backend keeps its
   * _derive_chat_mode as the fallback when this is absent.
   */
  mode?: string;
  /** The signed-in user's username; Shadow addresses the user by it. */
  userName?: string;
  voiceId?: string;
  model?: string;
  thinkingEffort?: "off" | "low" | "medium" | "high";
  /**
   * PROXY MODE LOCK — when false, incoming text is NEVER synthesized or
   * played automatically. Audio is then produced exclusively on demand
   * (per-message Listen button). Defaults to true (VOX Mode behavior).
   */
  autoTts?: boolean;
  onAmplitude?: (amp: number) => void;
  onMode?: (mode: "idle" | "listening" | "thinking" | "speaking") => void;
}

export function useNexusVoice(options?: UseNexusVoiceOptions) {
  const [isGenerating, setIsGenerating] = useState(false);
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);

  const abortControllerRef = useRef<AbortController | null>(null);
  const audioQueueRef = useRef<Array<{ url: string; text: string; seq: number }>>([]);
  const isPlayingRef = useRef(false);
  const currentAudioRef = useRef<HTMLAudioElement | null>(null);
  const animFrameRef = useRef<number>(0);
  const sentenceBufferRef = useRef<string>("");
  // Characters of this reply already queued for speech. Every reply is
  // spoken in full, sentence by sentence; this only tells the chunker
  // whether the FIRST chunk (which may break early at a clause) is done.
  const spokenCharsRef = useRef(0);
  const synthesisChainRef = useRef<Promise<void>>(Promise.resolve());
  // Every stop/interrupt bumps the generation: any in-flight synthesis from a
  // previous generation is dropped when it lands, so stale sentences can
  // never be queued — let alone played — out of order after an interruption.
  const generationRef = useRef(0);
  const nextSeqRef = useRef(0);
  // Set for the duration of one sendPrompt: reports each synthesized audio
  // URL so the owning chat message can REPLAY it later (Listen) instead of
  // re-synthesizing the same sentences again.
  const ttsUrlCallbackRef = useRef<((url: string) => void) | null>(null);

  const stopPlayback = useCallback(() => {
    generationRef.current += 1;
    cancelAnimationFrame(animFrameRef.current);
    if (currentAudioRef.current) {
      currentAudioRef.current.onended = null;
      currentAudioRef.current.onerror = null;
      // §3.3: a bare pause() cuts the waveform mid-cycle (a full-scale
      // click into a Bluetooth stack that may be re-negotiating). Ramp
      // the gain to zero over ~10 ms first; falls back to the old hard
      // stop (reported as player_stop_hard) when WebAudio is unavailable.
      stopWithFade(currentAudioRef.current, getOutputFadeMs());
      reportAudioEvent("playback_stop", { dir: "out", note: "stopPlayback" });
      currentAudioRef.current = null;
    }
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    audioQueueRef.current = [];
    isPlayingRef.current = false;
    synthesisChainRef.current = Promise.resolve();
    setIsSpeaking(false);
    options?.onAmplitude?.(0);
  }, [options]);

  const interrupt = useCallback(() => {
    // 1. Abort fetch SSE stream — and remember whether one was actually
    //    in flight. activeSessionId SURVIVES a finished turn, so gating
    //    the backend cancel on it alone fired a cancel on every mic
    //    toggle, send and Escape long after the turn had ended (3-4
    //    cancels per send in the owner's log). A genuinely in-flight
    //    turn still cancels exactly once.
    const hadStream = abortControllerRef.current !== null;
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }

    // 2. Notify backend cancellation — only when a stream was in flight.
    if (hadStream && activeSessionId) {
      api.cancelNexusChat(activeSessionId).catch(() => {});
    }

    // 3. Stop audio playback and drop queued chunks
    stopPlayback();
    sentenceBufferRef.current = "";
    spokenCharsRef.current = 0;
    setIsGenerating(false);
    options?.onMode?.("idle");
  }, [activeSessionId, stopPlayback, options]);

  const playNextInQueue = useCallback(() => {
    if (audioQueueRef.current.length === 0) {
      isPlayingRef.current = false;
      setIsSpeaking(false);
      options?.onAmplitude?.(0);
      options?.onMode?.("idle");
      return;
    }

    isPlayingRef.current = true;
    setIsSpeaking(true);
    options?.onMode?.("speaking");

    const item = audioQueueRef.current.shift()!;
    // Protected media: fetch with the auth header, play an opaque blob URL
    // (media elements cannot send X-Shadow-Token themselves).
    void resolvePlayableUrl(item.url).then((playable) => {
      let blobUrl: string | null = playable.startsWith("blob:") ? playable : null;
      const audio = new Audio(playable);
      currentAudioRef.current = audio;

      const onDone = () => {
        cancelAnimationFrame(animFrameRef.current);
        reportAudioEvent("playback_stop", { dir: "out", note: "chunk ended" });
        currentAudioRef.current = null;
        if (blobUrl) {
          URL.revokeObjectURL(blobUrl);
          blobUrl = null;
        }
        playNextInQueue();
      };

      audio.onended = onDone;
      audio.onerror = onDone;

      const startTime = performance.now();
      attachOutputFade(audio);
      reportAudioEvent("playback_start", { dir: "out", note: "nexus voice chunk" });
      const updateLoop = () => {
        if (!currentAudioRef.current) return;
        const cur = performance.now() - startTime;
        const amp = 0.38 + Math.sin(cur * 0.016) * 0.26 + Math.sin(cur * 0.045) * 0.16;
        options?.onAmplitude?.(Math.max(0.12, Math.min(1, amp)));
        animFrameRef.current = requestAnimationFrame(updateLoop);
      };

      void ensureAudioConfig().then(() => {
        fadeIn(audio, getOutputFadeMs());
        audio
          .play()
          .then(() => {
            animFrameRef.current = requestAnimationFrame(updateLoop);
          })
          .catch(() => {
            onDone();
          });
      });
    });
  }, [options]);

  const queueTtsChunk = useCallback(
    (chunkText: string) => {
      const clean = cleanTextForSpeech(chunkText);
      if (!clean || clean.length < 2) return;

      const ttsProvider = options?.provider || "edge-tts";
      const ttsVoice = options?.voiceId || undefined;

      // Pipelined: synthesis requests start at once (at most
      // SYNTH_PARALLEL in flight) so chunk 2 renders while chunk 1 plays;
      // only the ENQUEUE step is chained, so playback order stays strictly
      // FIFO. Any chunk that lands after an interrupt (generation bump) is
      // dropped instead of playing.
      const seq = nextSeqRef.current++;
      const generation = generationRef.current;
      // Capture this turn's URL sink NOW: sendPrompt clears the ref in its
      // finally as soon as the stream ends, but the later sentences are
      // still synthesizing then — their URLs used to be dropped, so a
      // message kept only its first clip ("Looking now, sir.") and Listen
      // replayed just that.
      const onUrl = ttsUrlCallbackRef.current;
      const synth = withSynthSlot(() =>
        generationRef.current !== generation
          ? Promise.reject(new Error("stale"))
          : api.synthesize({ provider: ttsProvider, text: clean, voice: ttsVoice }),
      );
      synth.catch(() => {});
      synthesisChainRef.current = synthesisChainRef.current
        .then(async () => {
          if (abortControllerRef.current?.signal.aborted) return;
          try {
            const payload = await synth;

            if (abortControllerRef.current?.signal.aborted) return;
            if (generationRef.current !== generation) return; // stale: interrupted meanwhile

            // Report this sentence's audio URL so the message can replay it.
            onUrl?.(payload.render.url);

            // Keep the queue strictly ordered by sequence number.
            const queue = audioQueueRef.current;
            const insertAt = queue.findIndex((item) => item.seq > seq);
            if (insertAt === -1) queue.push({ url: payload.render.url, text: clean, seq });
            else queue.splice(insertAt, 0, { url: payload.render.url, text: clean, seq });

            if (!isPlayingRef.current) {
              playNextInQueue();
            }
          } catch (err) {
            if ((err as Error)?.message !== "stale") console.warn("Nexus TTS synthesis error:", err);
          }
        })
        .catch(() => {});
    },
    [options, playNextInQueue],
  );

  // Queue one chunk of the reply for speech. Nothing is ever dropped: a long
  // answer is read to the end (the user can still interrupt at any time).
  const speakChunk = useCallback(
    (chunk: string) => {
      const text = (chunk || "").trim();
      if (!text) return;
      spokenCharsRef.current += text.length;
      void queueTtsChunk(text);
    },
    [queueTtsChunk],
  );

  const processStreamingText = useCallback(
    (delta: string, isLast = false) => {
      sentenceBufferRef.current += delta;

      while (true) {
        const match = SENTENCE_SPLIT_REGEX.exec(sentenceBufferRef.current);
        if (match) {
          const splitIdx = match.index + match[0].length;
          const readySentence = sentenceBufferRef.current.substring(0, splitIdx).trim();
          sentenceBufferRef.current = sentenceBufferRef.current.substring(splitIdx);
          if (readySentence) speakChunk(readySentence);
          continue;
        }

        // First chunk of the reply: break at the first clause once it has
        // a few words, so the voice starts while the sentence is still
        // being generated.
        if (spokenCharsRef.current === 0) {
          const m = FIRST_CHUNK_SPLIT.exec(sentenceBufferRef.current);
          if (m) {
            const clause = sentenceBufferRef.current.substring(0, m.index + 1).trim();
            if (clause.split(/\s+/).length >= FIRST_CHUNK_MIN_WORDS) {
              sentenceBufferRef.current = sentenceBufferRef.current.substring(m.index + 1).trimStart();
              speakChunk(clause);
              continue;
            }
          }
        }

        // Clause check (commas with >8 words)
        const commaIdx = sentenceBufferRef.current.indexOf(",");
        if (commaIdx !== -1) {
          const clause = sentenceBufferRef.current.substring(0, commaIdx + 1).trim();
          const words = clause.split(/\s+/);
          if (words.length >= 8) {
            sentenceBufferRef.current = sentenceBufferRef.current.substring(commaIdx + 1).trimStart();
            speakChunk(clause);
            continue;
          }
        }

        break;
      }

      if (isLast && sentenceBufferRef.current.trim()) {
        const remainder = sentenceBufferRef.current.trim();
        sentenceBufferRef.current = "";
        speakChunk(remainder);
      }
    },
    [speakChunk],
  );

  const sendPrompt = useCallback(
    async (
      messages: NexusMessage[],
      callbacks?: {
        onDelta?: (delta: string, accumulated: string) => void;        /** Chain-of-thought chunk (display-only; never spoken). */
        onThinking?: (delta: string, accumulated: string) => void;
        onComplete?: (fullText: string) => void;
        onError?: (err: string) => void;
        onTtsUrl?: (url: string) => void;
        /** Shadow ran one of its tools (self_query, browser_query, shadow.ui…). */
        onTool?: (ev: { name: string; ok: boolean; summary: string; navigate_to?: string | null }) => void;
      },
    ) => {
      // 1. Interrupt any previous in-flight session
      interrupt();

      const sessionId = `sess-${Date.now()}`;
      setActiveSessionId(sessionId);
      setIsGenerating(true);
      options?.onMode?.("thinking");

      const abortController = new AbortController();
      abortControllerRef.current = abortController;
      sentenceBufferRef.current = "";
      spokenCharsRef.current = 0;
      ttsUrlCallbackRef.current = callbacks?.onTtsUrl ?? null;

        let accumulated = "";
        let thinkingAccumulated = "";
        // PROXY MODE LOCK: never synthesize or auto-play streaming text when
        // autoTts is disabled. The transcript still renders; audio only happens
        // via the explicit per-message Listen button.
        const autoTts = options?.autoTts !== false;

      try {
        const response = await fetch("/api/nexus/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json", ...authHeaders() },
          body: JSON.stringify({
            messages,
            stream: true,
            session_id: sessionId,
            conversation_id: getConversationId(),
            model: options?.model || undefined,
            thinking_effort: options?.thinkingEffort || "medium",
            mode: options?.mode || undefined,
            user_name: options?.userName || undefined,
          }),
          signal: abortController.signal,
        });

        if (!response.ok) {
          const errData = await response.json().catch(() => null);
          if (errData === null && response.status >= 500) throw new AppError("server_unreachable", { status: response.status });
          throw apiError(errData, response.status, "chat");
        }

        const reader = response.body?.getReader();
        if (!reader) throw new AppError("provider_unavailable");

        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;

          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n\n");
          buffer = lines.pop() || "";

          for (const line of lines) {
            const trimmed = line.trim();
            if (!trimmed.startsWith("data: ")) continue;
            const jsonStr = trimmed.substring(6).trim();
            if (!jsonStr) continue;

            try {
              const event = JSON.parse(jsonStr);
              if (event.type === "response.delta" && event.text) {
                accumulated += event.text;
                callbacks?.onDelta?.(event.text, accumulated);
                if (autoTts) processStreamingText(event.text, false);
              } else if (event.type === "thinking.delta" && event.text) {
                // Chain-of-thought: display-only. Never queued for TTS and
                // never part of the answer text.
                thinkingAccumulated += event.text;
                callbacks?.onThinking?.(event.text, thinkingAccumulated);
              } else if (event.type === "response.complete") {
                accumulated = event.text || accumulated;
                callbacks?.onComplete?.(accumulated);
              } else if (event.type === "status") {
                if (event.state === "thinking") {
                  options?.onMode?.("thinking");
                }
              } else if (event.type === "classification") {
                // The local classifier's reading: ghost text beside READY.
                emitClassification({
                  category: event.category || "general",
                  entity: event.entity || "",
                  intent: event.intent || "",
                  confidence: Number(event.confidence) || 0,
                  source: event.source || "local",
                  routed_to: event.routed_to || "",
                });
                if (event.routed_to && event.routed_to !== "general") {
                  emitActivity({ kind: "route", label: String(event.routed_to), detail: event.category || "" });
                }
              } else if (event.type === "tool") {
                // Shadow ran one of its own tools (self_query, browser_query,
                // shadow.ui, …) mid-answer. This used to be dropped here even
                // though every caller passes onTool — so the tool notes were
                // never shown and shadow.ui could never navigate the UI.
                emitActivity({
                  kind: event.ok === false ? "tool_fail" : "tool_done",
                  label: String(event.name || "tool"),
                  detail: String(event.summary || "").slice(0, 80),
                });
                callbacks?.onTool?.({
                  name: event.name || "",
                  ok: event.ok !== false,
                  summary: event.summary || "",
                  navigate_to: event.navigate_to ?? null,
                });
              } else if (event.type === "error") {
                // Provider errors arrive as free text: show the friendly version.
                callbacks?.onError?.(friendlyMessage(event.message || "", "chat"));
              }
            } catch {
              // Ignore malformed json line
            }
          }
        }

        // Flush remainder
        if (autoTts) processStreamingText("", true);
        callbacks?.onComplete?.(accumulated);
      } catch (err: unknown) {
        if ((err as Error).name !== "AbortError") {
          callbacks?.onError?.(friendlyMessage(err, "chat"));
          options?.onMode?.("idle");
        }
      } finally {
        setIsGenerating(false);
        abortControllerRef.current = null;
        ttsUrlCallbackRef.current = null;
      }
    },
    [interrupt, options, processStreamingText],
  );

  // Unprompted lines (screen remarks) are spoken one at a time, in arrival
  // order, queued behind whatever is playing — never cutting off speech.
  const speakQueued = useCallback(
    (text: string) => {
      if (options?.autoTts === false) return;
      queueTtsChunk(text);
    },
    [options, queueTtsChunk],
  );

  return {
    isGenerating,
    isSpeaking,
    activeSessionId,
    sendPrompt,
    interrupt,
    stopPlayback,
    speakQueued,
  };
}
