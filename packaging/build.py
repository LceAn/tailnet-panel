"""Build the Windows desktop executable.

    python packaging/build.py             # dist/Tailnet Panel.exe (Edge window)
    python packaging/build.py --native    # dist/Tailnet Panel/ (Qt window)

The default build is one file of ~10 MB and opens the panel in an Edge/Chrome
app window. ``--native`` ships Qt WebEngine so the panel gets a real application
window; that is a directory of ~570 MB, so it is collected rather than packed —
unpacking 200 MB of Qt on every launch would take 50 seconds.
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
    parser.add_argument("--native", action="store_true",
                        help="Qt WebEngine build: a real window, a much bigger directory")
    args = parser.parse_args()
    spec = SPEC_NATIVE if args.native else SPEC
    work = HERE / ("build-native" if args.native else "build")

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

    target = REPO / "dist" / ("Tailnet Panel" if args.native else "Tailnet Panel.exe")
    if not target.exists():
        print("build finished but %s is missing" % target, file=sys.stderr)
        return 1
    if target.is_dir():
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
