"""ElevenLabs: high-quality online voices behind an API key.

The interface shows this provider as needing setup until a key is stored, and
the voice list is fetched from the account the key belongs to so a private
voice in that account is selectable as soon as it exists.
"""

from __future__ import annotations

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
from tts_providers.net import get_json, post_bytes
from tts_providers.post import scale, stretch

def _api_root() -> str:
    import app_config

    return app_config.provider_url("elevenlabs")

# Categories ``/v1/voices`` reports that a free plan cannot render through the
# API: asking for one answers HTTP 402, "Free users cannot use library voices
# via the API". They are kept out of the picker so a click never fails on a
# voice the account is not entitled to.
BLOCKED_VOICE_CATEGORIES = {"library", "professional"}


# The voices every account starts with, male first so an unconfigured account
# still opens on a male voice. Used before a key is stored so the setup panel
# can show what the provider sounds like; once a key is present the account's
# own list replaces this entirely.
STARTER_VOICES: tuple[tuple[str, str, str, str], ...] = (
    ("pNInz6obpgDQGcFmaJgB", "Adam", "Male", "Deep / Conversational"),
    ("ErXwobaYiN019PkySvjV", "Antoni", "Male", "Modulated / Balanced"),
    ("TxGEqnHWrfWFTfGW9XjX", "Josh", "Male", "Natural / Conversational"),
    ("VR6AewLTigWG4xSOukaG", "Arnold", "Male", "Authoritative / Crisp"),
    ("yoZ06aMxZJJ28mfd3POQ", "Sam", "Male", "Dynamic / Raspy"),
    ("N2lVS1w4EtoT3dr4eOWO", "Callum", "Male", "Characters / Intense"),
    ("IKne3meq5aSn9XLyUdCD", "Charlie", "Male", "Conversational / Casual"),
    ("onwK4e9ZLuTAKqWW03F9", "Daniel", "Male", "Authoritative / News"),
    ("bVMeCyTHy58xNoL34h3p", "Jeremy", "Male", "Irish / Conversational"),
    ("flq6f7yk4E4fJM5XTYuZ", "Michael", "Male", "Natural / Casual"),
    ("JBFqnCBsd6RMkjVDRZzb", "George", "Male", "Warm / Resonant"),
    ("nPczCjzI2devNBz1zQrb", "Brian", "Male", "Deep / Resonant"),
    ("cjVigY5qzO86Huf0OWal", "Eric", "Male", "Conversational / Friendly"),
    ("TX3LPaxmHKxFdv7VOQHJ", "Liam", "Male", "Articulate / Neutral"),
    ("bIHbv24MWmeRgasZH58o", "Will", "Male", "Friendly / Relaxed"),
    ("21m00Tcm4TlvDq8ikWAM", "Rachel", "Female", "Calm / Meditative"),
    ("AZnzlk1XvdvUeBnXmlld", "Domi", "Female", "Energetic / Dynamic"),
    ("EXAVITQu4vr4xnSDxMaL", "Bella", "Female", "Warm / Narrative"),
    ("MF3mGyEYCl7XYWbV9V6O", "Elli", "Female", "Cheerful / Friendly"),
    ("XB0fDUnXU5powFXDhCwa", "Charlotte", "Female", "Characters / Seductive"),
    ("Xb7hH8MSUJpSbSDYk0k2", "Alice", "Female", "Confident / Direct"),
    ("XrExE9yKIg1WjnnlVkGX", "Matilda", "Female", "Warm / Friendly"),
    ("cgSgspJ2msm6clMCkdW9", "Jessica", "Female", "Expressive / Bright"),
    ("pFZP5JQG7iQjIQuC4Bku", "Lily", "Female", "Warm / Narration"),
)


