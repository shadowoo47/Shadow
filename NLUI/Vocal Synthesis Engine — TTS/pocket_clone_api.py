"""Pocket TTS voice cloning: the routes behind Power Up's clone wizard.

    GET  /api/tts/pocket/clone/status    what is done so far (WAV, model, voice)
    POST /api/tts/pocket/clone/upload    the reference recording (.wav only)
    GET  /api/tts/pocket/clone/access    can the gated cloning model be fetched?
    POST /api/tts/pocket/clone/download  start downloading the cloning model
    POST /api/tts/pocket/clone/clone     build the cloned voice (consent needed)

The reference WAV is saved in the project root under its own (sanitised)
name; an existing file with that name is never overwritten. The cloning
weights are the gated ``kyutai/pocket-tts`` checkpoint: they need a Hugging
Face token (``HF_TOKEN`` in .env.local, saved through /api/credentials) for an
account that accepted the model's licence. Refusals use the coded envelope
(``security.error_response``); the dashboard words each code itself
(Frontend/src/lib/errors.ts). The token is never returned.
"""

from __future__ import annotations

import io
import logging
import wave
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, UploadFile
from pydantic import BaseModel

import model_paths
import security
from tts_providers import registry
from tts_providers.base import ProviderError
from tts_providers.pocket_tts import CLONE_VOICE, PocketTTSProvider, safe_wav_name

log = logging.getLogger("shadow.pocket_clone")

router = APIRouter()

PROVIDER_ID = "pocket-tts"
CLONE_MODEL = "pocket-tts-clone"
#: Upload cap (the request body limit in security.py is a little higher).
MAX_WAV_BYTES = 25 * 1024 * 1024
MIN_SECONDS = 3.0
MAX_SECONDS = 600.0


class CloneError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra

    def response(self):
        return security.error_response(self.status, self.code, self.message, self.extra or None)


def _provider() -> PocketTTSProvider:
    provider = registry.get_provider(PROVIDER_ID)
    assert isinstance(provider, PocketTTSProvider)
    return provider


def wav_duration(data: bytes) -> float:
    """Seconds of audio in a WAV file, or raise ``CloneError`` (wav_invalid)."""
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise CloneError(415, "wav_invalid", "That file is not a WAV recording.")
    try:
        import soundfile

        info = soundfile.info(io.BytesIO(data))
        frames, rate = info.frames, info.samplerate
    except ImportError:
        try:
            with wave.open(io.BytesIO(data)) as handle:
                frames, rate = handle.getnframes(), handle.getframerate()
        except (wave.Error, EOFError) as error:
            raise CloneError(415, "wav_invalid", "That WAV file could not be read.") from error
    except Exception as error:  # soundfile.LibsndfileError and friends
        raise CloneError(415, "wav_invalid", "That WAV file could not be read.") from error
    if not rate or frames <= 0:
        raise CloneError(415, "wav_invalid", "That WAV file has no audio.")
    return frames / float(rate)


def _free_name(root: Path, name: str) -> str:
    """``name`` if unused in ``root``, else ``stem (2).wav``, ``stem (3).wav``..."""
    if not (root / name).exists():
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    for index in range(2, 1000):
        candidate = f"{stem} ({index}){suffix}"
        if not (root / candidate).exists():
            return candidate
    raise CloneError(409, "wav_name_taken", "Rename the recording and upload it again.")


def _reference_info(provider: PocketTTSProvider) -> dict[str, Any] | None:
    path = provider.clone_reference()
    if path is None:
        return None
    try:
        seconds = wav_duration(path.read_bytes())
    except CloneError:
        seconds = 0.0
    return {"name": path.name, "bytes": path.stat().st_size, "seconds": round(seconds, 1)}


def _download_progress() -> dict[str, Any] | None:
    entry = model_paths.get_download_progress().get(f"{PROVIDER_ID}/{CLONE_MODEL}")
    if not entry:
        return None
    # Never pass the raw error text on: the dashboard words the code.
    return {
        "status": entry.get("status"),
        "progress": entry.get("progress", 0),
        "code": entry.get("code") if entry.get("status") == "failed" else None,
    }


def clone_status() -> dict[str, Any]:
    provider = _provider()
    settings = provider.settings
    return {
        "package_installed": provider.is_ready,
        "reference": _reference_info(provider),
        "consent": settings.get("clone_consent") is True,
        "weights_installed": provider.clone_weights_path().is_file(),
        "token_saved": bool(model_paths.pocket_hf_token()),
        "voice_ready": provider.clone_ready(),
        "voice_active": provider.clone_ready()
        and str(settings.get("voice") or "") == CLONE_VOICE,
        "download": _download_progress(),
        "voice_id": CLONE_VOICE,
        "license_url": model_paths.POCKET_CLONE_REPO_URL,
    }


