"""Hands: Shadow's bounded, foreground-only reach into the machine.

JARVIS Prompt Pack, Prompt 3. Five tools — run, open, read, search,
fetch — each bounded in time and size. Anything that would outlive the
sentence (detached, scheduled, service) or launch an autonomous coding
agent is DENIED with ``{denied, rule, reason}``;
the deny list is reported, not hidden ("Tell me what you denied and why").

Deleting and sending are NOT refused here: the persona asks and the
per-session confirmation gate (Nexus/confirm_gate.py) holds the exact call
until he says yes — "a tool that refuses to send is useless in the one
case I asked for it".
"""

from __future__ import annotations

import base64
import binascii
import html
import ipaddress
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

IS_WINDOWS = os.name == "nt"

RUN_DEFAULT_TIMEOUT_S = 20
RUN_MAX_TIMEOUT_S = 120
RUN_OUTPUT_CAP = 16 * 1024
READ_MAX_LINES = 400
READ_MAX_BYTES = 1024 * 1024
SEARCH_MAX_HITS = 200
SEARCH_MAX_FILES = 20000
SEARCH_CONTENT_MAX_BYTES = 512 * 1024
FETCH_TIMEOUT_S = 15
FETCH_MAX_REDIRECTS = 5
FETCH_MAX_BYTES = 2 * 1024 * 1024
FETCH_TEXT_CAP = 20 * 1024

# --------------------------------------------------------------------------
# Deny list (rule id -> reason). Every denial reports both.
# --------------------------------------------------------------------------

_OUTLIVES = "the process would outlive the sentence"
DENY_RULES: dict[str, str] = {
    "tmux": _OUTLIVES, "screen": _OUTLIVES, "nohup": _OUTLIVES,
    "setsid": _OUTLIVES, "disown": _OUTLIVES, "background-&": _OUTLIVES,
    "launchctl": _OUTLIVES, "systemd-run": _OUTLIVES, "crontab": _OUTLIVES,
    "at": _OUTLIVES, "schtasks": _OUTLIVES, "sc-create": _OUTLIVES,
    "New-Service": _OUTLIVES, "start": _OUTLIVES, "Start-Process": _OUTLIVES,
    "Register-ScheduledTask": _OUTLIVES,
    "claude": "autonomous coding agents are not supported",
    "osascript": "an autonomous coding agent wearing a disguise",
    "do-script": "an autonomous coding agent wearing a disguise",
}

# First-token (basename, lowercased, .exe stripped) -> rule.
_CMD_RULES: dict[str, str] = {
    "tmux": "tmux", "screen": "screen", "nohup": "nohup", "setsid": "setsid",
    "disown": "disown", "launchctl": "launchctl", "systemd-run": "systemd-run",
    "crontab": "crontab", "at": "at", "schtasks": "schtasks",
    "new-service": "New-Service", "start": "start", "start-process": "Start-Process",
    "saps": "Start-Process", "register-scheduledtask": "Register-ScheduledTask",
    "claude": "claude", "osascript": "osascript",
}
# Prefix words skipped to find the real command.
_TRANSPARENT = {"env", "exec", "command", "builtin", "time", "nice", "ionice",
                "stdbuf", "xargs", "timeout", "sudo", "doas", "runas", "call", "&"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "powershell", "pwsh"}
_SEP = re.compile(r"\|\||&&|[;\n|]|\$\(|`|\)")
_B64_TOKEN = re.compile(r"[A-Za-z0-9+/=]{12,}")


def _base(tok: str) -> str:
    t = tok.strip("\"'").replace("\\", "/").rsplit("/", 1)[-1].lower()
    return t[:-4] if t.endswith((".exe", ".cmd", ".bat", ".ps1")) else t


def _tokens(segment: str) -> list[str]:
    try:
        return shlex.split(segment, posix=not IS_WINDOWS)
    except ValueError:
        return segment.split()


def _decode_b64(tok: str) -> list[str]:
    out: list[str] = []
    pad = tok + "=" * (-len(tok) % 4)
    try:
        raw = base64.b64decode(pad, validate=True)
    except (binascii.Error, ValueError):
        return out
    for enc in ("utf-16-le", "utf-8"):
        try:
            txt = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if txt and sum(c.isprintable() or c.isspace() for c in txt) / len(txt) > 0.9:
            out.append(txt)
    return out


