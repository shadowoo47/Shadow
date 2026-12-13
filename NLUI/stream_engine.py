"""Realtime Audio Stream Engine for STT (Voice Activity Detection + Whisper).

Primary path: the **RealtimeSTT** package (KoljaB/RealtimeSTT, PyPI
``realtimestt``) — ``AudioToTextRecorder(use_microphone=False)`` driven by
WebRTC VAD with a faster-whisper backend, fed with browser-captured PCM
frames over the WebSocket. Partial transcripts arrive through the recorder's
realtime-transcription callbacks; finals come back from its ``text()`` loop.

Fallback path: a hand-rolled WebRTC/energy VAD + faster-whisper pipeline
(used when the RealtimeSTT package is missing or its API doesn't match the
installed version). Either way the model comes from the project-owned
``Shadow/Models/wishper`` folder.
"""

from __future__ import annotations

import asyncio
import inspect
import io
import json
import zipfile
import shutil
import logging
import collections
import os
import re
import threading
import time
import wave
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Coroutine

import numpy as np

try:
    import webrtcvad
except ImportError:
    webrtcvad = None

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None

try:
    from RealtimeSTT import AudioToTextRecorder
except Exception:  # pragma: no cover - package optional at import time
    AudioToTextRecorder = None

import model_paths

logger = logging.getLogger(__name__)

try:
    import audio_lifecycle
except Exception:  # pragma: no cover - instrumentation must never break STT
    audio_lifecycle = None  # type: ignore[assignment]


def _ensure_torch_silero() -> None:
    """Make RealtimeSTT 0.3.x start WITHOUT an interactive prompt.

    RealtimeSTT's AudioToTextRecorder loads the Silero VAD model via
    ``torch.hub.load("snakers4/silero-vad", "silero_vad")``. On a fresh
    machine torch.hub asks — interactively — "Do you trust this repository
    and wish to add it to the trusted list of repositories (y/N)?". The
    backend has no stdin, so ``input()`` hits EOF and RealtimeSTT dies with
    ``EOFError: EOF when reading a line`` before it ever hears audio (this
    is exactly what happened on the user's Windows box).

    Two things make startup non-interactive and fast:
      1. Pre-trust the silero repo by patching ``torch.hub.load`` to pass
         ``trust_repo=True`` for it.
      2. Seed the ONNX checkpoint into torch's hub cache from the project's
         own ``Models/serilo vad/silero_vad.onnx`` (byte-identical file), so
         no download happens at all.
    """
    try:
        import torch  # noqa: F401
    except Exception:
        return  # torch not installed — RealtimeSTT 0.3.x won't run anyway

    # 0) keep ALL silero hub caches inside the project (Models/serilo vad/
    #    torch-hub) and adopt any checkout already sitting in the default
    #    user-home hub cache — the VAD must never live in ~/.cache again.
    try:
        model_paths.relocate_silero_hub_to_project()
    except Exception:
        logger.debug("silero hub relocation skipped", exc_info=True)

    # 0.5) heal any corrupt hub zips left by interrupted downloads
    try:
        import torch.hub as _hub_purge
        _hub_tmp = Path(_hub_purge.get_dir())
        for _zp in _hub_tmp.glob("*.zip"):
            _ok = False
            try:
                _ok = zipfile.is_zipfile(_zp)
            except Exception:
                _ok = False
            if not _ok:
                logger.warning("Purging corrupt torch-hub zip: %s", _zp)
                try:
                    _zp.unlink()
                except Exception:
                    pass
                _ex = _hub_tmp / _zp.stem
                if _ex.is_dir():
                    shutil.rmtree(_ex, ignore_errors=True)
    except Exception:
        logger.debug("hub zip validation skipped", exc_info=True)

    # 1) seed the checkpoint from the project's VAD copy
    try:
        import torch.hub as _hub
        from pathlib import Path as _P

        src = model_paths.PROJECT_ROOT / "Models" / "serilo vad" / "silero_vad.onnx"
        if src.is_file():
            ckpt_dir = _P(_hub.CHECKPOINT_DIR)
            ckpt_dir.mkdir(parents=True, exist_ok=True)
            dst = ckpt_dir / "silero_vad.onnx"
            if not dst.is_file():
                dst.write_bytes(src.read_bytes())
                logger.info("Seeded torch hub silero_vad.onnx from %s", src)
    except Exception:
        logger.debug("Could not seed torch hub silero checkpoint", exc_info=True)

    # 2) pre-trust the repo (skip the interactive y/N prompt)
    torch_hub = getattr(torch, "hub", None)
    orig_load = getattr(torch_hub, "load", None)
    if orig_load is None or getattr(orig_load, "_shadow_trust_patched", False):
        return

    def _purge_corrupt_hub_caches() -> None:
        """Delete corrupt torch-hub artifacts (interrupted downloads leave
        truncated zips that poison every later start — measured on the real
        machine: BadZipFile in the silero repo zip)."""
        try:
            hub_dir = _P(torch.hub.get_dir())
        except Exception:
            return
        for zip_path in hub_dir.glob("*.zip"):
            ok = False
            try:
                ok = zipfile.is_zipfile(zip_path)
            except Exception:
                ok = False
            if ok:
                continue
            stem = zip_path.stem
            logger.warning("Purging corrupt torch-hub zip: %s", zip_path)
            for victim in (zip_path, hub_dir / stem, hub_dir / (stem + " _extracted")):
                try:
                    if victim.is_dir():
                        shutil.rmtree(victim, ignore_errors=True)
                    elif victim.exists():
                        victim.unlink()
                except Exception:
                    pass

    def _load(repo_or_dir: Any, model: Any, *args: Any, **kwargs: Any):
        if "silero" in str(repo_or_dir).lower():
            kwargs.setdefault("trust_repo", True)
        try:
            return orig_load(repo_or_dir, model, *args, **kwargs)
        except zipfile.BadZipFile:
            # The cached repo zip is truncated (download died mid-stream).
            # Purge and retry ONCE — heals automatically with internet.
            logger.warning("Corrupt torch-hub cache for %r — purging and retrying.", repo_or_dir)
            _purge_corrupt_hub_caches()
            try:
                return orig_load(repo_or_dir, model, *args, **kwargs)
            except zipfile.BadZipFile:
                # Offline with no valid cache: fail FAST with a clear cause
                # instead of hanging the session.
                raise RuntimeError(
                    "Silero VAD hub cache was corrupt and could not be "
                    "re-downloaded (offline?). STT will use the built-in VAD "
                    "engine until the network returns, then auto-heal on restart."
                ) from None

    _load._shadow_trust_patched = True  # type: ignore[attr-defined]
    torch_hub.load = _load  # type: ignore[assignment]
    logger.info("Patched torch.hub.load to pre-trust the silero-vad repo")


