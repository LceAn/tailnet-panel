"""Desktop window for the panel.

The dashboard is already a web app, so the desktop build is a thin shell around
exactly the same server: bind a private port, open a chromeless window on it,
and stop the server when that window closes. Two consequences worth knowing:

* the window is a Chromium *app* window (Edge on Windows, Chrome/Chromium
  elsewhere) with its own profile directory, so it has no tabs, no address bar,
  its own size/zoom, and closing it ends the process — no orphan servers;
* nothing is added to ``dependencies``. If no Chromium-family browser is found
  the panel falls back to the default browser, exactly like the CLI.

Run it with ``tailnet-panel-desktop``, ``python -m tailnet_panel --desktop`` or
``python -m tailnet_panel.desktop``.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__, appconfig, cli
from .config import config_dir

WINDOW_WIDTH = 1320
WINDOW_HEIGHT = 880
WINDOW_MIN = (960, 620)

#: Where each platform keeps a Chromium-family browser, most preferred first.
WINDOWS_CANDIDATES = (
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"%ProgramFiles%\Vivaldi\Application\vivaldi.exe",
)
MAC_CANDIDATES = (
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
)
LINUX_NAMES = (
    "microsoft-edge", "microsoft-edge-stable", "google-chrome", "google-chrome-stable",
    "chromium", "chromium-browser", "brave-browser",
)


def find_browser() -> Optional[str]:
    """Return an absolute path to a browser that supports ``--app=``."""
    if sys.platform == "win32":
        for candidate in WINDOWS_CANDIDATES:
            resolved = Path(os.path.expandvars(candidate))
            if resolved.is_file():
                return str(resolved)
        return None
    if sys.platform == "darwin":
        for candidate in MAC_CANDIDATES:
            if Path(candidate).is_file():
                return candidate
        return None
    for name in LINUX_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def window_profile() -> Path:
    """A dedicated browser profile so the window keeps its own size and state."""
    path = config_dir() / "window"
    path.mkdir(parents=True, exist_ok=True)
    return path


def window_command(browser: str, url: str) -> List[str]:
    profile = str(window_profile())
    return [
        browser,
        "--app=" + url,
        "--user-data-dir=" + profile,
        "--no-first-run",
        "--no-default-browser-check",
        # Without this the browser can stay resident after the window closes and
        # the panel would look like it is still running.
        "--disable-background-mode",
        "--disable-features=Translate",
        "--window-size=%d,%d" % (WINDOW_WIDTH, WINDOW_HEIGHT),
    ]


def already_running(host: str, port: int) -> bool:
    """True when this very panel is already listening (another instance)."""
    import json
    import urllib.error
    import urllib.request

    if port <= 0:
        return False
    probe = "http://%s:%d/api/health" % ("127.0.0.1" if host in ("0.0.0.0", "::") else host, port)
    try:
        with urllib.request.urlopen(probe, timeout=1.5) as response:
            payload = json.load(response)
    except (OSError, ValueError, urllib.error.URLError):
        return False
    return isinstance(payload, dict) and "version" in payload and "tailscale" in payload


def _hide_desktop_flag(parser: argparse.ArgumentParser) -> None:
    """Hide ``--desktop``: it is how the CLI got here, not something to pass again.

    It stays parseable on purpose — pasting a full ``tailnet-panel --desktop …``
    command line into the desktop entry point should not fail.
    """
    for action in parser._actions:
        if "--desktop" in action.option_strings:
            action.help = argparse.SUPPRESS


def build_parser() -> argparse.ArgumentParser:
    parser = cli.build_parser(appconfig.sanitize({}))
    _hide_desktop_flag(parser)
    parser.prog = "tailnet-panel-desktop"
    parser.description = ("Open the dashboard in its own desktop window. "
                          "Closing the window stops the panel.")
    parser.epilog = """examples:
  tailnet-panel-desktop              # window on a private loopback port
  tailnet-panel-desktop --demo       # synthetic data
  tailnet-panel-desktop --no-window  # serve only, print the URL
