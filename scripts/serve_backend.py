"""Guarded uvicorn entrypoint for the SHADOW backend.

WHY THIS FILE EXISTS
--------------------
RealtimeSTT (the microphone engine) runs its faster-whisper model worker in a
**separate spawned process** on Windows. A spawned child re-imports the
parent's ``__main__`` module before it starts. When the backend was launched
with ``python -m uvicorn server:app``, ``__main__`` *is* uvicorn's own
``__main__.py`` — which calls ``uvicorn.main()`` at top level. The child
therefore tried to start a SECOND server on the same port, died with
"address already in use", and the parent hung forever waiting for the model
worker's ready-event. The result: the mic silently fell back to the built-in
VAD engine.

Running uvicorn from this guarded script means the re-imported ``__main__``
hits the ``if __name__ == "__main__"`` guard (``__name__`` is
``"__mp_main__"`` in the child) and does nothing — so the model worker
survives.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Compute-thread budget MUST be primed before numpy/torch are imported
# anywhere below (OMP/MKL read the env at import time). See
# NLUI/resource_tuning.py for the rule (~75% of logical cores).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "NLUI"))
try:
    # Load .env / .env.local first so SHADOW_HOST / SHADOW_PORT apply here too.
    import app_config  # noqa: F401
except Exception:
    pass
try:
    import resource_tuning as _rt

    _rt.prime_env()
except Exception:
    pass

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "NLUI" / "Vocal Synthesis Engine — TTS"

# Make the NLUI module directories importable exactly like server.py does at
# runtime (engine_paths / explicit inserts), so 'python scripts/serve_backend.py'
# behaves identically to the old 'python -m uvicorn server:app --app-dir ...'.
for extra in (ROOT / "NLUI", APP_DIR, ROOT / "NLUI" / "Auditory Input — STT"):
    p = str(extra)
    if extra.is_dir() and p not in sys.path:
        sys.path.insert(0, p)


def main() -> None:
    import uvicorn

    # Loopback by default: the dashboard (Vite on 8443) proxies /api and /ws
    # to it. Set SHADOW_HOST=0.0.0.0 only if other machines must reach it.
    host = os.environ.get("SHADOW_HOST", "127.0.0.1")
    # The security model keys off the actual bind address.
    os.environ.setdefault("SHADOW_BIND_HOST", host)

    uvicorn.run(
        "server:app",
        host=host,
        port=int(os.environ.get("SHADOW_PORT", "7860")),
        app_dir=str(APP_DIR),
        log_level="info",
    )


if __name__ == "__main__":
    main()
