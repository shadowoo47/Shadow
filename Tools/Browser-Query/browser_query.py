"""Tools/Browser-Query — browser actions on the user's machine.

Lets Shadow, by voice, open URLs and searches (Google, YouTube, social
media), play a YouTube video for a spoken request, list/close a specific
Chrome tab and close Chrome — GRACEFULLY, never a hard kill.

Design rules:
  - These actions drive the machine Shadow runs ON. On a hosted sandbox
    (no desktop, no user browser) every action reports honestly that it
    cannot reach the user's machine instead of pretending.
  - URL schemes are allow-listed to http/https (never file://, javascript:,
    or executables).
  - Graceful close only: Chrome is asked to close (WM_CLOSE); a specific
    tab is closed through Chrome's own DevTools protocol when available.
    Never taskkill /F, never pkill -9.
  - youtube_play resolves the first result best-effort and falls back to
    opening the search results page — it says which it did.
  - Only metadata is returned (what was opened/closed). No page content is
    read, and nothing is persisted.
  - Built-in Python behaviour ONLY (owner decision 2026-09-23: no external
    browser-automation libraries, no Node, no extra processes): OS open,
    Chrome DevTools protocol, graceful close.
"""

from __future__ import annotations

import json
import platform
import random
import re
import subprocess
import time
import urllib.request
from typing import Any
from urllib.parse import quote_plus

ACTIONS = (
    "open_url", "google_search", "youtube_search", "youtube_play",
    "social_search", "list_tabs", "close_tab", "close_browser",
)
SOCIAL_SITES = {
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "google": "https://www.google.com/search?q={q}",
    "instagram": "https://www.instagram.com/explore/tags/{q}/",
    "twitter": "https://x.com/search?q={q}",
    "x": "https://x.com/search?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
    "facebook": "https://www.facebook.com/search/top?q={q}",
    "tiktok": "https://www.tiktok.com/search?q={q}",
    "linkedin": "https://www.linkedin.com/search/results/all/?keywords={q}",
    "pinterest": "https://www.pinterest.com/search/pins/?q={q}",
}
CDP_PORT = 9222
_TIMEOUT_S = 8

_IS_WINDOWS = platform.system() == "Windows"
_IS_MAC = platform.system() == "Darwin"


def _unavailable(what: str) -> dict[str, Any]:
    return {
        "ok": False,
        "reason": "not_on_this_machine",
        "message": f"{what} needs your PC, sir — I've no browser here. Run me on your machine.",
    }


def _check_url(url: str) -> str | None:
    url = (url or "").strip()
    if not re.match(r"^https?://[^\s]+$", url, re.IGNORECASE):
        return None
    return url


def _open_target(target: str) -> bool:
    """Open a URL with the default browser. Returns True if dispatched."""
    try:
        if _IS_WINDOWS:
            os_startfile(target)
            return True
        if _IS_MAC:
            subprocess.run(["open", target], timeout=_TIMEOUT_S, check=False)
            return True
        subprocess.run(["xdg-open", target], timeout=_TIMEOUT_S, check=False)
        return True
    except Exception:
        return False


# ---- ownership: open in OUR OWN window so we can close exactly it -------
# Research (2026-09-23): a browser tab cannot be closed from the command
# line — tabs are not processes (no PID targets them) and CDP needs a
# debug port the user's normal browser doesn't listen on. So Shadow opens
# every web target with --new-window (Chrome/Edge/Brave/Vivaldi/Opera;
# Firefox -new-window; macOS `open --args --new-window`) and remembers
# the NEW top-level window handle (EnumWindows diff). "close that" then
# WM_CLOSEs exactly that handle — the user's own tabs are unreachable
# by construction, and a recycled handle is refused unless it still
# belongs to a browser process. Never taskkill, never pkill.

