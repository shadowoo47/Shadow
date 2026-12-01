import { memo, useEffect, useRef, useState } from "react";
import { BT_SAFE_AUDIO, reportAudioEvent } from "../audioIO";

export interface AudioInputDevice {
  deviceId: string;
  label: string;
  groupId?: string;
  isBluetooth?: boolean;
}

interface MicDeviceSelectorProps {
  selectedDeviceId?: string;
  onSelectDevice?: (deviceId: string, label: string) => void;
  className?: string;
}

// Cleans any artificial "Default - " prefixes from browser device labels
export function cleanDeviceLabel(label: string, index: number): string {
  let cleaned = label
    .replace(/^default\s*[-–:]\s*/i, "")
    .replace(/^communications\s*[-–:]\s*/i, "")
    .replace(/\s*\(default\)\s*/i, "")
    .replace(/\s*\[default\]\s*/i, "")
    .trim();
  if (!cleaned) {
    cleaned = index === 0 ? "Internal Microphone" : `Microphone ${index + 1}`;
  }
  return cleaned;
}

// Bluetooth device identifier helper
export function isBluetoothDevice(label: string): boolean {
  const l = label.toLowerCase();
  return (
    l.includes("bluetooth") ||
    l.includes("airpods") ||
    l.includes("airpod") ||
    l.includes("buds") ||
    l.includes("galaxy buds") ||
    l.includes("pixel buds") ||
    l.includes("freebuds") ||
    l.includes("wh-") ||
    l.includes("wf-") ||
    l.includes("wi-") ||
    l.includes("bose") ||
    l.includes("qc35") ||
    l.includes("qc45") ||
    l.includes("quietcomfort") ||
    l.includes("sony") ||
    l.includes("beats") ||
    l.includes("jbl") ||
    l.includes("sennheiser") ||
    l.includes("shokz") ||
    l.includes("aftershokz") ||
    l.includes("plantronics") ||
    l.includes("poly") ||
    l.includes("hands-free") ||
    l.includes("handsfree") ||
    l.includes("wireless") ||
    l.includes("bt ") ||
    l.includes(" bt") ||
    l.includes("headset")
  );
}

// Crisp official Bluetooth icon
export function BluetoothIcon({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.3"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-label="Bluetooth connected"
    >
      <path d="M6.5 6.5l11 11L12 23V1l5.5 5.5-11 11" />
    </svg>
  );
}