"""
    parser.add_argument("--no-window", dest="window", action="store_false", default=True,
                        help="do not open a window; just run the server")
    parser.add_argument("--browser", metavar="PATH", default=None,
                        help="use this Chromium-family browser for the window")
    return parser


def _redirect_output_when_frozen() -> None:
    """A windowed build has no console: keep the messages in a log file."""
    if not getattr(sys, "frozen", False):
        return
    import logging

    log_path = config_dir() / "desktop.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stream = log_path.open("a", encoding="utf-8", buffering=1)
    except OSError:
        return
    sys.stderr = stream
    sys.stdout = stream
    logging.basicConfig(stream=stream, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")


def main(argv: Optional[List[str]] = None) -> int:
    _redirect_output_when_frozen()
    saved = appconfig.load_settings()
    parser = build_parser()
    args = parser.parse_args(argv)
    args.open_browser = False  # the window is the browser
    cli.configure_logging(args.verbose)

    # Two copies of the app should not fight over 8724: unless a port was asked
    # for explicitly, take whatever is free.
    tokens = list(argv) if argv is not None else sys.argv[1:]
    asked_port = (any(tok in ("-p", "--port") or tok.startswith("--port=") for tok in tokens)
                  or bool(os.environ.get(cli.ENV_PORT)))
    if not asked_port and saved.get("port") == appconfig.DEFAULT_PORT:
        args.port = 0

    if not cli.is_loopback(args.host) and not (args.allow_lan or saved.get("allowLan")):
        print("refusing to bind %s: this panel can change network settings and may\n"
              "hold an API token. Add --allow-lan if you really mean to expose it."
              % args.host, file=sys.stderr)
        return 2

    settings = appconfig.sanitize({**saved, "host": args.host, "port": args.port,
                                   "readonly": args.readonly,
                                   "openBrowser": False})
    key_before = settings["accessKey"]
    settings = appconfig.ensure_access_key(settings)
    if settings["accessKey"] and settings["accessKey"] != key_before:
        try:
            appconfig.save_settings(settings)
        except OSError as exc:
            print("could not persist the access key: %s" % exc, file=sys.stderr)

    if already_running(args.host, args.port):
        url = "http://%s:%d" % ("127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host,
                                args.port)
        print("面板已经在 %s 运行，直接打开窗口" % url, file=sys.stderr)
        return open_window(url, args) or 0

    try:
        server, runtime = cli.start_server(args, settings)
    except OSError as exc:
        print("cannot start server: %s" % exc, file=sys.stderr)
        return 2

    url = "http://127.0.0.1:%d" % runtime.running_port
    thread = threading.Thread(target=server.serve_forever,
                              kwargs={"poll_interval": 0.2}, daemon=True)
    thread.start()

    print("Tailnet Panel %s — %s" % (__version__, url),
          file=sys.stderr)

    if not args.window:
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            shutdown(server)
        return 0

    try:
        code = open_window(url, args)
    finally:
        shutdown(server)
    return code


def shutdown(server: Any) -> None:
    try:
        server.shutdown()
    except Exception:  # noqa: BLE001 - already stopped
        pass
    try:
        server.server_close()
    except Exception:  # noqa: BLE001
        pass


def open_window(url: str, args: argparse.Namespace) -> int:
    """Open the app window and block until it is closed."""
    browser = args.browser or find_browser()
    if not browser:
        print("没找到 Edge/Chrome，改用系统默认浏览器：%s" % url, file=sys.stderr)
        webbrowser.open(url)
        print("按 Ctrl+C 结束面板", file=sys.stderr)
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            return 0

    command = window_command(browser, url)
    try:
        process = subprocess.Popen(command, close_fds=True)
    except OSError as exc:
        print("无法启动窗口（%s），改用默认浏览器：%s" % (exc, url), file=sys.stderr)
        webbrowser.open(url)
        return 0

    # The dedicated profile means one window == one process: wait for it.
    try:
        return process.wait()
    except KeyboardInterrupt:
        process.terminate()
        return 0


if __name__ == "__main__":  # pragma: no cover - entry point
    sys.exit(main())