# Applied at import time so it is in effect before the first mic session.
try:
    _ensure_torch_silero()
except Exception:
    logger.debug("torch silero pre-trust setup skipped", exc_info=True)

# Audio frame specifications
SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2  # 16-bit PCM
FRAME_DURATION_MS = 20  # 20ms per VAD frame
FRAME_SAMPLES = int(SAMPLE_RATE * (FRAME_DURATION_MS / 1000.0))  # 320 samples
FRAME_BYTES = FRAME_SAMPLES * SAMPLE_WIDTH * CHANNELS  # 640 bytes

# Turn detection thresholds (fallback pipeline)
# Endpointing (prompt pack, prompt 4): no single flat silence timeout, which
# charges the worst case on every turn. At PROBE seconds of silence the words
# so far are transcribed in the background and THEY choose the wait: a line
# that sounds finished ends at HOLD, one ending in "and", "but", "so",
# "because", "which", "to" is mid-thought and gets MIDTHOUGHT, and "stop" /
# "hang up" ends at once. Until the probe answers, MIDTHOUGHT is the ceiling.


def _env_secs(name: str, default: float, floor: float = 0.2) -> float:
    try:
        return max(floor, float(os.environ.get(name, "") or default))
    except ValueError:
        return default


ENDPOINT_PROBE_SECONDS = _env_secs("SHADOW_STT_PROBE_S", 0.45)
ENDPOINT_HOLD_SECONDS = _env_secs("SHADOW_STT_HOLD_S", 1.1)
ENDPOINT_MIDTHOUGHT_SECONDS = _env_secs("SHADOW_STT_MIDTHOUGHT_S", 2.0)
# Kept for callers that read it: the shortest silence that can end a take.
SILENCE_TIMEOUT_SECONDS = ENDPOINT_PROBE_SECONDS
# Audio kept from before the onset gate fired, or every take loses its
# first consonant.
PRE_ROLL_SECONDS = _env_secs("SHADOW_STT_PREROLL_S", 0.35, floor=0.0)
_MIDTHOUGHT_WORDS = frozenset(
    "and but so because which to or that if then with of the a an like".split())
_END_NOW = re.compile(r"^\W*(?:ok(?:ay)?\W+)?(?:stop|hang up|that's all|never mind)\W*$", re.I)


def endpoint_silence_for(text: str) -> float:
    """Silence the words so far have earned before the take may end."""
    t = (text or "").strip()
    if not t:
        return ENDPOINT_MIDTHOUGHT_SECONDS
    if _END_NOW.match(t):
        return ENDPOINT_PROBE_SECONDS
    if t.endswith((",", "-", "...")):
        return ENDPOINT_MIDTHOUGHT_SECONDS
    words = re.findall(r"[a-z']+", t.lower())
    if words and words[-1] in _MIDTHOUGHT_WORDS:
        return ENDPOINT_MIDTHOUGHT_SECONDS
    return ENDPOINT_HOLD_SECONDS


# Skip the whole-clip re-transcription when the newest partial already
# covers every voiced frame. SHADOW_STT_REUSE_PARTIAL=0 restores the old pass.
REUSE_PARTIAL_FINAL = os.environ.get("SHADOW_STT_REUSE_PARTIAL", "1") != "0"
MIN_SPEECH_DURATION = 0.3       # Ignore noises shorter than 300ms
MAX_UTTERANCE_SECONDS = 25.0    # Force-finalize runaway utterances (noise loops)
SPEECH_ENTRY_FRAMES = 4         # Consecutive speech frames before "you started talking"
SPEECH_RATIO_MIN = 0.45         # Utterances with <45% speech frames are background
SPEECH_RMS_FLOOR = 100.0        # int16 RMS floor: below this is room tone, not voice
SPEECH_PEAK_RMS_MIN = 250.0     # A take without ANY peak above this is background hum
PARTIAL_INTERVAL_SECONDS = 0.35 # Frequency of partial updates while speaking


