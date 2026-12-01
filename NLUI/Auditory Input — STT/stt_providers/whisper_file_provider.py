"""Whisper (file): offline transcription of audio files with openai-whisper.

The ``base.en`` checkpoint is fetched once into the local model cache and
then runs entirely on this machine's CPU. Whisper accepts any audio format
ffmpeg can decode — wav, mp3, m4a, flac and friends — and resamples it to
16 kHz mono internally, so the caller only supplies a file path. The model
is handed ``language=None`` so Whisper detects the language itself, and the
language it heard is reported alongside the transcript.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import shutil
import threading
from pathlib import Path
from typing import Any

from tts_config import CONFIG_PATH

logger = logging.getLogger(__name__)

# Default Whisper checkpoint: English-focused, small enough for a laptop CPU.
DEFAULT_MODEL = "base.en"


class WhisperFileProvider:
    """Transcribe whole audio files offline with the Whisper base.en model."""

    provider_id: str = "whisper-file"
    label: str = "Whisper (file)"
    command: str = "/whisper-file"

    def __init__(self) -> None:
        # Nothing heavy here: loading the model takes seconds and is deferred
        # to prepare(), so constructing every provider at startup stays cheap.
        self._model: Any = None
        self._lock = threading.Lock()
        # Language Whisper heard in the most recent transcription, kept so the
        # engine can surface it together with the text.
        self.last_language: str = ""

    # -- readiness --------------------------------------------------------
    def missing_requirement(self) -> str | None:
        """None when the provider can run; otherwise a short user-facing reason."""

        if importlib.util.find_spec("whisper") is None and importlib.util.find_spec("faster_whisper") is None:
            return "Whisper is not installed. Run: pip install faster-whisper or openai-whisper"
        if shutil.which("ffmpeg") is None:
            return "ffmpeg is not on PATH; Whisper needs it to decode audio files."
        return None

    @property
    def is_ready(self) -> bool:
        return self.missing_requirement() is None

    # -- configuration ----------------------------------------------------
    def _settings(self) -> dict[str, Any]:
        """This provider's settings block from ``tts_config.json``."""

        try:
            config: Any = json.loads(Path(CONFIG_PATH).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        providers = config.get("providers") if isinstance(config, dict) else None
        if not isinstance(providers, dict):
            return {}
        settings = providers.get(self.provider_id)
        return settings if isinstance(settings, dict) else {}

    def _model_name(self) -> str:
        name = str(self._settings().get("model") or "").strip()
        return name or DEFAULT_MODEL

    # -- setup ------------------------------------------------------------
    def prepare(self) -> None:
        """Load the Whisper model on first use. Idempotent and thread-safe.

        NEVER auto-downloads: model weights are installed explicitly via
        PowerUp → STT or ``POST /api/models/download``. A missing model is a
        clean RuntimeError, not a silent 100+ MB fetch (a status check or a
        test upload must never refill the Models directory).
        """

        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            missing = self.missing_requirement()
            if missing is not None:
                raise RuntimeError(missing)

            # Imported lazily: whisper pulls in torch, and a missing
            # dependency must never break importing this module.
            # openai/whisper is the primary backend (per the project
            # decision for attached-file transcription); faster-whisper is
            # the fallback when torch/whisper is unavailable. Models live in
            # the project-owned Shadow/Models/wishper folder, never the
            # user-home cache.
            try:
                import model_paths

                model_root = Path(model_paths.STT_WHISPER_DIR)
            except Exception:
                model_root = None

            name = self._model_name()
            if model_root is not None:
                local_pt = model_root / f"{name}.pt"  # openai/whisper layout
                fw_dir = model_root / name            # faster-whisper layout
                fw_present = fw_dir.is_dir() and (
                    (fw_dir / "model.bin").exists()
                    or any(fw_dir.glob("**/model.bin"))
                )
                if not local_pt.exists() and not fw_present:
                    raise RuntimeError(
                        f"Whisper model '{name}' is not downloaded. Install it "
                        f"from PowerUp → STT (or POST /api/models/download with "
                        f"provider 'whisper-file'); transcription never "
                        f"auto-downloads models."
                    )
            try:
                if model_root is not None and not local_pt.exists():
                    raise ImportError  # only the faster-whisper copy is local
                import whisper

                # download_root only points the lookup at the project dir —
                # the pre-check above guarantees the file is already local,
                # so whisper never reaches the network here.
                self._model = whisper.load_model(
                    name, device="cpu",
                    download_root=str(model_root) if model_root else None,
                )
                self._backend = "whisper"
            except ImportError:
                import faster_whisper

                self._model = faster_whisper.WhisperModel(
                    str(fw_dir) if (model_root and fw_present) else name,
                    device="cpu",
                    compute_type="int8",
                    download_root=str(model_root) if model_root else None,
                    local_files_only=True,
                )
                self._backend = "faster_whisper"
            except RuntimeError:
                raise
            except Exception as error:
                raise RuntimeError(
                    f"Whisper could not load the {name} model: {error}"
                ) from error

    # -- transcription ----------------------------------------------------
    def transcribe(self, file_path: str) -> str:
        """Transcribe one audio file and return the text Whisper heard."""

        self.prepare()

        path = Path(file_path).expanduser()
        if not path.is_file():
            raise RuntimeError(f"Audio file not found: {path}")

        try:
            # One model instance, one transcription at a time: whisper is not
            # safe to share across threads while it is decoding.
            with self._lock:
                if getattr(self, "_backend", "whisper") == "faster_whisper":
                    segments, info = self._model.transcribe(str(path))
                    text = " ".join([seg.text.strip() for seg in segments if seg.text])
                    self.last_language = info.language or "unknown"
                    return text
                else:
                    result: Any = self._model.transcribe(
                        str(path),
                        language=None,  # Let Whisper detect the language itself.
                        fp16=False,  # CPU: half precision is unsupported there.
                        verbose=False,
                    )
        except Exception as error:
            raise RuntimeError(f"Whisper failed to transcribe {path.name}: {error}") from error

        language = str(result.get("language") or "unknown") if isinstance(result, dict) else "unknown"
        self.last_language = language
        logger.info(
            "Whisper (file): transcribed %s (detected language: %s)",
            path.name,
            language,
        )

        return str(result.get("text") or "").strip() if isinstance(result, dict) else ""