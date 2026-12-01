import { useEffect, useState } from "react";
import { friendlyMessage } from "./lib/errors";
import { api, formatBytes, formatTime } from "./api";
import { TUNABLE_META, type VoiceMatrix } from "./useVoiceMatrix";
import ModelDownloadModal from "./components/ModelDownloadModal";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-[10px] border-t border-[rgba(142,163,181,0.10)] pt-[16px]">
      <h2 className="font-mono text-[10px] uppercase tracking-[1.6px] text-[#5d6f80]">
        {title}
      </h2>
      {children}
    </section>
  );
}

const INPUT_CLASS =
  "w-full rounded-[10px] border border-[rgba(142,163,181,0.18)] bg-[rgba(255,255,255,0.02)] px-[12px] py-[9px] font-sans font-light text-[13px] font-light text-[#e8f1f7] outline-none transition-colors placeholder:text-[#4a5a6b] focus:border-[rgba(56,225,255,0.45)]";

const BUTTON_PRIMARY =
  "rounded-[10px] border border-[rgba(56,225,255,0.35)] bg-[rgba(56,225,255,0.10)] px-[14px] py-[8px] font-mono text-[11px] uppercase tracking-[1.2px] text-[#38e1ff] transition-colors hover:bg-[rgba(56,225,255,0.16)] disabled:opacity-40";

const BUTTON_GHOST =
  "rounded-[10px] border border-[rgba(142,163,181,0.18)] px-[14px] py-[8px] font-mono text-[11px] uppercase tracking-[1.2px] text-[#8ea3b5] transition-colors hover:border-[rgba(142,163,181,0.38)] hover:text-[#e8f1f7] disabled:opacity-40";

const ACCESS_LABEL: Record<string, string> = {
  free: "free",
  free_limits: "free · limits",
  paid: "paid",
};

function Tag({ children }: { children: React.ReactNode }) {
  return (
    <span className="rounded-[7px] border border-[rgba(142,163,181,0.16)] px-[7px] py-[2px] font-mono text-[10px] uppercase tracking-[1.2px] text-[#5d6f80]">
      {children}
    </span>
  );
}