def _expand(command: str, depth: int = 0) -> list[str]:
    """The command plus every inner command hidden in shell wrappers,
    ``-c`` strings, ``eval`` arguments and base64 payloads."""
    found = [command]
    if depth > 3:
        return found
    for seg in _SEP.split(command):
        toks = _tokens(seg)
        for i, tok in enumerate(toks):
            b = _base(tok)
            nxt = toks[i + 1:]
            if b in _SHELLS or b == "eval":
                for j, arg in enumerate(nxt):
                    low = arg.lower()
                    if low in ("-encodedcommand", "-enc", "-e", "-ec") and j + 1 < len(nxt):
                        for dec in _decode_b64(nxt[j + 1]):
                            found += _expand(dec, depth + 1)
                    elif low in ("-c", "/c", "/k", "-command", "-lc", "-ic") and j + 1 < len(nxt):
                        found += _expand(" ".join(nxt[j + 1:]), depth + 1)
                        break
                if b == "eval" and nxt:
                    found += _expand(" ".join(nxt), depth + 1)
    for tok in _B64_TOKEN.findall(command):
        for dec in _decode_b64(tok):
            found += _expand(dec, depth + 1)
    return found


def _check_segment(seg: str) -> str | None:
    raw = seg.strip()
    if not raw:
        return None
    # Trailing single & (not &&): backgrounding.
    if re.search(r"(?<![&>|])&\s*$", raw):
        return "background-&"
    toks = _tokens(raw)
    i = 0
    while i < len(toks) and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[i]) or _base(toks[i]) in _TRANSPARENT
                             or toks[i].startswith("-") and i > 0 and _base(toks[i - 1]) in _TRANSPARENT):
        i += 1
    if i >= len(toks):
        return None
    head = _base(toks[i])
    rest = [t.lower() for t in toks[i + 1:]]
    if head == "sc" and rest[:1] == ["create"]:
        return "sc-create"
    if head == "screen" and not rest:
        return "screen"
    if head in _CMD_RULES:
        return _CMD_RULES[head]
    if head in ("npx", "bunx", "pnpm", "yarn", "npm") and any("claude" in t for t in rest):
        return "claude"
    return None


def check_command(command: str) -> dict[str, Any] | None:
    """``{denied, rule, reason}`` for a forbidden command, else None."""
    for candidate in _expand(command or ""):
        low = candidate.lower()
        if "do script" in low:
            return _deny("do-script")
        if re.search(r"(^|[\s/\\\"'])claude(\.exe|\.cmd)?(\s|$|[\"'])", low) or "claude-code" in low:
            return _deny("claude")
        for seg in _SEP.split(candidate):
            rule = _check_segment(seg)
            if rule:
                return _deny(rule)
    return None


def _deny(rule: str) -> dict[str, Any]:
    return {"denied": True, "rule": rule, "reason": DENY_RULES[rule]}


def deny_list() -> list[dict[str, str]]:
    """The full deny list, for the report and the self_query surface."""
    return [{"rule": r, "reason": why} for r, why in DENY_RULES.items()]


# --------------------------------------------------------------------------
# run — foreground, process-group bound, killed as a tree
# --------------------------------------------------------------------------

_live: set[subprocess.Popen] = set()
_live_lock = threading.Lock()


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass


def kill_all() -> int:
    """Kill every live hands.run tree (cancel / turn end). Returns the count."""
    with _live_lock:
        procs = list(_live)
    for p in procs:
        _kill_tree(p)
    return len(procs)


def _cap(data: bytes) -> tuple[str, bool]:
    truncated = len(data) > RUN_OUTPUT_CAP
    text = data[:RUN_OUTPUT_CAP].decode("utf-8", errors="replace")
    return _redact(text), truncated


def _redact(text: str) -> str:
    try:
        from redaction import redact

        return redact(text)
    except Exception:
        return text


def run(command: str, cwd: str = "", timeout_s: int = RUN_DEFAULT_TIMEOUT_S) -> dict[str, Any]:
    command = (command or "").strip()
    if not command:
        return {"ok": False, "message": "No command given."}
    denied = check_command(command)
    if denied:
        return denied
    timeout_s = max(1, min(int(timeout_s or RUN_DEFAULT_TIMEOUT_S), RUN_MAX_TIMEOUT_S))
    workdir = os.path.expanduser(cwd) if cwd else None
    if workdir and not os.path.isdir(workdir):
        return {"ok": False, "message": f"No such folder: {cwd}"}
    kwargs: dict[str, Any] = {"shell": True, "cwd": workdir, "stdin": subprocess.DEVNULL,
                              "stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(command, **kwargs)
    except OSError as exc:
        return {"ok": False, "message": f"Could not start: {exc.strerror or exc}"}
    with _live_lock:
        _live.add(proc)
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=5)
        except Exception:
            out, err = b"", b""
    finally:
        # Anything the command left behind in its group dies with the turn.
        _kill_tree(proc)
        with _live_lock:
            _live.discard(proc)
    stdout, t1 = _cap(out or b"")
    stderr, t2 = _cap(err or b"")
    return {"exit_code": proc.returncode, "timed_out": timed_out,
            "truncated": t1 or t2, "stdout": stdout, "stderr": stderr}


