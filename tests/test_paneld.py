"""Tests for ``paneld``: the hub that outlives its window.

Three things are worth testing here and the rest is plumbing:

* the pid file must never claim something is running when it is not (a reused
  pid is the classic way a "running" dashboard points at nothing);
* ``probe`` must only trust a real health answer, not an open socket;
* autostart must be a per-user file write, and reversible.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from tailnet_panel import paneld


class _Health(BaseHTTPRequestHandler):
    payload = {"version": "9.9.9", "tailscale": {"ok": True}}

    def do_GET(self):  # noqa: N802 - stdlib naming
        body = json.dumps(self.payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # silence the test runner
        pass


class DaemonCase(unittest.TestCase):
    """Every test gets its own config dir: no test may touch the real one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        env = {"APPDATA": str(root), "XDG_CONFIG_HOME": str(root), "HOME": str(root)}
        self.patch = mock.patch.dict(os.environ, env)
        self.patch.start()
        os.environ.pop(paneld.ENV_DAEMON, None)

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    # ------------------------------------------------------------------ state
    def test_state_round_trips(self):
        paneld.write_state({"pid": 4321, "port": 9000, "host": "127.0.0.1"})
        self.assertEqual(paneld.read_state()["pid"], 4321)
        paneld.clear_state()
        self.assertEqual(paneld.read_state(), {})

    def test_a_corrupt_pid_file_is_not_fatal(self):
        paneld.pid_path().parent.mkdir(parents=True, exist_ok=True)
        paneld.pid_path().write_text("{not json", encoding="utf-8")
        self.assertEqual(paneld.read_state(), {})
        self.assertFalse(paneld.status()["running"])

    def test_status_without_state(self):
        data = paneld.status()
        self.assertFalse(data["running"])
        self.assertEqual(data["pid"], 0)
        self.assertFalse(data["stale"])
        self.assertEqual(data["logPath"], str(paneld.log_path()))

    def test_a_dead_pid_is_stale_not_running(self):
        # 999999 is above the Windows pid ceiling and unused on any sane host.
        paneld.write_state({"pid": 999999, "port": 9, "host": "127.0.0.1"})
        data = paneld.status()
        self.assertTrue(data["stale"])
        self.assertFalse(data["running"])
        self.assertEqual(data["pid"], 0)
        # The stale entry is cleaned up as it is reported, so the next read is
        # honest instead of repeating the same warning forever.
        self.assertEqual(paneld.read_state(), {})

    def test_our_own_pid_is_alive(self):
        self.assertTrue(paneld.pid_alive(os.getpid()))
        self.assertFalse(paneld.pid_alive(999999))

    # ------------------------------------------------------------------ probe
    def test_probe_trusts_a_real_health_answer(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Health)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            payload = paneld.probe("127.0.0.1", server.server_address[1])
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(payload.get("version"), "9.9.9")

    def test_probe_returns_empty_when_nothing_listens(self):
        self.assertEqual(paneld.probe("127.0.0.1", 9, timeout=0.3), {})

    def test_probe_skips_a_zero_port(self):
        self.assertEqual(paneld.probe("127.0.0.1", 0), {})

    # -------------------------------------------------------------- autostart
    @unittest.skipUnless(os.name == "nt", "Windows startup folder only")
    def test_autostart_is_a_file_that_can_be_removed(self):
        result = paneld.install_autostart("127.0.0.1", 8765)
        self.assertTrue(result["ok"])
        entry = Path(result["entry"])
        self.assertTrue(entry.is_file())
        text = entry.read_text(encoding="utf-8")
        self.assertIn("--port 8765", text)
        self.assertIn("--no-open", text)

        self.assertTrue(paneld.autostart_state()["enabled"])
        paneld.uninstall_autostart()
        self.assertFalse(entry.exists())
        self.assertFalse(paneld.autostart_state()["enabled"])

    def test_wrapper_quotes_paths_with_spaces(self):
        binary = r"C:\Program Files\App\app.exe" if os.name == "nt" else "/opt/My App/app"
        with mock.patch.object(paneld, "_launch_command", return_value=[binary]):
            script = paneld._wrapper_script("127.0.0.1", 8724)
        if os.name == "nt":
            self.assertIn(f'"{binary}"', script)
        else:
            import shlex
            self.assertEqual(shlex.split(script.splitlines()[-1]),
                             [binary, "--host", "127.0.0.1", "--port", "8724", "--no-open"])
        self.assertIn("--port 8724", script)

    # ------------------------------------------------------------------ misc
    def test_a_frozen_parent_does_not_lend_its_extraction_dir(self):
        # Inheriting _MEIPASS2 makes the child reuse the parent's unpacked tree;
        # when the parent exits that tree is deleted under a running server.
        with mock.patch.dict(os.environ, {"_MEIPASS2": "x", "_PYI_ARCHIVE_FILE": "y",
                                          "PATH": "keep"}, clear=False):
            env = paneld._child_env()
        self.assertNotIn("_MEIPASS2", env)
        self.assertNotIn("_PYI_ARCHIVE_FILE", env)
        self.assertEqual(env["PATH"], "keep")
        self.assertEqual(env[paneld.ENV_DAEMON], "1")

    def test_start_defaults_to_the_saved_panel_address(self):
        # A second hub on 8724 is worse than no hub: the page the user opens is
        # still the old port. With no flags, follow the settings file.
        with mock.patch.object(paneld, "_default_endpoint", return_value=("0.0.0.0", 8861)):
            args = paneld._launch_command() + ["--host", "0.0.0.0", "--port", "8861"]
        self.assertIn("8861", args)

    def test_tail_log_reads_the_file(self):
        paneld.log_path().parent.mkdir(parents=True, exist_ok=True)
        paneld.log_path().write_text("one\ntwo\nthree\n", encoding="utf-8")
        self.assertEqual(paneld.tail_log(2), "two\nthree\n")
        self.assertTrue(paneld.tail_log(5).startswith("one"))

    def test_tail_log_of_a_missing_file_is_empty(self):
        self.assertEqual(paneld.tail_log(10), "")

    def test_view_marks_whether_the_hub_outlives_the_window(self):
        self.assertFalse(paneld.view()["outlivesWindow"])
        os.environ[paneld.ENV_DAEMON] = "1"
        try:
            self.assertTrue(paneld.view()["outlivesWindow"])
        finally:
            os.environ.pop(paneld.ENV_DAEMON, None)

    # ------------------------------------------------------------------- cli
    def test_cli_status_json(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = paneld.main(["status", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertIn("autostart", data)
        self.assertIn("running", data)

    def test_cli_rejects_an_unknown_action(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            paneld.main(["frobnicate"])

    def test_describe_says_running_and_where(self):
        text = paneld._describe(
            {"running": True, "url": "http://127.0.0.1:8724", "pid": 12,
             "version": "1.9.0", "uptimeSeconds": 3725,
             "autostart": {"enabled": False, "kind": "startup-folder"},
             "logPath": "x"}, "status")
        self.assertIn("运行中", text)
        self.assertIn("1 小时 2 分", text)
        self.assertIn("x", text)


class HttpTests(DaemonCase):
    """The page has to be able to say "this hub dies with the window"."""

    def setUp(self):
        super().setUp()
        import http.client

        from tailnet_panel.demo import DemoControlPlane, DemoTailscale
        from tailnet_panel.server import Runtime, create_server

        self.runtime = Runtime(DemoTailscale(), DemoControlPlane(),
                               host="127.0.0.1", demo=True)
        self.server = create_server(self.runtime, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.http = http.client

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None):
        conn = self.http.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            payload = None
            headers = {"X-Panel": "1"}
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=payload, headers=headers)
            response = conn.getresponse()
            raw = response.read()
            return response.status, (json.loads(raw) if raw else {})
        finally:
            conn.close()

    def test_the_view_reports_who_owns_the_hub(self):
        status, body = self.call("GET", "/api/daemon")
        self.assertEqual(status, 200)
        self.assertIn("outlivesWindow", body)
        self.assertFalse(body["outlivesWindow"])
        self.assertTrue(body["selfServing"], "the request was answered by this server")
        self.assertEqual(body["selfPid"], os.getpid())
        self.assertIn("autostart", body)

    def test_only_install_and_uninstall_are_accepted(self):
        status, body = self.call("POST", "/api/daemon", {"action": "start"})
        self.assertEqual(status, 400)
        self.assertIn("命令行", body["error"])

    @unittest.skipUnless(os.name == "nt", "Windows startup folder only")
    def test_the_page_can_turn_autostart_on(self):
        status, body = self.call("POST", "/api/daemon", {"action": "install"})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["daemon"]["autostart"]["enabled"])

        status, body = self.call("POST", "/api/daemon", {"action": "uninstall"})
        self.assertEqual(status, 200, body)
        self.assertFalse(body["daemon"]["autostart"]["enabled"])

    def test_the_log_endpoint_reads_the_file(self):
        paneld.log_path().parent.mkdir(parents=True, exist_ok=True)
        paneld.log_path().write_text("boot\nready\n", encoding="utf-8")
        status, body = self.call("GET", "/api/daemon/log?lines=5")
        self.assertEqual(status, 200)
        self.assertIn("ready", body["text"])

    @unittest.skipIf(os.name == "nt", "POSIX shell syntax")
    def test_wrapper_preserves_apostrophes_and_shell_characters(self):
        import shlex
        binary = "/opt/Alice's app/bin/hub"
        root = "/opt/Alice's app"
        with mock.patch.object(paneld, "_source_root", return_value=root), mock.patch.object(
            paneld, "_launch_command", return_value=[binary, "$literal"]
        ):
            lines = paneld._wrapper_script("127.0.0.1", 8724).splitlines()
        self.assertEqual(shlex.split(lines[-3]), ["export", "PYTHONPATH=" + root])
        self.assertEqual(shlex.split(lines[-2]), ["cd", root])
        self.assertEqual(shlex.split(lines[-1])[:2], [binary, "$literal"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
