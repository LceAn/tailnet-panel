"""Panel's own settings — as opposed to the Tailnet Panel config in ``config.py``.

``config.py`` holds the one secret the panel needs to talk to the control plane.
This module holds how the *panel itself* runs: what address it listens on,
whether the LAN is allowed, whether writes are disabled, what theme to start in
and, when the LAN is open, the access key that non-local clients must present.

Stored next to the token as ``panel.json``. Resolution order for the location is
the same as ``config.py`` except for the env override:

1. ``$TAILNET_PANEL_SETTINGS``
2. ``config_path().parent / "panel.json"``

Nothing here is a secret except ``accessKey``, and that one is only written when
the panel is actually reachable from outside loopback.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import config_dir, config_path

ENV_SETTINGS = "TAILNET_PANEL_SETTINGS"

DEFAULT_PORT = 8724
DEFAULT_HOST = "127.0.0.1"
LOOPBACK = "127.0.0.1"
WILDCARD = "0.0.0.0"

THEMES = ("auto", "light", "dark")

#: Settings that only take effect after the process restarts, because they are
#: baked into the listening socket or read once at import time.
RESTART_FIELDS = ("host", "port", "allowLan")

DEFAULTS: Dict[str, Any] = {
    "host": DEFAULT_HOST,
    "port": DEFAULT_PORT,
    "allowLan": False,
    "readonly": False,
    "openBrowser": True,
    "theme": "auto",
    "accessKey": "",
    # The panel asks GitHub for the latest release to show an update hint. On by
    # default — that is the point of the feature — but it is the only request
    # this app ever makes outside your own network, so it is switchable.
    "checkUpdates": True,
    # MCP endpoint for other tools. On by default: without a panel token it
    # answers 401, so "on" costs nothing; the switch exists for people who want
    # the route to not exist at all.
    "mcp": True,
    # Serve the panel to browsers. Off means: this is a desktop app, and only
    # the desktop window may open it. The socket still exists (the window loads
    # its UI over loopback), but every other client is refused — see
    # ``server.web_gate``. Turning it off also forces loopback: a LAN listener
    # nobody can reach is just an exposed port.
    "web": True,
}

KEY_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def settings_path() -> Path:
    """Return the full path of ``panel.json`` (it may not exist yet)."""
    override = os.environ.get(ENV_SETTINGS)
    if override:
        return Path(override).expanduser()
    return config_path().parent / "panel.json"


def new_access_key() -> str:
    """Generate a 32-character URL-safe key (what a LAN client must present)."""
    return secrets.token_urlsafe(24)


def _as_bool(value: Any, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off"):
            return False
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    return fallback


def sanitize(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Coerce whatever is on disk (or in a request body) into a usable config.

    Invalid values fall back to the default instead of raising: a hand-edited
    ``panel.json`` with a typo should not stop the panel from starting.
    """
    data: Dict[str, Any] = dict(DEFAULTS)
    if isinstance(raw, dict):
        host = raw.get("host")
        if isinstance(host, str):
            host = host.strip()
            if host.lower() in ("localhost",):
                host = LOOPBACK
            try:
                ipaddress.ip_address(host)
            except ValueError:
                host = None
            if host:
                data["host"] = host

        port = raw.get("port")
        if isinstance(port, str) and port.strip().isdigit():
            port = int(port.strip())
        if isinstance(port, bool) or not isinstance(port, int):
            port = DEFAULTS["port"]
        data["port"] = port if 0 <= port <= 65535 else DEFAULTS["port"]

        for flag in ("allowLan", "readonly", "openBrowser", "checkUpdates", "mcp", "web"):
            data[flag] = _as_bool(raw.get(flag), DEFAULTS[flag])

        theme = raw.get("theme")
        data["theme"] = theme if theme in THEMES else DEFAULTS["theme"]

        key = raw.get("accessKey")
        if isinstance(key, str) and KEY_RE.match(key.strip()):
            data["accessKey"] = key.strip()

    # A wildcard bind is the only way the panel becomes reachable from the LAN,
    # so it is what turns on the access key requirement. Keep the two in sync
    # rather than trusting two independent switches.
    if data["host"] in (WILDCARD, "::"):
        data["allowLan"] = True
    if data["allowLan"] and is_loopback(data["host"]):
        data["host"] = WILDCARD

    # No browser access means no reason to listen on anything but loopback.
    # Forcing it here (rather than in the UI) keeps a hand-edited panel.json
    # from leaving the panel on a LAN address with a gate that has no key.
    if not data["web"]:
        data["host"] = LOOPBACK
        data["allowLan"] = False
    return data


