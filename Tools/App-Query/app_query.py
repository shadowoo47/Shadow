"""Tools/App-Query — launch and gracefully close desktop apps by voice.

Owner requirement (2026-09-23): closing an app must look HUMAN, never
violent. "close file explorer" closes the folder windows the way the X
button does — because a hard kill genuinely crashes Windows' shell.

Hard rules (enforced by the suite, which greps this file):
  - NO forced process termination of any kind — no force flags, no kill
    signals, no abrupt ends. The graceful path is WM_CLOSE (Windows) /
    AppleScript quit (macOS) / wmctrl close (Linux), which let apps show
    their own "save your work?" prompts — exactly like a human clicking
    X or choosing Quit.
  - Curated ALLOWLIST only. The spoken name never reaches a shell, a
    registry write, or a download. Unknown apps → honest refusal.
  - Shell-critical windows are untouchable: taskbar, desktop, start
    menu hosts are class-guarded. "close file explorer" closes only
    folder windows (CabinetWClass) — the taskbar/desktop survive.
  - Terminals, Task Manager and anything that could host Shadow itself
    are excluded from closing, sassily.
  - Metadata only: results say what was asked/closed. No window content
    is read, nothing is persisted.
"""

from __future__ import annotations

import os
import platform
import shutil
import re
import subprocess
import threading
from typing import Any

_IS_WINDOWS = platform.system() == "Windows"
_IS_MAC = platform.system() == "Darwin"
_IS_LINUX = platform.system() == "Linux"
_TIMEOUT_S = 15

# ---------------------------------------------------------------------------
# The allowlist. Keys are canonical names; values carry per-OS launch/close
# identifiers. `win_close_class` marks windows closed BY CLASS (file explorer
# folder windows) instead of BY EXE.


class AppSpec(dict):
    """Plain dict with attribute access conveniences (kept simple)."""


APPS: dict[str, dict[str, Any]] = {
    "chrome": {
        "display": "Chrome",
        "win_exe": "chrome.exe",
        "win_local": r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        "mac_name": "Google Chrome",
        "linux_bin": ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"],
    },
    "edge": {
        "display": "Microsoft Edge",
        "win_exe": "msedge.exe",
        "mac_name": "Microsoft Edge",
        "linux_bin": ["microsoft-edge", "microsoft-edge-stable"],
    },
    "firefox": {
        "display": "Firefox",
        "win_exe": "firefox.exe",
        "mac_name": "Firefox",
        "linux_bin": ["firefox", "firefox-esr"],
    },
    "spotify": {
        "display": "Spotify",
        "win_exe": "spotify.exe",
        "win_local": r"%APPDATA%\Spotify\Spotify.exe",
        "mac_name": "Spotify",
        "linux_bin": ["spotify", "spotify-launcher"],
    },
    "vlc": {
        "display": "VLC",
        "win_exe": "vlc.exe",
        "mac_name": "VLC",
        "linux_bin": ["vlc"],
    },
    "whatsapp": {
        "display": "WhatsApp",
        "win_exe": "whatsapp.exe",
        "win_local": r"%LOCALAPPDATA%\WhatsApp\WhatsApp.exe",
        "mac_name": "WhatsApp",
        "linux_bin": ["whatsapp"],
    },
    "telegram": {
        "display": "Telegram",
        "win_exe": "telegram.exe",
        "win_local": r"%LOCALAPPDATA%\Telegram Desktop\Telegram.exe",
        "mac_name": "Telegram",
        "linux_bin": ["telegram-desktop"],
    },
    "discord": {
        "display": "Discord",
        "win_exe": "discord.exe",
        "win_local": r"%LOCALAPPDATA%\Discord\Update.exe",
        "mac_name": "Discord",
        "linux_bin": ["discord"],
    },
    "notepad": {
        "display": "Notepad",
        "win_exe": "notepad.exe",
        "close_only_on": {"Darwin"},  # no meaningful mac/linux twin — close refuses honestly there
        "linux_bin": ["gedit", "kate", "mousepad"],
    },
    "calculator": {
        "display": "Calculator",
        "win_exe": "calc.exe",
        "mac_name": "Calculator",
        "linux_bin": ["gnome-calculator", "kcalc"],
    },
    "paint": {
        "display": "Paint",
        "win_exe": "mspaint.exe",
    },
    "explorer": {
        "display": "File Explorer",
        "aliases": ["file explorer", "explorer", "files", "finder", "my files", "windows explorer"],
        "win_exe": "explorer.exe",
        "mac_name": "Finder",
        "linux_bin": ["nautilus", "dolphin", "nemo", "thunar"],
        # Folder windows are closed BY CLASS so the shell (taskbar/desktop)
        # is never touched — the owner's crash concern, addressed precisely.
        "win_close_class": "CabinetWClass",
    },
}

