"""What happened, when, and by whom.

A panel that can delete devices and rewrite an ACL needs a record of the writes
it performed. This is deliberately not a general-purpose logger:

* one JSON object per line, appended, so a crash cannot leave a torn file and a
  human can read it with ``tail -f``;
* writes only changes — a page that refreshes every two seconds would otherwise
  bury the interesting line under a thousand GETs;
* rotated at a fixed size, keeping exactly one previous file, so a machine left
  running for a year does not accumulate a gigabyte of history.

Failed writes are recorded too, including the reason: "who tried to delete
device X and was refused" is the interesting half of an audit trail.

The file lives next to ``panel.json`` (``operations.log``) unless the caller
passes ``path=None``, which keeps entries in memory only — that is what the demo
backend and the test suite use, so neither writes fake history to disk.
"""

from __future__ import annotations

import collections
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

from .config import config_path

LOG_NAME = "operations.log"

#: Rotate once the file passes this size; one previous file is kept.
MAX_BYTES = 1024 * 1024

#: How many entries the in-memory view keeps (the file keeps more).
MAX_MEMORY = 2000

#: Actions that count as "the panel changed something", for the UI filter.
WRITE_PREFIXES = ("panel.", "device.", "acl.", "dns.", "key.", "account.",
                  "local.", "tailnet.", "mcp.token", "log.", "hub.", "guard.",
                  "daemon.", "oauth.")


def default_path() -> Path:
    return config_path().parent / LOG_NAME


def _now() -> Dict[str, Any]:
    now = time.time()
    return {"ts": round(now, 3), "at": datetime.fromtimestamp(now).isoformat(timespec="seconds")}


class AuditLog:
    """Append-only record of what the panel did.

    Every method is safe to call from the request threads; the HTTP server
    handles them concurrently.
    """

    def __init__(self, path: Optional[Path] = None, *, max_bytes: int = MAX_BYTES) -> None:
        self._path = Path(path) if path is not None else None
        self._max_bytes = max_bytes
        self._lock = threading.Lock()
        self._memory: Deque[Dict[str, Any]] = collections.deque(maxlen=MAX_MEMORY)
        if self._path is not None:
            # Reading the tail at start makes the page useful immediately after a
            # restart instead of showing an empty table.
            for entry in self._tail(MAX_MEMORY):
                self._memory.append(entry)

    # ------------------------------------------------------------------ write
    @property
    def path(self) -> str:
        return str(self._path) if self._path else ""

    @property
    def persistent(self) -> bool:
        return self._path is not None

    def record(self, action: str, *, actor: str = "panel", source: str = "web",
               target: str = "", result: str = "ok", error: str = "",
               detail: Optional[Dict[str, Any]] = None, ip: str = "",
               ms: Optional[int] = None) -> Dict[str, Any]:
        entry: Dict[str, Any] = {"action": action, "actor": actor, "source": source,
                                 "result": result}
        entry.update(_now())
        if target:
            entry["target"] = target
        if error:
            entry["error"] = error
        if ip:
            entry["ip"] = ip
        if ms is not None:
            entry["ms"] = int(ms)
        if detail:
            entry["detail"] = detail
        with self._lock:
            self._memory.append(entry)
            if self._path is not None:
                self._append(entry)
        return entry

    def _append(self, entry: Dict[str, Any]) -> None:
        path = self._path
        assert path is not None
        try:
            if path.exists() and path.stat().st_size >= self._max_bytes:
                self._rotate(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            # A read-only home directory must not break the feature the entry is
            # about; the in-memory copy still renders in the UI.
            pass

    def _rotate(self, path: Path) -> None:
        backup = path.with_suffix(".log.1")
        try:
            if backup.exists():
                backup.unlink()
            os.replace(path, backup)
        except OSError:
            pass

    # ------------------------------------------------------------------- read
    def read(self, limit: int = 200, *, kind: str = "", query: str = "") -> List[Dict[str, Any]]:
        """Newest first. ``kind`` is all/panel/mcp/error; ``query`` is a substring."""
        limit = max(1, min(int(limit or 200), MAX_MEMORY))
        with self._lock:
            entries = list(self._memory)
        wanted = _kind_filter(kind)
        needle = (query or "").strip().lower()
        out: List[Dict[str, Any]] = []
        for entry in reversed(entries):
            if wanted and not wanted(entry):
                continue
            if needle and needle not in _haystack(entry):
                continue
            out.append(entry)
            if len(out) >= limit:
                break
        return out

    def count(self) -> int:
        with self._lock:
            return len(self._memory)

    def _tail(self, limit: int) -> List[Dict[str, Any]]:
        """The last ``limit`` entries of both files, oldest first."""
        path = self._path
        if path is None:
            return []
        entries: List[Dict[str, Any]] = []
        for candidate in (path.with_suffix(".log.1"), path):
            try:
                with candidate.open("r", encoding="utf-8") as fh:
                    lines = fh.readlines()[-limit:]
            except OSError:
                continue
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    entries.append(item)
        return entries[-limit:]

    # ------------------------------------------------------------------ clear
    def clear(self) -> int:
        """Drop everything; returns how many entries were discarded."""
        with self._lock:
            removed = len(self._memory)
            self._memory.clear()
            if self._path is not None:
                for path in (self._path, self._path.with_suffix(".log.1")):
                    try:
                        if path.exists():
                            path.unlink()
                    except OSError:
                        pass
        return removed


def _haystack(entry: Dict[str, Any]) -> str:
    parts = [str(entry.get(key) or "") for key in ("action", "actor", "target", "error", "ip")]
    detail = entry.get("detail")
    if isinstance(detail, dict):
        parts.extend(str(value) for value in detail.values())
    return " ".join(parts).lower()


def _kind_filter(kind: str):
    kind = (kind or "").strip().lower()
    if kind in ("", "all"):
        return None
    if kind == "mcp":
        return lambda entry: entry.get("source") == "mcp"
    if kind == "panel":
        return lambda entry: entry.get("source") != "mcp"
    if kind == "error":
        return lambda entry: entry.get("result") != "ok"
    if kind == "auth":
        return lambda entry: str(entry.get("action", "")).startswith("auth.")
    if kind == "guard":
        return lambda entry: str(entry.get("action", "")).startswith("guard.")
    return None
