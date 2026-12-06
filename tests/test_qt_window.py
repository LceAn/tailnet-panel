"""Geometry and state handling for the Qt window.

These run without PySide6: the parts worth testing are the pure ones — what a
remembered rectangle turns into, and what happens to a corrupt state file.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tailnet_panel import qt_window

SCREEN = (0, 0, 1920, 1080)


class UsableGeometryTests(unittest.TestCase):
    def test_a_saved_rect_on_a_live_screen_survives(self):
        state = {"x": 120, "y": 90, "width": 1300, "height": 900}
        self.assertEqual(qt_window.usable_geometry(state, [SCREEN]), (120, 90, 1300, 900))

    def test_missing_fields_fall_back_to_the_default_size(self):
        x, y, w, h = qt_window.usable_geometry({}, [SCREEN])
        self.assertEqual((w, h), (qt_window.WINDOW_WIDTH, qt_window.WINDOW_HEIGHT))
        self.assertEqual((x, y), (0, 0))

    def test_a_tiny_saved_window_is_lifted_to_the_minimum(self):
        _, _, w, h = qt_window.usable_geometry({"width": 200, "height": 150}, [SCREEN])
        self.assertEqual((w, h), qt_window.WINDOW_MIN)

    def test_a_window_on_an_unplugged_monitor_comes_home_centred(self):
        state = {"x": 4000, "y": 2500, "width": 1200, "height": 800}
        x, y, w, h = qt_window.usable_geometry(state, [SCREEN])
        self.assertEqual((w, h), (1200, 800))
        self.assertEqual(x, (1920 - 1200) // 2)
        self.assertEqual(y, (1080 - 800) // 2)

    def test_a_window_larger_than_the_screen_is_shrunk_to_fit(self):
        state = {"x": 0, "y": 0, "width": 4000, "height": 3000}
        _, _, w, h = qt_window.usable_geometry(state, [SCREEN])
        self.assertEqual((w, h), (1920, 1080))

    def test_without_screen_info_the_rect_is_returned_as_is(self):
        state = {"x": 5000, "y": 100, "width": 1200, "height": 800}
        self.assertEqual(qt_window.usable_geometry(state, []), (5000, 100, 1200, 800))

    def test_a_corner_just_inside_a_second_screen_counts_as_home(self):
        second = (1920, 0, 1600, 900)
        state = {"x": 2000, "y": 50, "width": 1200, "height": 800}
        self.assertEqual(qt_window.usable_geometry(state, [SCREEN, second]),
                         (2000, 50, 1200, 800))


class StateFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"APPDATA": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dir = Path(self.tmp.name) / "TailnetPanel"

    def test_round_trip(self):
        qt_window.save_state({"x": 10, "y": 20, "width": 1200, "height": 800,
                              "maximized": True})
        state = qt_window.load_state()
        self.assertEqual(state, {"x": 10, "y": 20, "width": 1200, "height": 800,
                                 "maximized": True})

    def test_missing_file_is_empty(self):
        self.assertEqual(qt_window.load_state(), {})

    def test_corrupt_json_is_empty(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / qt_window.STATE_FILE).write_text("{not json", encoding="utf-8")
        self.assertEqual(qt_window.load_state(), {})

    def test_a_partial_record_is_rejected_whole(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / qt_window.STATE_FILE).write_text(
            json.dumps({"x": 1, "y": 2, "width": 800}), encoding="utf-8")
        self.assertEqual(qt_window.load_state(), {})

    def test_booleans_are_not_mistaken_for_coordinates(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / qt_window.STATE_FILE).write_text(
            json.dumps({"x": True, "y": 0, "width": 800, "height": 600}), encoding="utf-8")
        self.assertEqual(qt_window.load_state(), {})

    def test_a_non_object_payload_is_ignored(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / qt_window.STATE_FILE).write_text("[1, 2, 3]", encoding="utf-8")
        self.assertEqual(qt_window.load_state(), {})

    def test_saving_does_not_blow_up_on_a_read_only_location(self):
        # No assertion beyond "it did not raise": a window that cannot remember
        # its size is annoying, not fatal.
        with mock.patch.object(qt_window, "state_path", return_value=Path("/proc/nope/x")):
            qt_window.save_state({"x": 0, "y": 0, "width": 800, "height": 600})


class AvailabilityTests(unittest.TestCase):
    def test_available_is_a_bool(self):
        self.assertIsInstance(qt_window.available(), bool)


class SameOriginTests(unittest.TestCase):
    """The window refuses to navigate away from the panel, so the test of "is
    this the panel" has to be exactly right: too strict sends every page change
    to the browser, too loose lets GitHub load inside the app window."""

    BASE = "http://127.0.0.1:8724"

    def test_panel_paths_are_the_same_origin(self):
        for target in ("http://127.0.0.1:8724/", "http://127.0.0.1:8724/#/about",
                       "http://127.0.0.1:8724/js/views/about.js"):
            self.assertTrue(qt_window.same_origin(target, self.BASE), target)

    def test_links_out_are_external(self):
        for target in ("https://github.com/LceAn/tailnet-panel",
                       "https://github.com/LceAn/tailnet-panel/releases",
                       "http://127.0.0.1:8725/",       # a different panel port
                       "https://127.0.0.1:8724/"):     # same host, other scheme
            self.assertFalse(qt_window.same_origin(target, self.BASE), target)

    def test_a_lan_bind_matches_the_lan_url(self):
        base = "http://0.0.0.0:8724"
        self.assertTrue(qt_window.same_origin("http://0.0.0.0:8724/#/settings", base))
        # a page reached by its LAN IP is a different origin from 0.0.0.0, and
        # that is fine: the browser window only ever loads the url it was given.
        self.assertFalse(qt_window.same_origin("http://192.168.1.9:8724/", base))

    def test_garbage_does_not_raise(self):
        self.assertFalse(qt_window.same_origin("", self.BASE))
        self.assertFalse(qt_window.same_origin("not a url", self.BASE))


if __name__ == "__main__":
    unittest.main()
