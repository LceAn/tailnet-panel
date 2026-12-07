"""Tests for the audit layer: rules, the model, the queue, and both endpoints.

The interesting cases are the ones where an agent is *allowed* to do something
destructive: permissions pass, the upstream would happily delete, and the only
thing standing in the way is this module. So most of these assert on what did
**not** reach the upstream.
"""

from __future__ import annotations

import http.client
import json
import re
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tailnet_panel import guard, hub, mcp
from tailnet_panel.audit import AuditLog
from tailnet_panel.demo import DemoControlPlane, DemoTailscale
from tailnet_panel.errors import PanelError
from tailnet_panel.server import Runtime, create_server

PANEL = {"X-Panel": "1"}
AP_RE = re.compile(r"ap_[0-9a-f]{12}")


# --------------------------------------------------------------------- helpers
class FakeRuntime:
    """Just enough of Runtime for ``guarded``: a guard store and a log."""

    def __init__(self, store=None, *, readonly=False):
        self.guard = store or guard.GuardStore(None)
        self.audit = AuditLog(None)
        self.readonly = readonly


def call_guarded(rt, name, *, args=None, annotations=None, run=None):
    return guard.guarded(
        rt, name=name, exposed=name, args=args or {}, annotations=annotations or {},
        profile={"id": "dev", "label": "开发"},
        binding={"id": "work", "label": "工作号"},
        entry={"name": "笔记本", "id": "mt_1"}, ip="127.0.0.1",
        description="测试工具", run=run or (lambda: {"content": [{"type": "text",
                                                               "text": "ran"}],
                                                    "isError": False}))


def settle(store, ident, limit=3.0):
    end = time.time() + limit
    record = store.get(ident, include_result=True)
    while time.time() < end:
        record = store.get(ident, include_result=True)
        if record and record["status"] in ("done", "error", "denied", "expired"):
            return record
        time.sleep(0.01)
    return record


class FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")
        self.status = 200
        self.headers = {"Content-Type": "application/json"}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def model_answer(action, risk="medium", reason="看起来可以"):
    return FakeResponse({"choices": [{"message": {"content": json.dumps(
        {"action": action, "risk": risk, "reason": reason}, ensure_ascii=False)}}]})


MODEL = {"enabled": True, "endpoint": "https://api.example.com/v1",
         "model": "audit-mini", "key": "sk-test", "scope": "writes",
         "canAllow": False, "timeout": 4, "onError": "rules"}


