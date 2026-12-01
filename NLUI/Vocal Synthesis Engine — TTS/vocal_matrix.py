"""Prosody-first Pocket TTS rendering.

This module never changes a voice's pitch, formants, or timbre. It gets
expression from text punctuation and silence placement. Pocket TTS does not
currently expose SSML, word emphasis, or a rate control in its Python API, so
emitting fake markup would be misleading.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Iterable

import numpy as np

from formula_pronunciation import formula_speech_chunks, verbalize_formula
from symbol_pronunciation import verbalize_symbols
from speech_normalization import normalize_for_speech

if TYPE_CHECKING:
    from pocket_tts import TTSModel


SAMPLE_WIDTH = 0.008  # short raised-cosine ramps avoid clicks at joins
COMMA_PAUSE_MS = 165


@dataclass(frozen=True)
class Delivery:
    """One complete TTS turn.

    ``rate`` is a time-scale factor: 1.10 is 10% faster, 0.90 is 10% slower.
    It is deliberately limited to subtle changes so the voice remains natural.
    """

    text: str
    pace: str = "natural"
    pause_after_ms: int = 220


# These labels deliberately control *text-led* delivery by default.  They do
# not alter the generated waveform, which avoids the phasey / distant quality
# that can happen when very short TTS clips are time-stretched.
PACE_RATES = {
    "urgent": 1.10,
    "quick": 1.05,
    "natural": 1.00,
    "measured": 0.94,
    "deliberate": 0.89,
}


def add_punctuation_cues(text: str) -> str:
    """Normalize a line into Pocket-TTS-readable phrasing, without SSML.

    Punctuation is intentionally restrained: it leaves a spoken line's words
    unchanged while giving the model dependable breath and phrase boundaries.
    """

    text = " ".join(text.strip().split())
    if not text:
        raise ValueError("A delivery line cannot be empty.")

    # Expand the few forms that frequently get clipped or read mechanically.
    # This is pronunciation normalization, not an attempt to alter the voice.
    text = re.sub(r"\bI['’]m\b", "I am", text, flags=re.IGNORECASE)
    text = re.sub(r"\bI['’]ll\b", "I will", text, flags=re.IGNORECASE)
    text = re.sub(r"\bcan['’]t\b", "cannot", text, flags=re.IGNORECASE)
    text = re.sub(r"\bwon['’]t\b", "will not", text, flags=re.IGNORECASE)

    # "sir" works as a natural trailing address when separated by a comma.
    text = re.sub(r"\s+(sir)\b", r", \1", text, flags=re.IGNORECASE)
    text = re.sub(r",\s*,", ",", text)

    # A short acknowledgment needs a clear ending, but no artificial flourish.
    if re.fullmatch(r"(?i)(check|confirmed|acknowledged|ready)[.!?…]*", text):
        return re.sub(r"[.!?…]*$", ".", text)

    # Respect supplied punctuation.  A final period stops the next line from
    # running into this one when the rendered units are joined.
    if text[-1] not in ".!?…":
        text += "."
    return text


def _edge_fade(audio: np.ndarray, sample_rate: int) -> np.ndarray:
    """Apply a tiny fade at rendered-unit edges to prevent concatenation clicks."""

    length = min(int(sample_rate * SAMPLE_WIDTH), len(audio) // 2)
    if length == 0:
        return audio
    ramp = np.sin(np.linspace(0, np.pi / 2, length, endpoint=True)) ** 2
    audio = audio.copy()
    audio[:length] *= ramp
    audio[-length:] *= ramp[::-1]
    return audio


def _word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]+(?:['’][A-Za-z]+)?", text))


def _split_comma_phrases(text: str) -> list[str]:
    """Split only safe internal comma boundaries into synthesis phrases.

    A comma is a phrase boundary only when there are at least two words on
    both sides. This leaves short address forms such as ``No, sir`` intact and
    avoids splitting the comma in common numeric forms such as ``1,000``.
    """

    boundaries: list[int] = []
    for match in re.finditer(",", text):
        index = match.start()
        if index > 0 and index + 1 < len(text) and text[index - 1].isdigit() and text[index + 1].isdigit():
            continue
        if _word_count(text[:index]) >= 2 and _word_count(text[index + 1 :]) >= 2:
            boundaries.append(index)

    if not boundaries:
        return [text]

    phrases: list[str] = []
    start = 0
    for index in boundaries:
        phrase = text[start:index].strip()
        if phrase:
            phrases.append(phrase)
        start = index + 1
    final_phrase = text[start:].strip()
    if final_phrase:
        phrases.append(final_phrase)
    return phrases or [text]


def _split_spelled_letters(text: str) -> list[str] | None:
    """Return individual dotted letters when the complete input is a letter run."""

    if not re.fullmatch(r"\s*(?:[A-Za-z]\.\s*){2,}", text):
        return None
    return re.findall(r"[A-Za-z]\.", text)


def time_stretch_preserving_pitch(audio: np.ndarray, rate: float) -> np.ndarray:
    """Change duration without resampling, pitch shifting, or formant shifting.

    ``librosa.effects.time_stretch`` uses a phase vocoder: it changes time
    scale while retaining spectral frequencies.  This is optional and bounded
    to 0.89--1.10 by ``PACE_RATES`` to minimize transient artifacts.
    """

    if np.isclose(rate, 1.0):
        return audio
    import librosa

    return librosa.effects.time_stretch(audio.astype(np.float32), rate=rate)


def render(
    model: Any,
    voice_state: dict,
    deliveries: Iterable[Delivery],
    *,
    time_stretch: bool = False,
    minimum_duration_seconds: float | None = None,
) -> np.ndarray:
    """Synthesize and join delivery units with text-led prosody and pauses.

    Audio time stretching is off by default. The renderer therefore preserves
    Pocket TTS's direct waveform for every line and only adds silence between
    turns. Enable it only after listening, as it can reduce clarity on short
    phrases even while preserving their pitch.
    """

    parts: list[np.ndarray] = []
    for delivery in deliveries:
        normalized_text = verbalize_formula(normalize_for_speech(delivery.text))
        formula_chunks = formula_speech_chunks(delivery.text)
        phrases = (
            formula_chunks
            or _split_spelled_letters(normalized_text)
            or _split_comma_phrases(normalized_text)
        )
        phrase_parts: list[np.ndarray] = []
        for index, phrase in enumerate(phrases):
            # Symbols are expanded in the text only. The generated audio is
            # otherwise left untouched apart from the existing join fades.
            cue_text = add_punctuation_cues(verbalize_symbols(phrase))
            raw = model.generate_audio(voice_state, cue_text).detach().cpu().numpy()
            spoken = (
                time_stretch_preserving_pitch(raw, PACE_RATES[delivery.pace])
                if time_stretch
                else raw
            )
            phrase_parts.append(_edge_fade(spoken, model.sample_rate))
            if index < len(phrases) - 1:
                phrase_parts.append(
                    np.zeros(round(model.sample_rate * COMMA_PAUSE_MS / 1000), dtype=np.float32)
                )
        # Fade the sentence as a whole too, so its outer joins remain click-free.
        parts.append(_edge_fade(np.concatenate(phrase_parts), model.sample_rate))
        parts.append(np.zeros(round(model.sample_rate * delivery.pause_after_ms / 1000), dtype=np.float32))
    if not parts:
        raise ValueError("At least one delivery is required.")
    audio = np.concatenate(parts)
    if minimum_duration_seconds is not None:
        minimum_samples = round(model.sample_rate * minimum_duration_seconds)
        if len(audio) < minimum_samples:
            # A silent tail is preferable to waveform stretching: it preserves
            # every spoken word and lets the final sentence resolve naturally.
            audio = np.concatenate((audio, np.zeros(minimum_samples - len(audio), dtype=np.float32)))
    return audio
