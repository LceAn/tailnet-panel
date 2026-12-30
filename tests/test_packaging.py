"""The two build recipes must stay on their own side of the Qt line.

The small build is one file of ~10 MB that opens an Edge app window; the native
build is a directory that carries Qt WebEngine. Nothing else enforces that
split, so a build machine with PySide6 installed silently produced a 210 MB
"small" exe: PyInstaller's PySide6 hooks copy Qt in whether or not the app can
reach it. These tests read the recipes and hold the line.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SMALL = REPO / "packaging" / "tailnet-panel.spec"
NATIVE = REPO / "packaging" / "tailnet-panel-native.spec"


def reads(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class SmallSpecTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = reads(SMALL)

    def test_qt_is_excluded(self):
        self.assertIn('"PySide6"', self.text)
        # A hidden import would defeat the exclude: PyInstaller keeps whatever
        # it is told to keep, and the exclusion only drops what nothing needs.
        self.assertNotIn("PySide6.QtWebEngineWidgets", self.text)

    def test_it_stays_a_single_windowed_file(self):
        self.assertIn("console=False", self.text)
        self.assertNotIn("COLLECT(", self.text)

    def test_ci_builds_the_single_file_used_by_the_smoke_test(self):
        workflow = reads(REPO / ".github" / "workflows" / "ci.yml")
        command = next(line.strip() for line in workflow.splitlines()
                       if line.strip().startswith("run: python packaging/build.py")
                       and "--native" not in line)
        self.assertIn("--onefile", command.split())
        result = subprocess.run(
            [sys.executable, str(REPO / "packaging" / "build.py"), "--onefile", "--dry-run"],
            cwd=REPO, text=True, stdout=subprocess.PIPE, check=True,
        )
        self.assertIn(str(SMALL), result.stdout)


class NativeSpecTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = reads(NATIVE)

    def test_it_collects_a_directory(self):
        # onefile would unpack 200 MB of Qt on every launch: 50 s against 5 s.
        self.assertIn("COLLECT(", self.text)

    def test_it_does_not_exclude_qt(self):
        self.assertNotIn('"PySide6"', self.text.split("excludes")[1].split("]")[0])


if __name__ == "__main__":
    unittest.main()