# ----------------------------------------------------------------------- rules
class ClassifyTests(unittest.TestCase):
    def level(self, name, args=None, annotations=None):
        return guard.classify(name, args or {}, annotations or {})

    def test_reads_pass(self):
        self.assertEqual(self.level("list_repos")["level"], "allow")
        self.assertEqual(self.level("get_device", {"id": "n1"})["level"], "allow")

    def test_a_write_is_a_notice_not_a_block(self):
        verdict = self.level("create_issue", {"title": "hi"})
        self.assertEqual(verdict["level"], "notice")
        self.assertIn("修改", verdict["why"])

    def test_deleting_one_object_needs_a_human(self):
        verdict = self.level("delete_repo", {"repo": "acme/site"})
        self.assertEqual(verdict["level"], "review")
        self.assertEqual(verdict["rule"], "data.destroy")

    def test_an_account_prefix_does_not_hide_the_verb(self):
        self.assertEqual(self.level("gh-work__delete_repo")["level"], "review")

    def test_org_deletion_is_refused_outright(self):
        verdict = self.level("delete_organization", {"org": "acme"})
        self.assertEqual(verdict["level"], "deny")
        self.assertEqual(verdict["rule"], "org.delete")

    def test_credential_dumps_are_refused_outright(self):
        for name in ("list_secrets", "export_credentials", "get_private_key"):
            with self.subTest(name=name):
                self.assertEqual(self.level(name)["level"], "deny")

    def test_force_escalates_a_plain_write(self):
        verdict = self.level("update_repo", {"repo": "a/b", "force": True})
        self.assertEqual(verdict["level"], "review")
        self.assertTrue(any("force" in reason for reason in verdict["reasons"]))

    def test_a_wildcard_target_escalates(self):
        verdict = self.level("update_tags", {"repo": "*", "tags": ["x"]})
        self.assertEqual(verdict["level"], "review")

    def test_a_twenty_item_batch_escalates(self):
        verdict = self.level("update_labels", {"ids": list(range(25))})
        self.assertEqual(verdict["level"], "review")

    def test_a_huge_read_is_only_a_notice(self):
        verdict = self.level("list_commits", {"per_page": 5000})
        self.assertEqual(verdict["level"], "notice")
        self.assertTrue(verdict["reasons"])

    def test_destructive_annotation_raises_to_review(self):
        verdict = self.level("sync_widgets", annotations={"destructiveHint": True})
        self.assertEqual(verdict["level"], "review")

    def test_write_annotation_raises_to_notice(self):
        verdict = self.level("sync_widgets", annotations={"readOnlyHint": False})
        self.assertEqual(verdict["level"], "notice")

    def test_custom_allow_clears_a_review(self):
        config = guard.sanitize({"allow": "delete_draft*"})
        self.assertEqual(guard.classify("delete_draft", {}, {}, config)["level"], "allow")

    def test_custom_allow_cannot_clear_a_deny(self):
        config = guard.sanitize({"allow": "*"})
        self.assertEqual(guard.classify("delete_organization", {}, {}, config)["level"],
                         "deny")

    def test_custom_deny_and_review(self):
        deny = guard.sanitize({"deny": ["*.prod.*"]})
        self.assertEqual(guard.classify("deploy.prod.app", {}, {}, deny)["level"], "deny")
        review = guard.sanitize({"review": ["deploy_*"]})
        self.assertEqual(guard.classify("deploy_app", {}, {}, review)["level"], "review")

    def test_acl_rewrite_needs_a_human(self):
        self.assertEqual(self.level("set_acl", {"acl": "{}"})["level"], "review")


class PreviewTests(unittest.TestCase):
    def test_secrets_are_masked_before_they_reach_a_model_or_a_page(self):
        text = guard.preview({"token": "ghp_abc", "body": {"password": "hunter2"},
                              "acl": "x" * 400})
        self.assertNotIn("ghp_abc", text)
        self.assertNotIn("hunter2", text)
        self.assertIn("…", text)

    def test_long_values_are_clipped(self):
        text = guard.preview({"query": "a" * 5000})
        self.assertLess(len(text), 1000)


# ----------------------------------------------------------------------- store
class StoreTests(unittest.TestCase):
    def test_defaults_are_enforcing_and_offline(self):
        store = guard.GuardStore(None)
        self.assertTrue(store.enabled)
        self.assertEqual(store.mode, "enforce")
        self.assertEqual(store.wait_seconds, 0)
        self.assertFalse(store.public_settings()["model"]["enabled"])

    def test_patterns_accept_a_string_and_are_deduplicated(self):
        config = guard.sanitize({"deny": "*delete*\n*delete*\n drop_*\n"})
        self.assertEqual(config["deny"], ["*delete*", "drop_*"])

    def test_bad_mode_falls_back(self):
        self.assertEqual(guard.sanitize({"mode": "nonsense"})["mode"], "enforce")

    def test_saving_keeps_the_model_key_when_the_form_omits_it(self):
        store = guard.GuardStore(None)
        store.save({"model": {"enabled": True, "model": "m", "endpoint": "https://x/v1",
                              "key": "sk-secret"}})
        store.save({"model": {"canAllow": True}})
        self.assertEqual(store.settings()["model"]["key"], "sk-secret")
        self.assertNotIn("sk-secret", json.dumps(store.public_settings()))

    def test_enabling_a_model_without_a_name_is_refused(self):
        store = guard.GuardStore(None)
        with self.assertRaises(PanelError):
            store.save({"model": {"enabled": True}})

    def test_config_round_trips_to_disk(self):
        with self.subTest("tmp"):
            import tempfile
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "guard.json"
                store = guard.GuardStore(path)
                store.save({"waitSeconds": 30, "review": ["deploy_*"]})
                again = guard.GuardStore(path)
                self.assertEqual(again.wait_seconds, 30)
                self.assertEqual(again.settings()["review"], ["deploy_*"])


