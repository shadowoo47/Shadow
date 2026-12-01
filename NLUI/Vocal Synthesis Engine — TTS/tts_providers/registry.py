"""Builds every provider from ``NLUI/tts_config.json`` and caches the instances.

The registry is what ``NLUI.py`` asks for the provider list, for one provider
by id, and for the configured default. Instances are cached so a loaded
Pocket TTS model is not thrown away between requests; editing a provider's
settings drops that provider's instance so the next request rebuilds it.
"""

from __future__ import annotations

from typing import Any

from tts_config import load_config, save_config, update_provider
from tts_providers.base import TTSProvider
from tts_providers.edge_tts import EdgeTTSProvider
from tts_providers.elevenlabs import ElevenLabsProvider
from tts_providers.gemini import GeminiTTSProvider
from tts_providers.piper import PiperProvider
from tts_providers.pocket_tts import PocketTTSProvider


# Order matters: it is the order the interface lists providers in, offline
# first, then the keyless online services, then the keyed ones.
PROVIDER_CLASSES: tuple[type[TTSProvider], ...] = (
    PocketTTSProvider,
    PiperProvider,
    EdgeTTSProvider,
    GeminiTTSProvider,
    ElevenLabsProvider,
)

_INSTANCES: dict[str, TTSProvider] = {}


def provider_ids() -> list[str]:
    return [cls.info.id for cls in PROVIDER_CLASSES]


def _settings_for(provider_id: str, config: dict[str, Any]) -> dict[str, Any]:
    settings = config.get("providers", {}).get(provider_id, {})
    return dict(settings) if isinstance(settings, dict) else {}


def get_provider(provider_id: str) -> TTSProvider:
    """Return a live provider instance, building it on first use."""

    for cls in PROVIDER_CLASSES:
        if cls.info.id != provider_id:
            continue
        instance = _INSTANCES.get(provider_id)
        if instance is None:
            instance = cls(_settings_for(provider_id, load_config()))
            _INSTANCES[provider_id] = instance
        return instance
    raise KeyError(provider_id)


def default_provider_id() -> str:
    config = load_config()
    stored = str(config.get("default_provider") or "")
    if stored in provider_ids():
        return stored
    return provider_ids()[0]


def get_default_provider() -> TTSProvider:
    return get_provider(default_provider_id())


def list_providers() -> list[dict[str, Any]]:
    """Describe every provider, including whether it can run right now."""

    default_id = default_provider_id()
    described: list[dict[str, Any]] = []
    for cls in PROVIDER_CLASSES:
        payload = cls(_settings_for(cls.info.id, load_config())).describe()
        payload["isDefault"] = cls.info.id == default_id
        described.append(payload)
    return described


def save_provider_settings(
    provider_id: str,
    updates: dict[str, Any],
    *,
    make_default: bool = False,
) -> dict[str, Any]:
    """Persist settings for one provider and drop its cached instance.

    Fields the interface did not send are left alone. A secret sent as an
    empty string is ignored so saving a form never erases a stored key.
    Secret fields (API keys) are written to .env.local, never config.json;
    unknown fields are dropped.
    """

    import app_config
    from tts_providers.base import FIELD_SECRET

    cls = next((c for c in PROVIDER_CLASSES if c.info.id == provider_id), None)
    if cls is None:
        raise KeyError(provider_id)
    fields = {f.key: f for f in cls.info.setup_fields}
    allowed = (
        set(fields)
        | set(cls.info.tunable)
        | {"voice", "voice_id", "model", "online_enabled"}
        | set(getattr(cls, "EXTRA_SETTINGS", ()))
    )

    cleaned: dict[str, Any] = {}
    secrets: dict[str, str] = {}
    for key, value in updates.items():
        if key not in allowed:
            continue
        if isinstance(value, str):
            value = value.strip()
            if value == "":
                continue
            value = value[:500]
        field = fields.get(key)
        if field is not None and field.kind == FIELD_SECRET:
            if field.env and isinstance(value, str):
                secrets[field.env] = value
            continue
        cleaned[key] = value
    if secrets:
        app_config.save_secrets(secrets)

    config = update_provider(provider_id, cleaned, make_default=make_default)
    _INSTANCES.pop(provider_id, None)
    return config


def invalidate(provider_id: str | None = None) -> None:
    """Forget cached instances so the next request reloads them."""

    if provider_id is None:
        _INSTANCES.clear()
    else:
        _INSTANCES.pop(provider_id, None)


def warm_up() -> None:
    """Preload the default provider if it is an offline one.

    Called in a background thread at server start so the first click in the
    interface does not pay the model-loading cost.
    """

    try:
        provider = get_default_provider()
        warm = getattr(provider, "warm_up", None)
        if callable(warm):
            warm()
    except Exception:
        # Warming up is an optimisation; a failure here must never be fatal.
        pass


def config_snapshot() -> dict[str, Any]:
    return load_config()


def reset_config() -> None:
    """Rewrite the config from scratch and forget every cached provider."""

    from tts_config import DEFAULT_CONFIG

    save_config(DEFAULT_CONFIG)
    invalidate()