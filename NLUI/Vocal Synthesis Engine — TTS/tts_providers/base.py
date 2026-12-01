"""Shared contract for every TTS backend in the Voice Matrix.

A provider answers three questions: what it is (:class:`ProviderInfo`),
whether it can run right now (:meth:`TTSProvider.missing_requirement`), and how
to turn text into a mono float32 waveform (:meth:`TTSProvider.synthesize`).
``NLUI.py`` and the React interface only ever talk to this interface, so a new
backend is one module plus one line in ``registry.py``.
"""

from __future__ import annotations

import importlib.util
import os
from dataclasses import dataclass, field
from typing import Any

import numpy as np


# Billing shape, shown to the user as a chip.
ACCESS_FREE = "free"
ACCESS_FREE_LIMITS = "free_limits"
ACCESS_PAID = "paid"

# Where the audio is produced.
REACH_OFFLINE = "offline"
REACH_ONLINE = "online"

ACCESS_LABELS = {
    ACCESS_FREE: "free",
    ACCESS_FREE_LIMITS: "free limits",
    ACCESS_PAID: "paid",
}
REACH_LABELS = {
    REACH_OFFLINE: "offline",
    REACH_ONLINE: "online",
}

FIELD_TEXT = "text"
FIELD_SECRET = "secret"
FIELD_BOOL = "bool"


class ProviderError(RuntimeError):
    """A provider failure carrying a message meant to be shown to the user."""


@dataclass(frozen=True)
class SetupField:
    """One value the user may have to supply before a provider can run."""

    key: str
    label: str
    kind: str = FIELD_TEXT
    placeholder: str = ""
    help: str = ""
    env: str | None = None
    required: bool = True
    # Used verbatim when this field is what blocks the provider. A label alone
    # cannot carry an instruction, so fields that need one say it here.
    missing_text: str = ""

    def describe(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "kind": self.kind,
            "placeholder": self.placeholder,
            "help": self.help,
            "required": self.required,
        }


@dataclass(frozen=True)
class Voice:
    """One selectable voice for a provider."""

    id: str
    label: str
    language: str = ""
    gender: str = ""
    tone: str = ""
    #: False for catalog voices that still need a model download.
    installed: bool = True
    #: Offline providers: the model name the INSTALL button downloads.
    model: str = ""

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "language": self.language,
            "gender": self.gender,
            "tone": self.tone,
            "installed": self.installed,
            "model": self.model,
        }


@dataclass
class AudioResult:
    """Mono float32 samples plus the rate they were produced at."""

    waveform: np.ndarray
    sample_rate: int
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderInfo:
    """Static description of a backend: identity, labels, and setup needs."""

    id: str
    label: str
    reach: str
    access: str
    summary: str
    setup_fields: tuple[SetupField, ...] = ()
    tunable: tuple[str, ...] = ()
    limits_note: str = ""
    package: str | None = None
    module: str | None = None
    install_hint: str | None = None
    key_url: str | None = None

    @property
    def tags(self) -> list[str]:
        return [REACH_LABELS[self.reach], ACCESS_LABELS[self.access]]

    @property
    def requires_api_key(self) -> bool:
        return any(field.kind == FIELD_SECRET for field in self.setup_fields)

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "reach": self.reach,
            "access": self.access,
            "tags": self.tags,
            "summary": self.summary,
            "requiresApiKey": self.requires_api_key,
            "tunable": list(self.tunable),
            "limitsNote": self.limits_note,
            "keyUrl": self.key_url,
            "installHint": self.install_hint,
            "setupFields": [field.describe() for field in self.setup_fields],
        }


class TTSProvider:
    """Base class. Subclasses set ``info`` and implement ``synthesize``."""

    info: ProviderInfo

    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        self.settings: dict[str, Any] = dict(settings or {})

    # -- configuration ----------------------------------------------------
    def resolve_field(self, key: str) -> Any:
        """Return a setup value. Secrets come ONLY from the environment
        (.env.local); everything else may come from config.json."""

        for field in self.info.setup_fields:
            if field.key != key:
                continue
            if field.kind == FIELD_SECRET:
                import app_config

                return app_config.secret(field.env) if field.env else ""
            if field.env:
                env_value = os.environ.get(field.env, "").strip()
                if env_value:
                    return env_value
        return self.settings.get(key, "")

    @property
    def api_key(self) -> str:
        for field in self.info.setup_fields:
            if field.kind == FIELD_SECRET:
                return str(self.resolve_field(field.key) or "").strip()
        return ""

    # -- readiness --------------------------------------------------------
    def missing_requirement(self) -> str | None:
        """None when the provider can run; otherwise a short user-facing reason."""

        for field in self.info.setup_fields:
            if field.required and not self.resolve_field(field.key):
                return field.missing_text or f"{field.label} is not set."
        return self.missing_package() or self.extra_missing_requirement()

    def missing_package(self) -> str | None:
        if not self.info.module:
            return None
        if importlib.util.find_spec(self.info.module) is None:
            hint = self.info.install_hint or f"pip install {self.info.package or self.info.module}"
            return f"{self.info.label} is not installed. Run: {hint}"
        return None

    def extra_missing_requirement(self) -> str | None:
        """Hook for checks that are neither a setup field nor an import."""

        return None

    @property
    def is_ready(self) -> bool:
        return self.missing_requirement() is None

    # -- capability -------------------------------------------------------
    def voices(self) -> list[Voice]:
        """Selectable voices. Network providers may reach out for this list."""

        raise NotImplementedError

    def synthesize(self, text: str, voice: str | None = None, **options: Any) -> AudioResult:
        """Render ``text`` to mono float32 audio."""

        raise NotImplementedError

    # -- reporting --------------------------------------------------------
    def describe(self) -> dict[str, Any]:
        payload = self.info.describe()
        missing = self.missing_requirement()
        payload.update(
            {
                "ready": missing is None,
                "missing": missing,
                "settings": self.public_settings(),
            }
        )
        return payload

    def public_settings(self) -> dict[str, Any]:
        """Settings safe to send to the browser: secrets become booleans."""

        secret_keys = {f.key for f in self.info.setup_fields if f.kind == FIELD_SECRET}
        settings = {k: v for k, v in self.settings.items() if k not in secret_keys}
        for key in secret_keys:
            settings[key] = bool(self.resolve_field(key))
        return {
            key: value
            for key, value in settings.items()
        }