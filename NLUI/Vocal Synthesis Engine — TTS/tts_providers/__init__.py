"""Voice Matrix TTS providers.

Every backend implements :class:`tts_providers.base.TTSProvider`. The
``registry`` module builds them from ``NLUI/tts_config.json``.
"""

from __future__ import annotations

from tts_providers.base import (
    ACCESS_FREE,
    ACCESS_FREE_LIMITS,
    ACCESS_PAID,
    REACH_OFFLINE,
    REACH_ONLINE,
    AudioResult,
    ProviderError,
    ProviderInfo,
    SetupField,
    TTSProvider,
    Voice,
)

__all__ = [
    "ACCESS_FREE",
    "ACCESS_FREE_LIMITS",
    "ACCESS_PAID",
    "REACH_OFFLINE",
    "REACH_ONLINE",
    "AudioResult",
    "ProviderError",
    "ProviderInfo",
    "SetupField",
    "TTSProvider",
    "Voice",
]