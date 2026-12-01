"""Groq STT: Whisper transcription on Groq's inference cloud.

The whole audio file is uploaded to the configured transcription model and the transcript
comes back as one ``verbose_json`` answer. The API key is read from the GROQ_API_KEY
environment variable.
"""

from __future__ import annotations

import importlib.util
import json
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from groq import Groq as GroqClient

SUPPORTED_MODELS = (
    "whisper-large-v3",
    "whisper-large-v3-turbo",
    "distil-whisper-large-v3-en",
)

DEFAULT_MODEL = "whisper-large-v3"
MAX_FILE_BYTES = 25 * 1024 * 1024
REQUEST_TIMEOUT = 120.0
MAX_RETRY_WAIT = 15.0


def validate_groq_stt_model(model_name: str) -> tuple[bool, str | None]:
    """Validate that the model name is a recognized Groq speech-to-text model."""
    name = (model_name or "").strip()
    if not name:
        return False, "Model name cannot be empty."
    if name in SUPPORTED_MODELS:
        return True, None
    supported_list = ", ".join(SUPPORTED_MODELS)
    return False, f"'{name}' is not recognized as a supported Groq STT model. Supported STT models are: {supported_list}."


class GroqSTTProvider:
    """File transcription through Groq's hosted Whisper endpoint."""

    provider_id: str = "groq-stt"
    label: str = "Groq"
    command: str = "/groq-stt"

    def __init__(self) -> None:
        self._client: GroqClient | None = None
        self._lock = threading.Lock()

    # -- readiness --------------------------------------------------------
    def missing_requirement(self) -> str | None:
        """None when transcription can run; otherwise a short user-facing reason."""
        if importlib.util.find_spec("groq") is None:
            return "Groq STT is not installed. Run: pip install groq"
        if not self._read_api_key():
            return "The Groq API key is not set. Set GROQ_API_KEY environment variable."
        return None

    @property
    def is_ready(self) -> bool:
        return self.missing_requirement() is None

    def prepare(self) -> None:
        """Import the SDK and build the shared client once; later calls are no-ops."""
        with self._lock:
            if self._client is not None:
                return
            api_key = self._read_api_key()
            if not api_key:
                raise RuntimeError(
                    "The Groq API key is not set. Set GROQ_API_KEY environment variable."
                )
            try:
                from groq import Groq
            except ImportError as error:
                raise RuntimeError("The groq package is not installed. Run: pip install groq") from error
            self._client = Groq(api_key=api_key)

    # -- transcription ------------------------------------------------------
    def transcribe(self, file_path: str) -> str:
        """Transcribe one audio file, never raising: failures come back as text."""
        try:
            return self._transcribe(file_path)
        except Exception as error:
            return f"Groq transcription failed: {error}"

    def _transcribe(self, file_path: str) -> str:
        missing = self.missing_requirement()
        if missing is not None:
            raise RuntimeError(missing)

        path = Path(file_path)
        if not path.is_file():
            raise RuntimeError(f"Audio file not found: {path}")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise RuntimeError("The audio file is larger than Groq's 25 MB upload limit.")

        chosen_model = self._read_model_name()
        valid, err = validate_groq_stt_model(chosen_model)
        if not valid:
            raise RuntimeError(err or f"Invalid Groq STT model: {chosen_model}")

        self.prepare()
        client = self._client
        if client is None:
            raise RuntimeError("The Groq client could not be created.")

        from groq import APIConnectionError, APIStatusError, RateLimitError

        attempt = 0
        while True:
            attempt += 1
            try:
                with path.open("rb") as audio:
                    result = client.audio.transcriptions.create(
                        model=chosen_model,
                        file=(path.name, audio, "application/octet-stream"),
                        response_format="verbose_json",
                        timeout=REQUEST_TIMEOUT,
                    )
                return self._extract_text(result)
            except RateLimitError as error:
                if attempt >= 2:
                    raise RuntimeError(
                        "Groq is rate-limiting this key. The free tier quota refills over "
                        "time — wait a little and try again."
                    ) from error
                time.sleep(self._retry_wait(error))
            except APIStatusError as error:
                if error.status_code >= 500 and attempt < 2:
                    time.sleep(2.0)
                    continue
                raise RuntimeError(
                    f"Groq rejected the transcription (HTTP {error.status_code}): {error}"
                ) from error
            except APIConnectionError as error:
                raise RuntimeError(f"Could not reach Groq: {error}") from error

    @staticmethod
    def _retry_wait(error: Any) -> float:
        header_value = str(error.response.headers.get("retry-after") or "")
        try:
            seconds = float(header_value)
        except ValueError:
            seconds = 2.0
        return min(max(seconds, 0.5), MAX_RETRY_WAIT)

    @staticmethod
    def _extract_text(result: Any) -> str:
        if isinstance(result, str):
            text = result
        else:
            text = str(getattr(result, "text", "") or "")
        text = text.strip()
        if not text:
            raise RuntimeError("Groq returned an empty transcription for this audio.")
        return text

    @staticmethod
    def _read_api_key() -> str:
        """GROQ_API_KEY from the environment (.env.local) — never config.json."""
        import app_config

        return app_config.provider_key("groq")

    @staticmethod
    def _read_model_name() -> str:
        from tts_config import CONFIG_PATH
        try:
            raw = json.loads(Path(CONFIG_PATH).read_text(encoding="utf-8"))
            stt = raw.get("stt", {})
            provs = stt.get("providers", {})
            groq_cfg = provs.get("groq-stt", {})
            model = str(groq_cfg.get("model") or "").strip()
            if model:
                return model
        except Exception:
            pass
        return DEFAULT_MODEL
