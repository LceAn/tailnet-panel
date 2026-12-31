"""The audit trail: what is recorded, what is filtered, what survives a restart."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from tailnet_panel.audit import AuditLog, default_path


class MemoryOnlyTests(unittest.TestCase):
    def test_no_file_is_written(self):
        log = AuditLog(None)
        log.record("device.delete", target="dev1")
        self.assertEqual(log.path, "")
        self.assertFalse(log.persistent)
        self.assertEqual(log.count(), 1)

    def test_newest_first(self):
        log = AuditLog(None)
        log.record("panel.settings")
        log.record("device.delete", target="dev1")
        entries = log.read(10)
        self.assertEqual([e["action"] for e in entries], ["device.delete", "panel.settings"])

    def test_record_carries_the_details(self):
        log = AuditLog(None)
        log.record("device.name", source="mcp", actor="Claude", target="n123",
                   detail={"name": "router"}, ip="127.0.0.1", ms=7)
        entry = log.read(1)[0]
        self.assertEqual(entry["source"], "mcp")
        self.assertEqual(entry["actor"], "Claude")
        self.assertEqual(entry["target"], "n123")
        self.assertEqual(entry["detail"], {"name": "router"})
        self.assertEqual(entry["ms"], 7)
        self.assertIn("at", entry)
        self.assertIn("ts", entry)


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.log = AuditLog(None)
        self.log.record("panel.settings")
        self.log.record("device.delete", source="web", target="n1")
        self.log.record("mcp.list_devices", source="mcp", actor="Claude")
        self.log.record("auth.login", result="error", error="口令不正确")

    def test_kind_mcp(self):
        entries = self.log.read(10, kind="mcp")
        self.assertEqual([e["action"] for e in entries], ["mcp.list_devices"])

    def test_kind_panel_excludes_mcp(self):
        entries = self.log.read(10, kind="panel")
        self.assertEqual({e["source"] for e in entries}, {"web"})

    def test_kind_error(self):
        entries = self.log.read(10, kind="error")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["error"], "口令不正确")

    def test_query_matches_target_and_actor(self):
        self.assertEqual(len(self.log.read(10, query="n1")), 1)
        self.assertEqual(len(self.log.read(10, query="claude")), 1)
        self.assertEqual(len(self.log.read(10, query="logger")), 0)

    def test_limit_is_respected(self):
        self.assertEqual(len(self.log.read(2)), 2)


class FileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "operations.log"

    def test_entries_are_json_lines(self):
        log = AuditLog(self.path)
        log.record("panel.settings")
        log.record("device.delete", target="n1")
        lines = self.path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[1])["target"], "n1")

    def test_a_restart_still_shows_history(self):
        AuditLog(self.path).record("device.delete", target="n1")
        reopened = AuditLog(self.path)
        self.assertEqual(reopened.count(), 1)
        self.assertEqual(reopened.read(5)[0]["target"], "n1")

    def test_rotation_keeps_one_previous_file(self):
        log = AuditLog(self.path, max_bytes=1000)
        for index in range(12):
            log.record("device.name", target="n%d" % index)
        backup = self.path.with_suffix(".log.1")
        self.assertTrue(backup.is_file(), "expected a rotated file")
        # Rotating is a rename, not a rewrite: every entry lands on exactly one
        # line across the two files, and the newest one is still the newest.
        lines = (backup.read_text(encoding="utf-8").strip().splitlines()
                 + self.path.read_text(encoding="utf-8").strip().splitlines())
        self.assertEqual(len(lines), 12)
        self.assertEqual(AuditLog(self.path).read(1)[0]["target"], "n11")

    def test_clear_removes_memory_and_files(self):
        log = AuditLog(self.path)
        log.record("device.delete")
        removed = log.clear()
        self.assertEqual(removed, 1)
        self.assertFalse(self.path.exists())
        self.assertEqual(log.count(), 0)
        self.assertEqual(AuditLog(self.path).count(), 0)

    def test_torn_line_is_ignored(self):
        self.path.write_text('{"action": "ok"}\n{not json\n', encoding="utf-8")
        log = AuditLog(self.path)
        self.assertEqual(log.count(), 1)

    def test_concurrent_writes_do_not_interleave(self):
        log = AuditLog(self.path)

        def worker(index):
            for _ in range(10):
                log.record("device.touch", target="n%d" % index, detail={"a": "x" * 40})

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(log.count(), 60)
        lines = self.path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 60)
        for line in lines:
            json.loads(line)  # every line must still parse


class PathTests(unittest.TestCase):
    def test_default_path_sits_next_to_the_config(self):
        self.assertEqual(default_path().name, "operations.log")


if __name__ == "__main__":
    unittest.main()

class PrivateHistoryTests(unittest.TestCase):
    def test_mask_before_persist_search_and_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "operations.log"
            path.write_bytes(b'\xff\n{"action":"old","detail":{"authorization":"fixture-old"}}\n')
            log = AuditLog(path)
            entry = log.record("local.prefs", detail={
                "nested": [{"apiKey": "fixture-a", "label": "kitchen"}],
                "client_secret": "fixture-b",
                "url": "https://demo.invalid/a?access_token=fixture-c&n=2",
            }, error="upstream Bearer fixture-d")
            self.assertIn("kitchen", str(entry))
            self.assertNotIn("fixture-", str(entry))
            self.assertEqual(log.read(query="fixture-"), [])
            self.assertNotIn(b"fixture-", path.read_bytes().splitlines()[-1])
            self.assertEqual(len(AuditLog(path).read()), 2)
            self.assertNotIn("fixture-", str(AuditLog(path).read()))

    def test_record_and_read_are_isolated(self):
        log = AuditLog()
        detail = {"nested": [{"label": "original"}]}
        a = log.record("panel.settings", detail=detail)
        detail["nested"][0]["label"] = "changed"
        a["result"] = "other"
        log.read()[0]["detail"].clear()
        saved = log.read()[0]
        self.assertEqual(saved["result"], "ok")
        self.assertEqual(saved["detail"]["nested"][0]["label"], "original")

    def test_count_matches_before_limit(self):
        log = AuditLog()
        log.record("auth.login", result="error", error="rejected")
        log.record("mcp.call", source="mcp", target="LAB", result="error")
        log.record("mcp.call", source="mcp", target="LAB2", result="error")
        log.record("panel.settings")
        page = log.page(1, kind="error", query="lab")
        self.assertEqual((page["total"], page["matched"]), (4, 2))
        self.assertEqual([e["target"] for e in page["entries"]], ["LAB2"])

    def test_torn_tail_cannot_swallow_next_valid_entry(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "operations.log"
            path.write_bytes(b'{"action":"first"}\n{"broken":')
            log = AuditLog(path)
            log.record("auth.login")
            self.assertEqual([e["action"] for e in AuditLog(path).read()], ["auth.login", "first"])

    def test_readonly_history_fails_clear_and_keeps_memory(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "operations.log"
            log = AuditLog(path)
            log.record("panel.settings")
            with patch.object(Path, "unlink", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    log.clear()
            self.assertEqual(log.count(), 1)
            self.assertTrue(path.exists())
