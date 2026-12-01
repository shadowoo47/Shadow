/**
 * SharedComposer — the unified Shadow input box.
 *
 * Extracted from App.tsx so VOX and Proxy share ONE composer component —
 * same styling, spacing, focus behavior, animations and keyboard handling.
 * Each mode provides its own submit/record handlers via props; nothing
 * mode-specific lives here.
 *
 * The code below is the verbatim VOX/Proxy composer (moved, not rewritten),
 * so VOX and Proxy behavior is byte-identical before and after the
 * extraction (Prompt 2 §12 non-regression).
 */
import { ScreenShareButton } from "../jarvis";
import { memo, useEffect, useRef, useState } from "react";
import MicDeviceSelector from "./Mic";
import { PhaseStrip, type PhaseState } from "./PhaseStrip";
import {
  type AttachedFile,
  ClaudeFileCard,
  ModernDropOverlay,
} from "./FileAttachmentView";

export const COMPOSER_MAX_HEIGHT = 160;

const svgPaths = {
  p38dde300:
    "M10.6667 5.33333C10.6667 3.86058 9.47276 2.66667 8 2.66667C6.52724 2.66667 5.33333 3.86058 5.33333 5.33333V8C5.33333 9.47276 6.52724 10.6667 8 10.6667C9.47276 10.6667 10.6667 9.47276 10.6667 8V5.33333Z",
  pa296280:
    "M12.6667 7.33333V8C12.6667 10.5773 10.5773 12.6667 8 12.6667M8 12.6667C5.42267 12.6667 3.33333 10.5773 3.33333 8V7.33333M8 12.6667V14.6667M5.33333 14.6667H10.6667",
};

function ButtonVoiceInput({
  active,
  shake,
  onClick,
}: {
  active: boolean;
  shake?: boolean;
  onClick: () => void;
}) {
  if (active) {
    return (
      <button
        type="button"
        onClick={onClick}
        aria-label="Recording audio. Click to stop"
        title="Recording... Click to stop"
        className="flex items-center gap-1.5 h-8 px-2.5 rounded-lg bg-[rgba(239,68,68,0.18)] border border-[rgba(239,68,68,0.5)] text-[#ef4444] shadow-[0_0_18px_rgba(239,68,68,0.5)] hover:shadow-[0_0_24px_rgba(239,68,68,0.7)] animate-rec-pulse transition-all cursor-pointer select-none shrink-0 active:scale-90"
      >
        {/* Pulsing red dot */}
        <span className="relative flex size-2 shrink-0">
          <span className="absolute inline-flex size-full rounded-full bg-[#ef4444] opacity-75 animate-ping" />
          <span className="relative inline-flex size-2 rounded-full bg-[#ef4444]" />
        </span>

        {/* Live Dancing Equalizer Audio Waveform Bars */}
        <div className="flex items-center gap-[2px] h-3.5 px-0.5">
          <span className="w-[2px] h-full bg-[#ef4444] rounded-full animate-wave-1" />
          <span className="w-[2px] h-full bg-[#ef4444] rounded-full animate-wave-2" />
          <span className="w-[2px] h-full bg-[#ef4444] rounded-full animate-wave-3" />
          <span className="w-[2px] h-full bg-[#ef4444] rounded-full animate-wave-4" />
        </div>

        {/* Stop square */}
        <span className="size-2 rounded-[1.5px] bg-[#ef4444] shrink-0" />
      </button>
    );
  }

  return (
    <button
      type="button"
      onClick={onClick}
      aria-label="Click to speak"
      title="Speak to SHADOW"
      className={`flex items-center justify-center p-[6px] rounded-lg shrink-0 size-8 transition-all duration-200 cursor-pointer text-[#8ea3b5] hover:text-[#38e1ff] hover:bg-[rgba(56,225,255,0.12)] border border-transparent hover:border-[#38e1ff]/70 hover:shadow-[0_0_18px_rgba(56,225,255,0.45)] hover:scale-[1.05] active:scale-90 active:shadow-[0_0_26px_rgba(56,225,255,0.8)] active:border-[#38e1ff] ${
        shake ? "animate-shake" : ""
      }`}
    >
      <svg className="size-[17px]" fill="none" viewBox="0 0 16 16">
        <path d={svgPaths.p38dde300} stroke="currentColor" strokeWidth="1.1" />
        <path d={svgPaths.pa296280} stroke="currentColor" strokeLinecap="round" strokeWidth="1.1" />
      </svg>
    </button>
  );
}

