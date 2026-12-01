"""Compute-thread budget for the local AI engines (whisper, RealtimeSTT,
pocket-tts, VAD, TTS pipelines).

The user's machine has plenty of idle capacity (e.g. Ryzen 7 5700U:
8C/16T, Chrome in front, ~90% CPU free) — but every engine below was
running with its DEFAULT thread count (often 1-2), so a tiny realtime
chunk starved at 10-20% CPU while the rest of the machine idled, and
latency suffered.

Budget rule: use ~75% of the LOGICAL cores (min 4, cap 12), leaving the
rest for the browser, the OS and the voice loop. Override with
``SHADOW_COMPUTE_THREADS``. Applied:

  - env (OMP/MKL/OPENBLAS) — MUST be set before numpy/torch import;
    serve_backend.py calls :func:`prime_env` first thing.
  - torch.set_num_threads / ctranslate2.set_num_threads — process-wide,
    covers faster-whisper (file + realtime) and every ctranslate2 model.
  - Everything is best-effort: a missing library never fails startup.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger("shadow.resources")


def compute_threads(extra: int = 0) -> int:
    """The thread budget (logical cores; engines multiplex over them).

    ``extra`` grants a bonus ON TOP of the base budget (owner directive
    2026-09-23: pocket-tts gets +2 for realtime-latency synthesis) — never
    exceeding the machine's actual core count, never below the base.
    """
    override = (os.environ.get("SHADOW_COMPUTE_THREADS") or "").strip()
    if override.isdigit() and int(override) > 0:
        return int(override)
    cores = os.cpu_count() or 8
    base = max(4, min(cores - 2, int(cores * 0.75), 12))
    return max(base, min(cores, base + max(0, int(extra))))


def pocket_extra_threads() -> int:
    """Bonus threads for the pocket-tts engine (default +2, owner set)."""
    override = (os.environ.get("SHADOW_POCKET_EXTRA_THREADS") or "").strip()
    if override.lstrip("-").isdigit():
        return max(0, int(override))
    return 2


def prime_env() -> int:
    """Set BLAS/OMP env BEFORE numpy/torch import. Called from the
    entrypoint before anything heavy is imported."""
    n = compute_threads()
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                "NUMEXPR_NUM_THREADS", "OMP_WAIT_POLICY"):
        os.environ.setdefault(var, str(n) if var != "OMP_WAIT_POLICY" else "PASSIVE")
    return n


def apply(extra: int = 0) -> dict:
    """Apply in-process thread budgets after the heavy libs are importable.
    Returns the applied summary (also traced to activity/shadow-trace.log)."""
    n = compute_threads(extra)
    applied: dict[str, int] = {}
    try:
        import torch  # noqa: PLC0415

        torch.set_num_threads(n)
        try:
            torch.set_num_interop_threads(max(1, n // 2))
        except RuntimeError:
            pass  # already initialised — fine
        applied["torch"] = n
    except Exception:
        pass
    try:
        import ctranslate2  # noqa: PLC0415

        ctranslate2.set_num_threads(n)
        applied["ctranslate2 (faster-whisper)"] = n
    except Exception:
        pass
    summary = {"threads": n, "applied": applied, "cores": os.cpu_count()}
    try:
        import activity  # noqa: PLC0415

        activity.record("resources", "compute_budget", status="applied", **summary)
    except Exception:
        pass
    logger.info("compute budget: %s", summary)
    return summary


def ensure_budget(extra: int = 0) -> int:
    """Re-assert the thread budget — cheap, call after ANY library import.

    Some engines stomp the process-wide budget at import time. Measured on
    the real machine: ``pocket_tts`` (kyutai) calls ``torch.set_num_threads(1)``
    at module import, silently strangling every engine afterwards. This
    re-applies the budget whenever the current torch thread count has drifted
    from it; call it right after importing such a package and before each
    synthesis/transcription pass (the check is a single C-level call).
    ``extra`` mirrors :func:`compute_threads` (pocket-tts passes +2).
    """
    try:
        import torch  # noqa: PLC0415

        n = compute_threads(extra)
        if torch.get_num_threads() != n:
            apply(extra)
            return compute_threads(extra)
        return n
    except Exception:
        return compute_threads(extra)
