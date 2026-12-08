#!/usr/bin/env python3
"""Archived launcher for the browser console.

This is the shape the panel had before the desktop build became the only place
that can change anything: a terminal command, a port, and a browser that was
allowed to write. It still starts a server — that server just answers the same
read-only view a browser gets when it opens the desktop panel. Kept as a record,
and as an emergency way to look at a machine over SSH.

    python archive/web-console/serve.py --port 8899

Run it from the repository root, or with the package installed (`pipx install
tailnet-panel`); there is no second copy of the implementation here.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="已归档的浏览器版面板（只读）")
    parser.add_argument("--port", type=int, default=8899)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--demo", action="store_true", help="合成数据，不碰 daemon")
    args = parser.parse_args(argv)

    if (REPO / "tailnet_panel").is_dir() and str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))

    try:
        from tailnet_panel.cli import main as panel_main
    except ImportError:
        print("找不到 tailnet_panel。请在仓库根目录运行，或先 pipx install tailnet-panel。",
              file=sys.stderr)
        return 2

    forwarded = ["--port", str(args.port), "--host", args.host, "--no-open"]
    if args.demo:
        forwarded.append("--demo")
    print("浏览器版面板已归档：它只提供只读视图。要改东西请用桌面程序。", file=sys.stderr)
    return panel_main(forwarded)


if __name__ == "__main__":
    raise SystemExit(main())
