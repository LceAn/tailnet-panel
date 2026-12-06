"""Update check against the GitHub releases API.

It runs on the server, not in the page: the panel's CSP forbids the page from
talking to any other origin, and a browser on the tailnet may not reach GitHub
at all while this machine can.

Deliberately quiet and bounded — a failed check is a normal answer
(``ok: False`` with a readable reason), never an exception, never more than one
network call in flight, and a result is reused for hours so opening the panel
does not mean polling GitHub. The one switch that turns it off lives in
``panel.json`` (``checkUpdates``).
"""

from __future__ import annotations

import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Callable, Dict, Optional, Tuple

from . import __version__

REPO = "LceAn/tailnet-panel"
REPOSITORY = "https://github.com/" + REPO
RELEASES_PAGE = REPOSITORY + "/releases"
RELEASES_LATEST = "https://api.github.com/repos/%s/releases/latest" % REPO
ISSUES_PAGE = REPOSITORY + "/issues"
LICENSE_PAGE = REPOSITORY + "/blob/main/LICENSE"

#: A successful answer is reused for this long. Releases are not hourly events,
#: and the panel does not need to know about a tag within seconds.
SUCCESS_TTL = 6 * 3600
#: Failures are cached too, but briefly: without a network every page load would
#: otherwise wait out the request timeout.
FAILURE_TTL = 10 * 60
DEFAULT_TIMEOUT = 6.0
#: Release notes are markdown and can be long; the card shows a readable prefix
#: and links to the release page for the rest.
NOTES_LIMIT = 1600

_VERSION_RE = re.compile(r"^[vV]?(\d+(?:\.\d+)*)")
_MISSING = object()


def parse_version(text: Any) -> Tuple[int, ...]:
    """``"v1.3.3"`` -> ``(1, 3, 3)``; anything without a number -> ``()``.

    Suffixes (``-rc1``, ``+build``) are ignored: the numeric core is what decides
    "is this newer" for the releases this project publishes.
    """
    match = _VERSION_RE.match(str(text or "").strip())
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer(latest: Any, current: Any) -> bool:
    """True when ``latest`` is a later version than ``current``."""
    old, new = parse_version(current), parse_version(latest)
    if not new:
        return False
    return new > old


def now_iso() -> str:
    """Local ISO-8601 with an offset, which ``Date`` in the page parses as-is."""
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def github_fetcher(url: str, timeout: float = DEFAULT_TIMEOUT) -> Any:
    """GET a JSON document from GitHub. Raises; the caller turns it into text."""
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "tailnet-panel/" + __version__,
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def describe_failure(exc: BaseException) -> str:
    """One short Chinese sentence a person can act on.

    ``str(URLError)`` is ``<urlopen error [Errno 11001] getaddrinfo failed>``,
    which is not an error message — it is a stack trace wearing a costume.
    """
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 404:
            return "发布页上还没有任何 release"
        if exc.code in (403, 429):
            return "GitHub 限流了（HTTP %d），过一会儿再试" % exc.code
        return "GitHub 返回 HTTP %d" % exc.code
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "连接 GitHub 超时"
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return "连接 GitHub 超时"
        return "连不上 GitHub（这台机器可能没有外网）"
    return "检查失败：%s" % exc


def asset_kind(name: str) -> str:
    """Classify a release asset by the names the build publishes."""
    lowered = (name or "").lower()
    if lowered.endswith("-native.zip"):
        return "native"
    if lowered.endswith(".exe"):
        return "app"
    if lowered.endswith(".whl"):
        return "wheel"
    if lowered.endswith((".tar.gz", ".tgz")):
        return "sdist"
    return "other"