class ApprovalTests(unittest.TestCase):
    def make(self, *, run=None, args=None):
        store = guard.GuardStore(None)
        verdict = guard.classify("delete_repo", args or {})
        approval = store.request(
            name="delete_repo", exposed="delete_repo", args=args or {"repo": "a/b"},
            verdict=verdict, profile_id="dev", profile_label="开发",
            binding_id="work", binding_label="工作号", actor="笔记本",
            token_id="mt_1", ip="127.0.0.1",
            run=run or (lambda: {"content": [{"type": "text", "text": "deleted"}],
                                 "isError": False}))
        return store, approval

    def test_a_request_starts_pending_and_hides_the_runner(self):
        store, approval = self.make()
        self.assertEqual(approval["status"], "pending")
        self.assertNotIn("exec", approval)
        self.assertEqual(store.pending()[0]["id"], approval["id"])

    def test_approving_runs_the_call_and_keeps_the_result(self):
        store, approval = self.make()
        store.decide(approval["id"], True, by="我")
        record = settle(store, approval["id"])
        self.assertEqual(record["status"], "done")
        self.assertEqual(record["decidedBy"], "我")
        result = guard.approval_result(store, {"id": approval["id"]})
        self.assertFalse(result["isError"])
        self.assertEqual(result["content"][0]["text"], "deleted")

    def test_denying_never_runs_anything(self):
        ran = []
        store, approval = self.make(run=lambda: ran.append(1))
        store.decide(approval["id"], False)
        self.assertEqual(store.get(approval["id"])["status"], "denied")
        self.assertEqual(ran, [])
        result = guard.approval_result(store, {"id": approval["id"]})
        self.assertTrue(result["isError"])

    def test_a_decision_is_idempotent(self):
        store, approval = self.make()
        store.decide(approval["id"], True)
        settle(store, approval["id"])
        again = store.decide(approval["id"], False)
        self.assertEqual(again["status"], "done")

    def test_waiting_releases_when_someone_decides(self):
        store, approval = self.make()
        threading.Timer(0.05, lambda: store.decide(approval["id"], True)).start()
        store.wait(approval["id"], 2)
        self.assertEqual(store.get(approval["id"])["status"], "done")

    def test_an_unanswered_request_expires(self):
        clock = {"now": 1000.0}
        store = guard.GuardStore(None, now=lambda: clock["now"])
        verdict = guard.classify("delete_repo", {})
        approval = store.request(name="delete_repo", exposed="delete_repo", args={},
                                 verdict=verdict, profile_id="dev", profile_label="",
                                 binding_id="", binding_label="", actor="t",
                                 token_id="", ip="", run=lambda: None)
        clock["now"] += guard.APPROVAL_TTL + 1
        self.assertEqual(store.pending(), [])
        self.assertEqual(store.get(approval["id"])["status"], "expired")

    def test_the_listing_before_any_decision_is_readable(self):
        store, _ = self.make()
        result = guard.approval_result(store, {})
        self.assertIn("在等人工审批", result["content"][0]["text"])

    def test_an_unknown_id_is_an_error(self):
        store = guard.GuardStore(None)
        self.assertTrue(guard.approval_result(store, {"id": "ap_000000000000"})["isError"])