class FasterWhisperPipeline:
    """Manages cached Faster-Whisper models with CPU int8 quantization."""

    def __init__(self, model_name: str = "tiny.en") -> None:
        self.model_name = model_name
        self._model: Any = None
        self._lock = threading.Lock()
        self._loading = False
        self._load_error: str | None = None

    @property
    def is_ready(self) -> bool:
        return self._model is not None

    @property
    def error(self) -> str | None:
        return self._load_error

    def load_model(self, allow_download: bool = False) -> bool:
        if self._model is not None:
            return True
        if WhisperModel is None:
            self._load_error = "faster-whisper is not installed."
            return False

        dest = model_paths.STT_WHISPER_DIR / self.model_name
        has_model = (
            dest.is_dir()
            and (
                (dest / "model.bin").exists()
                or any(dest.glob("**/model.bin"))
                or any((dest / "snapshots").glob("**/model.bin") if (dest / "snapshots").is_dir() else [])
            )
        )
        if not has_model and not allow_download:
            self._load_error = f"Whisper model '{self.model_name}' is not downloaded. Confirm download in Settings to install."
            return False

        with self._lock:
            if self._model is not None:
                return True
            self._loading = True
            try:
                dest.mkdir(parents=True, exist_ok=True)
                local_dir = None
                snapshots = list((dest / "snapshots").glob("*")) if (dest / "snapshots").is_dir() else []
                if snapshots and (snapshots[0] / "model.bin").exists():
                    local_dir = str(snapshots[0])
                elif (dest / "model.bin").exists():
                    local_dir = str(dest)

                load_target = local_dir if local_dir else self.model_name
                self._model = WhisperModel(
                    load_target,
                    device="cpu",
                    compute_type="int8",
                    download_root=str(dest) if not local_dir else None,
                    local_files_only=not allow_download,
                )
                self._load_error = None
                logger.info(f"Loaded faster-whisper model '{self.model_name}' (int8/cpu).")
                return True
            except Exception as exc:
                self._load_error = str(exc)
                logger.warning(f"Could not load whisper model '{self.model_name}': {exc}")
                return False
            finally:
                self._loading = False

    def transcribe_pcm(self, pcm_bytes: bytes) -> str:
        """Transcribe raw 16kHz 16-bit mono PCM bytes."""
        if not self.is_ready:
            if not self.load_model():
                raise RuntimeError(self._load_error or "STT model not ready.")

        if not pcm_bytes:
            return ""

        # Convert int16 PCM to float32 in [-1.0, 1.0]
        audio_np = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0

        with self._lock:
            segments, _ = self._model.transcribe(
                audio_np,
                beam_size=1,
                language="en",
                temperature=0.0,
                vad_filter=False,  # We handle VAD externally
            )
            text = " ".join(seg.text for seg in segments).strip()
            return text


# Pipeline registry (fallback path + preload).
#
# Historically a single global pipeline was hard-coded to ``tiny.en``, so any
# fallback to the built-in VAD engine failed with "Whisper model 'tiny.en' is
# not downloaded" even when base.en was installed. Pipelines are now created
# per resolved model (base.en first, tiny.en only as a last resort) and
# cached.
_pipelines: dict[str, FasterWhisperPipeline] = {}
_pipelines_lock = threading.Lock()


def get_transcription_pipeline() -> FasterWhisperPipeline:
    """Return the pipeline for the best installed faster-whisper model."""
    model = resolve_stream_model() or "base.en"
    with _pipelines_lock:
        pipe = _pipelines.get(model)
        if pipe is None:
            pipe = FasterWhisperPipeline(model_name=model)
            _pipelines[model] = pipe
        return pipe


# Backwards-compatible handle (resolves to the current best model).
_stt_pipeline = FasterWhisperPipeline(model_name="base.en")


def preload_stt_model_background() -> None:
    """Preload STT model in background worker only if already downloaded."""
    def _worker() -> None:
        get_transcription_pipeline().load_model(allow_download=False)

    thread = threading.Thread(target=_worker, name="stt-preload", daemon=True)
    thread.start()


def _model_installed(name: str) -> bool:
    dest = model_paths.STT_WHISPER_DIR / name
    if not dest.is_dir():
        return False
    return (
        (dest / "model.bin").exists()
        or any(dest.glob("**/model.bin"))
        or (any((dest / "snapshots").glob("**/model.bin")) if (dest / "snapshots").is_dir() else False)
    )


