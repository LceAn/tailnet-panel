"""Build the Windows desktop executable.

    python packaging/build.py             # dist/Tailnet Panel/ (Edge window)
    python packaging/build.py --onefile   # dist/Tailnet Panel.exe (Edge window)
    python packaging/build.py --native    # dist/Tailnet Panel/ (Qt window)

The default build is a directory and opens the panel in an Edge/Chrome app
window. Use ``--onefile`` to package the standalone executable used by CI. ``--native`` ships Qt WebEngine so the panel gets a real application
window; that is a directory, so it is collected rather than packed — unpacking
200 MB of Qt on every launch would take 50 seconds.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SPEC = HERE / "tailnet-panel.spec"
SPEC_NATIVE = HERE / "tailnet-panel-native.spec"
SPEC_DIR = HERE / "tailnet-panel-dir.spec"
ICON = HERE / "icon.ico"

# PyInstaller's PySide6 hook copies everything Qt ships, not the subset the
# frozen app can reach. These are the parts a widgets + WebEngine program can
# never load: Qt's own UI translations, the *debug* halves of the WebEngine
# resource packs (only devtools reads them), and the modules behind them.
# Anything the running app does use stays — Core, Gui, Widgets, Network, Qml,
# Quick, WebChannel, WebEngineCore, shader tools, and opengl32sw, which is the
# software fallback that keeps the window alive in RDP sessions.
UNUSED_GLOBS = (
    "PySide6/translations",
    "PySide6/resources/*.debug.pak",
    "PySide6/resources/*.debug.bin",
    "PySide6/Qt6Charts.dll",
    "PySide6/Qt6DataVisualization.dll",
    "PySide6/Qt6Graphs.dll",
    "PySide6/Qt6Location.dll",
    "PySide6/Qt6Multimedia.dll",
    "PySide6/Qt6MultimediaWidgets.dll",
    "PySide6/Qt6RemoteObjects*.dll",
    "PySide6/Qt6Scxml*.dll",
    "PySide6/Qt6Sensors*.dll",
    "PySide6/Qt6Test.dll",
    "PySide6/Qt6TextToSpeech.dll",
    "PySide6/Qt6WebView*.dll",
    "PySide6/Qt63D*.dll",
    "PySide6/Qt6Quick3D*.dll",
    "PySide6/qml/Qt3D",
    "PySide6/qml/Qt5Compat",
    "PySide6/qml/QtCharts",
    "PySide6/qml/QtDataVisualization",
    "PySide6/qml/QtGraphs",
    "PySide6/qml/QtGraphs2D",
    "PySide6/qml/QtLocation",
    "PySide6/qml/QtMultimedia",
    "PySide6/qml/QtPositioning",
    "PySide6/qml/QtQuick3D",
    "PySide6/qml/QtRemoteObjects",
    "PySide6/qml/QtScxml",
    "PySide6/qml/QtSensors",
    "PySide6/qml/QtTest",
    "PySide6/qml/QtTextToSpeech",
    "PySide6/qml/QtWebView",
    "PySide6/plugins/sqldrivers",
    "PySide6/plugins/multimedia",
)


def _measure(path: Path) -> int:
    if path.is_dir():
        return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return path.stat().st_size if path.exists() else 0


def prune_native(dist_dir: Path) -> int:
    """Drop the Qt pieces the frozen app cannot load. Returns bytes freed."""
    internal = dist_dir / "_internal"
    freed = 0
    for pattern in UNUSED_GLOBS:
        for path in internal.glob(pattern):
            freed += _measure(path)
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
    return freed


def ensure_icon() -> None:
    if ICON.is_file():
        return
    print("icon missing, generating…")
    subprocess.run([sys.executable, str(HERE / "make_icon.py")], check=True, cwd=HERE)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the Tailnet Panel executable.")
    parser.add_argument("--clean", action="store_true", help="remove dist/ and build/ first")
    parser.add_argument("--dry-run", action="store_true", help="print the command and exit")
    parser.add_argument("--native", action="store_true",
                        help="Qt WebEngine build: a real window, a much bigger directory")
    parser.add_argument("--onefile", action="store_true",
                        help="single .exe (unpacks to %%TEMP%% on every start, two processes)")
    args = parser.parse_args()
    if args.native:
        spec, work = SPEC_NATIVE, HERE / "build-native"
    elif args.onefile:
        spec, work = SPEC, HERE / "build"
    else:
        spec, work = SPEC_DIR, HERE / "build-dir"

    ensure_icon()

    if args.clean:
        for path in (REPO / "dist", work):
            if path.is_dir():
                shutil.rmtree(path)
                print("removed", path)

    command = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--distpath", str(REPO / "dist"),
        "--workpath", str(work),
        str(spec),
    ]
    print(" ".join(command))
    if args.dry_run:
        return 0

    result = subprocess.run(command, cwd=REPO)
    if result.returncode:
        print("build failed", file=sys.stderr)
        return result.returncode

    onefile = args.onefile and not args.native
    target = REPO / "dist" / ("Tailnet Panel.exe" if onefile else "Tailnet Panel")
    if not target.exists():
        print("build finished but %s is missing" % target, file=sys.stderr)
        return 1
    if target.is_dir():
        try:
            freed = prune_native(target)
        except OSError as exc:
            # The build is already complete and runnable; a file that cannot be
            # deleted makes it bigger, not broken.
            freed = 0
            print("\nprune skipped (%s) — the build still runs, just larger" % exc)
        if freed:
            print("\npruned %.0f MB of Qt the frozen app cannot load" % (freed / (1024 * 1024)))
        size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
        print("\nbuilt %s (%.0f MB, directory)" % (target, size / (1024 * 1024)))
        print("run:  \"%s\"" % (target / "Tailnet Panel.exe"))
        print("ship it zipped, for example: python -m zipfile -c dist/native.zip \"%s\"" % target)
    else:
        print("\nbuilt %s (%.1f MB)" % (target, target.stat().st_size / (1024 * 1024)))
        print("double-click it, or run:  \"%s\"" % target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
