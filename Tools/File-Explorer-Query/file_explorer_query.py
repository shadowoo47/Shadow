"""Tools/File-Explorer-Query — file-explorer actions on the user's machine.

WHAT IT MAY DO (only these): view a folder's top-level listing (names,
types, sizes — never contents), open a folder, open a file with its
default app, reveal a file's location in Explorer, play a media file with
the default player, and close Explorer windows gracefully.

WHAT IT MUST NEVER DO — enforced here, not by prompt discipline:
  - NEVER read file contents (no text, no previews, no line counts).
  - NEVER write, create, rename, move or DELETE anything. When the user
    asks for a destructive or content-reading operation the tool refuses,
    opens the folder/location instead, and returns the polite line for
    Shadow to speak: the user handles it manually.
  - No globbing beyond one directory level, no recursion into subfolders.

Non-Windows hosts: view works anywhere (metadata only); open/play use the
platform opener; Explorer-specific actions report honestly.
"""

from __future__ import annotations

import os
import platform
import re
import subprocess
from pathlib import Path
from typing import Any

ACTIONS = ("view", "open_folder", "open_file", "open_location", "play", "close_window")
DENIED_ACTIONS = ("read", "content", "contents", "write", "edit", "create", "delete", "remove", "del", "rename", "move", "copy", "cut")

_IS_WINDOWS = platform.system() == "Windows"
_IS_MAC = platform.system() == "Darwin"
_TIMEOUT_S = 10
MAX_ENTRIES = 200
MAX_SIZE_BYTES = 2 * 1024 * 1024 * 1024  # listing guard only


def _refusal(action: str, path: str, opened_location: bool) -> dict[str, Any]:
    spoken = (
        "Reading and deleting stay yours, sir — I touch neither. "
        + ("Location is open; the rest is yours."
           if opened_location else
           "Name the folder and I'll open it for you.")
    )
    return {
        "ok": False,
        "denied": True,
        "action": action,
        "opened_location": opened_location,
        "message": spoken,
        "policy": "File-Explorer-Query may view (names only), open, reveal, play and close — never read contents, write or delete.",
    }


def _normalize(path: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser((path or "").strip())))


def _open_path(target: Path) -> bool:
    try:
        if _IS_WINDOWS:
            os.startfile(str(target))
            return True
        if _IS_MAC:
            subprocess.run(["open", str(target)], timeout=_TIMEOUT_S, check=False)
            return True
        subprocess.run(["xdg-open", str(target)], timeout=_TIMEOUT_S, check=False)
        return True
    except Exception:
        return False