# ----------------------------------------------------------------------- model
class ModelTests(unittest.TestCase):
    def store(self):
        store = guard.GuardStore(None)
        store.save({"model": MODEL})
        return store

    def test_the_model_can_raise_a_write_to_review(self):
        store = self.store()
        with mock.patch("urllib.request.urlopen", return_value=model_answer("review")):
            verdict = store.verdict("create_issue", {"title": "x"}, {})
        self.assertEqual(verdict["level"], "review")
        self.assertTrue(verdict["model"]["ok"])
        self.assertTrue(verdict["rule"].endswith("+model"))

    def test_the_model_can_refuse(self):
        store = self.store()
        with mock.patch("urllib.request.urlopen", return_value=model_answer("deny")):
            verdict = store.verdict("create_issue", {"title": "x"}, {})
        self.assertEqual(verdict["level"], "deny")
        self.assertEqual(verdict["rule"], "model")

    def test_the_model_cannot_quietly_allow_by_default(self):
        store = self.store()
        with mock.patch("urllib.request.urlopen", return_value=model_answer("allow")):
            verdict = store.verdict("delete_repo", {"repo": "a/b"}, {})
        self.assertEqual(verdict["level"], "review")

    def test_can_allow_lowers_review_but_never_to_allow(self):
        store = guard.GuardStore(None)
        store.save({"model": dict(MODEL, canAllow=True)})
        with mock.patch("urllib.request.urlopen", return_value=model_answer("allow")):
            verdict = store.verdict("delete_repo", {"repo": "a/b"}, {})
        self.assertEqual(verdict["level"], "notice")

    def test_reads_are_not_sent_to_the_model_by_default(self):
        store = self.store()
        with mock.patch("urllib.request.urlopen") as call:
            verdict = store.verdict("list_repos", {}, {})
        call.assert_not_called()
        self.assertEqual(verdict["level"], "allow")

    def test_a_broken_model_keeps_the_rule_verdict(self):
        store = self.store()
        with mock.patch("urllib.request.urlopen", side_effect=OSError("boom")):
            verdict = store.verdict("create_issue", {"title": "x"}, {})
        self.assertEqual(verdict["level"], "notice")
        self.assertFalse(verdict["model"]["ok"])
        self.assertEqual(store.stats()["modelError"], 1)

    def test_on_error_review_is_the_paranoid_setting(self):
        store = guard.GuardStore(None)
        store.save({"model": dict(MODEL, onError="review")})
        with mock.patch("urllib.request.urlopen", side_effect=OSError("boom")):
            verdict = store.verdict("create_issue", {"title": "x"}, {})
        self.assertEqual(verdict["level"], "review")

    def test_the_model_never_sees_the_api_key_or_a_secret_argument(self):
        store = self.store()
        seen = {}

        def capture(request, timeout=0):
            seen["body"] = json.loads(request.data.decode("utf-8"))
            return model_answer("review")

        with mock.patch("urllib.request.urlopen", side_effect=capture):
            store.verdict("create_issue", {"title": "x", "token": "ghp_leak"}, {})
        text = json.dumps(seen["body"])
        self.assertNotIn("ghp_leak", text)
        self.assertNotIn("sk-test", text)

    def test_garbage_output_is_a_model_error_not_a_crash(self):
        store = self.store()
        bad = FakeResponse({"choices": [{"message": {"content": "sure, looks fine"}}]})
        with mock.patch("urllib.request.urlopen", return_value=bad):
            verdict = store.verdict("create_issue", {"title": "x"}, {})
        self.assertEqual(verdict["level"], "notice")
        self.assertFalse(verdict["model"]["ok"])

    def test_an_invalid_action_is_rejected(self):
        store = self.store()
        bad = FakeResponse({"choices": [{"message": {
            "content": json.dumps({"action": "yes", "risk": "low", "reason": "ok"})}}]})
        with mock.patch("urllib.request.urlopen", return_value=bad):
            verdict = store.verdict("create_issue", {"title": "x"}, {})
        self.assertFalse(verdict["model"]["ok"])