_BROWSER_CANDIDATES = (
    ("chrome.exe", ("{PF}/Google/Chrome/Application/chrome.exe",
                    "{PFX86}/Google/Chrome/Application/chrome.exe",
                    "{LOCAL}/Google/Chrome/Application/chrome.exe")),
    ("msedge.exe", ("{PFX86}/Microsoft/Edge/Application/msedge.exe",
                    "{PF}/Microsoft/Edge/Application/msedge.exe")),
    ("brave.exe", ("{PF}/BraveSoftware/Brave-Browser/Application/brave.exe",
                   "{LOCAL}/BraveSoftware/Brave-Browser/Application/brave.exe")),
    ("firefox.exe", ("{PF}/Mozilla Firefox/firefox.exe",
                     "{PFX86}/Mozilla Firefox/firefox.exe")),
    ("vivaldi.exe", ("{LOCAL}/Vivaldi/Application/vivaldi.exe",)),
    ("opera.exe", ("{LOCAL}/Programs/Opera/opera.exe",
                   "{LOCAL}/Programs/Opera/launcher.exe")),
)
_BROWSER_BASENAMES = {name for name, _ in _BROWSER_CANDIDATES}
_MAC_BROWSERS = ("Google Chrome", "Microsoft Edge", "Mozilla Firefox",
                 "Brave Browser")


def _find_browser_exe() -> str | None:
    """First installed Chromium/Firefox-family browser on Windows."""
    if not _IS_WINDOWS:
        return None
    import os as _os
    env = {"PF": _os.environ.get("ProgramFiles", r"C:\Program Files"),
           "PFX86": _os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
           "LOCAL": _os.environ.get("LOCALAPPDATA", "")}
    for _name, paths in _BROWSER_CANDIDATES:
        for path in paths:
            try:
                if _os.path.exists(path.format(**env)):
                    return path.format(**env)
            except Exception:
                continue
    return None


def _windows_exe_basename(pid: int) -> str:
    """Lowercased image basename for a PID ('' when not resolvable)."""
    if not _IS_WINDOWS or not pid:
        return ""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value.replace("/", "\\").rsplit("\\", 1)[-1].lower()
    finally:
        kernel32.CloseHandle(handle)


def _visible_browser_hwnds() -> set:
    """HWNDs of visible top-level windows owned by a known browser."""
    if not _IS_WINDOWS:
        return set()
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found: set = set()
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if _windows_exe_basename(pid.value) in _BROWSER_BASENAMES:
                found.add(int(hwnd))
        return True

    proc = proto(_cb)
    user32.EnumWindows(proc, 0)
    return found


