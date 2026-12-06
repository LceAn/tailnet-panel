"""The desktop shell: window command, browser discovery, single-instance probe."""

from __future__ import annotations

import threading
import unittest
from pathlib import Path

from tailnet_panel import desktop
from tailnet_panel.demo import DemoControlPlane, DemoTailscale
from tailnet_panel.server import Runtime, create_server


class WindowCommandTests(unittest.TestCase):
    def test_window_is_an_app_window_with_a_private_profile(self):
        command = desktop.window_command("browser.exe", "http://127.0.0.1:1234")
        self.assertEqual(command[0], "browser.exe")
        self.assertIn("--app=http://127.0.0.1:1234", command)
        self.assertTrue(any(arg.startswith("--user-data-dir=") for arg in command))
        self.assertTrue(any(arg.startswith("--window-size=") for arg in command))
        # Keep the browser from surviving the window.
        self.assertIn("--disable-background-mode", command)

    def test_profile_lives_under_the_app_directory(self):
        profile = desktop.window_profile()
        self.assertTrue(profile.is_dir())
        self.assertEqual(profile.name, "window")

    def test_find_browser_returns_a_real_file_or_nothing(self):
        found = desktop.find_browser()
        if found is not None:
            self.assertTrue(Path(found).is_file(), found)


class ParserTests(unittest.TestCase):
    def test_window_is_on_by_default_and_can_be_turned_off(self):
        parser = desktop.build_parser()
        self.assertTrue(parser.parse_args([]).window)
        self.assertFalse(parser.parse_args(["--no-window"]).window)

    def test_demo_flag_survives_the_desktop_parser(self):
        self.assertTrue(desktop.build_parser().parse_args(["--demo"]).demo)

    def test_desktop_flag_is_hidden_but_still_tolerated(self):
        parser = desktop.build_parser()
        self.assertNotIn("--desktop", parser.format_help())
        # Pasting a full CLI command line must not fail here.
        self.assertTrue(parser.parse_args(["--desktop"]).window)


class SingleInstanceTests(unittest.TestCase):
    def setUp(self):
        runtime = Runtime(DemoTailscale(), DemoControlPlane(), host="127.0.0.1", demo=True)
        self.server = create_server(runtime, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()

    def test_running_panel_is_detected(self):
        self.assertTrue(desktop.already_running("127.0.0.1", self.port))

    def test_closed_port_is_not_running(self):
        self.assertFalse(desktop.already_running("127.0.0.1", 9))

    def test_port_zero_skips_the_probe(self):
        self.assertFalse(desktop.already_running("127.0.0.1", 0))


if __name__ == "__main__":
    unittest.main()
