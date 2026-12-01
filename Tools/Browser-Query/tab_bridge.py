"""Tab bridge — Playwright sidecar driver + the ONE direct vision call.

Owner doctrine (2026-09-23): Playwright (Node import, playwright-core,
Apache-2.0) handles BROWSER tasks; LLM tokens flow ONLY where semantics
are genuinely needed — and then as ONE direct call with NO tool loop
(tool loops re-send context + schemas every round; one vision call is
the cheapest honest answer).

Bridge tiers:
  Tier 0 — zero tokens: tabs list/count, close tab by ref/domain,
           open (inside Shadow's own debug browser).
  Tier 1 — ONE direct vision call, no tools: "what's in the tab?" →
           sidecar screenshot → vision_describe() → one spoken sentence.
  Tier 2 — ONE tiny text call, no tools: fuzzy tab references ("close
           the tab with the recipe") → tab titles as plain text → the
           model picks an index → we close it.

The bridge attaches ONLY to the Shadow browser (dedicated --user-data-dir
+ --remote-debugging-port=9222, required by Chrome 136+ anyway): the
user's personal browser is unreachable BY DESIGN — the ownership line
holds. Everything fails honestly ("no bridge") instead of pretending.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

CDP_PORT = 9222
CDP_URL = f"http://127.0.0.1:{CDP_PORT}"
_SIDECAR_DIR = Path(__file__).resolve().parent / "playwright_sidecar"
_REQ_TIMEOUT = 25.0


CDP_PORT = 9222
CDP_URL = f"http://127.0.0.1:{CDP_PORT}"
_SIDECAR_DIR = Path(__file__).resolve().parent / "playwright_sidecar"
_REQ_TIMEOUT = 25.0


class Bridge:
    """Long-lived sidecar process speaking one-JSON-per-line stdio."""

    def __init__(self, command: list[str] | None = None, cdp_url: str = CDP_URL) -> None:
        self._command = command  # None → real node sidecar
        self._cdp_url = cdp_url
        self._proc: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._req_id = 0
        self._dead_reason = ""

    # -- process -----------------------------------------------------------
    def _start(self) -> bool:
        cmd = self._command or ["node", str(_SIDECAR_DIR / "sidecar.mjs")]
        try:
            self._proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, bufsize=1,
                env={**os.environ, "CDP_URL": self._cdp_url},
            )
            return True
        except Exception:
            self._proc = None
            self._dead_reason = "sidecar_missing"
            return False

    def stop(self) -> None:
        with self._lock:
            if self._proc:
                try:
                    self._proc.stdin.close()
                    self._proc.wait(timeout=3)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
            self._proc = None

    # -- protocol ------------------------------------------------------------
    def call(self, op: str, timeout: float = _REQ_TIMEOUT, **args: Any) -> dict[str, Any]:
        """One request → one response dict. Honest failure, never raises."""
        with self._lock:
            if self._proc is None and not self._start():
                return {"ok": False, "reason": self._dead_reason or "sidecar_missing"}
            self._req_id += 1
            req_id = self._req_id
            line = json.dumps({"id": req_id, "op": op, **args})
            try:
                assert self._proc is not None and self._proc.stdin and self._proc.stdout
                self._proc.stdin.write(line + "\n")
                self._proc.stdin.flush()
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    raw = self._proc.stdout.readline()
                    if not raw:
                        raise BrokenPipeError("sidecar_closed")
                    raw = raw.strip()
                    if not raw:
                        continue
                    resp = json.loads(raw)
                    if resp.get("id") != req_id:
                        continue  # foreign/legacy line — keep waiting
                    if resp.get("ok"):
                        return {"ok": True, **(resp.get("data") or {})}
                    err = str(resp.get("error") or "bridge_error")
                    if "ECONNREFUSED" in err or "connectOverCDP" in err:
                        err = "no_bridge"
                    return {"ok": False, "reason": err}
                return {"ok": False, "reason": "timeout"}
            except Exception:
                self.stop()  # dead pipe → next call respawns cleanly
                self._dead_reason = "bridge_error"
                return {"ok": False, "reason": "bridge_error"}

    # -- convenience -----------------------------------------------------
    def status(self) -> dict[str, Any]:
        return self.call("status", timeout=8.0)

    def tabs(self) -> dict[str, Any]:
        return self.call("tabs")

    def close_ref(self, ref: int) -> dict[str, Any]:
        return self.call("close", ref=int(ref))

    def screenshot(self, ref: int | None = None) -> dict[str, Any]:
        return self.call("screenshot", **({} if ref is None else {"ref": ref}))

    def open(self, url: str) -> dict[str, Any]:
        return self.call("open", url=url, timeout=30.0)


bridge = Bridge()


# -- Shadow browser lifecycle ------------------------------------------------
def _port_listening(port: int = CDP_PORT, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def shadow_profile_dir() -> str:
    """Dedicated profile — Chrome 136+ REQUIRES a non-default dir for the
    debug port (anti-cookie-theft); also keeps Shadow's browser cache
    isolated from the user's (cache-hygiene doctrine)."""
    base = os.environ.get("LOCALAPPDATA") or (Path.home() / ".local" / "share")
    return str(Path(base) / "Shadow" / "browser-profile")