# ---------------------------------------------------------------------- gating
class GateTests(unittest.TestCase):
    def test_shadow_mode_records_and_runs(self):
        store = guard.GuardStore(None)
        store.save({"mode": "shadow"})
        rt = FakeRuntime(store)
        result = call_guarded(rt, "delete_repo", args={"repo": "a/b"})
        self.assertFalse(result["isError"])
        self.assertEqual(store.pending(), [])
        actions = [entry["action"] for entry in rt.audit.read(10)]
        self.assertIn("guard.shadow", actions)
        self.assertEqual(store.stats()["shadow"], 1)

    def test_a_deny_never_reaches_the_runner(self):
        rt = FakeRuntime()
        result = call_guarded(rt, "delete_organization", run=lambda: self.fail("ran"))
        self.assertTrue(result["isError"])
        self.assertIn("审计拒绝", result["content"][0]["text"])
        self.assertIn("org.delete", result["content"][0]["text"])

    def test_review_parks_the_call_and_says_how_to_continue(self):
        store = guard.GuardStore(None)
        rt = FakeRuntime(store)
        result = call_guarded(rt, "delete_repo", args={"repo": "a/b"})
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        match = AP_RE.search(text)
        self.assertIsNotNone(match, text)
        self.assertIn("approval_status", text)
        self.assertEqual(store.get(match.group(0))["status"], "pending")

    def test_approving_later_lets_the_same_call_finish(self):
        store = guard.GuardStore(None)
        rt = FakeRuntime(store)
        call_guarded(rt, "delete_repo", args={"repo": "a/b"})
        ident = store.pending()[0]["id"]
        store.decide(ident, True)
        settle(store, ident)
        again = guard.approval_result(store, {"id": ident})
        self.assertFalse(again["isError"])
        self.assertEqual(again["content"][0]["text"], "ran")

    def test_wait_seconds_can_complete_the_call_inline(self):
        store = guard.GuardStore(None)
        store.save({"waitSeconds": 2})
        rt = FakeRuntime(store)

        def decide_soon():
            end = time.time() + 2
            while time.time() < end:
                waiting = store.pending()
                if waiting:
                    store.decide(waiting[0]["id"], True)
                    return
                time.sleep(0.01)

        threading.Thread(target=decide_soon, daemon=True).start()
        result = call_guarded(rt, "delete_repo", args={"repo": "a/b"})
        self.assertFalse(result["isError"])
        self.assertEqual(result["content"][0]["text"], "ran")

    def test_a_notice_is_attached_to_the_result(self):
        rt = FakeRuntime()
        result = call_guarded(rt, "create_issue", args={"title": "x"})
        self.assertFalse(result["isError"])
        self.assertTrue(result["content"][0]["text"].startswith("审计提示："))

    def test_a_disabled_guard_is_a_pass_through(self):
        store = guard.GuardStore(None)
        store.save({"enabled": False})
        rt = FakeRuntime(store)
        result = call_guarded(rt, "delete_organization")
        self.assertFalse(result["isError"])
        self.assertEqual(store.pending(), [])


# ------------------------------------------------------------------- http tests
TOOLS = [
    {"name": "list_repos", "title": "Repos", "description": "list repositories",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "delete_repo", "title": "Delete repo", "description": "delete a repository",
     "inputSchema": {"type": "object", "properties": {"repo": {"type": "string"}}},
     "annotations": {"readOnlyHint": False, "destructiveHint": True}},
]


class FakeUpstream:
    def __init__(self):
        self.calls = []

    def __call__(self, url, headers, payload, timeout=hub.TIMEOUT):
        self.calls.append(payload)
        if payload.get("method") == "tools/list":
            return {"tools": TOOLS}
        if payload.get("method") == "tools/call":
            return {"content": [{"type": "text",
                                 "text": "deleted " + str(payload["params"]["arguments"])}],
                    "isError": False}
        return {}

    def count(self, method):
        return sum(1 for call in self.calls if call.get("method") == method)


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
            return response.status, response.read()
        finally:
            conn.close()

    def json(self, method, path, **kwargs):
        status, raw = self.call(method, path, **kwargs)
        return status, (json.loads(raw) if raw else {})

    def make_profile(self):
        status, _ = self.json("POST", "/api/hub/binding",
                              body={"id": "work", "kind": "github", "label": "工作号",
                                    "credential": "ghp_work"}, headers=PANEL)
        self.assertEqual(status, 200)
        status, body = self.json("POST", "/api/hub/profile",
                                 body={"id": "dev", "label": "开发",
                                       "bindings": ["work"]}, headers=PANEL)
        self.assertEqual(status, 200, body)
        status, body = self.json("POST", "/api/mcp/token",
                                 body={"name": "笔记本", "profile": "dev"}, headers=PANEL)
        self.assertEqual(status, 200, body)
        return body["token"]

    def call_tool(self, token, name, args=None, message_id=1):
        return self.json("POST", "/mcp/p/dev", headers={"Authorization": "Bearer " + token},
                         body={"jsonrpc": "2.0", "id": message_id, "method": "tools/call",
                               "params": {"name": name, "arguments": args or {}}})


