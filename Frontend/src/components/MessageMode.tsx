import { memo, useCallback, useEffect, useRef, useState } from "react";
import { ScreenShareButton } from "../jarvis";
import type { SpeechStreamState } from "../useVoiceMatrix";
import { copyToClipboard } from "../utils/clipboard";
import { uiLog, attachmentCategory, sizeBucket } from "../uiLog";
import shadowIcon from "../ico.png";
import VoiceOrb, { type OrbMode } from "../VoiceOrb";
import MicDeviceSelector from "./Mic";
import { PowerUpButton } from "./PowerUpModal";
import { ModelThinkingPopover, type ThinkingEffort } from "./ModelThinkingPopover";
import { ThinkingBox } from "./ThinkingBox";
import { PhaseStrip, type PhaseState } from "./PhaseStrip";
// PIRATE caption front style — proxy/vox only (Shadow-System/pirate-style layer).
import PirateText from "./PirateCard";
import {
  type AttachedFile,
  createAttachedFile,
  ClaudeFileCard,
  ModernDropOverlay,
  ImagePreviewModal,
} from "./FileAttachmentView";

export type { AttachedFile } from "./FileAttachmentView";
export { formatFileSize } from "./FileAttachmentView";

export type Message = {
  role: "root" | "ai";
  text: string;
  id: number;
  timestamp?: string;
  align?: "left" | "right";
  attachments?: AttachedFile[];
  audioUrl?: string;
  /** Every sentence audio URL made for this AI turn, in order. Listen
   *  replays these files instead of re-synthesizing (persists in sessions). */
  audioUrls?: string[];
  /** The model's chain-of-thought for this turn (display-only, never
   *  spoken). Rendered in the Claude-Desktop-style thinking box. */
  thinking?: string;
  /** Elapsed thinking duration in ms (drives "Thought for Ns"). */
  thinkingMs?: number;
};

export interface ChatSession {
  id: string;
  title: string;
  date: string;
  updatedAt: number;
  messages: Message[];
  isPinned?: boolean;
}

export interface MessageModeProps {
  open: boolean;
  onClose: () => void;
  sessions: ChatSession[];
  activeSessionId: string;
  onSelectSession: (id: string) => void;
  onNewSession: () => void;
  onDeleteSession?: (id: string) => void;
  onRenameSession?: (id: string, newTitle: string) => void;
  onTogglePinSession?: (id: string) => void;
  onSendMessage: (text: string, attachments?: AttachedFile[]) => void;
  speechStream?: SpeechStreamState;
  onSpeak?: (text: string, msg?: Message) => void;
  onStopSpeak?: () => void;
  isSpeaking?: boolean;
  isGenerating?: boolean;
  /**
   * PROXY TTS DELAY PROTOCOL — while an on-demand Listen is generating its
   * audio file, the owning message shows a "Compiling" state + the random
   * diagnostic status phrase. Cleared by the parent once playback starts.
   */
  ttsCompile?: { turnId: number; phrase: string; since: number } | null;
  /** Working phase (listening / thinking / searching / …) for the strip just
      above the composer — same line every mode shows. */
  phase?: PhaseState | null;
  listening: boolean;
  onToggleMic: () => void;
  transcript?: string;
  /**
   * Fires when the USER edits the box (typing, deleting, or after a send).
   * The parent keeps its own copy of the dictation so the next take can
   * append to it — without this the parent's copy went stale the moment the
   * user deleted the text, and the next take seeded itself from that stale
   * copy and pasted the deleted text back in.
   * Only user edits are reported; the transcript -> box copy is not, or the
   * two would ping-pong forever.
   */
  onTranscriptEdit?: (value: string) => void;
  amplitude?: number;
  mode?: OrbMode;
  providerLabel?: string;
  voiceLabel?: string;
  selectedMicDeviceId?: string;
  onSelectMicDevice?: (deviceId: string, label: string) => void;
  waitingKeysCount?: number;
  onOpenPowerUp?: () => void;
  // Model & Thinking Control (Claude Desktop style)
  activeNexusProvider?: string;
  activeNexusModel?: string;
  thinkingEffort?: ThinkingEffort;
  onSelectNexusModel?: (provider: string, model: string) => void;
  onChangeThinkingEffort?: (effort: ThinkingEffort) => void;
  onOpenVoiceChooser?: () => void;
  /** The account menu: "row" in the open sidebar's footer, "chip" beside the
      expand button when the sidebar is collapsed. */
  renderAccountMenu?: (variant: "row" | "chip") => React.ReactNode;
}

export type ClaudeDesktopViewProps = MessageModeProps;

const svgPaths = {
  p38dde300:
    "M10.6667 5.33333C10.6667 3.86058 9.47276 2.66667 8 2.66667C6.52724 2.66667 5.33333 3.86058 5.33333 5.33333V8C5.33333 9.47276 6.52724 10.6667 8 10.6667C9.47276 10.6667 10.6667 9.47276 10.6667 8V5.33333Z",
  pa296280:
    "M12.6667 7.33333V8C12.6667 10.5773 10.5773 12.6667 8 12.6667M8 12.6667C5.42267 12.6667 3.33333 10.5773 3.33333 8V7.33333M8 12.6667V14.6667M5.33333 14.6667H10.6667",
};

// Sidebar Toggle Icon
function SidebarToggleIcon({ className = "size-4" }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="3" y="3" width="18" height="18" rx="3.5" />
      <line x1="9" y1="3" x2="9" y2="21" />
    </svg>
  );
}

// Vertical triple dots icon (upward to downward: ⋮)
function VerticalDotsIcon({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <circle cx="12" cy="5" r="1.75" />
      <circle cx="12" cy="12" r="1.75" />
      <circle cx="12" cy="19" r="1.75" />
    </svg>
  );
}

// Pen/edit icon for rename
function PenIcon({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg className={className} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z" />
    </svg>
  );
}

// Pin icon
function PinIcon({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg className={className} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M16 12V4h1V2H7v2h1v8l-2 2v2h5.2v6h1.6v-6H18v-2l-2-2z" />
    </svg>
  );
}

function CopyIcon({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg className={className} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" />
    </svg>
  );
}

function CheckIcon({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg className={className} fill="none" viewBox="0 0 24 24" stroke="#22c55e" strokeWidth="2.5" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
    </svg>
  );
}

function SpeakerIcon({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg className={className} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" d="M15.536 8.464a5 5 0 010 7.072m2.828-9.9a9 9 0 010 12.728M5.586 15H4a1 1 0 01-1-1v-4a1 1 0 011-1h1.586l4.707-4.707C10.923 3.663 12 4.109 12 5v14c0 .891-1.077 1.337-1.707.707L5.586 15z" />
    </svg>
  );
}

function TrashIcon({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg className={className} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <path strokeLinecap="round" strokeLinejoin="round" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
    </svg>
  );
}

