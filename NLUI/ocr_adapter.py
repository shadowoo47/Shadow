"""OCR backend adapter — the only bridge between the app and Tools/OCR.

Tools/OCR is an isolated standalone tool (it never imports from NLUI and
never downloads anything). This thin adapter:
  - puts Tools/OCR on the path and calls it,
  - supplies the central Models/ store as the language-data directory,
  - enforces the concurrency/timeout limits at the edge,
  - exposes the three /api/tools/ocr endpoints (Prompt 2, section 9).

Mounted under /api/tools/ocr so the existing Vite /api proxy needs no change.
"""

from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse

ROOT = Path(__file__).resolve().parent.parent
TOOLS_OCR_DIR = ROOT / "Tools" / "OCR"
if str(TOOLS_OCR_DIR) not in __import__("sys").path:
    __import__("sys").path.insert(0, str(TOOLS_OCR_DIR))

import ocr  # noqa: E402  (the standalone tool)

MODEL_STORE_OCR_DIR = ROOT / "Models" / "ocr-tesseract"

router = APIRouter(prefix="/api/tools/ocr", tags=["tools-ocr"])


# ------------------------------------------------------------ single worker
class _SingleWorker:
    """Single-flight gate: at most one OCR job at a time.

    No blocking queue: a concurrent caller gets an immediate, clear
    OCR_BUSY instead of waiting. Rationale: OCR serves the voice
    conversation, and stalling the conversation on a multi-second wait
    is worse than a one-line 'busy, try again' that the user can hear.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False
        self.jobs_total = 0

    def try_acquire(self) -> bool:
        with self._lock:
            if self._running:
                return False
            self._running = True
            self.jobs_total += 1
            return True

    def release(self) -> None:
        with self._lock:
            self._running = False

    def queue_state(self) -> dict:
        with self._lock:
            return {
                "running": int(self._running),
                "concurrency": 1,
                "queuing": False,
                "jobs_total": self.jobs_total,
            }



_worker = _SingleWorker()



def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"ok": False, "code": code, "message": message})


def _effective_tessdata_dir(language: str) -> str | None:
    """Use the project Models store when it holds data the system lacks."""
    system = ocr.detect_engine(None)["languages"] or []
    store = MODEL_STORE_OCR_DIR
    if store.is_dir() and any(store.glob("*.traineddata")) and language not in system:
        if (store / f"{language}.traineddata").exists():
            return str(store)
    return None


# ------------------------------------------------------------------ status
@router.get("/status")
def ocr_status(refresh: bool = False) -> dict[str, Any]:
    engine = ocr.detect_engine(None, force_refresh=refresh)
    store_langs: list[str] = []
    if MODEL_STORE_OCR_DIR.is_dir():
        store_langs = sorted(p.stem for p in MODEL_STORE_OCR_DIR.glob("*.traineddata"))
    # Usable languages = system data + anything in the project store
    # (an empty store directory must not hide the system languages).
    engine["languages"] = sorted(set(engine["languages"]) | set(store_langs))
    return {
        "engine": engine,
        "models_store": {
            "path": str(MODEL_STORE_OCR_DIR),
            "languages": store_langs,
        },
        "limits": {
            "max_input_bytes": ocr.MAX_INPUT_BYTES,
            "max_work_side_px": ocr.MAX_WORK_SIDE,
            "default_timeout_s": ocr.DEFAULT_TIMEOUT_S,
            "concurrency": 1,
            "queue": _worker.queue_state(),
            "threads": "1 (tesseract is single-threaded by design)",
        },
    }


# ----------------------------------------------------------------- extract
@router.post("/extract")
async def ocr_extract(request: Request) -> JSONResponse:
    """Accept multipart (file + options) or JSON (image_b64 + options)."""
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        try:
            body = await request.json()
        except Exception:
            return _err(400, "OCR_INVALID_INPUT", "The request body is not valid JSON.")
        b64 = (body or {}).get("image_b64") or ""
        if not b64:
            return _err(400, "OCR_INVALID_INPUT", "Provide image_b64 (base64 image bytes).")
        try:
            image_bytes = base64.b64decode(b64, validate=True)
        except Exception:
            return _err(400, "OCR_INVALID_INPUT", "image_b64 is not valid base64.")
        opts_in = body.get("options") or {}
    else:
        form = await request.form()
        upload: UploadFile | None = form.get("file")
        if upload is None:
            return _err(400, "OCR_INVALID_INPUT", "Provide a 'file' part or a JSON image_b64.")
        image_bytes = await upload.read()
        opts_in = {}
        for key in ("content_type", "language", "include_boxes", "preprocessing", "timeout_s"):
            if key in form:
                opts_in[key] = form.get(key)

    try:
        options = ocr.OcrOptions(
            content_type=str(opts_in.get("content_type") or "auto"),
            language=str(opts_in.get("language") or "eng"),
            include_boxes=bool(opts_in.get("include_boxes") in (True, "true", "1", 1)),
            preprocessing=str(opts_in.get("preprocessing") or "auto"),
            timeout_s=float(opts_in.get("timeout_s") or ocr.DEFAULT_TIMEOUT_S),
        )
    except (TypeError, ValueError):
        return _err(400, "OCR_INVALID_INPUT", "Invalid OCR options.")
    if options.content_type not in ("auto", "terminal", "ui", "document"):
        return _err(400, "OCR_INVALID_INPUT", "content_type must be auto, terminal, ui or document.")

    if len(image_bytes) > ocr.MAX_INPUT_BYTES:
        return _err(413, "OCR_TOO_LARGE",
                    f"Image is {len(image_bytes)} bytes; the limit is {ocr.MAX_INPUT_BYTES}.")

    if not _worker.try_acquire():
        return _err(503, "OCR_BUSY", "An OCR job is already running (concurrency 1). Try again in a few seconds.")

    try:
        extract_opts = ocr.OcrOptions(
            content_type=options.content_type,
            language=options.language,
            include_boxes=options.include_boxes,
            preprocessing=options.preprocessing,
            timeout_s=min(options.timeout_s, 120.0),
            tessdata_dir=_effective_tessdata_dir(options.language),
        )
        # Offload to the thread pool: preprocessing + the tesseract
        # subprocess can take seconds; the event loop (voice loop,
        # websockets) must stay responsive the whole time.
        result = await asyncio.to_thread(ocr.extract, image_bytes, extract_opts)
    finally:
        _worker.release()

    if not result.ok:
        code = {
            "ocr engine missing": ("OCR_ENGINE_MISSING", 503),
            "image too large": ("OCR_TOO_LARGE", 413),
            "corrupt image": ("OCR_INVALID_IMAGE", 400),
            "no readable text": ("OCR_NO_TEXT", 200),
        }.get(result.message, ("OCR_FAILED", 500))
        machine, status = code
        payload = {"ok": False, "code": machine, "message": result.message,
                   "warnings": result.warnings, "engine": ocr_status().get("engine", {}) if machine == "OCR_ENGINE_MISSING" else None}
        return JSONResponse(status_code=status, content=payload)

    return JSONResponse(status_code=200, content=result.to_dict())


# ------------------------------------------------------------------ models
@router.get("/models")
def ocr_models() -> dict[str, Any]:
    """Installed (system + Models store) and available language data.

    Downloadable entries carry a model_id that maps to the central
    model_paths registry, so downloads reuse the existing downloader and
    the existing Yes/No size-confirmation modal — no second UI.
    """
    engine = ocr.detect_engine(None)
    system_langs = set(engine.get("languages") or [])
    store: dict[str, Path] = {}
    if MODEL_STORE_OCR_DIR.is_dir():
        store = {p.stem: p for p in MODEL_STORE_OCR_DIR.glob("*.traineddata")}

    import sys
    if str(ROOT / "NLUI") not in sys.path:
        sys.path.insert(0, str(ROOT / "NLUI"))
    import model_paths  # noqa: E402

    entries = []
    for m in model_paths.KNOWN_MODELS:
        if m.get("provider") != "tesseract":
            continue
        lang = m["name"]
        entries.append({
            "language": lang,
            "installed": lang in system_langs or lang in store,
            "source": "models-store" if lang in store else ("system" if lang in system_langs else None),
            "size_estimate": m.get("size_estimate", ""),
            "model_id": lang,
            "download_provider": "tesseract",
        })
    for lang in sorted(system_langs | set(store)):
        if not any(e["language"] == lang for e in entries):
            entries.append({
                "language": lang,
                "installed": True,
                "source": "models-store" if lang in store else "system",
                "size_estimate": "",
                "model_id": None,
                "download_provider": None,
            })
    return {"languages": entries, "models_store_path": str(MODEL_STORE_OCR_DIR)}
