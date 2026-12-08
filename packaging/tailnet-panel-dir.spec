# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for the desktop build.

Build with ``python packaging/build.py``; the result is a single windowed
executable in ``dist/``. The front end is shipped as data (it is read from disk
at runtime, not imported), and ``tailnet_panel.demo`` is imported lazily by the
CLI, so it has to be named as a hidden import or --demo disappears in the bundle.
"""

from pathlib import Path

SPEC_DIR = Path(SPECPATH).resolve()  # noqa: F821 - provided by PyInstaller
REPO = SPEC_DIR.parent

analysis = Analysis(  # noqa: F821
    [str(SPEC_DIR / "entry.py")],
    pathex=[str(REPO)],
    binaries=[],
    datas=[
        (str(REPO / "tailnet_panel" / "web"), "tailnet_panel/web"),
        # The window loads it from disk at runtime (qt_window._icon_path).
        (str(SPEC_DIR / "icon.ico"), "."),
    ],
    hiddenimports=[
        "tailnet_panel.demo",
        "tailnet_panel.desktop",
        # No PySide6 here on purpose: this is the small build, and Qt is 200 MB.
        # qt_window.available() imports it inside a try, so the window falls back
        # to an Edge app window exactly as it would on a machine without Qt.
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # A dashboard does not need a GUI toolkit inside it. PySide6 is listed whole:
    # the build machine usually has it installed for --native, and the PySide6
    # hooks would otherwise copy all of Qt into a 10 MB single file.
    excludes=["tkinter", "pytest", "_pytest", "PIL", "numpy", "PySide6", "shiboken6",
              "PySide6.Qt3DCore", "PySide6.QtBluetooth", "PySide6.QtCharts",
              "PySide6.QtDataVisualization", "PySide6.QtDesigner",
              "PySide6.QtMultimedia", "PySide6.QtQuick3D", "PySide6.QtSql",
              "PySide6.QtTest", "PySide6.QtTextToSpeech"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(analysis.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="Tailnet Panel",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,           # no console window: this is a desktop app
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(SPEC_DIR / "icon.ico"),
)

# One directory, not one file. A one-file build unpacks ~10 MB into %TEMP% on
# every launch (3 s of a 3.4 s start), runs as *two* processes (bootloader +
# app), and deletes its own assets when the parent exits — which broke the UI
# twice. A directory starts in a fraction of a second as a single process and
# keeps its files where they are.
coll = COLLECT(  # noqa: F821
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="Tailnet Panel",
)
