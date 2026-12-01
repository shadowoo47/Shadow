"""Reads and writes the project's ``config.json`` (non-sensitive settings).

The config says which providers exist, how they are configured (voices,
models, speed) and which one the interface should open with. It is created
with sensible defaults on first run, so a provider that needs no API key
works immediately and a provider that needs one simply reports that it is
unset.

API keys, endpoints and the system prompt are NOT stored here: they live in
``.env.local`` and are read through ``app_config``. ``save_config`` strips
anything credential-shaped before writing, so a secret can never land in
this (tracked) file again.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT.parent / "config.json"
if not CONFIG_PATH.is_file() and (ROOT / "config.json").is_file():
    CONFIG_PATH = ROOT / "config.json"
elif not CONFIG_PATH.is_file() and (ROOT / "tts_config.json").is_file():
    CONFIG_PATH = ROOT / "tts_config.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "default_provider": "edge-tts",
    "output_dir": "out",
    "open_browser": True,
    "providers": {
        "pocket-tts": {
            "voice": "pocket:stuart_bell",
        },
        "piper": {
            "model_dir": "voices/piper",
            "voice": "",
        },
        "edge-tts": {
            "voice": "en-US-GuyNeural",
            "speed": 1.0,
            "volume": 1.0,
        },
        "gemini": {
            "voice": "Charon",
            "model": "gemini-2.5-flash-preview-tts",
        },
        "elevenlabs": {
            "voice": "pNInz6obpgDQGcFmaJgB",
            "model": "eleven_multilingual_v2",
            "stability": 0.5,
            "similarity_boost": 0.75,
        },
    },
}


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """Recursively overlay stored values onto the defaults."""

    merged = dict(base)
    for key, value in overlay.items():
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            merged[key] = _deep_merge(current, value)
        else:
            merged[key] = value
    return merged


def ensure_config() -> dict[str, Any]:
    """Create the config file if it is missing, then return the live config."""

    if not CONFIG_PATH.is_file():
        save_config(DEFAULT_CONFIG)
    return load_config()


def load_config() -> dict[str, Any]:
    """Return the defaults merged with whatever the user has stored."""

    if not CONFIG_PATH.is_file():
        save_config(DEFAULT_CONFIG)
        return json.loads(json.dumps(DEFAULT_CONFIG))

    try:
        stored = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}

    return _deep_merge(DEFAULT_CONFIG, _strip_secrets(stored))


#: Keys that must never be persisted in config.json.
_SECRET_KEY_RE = re.compile(r"(?:^|[_-])(api[_-]?keys?|token|secret|password|credentials?)$", re.I)
#: Settings that are endpoints; endpoints come from .env.local.
_URL_KEYS = frozenset({"base_url", "api_url", "endpoint"})
#: Retired voice-cloning settings.
_RETIRED_KEYS = frozenset({"reference_wav", "voice_cache", "consent", "clone_name", "api_keys"})


def _strip_secrets(data: Any) -> Any:
    """Deep copy without credentials, endpoints or retired cloning fields."""

    if isinstance(data, dict):
        return {
            k: _strip_secrets(v)
            for k, v in data.items()
            if not (isinstance(k, str) and (_SECRET_KEY_RE.search(k) or k in _URL_KEYS or k in _RETIRED_KEYS))
        }
    if isinstance(data, list):
        return [_strip_secrets(v) for v in data]
    return data


def save_config(config: dict[str, Any]) -> None:
    """Write the config back (never with secrets or endpoints in it)."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(_strip_secrets(config), indent=2) + "\n", encoding="utf-8")


def update_provider(
    provider_id: str,
    updates: dict[str, Any],
    *,
    make_default: bool = False,
) -> dict[str, Any]:
    """Merge ``updates`` into one provider's settings and persist them."""

    config = load_config()
    providers = config.setdefault("providers", {})
    settings = providers.setdefault(provider_id, {})
    for key, value in updates.items():
        settings[key] = value
    if make_default:
        config["default_provider"] = provider_id
    save_config(config)
    return config


def set_default_provider(provider_id: str) -> dict[str, Any]:
    config = load_config()
    config["default_provider"] = provider_id
    save_config(config)
    return config


def resolve_path(value: str | Path) -> Path:
    """Resolve a config path against the NLUI root, not the working directory."""

    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else (ROOT / path)


def output_dir() -> Path:
    return resolve_path(load_config().get("output_dir", "out"))