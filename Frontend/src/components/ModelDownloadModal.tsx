import { memo } from "react";

interface ModelDownloadModalProps {
  open: boolean;
  provider: string;
  modelName: string;
  sizeEstimate?: string;
  onClose: () => void;
  onConfirm: () => void;
  downloading: boolean;
  progress?: number;
}

export const ModelDownloadModal = memo(function ModelDownloadModal({
  open,
  provider,
  modelName,
  sizeEstimate,
  onClose,
  onConfirm,
  downloading,
  progress = 0,
}: ModelDownloadModalProps) {
  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-[100] flex items-center justify-center bg-black/75 backdrop-blur-md px-4 animate-in fade-in duration-200 select-none"
    >
      <div className="relative w-full max-w-[420px] rounded-2xl border border-[rgba(56,225,255,0.3)] bg-[#0d111a] p-6 shadow-[0_24px_60px_rgba(0,0,0,0.85),0_0_30px_rgba(56,225,255,0.2)] text-center animate-in zoom-in-95 duration-200">
        <div className="mx-auto mb-4 flex size-14 items-center justify-center rounded-2xl bg-[rgba(56,225,255,0.14)] text-[#38e1ff] border border-[rgba(56,225,255,0.3)] shadow-[0_0_20px_rgba(56,225,255,0.35)]">
          {downloading ? (
            <span className="font-mono text-sm font-bold text-[#38e1ff]">
              {progress > 0 ? `${progress}%` : <span className="size-6 inline-block rounded-full border-2 border-[#38e1ff] border-t-transparent animate-spin" />}
            </span>
          ) : (
            <svg className="size-7" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
              <path strokeLinecap="round" strokeLinejoin="round" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
            </svg>
          )}
        </div>

        <h3 className="font-sans text-[16px] font-medium text-[#f0f6fc]">
          Download Offline Model?
        </h3>

        <p className="mt-2 text-[13px] leading-relaxed text-[#8ea3b5]">
          The offline model for <strong className="text-[#38e1ff] font-semibold">{provider.toUpperCase()} ({modelName})</strong> is not downloaded on this machine {sizeEstimate ? `(${sizeEstimate})` : ""}.
        </p>

        <p className="mt-2 text-[11.5px] leading-normal text-[#5d6f80]">
          To preserve local disk space, models are only downloaded when explicitly confirmed. Would you like to download this model into your local <code className="text-[#8ea3b5] bg-[rgba(255,255,255,0.06)] px-1 rounded">Models/</code> directory?
        </p>

        {downloading && (
          <div className="mt-4 w-full">
            <div className="h-2 w-full overflow-hidden rounded-full bg-[rgba(255,255,255,0.08)]">
              <div
                className="h-full bg-gradient-to-r from-[#00b4d8] to-[#38e1ff] transition-all duration-300"
                style={{ width: `${Math.max(5, progress)}%` }}
              />
            </div>
            <div className="mt-1.5 flex justify-between text-[11px] font-mono text-[#8ea3b5]">
              <span>Downloading weights...</span>
              <span>{progress}%</span>
            </div>
          </div>
        )}

        <div className="mt-6 flex items-center justify-center gap-3">
          <button
            type="button"
            disabled={downloading}
            onClick={onClose}
            className="w-1/2 rounded-xl border border-[rgba(255,255,255,0.1)] bg-[rgba(255,255,255,0.05)] px-4 py-2.5 font-mono text-[12px] font-medium text-[#9ca3af] transition-colors hover:bg-[rgba(255,255,255,0.1)] hover:text-[#f0f6fc] disabled:opacity-40 cursor-pointer"
          >
            No, Cancel
          </button>
          <button
            type="button"
            disabled={downloading}
            onClick={onConfirm}
            className="w-1/2 rounded-xl border border-[#38e1ff]/40 bg-[#38e1ff]/15 px-4 py-2.5 font-mono text-[12px] font-semibold text-[#38e1ff] shadow-[0_0_16px_rgba(56,225,255,0.3)] transition-all hover:bg-[#38e1ff]/25 hover:shadow-[0_0_24px_rgba(56,225,255,0.5)] active:scale-95 disabled:opacity-50 cursor-pointer"
          >
            {downloading ? `Downloading (${progress}%)...` : "Yes, Download"}
          </button>
        </div>
      </div>
    </div>
  );
});

export default ModelDownloadModal;
