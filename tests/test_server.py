"""End-to-end tests of the HTTP layer against the demo backends.

These run a real server on an ephemeral port, so they cover routing, the
security guard rails and JSON shapes in one pass. No network access is needed.
"""

import http.client
import json
import re
import threading
import unittest
from unittest import mock

from tailnet_panel import server as server_mod
from tailnet_panel.demo import DemoControlPlane, DemoTailscale
from tailnet_panel.server import Runtime, create_server, valid_ip


class WebDirTests(unittest.TestCase):
    """A one-file build must still find its front end."""

    def test_it_prefers_the_package_directory(self):
        self.assertEqual(server_mod.WEB_DIR.name, "web")
        self.assertTrue((server_mod.WEB_DIR / "index.html").is_file())

    def test_it_falls_back_to_the_unpacked_bundle(self):
        import sys as _sys
        import tempfile
        from pathlib import Path as _Path

        with tempfile.TemporaryDirectory() as tmp:
            web = _Path(tmp) / "tailnet_panel" / "web"
            web.mkdir(parents=True)
            (web / "index.html").write_text("<html></html>", encoding="utf-8")
            with mock.patch.object(server_mod, "__file__", str(_Path(tmp) / "nowhere" / "server.py")), \
                    mock.patch.object(_sys, "_MEIPASS", tmp, create=True):
                self.assertEqual(server_mod._web_dir(), web)