def resolve_stream_model() -> str | None:
    """Pick the faster-whisper model for the live stream.

    Preference: the model configured for the realtimestt provider
    (default ``base.en``), then any installed base.en / tiny.en.
    Returns ``None`` when nothing is downloaded yet.
    """
    configured = "base.en"
    try:
        from tts_config import load_config

        cfg = load_config()
        configured = (
            str(cfg.get("stt", {}).get("providers", {}).get("realtimestt", {}).get("model") or "base.en").strip()
            or "base.en"
        )
    except Exception:
        pass
    seen: set[str] = set()
    for name in (configured, "base.en", "tiny.en"):
        if not name or name in seen:
            continue
        seen.add(name)
        if _model_installed(name):
            return name
    return None


class RealtimeSTTSession:
    """Mic session driven by RealtimeSTT's ``AudioToTextRecorder``.

    Browser PCM frames are pushed through ``feed_audio``; the recorder's
    internal WebRTC VAD detects utterances, realtime callbacks emit partials,
    and a worker loop collects the final transcript from ``text()``.
    """

    def __init__(self, on_event: Callable[[dict[str, Any]], None]) -> None:
        self.on_event = on_event
        self._recorder: Any = None
        self._active = False
        self.error: str | None = None
        self._last_stop_ts = 0.0  # when the current take's speech ENDED

    def _on_live_text(self, text: str) -> None:
        """Emit the partial and let its words choose the end-of-turn wait."""
        rec = getattr(self, "_recorder", None)
        if rec is not None:
            try:
                rec.post_speech_silence_duration = endpoint_silence_for(text)
            except Exception:
                pass
        self._emit({"type": "partial", "text": text})

    def _on_recording_stop(self) -> None:
        self._last_stop_ts = time.time()
        if audio_lifecycle is not None:
            audio_lifecycle.trace("stop", direction="in", device="browser",
                                  sr=SAMPLE_RATE, ch=CHANNELS,
                                  note="take ended (VAD or mic stop)")
        self._emit({"type": "recording_stop", "text": ""})

    def start(self) -> bool:
        model = resolve_stream_model()
        if model is None:
            self.error = (
                "No faster-whisper model downloaded yet — install base.en from PowerUp → STT first."
            )
            return False

        # If our downloader already placed the weights in Models/wishper/<m>,
        # hand faster-whisper the DIRECTORY itself: nothing is fetched and no
        # HuggingFace cache layout is written anywhere.
        local_dir = model_paths.local_whisper_dir(model)
        params = dict(
            use_microphone=False,
            sample_rate=SAMPLE_RATE,
            model=str(local_dir) if local_dir else model,
            transcription_engine="faster_whisper",
            device="cpu",
            compute_type="int8",
            language="en",
            **({} if local_dir else {"download_root": str(model_paths.STT_WHISPER_DIR)}),
            spinner=False,
            level=logging.WARNING,
            no_log_file=True,
            start_callback_in_new_thread=True,
            # VAD strictness: background sound (fans, street, a YouTube tab
            # in another window) must NOT open a take. silero_sensitivity is
            # "0=least, 1=most sensitive" (threshold = 1 - value); webrtc
            # mode 2 ignores mild noise that mode 3 flags.
            silero_sensitivity=0.5,
            webrtc_sensitivity=2,
            # Starts at the "sounds finished" hold; each live partial then
            # re-picks the wait from the words (_on_live_text, prompt 4).
            post_speech_silence_duration=ENDPOINT_HOLD_SECONDS,
            min_length_of_recording=0.5,
            pre_recording_buffer_duration=1.0,
            # Live partials with the same model (no second download)
            enable_realtime_transcription=True,
            use_main_model_for_realtime=True,
            realtime_processing_pause=0.25,
            on_recording_start=lambda: (
                audio_lifecycle is not None
                and audio_lifecycle.trace("start", direction="in", device="browser",
                                          sr=SAMPLE_RATE, ch=CHANNELS,
                                          note="take opened (speech onset)"),
                self._emit({"type": "recording_start", "text": ""}),
            )[-1],
            on_recording_stop=self._on_recording_stop,
            on_realtime_transcription_update=self._on_live_text,
            on_realtime_transcription_stabilized=self._on_live_text,
        )
        try:
            # Version-tolerant construction: 0.3.104 (Python 3.10) and 1.x
            # expose almost the same constructor, but not every keyword in
            # every release (e.g. 0.3.x has no ``transcription_engine``).
            # Drop keywords the installed version does not accept.
            accepted = set(inspect.signature(AudioToTextRecorder.__init__).parameters)
            if accepted:
                params = {k: v for k, v in params.items() if k in accepted}

            # Watchdog: 0.3.x blocks inside __init__ on the model worker's
            # ready-event with NO timeout. If the worker child process dies
            # (e.g. it re-imported a broken __main__ on Windows), the
            # constructor would hang the mic session forever. Cap startup at
            # 90s and fall back to the built-in VAD engine instead.
            from concurrent.futures import ThreadPoolExecutor, TimeoutError as _FutTimeout

            pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rtstt-start")
            future = pool.submit(lambda: AudioToTextRecorder(**params))
            try:
                recorder = future.result(timeout=90.0)
            except _FutTimeout:
                self.error = (
                    "RealtimeSTT's model worker did not become ready within 90 seconds — "
                    "using the built-in VAD engine instead. Restart the app with "
                    "'npm run dev' (the guarded launcher keeps the model worker alive)."
                )
                return False
            # Deliberately no pool.shutdown(wait=True): on timeout the worker
            # thread may still be blocked; it is a daemon thread and holds no
            # audio, so we leave it rather than hang the session.
        except TypeError as exc:
            self.error = (
                f"RealtimeSTT API mismatch ({exc}) — run 'pip install -r requirements.txt' "
                "to refresh the package; falling back to the built-in VAD engine."
            )
            return False
        except Exception as exc:
            self.error = f"RealtimeSTT failed to start: {exc}"
            exc_str = str(exc)
            if "EOF" in exc_str or "trust" in exc_str.lower():
                self.error += (
                    " (the Silero VAD model could not load non-interactively — "
                    "the built-in VAD engine is being used instead)"
                )
            return False

        self._recorder = recorder
        self._active = True
        # ---- F3 (round 4): never dispatch an EMPTY take to the transcriber.
        # RealtimeSTT 0.3.104's wait_audio() can leave ``self.audio`` as an
        # empty array when a VAD-flap take is shorter than the backdate-stop
        # trim (wheel audio_recorder.py:1476), and its realtime path can
        # dispatch an empty buffer (audio_recorder.py:1515/2189/2371); the
        # worker then logs "Received None audio for transcription"
        # (audio_recorder.py:190-191 — seen once in the owner's round-4
        # console log). We cannot patch inside the worker process, but ALL
        # dispatches go through ``parent_transcription_pipe.send`` — a thin
        # guard there drops empty/None audio BEFORE the transcriber is ever
        # called. Version-tolerant: without the attribute there is no guard.
        try:
            _pipe = getattr(recorder, "parent_transcription_pipe", None)
            if _pipe is not None and not getattr(_pipe, "_shadow_empty_guard", False):
                _orig_send = _pipe.send

                def _guarded_send(data, _orig=_orig_send):
                    try:
                        audio = data[0] if isinstance(data, tuple) and data else data
                        if audio is None:
                            return  # empty take — never bill the transcriber
                        size = getattr(audio, "size", None)
                        if size is None and hasattr(audio, "__len__"):
                            size = len(audio)
                        if size is not None and size == 0:
                            return  # zero-length buffer after VAD — skip
                    except Exception:
                        pass
                    return _orig(data)

                _guarded_send._shadow_empty_guard = True  # type: ignore[attr-defined]
                _pipe.send = _guarded_send
                logger.info("RealtimeSTT empty-take dispatch guard installed.")
        except Exception:
            logger.debug("empty-take guard not installed", exc_info=True)
        if audio_lifecycle is not None:
            audio_lifecycle.trace(
                "open", direction="in", device="stt-engine",
                sr=SAMPLE_RATE, ch=CHANNELS,
                note=f"shared STT engine ready (model={model}, use_microphone=False)",
            )
        threading.Thread(target=self._text_loop, name="stt-text-loop", daemon=True).start()
        logger.info("RealtimeSTT session started (model=%s, webrtc VAD).", model)
        return True

    def _text_loop(self) -> None:
        while self._active:
            try:
                text = self._recorder.text()
            except Exception:
                if not self._active:
                    break
                continue
            if not self._active:
                break
            text = str(text or "").strip()
            if text:
                self._emit({"type": "final", "text": text, "ended_at": self._last_stop_ts or time.time()})

    def feed(self, chunk: bytes) -> None:
        recorder = self._recorder
        if not self._active or recorder is None or not chunk:
            return
        try:
            recorder.feed_audio(chunk, original_sample_rate=SAMPLE_RATE)
        except Exception as exc:
            logger.warning("RealtimeSTT feed_audio error: %s", exc)
            self._emit({"type": "error", "message": f"RealtimeSTT feed error: {exc}"})

    def stop(self) -> None:
        """Stop listening; flush any in-progress utterance."""
        self._active = False
        recorder = self._recorder
        self._recorder = None
        if recorder is not None:
            try:
                recorder.shutdown()
            except Exception:
                pass

    def cancel(self) -> None:
        """Cancel immediately without emitting final text."""
        self.stop()

    def _emit(self, event: dict[str, Any]) -> None:
        try:
            self.on_event(event)
        except Exception as exc:
            logger.debug("Event dispatch error: %s", exc)