// Genuine available audio input devices only (no simulated or fake hardware)
export const MicDeviceSelector = memo(function MicDeviceSelector({
  selectedDeviceId,
  onSelectDevice,
  className = "",
}: MicDeviceSelectorProps) {
  const [open, setOpen] = useState(false);
  const [devices, setDevices] = useState<AudioInputDevice[]>([]);
  const [currentDeviceId, setCurrentDeviceId] = useState<string>(() => {
    const saved = localStorage.getItem("shadow_mic_device_id");
    if (saved && saved !== "default") return saved;
    return selectedDeviceId || "";
  });
  const [loading, setLoading] = useState(false);
  const [permissionDenied, setPermissionDenied] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);

  // Enumerate input devices WITHOUT ever opening the microphone.
  //
  // The old version called getUserMedia() as a side effect of listing
  // devices (twice: once to "unlock" labels, once whenever a label was
  // empty), and re-ran it on every `devicechange` event. On a Bluetooth
  // headset that is a trap: opening capture flips the headset from A2DP
  // (stereo audio) to HFP (hands-free), that profile switch fires
  // `devicechange`, which opened the microphone again — a self-feeding
  // loop that parks the headset in hands-free mode and eventually wedges
  // it until the user power-cycles it.
  //
  // enumerateDevices() is side-effect free and is the only thing needed
  // here. Labels may be blank until the user grants permission; that is
  // cosmetic, and blank labels are never worth opening a Bluetooth
  // capture stream for.
  const probeRef = useRef(false);

  const fetchDevices = async (requestPermission = false) => {
    setLoading(true);
    setPermissionDenied(false);
    try {
      if (typeof navigator !== "undefined" && navigator.mediaDevices?.enumerateDevices) {
        // Only ever open the mic when the user explicitly asks (opening the
        // picker), and at most once per session — never on a devicechange.
        if (requestPermission && !probeRef.current && navigator.mediaDevices.getUserMedia) {
          probeRef.current = true;
          try {
            // §3.4: even this one explicit probe must use the BT-safe
            // constraints — `{ audio: true }` switches Chrome's AEC/NS/AGC
            // on, which is the profile-flip trigger the take path avoids.
            const stream = await navigator.mediaDevices.getUserMedia({ audio: BT_SAFE_AUDIO });
            reportAudioEvent("gum_ok", {
              dir: "in",
              note: "device-picker permission probe (BT-safe constraints)",
            });
            stream.getTracks().forEach((t) => t.stop());
          } catch (err) {
            reportAudioEvent("gum_fail", {
              dir: "in",
              note: `device-picker probe failed: ${err instanceof Error ? err.message.slice(0, 100) : "unknown"}`,
            });
            setPermissionDenied(true);
          }
        }

        const devList = await navigator.mediaDevices.enumerateDevices();
        const rawAudioInputs = devList.filter((d) => d.kind === "audioinput");

        if (rawAudioInputs.length > 0) {
          // Filter out virtual 'default' and 'communications' aliases if real hardware devices are listed
          const realInputs = rawAudioInputs.filter(
            (d) => d.deviceId !== "default" && d.deviceId !== "communications"
          );
          const candidateList = realInputs.length > 0 ? realInputs : rawAudioInputs;

          // Deduplicate by cleaned label
          const seenLabels = new Set<string>();
          const mapped: AudioInputDevice[] = [];

          candidateList.forEach((d, i) => {
            const cleanedLabel = cleanDeviceLabel(d.label, i);
            if (!seenLabels.has(cleanedLabel)) {
              seenLabels.add(cleanedLabel);
              mapped.push({
                deviceId: d.deviceId,
                label: cleanedLabel,
                groupId: d.groupId,
                isBluetooth: isBluetoothDevice(d.label || ""),
              });
            }
          });

          if (mapped.length > 0) {
            setDevices(mapped);
            if (!mapped.some((d) => d.deviceId === currentDeviceId)) {
              // Automatically choose first available physical microphone
              setCurrentDeviceId(mapped[0].deviceId);
              onSelectDevice?.(mapped[0].deviceId, mapped[0].label);
            }
            setLoading(false);
            return;
          }
        }
        setDevices([]);
      }
    } catch {
      setDevices([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchDevices(false);
    // Debounced: a Bluetooth headset switching between A2DP and HFP fires a
    // burst of devicechange events. Re-listing instantly on each one used to
    // re-trigger the enumeration probe and kept the device thrashing.
    let timer: number | undefined;
    const handleDeviceChange = () => {
      if (timer !== undefined) window.clearTimeout(timer);
      timer = window.setTimeout(() => fetchDevices(false), 500);
    };
    navigator.mediaDevices?.addEventListener("devicechange", handleDeviceChange);
    return () => {
      if (timer !== undefined) window.clearTimeout(timer);
      navigator.mediaDevices?.removeEventListener("devicechange", handleDeviceChange);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (selectedDeviceId && selectedDeviceId !== "default") {
      setCurrentDeviceId(selectedDeviceId);
    }
  }, [selectedDeviceId]);

  // Click outside to close dropdown
  useEffect(() => {
    if (!open) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleKey);
    };
  }, [open]);

  const handleSelect = (device: AudioInputDevice) => {
    setCurrentDeviceId(device.deviceId);
    try {
      localStorage.setItem("shadow_mic_device_id", device.deviceId);
      localStorage.setItem("shadow_mic_device_label", device.label);
    } catch {}
    onSelectDevice?.(device.deviceId, device.label);
    setOpen(false);
  };

  const selectedDevice = devices.find((d) => d.deviceId === currentDeviceId);
  const isCurrentBluetooth = selectedDevice ? selectedDevice.isBluetooth : false;

  return (
    <div ref={dropdownRef} className={`relative inline-flex items-center ${className}`}>
      {/* Mic Chooser Pill Button with Glow on Hover & Click */}
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          const next = !open;
          setOpen(next);
          if (next) fetchDevices(true);
        }}
        aria-expanded={open}
        aria-haspopup="listbox"
        title="Select Microphone Input Device (Bluetooth & System Audio)"
        className={`group relative flex items-center h-8 rounded-[11px] p-[2px] transition-all duration-200 cursor-pointer select-none border ${
          open
            ? "bg-[#27303f] border-[#38e1ff] ring-2 ring-[#38e1ff]/40 shadow-[0_0_22px_rgba(56,225,255,0.6)] scale-[1.02]"
            : "bg-[rgba(255,255,255,0.07)] hover:bg-[rgba(56,225,255,0.12)] border-[rgba(255,255,255,0.1)] hover:border-[#38e1ff]/70 hover:shadow-[0_0_18px_rgba(56,225,255,0.45)] hover:scale-[1.02] active:scale-95 active:shadow-[0_0_26px_rgba(56,225,255,0.75)] active:border-[#38e1ff]"
        }`}
      >
        {/* Left inner square tab with 5 vertical equalizer sound bars */}
        <div className="flex items-center justify-center gap-[2.5px] px-2 h-7 rounded-[8px] bg-[rgba(255,255,255,0.08)] group-hover:bg-[rgba(56,225,255,0.16)] transition-all">
          <span className="w-[2.5px] h-2 bg-[#d1d5db] group-hover:bg-[#38e1ff] rounded-full transition-colors" />
          <span className="w-[2.5px] h-3.5 bg-[#d1d5db] group-hover:bg-[#38e1ff] rounded-full transition-colors" />
          <span className="w-[2.5px] h-5 bg-[#d1d5db] group-hover:bg-[#38e1ff] rounded-full transition-colors" />
          <span className="w-[2.5px] h-3.5 bg-[#d1d5db] group-hover:bg-[#38e1ff] rounded-full transition-colors" />
          <span className="w-[2.5px] h-2 bg-[#d1d5db] group-hover:bg-[#38e1ff] rounded-full transition-colors" />
        </div>

        {/* Right chevron + tiny bluetooth indicator if current device is Bluetooth */}
        <div className="flex items-center justify-center px-1.5 text-[#9ca3af] group-hover:text-[#38e1ff] transition-colors gap-0.5">
          {isCurrentBluetooth && (
            <BluetoothIcon className="size-2.5 text-[#38e1ff] animate-pulse" />
          )}
          <svg
            className={`size-3 transition-transform duration-200 ${open ? "rotate-180 text-[#38e1ff]" : ""}`}
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth="2.4"
          >
            <path strokeLinecap="round" strokeLinejoin="round" d="M19 9l-7 7-7-7" />
          </svg>
        </div>
      </button>

      {/* Floating Popover Dropdown (opens upward above the composer bar) */}
      {open && (
        <div
          onClick={(e) => e.stopPropagation()}
          className="absolute bottom-full right-0 mb-2.5 w-80 rounded-2xl border border-[rgba(56,225,255,0.3)] bg-[#0c1017]/95 backdrop-blur-[24px] shadow-[0_20px_50px_rgba(0,0,0,0.8),0_0_24px_rgba(56,225,255,0.15)] py-2 z-50 animate-in fade-in zoom-in-95 duration-150 select-none"
          role="listbox"
        >
          {/* Header */}
          <div className="flex items-center justify-between px-3.5 py-1.5 border-b border-[rgba(255,255,255,0.06)]">
            <span className="font-mono text-[10.5px] font-semibold tracking-wider uppercase text-[#8ea3b5]">
              Microphone Devices
            </span>
            <button
              type="button"
              onClick={() => fetchDevices(true)}
              className="text-[11px] text-[#38e1ff] hover:underline flex items-center gap-1 cursor-pointer"
              title="Refresh connected devices"
            >
              {loading ? (
                <span className="size-2 rounded-full bg-[#38e1ff] animate-ping" />
              ) : (
                <svg className="size-3" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                </svg>
              )}
              <span>Refresh</span>
            </button>
          </div>

          {/* Device options list */}
          <div className="max-h-64 overflow-y-auto py-1 px-1.5 space-y-1 scroll-invisible">
            {devices.length === 0 ? (
              <div className="py-4 px-3 text-center">
                <p className="text-[12px] text-[#8ea3b5]">
                  {permissionDenied
                    ? "Microphone access blocked in browser."
                    : "No microphone devices found."}
                </p>
                <button
                  type="button"
                  onClick={() => fetchDevices(true)}
                  className="mt-2 text-[11px] text-[#38e1ff] hover:underline px-2.5 py-1 rounded bg-[rgba(56,225,255,0.1)] border border-[rgba(56,225,255,0.25)]"
                >
                  Request Permission / Refresh
                </button>
              </div>
            ) : (
              devices.map((d) => {
                const isSelected = d.deviceId === currentDeviceId;
                const isBt = d.isBluetooth ?? isBluetoothDevice(d.label);

                return (
                  <button
                    key={d.deviceId || d.label}
                    type="button"
                    onClick={() => handleSelect(d)}
                    className={`flex w-full items-center justify-between gap-2.5 px-3 py-2 rounded-xl text-left text-[13px] transition-all cursor-pointer ${
                      isSelected
                        ? "bg-[rgba(56,225,255,0.14)] text-[#f0f6fc] border border-[rgba(56,225,255,0.4)] shadow-[0_0_14px_rgba(56,225,255,0.2)]"
                        : "text-[#9ca3af] hover:text-[#f0f6fc] hover:bg-[rgba(255,255,255,0.06)] border border-transparent"
                    }`}
                    role="option"
                    aria-selected={isSelected}
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      {/* Device Icon: Bluetooth icon for Bluetooth mics, standard mic for others */}
                      <div
                        className={`flex size-6 shrink-0 items-center justify-center rounded-lg ${
                          isSelected
                            ? "bg-[#38e1ff] text-[#05070c] shadow-[0_0_8px_rgba(56,225,255,0.6)]"
                            : isBt
                            ? "bg-[rgba(56,225,255,0.12)] text-[#38e1ff]"
                            : "bg-[rgba(255,255,255,0.06)] text-[#8ea3b5]"
                        }`}
                      >
                        {isBt ? (
                          <BluetoothIcon className="size-3.5" />
                        ) : (
                          <svg className="size-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
                            <path strokeLinecap="round" strokeLinejoin="round" d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 01-3-3V5a3 3 0 116 0v6a3 3 0 01-3 3z" />
                          </svg>
                        )}
                      </div>

                      <div className="flex flex-col min-w-0">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className="truncate font-medium text-[12.5px]">{d.label}</span>
                          {/* Bluetooth indicator badge */}
                          {isBt && (
                            <span className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.2 bg-[rgba(56,225,255,0.15)] text-[9.5px] font-semibold text-[#38e1ff] border border-[rgba(56,225,255,0.3)] shrink-0">
                              <BluetoothIcon className="size-2.5" />
                              BT
                            </span>
                          )}
                        </div>
                        <span className="text-[10px] text-[#5d6f80] truncate">
                          {isBt ? "Bluetooth Wireless Audio" : "Hardware Audio Input"}
                        </span>
                      </div>
                    </div>

                    {isSelected && (
                      <svg className="size-4 shrink-0 text-[#38e1ff]" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2.5">
                        <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                      </svg>
                    )}
                  </button>
                );
              })
            )}
          </div>

          {/* Bluetooth A2DP hint: a connected BT headset usually exposes ONLY
              its playback (Stereo) side — the mic (Hands-Free) input shows up
              in this picker only after the OS is switched to headset mode.
              When a BT device is visible but only one input is listed, say
              exactly how to fix it instead of the list looking "empty". */}
          {devices.length > 0 &&
            devices.length <= 1 &&
            devices.some((d) => d.isBluetooth ?? isBluetoothDevice(d.label)) && (
              <div className="mx-1.5 mb-1.5 rounded-xl border border-[rgba(234,179,8,0.35)] bg-[rgba(234,179,8,0.08)] p-2.5">
                <div className="flex items-center gap-1.5 text-[10.5px] font-mono font-semibold text-[#eab308]">
                  <BluetoothIcon className="size-3" />
                  BLUETOOTH MIC NOT LISTED? A2DP MODE
                </div>
                <p className="mt-1 text-[10px] text-[#8ea3b5] leading-relaxed">
                  Most Bluetooth headsets connect in <span className="text-[#e8f1f7]">stereo (A2DP)</span>{" "}
                  mode — playback only, <span className="text-[#e8f1f7]">no microphone</span>. Switch the
                  headset to <span className="text-[#e8f1f7]">Hands-Free / Headset</span> mode and its mic
                  will appear here:
                </p>
                <ul className="mt-1 list-disc pl-4 space-y-0.5 text-[10px] text-[#8ea3b5] leading-relaxed">
                  <li>
                    <span className="text-[#e8f1f7]">Windows:</span> click the speaker icon → open the
                    device list → pick <span className="text-[#e8f1f7]">“Headset”</span> instead of
                    “Stereo” (or Settings → Bluetooth → your device → Device mode: <i>Headset</i>).
                  </li>
                  <li>
                    <span className="text-[#e8f1f7]">Mac:</span> System Settings → Bluetooth → device ⓘ →
                    Connect to: <span className="text-[#e8f1f7]">Handset</span>.
                  </li>
                </ul>
                <button
                  type="button"
                  onClick={() => fetchDevices(true)}
                  className="mt-1.5 text-[10.5px] font-mono text-[#38e1ff] hover:underline cursor-pointer"
                >
                  Re-check devices →
                </button>
              </div>
            )}

          <div className="px-3.5 pt-1.5 pb-0.5 border-t border-[rgba(255,255,255,0.06)] flex items-center justify-between text-[11px] text-[#5d6f80]">
            <span className="flex items-center gap-1.5">
              <span className="size-1.5 rounded-full bg-[#10b981] animate-pulse" />
              <span>Active audio device</span>
            </span>
            <span className="text-[10.5px] text-[#8ea3b5]">
              {devices.length} {devices.length === 1 ? "input" : "inputs"}
            </span>
          </div>
        </div>
      )}
    </div>
  );
});

export default MicDeviceSelector;
