"""Byte-level audio helpers shared by the network providers.

Every remote backend returns either compressed audio (MP3) or headerless
PCM. Both are normalized here to the mono float32 waveform the engine uses.
"""

from __future__ import annotations

import io

import numpy as np

from tts_providers.base import ProviderError


def to_mono(waveform: np.ndarray) -> np.ndarray:
    """Collapse channels to a single float32 track."""

    if waveform.ndim == 1:
        return waveform.astype(np.float32, copy=False)
    return waveform.mean(axis=1).astype(np.float32)


def pcm16_to_float32(data: bytes) -> np.ndarray:
    """Convert little-endian signed 16-bit PCM to float32 in [-1, 1)."""

    if len(data) % 2:
        data = data[:-1]
    if not data:
        raise ProviderError("The provider returned no audio.")
    samples = np.frombuffer(data, dtype="<i2").astype(np.float32)
    return samples / 32768.0


def decode_audio_bytes(data: bytes) -> tuple[np.ndarray, int]:
    """Decode MP3, WAV, or OGG bytes into mono float32 plus its sample rate."""

    if not data:
        raise ProviderError("The provider returned no audio.")

    try:
        import soundfile as sf

        waveform, rate = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
        return to_mono(waveform), int(rate)
    except Exception:
        # libsndfile builds without MP3 support fall through to librosa.
        pass

    try:
        import librosa

        waveform, rate = librosa.load(io.BytesIO(data), sr=None, mono=True)
        return waveform.astype(np.float32), int(rate)
    except Exception as error:
        raise ProviderError(f"Could not decode the audio the provider returned: {error}") from error


def encode_wav_bytes(waveform: np.ndarray, sample_rate: int) -> bytes:
    """Encode mono float32 audio as a 16-bit PCM WAV for the browser."""

    import soundfile as sf

    clipped = np.clip(to_mono(waveform), -1.0, 1.0)
    buffer = io.BytesIO()
    sf.write(buffer, clipped, sample_rate, format="WAV", subtype="PCM_16")
    return buffer.getvalue()