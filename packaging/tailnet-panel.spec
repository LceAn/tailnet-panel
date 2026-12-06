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
    datas=[(str(REPO / "tailnet_panel" / "web"), "tailnet_panel/web")],
    hiddenimports=["tailnet_panel.demo", "tailnet_panel.desktop"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # A dashboard does not need a GUI toolkit or the test harness inside it.
    excludes=["tkinter", "pytest", "_pytest", "PIL", "numpy"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(analysis.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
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
