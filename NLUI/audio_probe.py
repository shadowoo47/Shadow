"""Audio-probe — the diagnostic command for mic/headset problems.

Run it on the machine where Shadow has audio trouble (the owner's Windows
box with the Bluetooth headset connected):

    python NLUI/audio_probe.py            # from the Shadow root
    python -m audio_probe audio-probe     # from the NLUI directory

Dumps: every audio device (name, host API, channels, default samplerate,
whether it is the system default in/out), the default input/output, the
PortAudio host APIs present, the samplerates each input device accepts
(best effort — probed without opening a stream), and the number of audio
streams the SHADOW BACKEND currently holds open (0 by design: the stream
engine runs RealtimeSTT with use_microphone=False and playback happens in
the browser). Paste the whole output back into the session.

Designed to run anywhere: without sounddevice/PortAudio it prints an
honest message instead of failing, and exits 0 either way.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

PROBE_RATES = (8000, 16000, 22050, 24000, 44100, 48000)


def _probe_supported_rates(device_index: int, is_input: bool) -> list[int]:
    """Best-effort supported-samplerate probe (opens NO stream).

    ``sounddevice.check_input_settings`` only validates parameters, so
    nothing is opened and nothing can start holding a device.
    """
    import sounddevice as sd  # noqa: PLC0415

    ok: list[int] = []
    for rate in PROBE_RATES:
        try:
            if is_input:
                sd.check_input_settings(device=device_index, samplerate=rate, channels=1)
            else:
                sd.check_output_settings(device=device_index, samplerate=rate, channels=2)
            ok.append(rate)
        except Exception:
            continue
    return ok


def run_probe() -> int:
    import audio_lifecycle

    print("=" * 72)
    print("SHADOW audio-probe — device report")
    print("=" * 72)
    print(f"audio config: {json.dumps(audio_lifecycle.get_config())}")
    print(f"backend-held audio streams (this process): {audio_lifecycle.backend_open_streams()}"
          "  (0 by design — use_microphone=False; playback is browser-side)")
    try:
        import sounddevice as sd
    except Exception as exc:
        print(f"\nsounddevice unavailable here ({type(exc).__name__}: {exc}).")
        print("On the target machine run:  pip install sounddevice")
        print("Nothing else to report without PortAudio — exiting cleanly.")
        return 0

    try:
        hostapis = sd.query_hostapis()
        print("\nHost APIs:")
        for h in hostapis:
            print(f"  - {h.get('name', '?')} (devices: {h.get('devices', [])})")
    except Exception as exc:
        print(f"  (host API query failed: {exc})")

    default_in = default_out = None
    try:
        di = sd.default.device
        default_in = int(di[0]) if di and di[0] is not None else None
        default_out = int(di[1]) if di and len(di) > 1 and di[1] is not None else None
        print(f"\nDefaults: input={default_in}  output={default_out}")
    except Exception as exc:
        print(f"\nDefaults: (query failed: {exc})")

    try:
        devices = sd.query_devices()
        print(f"\nDevices ({len(devices)}):")
        for idx, d in enumerate(devices):
            try:
                api = str(sd.query_hostapis(d.get("hostapi", 0)).get("name", "?"))
            except Exception:
                api = "?"
            flags = []
            if idx == default_in:
                flags.append("DEFAULT-IN")
            if idx == default_out:
                flags.append("DEFAULT-OUT")
            max_in = int(d.get("max_input_channels", 0) or 0)
            max_out = int(d.get("max_output_channels", 0) or 0)
            print(f"  [{idx:>2}] {str(d.get('name', ''))[:60]!r:<62} {api:<10} "
                  f"in={max_in:<2} out={max_out:<2} sr={int(d.get('default_samplerate', 0) or 0)}"
                  + (f"  {' '.join(flags)}" if flags else ""))
            # Supported rates: inputs only, bounded, no stream opened.
            if max_in > 0:
                rates = _probe_supported_rates(idx, True)
                if rates:
                    print(f"        accepts input rates: {rates}")
    except Exception as exc:
        print(f"  (device query failed: {exc})")

    print("\nNotes:")
    print("- 'WASAPI' next to a headset usually means the shared-mode driver;")
    print("  an HFP (hands-free) headset typically exposes a 16 kHz (or 8 kHz)")
    print("  input — that is the profile switch the AUDIO trace lines observe.")
    print("- Run Shadow, do one mic take, stop it, then run this probe again:")
    print("  if a headset is held in hands-free at idle, the profile never")
    print("  returned to A2DP and the AUDIO trace will show which open/close")
    print("  did not pair.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] not in ("audio-probe", "probe"):
        print(f"Unknown command {args[0]!r}. Usage: python -m audio_probe audio-probe")
        return 2
    return run_probe()


if __name__ == "__main__":
    raise SystemExit(main())
