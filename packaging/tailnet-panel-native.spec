# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for the *native* desktop build (Qt WebEngine).

Same application as ``tailnet-panel.spec``, different window: this one ships Qt
WebEngine so the panel opens in a real application window instead of an Edge
app window. It is a directory build on purpose — a single file would have to
unpack ~200 MB of Qt on every launch, and that is a 50-second startup.

Build with ``python packaging/build-native.py``.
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
        (str(SPEC_DIR / "icon.ico"), "."),
    ],
    hiddenimports=[
        "tailnet_panel.demo",
        "tailnet_panel.desktop",
        "tailnet_panel.qt_window",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebChannel",
        "PySide6.QtNetwork",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "_pytest", "PIL", "numpy",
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
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(SPEC_DIR / "icon.ico"),
)

coll = COLLECT(  # noqa: F821
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="Tailnet Panel",
)
