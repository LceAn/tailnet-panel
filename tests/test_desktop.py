"""The desktop shell: window command, browser discovery, single-instance probe."""

from __future__ import annotations

import threading
import unittest
from pathlib import Path
from unittest import mock

from tailnet_panel import appconfig, desktop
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

    def test_a_window_that_never_stays_up_falls_back_to_the_browser(self):
        # Edge can hand the URL to an instance that owns the profile and exit at
        # once. We retry once; if it still will not stay, open the default browser
        # rather than leaving the operator with no window at all.
        process = mock.Mock()
        process.wait.return_value = 0
        args = mock.Mock(browser="browser.exe", shell="app")
        with mock.patch.object(desktop, "find_browser", return_value="browser.exe"), \
                mock.patch.object(desktop.subprocess, "Popen", return_value=process) as popener, \
                mock.patch.object(desktop, "_find_window", return_value=0), \
                mock.patch.object(desktop.webbrowser, "open") as opener:
            # None means "someone else owns the window, keep serving" — returning 0
            # would stop the server under a window that is still on screen.
            self.assertIsNone(desktop.app_window("http://127.0.0.1:1/", args))
        opener.assert_called_once()
        self.assertEqual(popener.call_count, 2)

    def test_a_delegated_window_does_not_open_a_second_browser(self):
        process = mock.Mock()
        process.wait.return_value = 0
        args = mock.Mock(browser="browser.exe", shell="app")
        with mock.patch.object(desktop, "find_browser", return_value="browser.exe"), \
                mock.patch.object(desktop.subprocess, "Popen", return_value=process), \
                mock.patch.object(desktop, "_find_window", return_value=1234), \
                mock.patch.object(desktop.webbrowser, "open") as opener:
            self.assertIsNone(desktop.app_window("http://127.0.0.1:1/", args))
        opener.assert_not_called()

    def test_a_window_that_stayed_up_reports_its_exit_code(self):
        process = mock.Mock()
        process.wait.return_value = 0
        args = mock.Mock(browser="browser.exe", shell="app")
        clock = [0.0, 30.0]

        def fake_time():
            return clock.pop(0) if clock else 30.0

        with mock.patch.object(desktop, "find_browser", return_value="browser.exe"), \
                mock.patch.object(desktop.subprocess, "Popen", return_value=process), \
                mock.patch.object(desktop.time, "time", side_effect=fake_time):
            self.assertEqual(desktop.app_window("http://127.0.0.1:1/", args), 0)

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

    def test_saved_settings_become_the_defaults(self):
        parser = desktop.build_parser(appconfig.sanitize(
            {"host": "0.0.0.0", "port": 8765, "allowLan": True, "readonly": True,
             "openBrowser": False, "theme": "dark"}))
        args = parser.parse_args([])
        self.assertEqual(args.port, 8765)
        self.assertEqual(args.host, "0.0.0.0")


class PortPolicyTests(unittest.TestCase):
    """双击时不该抢 8724，但设置页里钉住的端口要照办。"""

    def test_stock_port_becomes_automatic(self):
        self.assertEqual(desktop.pick_port(8724, asked=False), 0)

    def test_zero_stays_automatic(self):
        self.assertEqual(desktop.pick_port(0, asked=False), 0)

    def test_a_pinned_port_is_kept(self):
        self.assertEqual(desktop.pick_port(8765, asked=False), 8765)

    def test_an_explicit_flag_always_wins(self):
        self.assertEqual(desktop.pick_port(8724, asked=True), 8724)
        self.assertEqual(desktop.pick_port(9001, asked=True), 9001)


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