class _LegacyVADSession:
    """Hand-rolled WebRTC/energy VAD + faster-whisper fallback session."""

    def __init__(self, on_event: Callable[[dict[str, Any]], None]) -> None:
        self.on_event = on_event
        # Mode 2 (not 3): the extra sensitivity makes webrtcvad flag quiet
        # background sound as speech, which kept the fallback engine
        # "listening" to the user's surroundings and never finalizing.
        self.vad = webrtcvad.Vad(2) if webrtcvad else None

        self._active = True
        self._lock = threading.Lock()
        self._raw_buffer = bytearray()
        self._speech_buffer = bytearray()

        self._in_speech = False
        self._last_speech_time = 0.0
        self._last_partial_time = 0.0
        self._speech_start_time = 0.0
        # Speech-onset gating: a few consecutive speech frames are required
        # before we treat a burst as the start of an utterance, so single
        # noise frames (door creak, keyboard, AC) don't open a take.
        self._consec_speech = 0
        self._speech_frames = 0
        self._total_frames = 0
        self._peak_rms = 0.0
        self._take_gen = 0  # bumps on every take open/close; stale partials die
        self._bytes_at_last_speech = 0
        # (take_gen, pcm bytes covered, text) of the newest partial: when it
        # already covers every voiced frame, the final reuses it instead of
        # re-transcribing the whole clip.
        self._last_partial: tuple[int, int, str] | None = None
        self._probed_bytes = -1  # voiced bytes the last endpoint probe covered
        self._pre_roll: collections.deque[bytes] = collections.deque(
            maxlen=max(SPEECH_ENTRY_FRAMES, int(PRE_ROLL_SECONDS * 1000 / FRAME_DURATION_MS)))

    def feed(self, chunk: bytes) -> None:
        """Feed arbitrary sized 16-bit 16kHz mono PCM chunk."""
        if not self._active or not chunk:
            return

        with self._lock:
            self._raw_buffer.extend(chunk)

            # Process in exact 20ms frames (640 bytes)
            while len(self._raw_buffer) >= FRAME_BYTES:
                frame = bytes(self._raw_buffer[:FRAME_BYTES])
                del self._raw_buffer[:FRAME_BYTES]
                self._process_frame(frame)

            # Check if silence timeout triggered utterance completion
            if self._in_speech:
                now = time.time()
                silent = now - self._last_speech_time
                if silent >= ENDPOINT_PROBE_SECONDS and self._probed_bytes != self._bytes_at_last_speech:
                    self._probed_bytes = self._bytes_at_last_speech
                    self._dispatch_partial(
                        bytes(self._speech_buffer[:self._bytes_at_last_speech]), self._take_gen)
                if silent >= ENDPOINT_PROBE_SECONDS and silent >= self._required_silence():
                    self._finalize_utterance()
                elif (now - self._speech_start_time) >= MAX_UTTERANCE_SECONDS:
                    # Runaway utterance: the room never went quiet. Finalize
                    # what we have instead of buffering noise forever.
                    self._finalize_utterance()

    def _required_silence(self) -> float:
        lp = self._last_partial
        if lp and lp[0] == self._take_gen and lp[1] >= self._bytes_at_last_speech:
            return endpoint_silence_for(lp[2])
        return ENDPOINT_MIDTHOUGHT_SECONDS

    def _process_frame(self, frame: bytes) -> None:
        now = time.time()
        is_speech = False

        # Energy floor (int16 RMS): even when webrtcvad votes "speech", a
        # nearly-silent frame is background, not a voice.
        try:
            samples = np.frombuffer(frame, dtype=np.int16)
            rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
        except Exception:
            rms = 0.0

        if self.vad:
            try:
                is_speech = self.vad.is_speech(frame, SAMPLE_RATE) and rms >= SPEECH_RMS_FLOOR
            except Exception:
                is_speech = rms > 450.0
        else:
            # Fallback energy-based VAD
            is_speech = rms > 450.0

        if is_speech:
            self._consec_speech += 1
            if not self._in_speech:
                # Only start a take after sustained speech.
                if self._consec_speech < SPEECH_ENTRY_FRAMES:
                    self._pre_roll.append(frame)
                    return
                self._in_speech = True
                self._speech_start_time = now
                self._last_partial_time = now
                self._speech_buffer.clear()
                for prev in self._pre_roll:
                    self._speech_buffer.extend(prev)
                self._pre_roll.clear()
                self._probed_bytes = -1
                self._speech_frames = 0
                self._total_frames = 0
                self._peak_rms = 0.0
                self._take_gen += 1
                self._emit({"type": "recording_start", "text": ""})

            self._speech_buffer.extend(frame)
            self._speech_frames += 1
            self._total_frames += 1
            self._peak_rms = max(self._peak_rms, rms)
            self._last_speech_time = now
            self._bytes_at_last_speech = len(self._speech_buffer)

            # Periodically emit partial transcript
            if (now - self._last_partial_time) >= PARTIAL_INTERVAL_SECONDS:
                duration = now - self._speech_start_time
                if duration >= MIN_SPEECH_DURATION:
                    self._last_partial_time = now
                    self._dispatch_partial(bytes(self._speech_buffer), self._take_gen)
        else:
            self._consec_speech = 0
            if self._in_speech:
                # Keep up to 200ms trailing padding
                self._speech_buffer.extend(frame)
            else:
                self._pre_roll.append(frame)

    def _dispatch_partial(self, pcm_data: bytes, take_gen: int) -> None:
        def _run() -> None:
            try:
                text = get_transcription_pipeline().transcribe_pcm(pcm_data)
                # Whisper can take seconds; if the take already closed (or a
                # NEW take opened), this partial belongs to the past — drop
                # it so it can never re-populate the composer after a send.
                if text and take_gen == self._take_gen and self._in_speech:
                    self._last_partial = (take_gen, len(pcm_data), text)
                    self._emit({"type": "partial", "text": text, "take_gen": take_gen})
            except Exception as exc:
                logger.debug("Partial transcription error: %s", exc)

        threading.Thread(target=_run, daemon=True).start()

    def _finalize_utterance(self) -> None:
        self._in_speech = False
        self._consec_speech = 0
        final_pcm = bytes(self._speech_buffer)
        self._speech_buffer.clear()
        speech_frames = self._speech_frames
        total_frames = max(self._total_frames, 1)
        peak_rms = self._peak_rms
        self._speech_frames = 0
        self._total_frames = 0
        self._peak_rms = 0.0
        ended_at = time.time()
        self._emit({"type": "recording_stop", "text": ""})

        if len(final_pcm) < int(SAMPLE_RATE * MIN_SPEECH_DURATION * SAMPLE_WIDTH):
            return
        # Noise guard: an "utterance" that is mostly silence (low speech
        # ratio) is background sound — drop it instead of transcribing it.
        if (speech_frames / total_frames) < SPEECH_RATIO_MIN:
            logger.debug("Dropped low-speech-ratio utterance (%d/%d frames)", speech_frames, total_frames)
            return
        # Hum guard: a take whose loudest frame never rises above room tone
        # (steady fan/AC) is background, however long it lasted.
        if peak_rms < SPEECH_PEAK_RMS_MIN:
            logger.debug("Dropped low-peak-energy utterance (peak RMS %.0f)", peak_rms)
            return

        reuse = ""
        lp = self._last_partial
        if lp and lp[0] == self._take_gen and lp[1] >= self._bytes_at_last_speech and REUSE_PARTIAL_FINAL:
            reuse = lp[2]
        self._last_partial = None
        if reuse:
            self._emit({"type": "final", "text": reuse, "ended_at": ended_at, "reused_partial": True})
            return

        def _run_final() -> None:
            try:
                text = get_transcription_pipeline().transcribe_pcm(final_pcm)
                if text:
                    self._emit({"type": "final", "text": text, "ended_at": ended_at})
            except Exception as exc:
                logger.error("Final transcription error: %s", exc)
                self._emit({"type": "error", "message": f"Transcription error: {exc}"})

        threading.Thread(target=_run_final, daemon=True).start()

    def stop(self) -> None:
        """Stop listening and flush any remaining speech."""
        with self._lock:
            self._active = False
            if self._in_speech:
                self._finalize_utterance()
            self._raw_buffer.clear()
            self._speech_buffer.clear()

    def cancel(self) -> None:
        """Cancel immediately without emitting final text."""
        with self._lock:
            self._active = False
            self._in_speech = False
            self._raw_buffer.clear()
            self._speech_buffer.clear()

    def _emit(self, event: dict[str, Any]) -> None:
        try:
            self.on_event(event)
        except Exception as exc:
            logger.debug("Event dispatch error: %s", exc)


