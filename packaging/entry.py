"""Entry point for the packaged desktop build (PyInstaller calls this)."""

import sys

from tailnet_panel.desktop import main

if __name__ == "__main__":
    sys.exit(main())
