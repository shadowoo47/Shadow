/**
 * VoxBootScreen — VOX MODE activation (Voice-Operated Transmission),
 * presented as a futuristic HUD link-establishment sequence
 * (VOX PROTOCOL). Renders the shared HudBootScreen with VOX content.
 *
 * Played on an explicit PROXY → VOX shift, a cold restart landing in
 * VOX Mode, or a complete backend server reconnection — never on a
 * standard page refresh.
 */
import HudBootScreen, { type HudBootLine } from "./HudBootScreen";

interface VoxBootScreenProps {
  /** Randomly pre-selected VOX mode-shift feedback line (10 upstream). */
  phrase: string;
  /** Called once the full boot sequence has played. */
  onDone: () => void;
}

const BOOT_LINES: readonly HudBootLine[] = [
  { text: "engage vocal recognition nodes", tag: "ONLINE" },
  { text: "calibrate transmission frequencies", tag: "LOCKED" },
  { text: "route audio pipeline to VOX", tag: "ROUTED" },
  { text: "arm auto-speech synthesis relay", tag: "ARMED" },
  { text: "unlock automatic playback matrix", tag: "UNSEALED" },
  { text: "verify voice-operated transmission", tag: "CONFIRMED" },
];

export default function VoxBootScreen({ phrase, onDone }: VoxBootScreenProps) {
  return (
    <HudBootScreen
      label="VOX PROTOCOL"
      header="SHADOW // VOICE PROTOCOL CONTROL"
      headline={["INITIALIZING VOX PROTOCOL", "// VOICE-OPERATED TRANSMISSION ONLINE"]}
      bootLines={BOOT_LINES}
      phrase={phrase}
      footer="VOICE-OPERATED TRANSMISSION · AUTO-TTS ONLINE"
      onDone={onDone}
    />
  );
}
