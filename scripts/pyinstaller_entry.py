"""Entry point for the PyInstaller build (no package-relative imports)."""

import sys

from tailnet_panel.cli import main

if __name__ == "__main__":
    sys.exit(main())