class ElevenLabsProvider(TTSProvider):
    info = ProviderInfo(
        id="elevenlabs",
        label="ElevenLabs",
        reach=REACH_ONLINE,
        access=ACCESS_FREE_LIMITS,
        summary="Expressive commercial voices. Free monthly credits, then a paid plan.",
        setup_fields=(
            SetupField(
                key="api_key",
                label="ElevenLabs API key",
                kind=FIELD_SECRET,
                env="ELEVENLABS_API_KEY",
                placeholder="sk_…",
                help="Kept server-side in .env.local as ELEVENLABS_API_KEY.",
            ),
            SetupField(
                key="voice_id",
                label="Voice ID",
                placeholder="nPczCjzI2devNBz1zQrb",
                help="Manual ElevenLabs Voice ID for synthesis.",
                required=False,
            ),
            SetupField(
                key="voice",
                label="Default voice",
                placeholder="pNInz6obpgDQGcFmaJgB",
                help="Male starters: Adam, Antoni, Josh, Arnold, Sam, Daniel, George, Brian. The account's own list is loaded once a key is set.",
                required=False,
            ),
            SetupField(key="model", label="Model", placeholder="eleven_multilingual_v2", required=False),
            SetupField(key="stability", label="Stability (0-1)", placeholder="0.5", required=False),
            SetupField(key="similarity_boost", label="Similarity boost (0-1)", placeholder="0.75", required=False),
        ),
        tunable=("voice", "speed", "volume"),
        limits_note="The free tier includes a monthly character allowance with no card required; past it the account is billed per character, and requests are throttled until the quota resets.",
        key_url="https://elevenlabs.io/app/settings/api-keys",
    )

    def default_voice(self) -> str:
        return str(self.resolve_field("voice_id") or self.resolve_field("voice") or STARTER_VOICES[0][0])

    def voices(self) -> list[Voice]:
        starter_map = {v[0]: v for v in STARTER_VOICES}
        if not self.api_key:
            return [
                Voice(id=v[0], label=v[1], gender=v[2], tone=v[3])
                for v in STARTER_VOICES
            ]
        try:
            payload = get_json(f"{_api_root()}/voices", headers={"xi-api-key": self.api_key})
        except ProviderError:
            return [
                Voice(id=v[0], label=v[1], gender=v[2], tone=v[3])
                for v in STARTER_VOICES
            ]

        voices: list[Voice] = []
        for entry in payload.get("voices", []) if isinstance(payload, dict) else []:
            voice_id = str(entry.get("voice_id") or "").strip()
            if not voice_id:
                continue
            category = str(entry.get("category") or "")
            if category in BLOCKED_VOICE_CATEGORIES:
                continue
            
            # Free-tier starter voices, plus custom voices the account already owns.
            if voice_id in starter_map:
                v = starter_map[voice_id]
                voices.append(
                    Voice(
                        id=voice_id,
                        label=v[1],
                        gender=v[2],
                        tone=v[3],
                    )
                )
            elif category == "cloned":
                labels = entry.get("labels") or {}
                voices.append(
                    Voice(
                        id=voice_id,
                        label=str(entry.get("name") or voice_id),
                        language=str(labels.get("language") or entry.get("language") or ""),
                        gender=str(labels.get("gender") or "Custom"),
                        tone="Custom account voice",
                    )
                )
        return voices or [
            Voice(id=v[0], label=v[1], gender=v[2], tone=v[3])
            for v in STARTER_VOICES
        ]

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
            raise ProviderError("ElevenLabs API key is not set. Add it in Setup.")

        from tts_providers.audio_io import decode_audio_bytes

        selected = (voice or self.default_voice()).strip()
        payload = {
            "text": text,
            "model_id": str(self.resolve_field("model") or "eleven_multilingual_v2"),
            "voice_settings": {
                "stability": self._number("stability", 0.5),
                "similarity_boost": self._number("similarity_boost", 0.75),
            },
        }

        audio = post_bytes(
            f"{_api_root()}/text-to-speech/{selected}?output_format=mp3_44100_128",
            payload,
            headers={"xi-api-key": self.api_key, "Accept": "audio/mpeg"},
        )
        if not audio:
            raise ProviderError("ElevenLabs returned no audio for this voice.")

        waveform, sample_rate = decode_audio_bytes(audio)
        waveform = scale(stretch(waveform, speed), volume)

        return AudioResult(
            waveform=waveform,
            sample_rate=sample_rate,
            meta={"voice": selected, "speed": float(speed), "volume": float(volume)},
        )