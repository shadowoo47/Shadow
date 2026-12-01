"""Post-processing the network providers share.

Only Pocket TTS gets pitch-preserving time stretch from its own engine, so
the online providers go through :func:`stretch` to honour the same Speed
slider instead of resampling (which would raise the pitch).
"""

from __future__ import annotations

from typing import Any

import numpy as np


def stretch(waveform: np.ndarray, speed: Any) -> np.ndarray:
    """Time-stretch without changing pitch. Falls back to the raw audio."""

    try:
        factor = float(speed)
    except (TypeError, ValueError):
        return waveform
    if np.isclose(factor, 1.0) or factor <= 0:
        return waveform
    try:
        from vocal_matrix import time_stretch_preserving_pitch

        return np.asarray(time_stretch_preserving_pitch(waveform, factor), dtype=np.float32)
    except Exception:
        # The slider is a convenience; a stretch failure must not lose the render.
        return waveform


def scale(waveform: np.ndarray, volume: Any) -> np.ndarray:
    """Apply the volume multiplier and clamp back into range."""

    try:
        factor = float(volume)
    except (TypeError, ValueError):
        return waveform
    if np.isclose(factor, 1.0):
        return waveform
    return np.clip(waveform * factor, -1.0, 1.0).astype(np.float32, copy=False)


def pitch_shift(waveform: np.ndarray, sample_rate: int, semitones: float) -> np.ndarray:
    """Resample-based pitch nudge used only where a provider has no pitch control."""

    if not semitones:
        return waveform
    try:
        import librosa

        return librosa.effects.pitch_shift(
            np.asarray(waveform, dtype=np.float32), sr=sample_rate, n_steps=float(semitones)
        )
    except Exception:
        return waveform