def ensure_bridge_browser(find_browser_exe=None) -> bool:
    """Make sure SOMETHING answers on the CDP port: the Shadow browser is
    launched (dedicated profile) when the port is dark. Honest bool."""
    if _port_listening():
        return True
    exe = find_browser_exe() if find_browser_exe else None
    if not exe:
        # lazy import to avoid a hard browser_query dependency everywhere
        try:
            import browser_query as _bq
            exe = _bq._find_browser_exe()
        except Exception:
            exe = None
    if not exe:
        return False
    try:
        subprocess.Popen(
            [exe, f"--remote-debugging-port={CDP_PORT}",
             f"--user-data-dir={shadow_profile_dir()}", "--no-first-run",
             "--no-default-browser-check", "about:blank"],
            close_fds=True,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
        )
    except Exception:
        return False
    for _ in range(20):  # up to ~6 s for the debug endpoint to open
        if _port_listening():
            return True
        time.sleep(0.3)
    return False


# -- Tier 1: the ONE direct vision call (NO tools, NO loop) ------------------
def _xkiro_key() -> str:
    """XKIRO_API_KEY via the backend's central config (falls back to the env)."""
    try:
        import app_config

        return app_config.provider_key("xkiro")
    except Exception:
        return os.environ.get("XKIRO_API_KEY", "").strip()


def _xkiro_url() -> str:
    try:
        import app_config

        return app_config.provider_url("xkiro")
    except Exception:
        return (os.environ.get("XKIRO_API_URL") or "https://api.xkiro.com/v1").rstrip("/")


def vision_describe(jpeg_b64: str, question: str = "",
                    model: str | None = None) -> dict[str, Any]:
    """Send ONE screenshot to the vision model and return its one answer.

    Deliberately OUTSIDE the provider/tool machinery: a single
    chat/completions request whose message carries the image — no tool
    schema, no second round. Missing key/network fails honestly."""
    api_key = _xkiro_key()
    if not api_key:
        return {"ok": False, "reason": "no_api_key"}
    cfg = {}
    cfg_path = Path(__file__).resolve().parent.parent.parent / "config.json"
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}
    prov = cfg.get("nexus", {}).get("providers", {}).get("xkiro", {})
    chosen = model or prov.get("model") or "qwen/qwen3.7-flash:free"
    base_url = _xkiro_url()
    ask = (question or "What is on this screen?").strip()
    payload = {
        "model": chosen,
        "max_tokens": 150,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text",
                 "text": f"Answer in ONE short sentence, butler tone, address the user as sir. Screen question: {ask}"},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/jpeg;base64,{jpeg_b64}"}},
            ],
        }],
    }
    try:
        req = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}",
                     "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=40) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        text = (text or "").strip()
        if not text:
            return {"ok": False, "reason": "empty_answer"}
        return {"ok": True, "text": text}
    except Exception:
        return {"ok": False, "reason": "vision_failed"}


# -- Tier 2: fuzzy tab close — titles as TEXT, one tiny call, no tools -------
def pick_tab_by_description(description: str, tabs: list[dict[str, Any]],
                            model: str | None = None) -> int | None:
    """Ask the model WHICH tab matches a fuzzy description; return its ref.

    The model sees 3-6 lines of "ref — title — url" text. No tools, no
    screenshot, one bounded call."""
    api_key = _xkiro_key()
    if not api_key or not tabs:
        return None
    cfg = {}
    cfg_path = Path(__file__).resolve().parent.parent.parent / "config.json"
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}
    prov = cfg.get("nexus", {}).get("providers", {}).get("xkiro", {})
    chosen = model or prov.get("model") or "qwen/qwen3.7-flash:free"
    base_url = _xkiro_url()
    inventory = "\n".join(
        f"{t.get('ref')}: {t.get('title', '')} — {t.get('url', '')}" for t in tabs)
    payload = {
        "model": chosen,
        "max_tokens": 8,
        "temperature": 0.0,
        "messages": [{
            "role": "user",
            "content": (f"Open tabs:\n{inventory}\n\n"
                        f"Which tab matches: \"{description}\"? "
                        "Reply with ONLY the ref number of the best match, nothing else."),
        }],
    }
    try:
        req = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}",
                     "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        digits = "".join(ch for ch in (text or "") if ch.isdigit())
        if not digits:
            return None
        ref = int(digits)
        known = {int(t.get("ref", -1)) for t in tabs}
        return ref if ref in known else None
    except Exception:
        return None


def screenshot_is_valid(b64: str) -> bool:
    try:
        return len(base64.b64decode(b64, validate=True)) > 512
    except Exception:
        return False