export default function SettingsPanel({
  matrix,
  open,
  onClose,
}: {
  matrix: VoiceMatrix;
  open: boolean;
  onClose: () => void;
}) {
  const [downloadModal, setDownloadModal] = useState<{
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
  const [downloading, setDownloading] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const provider = matrix.selected;

  const handleDownloadConfirm = async () => {
    setDownloading(true);
    try {
      await api.downloadModel(downloadModal.provider, downloadModal.modelName);
      await matrix.reload();
      setDownloadModal({ open: false, provider: "", modelName: "" });
    } catch (err) {
      alert(friendlyMessage(err, "tts"));
    } finally {
      setDownloading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-40 flex justify-end" data-name="Settings panel">
      <div
        className="absolute inset-0 bg-[rgba(5,7,12,0.55)] backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        role="dialog"
        aria-label="Voice setup"
        className="scroll-thin relative flex h-full w-[clamp(280px,30vw,420px)] max-w-full flex-col gap-[16px] overflow-y-auto border-l border-[rgba(142,163,181,0.14)] bg-[rgba(9,12,19,0.97)] px-[22px] py-[20px]"
      >
        <header className="flex items-start justify-between gap-[12px]">
          <div className="flex flex-col gap-[4px]">
            <h1 className="font-sans font-light text-[15px] font-light text-[#e8f1f7]">
              Voice setup
            </h1>
            <p className="font-mono text-[10px] uppercase tracking-[1.4px] text-[#5d6f80]">
              {provider ? `${provider.label} · ${provider.reach}` : "no provider"}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-[8px] px-[10px] py-[5px] font-mono text-[11px] uppercase tracking-[1.2px] text-[#8ea3b5] transition-colors hover:bg-[rgba(142,163,181,0.08)] hover:text-[#e8f1f7]"
          >
            Close
          </button>
        </header>

        <Section title="Providers">
          <div className="flex flex-col gap-[4px]">
            {matrix.providers.map((item) => {
              const active = item.id === matrix.selectedId;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => matrix.selectProvider(item.id)}
                  className={`flex items-center gap-[10px] rounded-[10px] px-[10px] py-[8px] text-left transition-colors ${
                    active ? "bg-[rgba(56,225,255,0.09)]" : "hover:bg-[rgba(142,163,181,0.06)]"
                  }`}
                >
                  <span
                    className={`size-[6px] shrink-0 rounded-full ${
                      item.ready ? "bg-[#38e1ff]" : "bg-[#5d6f80]"
                    }`}
                  />
                  <span
                    className={`flex-1 truncate font-sans font-light text-[13px] font-light ${
                      active ? "text-[#e8f1f7]" : "text-[#8ea3b5]"
                    }`}
                  >
                    {item.label}
                  </span>
                  {item.isDefault && (
                    <span className="font-mono text-[10px] uppercase tracking-[1.2px] text-[#5d6f80]">
                      default
                    </span>
                  )}
                </button>
              );
            })}
          </div>
          {provider && (
            <div className="flex flex-col gap-[8px]">
              {provider.summary && (
                <p className="font-sans font-light text-[12px] font-light leading-[17px] text-[#8ea3b5]">
                  {provider.summary}
                </p>
              )}
              <div className="flex flex-wrap items-center gap-[6px]">
                {provider.tags.map((tag) => (
                  <Tag key={tag}>{tag}</Tag>
                ))}
                <Tag>{ACCESS_LABEL[provider.access] ?? provider.access}</Tag>
                {provider.requiresApiKey && <Tag>api key</Tag>}
              </div>

              {!provider.ready && (provider.id === "piper" || provider.id === "pocket-tts") && (
                <div className="mt-2.5 rounded-xl border border-[rgba(56,225,255,0.3)] bg-[rgba(56,225,255,0.06)] p-3 flex flex-col gap-2">
                  <div className="flex items-center justify-between">
                    <span className="font-sans text-[12px] text-[#f0f6fc] font-medium">
                      Offline Model Not Downloaded
                    </span>
                    <span className="font-mono text-[11px] text-[#38e1ff]">
                      {provider.id === "piper" ? "~63 MB" : "~10 MB"}
                    </span>
                  </div>
                  <p className="font-sans font-light text-[11.5px] text-[#8ea3b5] leading-normal">
                    This model is not stored locally to save your disk space. Click below to confirm download.
                  </p>
                  <button
                    type="button"
                    onClick={() =>
                      setDownloadModal({
                        open: true,
                        provider: provider.id,
                        modelName: provider.id === "piper" ? "en_US-lessac-medium" : "pocket-tts-v1",
                        sizeEstimate: provider.id === "piper" ? "~63 MB" : "~150 MB",
                      })
                    }
                    className="w-full mt-1 rounded-lg border border-[rgba(56,225,255,0.4)] bg-[rgba(56,225,255,0.14)] py-1.5 font-mono text-[11.5px] font-semibold text-[#38e1ff] transition-all hover:bg-[rgba(56,225,255,0.22)] shadow-[0_0_12px_rgba(56,225,255,0.25)] cursor-pointer"
                  >
                    Download Model (Yes / No)
                  </button>
                </div>
              )}
            </div>
          )}
        </Section>

        {provider && (
          <>
            <Section title="Voice">
              {matrix.voices.length > 0 ? (
                <select
                  value={matrix.voiceId}
                  onChange={(event) => matrix.setVoiceId(event.target.value)}
                  className={INPUT_CLASS}
                >
                  {matrix.voices.map((voice) => (
                    <option key={voice.id} value={voice.id} className="bg-[#0a0e15]">
                      {voice.label}
                    </option>
                  ))}
                </select>
              ) : (
                <p className="font-sans font-light text-[13px] font-light text-[#5d6f80]">
                  No voices are available.
                </p>
              )}
            </Section>
          </>
        )}
      </aside>

      {/* Model Download Confirmation Modal */}
      <ModelDownloadModal
        open={downloadModal.open}
        provider={downloadModal.provider}
        modelName={downloadModal.modelName}
        sizeEstimate={downloadModal.sizeEstimate}
        downloading={downloading}
        onClose={() => setDownloadModal({ open: false, provider: "", modelName: "" })}
        onConfirm={handleDownloadConfirm}
      />
    </div>
  );
}
