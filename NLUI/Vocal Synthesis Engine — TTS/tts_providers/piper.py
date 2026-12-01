"""Piper: fast, fully offline neural voices from downloaded ONNX models.

Piper is the natural second offline option next to Pocket TTS: no API key, no
network, and a small model per voice. Drop ``.onnx`` (plus its ``.onnx.json``)
files into the model directory and they appear as selectable voices.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from tts_config import resolve_path
from tts_providers.base import (
    ACCESS_FREE,
    REACH_OFFLINE,
    AudioResult,
    ProviderError,
    ProviderInfo,
    SetupField,
    TTSProvider,
    Voice,
)

try:
    import model_paths
    DEFAULT_PIPER_DIR = model_paths.TTS_PIPER_DIR
except Exception:
    DEFAULT_PIPER_DIR = None

#: Loaded voices keyed by resolved model path. Loading an ONNX voice costs
#: hundreds of milliseconds, so each one is loaded once per process. (This
#: cache was referenced but never defined, so every Piper render failed.)
_VOICE_CACHE: dict[str, Any] = {}

PIPER_VOICE_INFO: dict[str, tuple[str, str]] = {
    "en_US-lessac-medium": ("Male", "Natural / Balanced"),
    "en_US-lessac-low": ("Male", "Fast / Responsive"),
    "en_US-ryan-medium": ("Male", "Warm / Conversational"),
    "en_US-ryan-low": ("Male", "Casual / Clear"),
    "en_US-danny-low": ("Male", "Deep / Calm"),
    "en_US-joe-medium": ("Male", "Friendly / Clear"),
    "en_US-amy-medium": ("Female", "Expressive / Friendly"),
    "en_GB-alan-medium": ("Male", "Authoritative / Professional"),
    "en_GB-alba-medium": ("Female", "Warm / Narrative"),
}


class PiperProvider(TTSProvider):
    info = ProviderInfo(
        id="piper",
        label="Piper",
        reach=REACH_OFFLINE,
        access=ACCESS_FREE,
        summary="Local neural voices from ONNX models. Add model files and they show up here.",
        setup_fields=(
            SetupField(
                key="model_dir",
                label="Model directory",
                placeholder="voices/piper",
                help="Folder holding .onnx and .onnx.json voice models.",
                required=False,
            ),
            SetupField(key="voice", label="Default voice", placeholder="en_US-lessac-medium", required=False),
        ),
        tunable=("voice", "speed", "volume"),
        limits_note="No limits: synthesis happens on this machine.",
        package="piper-tts",
        module="piper",
        install_hint="pip install piper-tts",
    )

    def model_dir(self) -> Path:
        explicit = self.resolve_field("model_dir")
        if explicit:
            return resolve_path(explicit)
        if DEFAULT_PIPER_DIR and DEFAULT_PIPER_DIR.is_dir():
            return DEFAULT_PIPER_DIR
        return resolve_path("voices/piper")

    def _models(self) -> list[Path]:
        directory = self.model_dir()
        models = sorted(directory.glob("*.onnx")) if directory.is_dir() else []
        if not models and DEFAULT_PIPER_DIR and DEFAULT_PIPER_DIR.is_dir():
            models = sorted(DEFAULT_PIPER_DIR.glob("*.onnx"))
        return models

    def extra_missing_requirement(self) -> str | None:
        if not self._models():
            directory = self.model_dir()
            return (
                f"No Piper voice models found in {directory}. "
                f'Download one with: python -m piper.download_voices en_US-lessac-medium --data-dir "{directory}"'
            )
        return None

    def default_voice(self) -> str:
        stored = str(self.resolve_field("voice") or "").strip()
        if stored:
            return stored
        models = self._models()
        return models[0].stem if models else ""

    def voices(self) -> list[Voice]:
        """Installed models first, then the downloadable catalog.

        Catalog entries the user has not downloaded yet are listed with
        ``installed=False`` so the chooser can offer an INSTALL button —
        the user always sees at least one male and one female voice.
        """
        voices: list[Voice] = []
        seen: set[str] = set()
        for model in self._models():
            language = ""
            config_path = model.with_suffix(model.suffix + ".json")
            if config_path.is_file():
                try:
                    language = str(json.loads(config_path.read_text(encoding="utf-8")).get("language", {}).get("code", ""))
                except (OSError, json.JSONDecodeError, AttributeError):
                    language = ""
            info = PIPER_VOICE_INFO.get(model.stem, ("Custom", "Natural / Balanced"))
            voices.append(
                Voice(
                    id=model.stem,
                    label=model.stem,
                    language=language or "en",
                    gender=info[0],
                    tone=info[1],
                    installed=True,
                )
            )
            seen.add(model.stem)
        for vid, (gender, tone) in PIPER_VOICE_INFO.items():
            if vid in seen:
                continue
            voices.append(
                Voice(
                    id=vid,
                    label=vid,
                    language="en",
                    gender=gender,
                    tone=tone,
                    installed=False,
                    model=vid,
                )
            )
        return voices

    def _model_path(self, voice: str) -> Path:
        directory = self.model_dir()
        candidate = directory / f"{voice}.onnx"
        if candidate.is_file():
            return candidate
        matches = [model for model in self._models() if model.stem == voice]
        if matches:
            return matches[0]
        raise ProviderError(f"Piper voice not found: {voice}")

    def synthesize(
        self,
        text: str,
        voice: str | None = None,
        *,
        speed: float = 1.0,
        volume: float = 1.0,
        **_: Any,
    ) -> AudioResult:
        text = text.strip()
        if not text:
            raise ProviderError("Nothing to speak: the text is empty.")

        model_path = self._model_path((voice or self.default_voice()).strip())

        try:
            from piper import PiperVoice  # pyright: ignore[reportAttributeAccessIssue]
        except ModuleNotFoundError as error:
            raise ProviderError("Piper is not installed. Run: pip install piper-tts") from error

        try:
            voice_key = str(model_path.resolve())
            if voice_key in _VOICE_CACHE:
                piper_voice = _VOICE_CACHE[voice_key]
            else:
                piper_voice = PiperVoice.load(str(model_path))
                _VOICE_CACHE[voice_key] = piper_voice

            # ``length_scale`` above 1.0 slows speech down; the slider works in
            # speed units, so invert it and keep the change gentle.
            length_scale = max(0.5, min(2.0, 1.0 / max(0.5, min(2.0, float(speed)))))
            synthesis_config = None
            try:
                from piper import SynthesisConfig  # pyright: ignore[reportAttributeAccessIssue]

                synthesis_config = SynthesisConfig(length_scale=length_scale)
            except Exception:
                synthesis_config = None

            chunks = list(
                piper_voice.synthesize(text, syn_config=synthesis_config)
                if synthesis_config is not None
                else piper_voice.synthesize(text)
            )
        except ProviderError:
            raise
        except Exception as error:
            raise ProviderError(f"Piper failed to render this line: {error}") from error

        sample_rate, audio = self._collect(chunks, model_path)
        if audio.size == 0:
            raise ProviderError("Piper returned no audio.")
        if not np.isclose(volume, 1.0):
            audio = np.clip(audio * float(volume), -1.0, 1.0)
        return AudioResult(
            waveform=audio,
            sample_rate=sample_rate,
            meta={"voice": model_path.stem, "speed": float(speed), "volume": float(volume)},
        )

    @staticmethod
    def _collect(chunks: list[Any], model_path: Path) -> tuple[int, np.ndarray]:
        """Normalize the several shapes ``PiperVoice.synthesize`` can return."""

        pieces: list[np.ndarray] = []
        sample_rate = 22_050

        for chunk in chunks:
            data = getattr(chunk, "audio_int16_bytes", None)
            rate = getattr(chunk, "sample_rate", None)
            if rate:
                sample_rate = int(rate)
            if data:
                samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
                pieces.append(samples)
                continue
            float_audio = getattr(chunk, "audio_float_array", None)
            if float_audio is not None:
                pieces.append(np.asarray(float_audio, dtype=np.float32))
                continue
            if isinstance(chunk, (bytes, bytearray)):
                pieces.append(np.frombuffer(bytes(chunk), dtype="<i2").astype(np.float32) / 32768.0)
                continue
            if isinstance(chunk, np.ndarray):
                pieces.append(chunk.astype(np.float32))

        if pieces:
            return sample_rate, np.concatenate(pieces)

        # Older Piper releases write into a wave file instead of returning audio.
        config_path = model_path.with_suffix(model_path.suffix + ".json")
        if config_path.is_file():
            try:
                sample_rate = int(json.loads(config_path.read_text(encoding="utf-8")).get("audio", {}).get("sample_rate", sample_rate))
            except (OSError, json.JSONDecodeError, AttributeError, TypeError, ValueError):
                pass
        return sample_rate, np.zeros(0, dtype=np.float32)