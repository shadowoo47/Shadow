"""Admin API — the read side of the detailed activity log.

Serves the Admin dashboard (Frontend AdminPanel):

  GET  /api/admin/log       ?kind=&status=&q=&limit=   newest-first entries
  GET  /api/admin/stats                                aggregate counters
  GET  /api/admin/meta                                 ring size + retention
  POST /api/admin/log/clear                            drop the in-memory ring

Round 5 (§11, owner-approved): the on-disk api.log sink was REMOVED —
GET /api/admin/log/file is retired and meta no longer reports a file path.
The ring is in-memory only: history does not survive a restart unless it
is exported from the panel.

Loopback-only. The admin log contains the user's own queries, replies and
model reasoning, so it is served under the same policy as the rest of the
non-public API (see security.SENSITIVE_PREFIXES) and refuses non-loopback
peers outright — this is an operator surface on the local machine, not a
remote one.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

import admin_log

router = APIRouter()

_MAX_LINES = 2000


def _loopback_only(request: Request) -> None:
    """Admin is an operator surface: refuse anything that is not this machine.

    The admin log holds the user's own queries, replies and model
    reasoning, so it is never served off-box. ``testclient`` is Starlette's
    stand-in host under TestClient and is accepted so the suite can cover
    these routes; it is not a name any real peer can present.
    """
    host = (request.client.host if request.client else "") or ""
    if host in ("", "localhost", "testclient"):
        return
    try:
        import ipaddress

        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise HTTPException(
        status_code=403,
        detail="Admin API is loopback-only.",
    )


@router.get("/admin/stats")
def admin_stats(request: Request) -> dict[str, Any]:
    _loopback_only(request)
    return admin_log.stats()


@router.get("/admin/log")
def admin_log_entries(
    request: Request,
    kind: str = Query("", description="chat | tool | http | render-error | ..."),
    status: str = Query("", description="completed | error | running | ..."),
    q: str = Query("", description="free-text search across all fields"),
    limit: int = Query(200, ge=1, le=2000),
) -> dict[str, Any]:
    _loopback_only(request)
    return {
        "entries": admin_log.query(kind or None, limit, q, status),
        "stats": admin_log.stats(),
    }


@router.get("/admin/meta")
def admin_meta(request: Request) -> dict[str, Any]:
    """Round 5 (§11): the ring is the only sink — report ring size, not a
    file path. History does not survive a restart unless exported."""
    _loopback_only(request)
    disabled = os.environ.get("SHADOW_ADMIN_LOG", "").strip().lower() == "off"
    stats = admin_log.stats()
    return {
        "ring_size": 0 if disabled else stats.get("ring_size", 0),
        "max_records": admin_log.MAX_RECORDS,
        "file_sink": "off" if disabled else "none (in-memory ring)",
        "history": "in-memory only — export from the panel to keep it",
    }


@router.post("/admin/log/clear")
def admin_log_clear(request: Request) -> dict[str, Any]:
    """Clear the in-memory ring and counters. There is no file anymore
    (round 5): export first if you want to keep what is in the ring."""
    _loopback_only(request)
    admin_log.clear()
    return {"success": True, "cleared": True}
