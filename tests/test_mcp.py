"""MCP: token scoping, the JSON-RPC surface, and what gets written to the log."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tailnet_panel import mcp
from tailnet_panel.audit import AuditLog
from tailnet_panel.demo import DemoControlPlane, DemoTailscale
from tailnet_panel.errors import PanelError
from tailnet_panel.server import Runtime


def runtime(**kwargs):
    settings = kwargs.pop("settings", None)
    return Runtime(DemoTailscale(), DemoControlPlane(), host="127.0.0.1",
                   demo=True, settings=settings, **kwargs)


def call(app, entry, method, params=None, message_id=1):
    payload = {"jsonrpc": "2.0", "id": message_id, "method": method}
    if params is not None:
        payload["params"] = params
    return mcp.handle(app, entry, payload, "127.0.0.1")


def call_tool(app, entry, name, arguments=None):
    reply = call(app, entry, "tools/call", {"name": name, "arguments": arguments or {}})
    return reply["result"]


class TokenStoreTests(unittest.TestCase):
    def test_secret_is_returned_once_and_stored_hashed(self):
        store = mcp.TokenStore(None)
        entry, secret = store.create("Claude", ["read"])
        self.assertTrue(secret.startswith(mcp.TOKEN_PREFIX))
        self.assertEqual(entry["name"], "Claude")
        self.assertNotIn("hash", entry)
        self.assertNotIn(secret, json.dumps(store.list()))

    def test_verify_accepts_the_secret_and_nothing_else(self):
        store = mcp.TokenStore(None)
        _, secret = store.create("Claude", ["read"])
        self.assertIsNotNone(store.verify(secret))
        self.assertIsNone(store.verify(secret + "x"))
        self.assertIsNone(store.verify(""))
        self.assertIsNone(store.verify("tskey-api-abc"))

    def test_scopes_are_validated_and_deduplicated(self):
        store = mcp.TokenStore(None)
        entry, _ = store.create("A", ["read", "read", "nonsense"])
        self.assertEqual(entry["scopes"], ["read"])

    def test_a_token_needs_at_least_one_real_scope(self):
        store = mcp.TokenStore(None)
        with self.assertRaises(PanelError):
            store.create("A", [])
        with self.assertRaises(PanelError):
            store.create("A", ["nonsense"])

    def test_a_token_needs_a_name(self):
        store = mcp.TokenStore(None)
        with self.assertRaises(PanelError):
            store.create("   ", ["read"])

    def test_revoke(self):
        store = mcp.TokenStore(None)
        entry, secret = store.create("A", ["read"])
        self.assertTrue(store.revoke(entry["id"]))
        self.assertFalse(store.revoke(entry["id"]))
        self.assertIsNone(store.verify(secret))

    def test_touch_counts_calls(self):
        store = mcp.TokenStore(None)
        entry, _ = store.create("A", ["read"])
        store.touch(entry["id"])
        store.touch(entry["id"])
        self.assertEqual(store.list()[0]["calls"], 2)
        self.assertTrue(store.list()[0]["lastUsed"])

    def test_tokens_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mcp.json"
            _, secret = mcp.TokenStore(path).create("A", ["read", "devices:write"])
            reopened = mcp.TokenStore(path)
            entry = reopened.verify(secret)
            self.assertIsNotNone(entry)
            self.assertEqual(entry["scopes"], ["read", "devices:write"])

    def test_a_broken_file_does_not_stop_the_panel(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mcp.json"
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(mcp.TokenStore(path).count(), 0)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.app = runtime()
        self.entry, self.secret = self.app.mcp.create("Claude", ["read"])

    def test_initialize_echoes_a_supported_protocol(self):
        reply = call(self.app, self.entry, "initialize",
                     {"protocolVersion": "2025-06-18", "capabilities": {}})
        result = reply["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(result["serverInfo"]["name"], "tailnet-panel")
        self.assertIn("tools", result["capabilities"])
        self.assertTrue(result["instructions"])

    def test_unknown_protocol_falls_back_to_ours(self):
        reply = call(self.app, self.entry, "initialize", {"protocolVersion": "1999-01-01"})
        self.assertEqual(reply["result"]["protocolVersion"], mcp.PROTOCOL_VERSION)

    def test_ping(self):
        self.assertEqual(call(self.app, self.entry, "ping")["result"], {})

    def test_notifications_get_no_answer(self):
        payload = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        self.assertIsNone(mcp.handle(self.app, self.entry, payload))

    def test_unknown_method_is_an_error(self):
        reply = call(self.app, self.entry, "resources/list")
        self.assertEqual(reply["error"]["code"], mcp.METHOD_NOT_FOUND)

    def test_batch_answers_every_request(self):
        payload = [
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        replies = mcp.handle(self.app, self.entry, payload)
        self.assertEqual(len(replies), 2)
        self.assertEqual(replies[0]["id"], 1)
        self.assertEqual(replies[1]["id"], 2)

    def test_empty_batch_is_rejected(self):
        with self.assertRaises(mcp.RpcError):
            mcp.handle(self.app, self.entry, [])


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.app = runtime()

    def test_a_read_token_sees_only_read_tools(self):
        entry, _ = self.app.mcp.create("reader", ["read"])
        tools = call(self.app, entry, "tools/list")["result"]["tools"]
        self.assertTrue(tools)
        self.assertTrue(all(t["scope"] if "scope" in t else True for t in tools))
        names = {tool["name"] for tool in tools}
        self.assertIn("list_devices", names)
        self.assertNotIn("delete_device", names)
        self.assertNotIn("set_acl", names)

    def test_a_write_token_also_sees_the_write_tools(self):
        entry, _ = self.app.mcp.create("operator", ["read", "devices:delete"])
        names = {tool["name"] for tool in call(self.app, entry, "tools/list")["result"]["tools"]}
        self.assertIn("delete_device", names)
        self.assertNotIn("set_acl", names)

    def test_calling_out_of_scope_is_a_tool_error_not_a_crash(self):
        entry, _ = self.app.mcp.create("reader", ["read"])
        result = call_tool(self.app, entry, "delete_device", {"id": "n123"})
        self.assertTrue(result["isError"])
        self.assertIn("devices:delete", result["content"][0]["text"])

    def test_read_tool_returns_json_text(self):
        entry, _ = self.app.mcp.create("reader", ["read"])
        result = call_tool(self.app, entry, "list_devices")
        self.assertFalse(result["isError"])
        payload = json.loads(result["content"][0]["text"])
        self.assertTrue(payload["devices"])

    def test_write_tool_reaches_the_backend(self):
        entry, _ = self.app.mcp.create("operator", ["read", "devices:write"])
        devices = call_tool(self.app, entry, "list_devices")
        device = json.loads(devices["content"][0]["text"])["devices"][0]
        result = call_tool(self.app, entry, "update_device",
                           {"id": device["id"], "action": "name", "name": "mcp-renamed"})
        self.assertFalse(result["isError"], result["content"][0]["text"])
        again = json.loads(call_tool(self.app, entry, "list_devices")["content"][0]["text"])
        names = {row["id"]: row["hostname"] for row in again["devices"]}
        self.assertEqual(names[device["id"]], "mcp-renamed")

    def test_unknown_tool(self):
        entry, _ = self.app.mcp.create("reader", ["read"])
        reply = call(self.app, entry, "tools/call", {"name": "nope", "arguments": {}})
        self.assertEqual(reply["error"]["code"], mcp.INVALID_PARAMS)

    def test_bad_arguments_are_reported_as_a_tool_error(self):
        entry, _ = self.app.mcp.create("reader", ["read"])
        result = call_tool(self.app, entry, "whois", {"ip": "not-an-ip"})
        self.assertTrue(result["isError"])
        self.assertIn("ip", result["content"][0]["text"])

    def test_readonly_blocks_writes(self):
        app = runtime(readonly=True)
        entry, _ = app.mcp.create("operator", ["read", "devices:delete"])
        result = call_tool(app, entry, "delete_device", {"id": "n123"})
        self.assertTrue(result["isError"])
        self.assertIn("只读", result["content"][0]["text"])

    def test_every_call_lands_in_the_audit_log(self):
        app = runtime()
        entry, _ = app.mcp.create("Claude", ["read"])
        call_tool(app, entry, "list_devices")
        call_tool(app, entry, "whois", {"ip": "not-an-ip"})
        entries = app.audit.read(10, kind="mcp")
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["result"], "error")
        self.assertEqual(entries[1]["action"], "mcp.list_devices")
        self.assertEqual(entries[1]["actor"], "Claude")
        self.assertEqual(entries[1]["ip"], "127.0.0.1")


class ViewTests(unittest.TestCase):
    def test_view_lists_scopes_tokens_and_tools(self):
        app = runtime()
        app.mcp.create("Claude", ["read"])
        view = mcp.view(app)
        self.assertTrue(view["enabled"])
        self.assertTrue(view["endpoint"].endswith("/mcp"))
        self.assertEqual([scope["id"] for scope in view["scopes"]], list(mcp.SCOPE_IDS))
        self.assertEqual(view["count"], 1)
        self.assertEqual(view["tokens"][0]["name"], "Claude")
        self.assertTrue(all("scope" in tool for tool in view["tools"]))
        self.assertNotIn("hash", json.dumps(view))

    def test_mcp_can_be_switched_off(self):
        app = runtime(settings={"mcp": False})
        self.assertFalse(mcp.view(app)["enabled"])


if __name__ == "__main__":
    unittest.main()
