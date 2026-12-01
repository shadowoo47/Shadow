"""Learning simulation API: replay earlier queries, collect verdicts, learn.

    POST /api/classifier/learning/predict   {"queries": [...]}  -> how each is classified now
    POST /api/classifier/learning/feedback  {"session_id", "items": [{query, predicted, label}]}
    GET  /api/classifier/learning/stats                          -> totals for this account
    GET  /api/classifier/learning/export                         -> JSON lines (training data)
    POST /api/classifier/learning/reset                          -> forget this account's examples

Every route requires a signed-in user (enforced by security.SecurityMiddleware);
examples are stored per account id.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, field_validator

import classifier_learning
import jarvis_classifier

router = APIRouter()

MAX_BATCH = 100


def _user_id(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    uid = str(user.get("id") or "").strip()
    if not uid:
        raise HTTPException(status_code=401, detail="Sign in to use the learning simulation.")
    return uid[:64]


def _clean_query(value: str) -> str:
    text = " ".join(str(value or "").split())
    return text[: classifier_learning.MAX_QUERY_CHARS]


class PredictBody(BaseModel):
    queries: list[str] = Field(default_factory=list, max_length=MAX_BATCH)

    @field_validator("queries")
    @classmethod
    def _strip(cls, v: list[str]) -> list[str]:
        return [q for q in (_clean_query(x) for x in v) if q]


class FeedbackItem(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    predicted: str = Field(min_length=1, max_length=32)
    label: str = Field(min_length=1, max_length=32)


class FeedbackBody(BaseModel):
    session_id: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9_-]*$")
    items: list[FeedbackItem] = Field(min_length=1, max_length=MAX_BATCH)


@router.get("/classifier/learning/categories")
def categories() -> dict[str, Any]:
    return {"categories": list(jarvis_classifier.CATEGORIES), "session_id": classifier_learning.new_session_id()}


@router.post("/classifier/learning/predict")
def predict(body: PredictBody, request: Request) -> dict[str, Any]:
    _user_id(request)
    seen: set[str] = set()
    results = []
    for query in body.queries:
        key = classifier_learning.normalize(query)
        if not key or key in seen:
            continue
        seen.add(key)
        c = jarvis_classifier.classify(query, remember=False)
        results.append({
            "query": query,
            "category": c.category,
            "confidence": c.confidence,
            "source": c.source,
        })
    return {"items": results, "categories": list(jarvis_classifier.CATEGORIES)}


@router.post("/classifier/learning/feedback")
def feedback(body: FeedbackBody, request: Request) -> dict[str, Any]:
    uid = _user_id(request)
    saved = 0
    for item in body.items:
        label = item.label.strip().lower()
        if label not in jarvis_classifier.CATEGORIES:
            raise HTTPException(status_code=422, detail=f"Unknown category: {label}")
        query = _clean_query(item.query)
        if not query:
            continue
        try:
            jarvis_classifier.teach(query, item.predicted.strip().lower(), label,
                                    user_id=uid, session_id=body.session_id, source="sim")
            saved += 1
        except ValueError:
            continue
    return {"saved": saved, "stats": classifier_learning.stats(uid)}


@router.get("/classifier/learning/stats")
def stats(request: Request) -> dict[str, Any]:
    return classifier_learning.stats(_user_id(request))


@router.get("/classifier/learning/export")
def export(request: Request) -> PlainTextResponse:
    lines = classifier_learning.export_examples(_user_id(request))
    return PlainTextResponse(
        "\n".join(lines) + ("\n" if lines else ""),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="shadow-classifier-examples.jsonl"'},
    )


@router.post("/classifier/learning/reset")
def reset(request: Request) -> dict[str, Any]:
    return {"removed": classifier_learning.clear(_user_id(request))}