# --------------------------------------------------------------------------
# open — delegates to the existing app / browser / file tools
# --------------------------------------------------------------------------

def _app_query():
    path = str(Path(__file__).resolve().parent.parent / "Tools" / "App-Query")
    if path not in sys.path:
        sys.path.insert(0, path)
    import app_query  # type: ignore

    return app_query


def open_target(target: str) -> dict[str, Any]:
    import tool_api

    target = (target or "").strip()
    if not target:
        return {"ok": False, "message": "Nothing to open."}
    if re.match(r"^https?://", target, re.I) or re.match(r"^[\w-]+(\.[\w-]+)+(/\S*)?$", target) and " " not in target \
            and not os.path.exists(os.path.expanduser(target)):
        url = target if re.match(r"^https?://", target, re.I) else f"https://{target}"
        body = tool_api.run_tool("browser_query", {"action": "open_url", "url": url})
        return _unwrap(body, opened=url)
    path = os.path.expanduser(target)
    if os.path.exists(path):
        action = "open_folder" if os.path.isdir(path) else "open_file"
        body = tool_api.run_tool("file_explorer_query", {"action": action, "path": path})
        return _unwrap(body, opened=path)
    aq = _app_query()
    fn = getattr(aq, "launch_any", None) or aq.launch
    return dict(fn(target))


def _unwrap(body: dict, opened: str) -> dict[str, Any]:
    if body.get("state") == "completed":
        res = body.get("result")
        res = dict(res) if isinstance(res, dict) else {"result": res}
        res.setdefault("ok", True)
        res.setdefault("opened", opened)
        return res
    return {"ok": False, "message": str((body.get("error") or {}).get("message", "it did not open"))}


# --------------------------------------------------------------------------
# read — bounded text, sensitive paths refused
# --------------------------------------------------------------------------

_SENSITIVE_NAMES = {".env", ".netrc", ".pgpass", ".npmrc", ".pypirc", "credentials",
                    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", ".git-credentials",
                    "auth.json", "runtime.json"}
_SENSITIVE_PARTS = {".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker"}
_SENSITIVE_SUFFIX = (".pem", ".key", ".p12", ".pfx", ".keystore", ".kdbx")


def is_sensitive_path(path: str) -> bool:
    p = Path(os.path.expanduser(path))
    name = p.name.lower()
    if name in _SENSITIVE_NAMES or name.startswith(".env.") and name != ".env.example":
        return True
    if name.endswith(_SENSITIVE_SUFFIX):
        return True
    parts = {part.lower() for part in p.parts}
    if parts & _SENSITIVE_PARTS:
        return True
    # Claude Code / Shadow credential stores.
    low = str(p).replace("\\", "/").lower()
    return "/.claude/" in low and name.endswith(".json") or "/.shadow/" in low and "token" in name


def read(path: str, start_line: int = 1, max_lines: int = READ_MAX_LINES) -> dict[str, Any]:
    if not path:
        return {"ok": False, "message": "No path given."}
    if is_sensitive_path(path):
        return {"ok": False, "refused": True, "message": "That file holds credentials; I don't read it."}
    p = Path(os.path.expanduser(path))
    if not p.is_file():
        return {"ok": False, "message": f"No such file: {path}"}
    max_lines = max(1, min(int(max_lines or READ_MAX_LINES), READ_MAX_LINES))
    start_line = max(1, int(start_line or 1))
    with p.open("rb") as fh:
        head = fh.read(READ_MAX_BYTES)
    if b"\x00" in head[:8192]:
        return {"ok": False, "message": "That is not a text file."}
    lines = head.decode("utf-8", errors="replace").splitlines()
    chunk = lines[start_line - 1:start_line - 1 + max_lines]
    return {"ok": True, "path": str(p), "start_line": start_line, "lines": len(chunk),
            "total_lines": len(lines), "more": start_line - 1 + max_lines < len(lines),
            "text": _redact("\n".join(chunk))}


# --------------------------------------------------------------------------
# search — every word, else best partial (flagged); folders collapse
# --------------------------------------------------------------------------

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache", "dist", "build", ".next"}


def _words(q: str) -> list[str]:
    return [w for w in re.split(r"[\s_\-./\\]+", (q or "").lower()) if w]