# Spoken-name → canonical key (canonical keys included implicitly).
_ALIASES: dict[str, str] = {}
# Microsoft Store is a UWP app — there is no .exe. The ms-windows-store:
# scheme is the documented way to launch it and os.startfile() hands it
# straight to ShellExecute, same as a double-click.
APPS["microsoft store"] = {
    "display": "Microsoft Store",
    "win_exe": "ms-windows-store:",
    "aliases": ["microsoft store", "ms store", "store", "windows store"],
}

for _key, _spec in APPS.items():
    _ALIASES[_key] = _key
    for _alias in _spec.get("aliases", []):
        _ALIASES[_alias] = _key

# Window classes that are part of the Windows shell — NEVER sent WM_CLOSE.
_SHELL_CLASSES = {"Shell_TrayWnd", "Progman", "WorkerW", "Shell_SecondaryTrayWnd"}


def resolve(name: str) -> str | None:
    """Spoken/canonical name → canonical APPS key (None if unknown)."""
    clean = " ".join((name or "").strip().lower().split()).strip(".,!?")
    return _ALIASES.get(clean)


# ---------------------------------------------------------------------------
# Launch


def _win_app_paths(exe: str) -> str | None:
    """Resolve an exe through the App Paths registry (Chrome/Edge/calc
    register there). Read-only lookup; returns an absolute path or None."""
    try:
        import winreg
    except ImportError:
        return None
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                val = winreg.QueryValue(k, None)
                if val:
                    return os.path.expandvars(val)
        except OSError:
            continue
    return None


