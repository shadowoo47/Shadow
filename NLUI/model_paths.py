"""Central Model Path Resolution and Lifecycle Management for NLUI/Shadow.

Ensures every STT and TTS model resides under the project-owned ``Models/``
directory rather than user-home caches, temporary directories, or package defaults.
Tracks real-time download progress in percentage for frontend UI status indicators.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Locate project root (containing NLUI/ — the Shadow project root)
_CURRENT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = _CURRENT_DIR.parent

# Flat, project-owned model store: ONE folder per model name, directly under
# Shadow/Models — never the user-home cache, never nested category folders.
# wishper    -> faster-whisper / openai-whisper (mic streaming + file transcription)
# serilo vad -> silero VAD weights
# pockettts  -> pocket-tts weights
# piper      -> piper ONNX voices
MODELS_ROOT = PROJECT_ROOT / "Models"
STT_WHISPER_DIR = MODELS_ROOT / "wishper"
STT_VAD_DIR = MODELS_ROOT / "serilo vad"
TTS_PIPER_DIR = MODELS_ROOT / "piper"
TTS_POCKET_DIR = MODELS_ROOT / "pockettts"
OCR_TESSDATA_DIR = MODELS_ROOT / "ocr-tesseract"  # tesseract language traineddata

#: Official Tesseract fast-data (tessdata_fast) repository — the project's
#: canonical source for OCR language files.
_TESSDATA_FAST_BASE = "https://github.com/tesseract-ocr/tessdata_fast/raw/main"

# Compatibility references (kept so older imports keep working)
HF_CACHE_DIR = Path(os.environ.get("HF_HOME") or (MODELS_ROOT / "huggingface"))
MODELS_DIR = MODELS_ROOT
STT_DIR = MODELS_ROOT
TTS_DIR = MODELS_ROOT
STT_REALTIMESTT_DIR = STT_WHISPER_DIR  # realtimestt reuses the whisper model folder
STT_SHERPA_DIR = MODELS_ROOT / "wishper"
TTS_VOICES_DIR = TTS_POCKET_DIR  # legacy name for the pockettts folder
STT_VOSK_DIR = MODELS_ROOT / "vosk"  # legacy compat only — Vosk was removed from the product

# Global progress tracking dict: key -> {"status": "downloading"|"completed"|"failed", "progress": int, "error": str|None}
_progress_lock = threading.Lock()
PROGRESS_MAP: dict[str, dict[str, Any]] = {}


def ensure_directories() -> None:
    """Ensure dedicated model directories exist cleanly without creating dummy files."""
    for d in (STT_WHISPER_DIR, STT_VAD_DIR, TTS_PIPER_DIR, TTS_POCKET_DIR, OCR_TESSDATA_DIR, MODELS_DIR):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass


ensure_directories()

# Known model registry for status reporting
KNOWN_MODELS: list[dict[str, Any]] = [
    {
        "provider": "piper",
        "category": "tts",
        "name": "en_US-lessac-medium",
        "description": "Piper US English medium quality neural voice",
        "size_estimate": "~63 MB",
        "files": ["en_US-lessac-medium.onnx", "en_US-lessac-medium.onnx.json"],
        "target_dir": TTS_PIPER_DIR,
        "urls": [
            "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx",
            "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json",
        ],
        "setup_instruction": 'Click Install or run: python -m model_paths --download piper en_US-lessac-medium',
    },
    {
        "provider": "whisper",
        "category": "stt",
        "name": "tiny.en",
        "description": "Whisper tiny English model (optimized int8 for low-latency partials)",
        "size_estimate": "~75 MB",
        "files": ["model.bin", "config.json", "vocabulary.txt"],
        "target_dir": STT_WHISPER_DIR / "tiny.en",
        "urls": [
            "https://huggingface.co/Systran/faster-whisper-tiny.en/resolve/main/model.bin",
            "https://huggingface.co/Systran/faster-whisper-tiny.en/resolve/main/config.json",
            "https://huggingface.co/Systran/faster-whisper-tiny.en/resolve/main/vocabulary.txt",
        ],
        "setup_instruction": 'Click Install or run: python -m model_paths --download whisper tiny.en',
    },
    {
        "provider": "realtimestt",
        "category": "stt",
        "name": "base.en",
        "description": "RealtimeSTT streaming speech recognition model (faster-whisper base.en)",
        "size_estimate": "~145 MB",
        "files": ["model.bin", "config.json", "vocabulary.txt"],
        "target_dir": STT_WHISPER_DIR / "base.en",
        "urls": [
            "https://huggingface.co/Systran/faster-whisper-base.en/resolve/main/model.bin",
            "https://huggingface.co/Systran/faster-whisper-base.en/resolve/main/config.json",
            "https://huggingface.co/Systran/faster-whisper-base.en/resolve/main/vocabulary.txt",
        ],
        "setup_instruction": 'Click Install or run: python -m model_paths --download realtimestt base.en',
    },
    {
        "provider": "whisper-file",
        "category": "stt",
        "name": "base.en",
        "description": "OpenAI Whisper base.en — transcribes audio files attached to the chat (openai/whisper)",
        "size_estimate": "~145 MB",
        "files": ["base.en.pt"],
        "target_dir": STT_WHISPER_DIR,
        "urls": [
            "https://openaipublic.azureedge.net/main/whisper/models/ed3a0b6b1c0edf879ad9b11b1af5a0e6ab5db9205f891f668f8b0e6c6326e34e/base.pt",
        ],
        "setup_instruction": "Click Install or run: python -m model_paths --download whisper-file base.en (also auto-downloads on first use)",
    },
    {
        "provider": "vad",
        "category": "stt",
        "name": "silero-vad",
        "description": "Silero VAD weights (silero_vad.onnx) — voice-activity / turn detection for the microphone",
        "size_estimate": "~2.2 MB",
        "files": ["silero_vad.onnx"],
        "target_dir": STT_VAD_DIR,
        "urls": [
            "https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/data/silero_vad.onnx",
        ],
        "setup_instruction": "Click Install or run: python -m model_paths --download vad silero-vad",
    },
    {
        "provider": "pocket-tts",
        "category": "tts",
        "name": "pocket-tts-v1",
        "description": "Pocket TTS 100M English weights + tokenizer (public kyutai/pocket-tts-without-voice-cloning)",
        "size_estimate": "~150 MB",
        "files": ["model.safetensors", "tokenizer.model"],
        "target_dir": TTS_POCKET_DIR,
        "urls": [
            "https://huggingface.co/kyutai/pocket-tts-without-voice-cloning/resolve/e7205b6ee50e654a5ea19f0e9df2b0813b05e921/languages/english_2026-09/model.safetensors",
            "https://huggingface.co/kyutai/pocket-tts-without-voice-cloning/resolve/e7205b6ee50e654a5ea19f0e9df2b0813b05e921/languages/english_2026-09/tokenizer.model",
        ],
        "setup_instruction": "Click Install or run: python -m model_paths --download pocket-tts pocket-tts-v1",
    },
    {
        "provider": "pocket-tts",
        "category": "tts",
        "name": "pocket-tts-clone",
        "description": "Optional: Pocket TTS voice-cloning weights (gated kyutai/pocket-tts: needs a Hugging Face token whose account accepted the licence)",
        "size_estimate": "~150 MB",
        "files": ["cloning_model.safetensors"],
        "target_dir": TTS_POCKET_DIR,
        "urls": [
            "https://huggingface.co/kyutai/pocket-tts/resolve/983151f13aaeab1b13c1e5e3c2c383d49a9edf3f/languages/english_2026-09/model.safetensors",
        ],
        "setup_instruction": "Use Power Up → TTS → Pocket-TTS → Clone a voice (it asks for the Hugging Face token and licence)",
    },
    {
        "provider": "piper",
        "category": "tts",
        "name": "en_US-amy-medium",
        "description": "Piper US English medium quality neural voice (Female)",
        "size_estimate": "~63 MB",
        "files": ["en_US-amy-medium.onnx", "en_US-amy-medium.onnx.json"],
        "target_dir": TTS_PIPER_DIR,
        "urls": [
            "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/amy/medium/en_US-amy-medium.onnx",
            "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/amy/medium/en_US-amy-medium.onnx.json",
        ],
        "setup_instruction": "Click Install or run: python -m model_paths --download piper en_US-amy-medium",
    },
    {
        "provider": "piper",
        "category": "tts",
        "name": "en_GB-alba-medium",
        "description": "Piper British English medium quality neural voice (Female)",
        "size_estimate": "~63 MB",
        "files": ["en_GB-alba-medium.onnx", "en_GB-alba-medium.onnx.json"],
        "target_dir": TTS_PIPER_DIR,
        "urls": [
            "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alba/medium/en_GB-alba-medium.onnx",
            "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alba/medium/en_GB-alba-medium.onnx.json",
        ],
        "setup_instruction": "Click Install or run: python -m model_paths --download piper en_GB-alba-medium",
    },
    {
        "provider": "piper",
        "category": "tts",
        "name": "en_US-joe-medium",
        "description": "Piper US English medium quality neural voice (Male)",
        "size_estimate": "~63 MB",
        "files": ["en_US-joe-medium.onnx", "en_US-joe-medium.onnx.json"],
        "target_dir": TTS_PIPER_DIR,
        "urls": [
            "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/joe/medium/en_US-joe-medium.onnx",
            "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/joe/medium/en_US-joe-medium.onnx.json",
        ],
        "setup_instruction": "Click Install or run: python -m model_paths --download piper en_US-joe-medium",
    },
    {
        "provider": "edge-tts",
        "category": "tts",
        "name": "cloud-neural",
        "description": "Cloud neural voice synthesis (no local model binary required)",
        "size_estimate": "0 MB (Cloud)",
        "files": [],
        "target_dir": TTS_DIR,
        "setup_instruction": "Online service ready by default.",
    },
    # Tesseract OCR language data (Tools/OCR). Official tessdata_fast files.
    # The OCR tool itself never downloads; these entries feed the central
    # downloader + the existing Yes/No size-confirmation modal.
    {
        "provider": "tesseract",
        "category": "ocr",
        "name": "eng",
        "description": "Tesseract English language data (eng.traineddata, tessdata_fast)",
        "size_estimate": "~4.4 MB",
        "files": ["eng.traineddata"],
        "target_dir": OCR_TESSDATA_DIR,
        "urls": [f"{_TESSDATA_FAST_BASE}/eng.traineddata"],
        "setup_instruction": "Click Install (the OCR model dialog) or run: python -m model_paths --download tesseract eng",
    },
    {
        "provider": "tesseract",
        "category": "ocr",
        "name": "deu",
        "description": "Tesseract German language data (deu.traineddata, tessdata_fast)",
        "size_estimate": "~3.8 MB",
        "files": ["deu.traineddata"],
        "target_dir": OCR_TESSDATA_DIR,
        "urls": [f"{_TESSDATA_FAST_BASE}/deu.traineddata"],
        "setup_instruction": "Click Install (the OCR model dialog) or run: python -m model_paths --download tesseract deu",
    },
    {
        "provider": "tesseract",
        "category": "ocr",
        "name": "fra",
        "description": "Tesseract French language data (fra.traineddata, tessdata_fast)",
        "size_estimate": "~3.7 MB",
        "files": ["fra.traineddata"],
        "target_dir": OCR_TESSDATA_DIR,
        "urls": [f"{_TESSDATA_FAST_BASE}/fra.traineddata"],
        "setup_instruction": "Click Install (the OCR model dialog) or run: python -m model_paths --download tesseract fra",
    },
    {
        "provider": "tesseract",
        "category": "ocr",
        "name": "spa",
        "description": "Tesseract Spanish language data (spa.traineddata, tessdata_fast)",
        "size_estimate": "~3.6 MB",
        "files": ["spa.traineddata"],
        "target_dir": OCR_TESSDATA_DIR,
        "urls": [f"{_TESSDATA_FAST_BASE}/spa.traineddata"],
        "setup_instruction": "Click Install (the OCR model dialog) or run: python -m model_paths --download tesseract spa",
    },
]


def get_download_progress() -> dict[str, dict[str, Any]]:
    """Return live snapshot of model download progress for all offline models."""
    with _progress_lock:
        defaults = {
            "piper": {"status": "idle", "progress": 0, "message": ""},
            "whisper": {"status": "idle", "progress": 0, "message": ""},
            "whisper-file": {"status": "idle", "progress": 0, "message": ""},
            "realtimestt": {"status": "idle", "progress": 0, "message": ""},
            "pocket-tts": {"status": "idle", "progress": 0, "message": ""},
            "vad": {"status": "idle", "progress": 0, "message": ""},
        }
        for k, v in defaults.items():
            if k not in PROGRESS_MAP:
                PROGRESS_MAP[k] = v.copy()
        return dict(PROGRESS_MAP)


def get_model_status() -> list[dict[str, Any]]:
    """Inspect and report the status of all registered models."""
    ensure_directories()
    statuses: list[dict[str, Any]] = []

    for entry in KNOWN_MODELS:
        name = entry["name"]
        provider = entry["provider"]
        target = entry["target_dir"]

        if provider == "edge-tts":
            statuses.append({
                "name": name,
                "provider": provider,
                "category": entry["category"],
                "description": entry["description"],
                "installed": True,
                "ready": True,
                "local_path": "online/remote",
                "instruction": entry["setup_instruction"],
            })
            continue

        if provider == "whisper-file":
            # openai/whisper stores base.en.pt flat in Models/wishper
            installed = (target / f"{name}.pt").exists()
        elif provider in ("whisper", "faster-whisper", "realtimestt"):
            installed = (
                (target / "model.bin").exists()
                or any(target.glob("**/model.bin"))
                or (target.is_dir() and any((target / "snapshots").glob("**/model.bin") if (target / "snapshots").is_dir() else []))
            )
        elif provider == "pocket-tts":
            # The model is "installed" when its real weights exist: the public
            # model for pocket-tts-v1, the gated cloning weights for the clone
            # entry. The reference WAV (project root) never counts.
            weights = "cloning_model.safetensors" if name.startswith("pocket-tts-clone") else "model.safetensors"
            installed = (target / weights).exists()
        elif not entry["files"]:
            installed = target.is_dir() and any(target.iterdir())
        else:
            if target.is_dir():
                installed = all((target / f).exists() for f in entry["files"])
            else:
                installed = False

        # Check live progress
        prog_key = f"{provider}/{name}"
        with _progress_lock:
            prog_info = PROGRESS_MAP.get(prog_key)

        statuses.append({
            "name": name,
            "provider": provider,
            "category": entry["category"],
            "description": entry["description"],
            "size_estimate": entry.get("size_estimate", ""),
            "installed": installed,
            "ready": installed,
            "local_path": str(target),
            "instruction": entry["setup_instruction"] if not installed else "Ready",
            "progress": prog_info.get("progress", 0) if prog_info else (100 if installed else 0),
            "status": prog_info.get("status", "completed" if installed else "idle") if prog_info else ("completed" if installed else "idle"),
        })

    # Also detect custom Piper voices in TTS_PIPER_DIR
    if TTS_PIPER_DIR.is_dir():
        for extra in TTS_PIPER_DIR.glob("*.onnx"):
            if not any(s["name"] == extra.stem for s in statuses):
                statuses.append({
                    "name": extra.stem,
                    "provider": "piper",
                    "category": "tts",
                    "description": f"Custom Piper voice model: {extra.name}",
                    "installed": True,
                    "ready": True,
                    "local_path": str(extra),
                    "instruction": "Ready",
                    "progress": 100,
                    "status": "completed",
                })

    return statuses


def _download_url_with_progress(
    url: str,
    dest_path: Path,
    progress_key: str,
    file_weight: float = 1.0,
    base_progress: float = 0.0,
    headers: dict[str, str] | None = None,
    retries: int = 3,
) -> None:
    """Download ``url`` to ``dest_path`` with live progress, retries and resume.

    Home connections drop large downloads mid-stream (the classic "starts,
    dies at 1%" failure). Each attempt resumes from the bytes already on disk
    via an HTTP ``Range`` request, and the finished file is verified against
    the server's Content-Length. After the final failed attempt the partial
    file is removed so the model status never lies about an install.
    """
    import time
    import urllib.error

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    hdrs = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    if headers:
        hdrs.update(headers)
    # A bearer token goes to the first host only: urllib would otherwise copy
    # it onto the redirect to Hugging Face's pre-signed CDN URL.
    auth = hdrs.pop("Authorization", None)

    def _request(h: dict[str, str]) -> "urllib.request.Request":
        req = urllib.request.Request(url, headers=h)
        if auth:
            req.add_unredirected_header("Authorization", auth)
        return req

    last_err: Exception | None = None
    expected_total = 0
    for attempt in range(1, retries + 1):
        try:
            existing = dest_path.stat().st_size if dest_path.exists() else 0
            req_headers = dict(hdrs)
            use_range = existing > 0
            if use_range:
                req_headers["Range"] = f"bytes={existing}-"
            try:
                resp_ctx = urllib.request.urlopen(
                    _request(req_headers), timeout=60
                )
            except urllib.error.HTTPError as http_err:
                if http_err.code == 416 and use_range:
                    # The file on disk is already complete (or the server
                    # ignores ranges) — start a fresh full download.
                    existing = 0
                    req_headers = dict(hdrs)
                    resp_ctx = urllib.request.urlopen(
                        _request(req_headers), timeout=60
                    )
                else:
                    raise
            with resp_ctx as resp:
                status = getattr(resp, "status", 200)
                part_len = int(resp.headers.get("Content-Length") or 0)
                if status == 206:
                    total = existing + part_len
                    mode = "ab"
                    downloaded = existing
                else:
                    total = part_len
                    downloaded = 0
                    mode = "wb"
                expected_total = total
                chunk_size = 64 * 1024
                with dest_path.open(mode) as f_out:
                    while True:
                        chunk = resp.read(chunk_size)
                        if not chunk:
                            break
                        f_out.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = int(base_progress + (downloaded / total) * file_weight * 100)
                            prog_info = {
                                "status": "downloading",
                                "progress": min(99, max(1, pct)),
                                "downloaded_bytes": downloaded,
                                "total_bytes": total,
                            }
                            with _progress_lock:
                                PROGRESS_MAP[progress_key] = prog_info
                                if "/" in progress_key:
                                    provider_part = progress_key.split("/")[0]
                                    PROGRESS_MAP[provider_part] = prog_info
            # Verify what actually landed on disk.
            if total > 0 and dest_path.stat().st_size != total:
                raise IOError(
                    f"incomplete download: {dest_path.stat().st_size}/{total} bytes "
                    "(connection interrupted — will resume)"
                )
            return
        except Exception as exc:  # noqa: BLE001 — surface the real error upward
            last_err = exc
            logger.warning(
                "Download attempt %d/%d failed for %s: %s", attempt, retries, url, exc
            )
            if attempt < retries:
                time.sleep(min(6.0, 1.5 * attempt))

    # Final failure: keep the partial on NETWORK-class errors so the next
    # attempt resumes from it (real machine: internet blip threw away 112 MB
    # of a 219 MB pocket-tts model). Only a completed-but-wrong download is
    # deleted — that file can never be trusted.
    err_text = str(last_err or "").lower()
    network_class = any(
        marker in err_text
        for marker in ("getaddrinfo", "temporary failure", "unreachable", "timed out",
                       "timeout", "connection", "incomplete download", "interrupted",
                       "name or service", "network")
    )
    completed_full = False
    try:
        if dest_path.exists() and expected_total > 0 and not network_class:
            completed_full = dest_path.stat().st_size == expected_total
    except OSError:
        pass
    if not network_class or completed_full:
        try:
            if dest_path.exists():
                dest_path.unlink()
        except OSError:
            pass
    else:
        have = dest_path.stat().st_size if dest_path.exists() else 0
        logger.warning(
            "Keeping %.1f MB of %s for resume when the network returns",
            have / 1e6, dest_path.name,
        )
    assert last_err is not None
    if network_class:
        have = dest_path.stat().st_size if dest_path.exists() else 0
        raise IOError(
            f"{last_err} — network appears down; {have/1e6:.1f} MB kept and the "
            "download will RESUME from there once you're back online"
        ) from last_err
    raise last_err


def _piper_voice_url_base(voice_name: str) -> str:
    """Map a voice id like ``en_US-amy-medium`` to its rhasspy/piper-voices path
    (``en/en_US/amy/medium``). Works for any en_US/en_GB/<name>/<quality> id."""
    parts = voice_name.split("-")
    if len(parts) >= 3:
        territory, name, quality = parts[0], parts[1], parts[2]
    else:
        territory, name, quality = "en_US", parts[0] if parts else "lessac", "medium"
    lang = territory.split("_")[0]
    return f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{lang}/{territory}/{name}/{quality}"


def download_piper_voice(voice_name: str = "en_US-lessac-medium") -> dict[str, Any]:
    """Download a Piper ONNX voice directly to Models/piper/ with live progress."""
    ensure_directories()
    progress_key = f"piper/{voice_name}"
    init_data = {"status": "downloading", "progress": 1}
    with _progress_lock:
        PROGRESS_MAP[progress_key] = init_data
        PROGRESS_MAP["piper"] = init_data

    base_url = _piper_voice_url_base(voice_name)
    files = [
        (f"{voice_name}.onnx.json", 0.05, 0.0),
        (f"{voice_name}.onnx", 0.95, 5.0),
    ]

    try:
        for fname, weight, base_pct in files:
            dest = TTS_PIPER_DIR / fname
            url = f"{base_url}/{fname}"
            logger.info("Downloading %s to %s...", url, dest)
            _download_url_with_progress(url, dest, progress_key, file_weight=weight, base_progress=base_pct)

        done_data = {"status": "completed", "progress": 100}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = done_data
            PROGRESS_MAP["piper"] = done_data

        return {"success": True, "provider": "piper", "model": voice_name}
    except Exception as exc:
        logger.exception("Error downloading piper voice %s", voice_name)
        err_data = {"status": "failed", "progress": 0, "error": str(exc)}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = err_data
            PROGRESS_MAP["piper"] = err_data
        return {"success": False, "error": str(exc), "provider": "piper", "model": voice_name}


def download_whisper_model(model_name: str = "tiny.en", provider: str = "whisper") -> dict[str, Any]:
    """Download a Whisper model into Models/stt/whisper/<model_name> with live progress."""
    ensure_directories()
    progress_key = f"{provider}/{model_name}"
    init_data = {"status": "downloading", "progress": 1}
    with _progress_lock:
        PROGRESS_MAP[progress_key] = init_data
        PROGRESS_MAP[provider] = init_data

    dest_dir = STT_WHISPER_DIR / model_name
    dest_dir.mkdir(parents=True, exist_ok=True)

    repo_map = {
        "tiny.en": "Systran/faster-whisper-tiny.en",
        "base.en": "Systran/faster-whisper-base.en",
    }
    repo = repo_map.get(model_name, f"Systran/faster-whisper-{model_name}")

    files = [
        ("config.json", 0.05, 0.0),
        ("tokenizer.json", 0.05, 5.0),
        ("vocabulary.txt", 0.05, 10.0),
        ("model.bin", 0.85, 15.0),
    ]

    try:
        for fname, weight, base_pct in files:
            url = f"https://huggingface.co/{repo}/resolve/main/{fname}"
            dest = dest_dir / fname
            _download_url_with_progress(url, dest, progress_key, file_weight=weight, base_progress=base_pct)

        done_data = {"status": "completed", "progress": 100}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = done_data
            PROGRESS_MAP[provider] = done_data

        return {"success": True, "provider": provider, "model": model_name, "path": str(dest_dir)}
    except Exception as exc:
        logger.exception("Error downloading whisper model %s", model_name)
        err_data = {"status": "failed", "progress": 0, "error": str(exc)}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = err_data
            PROGRESS_MAP[provider] = err_data
        return {"success": False, "error": str(exc), "provider": provider, "model": model_name}


# Pocket-TTS weights (pinned revision of the public kyutai repo).
# NOTE: these are the LATEST (main-branch) URLs, used only when the installed
# pocket-tts package cannot be inspected. When the package IS installed,
# ``_pocket_package_weights()`` reads the exact pinned URLs from its own
# config so the downloaded files always match the installed version.
_POCKET_PUBLIC_REV = "e7205b6ee50e654a5ea19f0e9df2b0813b05e921"
_POCKET_CLONE_REV = "983151f13aaeab1b13c1e5e3c2c383d49a9edf3f"
#: The gated repository whose licence must be accepted before cloning.
POCKET_CLONE_REPO_URL = "https://huggingface.co/kyutai/pocket-tts"
_POCKET_LANG = "languages/english_2026-09"


def _hf_url(hf_path: str) -> str:
    """Convert ``hf://owner/repo/path@revision`` to a public resolve URL."""
    s = hf_path.removeprefix("hf://")
    parts = s.split("/")
    if len(parts) < 3:
        return hf_path  # not a well-formed hf:// path — caller will fail loudly
    repo = "/".join(parts[:2])  # repo ids contain a slash (owner/name)
    path = "/".join(parts[2:])
    path, _, rev = path.partition("@")
    return f"https://huggingface.co/{repo}/resolve/{rev or 'main'}/{path}"


def _pocket_package_weights() -> dict[str, str] | None:
    """Read the installed pocket-tts package's default English config and
    return its exact weight/tokenizer URLs:

        {"model": <public url>, "tokenizer": <url>, "clone": <gated cloning url | None>}

    Returns ``None`` when the package (or its config) is unavailable, so the
    caller falls back to the latest pinned URLs. This keeps the download in
    sync with whatever pocket-tts version is installed (e.g. 3.1.0 ships the
    ``languages/english`` checkpoint, not ``english_2026-09``).
    """
    try:
        import importlib.util
        import re as _re

        if importlib.util.find_spec("pocket_tts") is None:
            return None
        import pocket_tts

        cfg_dir = Path(pocket_tts.__file__).resolve().parent / "config"
        default_lang = "english"
        try:
            from pocket_tts.default_parameters import DEFAULT_LANGUAGE

            default_lang = str(DEFAULT_LANGUAGE)
        except Exception:
            pass
        candidates = [
            cfg_dir / f"{default_lang}.yaml",
            cfg_dir / "english.yaml",
            cfg_dir / "english_2026-04.yaml",
            cfg_dir / "english_2026-09.yaml",
        ]
        cfg_file = next((c for c in candidates if c.is_file()), None)
        if cfg_file is None:
            return None
        text = cfg_file.read_text(encoding="utf-8")
        pub_m = _re.search(r"^weights_path_without_voice_cloning:\s*(hf://\S+)", text, _re.M)
        tok_m = _re.search(r"^(\s*)tokenizer_path:\s*(hf://\S+)", text, _re.M)
        clone_m = _re.search(r"^weights_path:\s*(hf://\S+)", text, _re.M)
        if not pub_m or not tok_m:
            return None
        return {
            "model": _hf_url(pub_m.group(1)),
            "tokenizer": _hf_url(tok_m.group(2)),
            "clone": _hf_url(clone_m.group(1)) if clone_m else None,
        }
    except Exception:
        return None


def pocket_hf_token() -> str:
    """Hugging Face token for the gated cloning weights (HF_TOKEN in .env.local)."""
    try:
        import app_config

        return app_config.secret("HF_TOKEN") or app_config.secret("HUGGINGFACE_HUB_TOKEN")
    except Exception:
        return (os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACE_HUB_TOKEN") or "").strip()


def pocket_clone_url() -> str:
    pkg = _pocket_package_weights()
    if pkg and pkg.get("clone"):
        return pkg["clone"]
    return f"{POCKET_CLONE_REPO_URL}/resolve/{_POCKET_CLONE_REV}/{_POCKET_LANG}/model.safetensors"


def pocket_clone_access(timeout: float = 10.0) -> dict[str, Any]:
    """Can this machine download the gated cloning weights right now?

    ``state`` is one of:
      * ``installed``     — the weights are already in Models/pockettts/;
      * ``ok``            — the token works and the licence is accepted;
      * ``needs_token``   — no Hugging Face token saved yet;
      * ``invalid_token`` — Hugging Face rejected the token;
      * ``needs_license`` — the token is fine but the account has not accepted
                            the kyutai/pocket-tts licence (gated repository);
      * ``network``       — Hugging Face could not be reached.
    Never returns or logs the token.
    """
    result: dict[str, Any] = {"license_url": POCKET_CLONE_REPO_URL}
    if (TTS_POCKET_DIR / "cloning_model.safetensors").is_file():
        return {**result, "state": "installed"}
    token = pocket_hf_token()
    if not token:
        return {**result, "state": "needs_token"}
    import httpx

    headers = {"Authorization": f"Bearer {token}", "User-Agent": "Shadow/1.0"}
    try:
        who = httpx.get("https://huggingface.co/api/whoami-v2", headers=headers, timeout=timeout)
        if who.status_code == 401:
            return {**result, "state": "invalid_token"}
        probe = httpx.head(pocket_clone_url(), headers=headers, timeout=timeout, follow_redirects=False)
    except httpx.HTTPError:
        return {**result, "state": "network"}
    if probe.status_code in (200, 301, 302, 303, 307, 308):
        return {**result, "state": "ok"}
    if probe.status_code == 401:
        return {**result, "state": "invalid_token"}
    if probe.status_code == 403:
        return {**result, "state": "needs_license"}
    return {**result, "state": "network"}


def _describe_pocket_download_error(exc: Exception, clone_mode: bool) -> tuple[str, str]:
    """(code, message) for a failed download (401/403 on the gated repo)."""
    import urllib.error

    status = exc.code if isinstance(exc, urllib.error.HTTPError) else 0
    if clone_mode and status == 403:
        return ("hf_license_required",
                "The kyutai/pocket-tts repository is gated and this Hugging Face account has not accepted "
                f"its licence yet. Open {POCKET_CLONE_REPO_URL}, sign in, accept the terms, then try again.")
    if clone_mode and status == 401:
        return "hf_token_invalid", "Hugging Face rejected the token. Create a new Read token and paste it again."
    return "download_failed", str(exc)


def download_pocket_tts_model(model_name: str = "pocket-tts-v1") -> dict[str, Any]:
    """Download Pocket-TTS weights into Shadow/Models/pockettts/ with live progress.

    ``pocket-tts-v1`` (default): the public model.safetensors + tokenizer.model
    from kyutai/pocket-tts-without-voice-cloning — no account needed.
    ``pocket-tts-clone``: the gated voice-cloning weights; needs HF_TOKEN (saved
    from Power Up) for an account that accepted the kyutai/pocket-tts licence.
    """
    ensure_directories()
    progress_key = f"pocket-tts/{model_name}"
    init_data = {"status": "downloading", "progress": 1}
    with _progress_lock:
        PROGRESS_MAP[progress_key] = init_data
        PROGRESS_MAP["pocket-tts"] = init_data

    dest_dir = TTS_POCKET_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)

    # Version-adaptive URLs: prefer the installed package's own pinned
    # checkpoints; fall back to the latest public URLs.
    pkg = _pocket_package_weights()
    public_model_url = (
        pkg["model"]
        if pkg
        else f"https://huggingface.co/kyutai/pocket-tts-without-voice-cloning/resolve/{_POCKET_PUBLIC_REV}/{_POCKET_LANG}/model.safetensors"
    )
    tokenizer_url = (
        pkg["tokenizer"]
        if pkg
        else f"https://huggingface.co/kyutai/pocket-tts-without-voice-cloning/resolve/{_POCKET_PUBLIC_REV}/{_POCKET_LANG}/tokenizer.model"
    )
    clone_mode = model_name.startswith("pocket-tts-clone")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    if clone_mode:
        token = pocket_hf_token()
        if not token:
            err = "Voice cloning needs a Hugging Face token. Add it in the Pocket-TTS clone wizard."
            err_data = {"status": "failed", "progress": 0, "error": err, "code": "hf_token_required"}
            with _progress_lock:
                PROGRESS_MAP[progress_key] = err_data
                PROGRESS_MAP["pocket-tts"] = err_data
            return {"success": False, "error": err, "provider": "pocket-tts", "model": model_name}
        headers["Authorization"] = f"Bearer {token}"
        # Downloaded under a .part name (resumable) and renamed when complete,
        # so a half-finished file is never taken for the installed weights.
        jobs = [(pocket_clone_url(), dest_dir / "cloning_model.safetensors.part")]
        # The cloning checkpoint shares the public tokenizer.
        if not (dest_dir / "tokenizer.model").is_file():
            jobs.append((tokenizer_url, dest_dir / "tokenizer.model"))
    else:
        jobs = [
            (public_model_url, dest_dir / "model.safetensors"),
            (tokenizer_url, dest_dir / "tokenizer.model"),
        ]

    try:
        for index, (url, dest_file) in enumerate(jobs):
            base = index / len(jobs)
            weight = 1.0 / len(jobs)
            _download_url_with_progress(url, dest_file, progress_key, file_weight=weight, base_progress=base, headers=headers)
            if dest_file.suffix == ".part":
                dest_file.replace(dest_file.with_suffix(""))
        done_data = {"status": "completed", "progress": 100}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = done_data
            PROGRESS_MAP["pocket-tts"] = done_data
        return {
            "success": True,
            "provider": "pocket-tts",
            "model": model_name,
            "path": str(jobs[0][1].with_suffix("") if jobs[0][1].suffix == ".part" else jobs[0][1]),
            "cloning_enabled": clone_mode,
        }
    except Exception as exc:
        logger.error("Error downloading pocket-tts model %s: %s", model_name, type(exc).__name__)
        code, err = _describe_pocket_download_error(exc, clone_mode)
        err_data = {"status": "failed", "progress": 0, "error": err, "code": code}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = err_data
            PROGRESS_MAP["pocket-tts"] = err_data
        return {"success": False, "error": err, "provider": "pocket-tts", "model": model_name}


# Known-good SHA256s for the openai/whisper base.en.pt checkpoint.
# OpenAI re-hosted the official assets (the original ed3a0b6b… URL now
# returns 404), so BOTH the legacy and the current asset hash are accepted —
# this keeps existing user installs (legacy file) working while fresh
# installs pull the currently-hosted checkpoint.
_OPENAI_WHISPER_BASE_SHA256 = "ed3a0b6b1c0edf879ad9b11b1af5a0e6ab5db9205f891f668f8b0e6c6326e34e"
_OPENAI_WHISPER_BASE_SHA256_CURRENT = "25a8566e1d0c1e2231d1c762132cd20e0f96a85d16145c3a00adf5d1ac670ead"
_OPENAI_WHISPER_BASE_KNOWN_HASHES = {
    _OPENAI_WHISPER_BASE_SHA256,
    _OPENAI_WHISPER_BASE_SHA256_CURRENT,
}


def _sha256_of(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def download_openai_whisper_model(model_name: str = "base.en") -> dict[str, Any]:
    """Download the openai/whisper model (base.en.pt) used for attached-file
    transcription into Models/wishper/ with live progress.

    The finished file is SHA256-verified against the official checkpoint hash;
    a mismatch (truncated/interrupted download) triggers a clean re-download
    instead of the scary 'checksum does not match' re-download inside
    openai-whisper later on.
    """
    import hashlib

    ensure_directories()
    progress_key = f"whisper-file/{model_name}"
    init_data = {"status": "downloading", "progress": 1}
    with _progress_lock:
        PROGRESS_MAP[progress_key] = init_data
        PROGRESS_MAP["whisper-file"] = init_data

    dest_dir = STT_WHISPER_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / f"{model_name}.pt"

    # Build the candidate URL list. The installed openai-whisper package's own
    # asset table is the authoritative source (it tracks OpenAI's CDN moves);
    # the legacy URL is kept as a fallback for completeness.
    candidate_urls: list[str] = []
    try:
        import whisper as _ow
        pkg_url = _ow._MODELS.get(model_name)
        if pkg_url:
            candidate_urls.append(pkg_url)
    except Exception:
        pass
    candidate_urls.append(
        "https://openaipublic.azureedge.net/main/whisper/models/"
        f"{_OPENAI_WHISPER_BASE_SHA256}/base.pt"
    )

    try:
        last_err: Exception | None = None
        for url in candidate_urls:
            try:
                _download_url_with_progress(url, dest_file, progress_key, file_weight=1.0, base_progress=0.0)
            except Exception as exc:  # dead URL / network blip -> try next
                last_err = exc
                if dest_file.exists():
                    dest_file.unlink()
                continue
            # Integrity check: re-download ONCE if the bytes do not hash.
            if _sha256_of(dest_file) not in _OPENAI_WHISPER_BASE_KNOWN_HASHES:
                logger.warning("base.en.pt checksum mismatch — re-downloading once")
                dest_file.unlink()
                _download_url_with_progress(url, dest_file, progress_key, file_weight=1.0, base_progress=0.0, retries=2)
                if _sha256_of(dest_file) not in _OPENAI_WHISPER_BASE_KNOWN_HASHES:
                    raise RuntimeError(
                        "base.en.pt failed SHA256 verification (truncated or tampered download)"
                    )
            break  # success
        else:
            raise RuntimeError(
                "All base.en.pt download URLs failed — check your internet connection"
            ) from last_err
        done_data = {"status": "completed", "progress": 100}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = done_data
            PROGRESS_MAP["whisper-file"] = done_data
        return {"success": True, "provider": "whisper-file", "model": model_name, "path": str(dest_file)}
    except Exception as exc:
        logger.exception("Error downloading openai-whisper model %s", model_name)
        err_data = {"status": "failed", "progress": 0, "error": str(exc)}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = err_data
            PROGRESS_MAP["whisper-file"] = err_data
        return {"success": False, "error": str(exc), "provider": "whisper-file", "model": model_name}


def download_vad_model(model_name: str = "silero-vad") -> dict[str, Any]:
    """Download the Silero VAD weights into Models/serilo vad/ with progress."""
    ensure_directories()
    progress_key = f"vad/{model_name}"
    init_data = {"status": "downloading", "progress": 1}
    with _progress_lock:
        PROGRESS_MAP[progress_key] = init_data
        PROGRESS_MAP["vad"] = init_data

    dest_file = STT_VAD_DIR / "silero_vad.onnx"
    url = "https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/data/silero_vad.onnx"
    try:
        _download_url_with_progress(url, dest_file, progress_key, file_weight=1.0, base_progress=0.0)
        done_data = {"status": "completed", "progress": 100}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = done_data
            PROGRESS_MAP["vad"] = done_data
        return {"success": True, "provider": "vad", "model": model_name, "path": str(dest_file)}
    except Exception as exc:
        logger.exception("Error downloading VAD model %s", model_name)
        err_data = {"status": "failed", "progress": 0, "error": str(exc)}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = err_data
            PROGRESS_MAP["vad"] = err_data
        return {"success": False, "error": str(exc), "provider": "vad", "model": model_name}


def local_whisper_dir(model_name: str) -> Path | None:
    """Return the project dir holding a COMPLETE faster-whisper checkpoint
    (model.bin + config.json + tokenizer.json) for ``model_name``, else None.

    Passing that directory to faster-whisper / RealtimeSTT loads the weights
    straight from ``Models/wishper`` and never writes HuggingFace cache
    layout (.locks / blobs / models--… / CACHEDIR.TAG) into the project or
    the user home — the clutter the real machine's Models folder collected.
    """
    dest = STT_WHISPER_DIR / model_name
    if not dest.is_dir():
        return None
    candidates = [dest]
    snapshots = dest / "snapshots"
    if snapshots.is_dir():
        candidates += sorted(snapshots.glob("*"), reverse=True)
    for cand in candidates:
        if (
            (cand / "model.bin").exists()
            and (cand / "config.json").exists()
            and (cand / "tokenizer.json").exists()
        ):
            return cand
    return None


def relocate_silero_hub_to_project() -> None:
    """Point torch.hub at ``Models/serilo vad/torch-hub`` and adopt any
    silero checkout already sitting in the default user-home hub cache.

    RealtimeSTT 0.3.x loads Silero VAD through ``torch.hub.load`` (github
    source), which by default downloads the repo zip into
    ``~/.cache/torch/hub`` — the user found the VAD living BOTH in the user
    home and in the project Models folder. After this call every torch.hub
    read/write happens inside the project only.
    """
    try:
        import shutil

        import torch.hub as hub
    except Exception:
        return  # torch absent — nothing to relocate
    try:
        proj_hub = STT_VAD_DIR / "torch-hub"
        proj_hub.mkdir(parents=True, exist_ok=True)
        default_hub = Path(hub.get_dir())
        try:
            same = default_hub.resolve() == proj_hub.resolve()
        except OSError:
            same = False
        if not same and default_hub.is_dir():
            for cand in sorted(default_hub.glob("snakers4_silero-vad*")):
                target = proj_hub / cand.name
                if cand.is_dir() and not target.exists():
                    try:
                        shutil.move(str(cand), str(target))
                        logger.info("Adopted existing silero hub checkout %s into the project", cand.name)
                    except OSError:
                        pass
        hub.set_dir(str(proj_hub))
    except Exception:
        logger.debug("Could not relocate the torch hub dir", exc_info=True)


def _ensure_tesseract_configs() -> None:
    """Scaffold the store so tesseract's output-format configs resolve there.

    ``tsv`` on the command line is a *config file* resolved relative to the
    active tessdata directory (``<tessdata>/configs/tsv``). A store holding
    only ``*.traineddata`` files would not resolve it, silently downgrading
    output to plain text. This seeds the one config the OCR tool needs.
    """
    try:
        cfg_dir = OCR_TESSDATA_DIR / "configs"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        tsv_cfg = cfg_dir / "tsv"
        if not tsv_cfg.exists():
            tsv_cfg.write_text("tessedit_create_tsv 1\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        logger.exception("Could not scaffold tesseract configs dir")


def download_tesseract_lang(language: str = "eng") -> dict[str, Any]:
    """Download one tesseract language (tessdata_fast) into Models/ocr-tesseract.

    Explicit, user-confirmed only — the OCR tool itself never downloads.
    """
    ensure_directories()
    _ensure_tesseract_configs()
    language = (language or "eng").strip().lower()
    progress_key = f"tesseract/{language}"
    init_data = {"status": "downloading", "progress": 1}
    with _progress_lock:
        PROGRESS_MAP[progress_key] = init_data
        PROGRESS_MAP["tesseract"] = init_data

    dest_file = OCR_TESSDATA_DIR / f"{language}.traineddata"
    url = f"{_TESSDATA_FAST_BASE}/{language}.traineddata"
    try:
        _download_url_with_progress(url, dest_file, progress_key, file_weight=1.0, base_progress=0.0)
        done_data = {"status": "completed", "progress": 100}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = done_data
            PROGRESS_MAP["tesseract"] = done_data
        return {"success": True, "provider": "tesseract", "model": language, "path": str(dest_file)}
    except Exception as exc:  # noqa: BLE001
        logger.exception("Error downloading tesseract language %s", language)
        err_data = {"status": "failed", "progress": 0, "error": str(exc)}
        with _progress_lock:
            PROGRESS_MAP[progress_key] = err_data
            PROGRESS_MAP["tesseract"] = err_data
        return {"success": False, "error": str(exc), "provider": "tesseract", "model": language}


def known_download_providers() -> set[str]:
    """Providers with an automated download path (for validation)."""
    return {"piper", "whisper-file", "whisper", "faster-whisper", "realtimestt", "pocket-tts", "vad", "tesseract"}


def download_model(provider: str, model_name: str) -> dict[str, Any]:
    """Explicitly download a model to the project Models directory."""
    provider = provider.lower().strip()
    if provider == "piper":
        return download_piper_voice(model_name or "en_US-lessac-medium")
    elif provider == "whisper-file":
        return download_openai_whisper_model(model_name or "base.en")
    elif provider in ("whisper", "faster-whisper"):
        return download_whisper_model(model_name or "tiny.en", provider="whisper")
    elif provider == "realtimestt":
        return download_whisper_model(model_name or "base.en", provider="realtimestt")
    elif provider == "pocket-tts":
        return download_pocket_tts_model(model_name or "pocket-tts-v1")
    elif provider == "vad":
        return download_vad_model(model_name or "silero-vad")
    elif provider == "tesseract":
        return download_tesseract_lang(model_name or "eng")
    elif provider == "vosk":
        return {
            "success": False,
            "error": "Vosk has been removed from Shadow. The microphone uses RealtimeSTT (WebRTC VAD + faster-whisper); attached audio files are transcribed with openai/whisper (base.en).",
            "provider": "vosk",
            "model": model_name,
        }
    else:
        return {
            "success": False,
            "error": f"Automated download not supported for provider '{provider}'. Please see setup instructions.",
        }


def download_model_async(provider: str, model_name: str) -> None:
    """Trigger background download thread.

    Idempotent while a download for the same provider/model is already in
    flight: a second thread writing the same destination file corrupts the
    download and resets the progress bar. One live thread per progress key.
    """
    key = f"{(provider or '').lower().strip()}/{model_name or ''}"
    with _progress_lock:
        current = PROGRESS_MAP.get(key)
        if current and current.get("status") == "downloading":
            logger.info("Download %s already in flight — not starting a second one", key)
            return
    t = threading.Thread(target=download_model, args=(provider, model_name), daemon=True)
    t.start()


def main() -> int:
    parser = argparse.ArgumentParser(description="NLUI / Shadow Models Manager")
    parser.add_argument("--status", action="store_true", help="Print status of all models")
    parser.add_argument("--download", nargs=2, metavar=("PROVIDER", "MODEL"), help="Download model explicitly")
    args = parser.parse_args()

    if args.status or not args.download:
        print(f"\nModels directory: {MODELS_DIR}")
        print("-" * 75)
        for s in get_model_status():
            status_text = "READY" if s["ready"] else "MISSING"
            print(f"[{status_text:7}] {s['category'].upper():4} | {s['provider']:10} | {s['name']:22} | {s['instruction']}")
        print("-" * 75)
        return 0

    if args.download:
        provider, model_name = args.download
        print(f"Executing explicit download for {provider}/{model_name}...")
        result = download_model(provider, model_name)
        print(json.dumps(result, indent=2))
        return 0 if result.get("success") else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
