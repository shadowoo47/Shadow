"""Hands-free toggle (Alt+Win), jarvis port.

The first press turns hands-free on (Shadow listens continuously and answers
by voice in every mode), the second press turns it off. The state lives
here; the dashboard polls ``/api/handsfree`` and also catches Alt+Meta
itself while it has focus.

The global hotkey uses the optional ``keyboard`` package (Windows; on Linux
it needs root, on macOS it is unsupported). When it is missing, the
in-browser shortcut still works and ``hotkey`` reports ``unavailable``.
"""

from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger("shadow.handsfree")

_lock = threading.Lock()
_state = {"enabled": False, "changed_at": 0.0, "hotkey": "not started"}


def get() -> dict:
    with _lock:
        return dict(_state)


def set_enabled(enabled: bool) -> dict:
    with _lock:
        _state["enabled"] = bool(enabled)
        _state["changed_at"] = time.time()
        return dict(_state)


_DEBOUNCE_S = 0.6


def toggle() -> dict:
    """Flip hands-free. A second toggle within ``_DEBOUNCE_S`` is ignored: when
    the dashboard has focus, Alt+Win fires both the global hook and the
    browser shortcut, and two flips used to cancel each other out."""
    with _lock:
        now = time.time()
        if now - _state["changed_at"] >= _DEBOUNCE_S:
            _state["enabled"] = not _state["enabled"]
            _state["changed_at"] = now
        return dict(_state)


_HOTKEY_NAMES = ("alt+windows", "alt+left windows", "alt+right windows", "windows+alt")


def start_hotkey() -> None:
    """Register the global Alt+Win hotkey once (several key names, since the
    ``keyboard`` package names the Win key differently per layout). Never raises."""

    if _state["hotkey"] != "not started":
        return
    try:
        import keyboard  # optional
    except Exception as exc:
        _state["hotkey"] = f"unavailable (keyboard package not installed: {type(exc).__name__})"
        logger.info("global Alt+Win hotkey unavailable (%s); the dashboard shortcut still works",
                    type(exc).__name__)
        return
    registered: list[str] = []
    errors: list[str] = []
    for name in _HOTKEY_NAMES:
        try:
            keyboard.add_hotkey(name, toggle, suppress=False)
            registered.append(name)
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}")
    if registered:
        _state["hotkey"] = ", ".join(registered)
    else:
        _state["hotkey"] = "unavailable (" + "; ".join(errors)[:200] + ")"
        logger.info("global Alt+Win hotkey unavailable: %s", _state["hotkey"])
