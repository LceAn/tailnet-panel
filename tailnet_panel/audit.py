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
import copy
import re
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


# Keep record identifiers (e.g. "mcp.token.create") useful. Mask secret
# fields in nested details and common credentials in free-form error strings.
_PRIVATE = re.compile(
    r"(?:secret|token|password|passwd|apikey|authkey|privatekey|credential|"
    r"authorization|cookie|session|accesskey|signingkey)s?$", re.I)
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[^\s,\"'<>;]+")
_ASSIGN = re.compile(
    r"""(?i)(\b(?:[\w.-]{0,64}(?:token|secret|password|passwd|api[_-]?key|auth[_-]?key)|cookie)\s*=\s*)[^&\s,"'<>;]+""")
_USERINFO = re.compile(r"(?i)(https?://)[^/?#@\s]+@")


def _private_copy(value: Any, depth: int = 0) -> Any:
    if depth > 12:
        return "[…]"
    if isinstance(value, dict):
        return {str(k): ("***" if _PRIVATE.search(re.sub(r"[-_.\s]", "", str(k)))
                         else _private_copy(v, depth + 1)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_private_copy(item, depth + 1) for item in value]
    if isinstance(value, str):
        value = _BEARER.sub(r"\1 ***", value)
        value = _ASSIGN.sub(r"\1***", value)
        return _USERINFO.sub(r"\1***@", value)
    return value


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
        entry = _private_copy(entry)
        with self._lock:
            self._memory.append(entry)
            if self._path is not None:
                self._append(entry)
        return copy.deepcopy(entry)

    def _append(self, entry: Dict[str, Any]) -> None:
        path = self._path
        assert path is not None
        try:
            if path.exists() and path.stat().st_size >= self._max_bytes:
                self._rotate(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8", "backslashreplace")
            with open(path, "a+b", opener=lambda p, flags: os.open(p, flags, 0o600)) as fh:
                if fh.seek(0, os.SEEK_END):
                    fh.seek(-1, os.SEEK_END)
                    if fh.read(1) != b"\n":
                        payload = b"\n" + payload
                fh.write(payload)
        except OSError:
            # A read-only home directory must not break the feature the entry is
            # about; the in-memory copy still renders in the UI.
            pass

    def _rotate(self, path: Path) -> None:
        backup = path.with_suffix(".log.1")
        try:
            os.replace(path, backup)
        except OSError:
            pass

    # ------------------------------------------------------------------- read
    def read(self, limit: int = 200, *, kind: str = "", query: str = "") -> List[Dict[str, Any]]:
        """Return the newest matching entries, isolated from caller edits."""
        return self.page(limit, kind=kind, query=query)["entries"]

    def page(self, limit: int = 200, *, kind: str = "", query: str = "") -> Dict[str, Any]:
        """Counts and results must describe the same bounded history."""
        limit = max(1, min(int(limit or 200), MAX_MEMORY))
        with self._lock:
            entries = list(self._memory)
        wanted = _kind_filter(kind)
        needle = (query or "").strip().lower()
        out: List[Dict[str, Any]] = []
        matched = 0
        for entry in reversed(entries):
            if wanted and not wanted(entry):
                continue
            if needle and needle not in _haystack(entry):
                continue
            matched += 1
            if len(out) < limit:
                out.append(copy.deepcopy(entry))
        return {"entries": out, "total": len(entries), "matched": matched}

    def count(self) -> int:
        with self._lock:
            return len(self._memory)

    def _tail(self, limit: int) -> List[Dict[str, Any]]:
        """The last ``limit`` entries of both files, oldest first."""
        path = self._path
        if path is None:
            return []
        entries: Deque[Dict[str, Any]] = collections.deque(maxlen=limit)
        for candidate in (path.with_suffix(".log.1"), path):
            try:
                with candidate.open("rb") as fh:
                    # Bound restart cost even for oversized legacy files.
                    start = max(0, fh.seek(0, os.SEEK_END) - MAX_BYTES * 2)
                    fh.seek(start)
                    if start:
                        fh.readline()
                    for line in fh:
                        try:
                            item = json.loads(line.decode("utf-8"))
                        except (ValueError, RecursionError):
                            continue
                        if isinstance(item, dict):
                            entries.append(_private_copy(item))
            except OSError:
                continue
        return list(entries)

    # ------------------------------------------------------------------ clear
    def clear(self) -> int:
        """Drop everything; returns how many entries were discarded."""
        with self._lock:
            removed = len(self._memory)
            if self._path is not None:
                for path in (self._path.with_suffix(".log.1"), self._path):
                    try:
                        path.unlink()
                    except FileNotFoundError:
                        continue
            self._memory.clear()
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