@router.get("/tts/pocket/clone/status")
def get_status() -> dict[str, Any]:
    return clone_status()


@router.post("/tts/pocket/clone/upload")
async def upload_reference(file: UploadFile = File(...)):
    try:
        name = safe_wav_name(Path(file.filename or "").name)
        if name is None:
            raise CloneError(415, "wav_required", "Upload a .wav file.")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_WAV_BYTES:
                raise CloneError(413, "wav_too_large", "The recording is larger than 25 MB.")
            chunks.append(chunk)
        data = b"".join(chunks)
        seconds = wav_duration(data)
        if seconds < MIN_SECONDS:
            raise CloneError(422, "wav_too_short", "The recording must be at least 3 seconds long.")
        if seconds > MAX_SECONDS:
            raise CloneError(422, "wav_too_long", "The recording must be under 10 minutes.")
        root = model_paths.PROJECT_ROOT
        current = _provider().clone_reference()
        # Re-uploading the current reference replaces it; any other file in
        # the project root with the same name is left untouched.
        if current is None or current.name != name:
            name = _free_name(root, name)
        target = root / name
        tmp = target.with_name(f".{name}.upload")
        tmp.write_bytes(data)
        tmp.replace(target)
        # A new recording needs a fresh confirmation before it is cloned.
        registry.save_provider_settings(PROVIDER_ID, {"clone_wav": name, "clone_consent": False})
        return {"ok": True, "reference": {"name": name, "bytes": len(data), "seconds": round(seconds, 1)}}
    except CloneError as exc:
        return exc.response()
    except OSError:
        log.exception("pocket clone: could not save the recording")
        return security.error_response(500, "save_failed", "Could not save the recording.")


@router.get("/tts/pocket/clone/access")
def get_access() -> dict[str, Any]:
    return model_paths.pocket_clone_access()


_ACCESS_ERRORS = {
    "needs_token": (409, "hf_token_required", "Add a Hugging Face token first."),
    "invalid_token": (409, "hf_token_invalid", "Hugging Face rejected the token."),
    "needs_license": (409, "hf_license_required", "Accept the model licence on Hugging Face first."),
    "network": (502, "hf_unreachable", "Hugging Face could not be reached."),
}


@router.post("/tts/pocket/clone/download")
def start_download():
    access = model_paths.pocket_clone_access()
    state = access.get("state")
    if state == "installed":
        return {"ok": True, "state": "installed"}
    if state in _ACCESS_ERRORS:
        status, code, message = _ACCESS_ERRORS[state]
        return security.error_response(status, code, message, {"license_url": access.get("license_url")})
    model_paths.download_model_async(PROVIDER_ID, CLONE_MODEL)
    return {"ok": True, "state": "downloading"}


class CloneBody(BaseModel):
    consent: bool = False
    #: Also make it Shadow's voice (Pocket TTS + the cloned voice).
    use: bool = True


@router.post("/tts/pocket/clone/clone")
def clone(body: CloneBody):
    try:
        if not body.consent:
            raise CloneError(422, "clone_consent_required", "Confirm you have permission to clone this voice.")
        provider = _provider()
        if not provider.is_ready:
            raise CloneError(409, "pocket_tts_missing", "The Pocket TTS package is not installed.")
        if provider.clone_reference() is None:
            raise CloneError(409, "clone_reference_missing", "Upload the recording first.")
        if not provider.clone_weights_path().is_file():
            raise CloneError(409, "clone_weights_missing", "Download the voice-cloning model first.")
        # Save first: saving drops the cached provider, and the voice built
        # below should stay loaded for the first reply.
        import tts_config

        before = tts_config.load_config()
        previous_voice = str(provider.settings.get("voice") or "")
        previous_default = before.get("default_provider")
        updates: dict[str, Any] = {"clone_consent": True}
        if body.use:
            updates["voice"] = CLONE_VOICE
        registry.save_provider_settings(PROVIDER_ID, updates, make_default=body.use)
        try:
            result = _provider().clone_voice()
        except Exception as error:
            log.warning("pocket clone failed: %s", type(error).__name__, exc_info=not isinstance(error, ProviderError))
            if body.use:  # put the previous voice back
                tts_config.update_provider(PROVIDER_ID, {"voice": previous_voice or None})
                if previous_default:
                    tts_config.set_default_provider(previous_default)
                registry.invalidate(PROVIDER_ID)
            raise CloneError(500, "clone_failed", "The voice could not be cloned.") from error
        return {"ok": True, **result, "status": clone_status()}
    except CloneError as exc:
        return exc.response()