function CodeBlock({ code, language = "code" }: { code: string; language?: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    const ok = await copyToClipboard(code);
    if (ok) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <div className="my-3 rounded-lg border border-[rgba(255,255,255,0.08)] bg-[#0b0e14] overflow-hidden text-left shadow-lg">
      <div className="flex items-center justify-between border-b border-[rgba(255,255,255,0.06)] bg-[#111622] px-3.5 py-1.5 select-none">
        <span className="font-mono text-[11px] font-medium text-[#8ea3b5]">
          {language}
        </span>
        <button
          type="button"
          onClick={handleCopy}
          className="flex items-center gap-1 text-[11px] text-[#8ea3b5] hover:text-[#e8f1f7] transition-colors cursor-pointer"
        >
          {copied ? (
            <>
              <CheckIcon className="size-3 text-[#22c55e]" />
              <span className="text-[#22c55e]">Copied</span>
            </>
          ) : (
            <>
              <CopyIcon className="size-3" />
              <span>Copy</span>
            </>
          )}
        </button>
      </div>
      <pre className="p-3.5 overflow-x-auto text-[13px] leading-relaxed font-mono text-[#d4e0ed]">
        <code>{code}</code>
      </pre>
    </div>
  );
}

function FormattedContent({ text }: { text: string }) {
  // PIRATE caption front style: prose becomes caption cards (user input AND
  // Shadow's reply, proxy/vox surfaces). Code fences/tables/urls fail the
  // guard inside the layer and fall back to this normal formatter.
  return (
    <PirateText text={text} fallback={<FormattedContentPlain text={text} />} />
  );
}

function FormattedContentPlain({ text }: { text: string }) {
  const parts = text.split(/(```[\s\S]*?```)/g);

  return (
    <div className="space-y-2 text-[14.5px] leading-[1.65] proxy-font-pirate text-[#f0f6fc]">
      {parts.map((part, index) => {
        if (part.startsWith("```") && part.endsWith("```")) {
          const content = part.slice(3, -3);
          const firstLineBreak = content.indexOf("\n");
          let language = "code";
          let code = content;
          if (firstLineBreak !== -1) {
            language = content.slice(0, firstLineBreak).trim() || "code";
            code = content.slice(firstLineBreak + 1);
          }
          return <CodeBlock key={index} code={code.trim()} language={language} />;
        }
        return (
          <p key={index} className="whitespace-pre-wrap select-text break-words">
            {part}
          </p>
        );
      })}
    </div>
  );
}

const PROMPT_SUGGESTIONS = [
  "Explain how real-time neural voice synthesis works",
  "Write a TypeScript audio buffer processing utility",
  "Explain the neural voice matrix architecture",
  "How can I customize voice models and sample rates?",
];

