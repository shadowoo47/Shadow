"""RealtimeSTT: streaming microphone transcription with faster-whisper.

Wraps RealtimeSTT's AudioToTextRecorder, which combines Silero/WebRTC voice
activity detection with a faster-whisper model (base.en, int8, CPU only).
The recorder is constructed lazily on first start, and the blocking
record-then-transcribe loop runs on a worker thread; partial hypotheses and
completed sentences are bridged onto the shared ``on_event(kind, text)``
callback.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import threading
from pathlib import Path
from typing import Any, Callable

from tts_config import CONFIG_PATH

logger = logging.getLogger(__name__)

# Transcription model: English-only faster-whisper base.en, int8 for CPU.
DEFAULT_MODEL = "base.en"
COMPUTE_TYPE = "int8"
DEVICE = "cpu"

# How long stop() waits for the worker thread to notice the interruption.
WORKER_JOIN_TIMEOUT = 10.0


class RealtimeSTTProvider:
    """Streaming mic STT: one recorder, one worker thread, one event bridge.

    Events arrive as ``on_event(kind, text)`` where ``kind`` is ``"partial"``
    for a streaming hypothesis, ``"final"`` for a completed sentence, and
    ``"recording_start"`` / ``"recording_stop"`` (empty text) for the voice
    activity boundaries. Callbacks fire from worker threads.
    """

    provider_id: str = "realtimestt"
    label: str = "RealtimeSTT"
    command: str = "/realtimestt"

    def __init__(self) -> None:
        # Keep construction cheap: no model load, no microphone, no config I/O.
        self._recorder: Any = None
        self._worker: threading.Thread | None = None
        self._on_event: Callable[[str, str], None] | None = None
        self._stop_event = threading.Event()
        self._state_lock = threading.Lock()

    # -- readiness ---------------------------------------------------------
    def missing_requirement(self) -> str | None:
        """None when the recorder can start; otherwise a short reason."""

        if importlib.util.find_spec("RealtimeSTT") is None:
            return 'RealtimeSTT is not installed. Run: pip install "RealtimeSTT[faster-whisper]>=1.1.2"'
        return None

    @property
    def is_ready(self) -> bool:
        return self.missing_requirement() is None

    # -- configuration ------------------------------------------------------
    @staticmethod
    def _stored_settings() -> dict[str, Any]:
        """``providers.realtimestt`` from ``tts_config.json``; {} if absent."""

        try:
            raw = json.loads(Path(CONFIG_PATH).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        providers = raw.get("providers") if isinstance(raw, dict) else None
        if not isinstance(providers, dict):
            return {}
        settings = providers.get("realtimestt")
        return settings if isinstance(settings, dict) else {}

    # -- lifecycle -----------------------------------------------------------
    def prepare(self) -> None:
        """Construct the recorder (models and microphone). Idempotent."""

        if self._recorder is not None:
            return
        missing = self.missing_requirement()
        if missing is not None:
            raise RuntimeError(missing)

        # Imported here, not at module level: RealtimeSTT pulls in torch and
        # faster-whisper, and this module must stay importable without them.
        from RealtimeSTT import AudioToTextRecorder

        settings = self._stored_settings()
        model = str(settings.get("model") or DEFAULT_MODEL)
        language = str(settings.get("language") or "")
        device_index = settings.get("input_device_index")

        # Keep Silero VAD's torch.hub cache inside the project (never
        # ~/.cache), and when our downloader already placed the weights in
        # Models/wishper/<model>, load faster-whisper from that directory so
        # no HuggingFace cache layout is ever written.
        try:
            import model_paths

            model_paths.relocate_silero_hub_to_project()
            local_dir = model_paths.local_whisper_dir(model)
        except Exception:
            local_dir = None

        # AudioToTextRecorder annotates input_device_index as int even though
        # it accepts None (use the default device), so the whole call goes
        # through an Any kwargs dict.
        constructor_kwargs: dict[str, Any] = {
            "model": str(local_dir) if local_dir else model,
            "language": language,
            "compute_type": COMPUTE_TYPE,
            "device": DEVICE,
            "input_device_index": device_index if isinstance(device_index, int) else None,
            "use_microphone": True,
            "spinner": False,
            # Stream partials from the same base.en model rather than loading
            # a second realtime model alongside it.
            "enable_realtime_transcription": True,
            "use_main_model_for_realtime": True,
            "on_recording_start": self._on_recording_start,
            "on_recording_stop": self._on_recording_stop,
            "on_realtime_transcription_update": self._on_realtime_update,
        }
        self._recorder = AudioToTextRecorder(**constructor_kwargs)

    def start(self, on_event: Callable[[str, str], None]) -> None:
        """Start listening; events arrive as ``on_event(kind, text)``."""

        with self._state_lock:
            if self._worker is not None and self._worker.is_alive():
                # Already listening: just refresh the event bridge.
                self._on_event = on_event
                return
            try:
                self.prepare()
            except Exception:
                logger.exception(
                    "RealtimeSTT could not be initialised; microphone capture not started."
                )
                return
            self._on_event = on_event
            self._stop_event.clear()
            self._worker = threading.Thread(
                target=self._run, name="realtimestt-worker", daemon=True
            )
            self._worker.start()

    def stop(self) -> None:
        """Stop listening and release the microphone. Idempotent."""

        with self._state_lock:
            worker = self._worker
            recorder = self._recorder
            if worker is None and recorder is None:
                return
            self._stop_event.set()
            if recorder is not None:
                # abort() unblocks a pending text() call, shutdown() releases
                # the audio stream and the model workers.
                try:
                    recorder.abort()
                except Exception:
                    logger.exception("RealtimeSTT abort failed during shutdown.")
                try:
                    recorder.shutdown()
                except Exception:
                    logger.exception("RealtimeSTT shutdown failed.")
            if worker is not None:
                worker.join(WORKER_JOIN_TIMEOUT)
            # A shut-down recorder cannot be restarted; a future start()
            # rebuilds it through prepare().
            self._recorder = None
            self._worker = None
            self._on_event = None

    # -- worker loop ----------------------------------------------------------
    def _run(self) -> None:
        """Block on one utterance at a time until stop() intervenes."""

        recorder = self._recorder
        if recorder is None:
            return
        while not self._stop_event.is_set():
            try:
                # Blocks until an utterance completes or stop() interrupts it;
                # the finished text arrives on the callback thread.
                recorder.text(self._handle_final)
            except Exception:
                logger.exception("RealtimeSTT recording loop failed.")
                break

    # -- event bridge -------------------------------------------------------
    # These fire from RealtimeSTT-internal threads; nothing may escape them.

    def _handle_final(self, text: object) -> None:
        if self._stop_event.is_set():
            return
        final = str(text or "").strip()
        if final:
            self._emit("final", final)

    def _on_realtime_update(self, new_text: object) -> None:
        partial = str(new_text or "").strip()
        if partial:
            self._emit("partial", partial)

    def _on_recording_start(self) -> None:
        self._emit("recording_start", "")

    def _on_recording_stop(self) -> None:
        self._emit("recording_stop", "")

    def _emit(self, kind: str, text: str) -> None:
        callback = self._on_event
        if callback is None:
            return
        try:
            callback(kind, text)
        except Exception:
            logger.exception("on_event callback failed for kind=%s.", kind)