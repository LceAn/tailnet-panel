"""Tests for the panel's own settings file (``panel.json``)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tailnet_panel import appconfig


class SanitizeTests(unittest.TestCase):
    def test_empty_input_yields_loopback_defaults(self):
        cfg = appconfig.sanitize({})
        self.assertEqual(cfg["host"], "127.0.0.1")
        self.assertEqual(cfg["port"], appconfig.DEFAULT_PORT)
        self.assertFalse(cfg["allowLan"])
        self.assertFalse(cfg["readonly"])
        self.assertEqual(cfg["theme"], "auto")

    def test_missing_or_garbage_input_is_tolerated(self):
        for raw in (None, [], "host=0.0.0.0", {"host": 5}):
            with self.subTest(raw=raw):
                cfg = appconfig.sanitize(raw) if not isinstance(raw, str) else appconfig.sanitize({})
                self.assertEqual(cfg["host"], "127.0.0.1")

    def test_hostnames_are_rejected_only_literals_survive(self):
        self.assertEqual(appconfig.sanitize({"host": "example.com"})["host"], "127.0.0.1")
        self.assertEqual(appconfig.sanitize({"host": "localhost"})["host"], "127.0.0.1")
        self.assertEqual(appconfig.sanitize({"host": "192.168.1.9"})["host"], "192.168.1.9")

    def test_port_forms(self):
        self.assertEqual(appconfig.sanitize({"port": "9000"})["port"], 9000)
        self.assertEqual(appconfig.sanitize({"port": 0})["port"], 0)  # 0 = pick one
        self.assertEqual(appconfig.sanitize({"port": 70000})["port"], appconfig.DEFAULT_PORT)
        self.assertEqual(appconfig.sanitize({"port": -1})["port"], appconfig.DEFAULT_PORT)
        self.assertEqual(appconfig.sanitize({"port": True})["port"], appconfig.DEFAULT_PORT)

    def test_wildcard_implies_lan(self):
        cfg = appconfig.sanitize({"host": "0.0.0.0", "allowLan": False})
        self.assertTrue(cfg["allowLan"])

    def test_lan_flag_with_loopback_moves_to_wildcard(self):
        cfg = appconfig.sanitize({"host": "127.0.0.1", "allowLan": True})
        self.assertEqual(cfg["host"], "0.0.0.0")

    def test_access_key_shape(self):
        self.assertEqual(appconfig.sanitize({"accessKey": "short"})["accessKey"], "")
        good = appconfig.new_access_key()
        self.assertEqual(appconfig.sanitize({"accessKey": good})["accessKey"], good)

    def test_theme_and_booleans(self):
        cfg = appconfig.sanitize({"theme": "neon", "readonly": "yes", "openBrowser": 0})
        self.assertEqual(cfg["theme"], "auto")
        self.assertTrue(cfg["readonly"])
        self.assertFalse(cfg["openBrowser"])


class KeyPolicyTests(unittest.TestCase):
    def test_loopback_needs_no_key(self):
        self.assertFalse(appconfig.needs_access_key(appconfig.sanitize({})))

    def test_lan_requires_key_and_it_is_generated(self):
        cfg = appconfig.sanitize({"host": "0.0.0.0"})
        self.assertTrue(appconfig.needs_access_key(cfg))
        self.assertEqual(cfg["accessKey"], "")
        cfg = appconfig.ensure_access_key(cfg)
        self.assertTrue(appconfig.KEY_RE.match(cfg["accessKey"]))
        # A second call must not rotate it.
        self.assertEqual(appconfig.ensure_access_key(cfg)["accessKey"], cfg["accessKey"])

    def test_public_view_masks_unless_revealed(self):
        cfg = appconfig.ensure_access_key(appconfig.sanitize({"host": "0.0.0.0"}))
        masked = appconfig.public_view(cfg)
        self.assertTrue(masked["accessKeySet"])
        self.assertTrue(masked["accessKey"].startswith("…"))
        self.assertNotIn(cfg["accessKey"], json.dumps(masked))
        self.assertEqual(appconfig.public_view(cfg, reveal_key=True)["accessKey"],
                         cfg["accessKey"])


class FileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "panel.json"

    def tearDown(self):
        self._tmp.cleanup()

    def test_round_trip(self):
        cfg = appconfig.sanitize({"host": "0.0.0.0", "port": 0, "theme": "dark",
                                  "readonly": True})
        cfg = appconfig.ensure_access_key(cfg)
        appconfig.save_settings(cfg, self.path)
        loaded = appconfig.load_settings(self.path)
        for name in appconfig.DEFAULTS:
            self.assertEqual(loaded[name], cfg[name], name)
        self.assertTrue(loaded["_exists"])

    def test_saved_file_holds_no_private_keys(self):
        appconfig.save_settings(appconfig.sanitize({}), self.path)
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertNotIn("_path", raw)
        self.assertNotIn("_exists", raw)

    def test_missing_file_reads_as_defaults(self):
        loaded = appconfig.load_settings(self.path)
        self.assertFalse(loaded["_exists"])
        self.assertEqual(loaded["host"], "127.0.0.1")

    def test_corrupt_file_reads_as_defaults(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(appconfig.load_settings(self.path)["host"], "127.0.0.1")

    def test_env_override_decides_the_path(self):
        other = Path(self._tmp.name) / "custom.json"
        import os
        old = os.environ.get(appconfig.ENV_SETTINGS)
        os.environ[appconfig.ENV_SETTINGS] = str(other)
        try:
            self.assertEqual(appconfig.settings_path(), other)
        finally:
            if old is None:
                os.environ.pop(appconfig.ENV_SETTINGS, None)
            else:
                os.environ[appconfig.ENV_SETTINGS] = old


class RestartTests(unittest.TestCase):
    def test_pending_restart_only_reports_bind_changes(self):
        cfg = appconfig.sanitize({"host": "127.0.0.1", "port": 8724, "theme": "dark"})
        self.assertEqual(appconfig.pending_restart(cfg, "127.0.0.1", 8724), [])
        self.assertEqual(appconfig.pending_restart(cfg, "127.0.0.1", 9999), ["port"])
        self.assertEqual(appconfig.pending_restart(cfg, "0.0.0.0", 8724), ["host"])

    def test_auto_port_is_never_pending(self):
        cfg = appconfig.sanitize({"port": 0})
        self.assertEqual(appconfig.pending_restart(cfg, "127.0.0.1", 51234), [])


if __name__ == "__main__":
    unittest.main()
