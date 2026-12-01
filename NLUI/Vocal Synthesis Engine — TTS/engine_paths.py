"""Make every engine module importable from any entry point.

The engine is split across two directories:

* the engine root — ``tts_config``, ``vocal_matrix``, ``server``, and the tests;
* ``Vocal Matrix/`` — the pronunciation helpers.

The subfolder's name contains a space, so it can never be a package name and
``from Vocal Matrix import …`` is a syntax error. Both directories are put on
``sys.path`` instead, which lets every module keep its plain top-level import.
Import this module before any other engine module.
"""

from __future__ import annotations

import sys
from pathlib import Path


ENGINE_DIR = Path(__file__).resolve().parent
MODULE_DIR = ENGINE_DIR / "Vocal Matrix"
NLUI_DIR = ENGINE_DIR.parent


def ensure_paths() -> list[Path]:
    """Put module directories on ``sys.path`` and return the ones added."""

    added: list[Path] = []
    for directory in reversed((NLUI_DIR, ENGINE_DIR, MODULE_DIR)):
        if not directory.is_dir():
            continue
        entry = str(directory)
        if entry not in sys.path:
            sys.path.insert(0, entry)
            added.append(directory)
    return added


ensure_paths()