export default function MessageMode({
  open,
  onClose,
  sessions,
  activeSessionId,
  onSelectSession,
  onNewSession,
  onDeleteSession,
  onRenameSession,
  onTogglePinSession,
  onSendMessage,
  speechStream,
  onSpeak,
  listening,
  onToggleMic,
  transcript,
  onTranscriptEdit,
  amplitude = 0,
  mode = "idle",
  selectedMicDeviceId,
  onSelectMicDevice,
  waitingKeysCount = 4,
  onOpenPowerUp,
  onStopSpeak,
  isSpeaking,
  isGenerating,
  ttsCompile,
  phase = null,
  activeNexusProvider = "ollama",
  activeNexusModel = "llama3.2:latest",
  thinkingEffort = "low",
  onSelectNexusModel,
  onChangeThinkingEffort,
  onOpenVoiceChooser,
  renderAccountMenu,
}: MessageModeProps) {
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [inputValue, setInputValue] = useState("");
  const [speakingTurnId, setSpeakingTurnId] = useState<number | null>(null);

  useEffect(() => {
    if (!speechStream?.isSpeaking && !isSpeaking) {
      setSpeakingTurnId(null);
    }
  }, [speechStream?.isSpeaking, isSpeaking]);

  useEffect(() => {
    if (listening && transcript !== undefined && transcript !== "") {
      setInputValue(transcript);
    }
  }, [listening, transcript]);

  // Claude-style auto-grow: the box expands with the live transcript (or
  // typed text) up to 160px, and only past the cap does the text scroll.
  // This removes the 22px box + ▲▼ scrollbar that used to appear mid-take.
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "22px";
    const next = Math.min(el.scrollHeight, 160);
    el.style.height = `${next}px`;
    el.style.overflowY = el.scrollHeight > 160 ? "auto" : "hidden";
  }, [inputValue]);
  const [attachedFiles, setAttachedFiles] = useState<AttachedFile[]>([]);
  const [isComposerDragging, setIsComposerDragging] = useState(false);
  const [isWindowDragging, setIsWindowDragging] = useState(false);
  const [justDroppedFlash, setJustDroppedFlash] = useState(false);
  const [previewModalFile, setPreviewModalFile] = useState<AttachedFile | null>(null);

  // Triple dot menu & inline rename states
  const [openMenuSessionId, setOpenMenuSessionId] = useState<string | null>(null);
  const [editingSessionId, setEditingSessionId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState("");
  const renameInputRef = useRef<HTMLInputElement>(null);

  const composerDragCounter = useRef(0);
  const windowDragCounter = useRef(0);
  // In-flight audio transcriptions, keyed by attachment id (VOX parity):
  // a SEND waits for these so the AI receives the real transcript.
  const transcriptsRef = useRef<Map<string, Promise<string>>>(new Map());
  const [copiedTurnId, setCopiedTurnId] = useState<number | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Retrieve active session and its messages
  const currentSession = sessions.find((s) => s.id === activeSessionId) ?? {
    id: activeSessionId,
    title: "New Conversation",
    date: "Just now",
    updatedAt: Date.now(),
    messages: [],
  };
  const messages = currentSession?.messages ?? [];

  // Split sessions into Pinned and Recent
  const pinnedSessions = sessions.filter((s) => s.isPinned);
  const recentSessions = sessions.filter((s) => !s.isPinned);

  const scrollToBottom = useCallback((behavior: ScrollBehavior = "smooth") => {
    messagesEndRef.current?.scrollIntoView({ behavior });
  }, []);

  const handleAddFiles = useCallback((fileList: FileList | File[]) => {
    const newItems: AttachedFile[] = Array.from(fileList).map((f) =>
      createAttachedFile(f, (id, updates) => {
        setAttachedFiles((prev) =>
          prev.map((item) => (item.id === id ? { ...item, ...updates } : item)),
        );
      }, (id, promise) => {
        // Track in-flight audio transcriptions so SEND can wait for the
        // transcript (same behaviour as the VOX composer).
        transcriptsRef.current.set(id, promise);
        promise.finally(() => transcriptsRef.current.delete(id)).catch(() => {});
      }),
    );
    setAttachedFiles((prev) => [...prev, ...newItems]);
    for (const f of newItems) {
      // Metadata only: category + size bucket, never the file name.
      uiLog("attach_file", { category: attachmentCategory(f.name, f.type), size_bucket: sizeBucket(f.size) }, "conversation");
    }
    setJustDroppedFlash(true);
    setTimeout(() => setJustDroppedFlash(false), 700);
    setTimeout(() => textareaRef.current?.focus(), 50);
  }, []);

  useEffect(() => {
    if (open) {
      scrollToBottom("auto");
      setTimeout(() => textareaRef.current?.focus(), 150);
    }
  }, [open, scrollToBottom, activeSessionId]);

  // Follow the stream: scroll on new messages AND while the latest AI reply
  // is still streaming in (its text grows without adding a message).
  const lastMessageTextLength =
    messages.length > 0 ? (messages[messages.length - 1]?.text?.length ?? 0) : 0;

  useEffect(() => {
    if (open) {
      scrollToBottom("smooth");
    }
  }, [messages.length, lastMessageTextLength, open, scrollToBottom]);

  // Window-level drag & drop detection anywhere on the screen
  useEffect(() => {
    if (!open) return;

    const handleWindowDragEnter = (e: DragEvent) => {
      e.preventDefault();
      windowDragCounter.current++;
      if (e.dataTransfer?.types?.includes("Files")) {
        setIsWindowDragging(true);
      }
    };

    const handleWindowDragLeave = (e: DragEvent) => {
      e.preventDefault();
      windowDragCounter.current--;
      if (windowDragCounter.current <= 0) {
        windowDragCounter.current = 0;
        setIsWindowDragging(false);
      }
    };

    const handleWindowDragOver = (e: DragEvent) => {
      e.preventDefault();
      if (e.dataTransfer) {
        e.dataTransfer.dropEffect = "copy";
      }
    };

    const handleWindowDrop = (e: DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      windowDragCounter.current = 0;
      setIsWindowDragging(false);
      setIsComposerDragging(false);
      if (e.dataTransfer?.files && e.dataTransfer.files.length > 0) {
        handleAddFiles(e.dataTransfer.files);
      }
    };

    window.addEventListener("dragenter", handleWindowDragEnter);
    window.addEventListener("dragleave", handleWindowDragLeave);
    window.addEventListener("dragover", handleWindowDragOver);
    window.addEventListener("drop", handleWindowDrop);

    return () => {
      window.removeEventListener("dragenter", handleWindowDragEnter);
      window.removeEventListener("dragleave", handleWindowDragLeave);
      window.removeEventListener("dragover", handleWindowDragOver);
      window.removeEventListener("drop", handleWindowDrop);
    };
  }, [open, handleAddFiles]);

  // Click outside to close triple dot menu
  useEffect(() => {
    const handleGlobalClick = () => {
      if (openMenuSessionId) setOpenMenuSessionId(null);
    };
    document.addEventListener("click", handleGlobalClick);
    return () => document.removeEventListener("click", handleGlobalClick);
  }, [openMenuSessionId]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (!open) return;

      if (e.key === "Escape") {
        if (openMenuSessionId) {
          setOpenMenuSessionId(null);
          return;
        }
        if (editingSessionId) {
          setEditingSessionId(null);
          return;
        }
        if (previewModalFile) {
          setPreviewModalFile(null);
          return;
        }
        onClose();
        return;
      }

      if ((e.ctrlKey || e.metaKey) && (e.key === "Delete" || e.key === "Backspace")) {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose, previewModalFile, openMenuSessionId, editingSessionId]);

  useEffect(() => {
    if (editingSessionId && renameInputRef.current) {
      renameInputRef.current.focus();
      renameInputRef.current.select();
    }
  }, [editingSessionId]);

  const handleCopyTurn = async (id: number, text: string) => {
    const ok = await copyToClipboard(text);
    if (ok) {
      setCopiedTurnId(id);
      setTimeout(() => setCopiedTurnId(null), 2000);
    }
  };

  const handleRemoveFile = (id: string) => {
    const removed = attachedFiles.find((f) => f.id === id);
    if (removed) {
      uiLog(
        "detach_file",
        { category: attachmentCategory(removed.name, removed.type), was_transcribing: !!removed.isTranscribing },
        "conversation",
      );
    }
    setAttachedFiles((prev) => prev.filter((f) => f.id !== id));
  };

  const handleComposerDragEnter = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    composerDragCounter.current++;
    if (e.dataTransfer.items && e.dataTransfer.items.length > 0) {
      setIsComposerDragging(true);
    }
  };

  const handleComposerDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    composerDragCounter.current--;
    if (composerDragCounter.current <= 0) {
      composerDragCounter.current = 0;
      setIsComposerDragging(false);
    }
  };

  const handleComposerDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect = "copy";
  };

  const handleComposerDrop = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    composerDragCounter.current = 0;
    windowDragCounter.current = 0;
    setIsComposerDragging(false);
    setIsWindowDragging(false);
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      handleAddFiles(e.dataTransfer.files);
    }
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    if (e.clipboardData.files && e.clipboardData.files.length > 0) {
      e.preventDefault();
      handleAddFiles(e.clipboardData.files);
    }
  };

  const handleSend = async () => {
    const trimmed = inputValue.trim();
    if (!trimmed && attachedFiles.length === 0) return;

    // If audio is still transcribing, WAIT (bounded 2 min) so the AI gets the
    // real transcript — sending before produced empty stubs. The flag is
    // logged so the operator can see "sent while transcribing" vs "waited".
    const hadTranscriptionPending = attachedFiles.some((f) => f.isTranscribing);
    let finalFiles = attachedFiles;
    if (hadTranscriptionPending) {
      const pendingIds = attachedFiles.filter((f) => f.isTranscribing).map((f) => f.id);
      const settled = await Promise.all(
        pendingIds.map(async (id) => {
          const p = transcriptsRef.current.get(id);
          let text = "";
          try {
            if (p) text = await Promise.race([p, new Promise<string>((r) => window.setTimeout(() => r(""), 120000))]);
          } catch {
            text = "";
          }
          return { id, text };
        }),
      );
      const byId = new Map(settled.map((s) => [s.id, s.text]));
      finalFiles = attachedFiles.map((f) =>
        byId.has(f.id)
          ? {
              ...f,
              audioTranscription: byId.get(f.id) || f.audioTranscription || "(No speech detected in audio file)",
              isTranscribing: false,
            }
          : f,
      );
    }

    uiLog(
      "send_query",
      {
        attachments: attachedFiles.length,
        audio_attached: attachedFiles.filter((f) => attachmentCategory(f.name, f.type) === "audio").length,
        had_transcription_pending: hadTranscriptionPending,
      },
      "conversation",
    );

    const textToSend = trimmed || `Shared ${finalFiles.length} file(s)`;
    onSendMessage(textToSend, finalFiles);
    setInputValue("");
    onTranscriptEdit?.("");
    setAttachedFiles([]);
    if (textareaRef.current) {
      textareaRef.current.style.height = "22px";
      textareaRef.current.focus();
    }
  };

  const handleTextareaKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleTextareaInput = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const val = e.target.value;
    setInputValue(val);
    onTranscriptEdit?.(val);
    const el = e.target;
    if (!val.includes("\n") && val.length < 50) {
      if (el.style.height !== "22px") {
        el.style.height = "22px";
      }
    } else {
      el.style.height = "auto";
      el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
    }
  };

  const saveRename = (id: string) => {
    const trimmed = editingTitle.trim();
    if (trimmed && onRenameSession) {
      onRenameSession(id, trimmed);
    }
    setEditingSessionId(null);
  };

  if (!open) return null;

  const lastIndex = messages.length - 1;
  const hasContent = Boolean(inputValue.trim()) || attachedFiles.length > 0;
  const isMultiLine = inputValue.includes("\n") || inputValue.length > 60;
  const anyTranscribing = attachedFiles.some((f) => f.isTranscribing);

  // Render individual session item with Rename and Pin menu
  const renderSessionItem = (chat: ChatSession) => {
    const isActive = chat.id === activeSessionId;
    const isEditing = editingSessionId === chat.id;
    const isMenuOpen = openMenuSessionId === chat.id;

    return (
      <div
        key={chat.id}
        onClick={() => {
          if (!isEditing) onSelectSession(chat.id);
        }}
        className={`group relative flex items-center justify-between rounded-xl px-2.5 py-2 text-[12.5px] transition-all cursor-pointer ${
          isActive
            ? "bg-[#1c2434] text-[#f0f6fc] font-medium shadow-sm border border-[#2e3b56]/80"
            : "text-[#8ea3b5] hover:bg-[#141a26] hover:text-[#d3e0ea] border border-transparent"
        }`}
      >
        {isEditing ? (
          <div
            className="flex items-center gap-1.5 flex-1 min-w-0"
            onClick={(e) => e.stopPropagation()}
          >
            <input
              ref={renameInputRef}
              type="text"
              value={editingTitle}
              onChange={(e) => setEditingTitle(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") saveRename(chat.id);
                else if (e.key === "Escape") setEditingSessionId(null);
              }}
              className="w-full bg-[#0a0d14] border border-[#38e1ff] text-[#f0f6fc] text-[12px] rounded-lg px-2 py-0.5 outline-none shadow-[0_0_10px_rgba(56,225,255,0.35)]"
              autoFocus
            />
            <button
              type="button"
              onClick={() => saveRename(chat.id)}
              className="p-1 rounded-md text-[#22c55e] hover:bg-[rgba(34,197,94,0.15)] transition-colors cursor-pointer"
              title="Save"
            >
              <CheckIcon className="size-3.5" />
            </button>
          </div>
        ) : (
          <>
            <div className="flex items-center gap-2 truncate min-w-0 flex-1">
              {chat.isPinned ? (
                <PinIcon className="size-3 shrink-0 text-[#38e1ff]" />
              ) : (
                <svg
                  className={`size-3.5 shrink-0 ${isActive ? "text-[#38e1ff]" : "text-[#5d6f80]"}`}
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                  strokeWidth="2"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z"
                  />
                </svg>
              )}
              <span className="truncate">{chat.title || "Conversation"}</span>
            </div>

            <div className="flex items-center gap-1 shrink-0 ml-2">
              <span
                className={`text-[10px] font-mono text-[#5d6f80] ${
                  isMenuOpen ? "hidden" : "group-hover:hidden"
                }`}
              >
                {chat.date}
              </span>

              {/* Delete Icon Button */}
              {onDeleteSession && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onDeleteSession(chat.id);
                  }}
                  className={`items-center justify-center p-1 rounded-md text-[#5d6f80] hover:text-[#ef4444] hover:bg-[rgba(239,68,68,0.12)] transition-colors cursor-pointer ${
                    isMenuOpen ? "flex" : "hidden group-hover:flex"
                  }`}
                  title="Delete conversation"
                >
                  <TrashIcon className="size-3.5" />
                </button>
              )}

              {/* Vertical Triple Dot ⋮ right next to delete icon */}
              <div className="relative">
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setOpenMenuSessionId(isMenuOpen ? null : chat.id);
                  }}
                  className={`items-center justify-center p-1 rounded-md transition-all cursor-pointer ${
                    isMenuOpen
                      ? "flex text-[#38e1ff] bg-[rgba(56,225,255,0.15)] shadow-[0_0_8px_rgba(56,225,255,0.3)]"
                      : "hidden group-hover:flex text-[#5d6f80] hover:text-[#f0f6fc] hover:bg-[rgba(255,255,255,0.08)]"
                  }`}
                  title="More options"
                >
                  <VerticalDotsIcon className="size-3.5" />
                </button>

                {/* Floating Options Menu */}
                {isMenuOpen && (
                  <div
                    onClick={(e) => e.stopPropagation()}
                    className="absolute right-0 top-full mt-1 w-36 rounded-xl border border-[rgba(56,225,255,0.3)] bg-[#0f141f]/98 backdrop-blur-[24px] shadow-[0_16px_36px_rgba(0,0,0,0.8),0_0_16px_rgba(56,225,255,0.15)] py-1.5 z-50 animate-in fade-in zoom-in-95 duration-100 select-none"
                  >
                    {/* Rename option with pen icon */}
                    <button
                      type="button"
                      onClick={() => {
                        setOpenMenuSessionId(null);
                        setEditingSessionId(chat.id);
                        setEditingTitle(chat.title || "");
                      }}
                      className="flex w-full items-center gap-2.5 px-3 py-1.5 text-left text-[12.5px] text-[#cbd5e1] hover:text-[#f0f6fc] hover:bg-[rgba(56,225,255,0.12)] transition-colors cursor-pointer"
                    >
                      <PenIcon className="size-3.5 text-[#8ea3b5]" />
                      <span>Rename</span>
                    </button>

                    {/* Pin / Unpin option with pin icon */}
                    <button
                      type="button"
                      onClick={() => {
                        setOpenMenuSessionId(null);
                        onTogglePinSession?.(chat.id);
                      }}
                      className="flex w-full items-center gap-2.5 px-3 py-1.5 text-left text-[12.5px] text-[#cbd5e1] hover:text-[#f0f6fc] hover:bg-[rgba(56,225,255,0.12)] transition-colors cursor-pointer"
                    >
                      <PinIcon
                        className={`size-3.5 ${chat.isPinned ? "text-[#38e1ff]" : "text-[#8ea3b5]"}`}
                      />
                      <span>{chat.isPinned ? "Unpin" : "Pin"}</span>
                    </button>
                  </div>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    );
  };

  return (
    <div
      className="fixed inset-0 z-50 flex h-[100dvh] w-screen overflow-hidden bg-[#0a0c10] text-[#e8f1f7] animate-in fade-in duration-200 select-text"
      data-name="ClaudeDesktopView"
    >
      {/* Lightbox Preview Modal */}
      <ImagePreviewModal
        file={previewModalFile}
        onClose={() => setPreviewModalFile(null)}
      />

      {/* Hidden file input */}
      <input
        ref={fileInputRef}
        type="file"
        multiple
        className="hidden"
        onChange={(e) => {
          if (e.target.files) handleAddFiles(e.target.files);
          e.target.value = "";
        }}
      />

      {/* Left Sidebar */}
      <aside
        className={`relative flex h-full flex-col border-r border-[#1d2433] bg-[#0e121a] transition-all duration-300 ease-in-out select-none ${
          sidebarOpen ? "w-[260px] min-w-[260px]" : "w-0 min-w-0 overflow-hidden border-r-0"
        }`}
      >
        {/* Sidebar Header with SHADOW Logo & SidebarToggleIcon  */}
        <div className="flex h-[56px] items-center justify-between px-4 border-b-0">
          <div className="flex items-center gap-2.5">
            <div className="flex size-7 items-center justify-center rounded-lg overflow-hidden bg-black border border-[rgba(255,255,255,0.12)] shadow-[0_0_12px_rgba(56,225,255,0.25)]">
              <img src={shadowIcon} alt="SHADOW" className="size-full object-cover" />
            </div>
            <div className="flex flex-col">
              <span className="font-semibold text-[13px] tracking-wide text-[#f0f6fc]">
                SHADOW
              </span>
            </div>
          </div>

          <button
            type="button"
            onClick={() => setSidebarOpen(false)}
            className="flex size-7 items-center justify-center rounded-md text-[#5d6f80] hover:bg-[#192130] hover:text-[#38e1ff] transition-all cursor-pointer"
            title="Collapse sidebar"
            aria-label="Collapse sidebar"
          >
            <SidebarToggleIcon className="size-4" />
          </button>
        </div>

        {/* New Conversation Button (transparent background so no grey box is visible unless hovered/clicked) */}
        <div className="p-3">
          <button
            type="button"
            onClick={onNewSession}
            className="group flex w-full items-center gap-2.5 rounded-2xl border border-transparent bg-transparent hover:bg-[#181e2b] px-3.5 py-2 text-[#e8f1f7] hover:border-[#38e1ff]/70 hover:shadow-[0_0_18px_rgba(56,225,255,0.4)] active:scale-[0.98] active:shadow-[0_0_24px_rgba(56,225,255,0.65)] active:border-[#38e1ff] transition-all duration-200 cursor-pointer"
            title="New conversation"
            aria-label="New conversation"
          >
            {/* Left circular badge with + icon: transparent by default */}
            <div className="flex size-6 shrink-0 items-center justify-center rounded-full bg-transparent group-hover:bg-[#38e1ff] text-[#cbd5e1] group-hover:text-[#05070c] transition-colors">
              <svg className="size-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2.5">
                <path strokeLinecap="round" strokeLinejoin="round" d="M12 4v16m8-8H4" />
              </svg>
            </div>
            <span className="font-medium text-[13.5px] text-[#e8f1f7] tracking-tight group-hover:text-white transition-colors">
              New
            </span>
          </button>
        </div>

        {/* Conversations History List */}
        <div className="flex-1 overflow-y-auto px-2 space-y-1 scroll-invisible">
          {/* Pinned Section (above Recent section when pinned conversations exist) */}
          {pinnedSessions.length > 0 && (
            <div className="space-y-1 mb-2">
              <div className="px-2 pt-2 pb-1 flex items-center justify-between text-[#6b7280]">
                <span className="font-mono text-[10px] font-semibold uppercase tracking-wider text-[#38e1ff] flex items-center gap-1.5">
                  <PinIcon className="size-3 text-[#38e1ff]" />
                  Pinned
                </span>
                <span className="text-[10px] text-[#5d6f80]">{pinnedSessions.length}</span>
              </div>
              {pinnedSessions.map(renderSessionItem)}
            </div>
          )}

          {/* Recent Conversations Section */}
          <div className="px-2 pt-2 pb-1 flex items-center justify-between text-[#6b7280]">
            <span className="font-mono text-[10px] font-semibold uppercase tracking-wider text-[#5d6f80]">
              Recent
            </span>
            <span className="text-[10px] text-[#5d6f80]">{recentSessions.length}</span>
          </div>

          {sessions.length === 0 ? (
            <div className="px-3 py-6 text-center text-[11.5px] text-[#5d6f80] font-mono">
              No previous conversations
            </div>
          ) : (
            recentSessions.map(renderSessionItem)
          )}
        </div>

        {/* Account menu (opens upward) */}
        {renderAccountMenu && sidebarOpen ? (
          <div className="shrink-0 border-t border-[#1d2433] p-2">{renderAccountMenu("row")}</div>
        ) : null}
      </aside>

      {/* Main Conversation Workspace */}
      <main className="relative flex flex-1 flex-col h-full min-w-0 bg-[#0d1017] overflow-hidden">
        {/* Voice Orb in Background of Messages Mode at the center with EXTRA GLOW */}
        <div className="pointer-events-none absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 z-0 opacity-25 overflow-hidden">
          <div
            style={{
              filter: "drop-shadow(0 0 50px rgba(56, 225, 255, 0.4))",
            }}
            className="size-[480px] sm:size-[580px]"
          >
            <VoiceOrb amplitude={amplitude} mode={mode} isVoxMode={false} extraGlow={true} />
          </div>
        </div>

        {/* Top Header Bar with SidebarToggleIcon - Clean and seamless.
            pointer-events-none on the row (except its content) so the
            top-right PROXY exit icon in the app-level TopNavBar stays
            clickable — this fixed-inset view renders on top of it. */}
        <header className="flex h-[52px] items-center justify-between border-b-0 bg-transparent px-4 sm:px-6 z-20 pointer-events-none">
          <div className="flex items-center gap-3 pointer-events-auto">
            {!sidebarOpen && (
              <button
                type="button"
                onClick={() => setSidebarOpen(true)}
                className="flex size-8 items-center justify-center rounded-lg border border-[#252f42] bg-[#141a26] text-[#8ea3b5] hover:text-[#38e1ff] hover:bg-[#1a2233] hover:border-[#38e1ff]/50 hover:shadow-[0_0_12px_rgba(56,225,255,0.25)] transition-all cursor-pointer"
                title="Expand sidebar"
                aria-label="Expand sidebar"
              >
                <SidebarToggleIcon className="size-4" />
              </button>
            )}
            {!sidebarOpen && renderAccountMenu ? renderAccountMenu("chip") : null}
          </div>
        </header>

        {/* Scrollable Messages Stream */}
        <div className="relative z-10 flex-1 overflow-y-auto px-4 sm:px-8 py-6 scroll-invisible">
          <div className="mx-auto max-w-[800px] flex flex-col gap-6">
            {/* Empty State / Welcome Screen: SHOW LIVE VOICE ORB FOR NEW CONVERSATION ONLY */}
            {messages.length === 0 && (
              <div className="my-auto flex flex-col items-center text-center py-6 animate-in fade-in duration-300">
                <div className="relative size-[180px] sm:size-[220px] shrink-0 mb-3 pointer-events-none">
                  <VoiceOrb amplitude={amplitude} mode={mode} isVoxMode={false} extraGlow={false} />
                </div>

                <h2 className="text-2xl font-light tracking-tight text-[#f0f6fc] sm:text-3xl">
                  Good {new Date().getHours() < 12 ? "morning" : new Date().getHours() < 18 ? "afternoon" : "evening"}, how can I help you today?
                </h2>
                <p className="mt-2 text-[13.5px] text-[#8ea3b5] max-w-md">
                  Ask a question, drop files to discuss, or speak directly through the neural voice matrix.
                </p>

                {/* Prompt suggestions grid */}
                <div className="mt-7 grid grid-cols-1 sm:grid-cols-2 gap-3 w-full max-w-[680px]">
                  {PROMPT_SUGGESTIONS.map((prompt, i) => (
                    <button
                      key={i}
                      type="button"
                      onClick={() => onSendMessage(prompt)}
                      className="group flex flex-col items-start rounded-xl border border-[#1b2230] bg-[#111622]/80 p-3.5 text-left transition-all hover:border-[#38e1ff]/40 hover:bg-[#151c2c] hover:shadow-[0_0_16px_rgba(56,225,255,0.12)] cursor-pointer"
                    >
                      <span className="text-[13px] font-medium text-[#d3e0ea] group-hover:text-[#38e1ff] transition-colors">
                        {prompt}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {/* Conversation Messages List */}
            {messages.map((msg, index) => {
              const isUser = msg.role === "root";
              const isAI = msg.role === "ai";
              const isLastAI = isAI && index === lastIndex;

              return isUser ? (
                /* User Message: Content is put into a box with User Icon and Timestamp */
                <div
                  key={msg.id}
                  className="flex items-start justify-end gap-2.5 w-full animate-in fade-in slide-in-from-bottom-2 duration-200"
                >
                  <div className="flex flex-col items-end max-w-[85%] sm:max-w-[75%]">
                    {/* Attached files preview */}
                    {msg.attachments && msg.attachments.length > 0 && (
                      <div className="flex flex-wrap gap-2 mb-2 justify-end">
                        {msg.attachments.map((file) => (
                          <ClaudeFileCard
                            key={file.id}
                            file={file}
                            onPreview={(f) => setPreviewModalFile(f)}
                          />
                        ))}
                      </div>
                    )}

                    {/* User input is put into a card/box */}
                    <div className="relative rounded-2xl px-4 py-3 bg-[#162030] text-[#f0f6fc] border border-[#2b3d5c]/60 shadow-[0_4px_20px_rgba(0,0,0,0.35)]">
                      <FormattedContent text={msg.text} />
                    </div>

                    {/* Timestamp for user message */}
                    <span className="text-[10px] font-mono text-[#5d6f80] mt-1 mr-1">
                      {msg.timestamp || "Just now"}
                    </span>
                  </div>

                  {/* User Icon Avatar */}
                  <div
                    className="size-7 rounded-full bg-[rgba(56,225,255,0.12)] border border-[rgba(56,225,255,0.3)] flex items-center justify-center shrink-0 mt-0.5 shadow-[0_0_8px_rgba(56,225,255,0.2)]"
                    title="User"
                  >
                    <svg className="size-3.5 text-[#38e1ff]" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z" />
                    </svg>
                  </div>
                </div>
              ) : (
                /* AI / SHADOW Message: Not put into box, open text, with SHADOW icon (no word SHADOW) and timestamp */
                <div
                  key={msg.id}
                  className="flex items-start justify-start gap-3 w-full animate-in fade-in slide-in-from-bottom-2 duration-200"
                >
                  {/* SHADOW Icon from /src/ico.png - word SHADOW strictly omitted */}
                  <div
                    className="size-7 rounded-full overflow-hidden shrink-0 mt-1 border border-[rgba(56,225,255,0.28)] shadow-[0_0_10px_rgba(56,225,255,0.25)] bg-[#0d141e]"
                    title="SHADOW"
                  >
                    <img src={shadowIcon} alt="" className="size-full object-cover" />
                  </div>

                  <div className="flex flex-col items-start max-w-[90%] sm:max-w-[85%]">
                    {/* Attached files preview */}
                    {msg.attachments && msg.attachments.length > 0 && (
                      <div className="flex flex-wrap gap-2 mb-2">
                        {msg.attachments.map((file) => (
                          <ClaudeFileCard
                            key={file.id}
                            file={file}
                            onPreview={(f) => setPreviewModalFile(f)}
                          />
                        ))}
                      </div>
                    )}

                    {/* Chain-of-thought box (Claude Desktop style): streams
                        Shadow's reasoning live, then stays collapsed showing
                        the last thought + "Thought for Ns". Replaces the old
                        "Shadow is thinking…" shimmer whenever the model
                        emits thinking. Display-only — never spoken. */}
                    {msg.thinking ? (
                      <ThinkingBox
                        thinking={msg.thinking}
                        active={Boolean(isLastAI && isGenerating)}
                        thoughtMs={msg.thinkingMs}
                        className="mb-1.5 w-full"
                      />
                    ) : null}

                    {/* AI / Shadow reply is NOT in a box: open natural text.
                        While NOTHING has arrived yet (no thinking, no text),
                        show the shimmer so streaming still reads as live. */}
                    <div className="w-full text-[#e8f1f7] text-[15px] leading-relaxed select-text py-0.5">
                      {msg.text === "" && isLastAI && isGenerating && !msg.thinking ? (
                        <div className="flex items-center gap-2 py-1">
                          <span className="flex gap-1">
                            <span className="size-1.5 rounded-full bg-[#38e1ff] animate-ping [animation-duration:1.1s]" />
                            <span className="size-1.5 rounded-full bg-[#38e1ff] animate-ping [animation-delay:0.15s] [animation-duration:1.1s]" />
                            <span className="size-1.5 rounded-full bg-[#38e1ff] animate-ping [animation-delay:0.3s] [animation-duration:1.1s]" />
                          </span>
                          <span className="text-[12.5px] text-[#8ea3b5]">Shadow is thinking…</span>
                        </div>
                      ) : (
                        <FormattedContent text={msg.text} />
                      )}
                    </div>

                    {/* Timestamp & Action Bar */}
                    <div className="flex items-center gap-2 mt-1.5 text-[10.5px] font-mono text-[#5d6f80]">
                      <span>{msg.timestamp || "Just now"}</span>
                      <span>•</span>

                      <button
                        type="button"
                        onClick={() => handleCopyTurn(msg.id, msg.text)}
                        className="flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-[#151c2a] hover:text-[#e8f1f7] transition-colors cursor-pointer"
                        title="Copy message"
                      >
                        {copiedTurnId === msg.id ? (
                          <>
                            <CheckIcon className="size-3 text-[#22c55e]" />
                            <span className="text-[#22c55e]">Copied</span>
                          </>
                        ) : (
                          <>
                            <CopyIcon className="size-3" />
                            <span>Copy</span>
                          </>
                        )}
                      </button>

                      {onSpeak && (() => {
                        const isSpeakingNow =
                          speakingTurnId === msg.id && (speechStream?.isSpeaking || isSpeaking);
                        // PROXY TTS DELAY PROTOCOL: while this message's audio
                        // file is compiling, the button shows a "Compiling"
                        // state (and the diagnostic line below the bar).
                        const isCompilingNow =
                          !isSpeakingNow && ttsCompile?.turnId === msg.id;
                        return (
                          <button
                            type="button"
                            disabled={isCompilingNow}
                            onClick={() => {
                              if (isSpeakingNow) {
                                onStopSpeak?.();
                                setSpeakingTurnId(null);
                              } else if (!isCompilingNow) {
                                setSpeakingTurnId(msg.id);
                                onSpeak?.(msg.text, msg);
                              }
                            }}
                            className={`flex items-center gap-1 rounded px-1.5 py-0.5 transition-colors ${
                              isSpeakingNow
                                ? "bg-[rgba(239,68,68,0.18)] text-[#ef4444] hover:bg-[rgba(239,68,68,0.28)] border border-[rgba(239,68,68,0.4)] cursor-pointer"
                                : isCompilingNow
                                ? "text-[#38e1ff] cursor-wait"
                                : "hover:bg-[#151c2a] hover:text-[#e8f1f7] cursor-pointer"
                            }`}
                            title={
                              isSpeakingNow
                                ? "Stop audio playback"
                                : isCompilingNow
                                ? "Audio file compiling..."
                                : "Read aloud"
                            }
                          >
                            {isSpeakingNow ? (
                              <>
                                <span className="size-2 rounded-[1.5px] bg-[#ef4444]" />
                                <span>Stop</span>
                              </>
                            ) : isCompilingNow ? (
                              <>
                                <span className="proxy-compile-spin" />
                                <span>Compiling</span>
                              </>
                            ) : (
                              <>
                                <SpeakerIcon className="size-3" />
                                <span>Listen</span>
                              </>
                            )}
                          </button>
                        );
                      })()}

                      {isLastAI && speechStream?.isSpeaking && (
                        <span className="flex items-center gap-1 text-[#38e1ff] ml-1">
                          <span className="size-1.5 rounded-full bg-[#38e1ff] animate-ping" />
                          Speaking...
                        </span>
                      )}
                    </div>

                    {/* PROXY TTS status line — shown while the on-demand audio
                        file for this message is being compiled. The parent
                        guarantees a 1s minimum display (warm local TTS can
                        finish in ~150ms, too fast to read) and clears it once
                        playback is underway. */}
                    {ttsCompile?.turnId === msg.id && (
                      <div
                        className="proxy-terminal mt-1.5 flex items-center gap-2 text-[11px] text-[#38e1ff]"
                        style={{ textShadow: "0 0 8px rgba(56,225,255,0.55)" }}
                      >
                        <span className="proxy-compile-spin shrink-0" />
                        <span className="animate-pulse truncate">{ttsCompile.phrase}</span>
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
            <div ref={messagesEndRef} />
          </div>
        </div>

        {/* Floating Composer Bar */}
        <div className="relative z-20 bg-[#0c0f16]/95 px-4 sm:px-6 pt-2 pb-5 backdrop-blur-md flex items-center justify-center">
          <div className="w-full max-w-[min(680px,calc(100%-230px))] max-sm:max-w-[calc(100%-60px)] relative">
            {/* Window Drag Hint Pill */}
            {isWindowDragging && !isComposerDragging && (
              <div className="flex items-center justify-center gap-2 mb-2 animate-in fade-in slide-in-from-bottom-2 duration-200">
                <span className="inline-flex items-center gap-1.5 rounded-full border border-[#38e1ff]/40 bg-[rgba(56,225,255,0.12)] px-3 py-1 text-[11.5px] font-medium text-[#38e1ff] shadow-[0_0_12px_rgba(56,225,255,0.3)]">
                  <span className="size-2 rounded-full bg-[#38e1ff] animate-ping" />
                  Drop file anywhere to attach
                </span>
              </div>
            )}

            {/* Model & effort (left) · working phase (centre) · Voice Catalog
                (right): the same row VOX shows. */}
            <div className="flex items-center gap-2 sm:gap-3 mb-2 px-1 min-w-0">
              {onSelectNexusModel && onChangeThinkingEffort ? (
                <div className="shrink-0">
                  <ModelThinkingPopover
                    currentProvider={activeNexusProvider}
                    currentModel={activeNexusModel}
                    thinkingEffort={thinkingEffort}
                    onSelectModel={onSelectNexusModel}
                    onChangeThinkingEffort={onChangeThinkingEffort}
                  />
                </div>
              ) : (
                <div />
              )}
              <PhaseStrip phase={phase} className="flex-1 basis-0" />
              {onOpenVoiceChooser ? (
                <button
                  type="button"
                  onClick={onOpenVoiceChooser}
                  className="shrink-0 flex items-center gap-1.5 rounded-full border border-[rgba(255,255,255,0.12)] bg-[#0a121e]/80 hover:bg-[#101c2e] hover:border-[#38e1ff] px-2.5 py-1 text-xs font-mono text-[#cbd5e1] transition-all cursor-pointer shadow-[0_2px_8px_rgba(0,0,0,0.4)]"
                  title="Choose TTS voice"
                >
                  <span>🗣 Voice Catalog</span>
                </button>
              ) : (
                <div />
              )}
            </div>

            {/* Seamless unified card without horizontal cut-lines */}
            <div
              onClick={() => textareaRef.current?.focus()}
              onDragEnter={handleComposerDragEnter}
              onDragLeave={handleComposerDragLeave}
              onDragOver={handleComposerDragOver}
              onDrop={handleComposerDrop}
              className={`relative backdrop-blur-[20px] bg-[rgba(20,20,22,0.95)] border transition-all duration-200 rounded-[24px] p-2.5 sm:px-3.5 sm:py-2.5 flex flex-col justify-center cursor-text ${
                justDroppedFlash
                  ? "animate-drop-flash"
                  : isComposerDragging
                  ? "border-[#38e1ff] shadow-[0_0_36px_rgba(56,225,255,0.4)] scale-[1.01]"
                  : isWindowDragging
                  ? "border-[#38e1ff]/60 shadow-[0_0_20px_rgba(56,225,255,0.2)] animate-drop-pulse"
                  : "border-[rgba(255,255,255,0.12)] focus-within:border-[rgba(255,255,255,0.25)] focus-within:shadow-[0_0_24px_rgba(0,0,0,0.5)]"
              }`}
            >
              {/* Screen share — outside the box, to its right (jarvis port). */}
              <ScreenShareButton className="absolute left-full top-1/2 -translate-y-1/2 ml-2.5 max-sm:hidden" />

              {/* Full Interactive Drop Overlay when directly hovering over composer */}
              {isComposerDragging && <ModernDropOverlay isHovering={true} />}

              {/* Attached Files List in Claude Desktop card style - NO cut line! */}
              {attachedFiles.length > 0 && (
                <div
                  onClick={(e) => e.stopPropagation()}
                  className="flex flex-wrap gap-2.5 mb-2.5 w-full animate-in fade-in duration-200 cursor-default"
                >
                  {attachedFiles.map((file) => (
                    <ClaudeFileCard
                      key={file.id}
                      file={file}
                      onRemove={() => handleRemoveFile(file.id)}
                      onPreview={(f) => setPreviewModalFile(f)}
                    />
                  ))}
                </div>
              )}

              {/* Single Unified Row: + on left, textarea in middle, mic/send on right */}
              <div
                className={`flex w-full gap-2.5 ${
                  isMultiLine ? "items-end" : "items-center"
                }`}
              >
                {/* + Button on left — always visible; while recording only
                    the SEND button on the right is swapped for the
                    stop-recording button (temp files can still attach). */}
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    fileInputRef.current?.click();
                  }}
                  aria-label="Add content or attachment"
                  title="Attach files (or drag and drop)"
                  className="flex size-8 items-center justify-center rounded-lg text-[#8ea3b5] hover:text-[#f0f6fc] hover:bg-[rgba(255,255,255,0.06)] active:scale-90 transition-all cursor-pointer shrink-0"
                >
                  <svg className="size-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M12 4v16m8-8H4" />
                  </svg>
                </button>

                {/* Textarea vertically centered in the middle of input box, right beside + icon */}
                <div className="relative min-w-0 flex-1 flex items-center select-text">
                  <textarea
                    ref={textareaRef}
                    value={inputValue}
                    onChange={handleTextareaInput}
                    onKeyDown={handleTextareaKeyDown}
                    onPaste={handlePaste}
                    rows={1}
                    placeholder="Write a message..."
                    className="w-full resize-none bg-transparent proxy-font-pirate text-[15px] leading-[22px] text-[#f0f6fc] placeholder-[#6b7280] outline-none border-none p-0 m-0 block"
                    style={{
                      minHeight: "22px",
                      maxHeight: "160px",
                      overflowY: isMultiLine ? "auto" : "hidden",
                    }}
                  />
                </div>

                {/* Right side: Mic then MicChooser (swapped position with glow) */}
                <div
                  onClick={(e) => e.stopPropagation()}
                  className="flex items-center gap-1.5 shrink-0 select-none cursor-default"
                >
                  {/* While the mic is LIVE the right side is ALWAYS the
                      stop-recording button — the send button is hidden for
                      the whole take (even once the transcript fills the
                      box), so there is no "send" to hit mid-sentence. */}
                  {listening ? (
                    <button
                      type="button"
                      onClick={onToggleMic}
                      aria-label="Recording audio. Click to stop"
                      title="Recording... Click to stop"
                      className="flex items-center gap-1.5 h-8 px-2.5 rounded-lg bg-[rgba(239,68,68,0.18)] border border-[rgba(239,68,68,0.5)] text-[#ef4444] shadow-[0_0_18px_rgba(239,68,68,0.5)] hover:shadow-[0_0_24px_rgba(239,68,68,0.7)] animate-rec-pulse transition-all cursor-pointer select-none shrink-0 active:scale-90"
                    >
                      <span className="relative flex size-2 shrink-0">
                        <span className="absolute inline-flex size-full rounded-full bg-[#ef4444] opacity-75 animate-ping" />
                        <span className="relative inline-flex size-2 rounded-full bg-[#ef4444]" />
                      </span>
                      <div className="flex items-center gap-[2px] h-3.5 px-0.5">
                        <span className="w-[2px] h-full bg-[#ef4444] rounded-full animate-wave-1" />
                        <span className="w-[2px] h-full bg-[#ef4444] rounded-full animate-wave-2" />
                        <span className="w-[2px] h-full bg-[#ef4444] rounded-full animate-wave-3" />
                        <span className="w-[2px] h-full bg-[#ef4444] rounded-full animate-wave-4" />
                      </div>
                      <span className="size-2 rounded-[1.5px] bg-[#ef4444] shrink-0" />
                    </button>
                  ) : isGenerating || isSpeaking ? (
                    <button
                      type="button"
                      onClick={() => onStopSpeak?.()}
                      className="flex size-8 items-center justify-center rounded-lg bg-[rgba(239,68,68,0.2)] border border-[rgba(239,68,68,0.6)] text-[#ef4444] shadow-[0_0_12px_rgba(239,68,68,0.4)] hover:bg-[rgba(239,68,68,0.3)] active:scale-95 transition-all cursor-pointer shrink-0"
                      title="Stop speaking & generating"
                      aria-label="Stop speaking & generating"
                    >
                      <span className="size-2.5 rounded-[1.5px] bg-[#ef4444]" />
                    </button>
                  ) : (
                    <>
                      {/* Send appears only when there is something to send.
                          The mic is NOT swapped out for it: attaching a file
                          made hasContent true, which replaced the mic with
                          Send and left no way to dictate about the file. */}
                      {hasContent && (
                        <button
                          type="button"
                          onClick={handleSend}
                          className={`flex size-8 items-center justify-center rounded-lg shadow-[0_0_12px_rgba(56,225,255,0.4)] hover:scale-105 active:scale-95 transition-all cursor-pointer ${
                            anyTranscribing
                              ? "bg-[rgba(56,225,255,0.25)] text-[#38e1ff] animate-pulse"
                              : "bg-[#38e1ff] text-[#05070c]"
                          }`}
                          title={anyTranscribing ? "Transcribing audio — will send when done" : "Send message (Enter)"}
                          aria-label="Send message"
                        >
                          {anyTranscribing ? (
                            <svg className="size-4 animate-spin" fill="none" viewBox="0 0 24 24">
                              <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" />
                              <path className="opacity-90" fill="currentColor" d="M4 12a8 8 0 018-8v3a5 5 0 00-5 5H4z" />
                            </svg>
                          ) : (
                            <svg className="size-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2.5">
                              <path strokeLinecap="round" strokeLinejoin="round" d="M5 10l7-7m0 0l7 7m-7-7v18" />
                            </svg>
                          )}
                        </button>
                      )}
                      {/* 1. Mic button — always available, files or not */}
                      <button
                        type="button"
                        onClick={onToggleMic}
                        aria-label="Click to speak"
                        title="Speak to SHADOW"
                        className="flex items-center justify-center p-[6px] rounded-lg shrink-0 size-8 transition-all duration-200 cursor-pointer text-[#8ea3b5] hover:text-[#38e1ff] hover:bg-[rgba(56,225,255,0.12)] border border-transparent hover:border-[#38e1ff]/70 hover:shadow-[0_0_18px_rgba(56,225,255,0.45)] hover:scale-[1.05] active:scale-90 active:shadow-[0_0_26px_rgba(56,225,255,0.8)] active:border-[#38e1ff]"
                      >
                        <svg className="size-[17px]" fill="none" viewBox="0 0 16 16">
                          <path d={svgPaths.p38dde300} stroke="currentColor" strokeWidth="1.1" />
                          <path d={svgPaths.pa296280} stroke="currentColor" strokeLinecap="round" strokeWidth="1.1" />
                        </svg>
                      </button>

                      {/* 2. MicChooser device selector to the right of mic */}
                      <MicDeviceSelector
                        selectedDeviceId={selectedMicDeviceId}
                        onSelectDevice={onSelectMicDevice}
                      />
                    </>
                  )}
                </div>
              </div>
            </div>
          </div>

          {/* Power Up Button placed at the exact same height as the input box in Message Mode */}
          {onOpenPowerUp && (
            <div className="absolute right-3 sm:right-6 bottom-3 sm:bottom-5 z-30 flex items-center h-[52px]">
              <PowerUpButton
                waitingCount={waitingKeysCount}
                onClick={onOpenPowerUp}
                className="shrink-0"
              />
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
