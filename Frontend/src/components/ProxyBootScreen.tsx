/**
 * ProxyBootScreen — PROXY MODE activation, presented as a futuristic
 * HUD link-establishment sequence (PROXY LINK). Renders the shared
 * HudBootScreen with PROXY content.
 */
import HudBootScreen, { type HudBootLine } from "./HudBootScreen";

interface ProxyBootScreenProps {
  /** Randomly pre-selected mode-shift feedback line (10 variations upstream). */
  phrase: string;
  /** Called once the full diagnostic sequence has played. */
  onDone: () => void;
}

const BOOT_LINES: readonly HudBootLine[] = [
  { text: "boot proxy kernel", tag: "OK" },
  { text: "detach VOX-mode visual stream", tag: "OK" },
  { text: "lock automatic audio playback", tag: "SEALED" },
  { text: "arm on-demand TTS relay", tag: "ARMED" },
  { text: "attach document pipeline", tag: "ONLINE" },
  { text: "calibrate holographic interface", tag: "DONE" },
];

export default function ProxyBootScreen({ phrase, onDone }: ProxyBootScreenProps) {
  return (
    <HudBootScreen
      label="PROXY LINK"
      header="SHADOW // INTERFACE CONTROL"
      headline={["SYSTEM STATUS: PROXY MODE ACTIVE"]}
      bootLines={BOOT_LINES}
      phrase={phrase}
      footer="TEXT-LINK ONLY · AUDIO LOCKED · TTS ON DEMAND"
      onDone={onDone}
    />
  );
}
