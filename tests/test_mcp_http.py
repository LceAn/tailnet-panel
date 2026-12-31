"""HTTP-level tests for the MCP endpoint, token management and the log API.

The protocol itself is covered in ``test_mcp``; here the questions are the ones
only a real socket can answer: does a missing token get a 401 with a challenge,
does GET /mcp answer 405, does a write through the browser land in the log.
"""

from __future__ import annotations

import http.client
import json
import threading
import unittest

from tailnet_panel import appconfig
from tailnet_panel.demo import DemoControlPlane, DemoTailscale
from tailnet_panel.server import Runtime, create_server


class HttpCase(unittest.TestCase):
    settings = None

    def setUp(self):
        runtime = Runtime(DemoTailscale(), DemoControlPlane(), host="127.0.0.1",
                          demo=True, settings=self.settings)
        self.runtime = runtime
        self.server = create_server(runtime, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            sent = dict(headers or {})
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                sent.setdefault("Content-Type", "application/json")
            conn.request(method, path, body=payload, headers=sent)
            response = conn.getresponse()
            raw = response.read()
            return response.status, raw, dict(response.getheaders())
        finally:
            conn.close()

    def json(self, method, path, **kwargs):
        status, raw, headers = self.call(method, path, **kwargs)
        return status, (json.loads(raw) if raw else {}), headers

    def rpc(self, token, payload):
        headers = {"Authorization": "Bearer " + token} if token else {}
        return self.json("POST", "/mcp", body=payload, headers=headers)


PANEL = {"X-Panel": "1"}


class AuthTests(HttpCase):
    def test_missing_token_is_a_challenge(self):
        status, body, headers = self.rpc("", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(status, 401)
        self.assertIn("Bearer", headers.get("WWW-Authenticate", ""))
        self.assertEqual(body["error"]["code"], -32001)

    def test_bogus_token_is_refused(self):
        status, _, _ = self.rpc("tnpmcp_nope", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(status, 401)

    def test_auth_failure_is_logged(self):
        self.rpc("", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        entries = self.runtime.audit.read(10, kind="error")
        self.assertEqual(entries[0]["action"], "auth.mcp")

    def test_get_is_not_a_stream(self):
        status, _, headers = self.call("GET", "/mcp")
        self.assertEqual(status, 405)
        self.assertEqual(headers.get("Allow"), "POST")


class ProtocolOverHttpTests(HttpCase):
    def setUp(self):
        super().setUp()
        self.token = self.mint("Claude", ["read"])

    def mint(self, name, scopes):
        status, body, _ = self.json("POST", "/api/mcp/token",
                                    body={"name": name, "scopes": scopes}, headers=PANEL)
        self.assertEqual(status, 200, body)
        return body["token"]

    def test_initialize(self):
        status, body, _ = self.rpc(self.token, {"jsonrpc": "2.0", "id": 1,
                                                "method": "initialize",
                                                "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(status, 200)
        self.assertEqual(body["result"]["serverInfo"]["name"], "tailnet-panel")

    def test_a_notification_answers_202(self):
        status, raw, _ = self.call("POST", "/mcp",
                                   body={"jsonrpc": "2.0", "method": "notifications/initialized"},
                                   headers={"Authorization": "Bearer " + self.token})
        self.assertEqual(status, 202)
        self.assertEqual(raw, b"")

    def test_a_broken_body_answers_32700(self):
        status, body, _ = self.rpc(self.token, None)
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], -32700)

    def test_tool_call_shows_up_in_the_log(self):
        self.rpc(self.token, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                              "params": {"name": "list_devices", "arguments": {}}})
        status, body, _ = self.json("GET", "/api/log?kind=mcp")
        self.assertEqual(status, 200)
        self.assertEqual(body["entries"][0]["action"], "mcp.list_devices")
        self.assertEqual(body["entries"][0]["actor"], "Claude")


class TokenApiTests(HttpCase):
    def test_view_and_create_and_revoke(self):
        status, view, _ = self.json("GET", "/api/mcp")
        self.assertEqual(status, 200)
        self.assertTrue(view["enabled"])
        self.assertEqual(view["count"], 0)

        status, body, _ = self.json("POST", "/api/mcp/token",
                                    body={"name": "Cursor", "scopes": ["read", "policy:write"]},
                                    headers=PANEL)
        self.assertEqual(status, 200)
        self.assertTrue(body["token"].startswith("tnpmcp_"))
        token_id = body["entry"]["id"]

        status, view, _ = self.json("GET", "/api/mcp")
        self.assertEqual(view["count"], 1)
        self.assertNotIn(body["token"], json.dumps(view))

        status, _, _ = self.json("DELETE", "/api/mcp/token?id=" + token_id, headers=PANEL)
        self.assertEqual(status, 200)
        self.assertEqual(self.runtime.mcp.count(), 0)

    def test_creating_a_token_needs_the_panel_header(self):
        status, body, _ = self.json("POST", "/api/mcp/token",
                                    body={"name": "x", "scopes": ["read"]})
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "missing_header")

    def test_bad_scope_is_rejected(self):
        status, body, _ = self.json("POST", "/api/mcp/token",
                                    body={"name": "x", "scopes": ["root"]}, headers=PANEL)
        self.assertEqual(status, 400)

    def test_revoking_something_missing_is_404(self):
        status, _, _ = self.json("DELETE", "/api/mcp/token?id=mt_nope", headers=PANEL)
        self.assertEqual(status, 404)

    def test_token_creation_is_logged(self):
        self.json("POST", "/api/mcp/token", body={"name": "Cursor", "scopes": ["read"]},
                  headers=PANEL)
        entries = self.runtime.audit.read(5)
        self.assertEqual(entries[0]["action"], "mcp.token.create")
        self.assertEqual(entries[0]["target"], "Cursor")


class DisabledTests(HttpCase):
    settings = appconfig.sanitize({"mcp": False})

    def test_the_endpoint_says_so(self):
        status, body, _ = self.rpc("tnpmcp_whatever", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], -32000)


class LogApiTests(HttpCase):
    def test_filter_counts_include_matches_beyond_limit(self):
        self.runtime.audit.record("auth.login", target="office")
        self.runtime.audit.record("auth.login", target="Office TWO")
        self.runtime.audit.record("panel.settings", target="Office THREE")
        status, page, _ = self.json("GET", "/api/log?limit=1&kind=auth&q=office")
        self.assertEqual(status, 200)
        self.assertEqual(page["matched"], 2)
        self.assertGreaterEqual(page["total"], 3)
        self.assertEqual([e["target"] for e in page["entries"]], ["Office TWO"])

    def test_writes_are_recorded(self):
        devices = self.runtime.cp.devices()["devices"]
        device = devices[0]
        status, body, _ = self.json("POST", "/api/cp/device?action=name&id=" + device["id"],
                                    body={"name": "renamed-by-test"}, headers=PANEL)
        self.assertEqual(status, 200, body)
        status, log, _ = self.json("GET", "/api/log")
        self.assertEqual(status, 200)
        entry = log["entries"][0]
        self.assertEqual(entry["action"], "device.name")
        self.assertEqual(entry["target"], device["id"])
        self.assertEqual(entry["result"], "ok")
        self.assertEqual(entry["ip"], "127.0.0.1")

    def test_a_refused_write_is_recorded_too(self):
        status, body, _ = self.json("POST", "/api/cp/device?action=name&id=n404",
                                    body={"name": "ghost"}, headers=PANEL)
        self.assertGreaterEqual(status, 400)
        entry = self.runtime.audit.read(1)[0]
        self.assertEqual(entry["action"], "device.name")
        self.assertEqual(entry["result"], "error")
        self.assertTrue(entry["error"])

    def test_clear(self):
        self.json("POST", "/api/cp/device?action=name&id=" + self.runtime.cp.devices()["devices"][0]["id"],
                  body={"name": "x"}, headers=PANEL)
        status, body, _ = self.json("DELETE", "/api/log", headers=PANEL)
        self.assertEqual(status, 200)
        self.assertGreaterEqual(body["removed"], 1)
        status, log, _ = self.json("GET", "/api/log")
        # The clear itself is the only thing left, which is the point: someone
        # emptying the log should not be invisible.
        self.assertEqual([e["action"] for e in log["entries"]], ["log.clear"])

    def test_clear_needs_the_panel_header(self):
        status, _, _ = self.json("DELETE", "/api/log")
        self.assertEqual(status, 403)


class AboutPathsTests(HttpCase):
    def test_about_reports_both_stores(self):
        status, body, _ = self.json("GET", "/api/app/about")
        self.assertEqual(status, 200)
        self.assertIn("audit", body["paths"])
        self.assertIn("mcp", body["paths"])


if __name__ == "__main__":
    unittest.main()
