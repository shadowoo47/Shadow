"""Audio device lifecycle: instrumentation + config for the mic/headset path.

Why this exists (2026-10-05 round 4, owner report): after a take the mic
was not always fully cut; sometimes the headset disconnected, reconnected,
popped, or stayed cut until a manual reboot. None of that was visible in
ANY log — the three round-4 logs (api.log, PowerShell console, admin
export) contain zero audio open/close events. You cannot fix what you
cannot see, so this module puts ONE trace line on every audio-lifecycle
boundary, in a format that can be aligned with the admin log by timestamp.

The line format (also printed to the backend terminal, jarvis-style
``print(f"Decision : ...")`` — jarvis Main.py:100-102):

    AUDIO seq=<n> t=+<ms> ev=<open|close|enum|change|start|stop|ramp|error>
          dir=<in|out> dev="<friendly name>" api=<WASAPI|MME|...>
          sr=<hz> ch=<n> open_streams=<n> note="<...>"

Who owns audio today (verified against the code and the RealtimeSTT
0.3.104 wheel — see Experience.md §13.1):
  - INPUT  is captured by the BROWSER (getUserMedia, App.tsx
    ``acquireMicrophoneStream``), PCM frames travel over /ws/stt/stream,
    and the backend recorder runs with ``use_microphone=False``
    (RealtimeSTT 0.3.104 accepts the flag — wheel audio_recorder.py:266,
    the pyaudio stream is only opened when it is True, :765). The backend
    therefore holds NO input device on the stream path.
  - OUTPUT is played by the BROWSER (``new Audio(blobUrl)`` in
    useNexusVoice.ts). The backend only renders WAVs.
  - The one backend device holder that CAN exist is the legacy
    auditory-engine provider (``use_microphone=True``,
    realtimestt_provider.py) — only started by the legacy
    POST /api/stt/start route, which the dashboard does not call; it is
    traced here too, so it can never hold a device invisibly again.

Config (additive; config.json ``audio`` section, env overrides):
  audio.trace            bool  default true   — the AUDIO trace lines
  audio.keep_input_open  bool  default false  — reserved; the browser
                              already keeps the stream open while the mic
                              toggle is ON (owner-approved semantics)
  audio.device_settle_ms int   default 150    — settle window the probe
                              waits before re-enumerating devices
  audio.output_fade_ms   int   default 10     — browser output fade
  audio.prefer_hostapi   str   default ""     — preferred host API name
                              (e.g. "WASAPI"); empty = OS default (shared)
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("shadow.audio")

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.json"

DEFAULTS: dict[str, Any] = {
    "trace": True,
    "keep_input_open": False,
    "device_settle_ms": 150,
    "output_fade_ms": 10,
    "prefer_hostapi": "",
}

_lock = threading.Lock()
_seq = 0
_t0: float | None = None

# Backend-held audio streams. The stream engine deliberately holds none
# (use_microphone=False); this counter exists so an accidental future
# device open is VISIBLE in the trace instead of silent.
_open_streams = 0


def _load_config() -> dict[str, Any]:
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        section = data.get("audio")
        if isinstance(section, dict):
            for key in DEFAULTS:
                if key in section:
                    cfg[key] = section[key]
    except Exception:
        pass
    # env overrides (SHADOW_AUDIO_TRACE=0 silences the trace lines)
    if os.environ.get("SHADOW_AUDIO_TRACE", "").strip() in ("0", "false", "off"):
        cfg["trace"] = False
    for key, cast in (("device_settle_ms", int), ("output_fade_ms", int)):
        raw = os.environ.get(f"SHADOW_AUDIO_{key.upper()}", "").strip()
        if raw:
            try:
                cfg[key] = cast(raw)
            except ValueError:
                pass
    return cfg


def get_config() -> dict[str, Any]:
    """The effective audio config (served by GET /api/audio/config)."""
    return _load_config()


def enabled() -> bool:
    return bool(_load_config().get("trace"))


def _format(seq: int, rel_ms: int, ev: str, direction: str, device: str,
            api: str, sr: int, ch: int, open_streams: int, note: str) -> str:
    return (
        f"AUDIO seq={seq} t=+{rel_ms} ev={ev} dir={direction} "
        f'dev="{device}" api={api} sr={sr} ch={ch} '
        f'open_streams={open_streams} note="{note}"'
    )


def trace(ev: str, *, direction: str = "in", device: str = "", api: str = "",
          sr: int = 0, ch: int = 0, open_streams: int | None = None,
          note: str = "") -> str | None:
    """Emit one audio-lifecycle trace line (stdout + activity + admin).

    Never raises: instrumentation must not break the app. Returns the
    formatted line (or None when the trace is disabled).
    """
    global _seq, _t0
    if not enabled():
        return None
    try:
        with _lock:
            _seq += 1
            seq = _seq
            now = time.monotonic()
            if _t0 is None:
                _t0 = now
            rel_ms = int((now - _t0) * 1000)
        if open_streams is None:
            open_streams = backend_open_streams()
        line = _format(seq, rel_ms, ev, direction, device or "-",
                       api or "-", sr, ch, open_streams, (note or "")[:160])
        # Terminal, in the plain-print style of the human-written jarvis
        # reference (Main.py:100-102 prints one readable line per step).
        print(line, flush=True)
        # Trace sinks (kind="audio"), so the line lands in the admin log
        # next to the HTTP/chat rows it needs to be aligned with.
        try:
            import activity

            activity.record("audio", ev, status="info", dir=direction,
                            dev=(device or "")[:80], api=api or "",
                            sr=sr, ch=ch, open_streams=open_streams,
                            note=(note or "")[:160])
        except Exception:
            pass
        try:
            import admin_log

            admin_log.record("audio", ev, status="info", dir=direction,
                             dev=(device or "")[:80], api=api or "",
                             sr=sr, ch=ch, open_streams=open_streams,
                             note=(note or "")[:160])
        except Exception:
            pass
        return line
    except Exception:
        logger.debug("audio trace failed", exc_info=True)
        return None


def backend_open_streams() -> int:
    """Audio streams held open by THIS backend process (0 by design)."""
    with _lock:
        return _open_streams


def note_backend_stream_opened(note: str = "") -> None:
    """Record that the backend opened an audio stream (legacy paths only)."""
    global _open_streams
    with _lock:
        _open_streams += 1
    trace("open", direction="in", device="backend", note=note or "backend stream opened")


def note_backend_stream_closed(note: str = "") -> None:
    global _open_streams
    with _lock:
        _open_streams = max(0, _open_streams - 1)
    trace("close", direction="in", device="backend", note=note or "backend stream closed")


def snapshot_devices(settle_ms: int | None = None) -> dict[str, Any]:
    """Enumerate audio devices via sounddevice (best effort, never raises).

    ``settle_ms`` mirrors audio.device_settle_ms: after a Bluetooth profile
    switch the OS re-enumerates the device; probing immediately can race
    that. The settle default is applied by the caller.
    """
    if settle_ms and settle_ms > 0:
        time.sleep(min(settle_ms, 2000) / 1000.0)
    out: dict[str, Any] = {"ok": False, "devices": [], "hostapis": [],
                           "default_in": None, "default_out": None}
    try:
        import sounddevice as sd  # noqa: PLC0415

        devices = sd.query_devices()
        default_in = None
        default_out = None
        try:
            di = sd.default.device
            default_in = int(di[0]) if di and di[0] is not None else None
            default_out = int(di[1]) if di and len(di) > 1 and di[1] is not None else None
        except Exception:
            pass
        infos = []
        for idx, d in enumerate(devices):
            try:
                info = {
                    "index": idx,
                    "name": str(d.get("name", ""))[:90],
                    "hostapi": str(sd.query_hostapis(d.get("hostapi", 0)).get("name", "")),
                    "max_in": int(d.get("max_input_channels", 0) or 0),
                    "max_out": int(d.get("max_output_channels", 0) or 0),
                    "default_sr": int(d.get("default_samplerate", 0) or 0),
                    "is_default_in": idx == default_in,
                    "is_default_out": idx == default_out,
                }
                infos.append(info)
            except Exception:
                continue
        hostapis = []
        try:
            for h in sd.query_hostapis():
                hostapis.append(str(h.get("name", "")))
        except Exception:
            pass
        out.update(ok=True, devices=infos, hostapis=hostapis,
                   default_in=default_in, default_out=default_out)
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def trace_with_snapshot(ev: str, *, direction: str = "in", device: str = "",
                        note: str = "") -> None:
    """Trace + attach a device-enumeration snapshot (enum events).

    The snapshot is recorded in the activity trace fields (not printed) so
    a re-enumeration (Bluetooth profile switch) is captured next to the
    AUDIO line that triggered it.
    """
    cfg = _load_config()
    trace(ev, direction=direction, device=device, note=note)
    if not cfg.get("trace"):
        return
    snap = snapshot_devices(settle_ms=int(cfg.get("device_settle_ms", 150) or 0))
    if snap.get("ok"):
        try:
            import activity

            activity.record("audio", "enum", status="info", dir=direction,
                            devices=len(snap["devices"]),
                            default_in=snap.get("default_in"),
                            default_out=snap.get("default_out"))
        except Exception:
            pass
