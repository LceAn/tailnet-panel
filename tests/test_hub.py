"""Tests for the hub: bindings, profiles, tool routing and the /mcp/p endpoint.

The upstream is faked at ``hub.post_rpc``: what matters here is our own
behaviour — which token may open which profile, how a tool name resolves to an
account, what narrowing headers go out, and that a broken account does not take
the healthy ones down with it.
"""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tailnet_panel import hub
from tailnet_panel.demo import DemoControlPlane, DemoTailscale
from tailnet_panel.errors import PanelError
from tailnet_panel.server import Runtime, create_server

PANEL = {"X-Panel": "1"}

TOOLS = [
    {"name": "list_repos", "title": "Repos", "description": "list repositories",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "create_issue", "title": "New issue", "description": "open an issue",
     "inputSchema": {"type": "object", "properties": {"title": {"type": "string"}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": False}},
]


class FakeUpstream:
    """Stands in for every upstream at once; records what it was asked."""

    def __init__(self, tools=None):
        self.tools = tools if tools is not None else TOOLS
        self.calls = []
        self.fail_with = ""

    def __call__(self, url, headers, payload, timeout=hub.TIMEOUT):
        self.calls.append({"url": url, "headers": dict(headers), "payload": payload})
        if self.fail_with:
            raise hub.UpstreamError(self.fail_with)
        method = payload.get("method")
        if method == "tools/list":
            return {"tools": self.tools}
        if method == "tools/call":
            name = payload["params"]["name"]
            return {"content": [{"type": "text", "text": "called " + name}], "isError": False}
        return {}

    def last(self, method):
        for call in reversed(self.calls):
            if call["payload"].get("method") == method:
                return call
        return None


# --------------------------------------------------------------------- store
class StoreTests(unittest.TestCase):
    def test_a_new_binding_is_usable_and_its_secret_stays_private(self):
        store = hub.HubStore(None)
        entry = store.save_binding({"id": "work", "kind": "github",
                                    "label": "工作号", "credential": "ghp_work1234"})
        self.assertEqual(entry["id"], "work")
        self.assertEqual(entry["url"], hub.default_url("github"))
        self.assertTrue(entry["credentialSet"])
        self.assertEqual(entry["credentialTail"], "1234")
        self.assertNotIn("credential", entry)

    def test_editing_without_a_credential_keeps_the_old_one(self):
        store = hub.HubStore(None)
        store.save_binding({"id": "work", "kind": "github", "credential": "ghp_aaa1111"})
        store.save_binding({"id": "work", "kind": "github", "label": "改名"})
        self.assertEqual(store.binding("work")["credential"], "ghp_aaa1111")

    def test_an_explicit_empty_credential_clears_it(self):
        store = hub.HubStore(None)
        store.save_binding({"id": "work", "kind": "github", "credential": "ghp_aaa1111"})
        store.save_binding({"id": "work", "kind": "github", "credential": ""})
        self.assertEqual(store.binding("work")["credential"], "")

    def test_a_profile_needs_at_least_one_known_binding(self):
        store = hub.HubStore(None)
        with self.assertRaises(PanelError):
            store.save_profile({"id": "dev", "bindings": ["nope"]})

    def test_bad_ids_are_rejected_rather_than_rewritten(self):
        store = hub.HubStore(None)
        with self.assertRaises(PanelError):
            store.save_binding({"id": "Work Account", "kind": "github"})

    def test_deleting_a_binding_prunes_it_from_profiles(self):
        store = hub.HubStore(None)
        store.save_binding({"id": "work", "kind": "github"})
        store.save_binding({"id": "personal", "kind": "github"})
        store.save_profile({"id": "dev", "bindings": ["work", "personal"]})
        store.remove_binding("work")
        self.assertEqual(store.profile("dev")["bindings"], ["personal"])
        store.remove_binding("personal")
        self.assertIsNone(store.profile("dev"))

    def test_everything_survives_a_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hub.json"
            first = hub.HubStore(path)
            first.save_binding({"id": "work", "kind": "github", "credential": "ghp_persist1",
                                "readonly": True, "toolsets": ["repos"]})
            first.save_profile({"id": "dev", "label": "开发", "bindings": ["work"]})
            second = hub.HubStore(path)
            self.assertEqual(second.binding("work")["credential"], "ghp_persist1")
            self.assertTrue(second.binding("work")["readonly"])
            self.assertEqual(second.profile("dev")["label"], "开发")

    def test_a_corrupt_file_does_not_stop_the_panel(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hub.json"
            path.write_text("{not json", encoding="utf-8")
            store = hub.HubStore(path)
            self.assertEqual(store.bindings(), [])


# ------------------------------------------------------------------- headers
class HeaderTests(unittest.TestCase):
    def test_github_narrowing_headers(self):
        headers = hub.upstream_headers({
            "kind": "github", "credential": "ghp_x", "readonly": True,
            "toolsets": ["repos", "issues"], "excludeTools": ["delete_repo"],
        })
        self.assertEqual(headers["Authorization"], "Bearer ghp_x")
        self.assertEqual(headers["X-MCP-Readonly"], "true")
        self.assertEqual(headers["X-MCP-Toolsets"], "repos,issues")
        self.assertEqual(headers["X-MCP-Exclude-Tools"], "delete_repo")

    def test_readonly_is_not_sent_when_off(self):
        headers = hub.upstream_headers({"kind": "github", "credential": "ghp_x"})
        self.assertNotIn("X-MCP-Readonly", headers)

    def test_a_generic_upstream_gets_no_vendor_headers(self):
        headers = hub.upstream_headers({"kind": "generic", "credential": "t",
                                        "readonly": True, "toolsets": ["a"]})
        self.assertEqual(headers["Authorization"], "Bearer t")
        self.assertNotIn("X-MCP-Toolsets", headers)
        self.assertNotIn("X-MCP-Readonly", headers)

    def test_gitee_gets_the_token_and_no_github_headers(self):
        # Gitee's Remote MCP documents only the bearer token; sending X-MCP-*
        # there would be pretending a narrowing the upstream never agreed to.
        headers = hub.upstream_headers({"kind": "gitee", "credential": "gt_x",
                                        "readonly": True, "toolsets": ["projects"]})
        self.assertEqual(headers["Authorization"], "Bearer gt_x")
        self.assertNotIn("X-MCP-Readonly", headers)
        self.assertNotIn("X-MCP-Toolsets", headers)


# --------------------------------------------------------------------- kinds
class KindTests(unittest.TestCase):
    def test_gitee_is_offered_with_its_remote_endpoint(self):
        ids = [kind["id"] for kind in hub.KINDS]
        self.assertIn("gitee", ids)
        self.assertEqual(hub.default_url("gitee"), "https://api.gitee.com/mcp")

    def test_every_kind_can_explain_its_credential(self):
        for kind in hub.KINDS:
            self.assertTrue(kind["credentialHint"], kind["id"])


# ------------------------------------------------------------------- catalog
class CatalogTests(unittest.TestCase):
    def setUp(self):
        hub.invalidate()
        self.store = hub.HubStore(None)
        self.store.save_binding({"id": "work", "kind": "github", "credential": "ghp_work"})
        self.store.save_binding({"id": "personal", "kind": "github", "credential": "ghp_home"})
        self.fake = FakeUpstream()
        patcher = mock.patch.object(hub, "post_rpc", self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_one_binding_keeps_the_original_tool_names(self):
        profile = self.store.save_profile({"id": "dev", "bindings": ["work"]})
        tools, errors = hub.catalog(self.store, profile)
        self.assertEqual(errors, [])
        self.assertEqual([tool["name"] for tool in tools], ["list_repos", "create_issue"])

    def test_two_bindings_are_prefixed_so_names_do_not_collide(self):
        profile = self.store.save_profile({"id": "dev", "bindings": ["work", "personal"]})
        tools, errors = hub.catalog(self.store, profile)
        self.assertEqual(errors, [])
        self.assertEqual([tool["name"] for tool in tools],
                         ["work__list_repos", "work__create_issue",
                          "personal__list_repos", "personal__create_issue"])

    def test_a_broken_account_does_not_hide_the_healthy_one(self):
        self.fake.fail_with = "HTTP 401（凭据无效）"
        profile = self.store.save_profile({"id": "dev", "bindings": ["work"]})
        tools, errors = hub.catalog(self.store, profile)
        self.assertEqual(tools, [])
        self.assertEqual(errors[0][0], "work")

    def test_resolve_accepts_prefix_account_or_the_sole_binding(self):
        profile = self.store.save_profile({"id": "dev", "bindings": ["work", "personal"]})
        tools, _ = hub.catalog(self.store, profile)
        self.assertEqual(hub.resolve(tools, "work__list_repos", {})["binding"], "work")
        self.assertEqual(hub.resolve(tools, "list_repos", {"account": "personal"})["binding"],
                         "personal")
        self.assertIsNone(hub.resolve(tools, "list_repos", {}))
        self.assertIsNone(hub.resolve(tools, "nope__list_repos", {}))

    def test_tools_are_cached_so_a_client_reconnect_is_cheap(self):
        profile = self.store.save_profile({"id": "dev", "bindings": ["work"]})
        hub.catalog(self.store, profile)
        hub.catalog(self.store, profile)
        listings = [call for call in self.fake.calls
                    if call["payload"].get("method") == "tools/list"]
        self.assertEqual(len(listings), 1)


# ---------------------------------------------------------------------- http
class HttpCase(unittest.TestCase):
    def setUp(self):
        hub.invalidate()
        self.runtime = Runtime(DemoTailscale(), DemoControlPlane(),
                               host="127.0.0.1", demo=True)
        self.server = create_server(self.runtime, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.fake = FakeUpstream()
        patcher = mock.patch.object(hub, "post_rpc", self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)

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
            return response.status, raw
        finally:
            conn.close()

    def json(self, method, path, **kwargs):
        status, raw = self.call(method, path, **kwargs)
        return status, (json.loads(raw) if raw else {})

    def rpc(self, token, payload, profile="dev"):
        headers = {"Authorization": "Bearer " + token} if token else {}
        return self.json("POST", "/mcp/p/" + profile, body=payload, headers=headers)

    def make_binding(self, ident, credential, **extra):
        body = {"id": ident, "kind": "github", "label": ident, "credential": credential}
        body.update(extra)
        status, _ = self.json("POST", "/api/hub/binding", body=body, headers=PANEL)
        self.assertEqual(status, 200)

    def make_profile(self, ident="dev", bindings=("work",), **extra):
        body = {"id": ident, "label": ident, "bindings": list(bindings)}
        body.update(extra)
        status, payload = self.json("POST", "/api/hub/profile", body=body, headers=PANEL)
        self.assertEqual(status, 200, payload)

    def make_token(self, profile="dev", name="笔记本"):
        status, payload = self.json("POST", "/api/mcp/token",
                                    body={"name": name, "profile": profile}, headers=PANEL)
        self.assertEqual(status, 200, payload)
        return payload["token"]


class ProfileEndpointTests(HttpCase):
    def setUp(self):
        super().setUp()
        self.make_binding("work", "ghp_work")
        self.make_profile()

    def test_the_credential_is_used_for_the_upstream(self):
        token = self.make_token()
        status, body = self.rpc(token, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(status, 200, body)
        # approval_status is answered by the hub itself, not by the account, so
        # it is listed after the upstream's own tools.
        self.assertEqual([tool["name"] for tool in body["result"]["tools"]],
                         ["list_repos", "create_issue", "approval_status"])
        listing = self.fake.last("tools/list")
        self.assertEqual(listing["headers"]["Authorization"], "Bearer ghp_work")

    def test_a_call_forwards_the_upstream_name_and_drops_account(self):
        token = self.make_token()
        status, body = self.rpc(token, {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "create_issue", "arguments": {"title": "hi", "account": "work"}},
        })
        self.assertEqual(status, 200, body)
        sent = self.fake.last("tools/call")["payload"]["params"]
        self.assertEqual(sent["name"], "create_issue")
        self.assertEqual(sent["arguments"], {"title": "hi"})

    def test_a_panel_token_cannot_open_a_profile(self):
        status, payload = self.json("POST", "/api/mcp/token",
                                    body={"name": "panel", "scopes": ["read"]}, headers=PANEL)
        self.assertEqual(status, 200)
        status, body = self.rpc(payload["token"],
                                {"jsonrpc": "2.0", "id": 3, "method": "ping"})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], -32003)
        self.assertIn("/mcp", body["error"]["message"])

    def test_a_token_bound_elsewhere_is_refused_with_the_right_hint(self):
        self.make_binding("personal", "ghp_home")
        self.make_profile("home", ["personal"])
        token = self.make_token("home")
        status, body = self.rpc(token, {"jsonrpc": "2.0", "id": 4, "method": "ping"})
        self.assertEqual(status, 403)
        self.assertIn("home", body["error"]["message"])

    def test_a_hub_token_cannot_fall_back_to_the_panel_tools(self):
        token = self.make_token()
        status, body = self.json("POST", "/mcp", body={"jsonrpc": "2.0", "id": 5,
                                                       "method": "tools/list"},
                                 headers={"Authorization": "Bearer " + token})
        self.assertEqual(status, 403)
        self.assertIn("/mcp/p/dev", body["error"]["message"])

    def test_an_unknown_profile_is_a_404(self):
        status, _ = self.rpc(self.make_token(), {"jsonrpc": "2.0", "id": 6, "method": "ping"},
                             profile="nope")
        self.assertEqual(status, 404)

    def test_get_is_refused_on_the_profile_endpoint(self):
        status, _ = self.call("GET", "/mcp/p/dev")
        self.assertEqual(status, 405)

    def test_two_accounts_get_prefixed_tool_names(self):
        self.make_binding("personal", "ghp_home")
        self.make_profile("both", ["work", "personal"])
        token = self.make_token("both")
        status, body = self.rpc(token, {"jsonrpc": "2.0", "id": 7, "method": "tools/list"},
                                profile="both")
        self.assertEqual(status, 200, body)
        names = [tool["name"] for tool in body["result"]["tools"]]
        self.assertIn("work__list_repos", names)
        self.assertIn("personal__list_repos", names)

    def test_account_argument_picks_the_binding(self):
        self.make_binding("personal", "ghp_home")
        self.make_profile("both", ["work", "personal"])
        token = self.make_token("both")
        self.rpc(token, {"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                         "params": {"name": "list_repos", "arguments": {"account": "personal"}}},
                 profile="both")
        self.assertEqual(self.fake.last("tools/call")["headers"]["Authorization"],
                         "Bearer ghp_home")

    def test_a_readonly_profile_refuses_a_tool_that_writes(self):
        self.make_profile("ro", ["work"], readonly=True)
        token = self.make_token("ro")
        status, body = self.rpc(token, {
            "jsonrpc": "2.0", "id": 9, "method": "tools/call",
            "params": {"name": "create_issue", "arguments": {"title": "x"}}}, profile="ro")
        self.assertEqual(status, 200)
        self.assertTrue(body["result"]["isError"])
        self.assertIsNone(self.fake.last("tools/call"))

    def test_a_readonly_profile_still_reads(self):
        self.make_profile("ro", ["work"], readonly=True)
        token = self.make_token("ro")
        status, body = self.rpc(token, {
            "jsonrpc": "2.0", "id": 10, "method": "tools/call",
            "params": {"name": "list_repos", "arguments": {}}}, profile="ro")
        self.assertFalse(body["result"]["isError"])

    def test_a_corrupt_upstream_is_reported_not_crashed(self):
        self.fake.fail_with = "HTTP 401（凭据无效或没有权限）"
        hub.invalidate()
        token = self.make_token()
        status, body = self.rpc(token, {"jsonrpc": "2.0", "id": 11, "method": "tools/list"})
        self.assertEqual(status, 200)
        self.assertEqual(body["error"]["code"], -32002)
        self.assertIn("401", body["error"]["message"])

    def test_every_call_lands_in_the_audit_log(self):
        token = self.make_token()
        self.rpc(token, {"jsonrpc": "2.0", "id": 12, "method": "tools/call",
                         "params": {"name": "list_repos", "arguments": {}}})
        entries = self.runtime.audit.read(20, kind="mcp")
        actions = [entry["action"] for entry in entries]
        self.assertIn("hub.dev.list_repos", actions)
        record = next(e for e in entries if e["action"] == "hub.dev.list_repos")
        self.assertEqual(record["actor"], "笔记本")
        self.assertEqual(record["target"], "work")


class HubApiTests(HttpCase):
    def test_the_view_never_returns_a_credential(self):
        self.make_binding("work", "ghp_secret_value")
        status, body = self.json("GET", "/api/hub")
        self.assertEqual(status, 200)
        self.assertNotIn("ghp_secret_value", json.dumps(body))
        self.assertTrue(body["bindings"][0]["credentialSet"])

    def test_testing_a_binding_reports_how_many_tools_it_has(self):
        self.make_binding("work", "ghp_work")
        status, body = self.json("POST", "/api/hub/test?id=work", headers=PANEL)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["count"], 2)

    def test_a_failing_test_is_a_502_with_the_reason(self):
        self.make_binding("work", "ghp_bad")
        self.fake.fail_with = "HTTP 401（凭据无效或没有权限）"
        status, body = self.json("POST", "/api/hub/test?id=work", headers=PANEL)
        self.assertEqual(status, 502)
        self.assertIn("401", body["error"])

    def test_deleting_a_binding_says_which_profiles_went_with_it(self):
        self.make_binding("work", "ghp_work")
        self.make_profile("dev", ["work"])
        status, body = self.json("DELETE", "/api/hub/binding?id=work", headers=PANEL)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["profilesRemoved"], ["dev"])

    def test_writes_need_the_panel_header(self):
        status, _ = self.json("POST", "/api/hub/binding",
                              body={"id": "work", "kind": "github"})
        self.assertEqual(status, 403)

    def test_a_token_cannot_be_bound_to_a_profile_that_does_not_exist(self):
        status, _ = self.json("POST", "/api/mcp/token",
                              body={"name": "x", "profile": "ghost"}, headers=PANEL)
        self.assertEqual(status, 400)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
