"""NIKA style endpoint — serves the Shadow-System/pirate-style layer to the
Frontend (proxy/vox caption rendering).

POST /api/style/pirate {"text": "..."}  ->  stylecard JSON (v1)

The layer is deterministic and local (zero tokens); this router adds
only a body-size guard and JSON envelope. Any layer failure answers
502-style {"detail": ...} so the Frontend falls back to plain text.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body
from pydantic import BaseModel, Field

router = APIRouter()

_LAYER_PATH = (Path(__file__).resolve().parents[1] / "Shadow-System"
               / "pirate-style" / "pirate_style.py")
_MAX_TEXT = 4000


def _load_layer():
    if "shadow_pirate_style" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "shadow_pirate_style", str(_LAYER_PATH))
        module = importlib.util.module_from_spec(spec)
        sys.modules["shadow_pirate_style"] = module
        spec.loader.exec_module(module)
    return sys.modules["shadow_pirate_style"]


class PirateBody(BaseModel):
    text: str = Field(..., max_length=_MAX_TEXT)


class PirateBatchBody(BaseModel):
    """Round 4 (F7): the proxy boot burst saw 22 single-text POSTs within
    ~90 ms (Log A seq 268-289) — one per rendered message on first open of
    the conversation view. The batch endpoint lets the client coalesce
    those into ONE request. The single-text endpoint is unchanged."""
    texts: list[str] = Field(..., max_length=64)


@router.post("/style/pirate")
async def pirate_stylecard(body: PirateBody) -> dict[str, Any]:
    layer = _load_layer()
    return layer.to_stylecard(body.text)


@router.post("/style/pirate/batch")
async def pirate_stylecard_batch(body: PirateBatchBody) -> dict[str, Any]:
    layer = _load_layer()
    cards: dict[str, Any] = {}
    total = 0
    for text in body.texts:
        text = (text or "")[:_MAX_TEXT]
        if not text:
            continue
        total += len(text)
        if total > 128_000:
            break  # bounded: a batch never becomes a bulk styling API
        try:
            cards[text] = layer.to_stylecard(text)
        except Exception:
            cards[text] = None
    return {"cards": cards}
