"""Panel settings and the LAN access gate.

These tests talk to a real server over a real socket. Two of them connect from a
non-loopback local address so the gate behaves exactly as it would for another
machine on the LAN; that is skipped when the host has no such address.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, Optional

from tailnet_panel import appconfig
from tailnet_panel.demo import DemoControlPlane, DemoTailscale
from tailnet_panel.server import Runtime, create_server

KEY = "test-access-key-0123456789"


def local_non_loopback_ip() -> Optional[str]:
    """A local address other than 127.0.0.1, so the request looks remote."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))  # no packet is sent; picks a route
        address = sock.getsockname()[0]
    except OSError:
        return None
    finally:
        sock.close()
    return None if address.startswith("127.") else address


class PanelCase(unittest.TestCase):
    """Common plumbing: a server, a client, and an isolated settings file."""

    settings: Dict[str, Any] = {}
    bind_host = "127.0.0.1"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.settings_file = Path(self._tmp.name) / "panel.json"
        self._old_env = os.environ.get(appconfig.ENV_SETTINGS)
        os.environ[appconfig.ENV_SETTINGS] = str(self.settings_file)

        settings = appconfig.sanitize(dict(self.settings))
        runtime = Runtime(DemoTailscale(), DemoControlPlane(), host=self.bind_host,
                          demo=True, settings=settings,
                          access_key=settings.get("accessKey", ""))
        self.server = create_server(runtime, self.bind_host, 0)
        self.runtime = runtime
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()
        if self._old_env is None:
            os.environ.pop(appconfig.ENV_SETTINGS, None)
        else:
            os.environ[appconfig.ENV_SETTINGS] = self._old_env
        self._tmp.cleanup()

    def call(self, method: str, path: str, body: Any = None,
             headers: Optional[Dict[str, str]] = None,
             address: str = "127.0.0.1"):
        conn = http.client.HTTPConnection(address, self.port, timeout=15)
        try:
            sent = dict(headers or {})
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                sent.setdefault("Content-Type", "application/json")
            # The Host header has to match the address actually dialled or the
            # same-origin rule rejects it.
            sent["Host"] = "%s:%d" % (address, self.port)
            conn.request(method, path, body=payload, headers=sent)
            response = conn.getresponse()
            raw = response.read()
            return response.status, dict(response.getheaders()), raw
        finally:
            conn.close()

    def json_of(self, method: str, path: str, **kwargs):
        status, headers, raw = self.call(method, path, **kwargs)
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        return status, payload, headers


class LoopbackIsFreeTests(PanelCase):
    settings = {"host": "0.0.0.0", "port": 0, "accessKey": KEY}
    bind_host = "0.0.0.0"

    def test_local_client_needs_no_key(self):
        status, body, _ = self.json_of("GET", "/api/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["version"], body["version"])
        self.assertTrue(body["panel"]["needsKey"])
        self.assertEqual(body["panel"]["port"], self.port)

    def test_index_is_served(self):
        status, _, raw = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"js/app.js", raw)

    def test_settings_view_reveals_key_only_locally(self):
        status, body, _ = self.json_of("GET", "/api/app/settings")
        self.assertEqual(status, 200)
        self.assertEqual(body["accessKey"], KEY)
        self.assertTrue(body["localClient"])
        self.assertIn("host", body["restartFields"])