class HttpTests(HttpCase):
    def setUp(self):
        super().setUp()
        self.token = self.make_profile()

    def test_the_view_lists_the_rules_and_hides_the_key(self):
        self.runtime.guard.save({"model": {"enabled": True, "model": "m",
                                           "endpoint": "https://x/v1",
                                           "key": "sk-hidden"}})
        status, body = self.json("GET", "/api/guard")
        self.assertEqual(status, 200)
        self.assertNotIn("sk-hidden", json.dumps(body))
        self.assertTrue(body["model"]["keySet"])
        ids = {rule["id"] for rule in body["rules"]}
        self.assertIn("data.destroy", ids)
        self.assertIn("org.delete", ids)

    def test_a_destructive_call_is_parked_and_then_completed(self):
        status, body = self.call_tool(self.token, "delete_repo", {"repo": "a/b"})
        self.assertEqual(status, 200)
        self.assertTrue(body["result"]["isError"])
        text = body["result"]["content"][0]["text"]
        ident = AP_RE.search(text).group(0)
        self.assertEqual(self.fake.count("tools/call"), 0, "upstream must not be called")

        status, view = self.json("GET", "/api/guard")
        self.assertEqual([item["id"] for item in view["pending"]], [ident])
        self.assertEqual(view["pending"][0]["bindingLabel"], "工作号")
        self.assertEqual(view["pending"][0]["token"], "笔记本")

        status, body = self.json("POST", "/api/guard/approve", body={"id": ident},
                                 headers=PANEL)
        self.assertEqual(status, 200, body)
        settle(self.runtime.guard, ident)
        self.assertEqual(self.fake.count("tools/call"), 1)

        status, body = self.call_tool(self.token, "approval_status", {"id": ident}, 2)
        self.assertFalse(body["result"]["isError"])
        self.assertIn("deleted", body["result"]["content"][0]["text"])

    def test_a_human_can_refuse(self):
        _, body = self.call_tool(self.token, "delete_repo", {"repo": "a/b"})
        ident = AP_RE.search(body["result"]["content"][0]["text"]).group(0)
        status, _ = self.json("POST", "/api/guard/deny", body={"id": ident}, headers=PANEL)
        self.assertEqual(status, 200)
        _, body = self.call_tool(self.token, "approval_status", {"id": ident}, 3)
        self.assertTrue(body["result"]["isError"])
        self.assertIn("拒绝", body["result"]["content"][0]["text"])
        self.assertEqual(self.fake.count("tools/call"), 0)

    def test_approving_something_unknown_is_a_404(self):
        status, _ = self.json("POST", "/api/guard/approve",
                              body={"id": "ap_000000000000"}, headers=PANEL)
        self.assertEqual(status, 404)

    def test_saving_settings_needs_the_panel_header(self):
        status, _ = self.json("POST", "/api/guard", body={"enabled": False})
        self.assertEqual(status, 403)

    def test_shadow_mode_lets_the_call_through_and_keeps_a_record(self):
        status, body = self.json("POST", "/api/guard", body={"mode": "shadow"}, headers=PANEL)
        self.assertEqual(status, 200, body)
        _, body = self.call_tool(self.token, "delete_repo", {"repo": "a/b"})
        self.assertFalse(body["result"]["isError"])
        self.assertEqual(self.fake.count("tools/call"), 1)
        entries = self.runtime.audit.read(20, kind="guard")
        self.assertEqual(entries[0]["action"], "guard.shadow")

    def test_the_mcp_endpoint_also_advertises_the_approval_tool(self):
        status, body = self.json("POST", "/mcp/p/dev",
                                 headers={"Authorization": "Bearer " + self.token},
                                 body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(status, 200)
        names = [tool["name"] for tool in body["result"]["tools"]]
        self.assertIn("approval_status", names)

    def test_testing_the_model_reports_a_bad_configuration(self):
        status, body = self.json("POST", "/api/guard/test", body={}, headers=PANEL)
        self.assertEqual(status, 400)
        self.assertIn("模型", body["error"])

    def test_testing_the_model_calls_it(self):
        self.runtime.guard.save({"model": {"enabled": True, "model": "m",
                                           "endpoint": "https://x/v1",
                                           "key": "sk-test"}})
        with mock.patch("urllib.request.urlopen", return_value=model_answer("review")):
            status, body = self.json("POST", "/api/guard/test", body={}, headers=PANEL)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertEqual(body["action"], "review")


class PanelMcpTests(unittest.TestCase):
    """The panel's own tools go through the same gate — deleting a device is
    exactly the kind of call an agent should not be able to make alone."""

    def setUp(self):
        self.runtime = Runtime(DemoTailscale(), DemoControlPlane(),
                               host="127.0.0.1", demo=True)

    def test_delete_device_waits_for_a_human(self):
        entry, _ = self.runtime.mcp.create("operator", ["read", "devices:delete"])
        listing = mcp.handle(self.runtime, entry, {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "list_devices", "arguments": {}}}, "")
        devices = json.loads(listing["result"]["content"][0]["text"])["devices"]
        device_id = devices[0]["id"]

        reply = mcp.handle(self.runtime, entry, {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "delete_device", "arguments": {"id": device_id}}}, "")
        result = reply["result"]
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        ident = AP_RE.search(text).group(0)

        record = self.runtime.guard.get(ident)
        self.assertEqual(record["tool"], "delete_device")
        self.assertEqual(record["profileLabel"], "面板工具")

        self.runtime.guard.decide(ident, True)
        settle(self.runtime.guard, ident)

        again = mcp.handle(self.runtime, entry, {
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "approval_status", "arguments": {"id": ident}}}, "")
        self.assertFalse(again["result"]["isError"])
        self.assertIn("ok", again["result"]["content"][0]["text"])

        names = [row["id"] for row in
                 json.loads(mcp.handle(self.runtime, entry, {
                     "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                     "params": {"name": "list_devices", "arguments": {}}}, "")
                     ["result"]["content"][0]["text"])["devices"]]
        self.assertNotIn(device_id, names)

    def test_a_narrow_token_can_still_check_its_own_approval(self):
        # 只有 devices:delete 的令牌查不到待审批列表（那需要 read），
        # 但必须能查自己那一条 —— 否则审计就变成了「拦了还不告诉你怎么解」。
        entry, _ = self.runtime.mcp.create("deleter", ["devices:delete"])
        reply = mcp.handle(self.runtime, entry, {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "approval_status", "arguments": {"id": "ap_nope"}}}, "")
        self.assertIn("没有编号为 ap_nope 的审批记录", reply["result"]["content"][0]["text"])

        blocked = mcp.handle(self.runtime, entry, {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "approval_status", "arguments": {}}}, "")
        self.assertTrue(blocked["result"]["isError"])
        self.assertIn("read", blocked["result"]["content"][0]["text"])

    def test_renaming_a_device_is_a_notice_not_a_block(self):
        entry, _ = self.runtime.mcp.create("operator", ["read", "devices:write"])
        listing = mcp.handle(self.runtime, entry, {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "list_devices", "arguments": {}}}, "")
        device = json.loads(listing["result"]["content"][0]["text"])["devices"][0]
        reply = mcp.handle(self.runtime, entry, {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "update_device",
                       "arguments": {"id": device["id"], "action": "name",
                                     "name": "renamed"}}}, "")
        self.assertFalse(reply["result"]["isError"])
        self.assertTrue(reply["result"]["content"][0]["text"].startswith("审计提示："))


if __name__ == "__main__":
    unittest.main()