# -- shared persistent engine --------------------------------------------------
# ONE recorder per backend process. Every WebSocket mic session SUBSCRIBES to
# it instead of building/shutting down its own AudioToTextRecorder. The old
# per-connection churn logged "RealtimeSTT shutting down" on every disconnect,
# reloaded the whisper model on every reconnect (seconds of dead air while the
# first utterance was already being spoken), and let RealtimeSTT's audio queue
# overflow ("Current size: 222. Discarding old audio chunks") so nothing was
# transcribed after the first use. With a persistent engine the model loads
# exactly once per backend run and reconnects are instant.

_shared_lock = threading.Lock()
_shared_impl: Any = None
_shared_bootstrapping = False
_subscribers_lock = threading.Lock()
_subscribers: list[Callable[[dict[str, Any]], None]] = []


def _shared_emit(event: dict[str, Any]) -> None:
    with _subscribers_lock:
        targets = list(_subscribers)
    for callback in targets:
        try:
            callback(event)
        except Exception as exc:
            logger.debug("Shared STT subscriber error: %s", exc)


def _bootstrap_shared() -> None:
    """Build the shared engine once (the constructor can take ~90 s)."""

    global _shared_impl, _shared_bootstrapping
    with _shared_lock:
        if _shared_impl is not None or _shared_bootstrapping:
            return
        _shared_bootstrapping = True

    engine_note: str | None = None
    impl: Any = None
    if AudioToTextRecorder is not None:
        rt = RealtimeSTTSession(_shared_emit)
        if rt.start():
            impl = rt
        else:
            engine_note = rt.error
    else:
        engine_note = (
            "RealtimeSTT package not installed — using the built-in VAD engine. "
            "Run 'pip install -r requirements.txt'."
        )
    if impl is None:
        impl = _LegacyVADSession(_shared_emit)
        if engine_note:
            logger.warning("STT engine fallback: %s", engine_note)
            short = engine_note.split(" — ")[0].split(".")[0][:140]
            _shared_emit({"type": "info", "message": f"STT engine: {engine_note}"})
            # Surface the reason to the dashboard (toast) so a silent engine
            # downgrade is never invisible.
            _shared_emit({
                "type": "error",
                "message": (
                    f"RealtimeSTT unavailable ({short}). "
                    f"Using the built-in VAD engine — model: {resolve_stream_model() or 'none downloaded'}."
                ),
            })
    with _shared_lock:
        _shared_impl = impl
        _shared_bootstrapping = False
    logger.info("Shared STT engine ready (%s).", type(impl).__name__)


