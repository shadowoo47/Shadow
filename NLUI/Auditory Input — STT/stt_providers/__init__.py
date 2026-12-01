"""Auditory Input STT providers.

Package facade for the speech-to-text backends. Every provider defers its
heavy dependencies (audio capture, model runtimes, SDK clients) to call time,
so importing this package is cheap and side-effect free.

Vosk was removed from the product: the microphone uses RealtimeSTT
(WebRTC VAD + faster-whisper) and attached audio files are transcribed by
openai/whisper (base.en) via the WhisperFileProvider below.
"""

from __future__ import annotations

import sys
from pathlib import Path


def _ensure_tts_path() -> None:
    """Put the TTS engine folder on ``sys.path`` so ``tts_config`` resolves.

    Several STT providers import ``tts_config`` (which lives in the TTS
    directory) for the shared config path. This must run before any provider
    module is imported.
    """

    tts_dir = Path(__file__).resolve().parent.parent.parent / "Vocal Synthesis Engine — TTS"
    entry = str(tts_dir)
    if tts_dir.is_dir() and entry not in sys.path:
        sys.path.insert(0, entry)


_ensure_tts_path()

from stt_providers.realtimestt_provider import RealtimeSTTProvider
from stt_providers.whisper_file_provider import WhisperFileProvider
from stt_providers.groq_stt_provider import GroqSTTProvider
from stt_providers.gemini_stt_provider import GeminiSTTProvider

__all__ = [
    "RealtimeSTTProvider",
    "WhisperFileProvider",
    "GroqSTTProvider",
    "GeminiSTTProvider",
    "PROVIDERS_BY_COMMAND",
    "DEFAULT_COMMAND",
]

DEFAULT_COMMAND: str = "/realtimestt"

PROVIDERS_BY_COMMAND: dict[str, type] = {
    "/realtimestt": RealtimeSTTProvider,
    "/whisper-file": WhisperFileProvider,
    "/groq-stt": GroqSTTProvider,
    "/gemini-stt": GeminiSTTProvider,
}