// Unified Composer with Fixed Cursor Alignment
// Cursor starts in the vertical middle of the input box, right beside the + icon (not above +)
export const Composer = memo(function Composer({
  value,
  onChange,
  onKeyDown,
  listening,
  onToggleMic,
  onSend,
  inputRef,
  micShake,
  attachedFiles,
  onRemoveFile,
  onAddFiles,
  onPreviewImage,
  isWindowDragging,
  selectedMicDeviceId,
  onSelectMicDevice,
  placeholder = "Write a message...",
  /** Draw the input in the ONE PIECE face (VOX / Proxy). */
  pirateFont = false,
  /** Live working phase (listening / thinking / searching / …) shown on the
      strip just above the box. Passed by every mode; omit to hide. */
  phase = null,
}: {
  value: string;
  onChange: (value: string) => void;
  onKeyDown: (event: React.KeyboardEvent<HTMLTextAreaElement>) => void;
  listening: boolean;
  onToggleMic: () => void;
  onSend: () => void;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  micShake: boolean;
  attachedFiles: AttachedFile[];
  onRemoveFile: (id: string) => void;
  onAddFiles: (files: FileList | File[]) => void;
  onPreviewImage: (file: AttachedFile) => void;
  isWindowDragging: boolean;
  selectedMicDeviceId?: string;
  onSelectMicDevice?: (deviceId: string, label: string) => void;
  /** Placeholder text for the input box. */
  placeholder?: string;
  pirateFont?: boolean;
  phase?: PhaseState | null;
}) {
  const anyTranscribing = attachedFiles.some((f) => f.isTranscribing);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [isComposerDragging, setIsComposerDragging] = useState(false);
  const [justDroppedFlash, setJustDroppedFlash] = useState(false);
  const composerDragCounter = useRef(0);

  const isMultiLine = value.includes("\n") || value.length > 60;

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
    setIsComposerDragging(false);
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      onAddFiles(e.dataTransfer.files);
      setJustDroppedFlash(true);
      setTimeout(() => setJustDroppedFlash(false), 700);
      setTimeout(() => inputRef.current?.focus(), 50);
    }
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    if (e.clipboardData.files && e.clipboardData.files.length > 0) {
      e.preventDefault();
      onAddFiles(e.clipboardData.files);
      setJustDroppedFlash(true);
      setTimeout(() => setJustDroppedFlash(false), 700);
    }
  };

  const handleChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const val = e.target.value;
    onChange(val);

    const el = inputRef.current;
    if (el) {
      if (!val.includes("\n") && val.length < 50) {
        if (el.style.height !== "22px") {
          el.style.height = "22px";
          el.style.overflowY = "hidden";
        }
      } else {
        el.style.height = "auto";
        const nextHeight = Math.min(el.scrollHeight, COMPOSER_MAX_HEIGHT);
        el.style.height = `${Math.max(22, nextHeight)}px`;
        el.style.overflowY = el.scrollHeight > COMPOSER_MAX_HEIGHT ? "auto" : "hidden";
      }
    }
  };

  // Claude-style auto-grow: the box expands with the live transcript (or
  // typed text) up to the max height, and ONLY past the cap does the text
  // scroll. This removes the tiny 22px box + vertical scrollbar that used
  // to appear while recording.
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "22px";
    const next = Math.min(el.scrollHeight, COMPOSER_MAX_HEIGHT);
    el.style.height = `${next}px`;
    el.style.overflowY = el.scrollHeight > COMPOSER_MAX_HEIGHT ? "auto" : "hidden";
  }, [value, inputRef, attachedFiles.length]);

  const hasContent = Boolean(value.trim()) || attachedFiles.length > 0;

  return (
    <>
      {/* Working phase, pinned just above the input box (all modes that use
          this composer). The row keeps its height when idle, so the box
          never jumps. */}
      <PhaseStrip phase={phase} className="mb-1 w-full" />
      <div
        onClick={() => inputRef.current?.focus()}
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
        data-name="Composer"
      >
        {/* Screen share — outside the box, to its right (jarvis port). */}
        <ScreenShareButton className="absolute left-full top-1/2 -translate-y-1/2 ml-2.5 max-sm:hidden" />
        {/* Hidden file input */}
        <input
          ref={fileInputRef}
          type="file"
          multiple
          className="hidden"
          onChange={(e) => {
            if (e.target.files) onAddFiles(e.target.files);
            e.target.value = "";
          }}
        />

        {/* Modern Interactive Drop Overlay */}
        {isComposerDragging && <ModernDropOverlay isHovering={true} />}

        {/* Attached Files List in Claude Desktop card style */}
        {attachedFiles.length > 0 && (
          <div
            onClick={(e) => e.stopPropagation()}
            className="flex flex-wrap gap-2.5 mb-2.5 w-full animate-in fade-in duration-200 cursor-default"
          >
            {attachedFiles.map((file) => (
              <ClaudeFileCard
                key={file.id}
                file={file}
                onRemove={() => onRemoveFile(file.id)}
                onPreview={onPreviewImage}
              />
            ))}
          </div>
        )}

        {/* Single Unified Row: + on left, textarea in middle, mic/send on right */}
        {/* Blinking cursor starts right at vertical center beside the + icon, never above + */}
        <div
          className={`flex w-full gap-2.5 ${
            isMultiLine ? "items-end" : "items-center"
          }`}
        >
          {/* + Button on left — stays visible at all times (the user wants
              temp files attachable mid-recording; only the SEND button is
              swapped for the stop-recording button while the mic is live). */}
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
              ref={inputRef}
              value={value}
              onChange={handleChange}
              onKeyDown={onKeyDown}
              onPaste={handlePaste}
              rows={1}
              placeholder={placeholder}
              className={`w-full resize-none bg-transparent text-[15px] leading-[22px] text-[#f0f6fc] placeholder-[#6b7280] outline-none border-none p-0 m-0 block [scrollbar-width:none] [&::-webkit-scrollbar]:hidden [&::-webkit-scrollbar-thumb]:bg-transparent ${pirateFont ? "vox-font-pirate" : "font-sans"}`}
              style={{
                minHeight: "22px",
                maxHeight: `${COMPOSER_MAX_HEIGHT}px`,
                overflowY: isMultiLine ? "auto" : "hidden",
              }}
            />
          </div>

          {/* Right side: Mic then MicChooser (swapped position) */}
          <div
            onClick={(e) => e.stopPropagation()}
            className="flex items-center gap-1.5 shrink-0 select-none cursor-default"
          >
            {/* While the mic is LIVE the right side is ALWAYS the
                stop-recording button — the send button is hidden for the
                duration of the take (even once the transcript fills the
                box), so there is no "send" to accidentally hit mid-sentence. */}
            {listening ? (
              <ButtonVoiceInput active={listening} shake={micShake} onClick={onToggleMic} />
            ) : (
              <>
                {/* Send appears only when there is something to send. The mic
                    is NOT swapped out for it: attaching a file used to make
                    hasContent true, which replaced the mic with Send and left
                    no way to dictate a message about the attachment. */}
                {hasContent && (
                  <button
                    type="button"
                    onClick={onSend}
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
                {/* Mic button first */}
                <ButtonVoiceInput active={false} shake={micShake} onClick={onToggleMic} />
                {/* Mic device chooser second (swapped to right of mic) */}
                <MicDeviceSelector
                  selectedDeviceId={selectedMicDeviceId}
                  onSelectDevice={onSelectMicDevice}
                />
              </>
            )}
          </div>
        </div>
      </div>
    </>
  );
});