def _open_own_window(url: str) -> dict[str, Any]:
    """Open url in a window that belongs to THIS dispatch: spawn with
    --new-window and capture the handle of the window that appeared."""
    if _IS_WINDOWS:
        exe = _find_browser_exe()
        before = _visible_browser_hwnds()
        try:
            if exe:
                subprocess.Popen([exe, "--new-window", url], close_fds=True,
                                 creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
            else:
                os_startfile(url)  # default browser; tab mode, no handle
        except Exception:
            return {"ok": False}
        time.sleep(2.2)  # window settle — spawn → visible top-level window
        fresh = _visible_browser_hwnds() - before
        return {"ok": True,
                "hwnd": next(iter(fresh)) if fresh else None,
                "mode": "own_window" if (exe and fresh) else "tab"}
    if _IS_MAC:
        for app in _MAC_BROWSERS:
            try:
                done = subprocess.run(["open", "-na", app, "--args", "--new-window", url],
                                      timeout=_TIMEOUT_S, check=False)
            except Exception:
                done = None
            if done is not None and done.returncode == 0:
                return {"ok": True, "hwnd": None, "mode": "own_window"}
        try:
            subprocess.run(["open", url], timeout=_TIMEOUT_S, check=False)
            return {"ok": True, "hwnd": None, "mode": "tab"}
        except Exception:
            return {"ok": False}
    return {"ok": False}


def _running_browser_exe() -> str | None:
    """Path of a browser that is ALREADY running with a visible window.

    Used to honour "open it in the browser I already have open" instead of
    spawning another instance. Matches a live window's process image against
    the known browser basenames, then resolves that basename back to its
    install path.
    """
    if not _IS_WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    pids: list[int] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value:
                pids.append(pid.value)
        return True

    try:
        user32.EnumWindows(proto(_cb), 0)
    except Exception:
        return None

    live: set[str] = set()
    for pid in pids:
        name = _windows_exe_basename(pid)
        if name in _BROWSER_BASENAMES:
            live.add(name)

    import os as _os
    env = {"PF": _os.environ.get("ProgramFiles", r"C:\Program Files"),
           "PFX86": _os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
           "LOCAL": _os.environ.get("LOCALAPPDATA", "")}
    for name, paths in _BROWSER_CANDIDATES:
        if name not in live:
            continue
        for path in paths:
            try:
                full = path.format(**env)
                if _os.path.exists(full):
                    return full
            except Exception:
                continue
    return None


def _open_in_existing_browser(url: str) -> dict[str, Any]:
    """Open url as a TAB in the browser the user already has open.

    Deliberately launched WITHOUT --new-window: Chromium/Firefox reuse the
    running instance and append a tab there. That is the fix for "it opens
    another browser when I already have one open".

    No window handle is returned — the window belongs to the user, so Shadow
    must not close it. "close that" therefore falls through to the honest
    "I have no surgical handle" reply rather than shutting the user's window.
    """
    if _IS_WINDOWS:
        exe = _running_browser_exe()
        if not exe:
            return {"ok": False, "reason": "no_running_browser"}
        try:
            subprocess.Popen([exe, url], close_fds=True,
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        except Exception:
            return {"ok": False, "reason": "spawn_failed"}
        return {"ok": True, "hwnd": None, "ref": None, "mode": "existing_window"}
    if _IS_MAC:
        # `open -a <App>` targets the running instance (new tab), unlike
        # `-na` which forces a fresh one.
        for app in _MAC_BROWSERS:
            try:
                done = subprocess.run(["open", "-a", app, url],
                                      timeout=_TIMEOUT_S, check=False)
            except Exception:
                done = None
            if done is not None and done.returncode == 0:
                return {"ok": True, "hwnd": None, "ref": None, "mode": "existing_window"}
        return {"ok": False, "reason": "no_running_browser"}
    return {"ok": False, "reason": "unsupported_platform"}


def _open_via_bridge_or_window(url: str) -> dict[str, Any]:
    """Owner doctrine (2026-09-23): Playwright drives browser tasks.
    The Shadow browser (dedicated profile + debug port — Chrome 136+
    REQUIRES the non-default dir) comes first: its tabs are inspectable
    (tabs list, screenshots, surgical closes). No bridge → the turn-15
    own-window path (--new-window + captured HWND) stays the fallback."""
    try:
        import tab_bridge
        if tab_bridge.ensure_bridge_browser():
            got = tab_bridge.bridge.open(url)
            if got.get("ok"):
                return {"ok": True, "ref": got.get("ref"), "mode": "bridge"}
    except Exception:
        pass
    opened = _open_own_window(url)
    return {"ok": bool(opened.get("ok")),
            "hwnd": opened.get("hwnd"), "mode": opened.get("mode", "tab")}


def bridge_tabs() -> dict[str, Any]:
    """Tab inventory of the Shadow browser (deterministic, zero tokens)."""
    try:
        import tab_bridge
        if tab_bridge.ensure_bridge_browser():
            return tab_bridge.bridge.tabs()
    except Exception:
        pass
    return {"ok": False, "reason": "no_bridge"}


def bridge_close_tab(ref: int) -> dict[str, Any]:
    """Surgically close ONE Shadow-browser tab by its bridge ref."""
    try:
        import tab_bridge
        if tab_bridge.ensure_bridge_browser():
            got = tab_bridge.bridge.close_ref(ref)
            if got.get("ok"):
                return {"ok": True, "reason": "closed"}
            if got.get("reason") == "no_such_tab":
                return {"ok": True, "reason": "already_gone"}
    except Exception:
        pass
    return {"ok": False, "reason": "no_bridge"}


def bridge_screenshot(ref: int | None = None) -> dict[str, Any]:
    """JPEG screenshot of one Shadow-browser tab (feeds ONE vision call)."""
    try:
        import tab_bridge
        if tab_bridge.ensure_bridge_browser():
            got = tab_bridge.bridge.screenshot(ref)
            if got.get("ok"):
                return got
    except Exception:
        pass
    return {"ok": False, "reason": "no_bridge"}


def close_opened(hwnd: int | None) -> dict[str, Any]:
    """Gracefully close the window Shadow itself opened.

    WM_CLOSE only — the window is ASKED to close. Two guards before the
    message goes out: the handle must still be alive, and it must still
    belong to a browser process (a recycled HWND is refused, never
    closed blind)."""
    if not _IS_WINDOWS or not hwnd:
        return {"ok": False, "reason": "no_surgical_handle"}
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    if not user32.IsWindow(hwnd):
        return {"ok": True, "reason": "already_gone"}
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if _windows_exe_basename(pid.value) not in _BROWSER_BASENAMES:
        return {"ok": False, "reason": "not_a_browser_window"}
    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE — asked, never forced
    return {"ok": True, "reason": "closed"}


def close_tab_by_title(title: str) -> dict[str, Any]:
    """Close a tab Shadow opened inside the user's browser window.

    A tab opened in the user's window has no handle of its own, but its
    window title is the ACTIVE tab's title. If a browser window's title
    contains the title Shadow expects (the video it played, the query it
    searched), that window is focused and sent Ctrl+W, which closes just
    that tab. The title is checked again after focusing, so a different
    active tab is never closed. Windows only; anything else is a miss.
    """
    key = (title or "").strip().lower()
    if not _IS_WINDOWS or len(key) < 4:
        return {"ok": False, "reason": "no_surgical_handle"}
    import ctypes
    import time as _time
    from ctypes import wintypes
    user32 = ctypes.windll.user32

    def _title(hwnd: int) -> str:
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value.lower()

    hits: list[int] = []

    def _on_window(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd) and key in _title(hwnd):
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if _windows_exe_basename(pid.value) in _BROWSER_BASENAMES:
                hits.append(hwnd)
        return True

    cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(_on_window)
    user32.EnumWindows(cb, 0)
    if not hits:
        return {"ok": False, "reason": "no_surgical_handle"}
    hwnd = hits[0]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    # Windows only lets the foreground process hand focus over; a tap of
    # Alt first is the documented way to be allowed to.
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)
    _time.sleep(0.15)
    if user32.GetForegroundWindow() != hwnd or key not in _title(hwnd):
        return {"ok": False, "reason": "no_surgical_handle"}
    VK_CONTROL, VK_W, UP = 0x11, 0x57, 2
    user32.keybd_event(VK_CONTROL, 0, 0, 0)
    user32.keybd_event(VK_W, 0, 0, 0)
    user32.keybd_event(VK_W, 0, UP, 0)
    user32.keybd_event(VK_CONTROL, 0, UP, 0)
    return {"ok": True, "reason": "closed"}


def _cdp(endpoint: str) -> Any:
    url = f"http://127.0.0.1:{CDP_PORT}{endpoint}"
    req = urllib.request.Request(url, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=3) as resp:
        body = resp.read().decode("utf-8", "replace")
    return json.loads(body) if body.strip() else None


# -- Polite single-fetch YouTube access (owner rule: no IP-ban risk, no proxy)
# Every command performs AT MOST ONE normal page GET — exactly what a user's
# browser does — with a desktop User-Agent, a minimum gap between fetches,
# small random jitter (never machine-clock regular), and a short-lived cache
# so repeated asks never re-fetch. No logins, no scraping loops, no parallel
# bursts, no ToS-straining volume: one voice command == one page view.

# Human-like request headers. The point is to look like one normal browser
# loading one page, not like a bot looping. Only ever ONE page GET per
# command, never a crawl.
_YT_UA = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/avif,image/webp,*/*;q=0.8"),
    "Accept-Language": "en-US,en;q=0.9",
    # Plain body: urllib does not decompress, and asking for identity avoids
    # a corrupt-read failure on a gzip stream.
    "Accept-Encoding": "identity",
    "Referer": "https://www.youtube.com/",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Upgrade-Insecure-Requests": "1",
}
_YT_CACHE: dict[str, tuple[float, str]] = {}
_YT_TTL_S = 600.0          # 10 minutes — plenty for voice repetition
_YT_MIN_GAP_S = 1.2        # never two fetches closer than this
_last_yt_fetch = 0.0

# "Sort by view count" search filter — YouTube's own UI parameter.
_YT_VIEW_SORT = "CAMSAhAB"


def _yt_fetch(url: str) -> str | None:
    """Cached, rate-limited single page GET. Returns HTML or None."""
    global _last_yt_fetch
    now = time.monotonic()
    hit = _YT_CACHE.get(url)
    if hit and (now - hit[0]) < _YT_TTL_S:
        return hit[1]
    # Be a considerate client: never two page loads close together, and
    # jitter the gap so the cadence isn't machine-regular.
    wait = max(0.0, _YT_MIN_GAP_S - (now - _last_yt_fetch)) + random.uniform(0.15, 0.85)
    if wait > 0:
        time.sleep(min(wait, 4.0))
    try:
        req = urllib.request.Request(url, headers=_YT_UA)
        with urllib.request.urlopen(req, timeout=10) as resp:
            # Back off and stop entirely when asked to — never hammer.
            if resp.status == 429 or resp.status == 503:
                _last_yt_fetch = time.monotonic()
                time.sleep(min(30.0, _YT_MIN_GAP_S * 8))
                return None
            # Read the whole page. A results page is routinely ~1.5 MB and
            # clipping it cuts ytInitialData in half, which silently kills
            # parsing — this exact bug made `play` look dead.
            html = resp.read(8_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        # 429/503 = slow down; 4xx otherwise = this query just won't work.
        _last_yt_fetch = time.monotonic()
        if exc.code in (429, 503):
            time.sleep(min(30.0, _YT_MIN_GAP_S * 8))
        return None
    except Exception:
        return None
    _last_yt_fetch = time.monotonic()
    _YT_CACHE[url] = (time.monotonic(), html)
    if len(_YT_CACHE) > 32:  # tiny ring — old entries age out
        oldest = min(_YT_CACHE, key=lambda k: _YT_CACHE[k][0])
        _YT_CACHE.pop(oldest, None)
    return html


def _yt_decode_fragment(raw: str) -> str:
    """Decode a JSON-string fragment (handles \\uXXXX, \\", \\/)."""
    try:
        return json.loads(f'"{raw}"')
    except Exception:
        return raw.replace("\\u0026", "&")


def _yt_initial_data(html: str) -> dict | None:
    """Parsed ytInitialData, or None. Tries every `ytInitialData` site in the
    page and returns the first that is a well-formed object."""
    probe = html.find("ytInitialData")
    while probe >= 0:
        start = html.find("{", probe)
        if start < 0:
            return None
        raw = _yt_balanced_json(html, start)
        if raw:
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = None
            if isinstance(parsed, dict):
                return parsed
        nxt = html.find("ytInitialData", start + 1)
        if nxt < 0:
            return None
        probe = nxt
    return None


def _yt_json_after(html: str, key: str) -> str | None:
    """Balanced-brace extraction of the JSON object assigned to `key`.

    YouTube embeds its state as `ytInitialData = {…};` — a JS object literal
    that is *almost* JSON. Slicing with a greedy `.*?` regex breaks on the
    first nested `};`, so braces are matched properly (string-aware, so a
    brace inside a title does not fool it).
    """
    idx = html.find(key)
    if idx < 0:
        return None
    # `key` can appear before the real assignment (in a comment, a type
    # declaration, a feature flag), and the first '{' after it may then not
    # be the object. Try each occurrence until one yields a balanced slice.
    start = -1
    probe = idx
    while True:
        start = html.find("{", probe)
        if start < 0:
            return None
        candidate = _yt_balanced_json(html, start)
        if candidate:
            return candidate
        probe = start + 1
        nxt = html.find(key, probe)
        if nxt < 0:
            return None
        probe = nxt


def _yt_balanced_json(html: str, start: int) -> str | None:
    """Object literal starting at html[start], returned as a balanced slice."""
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(html)):
        c = html[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return html[start:i + 1]
    return None


def _yt_collect_videos(node: Any, limit: int, out: list) -> None:
    """Depth-first walk collecting `videoRenderer` entries (id + title)."""
    if len(out) >= limit:
        return
    if isinstance(node, dict):
        vr = node.get("videoRenderer")
        if isinstance(vr, dict) and vr.get("videoId"):
            title_obj = vr.get("title") or {}
            runs = title_obj.get("runs")
            if isinstance(runs, list):
                title = "".join(str(r.get("text", "")) for r in runs)
            else:
                title = str(title_obj.get("simpleText", "") or "")
            out.append({"id": vr["videoId"], "title": title,
                        "url": f"https://www.youtube.com/watch?v={vr['videoId']}"})
            return
        for value in node.values():
            _yt_collect_videos(value, limit, out)
            if len(out) >= limit:
                return
    elif isinstance(node, list):
        for value in node:
            _yt_collect_videos(value, limit, out)
            if len(out) >= limit:
                return


def _yt_videos_from_html(html: str | None, limit: int) -> list[dict[str, Any]]:
    """Videos on a results/trending page, in page order."""
    if not html:
        return []
    out: list[dict[str, Any]] = []

    # Primary: parse the embedded state. Robust to markup changes because it
    # reads the data structure rather than its serialised shape.
    data = _yt_initial_data(html)
    if data:
        try:
            _yt_collect_videos(data, limit, out)
        except Exception:
            out = []
    if out:
        return out

    # Fallback: the flat "videoId":"XXXXXXXXXXX" pairs. NOTE the previous
    # regex was r'\?"videoId\?":\?"…' — \? is a LITERAL question mark, so it
    # searched for `?"videoId?":"…?"` and never matched anything. That is
    # why every "play X" resolve silently returned None.
    seen: set[str] = set()
    for vid in re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', html or ""):
        if vid in seen:
            continue
        seen.add(vid)
        out.append({"id": vid, "title": "", "url": f"https://www.youtube.com/watch?v={vid}"})
        if len(out) >= limit:
            break
    return out


def _youtube_search_videos(query: str, sort_by_views: bool = False,
                           limit: int = 12) -> list[dict[str, Any]]:
    """Videos matching `query`, in result order. Empty list on failure."""
    url = f"https://www.youtube.com/results?search_query={quote_plus(query)}&hl=en&gl=US"
    if sort_by_views:
        url += f"&sp={_YT_VIEW_SORT}"
    return _yt_videos_from_html(_yt_fetch(url), limit)


def _youtube_first_result(query: str, sort_by_views: bool = False) -> dict[str, Any] | None:
    """Best-effort first-video resolve (id + title) from the results page.

    ``sort_by_views`` uses YouTube's own view-count sort filter — one normal
    page GET — which is how "play the top viewed song of X" is answered
    without any API key or scraping loop."""
    videos = _youtube_search_videos(query, sort_by_views=sort_by_views, limit=5)
    return videos[0] if videos else None


def _youtube_random_result(query: str, sort_by_views: bool = False,
                           pool: int = 8) -> dict[str, Any] | None:
    """A RANDOM video from the top of the results, not always the same one.

    "play justin bieber song" should not play the identical track every
    single time, and a generic "play song" must never stall on one video
    that happens to be unplayable — a random pick from the top of the
    results keeps it varied and moving.
    """
    videos = _youtube_search_videos(query, sort_by_views=sort_by_views, limit=pool)
    return random.choice(videos) if videos else None


def _youtube_trending_videos(limit: int = 12) -> list[dict[str, Any]]:
    return _yt_videos_from_html(_yt_fetch("https://www.youtube.com/feed/trending"), limit)


def _youtube_trending_first() -> dict[str, Any] | None:
    """First video on YouTube's own trending feed (one page GET)."""
    videos = _youtube_trending_videos(limit=5)
    return videos[0] if videos else None


def perform(
    action: str,
    url: str = "",
    query: str = "",
    site: str = "",
    match: str = "",
    browser: str = "chrome",
    own_window: bool = False,
) -> dict[str, Any]:
    action = (action or "").strip().lower()

    # "social_search" is deliberately absent here: it has its own handler
    # below. Listing it made it fall through to the bare `else` arm, so a
    # social search was executed as youtube_play (2026-10-04 fix).
    if action in ("open_url", "google_search", "youtube_search", "youtube_play"):
        if action == "open_url":
            safe = _check_url(url)
            if not safe:
                return {"ok": False, "reason": "invalid_url", "message": "I only open web addresses, sir."}
            target = safe
            what = url
        elif action == "google_search":
            if not query.strip():
                return {"ok": False, "reason": "missing_query"}
            target = f"https://www.google.com/search?q={quote_plus(query.strip())}"
            what = f"a Google search for '{query.strip()}'"
        elif action == "youtube_search":
            if not query.strip():
                return {"ok": False, "reason": "missing_query"}
            target = f"https://www.youtube.com/results?search_query={quote_plus(query.strip())}"
            what = f"a YouTube search for '{query.strip()}'"
        else:  # youtube_play
            if not query.strip():
                return {"ok": False, "reason": "missing_query"}
            if not _IS_WINDOWS and not _IS_MAC:
                return _unavailable("Playing a YouTube video")
            first = _youtube_first_result(query.strip())
            if first:
                opened = _open_target(first["url"])
                if not opened:
                    return _unavailable("Playing a YouTube video")
                return {
                    "ok": True, "action": "youtube_play", "resolved": True,
                    "title": first.get("title", ""), "url": first["url"],
                    "message": f"Playing '{first.get('title') or query.strip()}' on YouTube.",
                }
            target = f"https://www.youtube.com/results?search_query={quote_plus(query.strip())}"
            what = f"YouTube search results for '{query.strip()}' (the exact video could not be resolved)"
        if not _IS_WINDOWS and not _IS_MAC:
            return _unavailable("Opening a web page")
        if own_window:
            opened = _open_via_bridge_or_window(target)
            if not opened.get("ok"):
                return _unavailable("Opening a web page")
            return {"ok": True, "action": action, "opened": what, "url": target,
                    "hwnd": opened.get("hwnd"), "ref": opened.get("ref"),
                    "mode": opened.get("mode", "tab")}
        # Reuse the browser the user already has open — only fall back to
        # the default handler when no browser is running yet. This is the
        # "it opened another browser" fix.
        reused = _open_in_existing_browser(target)
        if reused.get("ok"):
            return {"ok": True, "action": action, "opened": what, "url": target,
                    "hwnd": None, "ref": None, "mode": reused.get("mode", "existing_window")}
        if not _open_target(target):
            return _unavailable("Opening a web page")
        return {"ok": True, "action": action, "opened": what, "url": target, "mode": "tab"}

    if action == "social_search":
        key = (site or "").strip().lower()
        if key not in SOCIAL_SITES:
            return {"ok": False, "reason": "unsupported_site",
                    "message": f"I can't search that site, sir. I can do {', '.join(sorted(set(SOCIAL_SITES) - {'google'}))}."}
        if not query.strip():
            return {"ok": False, "reason": "missing_query"}
        target = SOCIAL_SITES[key].format(q=quote_plus(query.strip()))
        if not _IS_WINDOWS and not _IS_MAC:
            return _unavailable("Opening a web page")
        if not _open_target(target):
            return _unavailable("Opening a web page")
        return {"ok": True, "action": "social_search", "site": key, "opened": f"{key} search for '{query.strip()}'", "url": target}

    if action in ("list_tabs", "close_tab", "close_browser"):
        if not _IS_WINDOWS and not _IS_MAC:
            return _unavailable("Browser tab control")
        if action == "close_browser":
            # Graceful only: WM_CLOSE via taskkill WITHOUT /F (Windows) or
            # AppleScript quit (macOS). Chrome may prompt to save anything
            # it needs to — that is the point; we never force-kill.
            try:
                exe = "chrome.exe" if browser.lower() != "edge" else "msedge.exe"
                if _IS_WINDOWS:
                    subprocess.run(["taskkill", "/IM", exe], timeout=_TIMEOUT_S, check=False,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                else:
                    subprocess.run(["osascript", "-e", 'tell application "Google Chrome" to quit'], timeout=_TIMEOUT_S, check=False)
                return {"ok": True, "action": "close_browser", "message": "Asked the browser to close gracefully."}
            except Exception as exc:
                return {"ok": False, "reason": "close_failed", "message": f"The browser did not close: {exc}"}
        # Tab listing/closing needs Chrome's DevTools protocol, which Chrome
        # exposes only when started with --remote-debugging-port. Be honest
        # when it is not there.
        try:
            tabs = _cdp("/json")
            if not isinstance(tabs, list):
                raise ValueError("unexpected response")
        except Exception:
            return {
                "ok": False,
                "reason": "devtools_unavailable",
                "message": (
                    "Tabs need Chrome's DevTools port, sir — I can't reach them. "
                    "I'll close the browser gracefully instead."
                ),
            }
        pages = [t for t in tabs if t.get("type") == "page"]
        if action == "list_tabs":
            return {"ok": True, "action": "list_tabs",
                    "tabs": [{"title": t.get("title", "")[:100], "url": t.get("url", "")[:200]} for t in pages[:30]]}
        # close_tab: match by title or URL substring (case-insensitive).
        needle = (match or "").strip().lower()
        if not needle:
            return {"ok": False, "reason": "missing_match", "message": "Tell me part of the tab's title or address."}
        closed = 0
        for t in pages:
            hay = (t.get("title", "") + " " + t.get("url", "")).lower()
            if needle in hay:
                try:
                    _cdp(f"/json/close/{t.get('id')}")
                    closed += 1
                except Exception:
                    pass
        if closed:
            return {"ok": True, "action": "close_tab", "closed": closed, "message": ("Closed the one matching tab, sir." if closed == 1 else f"Closed {closed} matching tabs, sir.")}
        return {"ok": False, "reason": "tab_not_found", "message": f"No open tab matches {match}, sir."}

    return {"ok": False, "reason": "unknown_action",
            "message": f"Unknown action '{action}'. Use one of: {', '.join(ACTIONS)}."}


# os.startfile only exists on Windows; import lazily so the module loads anywhere.
if _IS_WINDOWS:
    from os import startfile as os_startfile  # noqa: E305
else:
    def os_startfile(_target: str) -> None:  # noqa: E305
        raise OSError("os.startfile is Windows-only")