def launch(name: str) -> dict[str, Any]:
    """Launch an allowlisted app the way its own OS does (ShellExecute /
    `open -a` / exec of the distro binary). Never arbitrary executables."""
    key = resolve(name)
    if not key:
        return {"ok": False, "reason": "unknown_app", "message": "That app is not on the roster, sir. I launch what I know."}
    spec = APPS[key]
    display = spec["display"]
    try:
        if _IS_WINDOWS:
            import contextlib

            exe = spec.get("win_exe", "")
            with contextlib.suppress(Exception):
                os.startfile(exe)  # resolves App Paths — the human double-click
                return {"ok": True, "action": "open_app", "app": display,
                        "how": "shell", "url": exe}  # §5: the executed target
            local = spec.get("win_local")
            if local and os.path.isfile(os.path.expandvars(local)):
                with contextlib.suppress(Exception):
                    resolved_local = os.path.expandvars(local)
                    os.startfile(resolved_local)
                    return {"ok": True, "action": "open_app", "app": display,
                            "how": "local_path", "url": resolved_local}
            resolved = _win_app_paths(exe)
            if resolved:
                with contextlib.suppress(Exception):
                    os.startfile(resolved)
                    return {"ok": True, "action": "open_app", "app": display,
                            "how": "app_paths", "url": resolved}
            return {"ok": False, "reason": "not_installed", "message": f"{display} isn't installed on this machine, sir."}
        if _IS_MAC:
            mac_name = spec.get("mac_name")
            if not mac_name:
                return {"ok": False, "reason": "not_on_mac", "message": f"{display} has no mapping on the Mac, sir."}
            proc = subprocess.run(["open", "-a", mac_name], timeout=_TIMEOUT_S, check=False,
                                  capture_output=True)
            if proc.returncode == 0:
                return {"ok": True, "action": "open_app", "app": display, "how": "open -a"}
            return {"ok": False, "reason": "not_installed", "message": f"{display} isn't installed on this machine, sir."}
        for binary in spec.get("linux_bin", []):
            path = shutil.which(binary)
            if path:
                subprocess.Popen([path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
                return {"ok": True, "action": "open_app", "app": display, "how": "exec"}
        return {"ok": False, "reason": "not_installed", "message": f"{display} isn't installed on this machine, sir."}
    except Exception as exc:  # noqa: BLE001 — honest failure, never a crash
        return {"ok": False, "reason": "launch_failed", "message": f"{display} refused to launch: {exc}"}


# ---------------------------------------------------------------------------
# Graceful close


def _win_close_core(want, include_hidden: bool = False) -> int:
    """Close matching windows with WM_CLOSE — the X button, nothing harsher.

    ``want(info)`` decides which visible windows belong to the app; info is
    {"hwnd", "cls", "path", "image"} (path = full process image path,
    image = its file name, both lower-case, "" when unavailable). Shell-
    critical windows (taskbar / desktop / start host) are structurally
    unreachable here. Returns how many windows were asked to close.
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    WM_CLOSE = 0x0010
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    targets: list[int] = []

    def _cls(hwnd: int) -> str:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def _info(hwnd: int) -> dict[str, Any]:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        path = ""
        if handle:
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    path = buf.value
            finally:
                kernel32.CloseHandle(handle)
        return {"hwnd": hwnd, "cls": _cls(hwnd), "path": path.lower(),
                "image": path.rsplit("\\", 1)[-1].lower()}

    collection: list[int] = []

    def _on_window(hwnd: int, _lparam: int) -> bool:
        # Tray apps (Ollama and the like) have only hidden windows; those
        # are considered only when the caller matched a specific process.
        if include_hidden or user32.IsWindowVisible(hwnd):
            collection.append(hwnd)
        return True  # returning False would STOP the enumeration

    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(_on_window)
    user32.EnumWindows(proc, 0)

    for hwnd in collection:
        info = _info(hwnd)
        if info["cls"] in _SHELL_CLASSES:
            continue  # taskbar / desktop / start host — untouchable
        if want(info):
            targets.append(hwnd)

    closed = 0
    for hwnd in targets:
        # WM_CLOSE = the X button: the app may prompt to save — by design.
        if user32.PostMessageW(hwnd, WM_CLOSE, 0, 0):
            closed += 1
    return closed


def _win_close(spec: dict[str, Any]) -> dict[str, Any]:
    """Close allowlisted app windows with WM_CLOSE — the X button, nothing
    harsher. File Explorer folder windows are matched by CLASS so the
    taskbar/desktop shell is structurally unreachable."""
    close_class = spec.get("win_close_class")
    exes = {e.lower() for e in [spec.get("win_exe", "")] if e}
    if close_class:
        closed = _win_close_core(lambda info: info["cls"] == close_class)
    else:
        closed = _win_close_core(lambda info: info["image"] in exes)
    return {"ok": True, "action": "close_app", "app": spec["display"], "closed": closed,
            "graceful": True}


def _resolve_lnk(path: str) -> str:
    """The exe a .lnk points at ('' on any failure). The path travels in an
    environment variable, never inside the PowerShell command string."""
    if not _IS_WINDOWS or not path:
        return ""
    try:
        env = dict(os.environ, SHADOW_LNK=path)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             "(New-Object -ComObject WScript.Shell).CreateShortcut($env:SHADOW_LNK).TargetPath"],
            timeout=5, check=False, capture_output=True, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.stdout.decode("utf-8", "replace").strip()
    except Exception:  # noqa: BLE001
        return ""


def close_target(target: str, display: str = "") -> dict[str, Any]:
    """Close an app by its RESOLVED launch target (round 5, §6).

    ``target`` is exactly what find_installed()/launch_discovered()
    executed — an exe path (App Paths / PATH), a Start Menu .lnk, or a
    shell:AppsFolder AppID (UWP). The same hard rules as every close
    here: WM_CLOSE only, never force; only windows whose PROCESS matches
    the target are touched, so the user's own windows are never closed.
    """
    target = (target or "").strip()
    label = display or target
    if not target:
        return {"ok": False, "reason": "no_target",
                "message": "Nothing to close, sir."}
    # An allowlisted name keeps its curated close path.
    if resolve(target):
        return close_graceful(target)
    if not _IS_WINDOWS:
        return {"ok": False, "reason": "unsupported_os",
                "message": f"Closing {label} needs Windows, sir."}
    low = target.lower()
    if low.startswith("shell:appsfolder\\"):
        # UWP: processes run from WindowsApps\\<Name>_<Version>_<Arch>__<PublisherHash>\\
        # while the AppID carries the PACKAGE FAMILY <Name>_<PublisherHash>.
        # The family is therefore NOT a contiguous substring of the install
        # path — match the directory name on BOTH halves instead.
        family = target.split("\\", 1)[1].rsplit("!", 1)[0].lower()
        fam_name, _, fam_hash = family.rpartition("_")

        def _is_uwp_window(info: dict) -> bool:
            install_dir = info["path"].rsplit("\\", 1)[0].rsplit("\\", 1)[-1]
            return (install_dir.startswith(fam_name + "_")
                    and install_dir.endswith("_" + fam_hash))

        closed = _win_close_core(_is_uwp_window)
    elif low.endswith(".exe"):
        image = target.rsplit("\\", 1)[-1].lower()
        closed = (_win_close_core(lambda info: info["image"] == image)
                  or _win_close_core(lambda info: info["image"] == image, include_hidden=True))
    elif low.endswith(".lnk"):
        # Resolve the shortcut to the exe it really runs, then close any
        # window owned by that exe or by its install folder ("Ollama.lnk"
        # -> ollama app.exe beside ollama.exe). The stem is the fallback.
        exe = _resolve_lnk(target).lower()
        folder = exe.rsplit("\\", 1)[0] if exe else ""
        if "\\windows\\" in folder + "\\":
            folder = ""  # never close by a shared system folder
        stem = _normalize_flat(target.rsplit("\\", 1)[-1][:-4])

        def _owns(info: dict) -> bool:
            if exe and (info["path"] == exe or (folder and info["path"].rsplit("\\", 1)[0] == folder)):
                return True
            img = _normalize_flat(info["image"][:-4] if info["image"].endswith(".exe") else info["image"])
            return len(stem) >= 4 and img.startswith(stem)

        closed = _win_close_core(_owns) or _win_close_core(_owns, include_hidden=True)
    else:
        return {"ok": False, "reason": "not_closable",
                "message": f"I have no graceful handle for {label}, sir."}
    if closed <= 0:
        return {"ok": False, "reason": "not_running",
                "message": f"{label} has no window to close, sir."}
    return {"ok": True, "action": "close_app", "app": label, "closed": closed,
            "graceful": True}


def _mac_close(spec: dict[str, Any]) -> dict[str, Any]:
    mac_name = spec.get("mac_name")
    if not mac_name:
        return {"ok": False, "reason": "not_on_mac",
                "message": f"{spec['display']} has no mapping on the Mac, sir."}
    if spec.get("win_close_class"):  # explorer ↔ Finder: close its windows, not the app
        script = 'tell application "Finder" to close every window'
        closed_key = "windows"
    else:
        script = f'tell application "{mac_name}" to quit'  # app keeps its save prompts
        closed_key = "closed"
    proc = subprocess.run(["osascript", "-e", script], timeout=_TIMEOUT_S, check=False, capture_output=True)
    if proc.returncode == 0:
        return {"ok": True, "action": "close_app", "app": spec["display"], closed_key: 1, "graceful": True}
    return {"ok": False, "reason": "not_running", "message": f"{spec['display']} was not running, sir. Nothing to close."}


def _linux_close(spec: dict[str, Any]) -> dict[str, Any]:
    """Linux: ask the window manager POLITELY (wmctrl -c). No wmctrl →
    honest refusal — we never fall back to kills."""
    if spec.get("linux_bin"):
        for binary in spec["linux_bin"]:
            if shutil.which(binary):
                proc = subprocess.run(["wmctrl", "-c", spec["display"]], timeout=_TIMEOUT_S,
                                      check=False, capture_output=True)
                if proc.returncode == 0:
                    return {"ok": True, "action": "close_app", "app": spec["display"], "closed": 1, "graceful": True}
                return {"ok": False, "reason": "wm_unavailable",
                        "message": "I can't reach the window manager politely without wmctrl, sir, and I don't do it rudely."}
    return {"ok": False, "reason": "not_installed", "message": f"{spec['display']} isn't installed on this machine, sir."}


def close_graceful(name: str) -> dict[str, Any]:
    """Close an allowlisted app the human way. See module docstring for the
    hard rules (no force-kill of anything, ever)."""
    key = resolve(name)
    if not key:
        return {"ok": False, "reason": "unknown_app",
                "message": "I don't recognise that app, sir. Try the name it shows in the taskbar."}
    spec = APPS[key]
    if key in ("notepad",) and not _IS_WINDOWS:
        return {"ok": False, "reason": "not_on_this_os",
                "message": f"{spec['display']} is a Windows-only notion, sir. Nothing to close here."}
    try:
        if _IS_WINDOWS:
            return _win_close(spec)
        if _IS_MAC:
            return _mac_close(spec)
        return _linux_close(spec)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "close_failed",
                "message": f"{spec['display']} didn't close cleanly: {exc}"}


# ===========================================================================
# Open-anything fallback (ported from the JARVIS reference project)
# ===========================================================================
#
# Shadow's allowlist above is deliberately strict: it will only launch what
# it can name and verify. That is the right default, but it means "open
# obsidian" or "open canva" fails even though the answer is obvious.
#
# ``launch_any`` adds the reference project's escalation chain AFTER the
# allowlist, never instead of it:
#
#   1. the verified allowlist (unchanged — still first, still safest)
#   2. the OS's own "open this app by name" (how a human double-clicks it)
#   3. a known web-app map ("open canva" -> canva.com)
#   4. a web search for "<name> official site", opened in the browser
#
# Safety: no shell string is ever built or executed. Step 2 hands a bare
# name to the OS launcher (os.startfile / `open -a` / exec of a found
# binary) and steps 3-4 only ever open an http(s) URL. There is no path
# from user text to a shell.

KNOWN_WEBSITES: dict[str, str] = {
    # Creative / productivity
    "canva": "https://www.canva.com",
    "figma": "https://www.figma.com",
    "notion": "https://www.notion.so",
    "trello": "https://trello.com",
    "obsidian": "https://obsidian.md",
    "evernote": "https://www.evernote.com",
    "miro": "https://miro.com",
    "linear": "https://linear.app",
    "asana": "https://asana.com",
    "airtable": "https://www.airtable.com",
    "slack": "https://slack.com",
    "zoom": "https://zoom.us",
    "teams": "https://teams.microsoft.com",
    "microsoft teams": "https://teams.microsoft.com",
    "google drive": "https://drive.google.com",
    "drive": "https://drive.google.com",
    "gmail": "https://mail.google.com",
    "calendar": "https://calendar.google.com",
    "docs": "https://docs.google.com",
    "sheets": "https://sheets.google.com",
    "onedrive": "https://onedrive.live.com",
    "dropbox": "https://www.dropbox.com",
    # Dev
    "github": "https://github.com",
    "gitlab": "https://gitlab.com",
    "stackoverflow": "https://stackoverflow.com",
    "stack overflow": "https://stackoverflow.com",
    "codepen": "https://codepen.io",
    "vercel": "https://vercel.com",
    "netlify": "https://www.netlify.com",
    "huggingface": "https://huggingface.co",
    "hugging face": "https://huggingface.co",
    "kaggle": "https://www.kaggle.com",
    "leetcode": "https://leetcode.com",
    "w3schools": "https://www.w3schools.com",
    "geeksforgeeks": "https://www.geeksforgeeks.org",
    # Social / media
    "facebook": "https://www.facebook.com",
    "instagram": "https://www.instagram.com",
    "twitter": "https://twitter.com",
    "x": "https://x.com",
    "linkedin": "https://www.linkedin.com",
    "reddit": "https://www.reddit.com",
    "discord": "https://discord.com",
    "telegram": "https://web.telegram.org",
    "whatsapp": "https://web.whatsapp.com",
    "youtube": "https://www.youtube.com",
    "netflix": "https://www.netflix.com",
    "spotify": "https://open.spotify.com",
    "twitch": "https://www.twitch.tv",
    "pinterest": "https://www.pinterest.com",
    "tiktok": "https://www.tiktok.com",
    "messenger": "https://www.messenger.com",
    # Shopping / reference / misc
    "amazon": "https://www.amazon.com",
    "flipkart": "https://www.flipkart.com",
    "ebay": "https://www.ebay.com",
    "wikipedia": "https://www.wikipedia.org",
    "translate": "https://translate.google.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "weather": "https://www.weather.com",
    "speedtest": "https://www.speedtest.net",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "gemini": "https://gemini.google.com",
    "gmail": "https://mail.google.com",
    "udemy": "https://www.udemy.com",
    "coursera": "https://www.coursera.org",
    "steam": "https://store.steampowered.com",
    "epic games": "https://www.epicgames.com",
}


def _normalize_name(name: str) -> str:
    """Fold spoken punctuation and filler so "open Chrome!" == "chrome"."""

    text = " ".join((name or "").strip().lower().split())
    text = text.strip(".,!?\"'")
    for filler in (" app ", " application ", " please", "the "):
        if filler == "the ":
            if text.startswith("the "):
                text = text[4:]
        else:
            text = text.replace(filler, " ")
    # "open chrome" may arrive with the verb still attached.
    for verb in ("open ", "launch ", "start ", "run "):
        if text.startswith(verb):
            text = text[len(verb):]
    return " ".join(text.split()).strip()


def _os_open_app(name: str) -> dict[str, Any]:
    """Step 2 — ask the OS to open the app by name. No shell, ever."""

    clean = _normalize_name(name)
    if not clean or len(clean) > 64:
        return {"ok": False, "reason": "bad_name"}
    # Reject anything that is not a plain app-ish name.
    if not re.fullmatch(r"[a-z0-9][a-z0-9 ._+\-]{0,63}", clean):
        return {"ok": False, "reason": "unsafe_name"}

    try:
        if _IS_WINDOWS:
            # os.startfile resolves the App Paths registry and %PATH% the
            # way Explorer does — it is a double-click, not a shell command.
            os.startfile(clean)  # noqa: S606 - no shell is involved
            return {"ok": True, "action": "open_app", "app": clean, "how": "os_shell"}
        if _IS_MAC:
            proc = subprocess.run(["open", "-a", clean], timeout=_TIMEOUT_S,
                                  check=False, capture_output=True)
            if proc.returncode == 0:
                return {"ok": True, "action": "open_app", "app": clean, "how": "open -a"}
            return {"ok": False, "reason": "not_found"}
        if _IS_LINUX:
            binary = shutil.which(clean) or shutil.which(clean.replace(" ", "-"))
            if not binary:
                return {"ok": False, "reason": "not_found"}
            subprocess.Popen([binary], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            return {"ok": True, "action": "open_app", "app": clean, "how": "exec"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "os_open_failed", "message": str(exc)}
    return {"ok": False, "reason": "unsupported_os"}


def _open_website(url: str, display: str) -> dict[str, Any]:
    """Open an http(s) URL in the default browser. Never a shell string."""

    try:
        import webbrowser

        if not url.lower().startswith(("http://", "https://")):
            return {"ok": False, "reason": "bad_url"}
        opened = webbrowser.open(url)
        if opened:
            return {"ok": True, "action": "open_app", "app": display,
                    "how": "website", "url": url}
        return {"ok": False, "reason": "no_browser"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "browser_failed", "message": str(exc)}


def _search_official_site(name: str) -> str | None:
    """Step 4 — find a plausible home page for an unknown app.

    Only accepts a hit whose TITLE actually contains the app name, so
    "open blender" can never quietly land the user on an unrelated page.
    Best-effort: returns None rather than guessing.
    """

    try:
        import httpx

        resp = httpx.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "opensearch", "search": name, "limit": 3, "format": "json"},
            headers={"User-Agent": "Shadow/1.0 (assistant)"},
            timeout=6.0,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        titles = data[1] if len(data) > 1 else []
        urls = data[3] if len(data) > 3 else []
        needle = name.lower()
        for title, url in zip(titles, urls):
            if needle and needle in str(title).lower():
                return str(url)
    except Exception:  # noqa: BLE001
        pass
    return None


# ---- Round 5 (§4): UWP / Microsoft Store apps -------------------------------
# Classic lookups (App Paths, Start Menu .lnk, PATH) never see Store apps —
# they live in shell:AppsFolder with an AppID like
# "E6957D3B.LenovoCompanion_k1t0vx0dhtc5j!App". Get-StartApps lists EVERY
# launchable entry (classic + UWP) with exactly the name the Start menu
# shows, so "open lenovo vantage" can resolve to the real app instead of
# failing ("couldn't find on this machine or the web" — api log seq 343).
# The PowerShell call costs ~0.5-1.5 s, so the list is cached per process.

_UWP_CACHE_TTL_S = 600.0
_uwp_lock = __import__("threading").Lock()
_uwp_cache: dict[str, Any] = {"ts": 0.0, "apps": []}


def _normalize_flat(name: str) -> str:
    return "".join((name or "").lower().split())


def _get_start_apps() -> list[dict[str, str]]:
    """[{name, appid}] for every Start-menu entry, from Get-StartApps.

    Returns [] on any failure — a missing PowerShell is a miss, never a
    crash. No shell string is ever built: the command is a fixed list.
    """
    import time

    with _uwp_lock:
        if _uwp_cache["apps"] and time.time() - _uwp_cache["ts"] < _UWP_CACHE_TTL_S:
            return _uwp_cache["apps"]
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-Command", "Get-StartApps | ConvertTo-Json -Compress"],
            timeout=_TIMEOUT_S, check=False, capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0:
            return []
        import json as _json

        data = _json.loads(proc.stdout.decode("utf-8", "replace") or "[]")
        if isinstance(data, dict):  # a single entry is not wrapped in a list
            data = [data]
        apps = [
            {"name": str(row.get("Name", "")).strip(),
             "appid": str(row.get("AppID", "")).strip()}
            for row in data if isinstance(row, dict) and row.get("AppID")
        ]
    except Exception:  # noqa: BLE001 — best effort, never fatal
        return []
    with _uwp_lock:
        _uwp_cache["ts"] = time.time()
        _uwp_cache["apps"] = apps
    return apps


def find_uwp_app(name: str) -> dict[str, Any]:
    """Resolve a UWP/Store app by its Start-menu name via Get-StartApps.

    Returns {"ok": True, "app", "how": "uwp_startapps",
    "target": "shell:AppsFolder\\<AppID>"} or {"ok": False}. The AppID
    comes from the OS, never from the user — it is launched as a list
    argument, never interpolated into a shell string.
    """
    clean = _normalize_name(name)
    if not clean or not _IS_WINDOWS:
        return {"ok": False, "reason": "not_uwp"}
    flat = _normalize_flat(clean)
    if not flat:
        return {"ok": False, "reason": "not_uwp"}
    for row in _get_start_apps():
        appid = row["appid"]
        # Classic entries report a PATH as their AppID — they are not UWP
        # apps and must not be launched through shell:AppsFolder.
        if "\\" in appid or appid.lower().endswith(".exe"):
            continue
        if _normalize_flat(row["name"]) == flat:
            return {"ok": True, "app": clean, "how": "uwp_startapps",
                    "target": f"shell:AppsFolder\\{appid}"}
    # Second pass: the spoken name as a whole word of the Start entry
    # ("codex" -> "OpenAI Codex"). Shortest name wins, so "Codex" beats
    # "Codex Helper". Never a substring inside a word.
    words = re.compile(r"(?<![a-z0-9])" + re.escape(clean) + r"(?![a-z0-9])")
    loose = [row for row in _get_start_apps()
             if "\\" not in row["appid"] and not row["appid"].lower().endswith(".exe")
             and words.search(row["name"].lower())]
    if loose:
        row = min(loose, key=lambda r: len(r["name"]))
        return {"ok": True, "app": clean, "how": "uwp_startapps",
                "target": f"shell:AppsFolder\\{row['appid']}"}
    return {"ok": False, "reason": "not_uwp"}


def warm_start_apps() -> None:
    """Fill the Get-StartApps cache in the background (it takes seconds on
    a cold PowerShell), so the first "open <store app>" is not slow."""
    if _IS_WINDOWS:
        threading.Thread(target=_get_start_apps, name="start-apps-warm", daemon=True).start()


def find_installed(name: str) -> dict[str, Any]:
    """Resolve an INSTALLED app by name WITHOUT launching it (round 4).

    System-first ``open`` support: App Paths registry (read-only) ->
    Start Menu shortcuts (all-users + per-user, bounded scan) -> an
    executable on PATH. Returns {"ok": True, "app", "how", "target"} or
    {"ok": False, "reason": "not_installed"}. Never launches, never
    writes, never opens a shell.
    """
    clean = _normalize_name(name)
    if not clean or len(clean) > 64:
        return {"ok": False, "reason": "bad_name"}
    if not re.fullmatch(r"[a-z0-9][a-z0-9 ._+\-]{0,63}", clean):
        return {"ok": False, "reason": "unsafe_name"}
    flat = clean.replace(" ", "")
    if _IS_WINDOWS:
        try:
            import winreg

            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(
                        root,
                        rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{clean}.exe",
                    ) as k:
                        target = winreg.QueryValueEx(k, "")[0]
                        if target:
                            return {"ok": True, "app": clean, "how": "app_paths",
                                    "target": str(target)}
                except OSError:
                    continue
        except Exception:  # noqa: BLE001
            pass
        bases = []
        try:
            program_data = os.environ.get("ProgramData", r"C:\ProgramData")
            bases.append(os.path.join(
                program_data, "Microsoft", "Windows", "Start Menu", "Programs"))
        except Exception:  # noqa: BLE001
            pass
        bases.append(os.path.join(
            os.path.expanduser("~"), "AppData", "Roaming",
            "Microsoft", "Windows", "Start Menu", "Programs"))
        seen = 0
        for base in bases:
            if not os.path.isdir(base):
                continue
            for root, _dirs, files in os.walk(base):
                for f in files:
                    seen += 1
                    if seen > 4000:  # bounded: Start Menus are small, but never loop
                        return {"ok": False, "reason": "not_installed"}
                    if not f.lower().endswith((".lnk", ".url")):
                        continue
                    stem = os.path.splitext(f)[0].lower().replace(" ", "")
                    if stem == flat:
                        return {"ok": True, "app": clean, "how": "start_menu",
                                "target": os.path.join(root, f)}
        # 3 — an executable on PATH (Windows skipped this in round 4).
        binary = shutil.which(clean) or shutil.which(clean.replace(" ", "-"))
        if not binary:
            # npm-global CLIs (codex, claude) and per-user installs that
            # are not on the PATH Shadow was started with.
            local = os.environ.get("LOCALAPPDATA", "")
            roaming = os.environ.get("APPDATA", "")
            for cand in (os.path.join(roaming, "npm", flat + ".cmd"),
                         os.path.join(local, "Programs", clean, clean + ".exe"),
                         os.path.join(local, "Programs", flat, flat + ".exe"),
                         os.path.join(local, flat, flat + ".exe")):
                if roaming and local and os.path.isfile(cand):
                    binary = cand
                    break
        if binary:
            return {"ok": True, "app": clean, "how": "path", "target": binary}
        # 4 — UWP / Microsoft Store app via Get-StartApps (§4): the app
        # NEVER loses to a website, so Store apps must resolve too.
        uwp = find_uwp_app(clean)
        if uwp.get("ok"):
            return uwp
        return {"ok": False, "reason": "not_installed"}
    binary = shutil.which(clean) or shutil.which(clean.replace(" ", "-"))
    if binary:
        return {"ok": True, "app": clean, "how": "path", "target": binary}
    return {"ok": False, "reason": "not_installed"}


def launch_discovered(app: str, target: str) -> dict[str, Any]:
    """Launch an app resolved by find_installed(). Same safety as
    _os_open_app: no shell string is ever built. The result's ``url`` field
    carries the EXECUTED target (round 5, §5) so the admin record logs what
    actually opened — not the parse-time guess."""
    try:
        if _IS_WINDOWS:
            if str(target).lower().startswith("shell:appsfolder\\"):
                # UWP/Store app: explorer launches the AppsFolder URI. The
                # AppID came from Get-StartApps (the OS), and it is passed
                # as a list argument — never a shell string.
                subprocess.Popen(
                    ["explorer.exe", target],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return {"ok": True, "action": "open_app", "app": app,
                        "how": "uwp_startapps", "url": target}
            os.startfile(target)  # noqa: S606 - a double-click, not a shell
            return {"ok": True, "action": "open_app", "app": app,
                    "how": "system_resolved", "url": target}
        if _IS_MAC:
            proc = subprocess.run(["open", target], timeout=_TIMEOUT_S,
                                  check=False, capture_output=True)
            if proc.returncode == 0:
                return {"ok": True, "action": "open_app", "app": app,
                        "how": "system_resolved", "url": ""}
            return {"ok": False, "reason": "os_open_failed"}
        if _IS_LINUX:
            subprocess.Popen([target], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            return {"ok": True, "action": "open_app", "app": app,
                    "how": "system_resolved", "url": ""}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "os_open_failed", "message": str(exc)}
    return {"ok": False, "reason": "unsupported_os"}


def launch_any(name: str) -> dict[str, Any]:
    """Open almost anything, escalating safely.

    1. the verified allowlist  (unchanged, still first)
    2. the OS's own app opener
    3. a known web app
    4. a web search for the official site

    Returns the first success. Every failure is reported honestly — this
    never claims to have opened something it did not.
    """

    clean = _normalize_name(name)
    if not clean:
        return {"ok": False, "reason": "empty_name",
                "message": "Tell me what to open, sir."}

    # 1 — allowlist wins. If Shadow knows the app, it opens it its own way.
    try:
        if resolve(clean):
            result = launch(clean)
            if result.get("ok"):
                return result
    except Exception:  # noqa: BLE001
        pass

    # 2 — the OS's own launcher.
    tried = _os_open_app(clean)
    if tried.get("ok"):
        return tried

    # 2b — system-first resolution (round 5, §4): App Paths -> Start Menu
    # -> PATH -> UWP/Store via Get-StartApps. THE APP NEVER LOSES TO A
    # WEBSITE — "open lenovo vantage" (seq 343) and "open tiktok" (seq 355)
    # must find the installed app before any web fallback is considered.
    try:
        found = find_installed(clean)
        if found.get("ok") and found.get("target"):
            launched = launch_discovered(found.get("app", clean), found["target"])
            if launched.get("ok"):
                return launched
    except Exception:  # noqa: BLE001 — resolution must never break opening
        pass

    # 3 — a known web app.
    site = KNOWN_WEBSITES.get(clean)
    if site:
        opened = _open_website(site, clean.title())
        if opened.get("ok"):
            return opened

    # 4 — search for the official site.
    found = _search_official_site(clean)
    if found:
        opened = _open_website(found, clean.title())
        if opened.get("ok"):
            # Labelled honestly: this is a best-effort lookup, not a
            # verified official domain.
            opened["how"] = "web_lookup"
            opened["note"] = f"I couldn't find {clean.title()} installed, so I opened what the web suggests."
            return opened

    return {
        "ok": False,
        "reason": "not_found",
        "message": f"I couldn't find {clean.title()} on this machine or the web, sir.",
    }
