"""Edge TTS: Microsoft's online neural voices, free and with no API key.

``edge-tts`` talks to the same public endpoint the Edge browser's read-aloud
feature uses. It needs no account, which is why it is the default online
provider, but it is an unofficial interface and can be rate-limited.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from tts_providers.base import (
    ACCESS_FREE_LIMITS,
    REACH_ONLINE,
    AudioResult,
    ProviderError,
    ProviderInfo,
    SetupField,
    TTSProvider,
    Voice,
)


# A small, useful slice of the public voice list. The full catalogue is
# fetched from the service when the interface asks for it.
FALLBACK_VOICES: tuple[tuple[str, str, str, str, str], ...] = (
    ("en-GB-RyanNeural", "Ryan", "en-GB", "Male", "Natural / Balanced"),
    ("en-GB-SoniaNeural", "Sonia", "en-GB", "Female", "Warm / Friendly"),
    ("en-US-JennyNeural", "Jenny", "en-US", "Female", "Warm / Conversational"),
    ("en-US-GuyNeural", "Guy", "en-US", "Male", "Casual / Expressive"),
    ("en-US-AriaNeural", "Aria", "en-US", "Female", "Authoritative / News"),
    ("en-US-DavisNeural", "Davis", "en-US", "Male", "Calm / Gentle"),
    ("en-US-ChristopherNeural", "Christopher", "en-US", "Male", "Professional / Warm"),
    ("en-AU-NatashaNeural", "Natasha", "en-AU", "Female", "Natural / Clear"),
    ("en-AU-WilliamNeural", "William", "en-AU", "Male", "Warm / Friendly"),
    ("en-IN-NeerjaNeural", "Neerja", "en-IN", "Female", "Expressive / Narrative"),
    ("en-IN-PrabhatNeural", "Prabhat", "en-IN", "Male", "Authoritative / Clear"),
)

# The dashboard polls the voice catalogue, and every poll used to hit the
# network (~1-2 s each in the owner's log). A successful listing is cached
# module-level for this many seconds; failures are NEVER cached — they
# fall back to FALLBACK_VOICES and are retried on the next call.
VOICES_CACHE_TTL = 600.0
_VOICES_CACHE: list[Voice] | None = None
_VOICES_CACHE_AT: float = 0.0


def _percent(value: float, *, signed: bool) -> str:
    """Render a rate or volume multiplier as the ``+10%`` form edge-tts wants."""

    delta = round((float(value) - 1.0) * 100)
    if signed:
        return f"{delta:+d}%"
    return f"{delta}%"


class EdgeTTSProvider(TTSProvider):
    info = ProviderInfo(
        id="edge-tts",
        label="Edge TTS",
        reach=REACH_ONLINE,
        access=ACCESS_FREE_LIMITS,
        summary="Microsoft neural voices from the Edge read-aloud service. No API key required.",
        setup_fields=(
            SetupField(
                key="voice",
                label="Default voice",
                placeholder="en-US-GuyNeural",
                help="Pick any voice id from the online catalogue.",
                required=False,
            ),
        ),
        tunable=("voice", "speed", "volume", "pitch"),
        limits_note="Free and keyless, but an unofficial service: heavy use can be throttled.",
        package="edge-tts",
        module="edge_tts",
        install_hint="pip install edge-tts",
    )

    def default_voice(self) -> str:
        return str(self.resolve_field("voice") or "en-US-GuyNeural")

    def voices(self) -> list[Voice]:
        global _VOICES_CACHE, _VOICES_CACHE_AT
        if not self.is_ready:
            return []
        if (
            _VOICES_CACHE is not None
            and (time.monotonic() - _VOICES_CACHE_AT) < VOICES_CACHE_TTL
        ):
            return list(_VOICES_CACHE)
        try:
            listed = asyncio.run(self._list_voices())
        except Exception:
            listed = []
        if not listed:
            # Failed (or empty) listing: not cached. The fallback list is
            # served and the next call fetches again.
            return [
                Voice(id=voice_id, label=name, language=locale, gender=gender, tone=tone)
                for voice_id, name, locale, gender, tone in FALLBACK_VOICES
            ]
        _VOICES_CACHE = listed
        _VOICES_CACHE_AT = time.monotonic()
        return list(_VOICES_CACHE)

    async def _list_voices(self) -> list[Voice]:
        import edge_tts

        raw = await edge_tts.list_voices()
        voices: list[Voice] = []
        for entry in raw:
            voice_id = str(entry.get("ShortName") or entry.get("Name") or "")
            if not voice_id:
                continue
            gender = str(entry.get("Gender") or "")
            tone = "Warm / Conversational" if gender.lower() == "female" else "Natural / Balanced"
            if any(k in voice_id for k in ("News", "Aria")):
                tone = "Authoritative / News"
            elif any(k in voice_id for k in ("Sonia", "Jenny", "Mia")):
                tone = "Warm / Friendly"
            elif any(k in voice_id for k in ("Davis", "Gentle")):
                tone = "Calm / Gentle"

            voices.append(
                Voice(
                    id=voice_id,
                    label=str(entry.get("FriendlyName") or voice_id).replace("Microsoft ", "").replace(" Online (Natural) - ", " · "),
                    language=str(entry.get("Locale") or ""),
                    gender=gender,
                    tone=tone,
                )
            )
        voices.sort(key=lambda item: (item.language, item.label))
        return voices

    def synthesize(
        self,
        text: str,
        voice: str | None = None,
        *,
        speed: float = 1.0,
        volume: float = 1.0,
        pitch: float = 0.0,
        **_: Any,
    ) -> AudioResult:
        text = text.strip()
        if not text:
            raise ProviderError("Nothing to speak: the text is empty.")

        selected = (voice or self.default_voice()).strip()
        try:
            audio, sample_rate = asyncio.run(
                self._synthesize(text, selected, speed, volume, pitch)
            )
        except ProviderError:
            raise
        except Exception as error:
            raise ProviderError(f"Edge TTS request failed: {error}") from error

        return AudioResult(
            waveform=audio,
            sample_rate=sample_rate,
            meta={"voice": selected, "speed": float(speed), "volume": float(volume), "pitch": float(pitch)},
        )

    async def _synthesize(
        self,
        text: str,
        voice: str,
        speed: float,
        volume: float,
        pitch: float,
    ) -> tuple[Any, int]:
        import edge_tts

        from tts_providers.audio_io import decode_audio_bytes

        communicate = edge_tts.Communicate(
            text,
            voice,
            rate=_percent(speed, signed=True),
            volume=_percent(volume, signed=True),
            pitch=f"{round(float(pitch)):+d}Hz",
        )
        chunks = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                chunks.extend(chunk.get("data", b""))
        if not chunks:
            raise ProviderError("Edge TTS returned no audio. The voice id may be invalid.")
        return decode_audio_bytes(bytes(chunks))