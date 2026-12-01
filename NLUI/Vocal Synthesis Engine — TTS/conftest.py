"""Pytest bootstrap: put both engine module directories on ``sys.path``.

The test modules import their subject by plain module name, so the directories
holding them have to be importable before collection. ``engine_paths`` does
that; this file only makes sure it can be found under every pytest import mode.
"""

from __future__ import annotations

import sys
from pathlib import Path


_ENGINE_DIR = Path(__file__).resolve().parent
if str(_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_ENGINE_DIR))

import engine_paths  # noqa: E402,F401  (importing it adjusts sys.path)