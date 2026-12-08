"""Tests for OAuth: the consent URL, the code exchange, refresh, and the gate.

The interesting properties are all negative: a state token is single-use, an
expired token refreshes before the call rather than after a 401, and the token
never appears in anything the UI can read.
"""

from __future__ import annotations

import http.server
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from tailnet_panel import hub, oauth


class FakeAS(http.server.BaseHTTPRequestHandler):
    """A tiny authorization server: one endpoint, two response shapes."""

    mode = "json"          # or "form", to mimic GitHub
    last_body = b""
    status = 200

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        FakeAS.last_body = self.rfile.read(length)
        if FakeAS.status >= 400:
            body = b'{"error": "invalid_grant", "error_description": "code expired"}'
            self.send_response(FakeAS.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        payload = {"access_token": "at_12345678", "refresh_token": "rt_abcdefgh",
                   "expires_in": 3600, "scope": "repo", "token_type": "Bearer"}
        if FakeAS.mode == "json":
            body = json.dumps(payload).encode()
            ctype = "application/json"
        else:
            body = urllib.parse.urlencode(payload).encode()
            ctype = "application/x-www-form-urlencoded"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class TokenServer(unittest.TestCase):
    def setUp(self):
        FakeAS.mode, FakeAS.status = "json", 200
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeAS)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = "http://127.0.0.1:%d/token" % self.server.server_address[1]
        self.auth = {"type": "oauth", "authorizeUrl": "https://example.com/auth",
                     "tokenUrl": self.url, "clientId": "cid", "clientSecret": "",
                     "scopes": "repo", "usePkce": True}

    def test_exchange_reads_json(self):
        tokens = oauth.exchange(self.auth, "the-code", "http://127.0.0.1/cb", "verifier")
        self.assertEqual(tokens["accessToken"], "at_12345678")
        self.assertEqual(tokens["refreshToken"], "rt_abcdefgh")
        self.assertEqual(tokens["scope"], "repo")
        self.assertGreater(tokens["expiresAt"], time.time())

    def test_exchange_reads_form_encoded_answers(self):
        # GitHub answers form-encoded unless the client asks for JSON.
        FakeAS.mode = "form"
        tokens = oauth.exchange(self.auth, "c", "http://127.0.0.1/cb", "v")
        self.assertEqual(tokens["accessToken"], "at_12345678")

    def test_the_code_and_verifier_are_actually_sent(self):
        oauth.exchange(self.auth, "the-code", "http://127.0.0.1/cb", "the-verifier")
        body = FakeAS.last_body.decode()
        self.assertIn("code=the-code", body)
        self.assertIn("code_verifier=the-verifier", body)
        self.assertIn("grant_type=authorization_code", body)

    def test_a_provider_error_becomes_a_readable_error(self):
        FakeAS.status = 400
        with self.assertRaises(oauth.OAuthError) as caught:
            oauth.exchange(self.auth, "c", "http://127.0.0.1/cb", "v")
        self.assertIn("code expired", str(caught.exception))

    def test_refresh_keeps_the_old_refresh_token_when_none_is_returned(self):
        FakeAS.mode = "json"
        previous = {"accessToken": "old", "refreshToken": "rt_keep"}
        original = oauth.normalize

        def drop_refresh(payload, prev=None):
            payload = dict(payload)
            payload.pop("refresh_token", None)
            return original(payload, prev)

        with mock.patch.object(oauth, "normalize", drop_refresh):
            tokens = oauth.refresh(self.auth, "rt_keep", previous)
        self.assertEqual(tokens["refreshToken"], "rt_keep")


