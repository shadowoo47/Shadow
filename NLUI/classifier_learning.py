"""Classifier learning store (the "learning sim" database).

The local query classifier (``jarvis_classifier``) is rule based. This module
lets it learn from the owner's own feedback:

* The learning simulation replays earlier chat queries, shows how each one
  was classified, and records the owner's verdict ("right" or the correct
  category). Every verdict is one labelled example.
* ``learned_label()`` is consulted by the classifier before its rules run:
  a query the owner has already labelled (or one that is nearly identical)
  takes the owner's label.
* ``export_examples()`` returns the labelled examples as JSON lines, ready to
  train a proper classifier later.

Storage is one SQLite file under the gitignored ``.runtime/`` folder. Only
the query text, the predicted and chosen categories, the account id and a
timestamp are stored; never replies, audio or credentials.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / ".runtime" / "classifier_learning.db"

#: Max length of a stored query (longer text is truncated before storage).
MAX_QUERY_CHARS = 500
#: Token overlap needed for a "nearly identical" match.
SIMILARITY_THRESHOLD = 0.8
#: Examples considered for fuzzy matching (newest first).
FUZZY_SCAN_LIMIT = 2000

_LOCK = threading.Lock()
_WORD_RE = re.compile(r"[a-z0-9']+")
_FILLER = frozenset({"please", "shadow", "hey", "can", "you", "could", "would", "the", "a", "an", "me"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS examples (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT    NOT NULL,
    session_id  TEXT    NOT NULL DEFAULT '',
    query       TEXT    NOT NULL,
    query_norm  TEXT    NOT NULL,
    predicted   TEXT    NOT NULL,
    label       TEXT    NOT NULL,
    correct     INTEGER NOT NULL,
    source      TEXT    NOT NULL DEFAULT 'sim',
    created_at  REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_examples_norm ON examples(query_norm);
CREATE INDEX IF NOT EXISTS idx_examples_user ON examples(user_id);
"""


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def normalize(query: str) -> str:
    """Lower-case word form used for matching ("Hey Shadow, open YouTube!" -> "open youtube")."""

    words = [w for w in _WORD_RE.findall((query or "").lower()) if w not in _FILLER]
    return " ".join(words)[:MAX_QUERY_CHARS]


def _similarity(a: str, b: str) -> float:
    ta, tb = set(a.split()), set(b.split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def new_session_id() -> str:
    return f"sim-{uuid.uuid4().hex[:12]}"


def record(
    user_id: str,
    query: str,
    predicted: str,
    label: str,
    *,
    session_id: str = "",
    source: str = "sim",
) -> dict[str, Any]:
    """Store one labelled example and return it."""

    query = (query or "").strip()[:MAX_QUERY_CHARS]
    norm = normalize(query)
    if not query or not norm:
        raise ValueError("empty query")
    row = {
        "user_id": (user_id or "local")[:64],
        "session_id": (session_id or "")[:64],
        "query": query,
        "query_norm": norm,
        "predicted": predicted,
        "label": label,
        "correct": int(predicted == label),
        "source": source[:16],
        "created_at": time.time(),
    }
    with _LOCK, closing(_connect()) as conn, conn:
        conn.execute(
            "INSERT INTO examples (user_id, session_id, query, query_norm, predicted, label, correct, source, created_at) "
            "VALUES (:user_id, :session_id, :query, :query_norm, :predicted, :label, :correct, :source, :created_at)",
            row,
        )
    return row


def learned_label(query: str) -> tuple[str, float] | None:
    """The owner's label for this query, if one was taught.

    Returns ``(label, support)`` where support is the share of matching
    examples that agree (newest examples break ties), or ``None``.
    """

    norm = normalize(query)
    if not norm or not DB_PATH.is_file():
        return None
    try:
        with _LOCK, closing(_connect()) as conn:
            rows = conn.execute(
                "SELECT label FROM examples WHERE query_norm = ? ORDER BY created_at DESC LIMIT 50", (norm,)
            ).fetchall()
            labels = [r["label"] for r in rows]
            if not labels:
                candidates = conn.execute(
                    "SELECT query_norm, label FROM examples ORDER BY created_at DESC LIMIT ?", (FUZZY_SCAN_LIMIT,)
                ).fetchall()
                labels = [r["label"] for r in candidates if _similarity(norm, r["query_norm"]) >= SIMILARITY_THRESHOLD]
    except sqlite3.Error:
        return None
    if not labels:
        return None
    counts = Counter(labels)
    best = max(counts.items(), key=lambda kv: (kv[1], -labels.index(kv[0])))[0]
    return best, counts[best] / len(labels)


def stats(user_id: str) -> dict[str, Any]:
    """Totals for the owner's labelled examples."""

    empty = {"total": 0, "correct": 0, "accuracy": None, "corrections": 0, "by_label": {}, "sessions": 0}
    if not DB_PATH.is_file():
        return empty
    try:
        with _LOCK, closing(_connect()) as conn:
            rows = conn.execute(
                "SELECT label, correct, session_id FROM examples WHERE user_id = ?", (user_id,)
            ).fetchall()
    except sqlite3.Error:
        return empty
    total = len(rows)
    correct = sum(r["correct"] for r in rows)
    return {
        "total": total,
        "correct": correct,
        "accuracy": round(correct / total, 3) if total else None,
        "corrections": total - correct,
        "by_label": dict(Counter(r["label"] for r in rows)),
        "sessions": len({r["session_id"] for r in rows if r["session_id"]}),
    }


def export_examples(user_id: str) -> Iterable[str]:
    """The owner's examples as JSON lines (one training example per line)."""

    if not DB_PATH.is_file():
        return []
    with _LOCK, closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT query, predicted, label, correct, source, created_at FROM examples "
            "WHERE user_id = ? ORDER BY created_at",
            (user_id,),
        ).fetchall()
    return [
        json.dumps(
            {
                "text": r["query"],
                "label": r["label"],
                "predicted": r["predicted"],
                "correct": bool(r["correct"]),
                "source": r["source"],
                "created_at": r["created_at"],
            },
            ensure_ascii=False,
        )
        for r in rows
    ]


def clear(user_id: str) -> int:
    """Delete the owner's examples. Returns how many were removed."""

    if not DB_PATH.is_file():
        return 0
    with _LOCK, closing(_connect()) as conn, conn:
        cur = conn.execute("DELETE FROM examples WHERE user_id = ?", (user_id,))
        return cur.rowcount or 0