class AudioStreamSession:
    """Subscriber view over the shared persistent STT engine.

    Audio fed here is pushed into the process-wide recorder; recorder events
    fan out to every live session. Closing one WebSocket unsubscribes but
    never shuts the engine down, so reconnects are instant and the model is
    loaded exactly once per backend run. Audio arriving before the engine is
    ready is buffered and flushed once it starts, so no speech is lost.
    """

    _MAX_BUFFER_SECONDS = 30

    def __init__(self, on_event: Callable[[dict[str, Any]], None]) -> None:
        self.on_event = on_event
        self._active = True
        self._lock = threading.Lock()
        self._buffer = bytearray()
        self._max_buffer = self._MAX_BUFFER_SECONDS * SAMPLE_RATE * SAMPLE_WIDTH
        # Leftover-utterance guard: the shared recorder may still finalize the
        # PREVIOUS session's tail audio right after a new subscription (that
        # is the "cleared the box, pressed mic, old text reappeared" bug).
        # A final belongs to THIS session only if its speech ONSET
        # (recording_start) happened while this session was subscribed.
        self._awaiting_onset = True
        # Finals whose speech ENDED before this session subscribed are the
        # previous take replayed late (whisper latency) — the real-machine
        # respawn bug. Drop them even if a noise-flap opened the onset gate.
        self._session_started = time.time()

        def _forward(event: dict[str, Any]) -> None:
            if not self._active:
                return
            try:
                kind = event.get("type")
                if kind == "recording_start":
                    self._awaiting_onset = False
                elif kind in ("partial", "final") and self._awaiting_onset:
                    return  # replay of pre-session audio — drop
                if kind == "final":
                    ended = float(event.get("ended_at") or 0)
                    if ended and ended < self._session_started - 0.1:
                        return  # speech from BEFORE this session — never respawn it
                self.on_event(event)
            except Exception as exc:
                logger.debug("Event dispatch error: %s", exc)

        self._forward = _forward
        with _subscribers_lock:
            _subscribers.append(_forward)
        threading.Thread(target=self._ensure_engine, name="stt-session", daemon=True).start()

    def _ensure_engine(self) -> None:
        _bootstrap_shared()
        self._flush_buffer()

    def _flush_buffer(self) -> None:
        with self._lock:
            buffered = bytes(self._buffer)
            self._buffer.clear()
        if not buffered:
            return
        with _shared_lock:
            impl = _shared_impl
        if impl is not None:
            impl.feed(buffered)

    def feed_pcm_chunk(self, chunk: bytes) -> None:
        """Feed arbitrary sized 16-bit 16kHz mono PCM chunk."""
        if not self._active or not chunk:
            return
        with _shared_lock:
            impl = _shared_impl
        if impl is None:
            with self._lock:
                self._buffer.extend(chunk)
                overflow = len(self._buffer) - self._max_buffer
                if overflow > 0:
                    del self._buffer[:overflow]
            return
        impl.feed(chunk)

    def stop(self) -> None:
        """Unsubscribe this session; the shared engine keeps running."""
        self._unsubscribe()

    def cancel(self) -> None:
        """Unsubscribe immediately; the shared engine keeps running."""
        self._unsubscribe()

    def _unsubscribe(self) -> None:
        with self._lock:
            if not self._active:
                return
            self._active = False
        with _subscribers_lock:
            try:
                _subscribers.remove(self._forward)
            except ValueError:
                pass