def release_view(payload: Any, current: str, *,
                 checked_at: Optional[str] = None,
                 cached: bool = False) -> Dict[str, Any]:
    """Shape the GitHub payload into what the About page renders."""
    at = checked_at or now_iso()
    if not isinstance(payload, dict):
        return _failure("GitHub 返回的内容不是发布信息", current, at)
    tag = str(payload.get("tag_name") or "").strip()
    latest = ".".join(str(part) for part in parse_version(tag))
    if not latest:
        return _failure("发布信息里没有版本号", current, at)

    notes = str(payload.get("body") or "").strip()
    truncated = len(notes) > NOTES_LIMIT
    if truncated:
        # Cut at a line boundary so the block never ends mid-word.
        cut = notes[:NOTES_LIMIT]
        newline = cut.rfind("\n")
        notes = (cut[:newline] if newline > NOTES_LIMIT // 2 else cut).rstrip() + "\n…"

    assets = []
    for item in payload.get("assets") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not name:
            continue
        assets.append({
            "name": name,
            "size": int(item.get("size") or 0),
            "url": str(item.get("browser_download_url") or ""),
            "kind": asset_kind(name),
        })

    return {
        "ok": True,
        "current": current,
        "tag": tag or ("v" + latest),
        "latest": latest,
        "newer": is_newer(latest, current),
        "name": str(payload.get("name") or "").strip(),
        "url": str(payload.get("html_url") or RELEASES_PAGE),
        "publishedAt": str(payload.get("published_at") or ""),
        "notes": notes,
        "notesTruncated": truncated,
        "assets": assets,
        "prerelease": bool(payload.get("prerelease")),
        "checkedAt": at,
        "cached": cached,
    }


def _failure(error: str, current: str, checked_at: str) -> Dict[str, Any]:
    return {
        "ok": False,
        "current": current,
        "error": error,
        "url": RELEASES_PAGE,
        "assets": [],
        "newer": False,
        "checkedAt": checked_at,
        "cached": False,
    }


class UpdateChecker:
    """Caches one answer, and refuses to make two requests at the same time."""

    def __init__(self, current: str = __version__, *,
                 fetcher: Optional[Callable[[str, float], Any]] = None,
                 ttl: float = SUCCESS_TTL, failure_ttl: float = FAILURE_TTL,
                 timeout: float = DEFAULT_TIMEOUT,
                 clock: Optional[Callable[[], float]] = None) -> None:
        self.current = current
        self._fetcher = fetcher or github_fetcher
        self._ttl = ttl
        self._failure_ttl = failure_ttl
        self.timeout = timeout
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._fetch_lock = threading.Lock()
        self._result: Optional[Dict[str, Any]] = None
        self._stored_at = 0.0
        self._fresh_for = 0.0

    # --------------------------------------------------------------- read side
    def cached(self) -> Optional[Dict[str, Any]]:
        """Whatever is known right now, without touching the network."""
        with self._lock:
            return dict(self._result) if self._result else None

    def _fresh(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._result is None:
                return None
            if self._clock() - self._stored_at >= self._fresh_for:
                return None
            result = dict(self._result)
        result["cached"] = True
        return result

    # -------------------------------------------------------------- check side
    def check(self, force: bool = False) -> Dict[str, Any]:
        if not force:
            fresh = self._fresh()
            if fresh is not None:
                return fresh
        # Only one thread talks to GitHub; the others take the answer it stored.
        with self._fetch_lock:
            if not force:
                fresh = self._fresh()
                if fresh is not None:
                    return fresh
            payload: Any = _MISSING
            error = ""
            try:
                payload = self._fetcher(RELEASES_LATEST, self.timeout)
            except Exception as exc:  # noqa: BLE001 - reported as text, not raised
                error = describe_failure(exc)
            if error:
                result = _failure(error, self.current, now_iso())
                fresh_for = self._failure_ttl
            else:
                result = release_view(payload, self.current)
                fresh_for = self._ttl
            with self._lock:
                self._result = result
                self._stored_at = self._clock()
                self._fresh_for = fresh_for
            return dict(result)

    def forget(self) -> None:
        """Drop the cache so the next check has to ask again."""
        with self._lock:
            self._result = None
            self._stored_at = 0.0
            self._fresh_for = 0.0