class ConsentTests(unittest.TestCase):
    def setUp(self):
        self.auth = {"type": "oauth", "authorizeUrl": "https://example.com/authorize",
                     "tokenUrl": "https://example.com/token", "clientId": "cid",
                     "scopes": "repo read:org", "usePkce": True}

    def test_the_url_carries_state_and_a_pkce_challenge(self):
        started = oauth.begin(self.auth, "http://127.0.0.1:8724/oauth/callback", "gh")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(started["url"]).query)
        self.assertEqual(query["client_id"], ["cid"])
        self.assertEqual(query["redirect_uri"], ["http://127.0.0.1:8724/oauth/callback"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertTrue(query["state"][0])
        self.assertNotEqual(query["code_challenge"][0], "")

    def test_pkce_can_be_turned_off_for_confidential_clients(self):
        started = oauth.begin({**self.auth, "usePkce": False},
                              "http://127.0.0.1:8724/oauth/callback")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(started["url"]).query)
        self.assertNotIn("code_challenge", query)

    def test_state_is_single_use(self):
        started = oauth.begin(self.auth, "http://127.0.0.1/cb")
        self.assertIsNotNone(oauth.take(started["state"]))
        self.assertIsNone(oauth.take(started["state"]))

    def test_an_unknown_state_is_refused(self):
        self.assertIsNone(oauth.take("nope"))

    def test_an_expired_state_is_refused(self):
        started = oauth.begin(self.auth, "http://127.0.0.1/cb")
        with mock.patch.object(oauth, "STATE_TTL", -1):
            self.assertIsNone(oauth.take(started["state"]))

    def test_a_missing_client_id_is_refused_before_any_network_call(self):
        with self.assertRaises(oauth.OAuthError):
            oauth.begin({"authorizeUrl": "https://example.com/a"}, "http://127.0.0.1/cb")


class ExpiryTests(unittest.TestCase):
    def test_expired_and_skew(self):
        self.assertFalse(oauth.expired({"expiresAt": 0}), "no expiry means no refresh")
        self.assertTrue(oauth.expired({"expiresAt": int(time.time()) + 10}))
        self.assertFalse(oauth.expired({"expiresAt": int(time.time()) + 3600}))

    def test_describe_never_returns_the_token(self):
        described = oauth.describe({"accessToken": "at_secret_value", "expiresAt": 1,
                                    "refreshToken": "rt_secret"})
        self.assertNotIn("at_secret_value", json.dumps(described))
        self.assertNotIn("rt_secret", json.dumps(described))
        self.assertEqual(described["tail"], "alue")


# ------------------------------------------------------------------- bindings
class BindingTests(unittest.TestCase):
    def setUp(self):
        hub.invalidate()
        self.tmp = tempfile.TemporaryDirectory()
        self.store = hub.HubStore(Path(self.tmp.name) / "hub.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_oauth_config_round_trips_without_the_secret(self):
        saved = self.store.save_binding({
            "id": "gh", "kind": "github", "label": "GitHub",
            "auth": {"type": "oauth", "authorizeUrl": "https://a", "tokenUrl": "https://t",
                     "clientId": "cid", "clientSecret": "shh", "scopes": "repo",
                     "usePkce": False},
        })
        self.assertEqual(saved["authType"], "oauth")
        self.assertTrue(saved["auth"]["hasSecret"])
        self.assertNotIn("shh", json.dumps(saved))

        full = self.store.binding("gh")
        self.assertEqual(full["auth"]["clientSecret"], "shh")

    def test_tokens_are_stored_out_of_sight(self):
        self.store.save_binding({"id": "gh", "kind": "github", "auth": {"type": "oauth"}})
        self.store.update_oauth("gh", {"accessToken": "at_9999", "refreshToken": "rt_9999",
                                       "expiresAt": 0})
        public = self.store.bindings()[0]
        self.assertTrue(public["oauth"]["connected"])
        self.assertNotIn("at_9999", json.dumps(public))

    def test_switching_back_to_a_token_clears_oauth_tokens(self):
        self.store.save_binding({"id": "gh", "kind": "github", "auth": {"type": "oauth"}})
        self.store.update_oauth("gh", {"accessToken": "at_x"})
        self.store.save_binding({"id": "gh", "kind": "github", "auth": {"type": "token"},
                                 "credential": "ghp_x"})
        self.assertEqual(self.store.binding("gh")["oauth"]["accessToken"], "")

    def test_headers_use_the_oauth_access_token(self):
        binding = {"kind": "github", "credential": "", "auth": {"type": "oauth"},
                   "oauth": {"accessToken": "at_live", "expiresAt": int(time.time()) + 600}}
        headers = hub.upstream_headers(binding)
        self.assertEqual(headers["Authorization"], "Bearer at_live")

    def test_an_unconnected_oauth_binding_says_so(self):
        binding = {"kind": "github", "auth": {"type": "oauth"}, "oauth": {}}
        with self.assertRaises(hub.UpstreamError) as caught:
            hub.upstream_headers(binding)
        self.assertIn("还没完成 OAuth 授权", str(caught.exception))

    def test_an_expired_token_is_refreshed_before_the_call(self):
        refreshed = {"accessToken": "at_new", "refreshToken": "rt_new",
                     "expiresAt": int(time.time()) + 3600}
        binding = {"id": "gh", "kind": "github", "auth": {"type": "oauth"},
                   "oauth": {"accessToken": "at_old", "refreshToken": "rt_old",
                             "expiresAt": int(time.time()) - 10}}
        saved = {}
        hub.set_refresher(lambda b: saved.update(b.get("oauth") or {}))
        self.addCleanup(hub.set_refresher, None)
        with mock.patch.object(hub.oauth, "refresh", return_value=refreshed):
            headers = hub.upstream_headers(binding)
        self.assertEqual(headers["Authorization"], "Bearer at_new")
        self.assertEqual(saved["accessToken"], "at_new")


# ------------------------------------------------------------------ endpoints
class HttpTests(unittest.TestCase):
    def setUp(self):
        import http.client

        from tailnet_panel.demo import DemoControlPlane, DemoTailscale
        from tailnet_panel.server import Runtime, create_server

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"APPDATA": self.tmp.name,
                                                "XDG_CONFIG_HOME": self.tmp.name,
                                                "HOME": self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        hub.invalidate()
        self.runtime = Runtime(DemoTailscale(), DemoControlPlane(),
                               host="127.0.0.1", demo=True)
        self.server = create_server(self.runtime, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever,
                         kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.http = http.client

    def call(self, method, path, body=None):
        conn = self.http.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            payload = None
            headers = {"X-Panel": "1"}
            if body is not None:
                payload = json.dumps(body).encode()
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=payload, headers=headers)
            response = conn.getresponse()
            raw = response.read()
            return response.status, raw
        finally:
            conn.close()

    def json(self, method, path, body=None):
        status, raw = self.call(method, path, body)
        return status, (json.loads(raw) if raw else {})

    def make_oauth_binding(self):
        self.runtime.hub.save_binding({
            "id": "gh", "kind": "github", "label": "GitHub",
            "auth": {"type": "oauth", "authorizeUrl": "https://github.com/login/oauth/authorize",
                     "tokenUrl": "https://github.com/login/oauth/access_token",
                     "clientId": "cid", "scopes": "repo"}})

    def test_start_refuses_a_token_binding(self):
        self.runtime.hub.save_binding({"id": "gh", "kind": "github",
                                       "credential": "ghp_x"})
        status, body = self.json("POST", "/api/oauth/start", {"id": "gh"})
        self.assertEqual(status, 400)
        self.assertIn("令牌", body["error"])

    def test_start_returns_a_consent_url_with_state(self):
        self.make_oauth_binding()
        status, body = self.json("POST", "/api/oauth/start", {"id": "gh"})
        self.assertEqual(status, 200, body)
        self.assertIn("github.com/login/oauth/authorize", body["url"])
        self.assertIn("state=", body["url"])
        self.assertTrue(body["redirect"].endswith("/oauth/callback"))

    def test_a_bogus_callback_renders_a_page_instead_of_crashing(self):
        status, raw = self.call("GET", "/oauth/callback?state=bogus&code=x")
        self.assertEqual(status, 200)
        self.assertIn("无效", raw.decode("utf-8"))

    def test_serve_is_reported_as_unsupported_in_demo_mode(self):
        status, body = self.json("GET", "/api/hub/serve")
        self.assertEqual(status, 200)
        self.assertFalse(body["supported"])

    def test_serve_on_demo_answers_with_an_explanation(self):
        status, body = self.json("POST", "/api/hub/serve", {"action": "on"})
        self.assertEqual(status, 502)
        self.assertIn("演示", body["error"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