def _reveal_in_explorer(target: Path) -> bool:
    """Show the file/folder's location with it selected (Windows Explorer)."""
    try:
        if _IS_WINDOWS:
            arg = f"/select,{target}"
            subprocess.Popen(["explorer.exe", arg], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return True
        if _IS_MAC:
            subprocess.run(["open", "-R", str(target)], timeout=_TIMEOUT_S, check=False)
            return True
        subprocess.run(["xdg-open", str(target.parent if target.is_file() else target)], timeout=_TIMEOUT_S, check=False)
        return True
    except Exception:
        return False


def _looks_like_path(raw: str) -> bool:
    """True when the text is a real filesystem path, not a spoken title.

    "shape of you" is a song title; "D:/Music/song.mp3" or "report.pdf" are
    paths. Only the former may be handed to the browser tool.
    """
    s = (raw or "").strip()
    if not s:
        return False
    if re.match(r"^[A-Za-z]:[\\/]", s):      # C:\ or C:/
        return True
    if "/" in s or "\\" in s:                 # any directory separator
        return True
    return bool(os.path.splitext(s)[1])       # any extension at all


def _route_play_to_browser(title: str) -> dict[str, Any] | None:
    """Hand a spoken "play <song>" title to the browser tool.

    Returns None when the browser tool cannot be reached, so the caller keeps
    its own honest answer rather than falling into a wrong one.
    """
    try:
        import sys as _sys
        _tool_dir = str(Path(__file__).resolve().parent.parent / "Browser-Query")
        if _tool_dir not in _sys.path:
            _sys.path.insert(0, _tool_dir)
        import browser_query as _bq
    except Exception:
        return None
    try:
        res = _bq.perform("youtube_play", query=title)
    except Exception:
        return None
    if isinstance(res, dict):
        out = dict(res)
        out["routed_from"] = "file_explorer_query"
        return out
    return None


def perform(action: str, path: str = "") -> dict[str, Any]:
    action = (action or "").strip().lower()
    target = _normalize(path)

    # ---- hard deny list: content reading + anything destructive ----------
    if action in DENIED_ACTIONS:
        opened = False
        if path.strip():
            try:
                if target.exists():
                    opened = _reveal_in_explorer(target if target.is_file() else target)
            except OSError:
                opened = False
        return _refusal(action, path, opened)

    if action not in ACTIONS:
        return {"ok": False, "reason": "unknown_action",
                "message": f"Unknown action '{action}'. Use one of: {', '.join(ACTIONS)}."}

    # ---- close Explorer windows (graceful, COM Quit — never taskkill) ----
    if action == "close_window":
        if not _IS_WINDOWS:
            return {"ok": False, "reason": "windows_only",
                    "message": "Explorer windows only exist on Windows, sir. I can open the folder instead."}
        ps = (
            "$w = (New-Object -ComObject Shell.Application).Windows(); "
            "$n = $w.Count(); foreach ($i in $w) { $i.Quit() }; Write-Output $n"
        )
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                timeout=_TIMEOUT_S, capture_output=True, text=True, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            n = (out.stdout or "0").strip()
            return {"ok": True, "action": "close_window", "closed": n, "message": ("Closed the Explorer window, sir." if n == 1 else f"Closed {n} Explorer windows, sir.")}
        except Exception as exc:
            return {"ok": False, "reason": "close_failed", "message": f"Explorer windows did not close: {exc}"}

    # ---- everything else needs a path ------------------------------------
    if not path.strip():
        return {"ok": False, "reason": "missing_path", "message": "Which folder or file, sir?"}

    # "play <song>" arrives as spoken words, not a path. Route it to the
    # browser tool instead of echoing the raw string back as a missing file.
    if action == "play" and not target.exists() and not _looks_like_path(path):
        routed = _route_play_to_browser(path.strip())
        if routed is not None:
            return routed

    if not target.exists():
        return {"ok": False, "reason": "not_found", "message": f"There's nothing called {path.strip()} on this machine, sir."}

    if action == "view":
        # Top-level names/types/sizes ONLY — one level, no contents ever.
        if target.is_file():
            return {"ok": True, "action": "view", "entries": [{
                "name": target.name, "type": "file", "size_bytes": target.stat().st_size,
            }], "note": "Single file — contents are never read."}
        entries: list[dict[str, Any]] = []
        try:
            for child in sorted(target.iterdir(), key=lambda p: p.name.lower())[:MAX_ENTRIES]:
                try:
                    entries.append({
                        "name": child.name,
                        "type": "folder" if child.is_dir() else "file",
                        "size_bytes": 0 if child.is_dir() else child.stat().st_size,
                    })
                except OSError:
                    continue
        except OSError as exc:
            return {"ok": False, "reason": "list_failed", "message": f"Could not list that folder: {exc}"}
        return {"ok": True, "action": "view", "folder": target.name, "entries": entries,
                "count": len(entries), "note": "Names and sizes only — contents are never read."}

    if action == "open_folder":
        folder = target if target.is_dir() else target.parent
        if not _open_path(folder):
            return {"ok": False, "reason": "not_on_this_machine" if not (_IS_WINDOWS or _IS_MAC) else "open_failed",
                    "message": "I open folders where I run, sir — this seat is hosted. Run me on your PC."}
        return {"ok": True, "action": "open_folder", "opened": str(folder)}

    if action == "open_file":
        if target.is_dir():
            return perform("open_folder", path)
        if not _open_path(target):
            return {"ok": False, "reason": "not_on_this_machine" if not (_IS_WINDOWS or _IS_MAC) else "open_failed",
                    "message": "I open files where I run, sir — this seat is hosted. Run me on your PC."}
        return {"ok": True, "action": "open_file", "opened": target.name}

    if action == "open_location":
        if _reveal_in_explorer(target):
            return {"ok": True, "action": "open_location", "revealed": target.name}
        return {"ok": False, "reason": "not_on_this_machine" if not (_IS_WINDOWS or _IS_MAC) else "reveal_failed",
                "message": "Revealing a file's location needs Explorer (Windows)."}

    if action == "play":
        if target.is_dir():
            return {"ok": False, "reason": "is_folder",
                    "message": "That's a folder, sir — I'll open it. Play needs a media file."}
        if not _open_path(target):  # default app = default media player
            return {"ok": False, "reason": "not_on_this_machine" if not (_IS_WINDOWS or _IS_MAC) else "play_failed",
                    "message": "I play media where I run, sir — this seat is hosted. Run me on your PC."}
        return {"ok": True, "action": "play", "playing": target.name, "note": "Handed to the default player."}

    return {"ok": False, "reason": "unknown_action"}