def search(query: str, root: str = "", content: bool = False) -> dict[str, Any]:
    words = _words(query)
    if not words:
        return {"ok": False, "message": "Nothing to search for."}
    base = Path(os.path.expanduser(root or "~"))
    if not base.is_dir():
        return {"ok": False, "message": f"No such folder: {root}"}
    full: list[tuple[str, str]] = []           # (path, kind)
    partial: list[tuple[int, str, str]] = []   # (score, path, kind)
    collapsed: set[str] = set()
    scanned = 0

    def score(text: str) -> int:
        low = text.lower()
        return sum(1 for w in words if w in low)

    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        # A matched folder is ONE hit; its descendants are not counted again
        # (the "2512 invoices" bug).
        keep = []
        for d in dirnames:
            full_path = os.path.join(dirpath, d)
            s = score(d)
            if s == len(words):
                full.append((full_path, "folder"))
                collapsed.add(full_path)
            else:
                if s:
                    partial.append((s, full_path, "folder"))
                keep.append(d)
        dirnames[:] = keep
        for f in filenames:
            scanned += 1
            if scanned > SEARCH_MAX_FILES:
                break
            fp = os.path.join(dirpath, f)
            s = score(f)
            if s < len(words) and content and not is_sensitive_path(fp):
                try:
                    if os.path.getsize(fp) <= SEARCH_CONTENT_MAX_BYTES:
                        with open(fp, "rb") as fh:
                            data = fh.read()
                        if b"\x00" not in data[:4096]:
                            s = max(s, score(data.decode("utf-8", errors="ignore")))
                except OSError:
                    pass
            if s == len(words):
                full.append((fp, "file"))
            elif s:
                partial.append((s, fp, "file"))
        if scanned > SEARCH_MAX_FILES or len(full) >= SEARCH_MAX_HITS:
            break

    if full:
        hits = full[:SEARCH_MAX_HITS]
        return {"ok": True, "partial": False, "count": len(full), "capped": len(full) > SEARCH_MAX_HITS,
                "hits": [{"path": p, "kind": k} for p, k in hits]}
    if partial:
        best = max(s for s, _, _ in partial)
        top = [(p, k) for s, p, k in partial if s == best]
        return {"ok": True, "partial": True, "matched_words": best, "of_words": len(words),
                "count": len(top), "capped": len(top) > SEARCH_MAX_HITS,
                "hits": [{"path": p, "kind": k} for p, k in top[:SEARCH_MAX_HITS]]}
    return {"ok": True, "partial": False, "count": 0, "hits": []}


# --------------------------------------------------------------------------
# fetch — public http(s) only, bounded
# --------------------------------------------------------------------------

def _is_public_host(host: str) -> bool:
    if not host:
        return False
    if host.lower() in ("localhost",) or host.lower().endswith((".local", ".internal", ".localhost")):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


_TAG = re.compile(r"<[^>]+>")
_DROP = re.compile(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>")
_TITLE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")


def fetch(url: str) -> dict[str, Any]:
    import urllib.request

    url = (url or "").strip()
    for _hop in range(FETCH_MAX_REDIRECTS + 1):
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return {"ok": False, "refused": True, "message": "Only http and https pages."}
        if not _is_public_host(parsed.hostname or ""):
            return {"ok": False, "refused": True, "message": "That address is private or local; I don't fetch it."}

        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):  # handled manually so each hop is checked
                return None

        opener = urllib.request.build_opener(_NoRedirect)
        req = urllib.request.Request(url, headers={"User-Agent": "Shadow/1.0 (+hands.fetch)"})
        try:
            resp = opener.open(req, timeout=FETCH_TIMEOUT_S)
        except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
            if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                url = urljoin(url, exc.headers["Location"])
                continue
            return {"ok": False, "status": exc.code, "message": f"The page answered {exc.code}."}
        except Exception as exc:
            return {"ok": False, "message": f"Could not fetch: {type(exc).__name__}"}
        with resp:
            data = resp.read(FETCH_MAX_BYTES + 1)
            ctype = resp.headers.get("Content-Type", "")
        charset = "utf-8"
        m = re.search(r"charset=([\w-]+)", ctype)
        if m:
            charset = m.group(1)
        body = data[:FETCH_MAX_BYTES].decode(charset, errors="replace")
        title = ""
        if "html" in ctype or "<html" in body[:500].lower():
            tm = _TITLE.search(body)
            title = html.unescape(_TAG.sub("", tm.group(1))).strip() if tm else ""
            body = _DROP.sub(" ", body)
            body = html.unescape(_TAG.sub(" ", body))
        text = re.sub(r"\s+", " ", body).strip()
        return {"ok": True, "url": url, "title": title[:300], "text": text[:FETCH_TEXT_CAP],
                "truncated": len(text) > FETCH_TEXT_CAP or len(data) > FETCH_MAX_BYTES}
    return {"ok": False, "message": "Too many redirects."}
