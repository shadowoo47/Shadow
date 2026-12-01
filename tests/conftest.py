"""Test bootstrap.

Every /api and /ws route now requires credentials (security.py). The existing
suites drive the app through FastAPI's TestClient, so they authenticate with
the backend's service token: it is fixed here, before the server module is
imported, and added to every TestClient as the X-Shadow-Token header.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "NLUI", ROOT / "NLUI" / "Vocal Synthesis Engine — TTS"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

TEST_SERVICE_TOKEN = "test-service-token-0123456789abcdef"
os.environ["SHADOW_API_TOKEN"] = TEST_SERVICE_TOKEN

try:
    from fastapi.testclient import TestClient

    _original_init = TestClient.__init__

    def _init_with_service_token(self, app, *args, headers=None, **kwargs):
        merged = {"X-Shadow-Token": TEST_SERVICE_TOKEN}
        merged.update(headers or {})
        _original_init(self, app, *args, headers=merged, **kwargs)

    TestClient.__init__ = _init_with_service_token  # type: ignore[method-assign]
except ImportError:  # pragma: no cover - fastapi not installed
    pass
