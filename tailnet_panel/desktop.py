"""Desktop window for the panel.

The dashboard is already a web app, so the desktop build is a shell around
exactly the same server: bind a port, show the page in a window, and stop the
server when that window closes. Two implementations, one behaviour:

* **qt** (preferred, ``--shell qt``): a native Qt window with its own Chromium
  (Qt WebEngine). Real application frame, remembered geometry, one process, no
  browser window anywhere. Needs ``PySide6`` — the ``desktop`` extra;
* **app** (fallback, ``--shell app``): a Chromium *app* window — no tabs, no
  address bar, own profile — using an Edge/Chrome that is already installed.
  Nothing to install, but the task list shows a browser.

``--shell auto`` (the default) picks qt when it is importable. Both stop the
server when the window goes away, so no orphan panel is left behind.

Run it with ``tailnet-panel-desktop``, ``python -m tailnet_panel --desktop`` or
``python -m tailnet_panel.desktop``.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__, appconfig, cli, qt_window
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
        # Edge's updater can fail (captive proxy, blocked Microsoft endpoints) and
        # then the app window is replaced by a full-page "无法更新 Microsoft Edge".
        # These flags keep the browser from trying: the window only has to render
        # one local page.
        "--disable-component-update",
        "--disable-background-networking",
        "--disable-features=msEdgeUpdate,msEdgeFirstRunExperience",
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


def build_parser(settings: Optional[Dict[str, Any]] = None) -> argparse.ArgumentParser:
    parser = cli.build_parser(settings if settings is not None else appconfig.sanitize({}))
    _hide_desktop_flag(parser)
    parser.prog = "tailnet-panel-desktop"
    parser.description = ("Open the dashboard in its own desktop window. "
                          "Closing the window stops the panel.")
    parser.epilog = """examples:
  tailnet-panel-desktop              # native window on a private loopback port
  tailnet-panel-desktop --demo       # synthetic data
  tailnet-panel-desktop --shell app  # no PySide6: Edge/Chrome app window
  tailnet-panel-desktop --no-window  # serve only, print the URL