class RemoteGateTests(PanelCase):
    settings = {"host": "0.0.0.0", "port": 0, "accessKey": KEY}
    bind_host = "0.0.0.0"

    def setUp(self):
        super().setUp()
        self.remote = local_non_loopback_ip()
        if not self.remote:
            self.skipTest("host has no non-loopback IPv4 to connect from")

    def test_page_and_api_are_closed(self):
        status, _, raw = self.call("GET", "/", address=self.remote)
        self.assertEqual(status, 401)
        self.assertIn("输入访问口令".encode(), raw)

    def test_api_returns_json_401(self):
        status, body, _ = self.json_of("GET", "/api/health", address=self.remote)
        self.assertEqual(status, 401)
        self.assertEqual(body["code"], "unauthorized")

    def test_assets_are_closed_too(self):
        status, _, _ = self.call("GET", "/css/tokens.css", address=self.remote)
        self.assertEqual(status, 401)

    def test_wrong_key_is_rejected(self):
        status, body, _ = self.json_of(
            "POST", "/api/app/login", body={"key": "nope"},
            headers={"X-Panel": "1"}, address=self.remote)
        self.assertEqual(status, 401)
        self.assertEqual(body["code"], "unauthorized")

    def test_login_sets_a_cookie_that_opens_the_api(self):
        status, _, headers = self.json_of(
            "POST", "/api/app/login", body={"key": KEY},
            headers={"X-Panel": "1"}, address=self.remote)
        self.assertEqual(status, 200)
        cookie = headers.get("Set-Cookie", "")
        self.assertIn("tp_key=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

        token = cookie.split(";", 1)[0]
        status, body, _ = self.json_of("GET", "/api/health",
                                       headers={"Cookie": token}, address=self.remote)
        self.assertEqual(status, 200, body)

    def test_header_key_works_for_programmatic_clients(self):
        status, _, raw = self.call("GET", "/api/health",
                                   headers={"X-Panel-Key": KEY}, address=self.remote)
        self.assertEqual(status, 200)
        self.assertIn(b"version", raw)

    def test_remote_client_cannot_see_the_key(self):
        status, body, _ = self.json_of("GET", "/api/app/settings",
                                       headers={"Cookie": "tp_key=" + KEY},
                                       address=self.remote)
        self.assertEqual(status, 200)
        self.assertNotEqual(body["accessKey"], KEY)
        self.assertTrue(body["accessKeySet"])
        self.assertFalse(body["localClient"])

    def test_remote_client_cannot_rotate_the_key(self):
        status, body, _ = self.json_of("POST", "/api/app/key",
                                       headers={"Cookie": "tp_key=" + KEY,
                                                "X-Panel": "1"},
                                       address=self.remote)
        self.assertIn(status, (401, 403))
        self.assertNotIn("accessKey", body)


class SettingsWriteTests(PanelCase):
    # ``port: 0`` means "whatever was bound", so nothing is pending until a test
    # changes a field on purpose.
    settings = {"port": 0}

    def save(self, payload: Dict[str, Any], **kwargs):
        headers = {"X-Panel": "1"}
        headers.update(kwargs.pop("headers", {}))
        return self.json_of("POST", "/api/app/settings", body=payload,
                            headers=headers, **kwargs)

    def test_lan_switch_saves_a_key_and_asks_for_a_restart(self):
        status, body, _ = self.save({"allowLan": True})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["saved"])
        self.assertTrue(body["accessKeySet"])
        self.assertIn("host", body["restartRequired"])

        on_disk = json.loads(self.settings_file.read_text(encoding="utf-8"))
        self.assertTrue(on_disk["allowLan"])
        self.assertEqual(on_disk["host"], "0.0.0.0")
        self.assertTrue(appconfig.KEY_RE.match(on_disk["accessKey"]))

    def test_readonly_applies_immediately_and_can_be_undone(self):
        status, body, _ = self.save({"readonly": True})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["activeReadonly"])
        self.assertEqual(body["restartRequired"], [])

        # a normal write is now rejected …
        status, body, _ = self.json_of("POST", "/api/cp/acl/validate",
                                       body={"acl": "{}"},
                                       headers={"X-Panel": "1"})
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "readonly")

        # … but the settings page can still switch it back off
        status, body, _ = self.save({"readonly": False})
        self.assertEqual(status, 200, body)
        self.assertFalse(body["activeReadonly"])

    def test_key_cannot_be_set_from_the_body(self):
        status, body, _ = self.save({"accessKey": "attacker-supplied-key-1234"})
        self.assertEqual(status, 200, body)
        self.assertFalse(body["accessKeySet"])
        self.assertEqual(self.runtime.access_key, "")

    def test_rotation_returns_the_new_key(self):
        self.save({"allowLan": True})
        old = self.runtime.access_key
        status, body, _ = self.json_of("POST", "/api/app/key",
                                       headers={"X-Panel": "1"})
        self.assertEqual(status, 200, body)
        self.assertNotEqual(body["accessKey"], old)
        self.assertEqual(self.runtime.access_key, body["accessKey"])
        on_disk = json.loads(self.settings_file.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["accessKey"], body["accessKey"])

    def test_settings_write_needs_the_panel_header(self):
        status, body, _ = self.json_of("POST", "/api/app/settings",
                                       body={"readonly": True})
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "missing_header")

    def test_bad_port_falls_back_instead_of_raising(self):
        status, body, _ = self.save({"port": 99999})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["port"], appconfig.DEFAULT_PORT)


if __name__ == "__main__":
    unittest.main()