def is_loopback(host: str) -> bool:
    if host in ("127.0.0.1", "localhost", "::1"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_wildcard(host: str) -> bool:
    return host in (WILDCARD, "::")


def load_settings(path: Optional[Path] = None) -> Dict[str, Any]:
    target = Path(path) if path else settings_path()
    try:
        with target.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        raw = {}
    settings = sanitize(raw if isinstance(raw, dict) else {})
    settings["_path"] = str(target)
    settings["_exists"] = target.is_file()
    return settings


def save_settings(settings: Dict[str, Any], path: Optional[Path] = None) -> Path:
    """Atomically write ``panel.json`` (reusing the token writer's locking)."""
    from .config import save_config  # local import: keep module import cheap

    target = Path(path) if path else settings_path()
    data = {key: settings[key] for key in DEFAULTS if key in settings}
    return save_config(data, target)


def public_view(settings: Dict[str, Any], *, reveal_key: bool = False) -> Dict[str, Any]:
    """Return the settings as the UI may see them.

    The access key is masked unless the caller is demonstrably local; a remote
    browser should never be able to read back the password it just used.
    """
    key = settings.get("accessKey") or ""
    view: Dict[str, Any] = {name: settings[name] for name in DEFAULTS if name in settings}
    view["accessKeySet"] = bool(key)
    view["accessKey"] = key if reveal_key else (("…" + key[-4:]) if key else "")
    view["path"] = settings.get("_path") or str(settings_path())
    view["exists"] = bool(settings.get("_exists"))
    view["needsKey"] = needs_access_key(settings)
    view["restartFields"] = list(RESTART_FIELDS)
    return view


def needs_access_key(settings: Dict[str, Any]) -> bool:
    """True when the panel is reachable from outside this machine."""
    return bool(settings.get("allowLan")) or not is_loopback(str(settings.get("host", "")))


def ensure_access_key(settings: Dict[str, Any]) -> Dict[str, Any]:
    """Guarantee a key exists when the LAN is open; return the settings."""
    if needs_access_key(settings) and not settings.get("accessKey"):
        settings["accessKey"] = new_access_key()
    return settings


def pending_restart(settings: Dict[str, Any], running_host: str,
                    running_port: int) -> List[str]:
    """Which saved fields the running server has not picked up yet."""
    pending: List[str] = []
    if str(settings.get("host")) != running_host:
        pending.append("host")
    if int(settings.get("port") or 0) not in (0, running_port):
        pending.append("port")
    return pending


def describe(settings: Dict[str, Any]) -> str:
    """One-line summary for logs and the doctor report."""
    host = settings.get("host", DEFAULT_HOST)
    port = settings.get("port", DEFAULT_PORT)
    bits = ["%s:%s" % (host, port if port else "auto")]
    if settings.get("readonly"):
        bits.append("read-only")
    if needs_access_key(settings):
        bits.append("LAN + key")
    if settings.get("demo"):
        bits.append("demo")
    return " · ".join(bits)


if __name__ == "__main__":  # pragma: no cover - manual inspection
    print(json.dumps(public_view(load_settings(), reveal_key=True),
                     indent=2, ensure_ascii=False))
    print("platform", sys.platform, "dir", config_dir())