"""
    parser.add_argument("--no-window", dest="window", action="store_false", default=True,
                        help="do not open a window; just run the server")
    parser.add_argument("--shell", choices=("auto", "qt", "app", "browser"), default="auto",
                        help="window implementation: qt = native window (needs PySide6), "
                             "app = Edge/Chrome app window, browser = default browser")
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


def pick_port(flag_port: int, asked: bool) -> int:
    """Decide which port to bind when ``--port`` was not given.

    Two copies of the app should not fight over the stock 8724, so the default
    becomes "any free port". A port the user pinned in 面板设置 is a decision,
    though — respect it, and keep ``0`` meaning "pick one".
    """
    if asked:
        return flag_port
    return 0 if flag_port in (0, appconfig.DEFAULT_PORT) else flag_port


# --------------------------------------------------------------- single window
_MUTEX_HANDLE = None


def _acquire_window_lock() -> bool:
    """True for the first window; False when one is already open.

    A named mutex is the only thing that is actually atomic here — a pid file can
    be stale, and checking "is a window open" is a race. The handle is kept for
    the life of the process; the kernel drops it when the last one exits.
    """
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    import ctypes

    _MUTEX_HANDLE = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\TailnetPanelWindow")
    return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def _find_window(part: str = "Tailnet Panel") -> int:
    """First visible top-level window whose title contains ``part``."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    hits = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        length = user32.GetWindowTextLengthW(hwnd)
        if length and user32.IsWindowVisible(hwnd):
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if part in buffer.value:
                hits.append(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    return hits[0] if hits else 0


def _focus_existing_window(part: str = "Tailnet Panel", wait: float = 6.0) -> bool:
    """Bring the window that is already open to the front.

    FindWindowW() matches the title exactly, and this window's title is the page
    title — it changes when you navigate. Enumerating and matching a substring
    survives that. The wait covers the case where the other instance is still
    building its window when the second click lands.
    """
    if os.name != "nt":
        return False
    import ctypes

    user32 = ctypes.windll.user32
    deadline = time.time() + wait
    while time.time() < deadline:
        hwnd = _find_window(part)
        if hwnd:
            user32.ShowWindow(hwnd, 9)          # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return True
        time.sleep(0.3)
    return False


def _window_url(host: str, port: int) -> str:
    """The URL the window should open, with the cookie token when we can get one."""
    shown = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    base = "http://%s:%d" % (shown, port)
    try:
        import json
        import urllib.request

        with urllib.request.urlopen(base + "/api/app/shell-token", timeout=2.0) as response:
            token = (json.load(response) or {}).get("token") or ""
    except Exception:  # noqa: BLE001 - a read-only window is still a working window
        token = ""
    return base + ("/?k=" + token if token else "")


def main(argv: Optional[List[str]] = None) -> int:
    _redirect_output_when_frozen()
    tokens = list(argv) if argv is not None else sys.argv[1:]

    # The frozen build lands here, not in cli.main, so the daemon subcommand has
    # to be routed in both entry points — otherwise `Tailnet Panel.exe daemon
    # status` answers "unrecognized arguments" and the feature looks CLI-only.
    if tokens[:1] == ["daemon"]:
        from . import paneld

        return paneld.main(tokens[1:])

    saved = appconfig.load_settings()
    parser = build_parser(saved)
    args = parser.parse_args(argv)
    args.open_browser = False  # the window is the browser

    if args.window and not _acquire_window_lock():
        # Second double-click: do not spawn a second window (or a second server on
        # another port) — raise the one that is already open.
        if _focus_existing_window():
            print("面板已经打开，已切到那个窗口", file=sys.stderr)
            return 0
        print("面板已经在运行，这次不再开新窗口。", file=sys.stderr)
        return 0
    cli.configure_logging(args.verbose)

    asked_port = (any(tok in ("-p", "--port") or tok.startswith("--port=") for tok in tokens)
                  or bool(os.environ.get(cli.ENV_PORT)))
    args.port = pick_port(args.port, asked_port)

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

    # No daemon is started behind your back: one window, one process. 常驻 is a
    # switch in the panel, and when it is on the window simply attaches to the
    # server that is already there (the branch below).
    if already_running(args.host, args.port):
        url = "http://%s:%d" % ("127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host,
                                args.port)
        if not settings.get("web", True):
            # The running instance holds its own session cookie; a fresh window
            # would arrive without one and be refused. Its own window is the way in.
            print("面板已经在 %s 运行，并且已关闭 Web 访问——请直接使用它自己的窗口。" % url,
                  file=sys.stderr)
            return 0
        print("面板已经在 %s 运行，直接打开窗口" % url, file=sys.stderr)
        return open_window(_window_url(args.host, args.port), args) or 0

    try:
        service = cli.start_server(args, settings, desktop=True)
    except OSError as exc:
        print("cannot start server: %s" % exc, file=sys.stderr)
        return 2

    url = service.url()

    # A window-mode process that was spawned by paneld still has to publish its
    # pid: the frozen build's headless mode goes through here, and without this
    # the pid file would only ever be written by the source-tree entry point.
    from . import paneld
    daemon_mode = bool(os.environ.get(paneld.ENV_DAEMON))
    if daemon_mode:
        try:
            from datetime import datetime, timezone

            paneld.write_state({
                "pid": os.getpid(), "port": service.runtime.running_port,
                "host": args.host,
                "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "version": __version__, "command": tokens,
            })
        except OSError as exc:
            print("could not write the pid file: %s" % exc, file=sys.stderr)

    print("Tailnet Panel %s — %s%s" % (
        __version__, url,
        "（Web 访问已关闭，只在这个窗口里可用）" if service.runtime.web_gated else ""),
        file=sys.stderr)

    if not args.window:
        # Serving without a window is a diagnostic mode. If browser access is
        # off, the plain URL would only reach the "closed" page, so hand out the
        # window's URL — it is the one address that still works.
        if service.runtime.web_gated:
            print("以只带地址的方式运行；Web 访问已关闭，可用的地址是 %s"
                  % service.shell_url(), file=sys.stderr)
        try:
            service.wait()
        except KeyboardInterrupt:
            pass
        finally:
            service.stop()
            if daemon_mode:
                paneld.clear_state()
        return 0

    try:
        code = open_window(service.shell_url(), args)
        if code is None:
            # The window belongs to a browser we cannot wait on; serve until the
            # app is closed for real.
            try:
                service.wait()
            except KeyboardInterrupt:
                pass
            code = 0
    finally:
        service.stop()
        if daemon_mode:
            paneld.clear_state()
    return code


def open_window(url: str, args: argparse.Namespace) -> int:
    """Show the panel in the best window this machine can give us."""
    shell = args.shell
    if shell == "auto":
        shell = "qt" if qt_window.available() else "app"

    if shell == "qt":
        if not qt_window.available():
            print("--shell qt 需要 PySide6：pip install \"tailnet-panel[desktop]\"",
                  file=sys.stderr)
            return 2
        try:
            return qt_window.run(url)
        except Exception as exc:  # noqa: BLE001 - a GUI can fail in many ways
            print("Qt 窗口起不来（%s），改用应用模式窗口" % exc, file=sys.stderr)
            shell = "app"

    if shell == "browser":
        webbrowser.open(url)
        print("按 Ctrl+C 结束面板", file=sys.stderr)
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            return 0

    return app_window(url, args)


def app_window(url: str, args: argparse.Namespace) -> int:
    """Fallback: a chromeless Edge/Chrome window, or the default browser."""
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

    # A window that flashes and exits is ambiguous: either Edge handed the URL to
    # an instance that already owns this profile (fine — keep serving), or the
    # launch failed (not fine — nobody can see the panel). Try once more, and if it
    # still will not stay up, fall back to the default browser so there is at
    # least a page to look at.
    for attempt in (1, 2):
        command = window_command(browser, url)
        started_at = time.time()
        try:
            process = subprocess.Popen(command, close_fds=True)
        except OSError as exc:
            print("无法启动窗口（%s），改用默认浏览器：%s" % (exc, url), file=sys.stderr)
            webbrowser.open(url)
            return 0
        try:
            code = process.wait()
        except KeyboardInterrupt:
            process.terminate()
            return 0
        if time.time() - started_at >= 2.0:
            return code
        if attempt == 1:
            time.sleep(1.5)

    # Two instant exits in a row: Edge handed the URL to the instance that owns
    # this profile. The window exists but its process is not ours to wait on, so
    # nobody would be left serving if we returned — keep the server up and let the
    # window use it. If there is no window either, fall back to the browser and
    # *still* keep serving, or the tab would open onto a dead port.
    if not _find_window():
        print("没等到窗口，改用默认浏览器：%s" % url, file=sys.stderr)
        webbrowser.open(url)
    print("窗口由已有的浏览器进程持有，面板继续在 %s 提供服务" % url.split("?")[0],
          file=sys.stderr)
    return None


if __name__ == "__main__":  # pragma: no cover - entry point
    sys.exit(main())
