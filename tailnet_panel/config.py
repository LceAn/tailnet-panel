"""Per-user configuration storage.

The config file holds at most one secret: the optional control-plane API token.
It is therefore written atomically with mode ``0600`` on POSIX and never placed
inside the source tree, so ``git status`` can never pick it up and a package
upgrade cannot overwrite or leak it.

Resolution order for the file location:

1. ``$TAILNET_PANEL_CONFIG`` (absolute or ``~``-relative path)
2. Windows: ``%APPDATA%\\TailnetPanel\\config.json``
3. macOS:   ``~/Library/Application Support/TailnetPanel/config.json``
4. Linux:   ``$XDG_CONFIG_HOME/tailnet-panel/config.json`` (``~/.config`` fallback)
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

ENV_CONFIG = "TAILNET_PANEL_CONFIG"
APP_DIR_NAME = "TailnetPanel"
LINUX_DIR_NAME = "tailnet-panel"


def config_dir() -> Path:
    """Return the platform specific directory that holds the config file."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_DIR_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / LINUX_DIR_NAME


def config_path() -> Path:
    """Return the full path of the config file (it may not exist yet)."""
    override = os.environ.get(ENV_CONFIG)
    if override:
        return Path(override).expanduser()
    return config_dir() / "config.json"


def load_config(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load the config, returning an empty dict when it is missing or corrupt."""
    target = Path(path) if path else config_path()
    try:
        with target.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_config(cfg: Dict[str, Any], path: Optional[Path] = None) -> Path:
    """Atomically replace the config file and lock it down to the owner."""
    target = Path(path) if path else config_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    # Write to a sibling temp file first so a crash cannot truncate the token.
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".json",
                                    dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        if os.name != "nt":
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    if os.name != "nt":
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    return target


def masked(key: str) -> str:
    """Return a displayable fragment of a secret (never the secret itself)."""
    key = (key or "").strip()
    return key[-4:] if len(key) >= 4 else ""
