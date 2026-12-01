import { useState } from "react";
import { friendlyMessage } from "../lib/errors";
import { api } from "../api";

export interface AttachedFile {
  id: string;
  name: string;
  size: number;
  type: string;
  extension?: string;
  previewUrl?: string;
  lineCount?: number;
  rawFile?: File;
  textContent?: string;
  audioTranscription?: string;
  isTranscribing?: boolean;
  dataUrl?: string;
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function createAttachedFile(
  f: File,
  onUpdate?: (id: string, updates: Partial<AttachedFile>) => void,
  /** Let the caller track audio transcription so a SEND can wait for it. */
  onTranscribeStart?: (id: string, promise: Promise<string>) => void,
): AttachedFile {
  const ext = f.name.includes(".") ? f.name.split(".").pop()?.toLowerCase() || "" : "";
  const isImage =
    f.type.startsWith("image/") ||
    ["png", "jpg", "jpeg", "webp", "gif", "svg", "bmp"].includes(ext);
  // ANY audio format: the backend decodes mp3/m4a/ogg/flac/... to 16 kHz
  // mono WAV and transcribes it exactly like a wav upload.
  const isAudio =
    f.type.startsWith("audio/") ||
    ["wav", "mp3", "m4a", "ogg", "oga", "opus", "flac", "aac", "webm"].includes(ext);

  let previewUrl: string | undefined = undefined;
  if (isImage) {
    try {
      previewUrl = URL.createObjectURL(f);
    } catch {
      // Fallback
    }
  }

  const id = `${f.name}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  const item: AttachedFile = {
    id,
    name: f.name,
    size: f.size,
    type: f.type || (isAudio ? `audio/${ext || "wav"}` : `application/${ext || "octet-stream"}`),
    extension: ext.toUpperCase() || "FILE",
    previewUrl,
    rawFile: f,
    isTranscribing: isAudio,
  };

  // Asynchronously read text/code/markdown content (NEVER binary audio —
  // that is how an mp3 once surfaced as "1429 lines" of garbage).
  if (!isImage && !isAudio && f.size < 4 * 1024 * 1024) {
    const reader = new FileReader();
    reader.onload = () => {
      const text = typeof reader.result === "string" ? reader.result : "";
      const count = text.split("\n").length;
      if (onUpdate) {
        onUpdate(id, { lineCount: count, textContent: text });
      }
    };
    reader.readAsText(f);
  }

  // Asynchronously read base64 data for images
  if (isImage && f.size < 10 * 1024 * 1024) {
    const imgReader = new FileReader();
    imgReader.onload = () => {
      const dataUrl = typeof imgReader.result === "string" ? imgReader.result : undefined;
      if (onUpdate && dataUrl) {
        onUpdate(id, { dataUrl });
      }
    };
    imgReader.readAsDataURL(f);
  }

  // Asynchronously transcribe audio files (wav, mp3, m4a, ogg, ...) via backend STT.
  // The returned promise is handed to the caller (onTranscribeStart) so that a
  // SEND while transcription is still running can WAIT for the transcript and
  // only then send the message to the AI — instead of sending an empty
  // "(Transcribing audio...)" stub that the model then reports as a failure.
  if (isAudio) {
    const transcription: Promise<string> = api
      .transcribeAudio(f, f.name)
      .then((res) => {
        const text = res.text || "(No speech detected in audio file)";
        onUpdate?.(id, { audioTranscription: text, isTranscribing: false });
        return text;
      })
      .catch((err) => {
        const text = `(Audio transcription failed: ${friendlyMessage(err, "stt")})`;
        onUpdate?.(id, { audioTranscription: text, isTranscribing: false });
        return text;
      });
    onTranscribeStart?.(id, transcription);
  }

  return item;
}

export function extractAttachmentImages(attachments?: AttachedFile[]): string[] {
  if (!attachments || attachments.length === 0) return [];
  const images: string[] = [];
  for (const f of attachments) {
    if (f.dataUrl) {
      images.push(f.dataUrl);
    }
  }
  return images;
}

export function buildRichPromptWithAttachments(
  text: string,
  attachments?: AttachedFile[],
): string {
  if (!attachments || attachments.length === 0) {
    return text;
  }

  const sections: string[] = [];
  if (text && text.trim()) {
    sections.push(text.trim());
  }

  for (const file of attachments) {
    const ext = file.extension?.toLowerCase() || "";
    if (file.type.startsWith("audio/") || ["wav", "mp3", "m4a", "ogg", "opus", "flac", "aac", "webm"].includes(ext) || file.audioTranscription) {
      sections.push(
        `--- Audio Attachment: ${file.name} (${formatFileSize(file.size)}) ---\n` +
          `Transcribed Audio Content: "${file.audioTranscription || "(Transcribing audio...)"}"\n` +
          `--- End of Audio Attachment: ${file.name} ---`,
      );
    } else if (file.textContent) {
      sections.push(
        `--- Attachment: ${file.name} (${file.lineCount || file.textContent.split("\n").length} lines, ${formatFileSize(file.size)}) ---\n` +
          `${file.textContent}\n` +
          `--- End of Attachment: ${file.name} ---`,
      );
    } else if (file.dataUrl) {
      sections.push(
        `--- Image Attachment: ${file.name} (${file.type}, ${formatFileSize(file.size)}) ---\n` +
          `[User attached image: ${file.name} (${file.type}, ${formatFileSize(file.size)})]\n` +
          `--- End of Image Attachment: ${file.name} ---`,
      );
    } else {
      sections.push(
        `--- Attachment: ${file.name} (${formatFileSize(file.size)}, ${file.type}) ---\n` +
          `[Attached file: ${file.name}]\n` +
          `--- End of Attachment: ${file.name} ---`,
      );
    }
  }

  return sections.join("\n\n");
}

// Exactly matching Claude Desktop's dropped file card in the user's screenshot
export function ClaudeFileCard({
  file,
  onRemove,
  onPreview,
}: {
  file: AttachedFile;
  onRemove?: () => void;
  onPreview?: (file: AttachedFile) => void;
}) {
  const subtitle =
    file.isTranscribing
      ? "Transcribing..."
      : file.audioTranscription
      ? `Transcribed ${file.extension || "audio"}`
      : typeof file.lineCount === "number"
      ? `${file.lineCount} lines`
      : formatFileSize(file.size);

  return (
    <div
      onClick={() => {
        if (file.previewUrl && onPreview) onPreview(file);
      }}
      className={`group/card relative flex flex-col justify-between w-[124px] h-[98px] p-3 rounded-xl bg-[#1e1e1e] border border-[rgba(255,255,255,0.08)] shadow-md select-none transition-all duration-150 animate-in fade-in zoom-in-95 hover:border-[rgba(255,255,255,0.18)] hover:bg-[#232323] ${
        file.previewUrl ? "cursor-pointer" : ""
      }`}
    >
      {/* Top: File name and lines/size */}
      <div className="flex flex-col min-w-0 pr-3">
        <span
          className="font-medium text-[13px] text-[#f0f0f0] truncate leading-snug"
          title={file.name}
        >
          {file.name}
        </span>
        <span className="text-[11px] text-[#8e8e8e] mt-1 font-sans leading-tight">
          {subtitle}
        </span>
      </div>

      {/* Bottom: Extension badge or image mini-preview */}
      <div className="flex items-center justify-between mt-auto pt-1">
        <span className="rounded-[4px] bg-[#2a2a2a] px-1.5 py-0.5 text-[10px] font-mono font-semibold tracking-wider text-[#8e8e8e] uppercase">
          {file.extension || "FILE"}
        </span>

        {file.previewUrl && (
          <img
            src={file.previewUrl}
            alt={file.name}
            className="size-5 rounded object-cover border border-white/10"
          />
        )}
      </div>

      {/* Top-Right: Remove button on hover */}
      {onRemove && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onRemove();
          }}
          className="absolute top-2 right-2 flex size-4 items-center justify-center rounded-full bg-[#2a2a2a] text-[#8e8e8e] hover:bg-[#ff4444] hover:text-white transition-all cursor-pointer opacity-0 group-hover/card:opacity-100"
          title="Remove file"
          aria-label="Remove file"
        >
          <svg className="size-2.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2.5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      )}
    </div>
  );
}

// Full Interactive Dropzone Overlay when hovering directly over the input composer
export function ModernDropOverlay({ isHovering }: { isHovering: boolean }) {
  return (
    <div className="pointer-events-none absolute inset-0 z-40 flex flex-col items-center justify-center rounded-[22px] border-2 border-dashed border-[#38e1ff] bg-gradient-to-b from-[rgba(12,28,48,0.96)] to-[rgba(7,14,24,0.97)] backdrop-blur-md shadow-[0_0_35px_rgba(56,225,255,0.35),inset_0_0_20px_rgba(56,225,255,0.15)] animate-in fade-in zoom-in-98 duration-150 overflow-hidden">
      {/* Radiant Background Sonic Ripples */}
      <div className="absolute size-24 rounded-full border border-[#38e1ff]/30 animate-ripple pointer-events-none" />
      <div className="absolute size-36 rounded-full border border-[#38e1ff]/20 animate-ripple pointer-events-none [animation-delay:400ms]" />

      <div className="relative z-10 flex flex-col items-center gap-1.5 px-4 text-center">
        {/* Animated Upload Icon */}
        <div className="flex size-9 items-center justify-center rounded-full bg-[rgba(56,225,255,0.15)] text-[#38e1ff] shadow-[0_0_16px_rgba(56,225,255,0.4)] animate-float-upload">
          <svg className="size-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2.4">
            <path strokeLinecap="round" strokeLinejoin="round" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" />
          </svg>
        </div>

        <div className="flex flex-col items-center">
          <span className="font-semibold text-[13.5px] tracking-wide text-[#f0f6fc]">
            {isHovering ? "Release to attach files" : "Drop files anywhere here"}
          </span>
          <span className="text-[11px] text-[#8ea3b5] mt-0.5">
            Images, Documents, PDFs, Code, Audio
          </span>
        </div>
      </div>
    </div>
  );
}

// Lightbox Modal for clicking and previewing attached images
export function ImagePreviewModal({
  file,
  onClose,
}: {
  file: AttachedFile | null;
  onClose: () => void;
}) {
  if (!file || !file.previewUrl) return null;

  return (
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md p-4 animate-in fade-in duration-200 select-none cursor-pointer"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="relative max-h-[85vh] max-w-[90vw] overflow-hidden rounded-2xl border border-[rgba(255,255,255,0.12)] bg-[#0d1117] p-2 shadow-2xl animate-in zoom-in-95 duration-200 cursor-default"
      >
        <div className="flex items-center justify-between px-3 py-2 border-b border-[rgba(255,255,255,0.06)]">
          <span className="text-[13px] font-medium text-[#f0f6fc] truncate max-w-[300px]">
            {file.name}
          </span>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-[#8ea3b5] hover:text-[#f0f6fc] hover:bg-[rgba(255,255,255,0.08)] transition-all cursor-pointer"
          >
            <svg className="size-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
              <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        <div className="flex items-center justify-center p-3 max-h-[70vh] overflow-hidden">
          <img
            src={file.previewUrl}
            alt={file.name}
            className="max-h-[65vh] max-w-full rounded-lg object-contain shadow-lg"
          />
        </div>
      </div>
    </div>
  );
}
