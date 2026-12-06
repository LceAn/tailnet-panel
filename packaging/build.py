"""Build the Windows desktop executable.

    python packaging/build.py

Produces ``dist/Tailnet Panel.exe``: a windowed build (no console) that starts
the panel on a private port and opens it in its own Edge window. Needs
PyInstaller (``pip install pyinstaller``); nothing else.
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
ICON = HERE / "icon.ico"


def ensure_icon() -> None:
    if ICON.is_file():
        return
    print("icon missing, generating…")
    subprocess.run([sys.executable, str(HERE / "make_icon.py")], check=True, cwd=HERE)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the Tailnet Panel executable.")
    parser.add_argument("--clean", action="store_true", help="remove dist/ and build/ first")
    parser.add_argument("--dry-run", action="store_true", help="print the command and exit")
    args = parser.parse_args()

    ensure_icon()

    if args.clean:
        for path in (REPO / "dist", HERE / "build"):
            if path.is_dir():
                shutil.rmtree(path)
                print("removed", path)

    command = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--distpath", str(REPO / "dist"),
        "--workpath", str(HERE / "build"),
        str(SPEC),
    ]
    print(" ".join(command))
    if args.dry_run:
        return 0

    result = subprocess.run(command, cwd=REPO)
    if result.returncode:
        print("build failed", file=sys.stderr)
        return result.returncode

    target = REPO / "dist" / "Tailnet Panel.exe"
    if target.is_file():
        size = target.stat().st_size / (1024 * 1024)
        print("\nbuilt %s (%.1f MB)" % (target, size))
        print("double-click it, or run:  \"%s\"" % target)
    else:
        print("build finished but %s is missing" % target, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
