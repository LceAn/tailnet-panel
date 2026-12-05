"""Config storage: atomic writes, permissions, and never leaking the token."""

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from tailnet_panel.config import load_config, masked, save_config


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "nested" / "config.json"

    def test_roundtrip_creates_parent_dir(self):
        save_config({"apiKey": "tskey-api-abc", "tailnet": "x.ts.net"}, self.path)
        self.assertTrue(self.path.exists())
        data = load_config(self.path)
        self.assertEqual(data["apiKey"], "tskey-api-abc")
        self.assertEqual(data["tailnet"], "x.ts.net")

    @unittest.skipIf(os.name == "nt", "POSIX permissions only")
    def test_file_is_owner_only(self):
        save_config({"apiKey": "secret"}, self.path)
        mode = stat.S_IMODE(self.path.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_missing_file_returns_empty_dict(self):
        self.assertEqual(load_config(self.path), {})

    def test_corrupt_file_returns_empty_dict(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(load_config(self.path), {})

    def test_non_object_json_returns_empty_dict(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("[1, 2, 3]", encoding="utf-8")
        self.assertEqual(load_config(self.path), {})

    def test_replace_keeps_old_content_intact_on_failure(self):
        save_config({"apiKey": "first"}, self.path)
        with self.assertRaises(TypeError):
            save_config({"apiKey": object()}, self.path)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["apiKey"], "first")

    def test_masked_never_returns_whole_secret(self):
        self.assertEqual(masked("tskey-api-ABCD"), "ABCD")
        self.assertEqual(masked("ab"), "")
        self.assertEqual(masked(""), "")


if __name__ == "__main__":
    unittest.main()