class ServerCase(unittest.TestCase):
    readonly = False

    def setUp(self):
        runtime = Runtime(DemoTailscale(), DemoControlPlane(), host="127.0.0.1",
                          readonly=self.readonly, demo=True)
        self.server = create_server(runtime, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            sent = dict(headers or {})
            if host:
                sent["Host"] = host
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
        return status, json.loads(raw or b"{}"), headers


class StaticTests(ServerCase):
    def test_index_is_served_with_security_headers(self):
        status, raw, headers = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        self.assertIn("Tailnet", raw.decode("utf-8"))
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Frame-Options"], "DENY")

    def test_css_and_js_are_served_from_subdirectories(self):
        status, _, headers = self.call("GET", "/css/tokens.css")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/css; charset=utf-8")
        status, _, headers = self.call("GET", "/js/app.js")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/javascript; charset=utf-8")
        # Deep module paths must resolve too; the UI is split across views/.
        status, _, _ = self.call("GET", "/js/views/policy.js")
        self.assertEqual(status, 200)

    def test_html_only_references_assets_that_exist(self):
        """A typo in a stylesheet path is invisible until the page renders
        unstyled, so assert every referenced local asset actually ships."""
        status, raw, _ = self.call("GET", "/")
        self.assertEqual(status, 200)
        html = raw.decode("utf-8")
        refs = re.findall(r'(?:href|src)="(?!/|http|\.\/)([^"]+)"', html)
        self.assertTrue(refs, "index.html should reference assets")
        for ref in refs:
            if ref.startswith("data:") or ref == "favicon.ico":
                continue
            status, _, _ = self.call("GET", "/" + ref)
            self.assertEqual(status, 200, "missing asset: " + ref)

    def test_favicon_alias(self):
        status, _, headers = self.call("GET", "/favicon.ico")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/svg+xml")

    def test_unknown_path(self):
        status, body, _ = self.json("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertEqual(body["code"], "not_found")

    def test_head_has_no_body(self):
        status, raw, headers = self.call("HEAD", "/")
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"")
        self.assertGreater(int(headers["Content-Length"]), 0)


class ApiTests(ServerCase):
    def test_health(self):
        status, body, _ = self.json("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["demo"])
        self.assertFalse(body["readonly"])
        self.assertTrue(body["config"]["path"])

    def test_status_payload(self):
        status, body, _ = self.json("GET", "/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["peers"]), 8)
        self.assertEqual(body["tailnet"], "demo-armadillo.ts.net")
        self.assertTrue(any(p["online"] for p in body["peers"]))

    def test_netcheck(self):
        status, body, _ = self.json("GET", "/api/netcheck")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["derp"]), 6)

    def test_account(self):
        status, body, _ = self.json("GET", "/api/account")
        self.assertEqual(status, 200)
        self.assertTrue(body["configured"])
        self.assertTrue(body["configPath"])

    def test_whois_and_ping(self):
        status, body, _ = self.json("GET", "/api/local/whois?ip=100.101.1.11")
        self.assertEqual(status, 200)
        self.assertIn("studio-mac", body["text"])
        status, body, _ = self.json("GET", "/api/ping?ip=100.101.1.11")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_bad_ip_is_rejected_before_running_a_binary(self):
        for bad in ("", "abc", "100.101.1.11;ls", "-x", "100.101.1.11:22"):
            with self.subTest(ip=bad):
                status, body, _ = self.json("GET", "/api/ping?ip=" + bad)
                self.assertEqual(status, 400)
                self.assertEqual(body["code"], "bad_request")


class WriteGuardTests(ServerCase):
    def test_missing_custom_header(self):
        status, body, _ = self.json("POST", "/api/local/prefs", body={"shieldsUp": True})
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "missing_header")

    def test_cross_site_origin_rejected(self):
        status, body, _ = self.json("POST", "/api/local/prefs", body={"shieldsUp": True},
                                    headers={"X-Panel": "1", "Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "bad_origin")

    def test_same_origin_accepted(self):
        status, body, _ = self.json(
            "POST", "/api/local/prefs", body={"shieldsUp": True},
            headers={"X-Panel": "1", "Origin": "http://127.0.0.1:%d" % self.port})
        self.assertEqual(status, 200)
        self.assertTrue(body["shieldsUp"])

    def test_dns_rebinding_host_rejected(self):
        status, body, _ = self.json("POST", "/api/local/prefs", body={},
                                    headers={"X-Panel": "1"}, host="attacker.example")
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "bad_host")

    def test_get_with_bad_host_rejected(self):
        status, body, _ = self.json("GET", "/api/health", host="attacker.example")
        self.assertEqual(status, 403)

    def test_bad_json(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", "/api/local/prefs", body=b"{oops",
                         headers={"X-Panel": "1", "Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 400)
            self.assertEqual(json.loads(response.read())["code"], "bad_json")
        finally:
            conn.close()

    def test_oversized_body(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest("POST", "/api/cp/acl")
            conn.putheader("X-Panel", "1")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(3 * 1024 * 1024))
            conn.endheaders()
            response = conn.getresponse()
            self.assertEqual(response.status, 413)
        finally:
            conn.close()


class ReadOnlyTests(ServerCase):
    readonly = True

    def test_writes_are_rejected(self):
        status, body, _ = self.json("POST", "/api/local/prefs", body={"shieldsUp": True},
                                    headers={"X-Panel": "1"})
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "readonly")

    def test_reads_still_work(self):
        status, body, _ = self.json("GET", "/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["peers"]), 8)


class DeviceActionTests(ServerCase):
    def test_rename_and_delete(self):
        status, body, _ = self.json("GET", "/api/cp/devices")
        self.assertEqual(status, 200)
        first = body["devices"][0]
        status, body, _ = self.json(
            "POST", "/api/cp/device?id=%s&action=name" % first["id"],
            body={"name": "renamed"}, headers={"X-Panel": "1"})
        self.assertEqual(status, 200)
        status, body, _ = self.json("GET", "/api/cp/devices")
        self.assertIn("renamed", [d["hostname"] for d in body["devices"]])

        before = len(body["devices"])
        status, _, _ = self.json("DELETE", "/api/cp/device?id=%s" % first["id"],
                                 headers={"X-Panel": "1"})
        self.assertEqual(status, 200)
        status, body, _ = self.json("GET", "/api/cp/devices")
        self.assertEqual(len(body["devices"]), before - 1)

    def test_acl_and_dns_roundtrip(self):
        status, body, _ = self.json("GET", "/api/cp/acl")
        self.assertEqual(status, 200)
        self.assertIn("acls", body["raw"])
        self.assertTrue(body["etag"].startswith('"'), "ETag is required for safe writes")

        status, body, _ = self.json("POST", "/api/cp/dns?sub=nameservers",
                                    body={"nameservers": ["9.9.9.9"]},
                                    headers={"X-Panel": "1"})
        self.assertEqual(status, 200)
        status, body, _ = self.json("GET", "/api/cp/dns")
        self.assertEqual(body["nameservers"], ["9.9.9.9"])

    def test_acl_validate_rejects_without_writing(self):
        status, before, _ = self.json("GET", "/api/cp/acl")
        status, body, _ = self.json("POST", "/api/cp/acl/validate",
                                    body={"acl": "{ unbalanced"},
                                    headers={"X-Panel": "1"})
        self.assertEqual(status, 400)
        self.assertEqual(body["code"], "invalid_policy")
        status, after, _ = self.json("GET", "/api/cp/acl")
        self.assertEqual(before["raw"], after["raw"])

    def test_acl_write_is_conditional_on_etag(self):
        status, cur, _ = self.json("GET", "/api/cp/acl")
        text = cur["raw"]
        status, body, _ = self.json("POST", "/api/cp/acl",
                                    body={"acl": text, "etag": '"stale"'},
                                    headers={"X-Panel": "1"})
        self.assertEqual(status, 409)
        self.assertEqual(body["code"], "etag_mismatch")

        status, body, _ = self.json("POST", "/api/cp/acl",
                                    body={"acl": text, "etag": cur["etag"]},
                                    headers={"X-Panel": "1"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])


class IpValidationTests(unittest.TestCase):
    def test_accepts_literals(self):
        for good in ("100.101.1.11", "::1", "fd7a:115c:a1e0::1"):
            self.assertTrue(valid_ip(good), good)

    def test_rejects_flags_and_injection(self):
        for bad in ("", "-x", "100.1.1.1; rm -rf /", "$(id)", "a" * 60, "100.1.1.256"):
            self.assertFalse(valid_ip(bad), bad)


if __name__ == "__main__":
    unittest.main()
