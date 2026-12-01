"""Pocket TTS: the local, offline speech engine that lives in NLUI.

This provider is a thin adapter over ``vocal_matrix.render`` so the interface
inherits exactly the engine's behaviour: text-led pacing, silence-based
breathing, optional pitch-preserving time stretch, and never any pitch or
formant modification. It speaks with the public model's predefined catalog
voices and, once set up in Power Up, one cloned voice ("pocket:clone") built
from the owner's WAV in the project root with the gated cloning weights. The
model and each voice state are loaded once and reused for the life of the
process.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from pathlib import Path
from typing import Any

import numpy as np

from tts_providers.base import (
    ACCESS_FREE,
    REACH_OFFLINE,
    AudioResult,
    ProviderError,
    ProviderInfo,
    SetupField,
    TTSProvider,
    Voice,
)

try:
    import model_paths
except Exception:  # pragma: no cover - only when the NLUI root is not on sys.path
    model_paths = None  # type: ignore[assignment]


PACE_CHOICES = ("urgent", "quick", "natural", "measured", "deliberate")
#: Catalog voice used when nothing is selected (a British male, to match the
#: butler persona's default edge-tts voice).
DEFAULT_VOICE = "pocket:stuart_bell"
#: The cloned voice (Power Up -> Pocket TTS -> Clone a voice).
CLONE_VOICE = "pocket:clone"
#: Older configs called the cloned voice "reference".
_CLONE_ALIASES = {CLONE_VOICE, "reference"}
CLONING_WEIGHTS = "cloning_model.safetensors"
_SAFE_WAV_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,99}\.wav$", re.IGNORECASE)
logger = logging.getLogger(__name__)


def _pocket_dir() -> Path:
    """Models/pockettts — with a fallback when model_paths is unavailable."""
    if model_paths is not None:
        return model_paths.TTS_POCKET_DIR
    return Path(__file__).resolve().parent.parent.parent.parent / "Models" / "pockettts"


def _project_root() -> Path:
    """The Shadow folder: where the clone reference WAV is kept."""
    if model_paths is not None:
        return model_paths.PROJECT_ROOT
    return Path(__file__).resolve().parent.parent.parent.parent


def safe_wav_name(name: str) -> str | None:
    """A plain ``*.wav`` file name for the project root, or None.

    No folders, no leading dot, letters/digits/space/._()- only.
    """
    name = (name or "").strip()
    if not name or name != Path(name).name or not _SAFE_WAV_NAME.match(name):
        return None
    return name


class PocketTTSProvider(TTSProvider):
    info = ProviderInfo(
        id="pocket-tts",
        label="Pocket TTS",
        reach=REACH_OFFLINE,
        access=ACCESS_FREE,
        summary="Natural offline voices from the public Pocket TTS model. Runs fully on this machine.",
        setup_fields=(
            SetupField(
                key="voice",
                label="Voice",
                placeholder=DEFAULT_VOICE,
                help='Default catalog voice, for example "pocket:alba" or "pocket:stuart_bell".',
                required=False,
            ),
        ),
        tunable=("pace", "pause_ms", "volume", "speed", "time_stretch"),
        limits_note="No limits: synthesis happens on this machine.",
        package="pocket-tts",
        module="pocket_tts",
        install_hint="pip install -r requirements.txt",
    )
    #: Saved by the clone wizard (pocket_clone_api.py), not shown as fields:
    #: the reference WAV's file name in the project root, and the owner's
    #: confirmation that they may clone that voice.
    EXTRA_SETTINGS = ("clone_wav", "clone_consent")

    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        super().__init__(settings)
        self._model: Any = None
        self._voice_states: dict[str, dict] = {}
        self._sample_rate: int | None = None
        self._weights: Path | None = None
        self._clone_digest: tuple[tuple[str, int, int], str] | None = None

    # Predefined voices shipped with the public Pocket-TTS model.
    # id "pocket:<name>" selects the voice in the chooser; genders follow the
    # VCTK / donation sources the package uses.
    _PREDEFINED_VOICES: tuple[tuple[str, str, str], ...] = (
        ("alba", "Female", "Warm / Conversational"),
        ("anna", "Female", "Clear / Natural"),
        ("caro_davy", "Female", "Soft / Friendly"),
        ("cosette", "Female", "Expressive / Theatrical"),
        ("eponine", "Female", "Bright / Energetic"),
        ("fantine", "Female", "Gentle / Warm"),
        ("jane", "Female", "Neutral / Balanced"),
        ("mary", "Female", "Mature / Composed"),
        ("eve", "Female", "Casual / Natural"),
        ("bill_boerst", "Male", "Deep / American"),
        ("charles", "Male", "Calm / Measured"),
        ("george", "Male", "Round / Friendly"),
        ("jean", "Male", "Bright / Young"),
        ("javert", "Male", "Dark / Dramatic"),
        ("marius", "Male", "Youthful / Lively"),
        ("michael", "Male", "Warm / American"),
        ("paul", "Male", "Even / Neutral"),
        ("peter_yearsley", "Male", "Casual / American"),
        ("stuart_bell", "Male", "Classic / British"),
        ("vera", "Custom", "Neutral"),
    )

    # -- readiness --------------------------------------------------------
    def extra_missing_requirement(self) -> str | None:
        # The predefined catalog voices need no extra files, so the provider
        # is ready as soon as the package imports.
        return None

    # -- voice cloning ----------------------------------------------------
    @staticmethod
    def clone_weights_path() -> Path:
        return _pocket_dir() / CLONING_WEIGHTS

    def clone_reference(self) -> Path | None:
        """The saved reference WAV in the project root, if it still exists."""
        name = safe_wav_name(str(self.settings.get("clone_wav") or ""))
        if name is None:
            return None
        path = _project_root() / name
        return path if path.is_file() else None

    def clone_ready(self) -> bool:
        return (
            self.clone_reference() is not None
            and self.clone_weights_path().is_file()
            and self.settings.get("clone_consent") is True
        )

    def _clone_state(self) -> dict:
        """Voice state for the cloned voice, cached on disk by WAV content."""
        reference = self.clone_reference()
        if reference is None:
            raise ProviderError("The reference recording is missing. Upload it again in Power Up.")
        if not self.clone_weights_path().is_file():
            raise ProviderError("The voice-cloning model is not installed yet.")
        st = reference.stat()
        stamp = (str(reference), st.st_size, st.st_mtime_ns)
        if self._clone_digest is None or self._clone_digest[0] != stamp:
            self._clone_digest = (stamp, hashlib.sha256(reference.read_bytes()).hexdigest()[:16])
        digest = self._clone_digest[1]
        key = f"{CLONE_VOICE}|{digest}"
        if key in self._voice_states:
            return self._voice_states[key]
        model = self._load_model()
        cache = _pocket_dir() / "voices" / f"clone-{digest}.safetensors"
        if cache.is_file():
            state = model.get_state_for_audio_prompt(str(cache))
        else:
            state = model.get_state_for_audio_prompt(str(reference))
            try:
                from pocket_tts import export_model_state

                cache.parent.mkdir(parents=True, exist_ok=True)
                export_model_state(state, cache)
            except Exception as error:  # the cache is only a speed-up
                logger.info("Pocket TTS: clone state not cached (%s)", type(error).__name__)
        self._voice_states[key] = state
        return state

    def voice_cache_tag(self, voice: str | None) -> str:
        """Render-cache key part: the reference WAV digest for the cloned voice."""
        if not voice:
            voice = str(self.resolve_field("voice") or "")
        if self._normalise_voice(voice) != CLONE_VOICE:
            return ""
        reference = self.clone_reference()
        if reference is None:
            return ""
        st = reference.stat()
        return f"{reference.name}:{st.st_size}:{st.st_mtime_ns}"

    def clone_voice(self) -> dict[str, str]:
        """Build the cloned voice now (so the first spoken reply is quick)."""
        if self.settings.get("clone_consent") is not True:
            raise ProviderError("Confirm you have permission to clone this voice.")
        self._clone_state()
        return {"voiceId": CLONE_VOICE, "label": "My cloned voice"}

    # -- lazy engine ------------------------------------------------------
    def _hf_env(self) -> None:
        """Keep the package's HF downloads inside the project folder.

        ``hf_hub_download`` honours HF_HUB_CACHE, so small voice-embedding
        files land in ``Models/pockettts/hf/`` instead of ``~/.cache``.
        """
        os.environ.setdefault("HF_HUB_CACHE", str(_pocket_dir() / "hf"))
        os.environ.setdefault("HF_HOME", str(_pocket_dir() / "hf-home"))

    def _local_config_yaml(self) -> Path | None:
        """Point the packaged Pocket-TTS config at the local model files.

        Reads the installed package's ``config/english_2026-09.yaml`` and
        rewrites its ``hf://`` weight/tokenizer URLs to the files in
        ``Models/pockettts/``. Returns
        ``None`` when the local weights are missing, so the caller falls
        back to the package's own (auto-)download path.
        """
        try:
            import pocket_tts
        except Exception:
            return None
        try:
            pkg_dir = Path(pocket_tts.__file__).resolve().parent
            config_dir = pkg_dir / "config"
            # Use the same default config the package itself loads (version
            # dependent: 3.1.0 ships english.yaml / english_2026-04.yaml,
            # newer releases ship english_2026-09.yaml).
            default_lang = "english"
            try:
                from pocket_tts.default_parameters import DEFAULT_LANGUAGE

                default_lang = str(DEFAULT_LANGUAGE)
            except Exception:
                pass
            candidates = [
                config_dir / f"{default_lang}.yaml",
                config_dir / "english.yaml",
                config_dir / "english_2026-04.yaml",
                config_dir / "english_2026-09.yaml",
            ]
            pkg_yaml = next((c for c in candidates if c.is_file()), None)
            if pkg_yaml is None:
                return None
            # The cloning checkpoint also speaks the catalog voices, so it is
            # preferred whenever it has been downloaded.
            model_w = self.clone_weights_path()
            if not model_w.is_file():
                model_w = _pocket_dir() / "model.safetensors"
            tok = _pocket_dir() / "tokenizer.model"
            if not model_w.is_file() or not tok.is_file():
                return None

            def quote(p: Path) -> str:
                return "'" + str(p).replace("'", "''") + "'"

            out_lines: list[str] = []
            for line in pkg_yaml.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if ": hf://" in stripped:
                    value = stripped.split("hf://", 1)[1]
                    file_part = value.split("@", 1)[0].rstrip("/")
                    if file_part.endswith("tokenizer.model"):
                        out_lines.append(f"{line.split(':', 1)[0]}: {quote(tok)}")
                    elif file_part.endswith(".safetensors"):
                        out_lines.append(f"{line.split(':', 1)[0]}: {quote(model_w)}")
                    else:
                        out_lines.append(line)
                else:
                    out_lines.append(line)
            local_yaml = _pocket_dir() / "local_english_2026-09.yaml"
            local_yaml.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
            return local_yaml
        except Exception:
            return None

    @staticmethod
    def _reassert_thread_budget() -> None:
        """pocket_tts calls torch.set_num_threads(1) AT IMPORT (measured in
        pocket_tts/models/tts_model.py) — silently strangling STT and every
        other engine on the machine. Re-assert Shadow's compute budget right
        after the import and before every render."""
        try:
            try:
                from resource_tuning import ensure_budget, pocket_extra_threads
            except ImportError:  # package-style layout
                from NLUI.resource_tuning import ensure_budget, pocket_extra_threads
            # +2 threads over the base budget (owner directive): realtime
            # synthesis gets the machine's headroom, cores-capped.
            ensure_budget(pocket_extra_threads())
        except Exception:
            pass

    def _load_model(self) -> Any:
        weights = self.clone_weights_path() if self.clone_weights_path().is_file() else None
        if self._model is not None and weights == self._weights:
            return self._model
        # First load, or the cloning weights just arrived: (re)load.
        self._model = None
        self._voice_states.clear()
        self._hf_env()
        from pocket_tts import TTSModel

        self._reassert_thread_budget()

        local_yaml = self._local_config_yaml()
        if local_yaml is not None:
            model = TTSModel.load_model(config=str(local_yaml))
        else:
            # No local weights yet: let the package download its own default
            # checkpoint (redirected into Models/pockettts/hf by _hf_env).
            model = TTSModel.load_model()
        self._model = model
        self._weights = weights
        self._sample_rate = int(model.sample_rate)
        return model

    def _normalise_voice(self, voice: str | None) -> str:
        """A catalog voice id ("pocket:<name>") or the cloned voice when it is
        set up; anything else falls back to the default."""
        voice = (voice or "").strip()
        if voice in _CLONE_ALIASES:
            return CLONE_VOICE if self.clone_ready() else DEFAULT_VOICE
        names = {name for name, _, _ in PocketTTSProvider._PREDEFINED_VOICES}
        if voice.startswith("pocket:") and voice[len("pocket:"):] in names:
            return voice
        return DEFAULT_VOICE

    def _voice_state_for(self, voice: str | None) -> dict:
        """Voice state for a catalog voice, cached for the process lifetime."""
        voice = self._normalise_voice(voice)
        if voice == CLONE_VOICE:
            return self._clone_state()
        if voice in self._voice_states:
            return self._voice_states[voice]
        from pocket_tts.utils.utils import download_if_necessary, get_predefined_voice

        prompt = get_predefined_voice("english", voice[len("pocket:"):])
        local_prompt = Path(download_if_necessary(prompt))
        state = self._load_model().get_state_for_audio_prompt(str(local_prompt))
        self._voice_states[voice] = state
        return state

    def warm_up(self) -> None:
        """Load the model ahead of the first request. Safe to call repeatedly."""

        if self.is_ready:
            try:
                self._load_model()
            except Exception as error:
                logger.warning("Pocket TTS warm-up failed: %s", error)

    # -- capability -------------------------------------------------------
    def voices(self) -> list[Voice]:
        """The cloned voice (when set up) and the public predefined catalog."""
        voices: list[Voice] = []
        if self.clone_ready():
            voices.append(Voice(id=CLONE_VOICE, label="My cloned voice", language="en", tone="Cloned"))
        for name, gender, tone in self._PREDEFINED_VOICES:
            voices.append(
                Voice(
                    id=f"pocket:{name}",
                    label=f"Pocket {name.replace('_', ' ').title()}",
                    language="en",
                    gender=gender,
                    tone=tone,
                )
            )
        return voices

    def synthesize(
        self,
        text: str,
        voice: str | None = None,
        *,
        pace: str = "natural",
        pause_ms: int = 260,
        volume: float = 2.0,
        speed: float = 1.0,
        time_stretch: bool = False,
        **_: Any,
    ) -> AudioResult:
        text = text.strip()
        if not text:
            raise ProviderError("Nothing to speak: the text is empty.")
        if pace not in PACE_CHOICES:
            pace = "natural"

        if not voice:
            voice = str(self.resolve_field("voice") or "").strip()
        voice = self._normalise_voice(voice)
        model = self._load_model()
        try:
            voice_state = self._voice_state_for(voice)
        except Exception as error:
            raise ProviderError(f"Pocket TTS could not load the '{voice}' voice: {error}") from error

        self._reassert_thread_budget()
        from vocal_matrix import Delivery, PACE_RATES, render, time_stretch_preserving_pitch

        delivery = Delivery(text, pace, max(0, min(3000, int(pause_ms))))
        try:
            audio = render(model, voice_state, [delivery], time_stretch=time_stretch)
        except Exception as error:
            raise ProviderError(f"Pocket TTS failed to render this line: {error}") from error
        sample_rate = self._sample_rate or int(model.sample_rate)

        # ``speed`` mirrors the dashboard slider: a pitch-preserving stretch
        # applied after the direct Pocket TTS waveform, never a resample.
        if not np.isclose(speed, 1.0):
            audio = time_stretch_preserving_pitch(audio, float(speed))
        if not np.isclose(volume, 1.0):
            audio = np.clip(audio * float(volume), -1.0, 1.0)

        return AudioResult(
            waveform=audio.astype(np.float32, copy=False),
            sample_rate=sample_rate,
            meta={
                "pace": pace,
                "paceRate": PACE_RATES[pace],
                "pauseMs": int(pause_ms),
                "volume": float(volume),
                "speed": float(speed),
                "timeStretch": bool(time_stretch),
            },
        )