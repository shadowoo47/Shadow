"""Gemini TTS: Google's preview speech models through the Gemini API.

The models return raw 16-bit PCM at 24 kHz inside a JSON response, so the
bytes are reassembled here and handed to the shared decoder. A free API key
from AI Studio is enough to use it.
"""

from __future__ import annotations

import base64
from typing import Any

from tts_providers.base import (
    ACCESS_FREE_LIMITS,
    FIELD_SECRET,
    REACH_ONLINE,
    AudioResult,
    ProviderError,
    ProviderInfo,
    SetupField,
    TTSProvider,
    Voice,
)
from tts_providers.net import post_json
from tts_providers.post import scale, stretch

def _api_root() -> str:
    import app_config

    return app_config.provider_url("gemini")
DEFAULT_MODEL = "gemini-2.5-flash-preview-tts"
PCM_RATE = 24_000

# The prebuilt voice set the speech models expose.
VOICE_NAMES: tuple[str, ...] = (
    "Zephyr",
    "Puck",
    "Charon",
    "Kore",
    "Fenrir",
    "Leda",
    "Orus",
    "Aoede",
    "Callirrhoe",
    "Autonoe",
    "Enceladus",
    "Iapetus",
    "Umbriel",
    "Algieba",
    "Despina",
    "Erinome",
    "Algenib",
    "Rasalgethi",
    "Laomedeia",
    "Achernar",
    "Alnilam",
    "Schedar",
    "Gacrux",
    "Pulcherrima",
    "Achird",
    "Zubenelgenubi",
    "Vindemiatrix",
    "Sadachbia",
    "Sadaltager",
    "Sulafat",
)


class GeminiTTSProvider(TTSProvider):
    info = ProviderInfo(
        id="gemini",
        label="Gemini TTS",
        reach=REACH_ONLINE,
        access=ACCESS_FREE_LIMITS,
        summary="Preview speech models from Google AI Studio. A free Gemini API key is required.",
        setup_fields=(
            SetupField(
                key="api_key",
                label="Gemini API key",
                kind=FIELD_SECRET,
                env="GEMINI_API_KEY",
                placeholder="AIza…",
                help="From AI Studio. Kept server-side in .env.local as GEMINI_API_KEY.",
            ),
            SetupField(
                key="voice",
                label="Default voice",
                placeholder="Charon",
                help="Male: Charon, Puck, Fenrir, Orus, Iapetus, Algieba. Female: Kore, Zephyr, Leda, Aoede.",
                required=False,
            ),
            SetupField(key="model", label="Model", placeholder=DEFAULT_MODEL, required=False),
        ),
        tunable=("voice", "speed", "volume"),
        limits_note="Free tier: a limited number of requests per day, then the model is unavailable until the quota resets.",
        key_url="https://aistudio.google.com/apikey",
    )

    def default_voice(self) -> str:
        return str(self.resolve_field("voice") or "Charon")

    def voices(self) -> list[Voice]:
        return [Voice(id=name, label=name) for name in VOICE_NAMES]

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
        if not self.api_key:
            raise ProviderError("Gemini API key is not set. Add it in Setup.")

        from tts_providers.audio_io import pcm16_to_float32

        selected = (voice or self.default_voice()).strip()
        model = str(self.resolve_field("model") or DEFAULT_MODEL).strip()

        payload = {
            "contents": [{"parts": [{"text": text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": selected}},
                },
            },
        }

        # The key travels in a header, never in the URL (URLs end up in logs).
        response = post_json(
            f"{_api_root()}/models/{model}:generateContent",
            payload,
            headers={"x-goog-api-key": self.api_key},
        )
        encoded = self._extract_audio(response)
        try:
            audio = base64.b64decode(encoded)
        except Exception as error:
            raise ProviderError("Gemini returned audio that could not be decoded.") from error

        waveform = pcm16_to_float32(audio)
        waveform = scale(stretch(waveform, speed), volume)

        return AudioResult(
            waveform=waveform,
            sample_rate=PCM_RATE,
            meta={"voice": selected, "model": model, "speed": float(speed), "volume": float(volume)},
        )

    @staticmethod
    def _extract_audio(response: Any) -> str:
        """Walk the Gemini response down to the base64 audio payload."""

        if not isinstance(response, dict):
            raise ProviderError("Gemini returned an unexpected response.")

        candidates = response.get("candidates") or []
        if not candidates:
            blocked = (response.get("promptFeedback") or {}).get("blockReason")
            if blocked:
                raise ProviderError(f"Gemini refused this text ({blocked}). Try different wording.")
            raise ProviderError("Gemini returned no candidates for this text.")

        content = candidates[0].get("content") or {}
        for part in content.get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                return str(inline["data"])

        finish = candidates[0].get("finishReason")
        raise ProviderError(
            f"Gemini returned no audio (finish reason: {finish or 'unknown'}). "
            "Some voices and models refuse certain lines."
        )