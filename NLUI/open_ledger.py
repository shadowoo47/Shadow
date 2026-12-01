"""Open ledger — Shadow's memory of what IT opened (turn-15, owner directive).

Doctrine: the user's windows are sovereign. Shadow closes ONLY artifacts
it opened itself. Every successful open (web window / desktop app) is
recorded here with the window handle Shadow captured; "close that" /
"no need" / "close youtube" resolve against this ledger — never against
the user's own tabs. Pure deterministic bookkeeping: zero LLM tokens.

TTLs: anaphora undo ("close that") trusts recent memory (UNDO_TTL);
ownership by name ("close youtube") lasts longer (OWN_TTL). Entries are
also bounded (MAX_ENTRIES) — a ledger is a memory, not an archive.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

UNDO_TTL = 30 * 60      # "close that" — 30 minutes of trust
OWN_TTL = 6 * 3600      # "close <name>" — 6 hours of ownership
MAX_ENTRIES = 24


@dataclass
class Entry:
    kind: str            # "web" | "app"
    target: str          # site key ("youtube") / app key ("notepad")
    label: str           # display label ("YouTube")
    url: str = ""
    hwnd: int | None = None   # captured window handle (web opens, Windows)
    ref: int | None = None    # Playwright bridge tab ref (Shadow browser)
    batch: int = 0            # opens from one spoken sentence share a batch
    ts: float = 0.0
    title: str = ""           # page title Shadow expects on its tab (tab-close fallback)


class OpenLedger:
    """Thread-safe, injectable-clock registry of Shadow's own opens."""

    def __init__(self) -> None:
        self._entries: list[Entry] = []
        self._lock = threading.RLock()
        self._batch = 0
        self._now = time.monotonic   # tests may replace this

    # -- writes ------------------------------------------------------------
    def begin_batch(self) -> int:
        with self._lock:
            self._batch += 1
            return self._batch

    def add(self, kind: str, target: str, label: str, url: str = "",
            hwnd: int | None = None, ref: int | None = None,
            batch: int | None = None, title: str = "") -> Entry:
        with self._lock:
            b = self.begin_batch() if batch is None else batch
            entry = Entry(kind=kind, target=target, label=label, url=url,
                          hwnd=hwnd, ref=ref, batch=b, ts=self._now(),
                          title=title)
            self._entries.append(entry)
            del self._entries[:-MAX_ENTRIES]
            return entry

    def remove(self, entry: Entry) -> None:
        with self._lock:
            try:
                self._entries.remove(entry)
            except ValueError:
                pass

    def drop_app(self, app_key: str) -> None:
        """A closed app takes its ledger entries with it."""
        with self._lock:
            self._entries = [e for e in self._entries
                             if not (e.kind == "app" and e.target == app_key)]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    # -- reads ---------------------------------------------------------------
    def latest(self) -> Entry | None:
        """Newest entry still inside the undo window."""
        with self._lock:
            now = self._now()
            for entry in reversed(self._entries):
                if now - entry.ts <= UNDO_TTL:
                    return entry
            return None

    def latest_batch(self) -> list[Entry]:
        """Every live entry of the most recent batch (oldest first)."""
        with self._lock:
            now = self._now()
            for entry in reversed(self._entries):
                if now - entry.ts <= UNDO_TTL:
                    return [e for e in self._entries
                            if e.batch == entry.batch and now - e.ts <= UNDO_TTL]
            return []

    def _matches(self, entry: Entry, name: str) -> bool:
        label = entry.label.lower()
        return name in (entry.target.lower(), label,
                        label.replace(" ", ""), label.replace(" ", "-"))

    def find(self, name: str) -> Entry | None:
        """Newest entry Shadow owns matching name (ownership TTL)."""
        name = (name or "").strip().lower()
        if not name:
            return None
        with self._lock:
            now = self._now()
            for entry in reversed(self._entries):
                if now - entry.ts <= OWN_TTL and self._matches(entry, name):
                    return entry
            return None

    def find_all(self, name: str) -> list[Entry]:
        """All live entries matching name, newest first."""
        name = (name or "").strip().lower()
        if not name:
            return []
        with self._lock:
            now = self._now()
            return [e for e in reversed(self._entries)
                    if now - e.ts <= OWN_TTL and self._matches(e, name)]

    def snapshot(self) -> list[Entry]:
        with self._lock:
            return list(self._entries)


ledger = OpenLedger()
