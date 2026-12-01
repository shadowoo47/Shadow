"""SHADOW backend entry point (repository-root compatibility shim).

The canonical backend application lives in
``NLUI/Vocal Synthesis Engine — TTS/server.py``.  Both documented entry
points target it:

* ``scripts/serve_backend.py``  — used by ``npm run dev`` (the one command)
* ``NLUI/NLUI.py``              — the standalone interface launcher

This file exists so the traditional root-level invocation keeps working too:

    cd Shadow && python -m uvicorn server:app --host 127.0.0.1 --port 7860

It loads the canonical app from its file location under an explicit module
name (avoiding the ``server`` name collision with this file) and re-exports
its ``app`` object.  All routes — TTS, STT, Nexus, OCR, tools, and the
dashboard static mount — are served exactly as the canonical app defines
them, so this shim can never drift from the real backend.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_ENGINE_DIR = ROOT / "NLUI" / "Vocal Synthesis Engine — TTS"
_CANONICAL_SERVER = _ENGINE_DIR / "server.py"

if not _CANONICAL_SERVER.is_file():
    raise ImportError(
        "Canonical backend module not found: "
        f"{_CANONICAL_SERVER}. Expected it inside 'NLUI/Vocal Synthesis Engine — TTS/'."
    )


def _load_canonical_server():
    """Import the canonical engine server module by file path.

    Mirrors the sys.path setup that ``scripts/serve_backend.py`` performs
    before uvicorn imports the engine ``server`` module, so the canonical
    module's own imports (``engine_paths``, STT, NLUI/Nexus) resolve
    identically under this shim.
    """
    for d in (
        ROOT / "NLUI",
        _ENGINE_DIR,
        ROOT / "NLUI" / "Auditory Input — STT",
    ):
        p = str(d)
        if d.is_dir() and p not in sys.path:
            sys.path.insert(0, p)
    spec = importlib.util.spec_from_file_location(
        "_shadow_canonical_server", str(_CANONICAL_SERVER)
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["_shadow_canonical_server"] = module
    spec.loader.exec_module(module)
    return module


_canonical = _load_canonical_server()

#: The FastAPI application served by this entry point (canonical app).
app = _canonical.app

#: Re-exported so ``from server import create_app`` mirrors the canonical module.
create_app = _canonical.create_app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.environ.get("SHADOW_HOST", "127.0.0.1"),
        port=int(os.environ.get("SHADOW_PORT", "7860")),
        log_level="info",
    )