# ---------------------------------------------------------------------------
# Live /ws/stt/stream sessions (round 5, §3.5).
# The browser owns the input device on the stream path; the legacy
# server-side mic (RealtimeSTTProvider use_microphone=True) must never run
# at the same time — two owners of one capture device is a classic way to
# wedge a Bluetooth headset into hands-free limbo. /api/stt/listen/start
# refuses with 409 while any browser mic session is live.
# ---------------------------------------------------------------------------
_ws_lock = threading.Lock()
_ws_live = 0


def note_ws_session_open() -> None:
    """A /ws/stt/stream connection was accepted."""
    global _ws_live
    with _ws_lock:
        _ws_live += 1


def note_ws_session_closed() -> None:
    """A /ws/stt/stream connection ended (disconnect, error or shutdown)."""
    global _ws_live
    with _ws_lock:
        _ws_live = max(0, _ws_live - 1)


def live_ws_sessions() -> int:
    """How many browser mic sessions are live right now."""
    with _ws_lock:
        return _ws_live


def get_stt_pipeline_status() -> dict[str, Any]:
    """Report STT model readiness and configuration."""
    model = resolve_stream_model() or "base.en"
    with _pipelines_lock:
        pipe = _pipelines.get(model)
    pipe = pipe or get_transcription_pipeline()
    return {
        "ready": pipe.is_ready,
        "loading": pipe._loading,
        "model": pipe.model_name,
        "error": pipe.error,
        "vad_available": webrtcvad is not None,
        "engine": "realtimestt" if AudioToTextRecorder is not None else "legacy-vad",
        "stream_model": resolve_stream_model(),
    }
