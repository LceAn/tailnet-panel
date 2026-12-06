"""Native window for the panel, built on Qt WebEngine.

Why a second window implementation: the Edge ``--app=`` shell is a browser
window in everything but name — the task list shows a browser, and the window
has browser behaviours the panel never wanted. Qt WebEngine ships its own
Chromium, so this is a real application window: system frame, remembered
geometry, our own icon, and one process.

It is optional on purpose. ``PySide6`` lives in the ``desktop`` extra; when it
is absent the caller falls back to the app-mode window, which needs nothing but
a browser that already exists.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit

from .config import config_dir

WINDOW_WIDTH = 1320
WINDOW_HEIGHT = 880
WINDOW_MIN = (960, 620)
STATE_FILE = "window.json"
TITLE = "Tailnet Panel"


def available() -> bool:
    """True when Qt WebEngine can actually be imported in this interpreter."""
    try:
        from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
    except Exception:  # noqa: BLE001 - any import problem means "not here"
        return False
    return True


def state_path() -> Path:
    return config_dir() / STATE_FILE


def load_state() -> Dict[str, Any]:
    """Remembered geometry, or an empty dict when there is nothing usable."""
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: Dict[str, Any] = {}
    for key in ("x", "y", "width", "height"):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            return {}
        out[key] = value
    out["maximized"] = bool(data.get("maximized"))
    return out


def save_state(state: Dict[str, Any]) -> None:
    try:
        path = state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass


def usable_geometry(state: Dict[str, Any],
                     screens: Optional[list] = None) -> Tuple[int, int, int, int]:
    """Clamp a remembered rectangle so a moved monitor cannot hide the window.

    ``screens`` is ``[(x, y, width, height), …]`` in virtual-desktop coordinates;
    it is passed in so this stays a pure function and is testable without Qt.
    """
    width = max(WINDOW_MIN[0], min(int(state.get("width", WINDOW_WIDTH)), 8000))
    height = max(WINDOW_MIN[1], min(int(state.get("height", WINDOW_HEIGHT)), 8000))
    x = int(state.get("x", 0))
    y = int(state.get("y", 0))
    if not screens:
        return x, y, width, height

    # A window is "home" when its top-left corner lands on some screen; that is
    # enough to drag it back, and it survives a monitor being unplugged. Even at
    # home it may be bigger than the screen it landed on (a 4K monitor was
    # unplugged), so clamp the size and keep the whole frame visible.
    for sx, sy, sw, sh in screens:
        if sx <= x < sx + sw and sy <= y < sy + sh:
            width = min(width, sw)
            height = min(height, sh)
            x = min(max(x, sx), sx + sw - width)
            y = min(max(y, sy), sy + sh - height)
            return x, y, width, height

    sx, sy, sw, sh = screens[0]
    width = min(width, sw)
    height = min(height, sh)
    return sx + max(0, (sw - width) // 2), sy + max(0, (sh - height) // 2), width, height


def same_origin(target: str, base: str) -> bool:
    """True when a URL is the panel itself (same scheme, host and port).

    The window has no tabs, so a link to GitHub must not navigate this Chromium
    away from the panel — it belongs in the system browser. Deciding that is a
    string comparison, which is why it lives here instead of inside the Qt
    subclass and is testable without Qt.
    """
    try:
        a, b = urlsplit(str(target)), urlsplit(str(base))
    except ValueError:
        return False
    return (a.scheme, a.hostname, a.port) == (b.scheme, b.hostname, b.port)


def run(url: str, *, title: str = TITLE) -> int:
    """Show the window and block until it closes. Returns a process exit code."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMainWindow

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(title)
    app.setApplicationDisplayName(title)

    window = QMainWindow()
    window.setWindowTitle(title)
    icon = _icon_path()
    if icon:
        window.setWindowIcon(QIcon(str(icon)))

    view = _make_view(window, url)
    window.setCentralWidget(view)
    window.setMinimumSize(*WINDOW_MIN)

    state = load_state()
    if state:
        screens = []
        for screen in app.screens():
            g = screen.availableGeometry()
            screens.append((g.x(), g.y(), g.width(), g.height()))
        x, y, w, h = usable_geometry(state, screens)
        window.setGeometry(x, y, w, h)
        if state.get("maximized"):
            window.showMaximized()
    else:
        window.resize(WINDOW_WIDTH, WINDOW_HEIGHT)

    view.load(QUrl(url))
    window.show()
    window.raise_()
    window.activateWindow()

    code = app.exec()

    geo = window.geometry()
    save_state({"x": geo.x(), "y": geo.y(), "width": geo.width(),
                "height": geo.height(), "maximized": window.isMaximized()})
    return code


def _make_view(parent: Any, base_url: str) -> Any:
    """A QWebEngineView whose off-origin links open in the real browser.

    Kept separate (and importing Qt only here) so ``same_origin`` and the rest of
    this module stay importable on a machine without PySide6.
    """
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWebEngineWidgets import QWebEngineView

    class PanelPage(QWebEnginePage):
        """No tabs and no address bar: the window only ever shows the panel."""

        def __init__(self, owner: Any = None) -> None:
            super().__init__(owner)
            self._children: list = []

        def acceptNavigationRequest(self, url, nav_type, is_main_frame):  # noqa: N802
            if is_main_frame:
                target = url.toString()
                if url.scheme() in ("http", "https") and not same_origin(target, base_url):
                    QDesktopServices.openUrl(url)
                    return False
            return True

        def createWindow(self, window_type):  # noqa: N802
            # ``target="_blank"`` asks for a window this app does not have.
            # Handing back a page lets the navigation arrive at the check above,
            # which sends it to the browser instead of opening nothing at all.
            child = PanelPage(self)
            self._children.append(child)
            return child

    view = QWebEngineView(parent)
    page = PanelPage(view)
    view.setPage(page)
    view._panel_page = page  # keep the page alive with the view
    return view


def _icon_path() -> Optional[Path]:
    """Find the packaged icon, if there is one."""
    candidates = []
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
        candidates.append(Path(frozen) / "icon.ico")
    here = Path(__file__).resolve().parent
    candidates.append(here.parent / "packaging" / "icon.ico")
    candidates.append(here / "icon.ico")
    for path in candidates:
        if path.is_file():
            return path
    return None
