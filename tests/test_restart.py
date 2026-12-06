"""Restarting the panel in place: the socket swap behind the settings button."""

from __future__ import annotations

import json
import threading
import time
import unittest
import urllib.error
import urllib.request

from tailnet_panel import appconfig
from tailnet_panel.demo import DemoControlPlane, DemoTailscale
from tailnet_panel.errors import PanelError
from tailnet_panel.server import Runtime
from tailnet_panel.service import PanelService


def free_port(host: str = "127.0.0.1") -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


def http(method: str, url: str, body=None, headers=None, timeout=3):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method=method,
                                     headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw[:1] == b"{" else raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw) if raw[:1] == b"{" else raw)


class ServiceTestCase(unittest.TestCase):
    host = "127.0.0.1"
    port = 0

    def setUp(self):
        self.settings = appconfig.sanitize({"host": self.host, "port": self.port})
        runtime = Runtime(DemoTailscale(), DemoControlPlane(), host=self.host,
                          demo=True, settings=self.settings,
                          access_key=self.settings["accessKey"])
        self.service = PanelService(runtime, self.host, self.port).start()
        self.runtime = runtime
        self.addCleanup(self.service.stop)

    def base(self, port=None):
        return "http://%s:%d" % (self.host, port or self.runtime.running_port)

    def health(self, port, until=None, attempts=80):
        """Poll until the socket answers — a restart is inherently a gap.

        With ``until`` the poll keeps going until that predicate holds, because
        on the same port the *old* socket answers for a moment before the swap.
        """
        last = None
        for _ in range(attempts):
            try:
                code, payload = http("GET", "http://127.0.0.1:%d/api/health" % port,
                                     timeout=0.5)
                if until is None or until(payload):
                    return code, payload
            except OSError as exc:
                last = exc
            time.sleep(0.1)
        self.fail("health on port %d never matched: %s" % (port, last))


class RestartApiTests(ServiceTestCase):
    def write(self, body, headers=None):
        hdrs = {"Content-Type": "application/json", "X-Panel": "1",
                "Origin": self.base()}
        hdrs.update(headers or {})
        return http("POST", self.base() + "/api/app/restart", body, hdrs)

    def test_restart_moves_to_the_configured_port(self):
        wanted = free_port()
        self.runtime.settings.update({"host": "127.0.0.1", "port": wanted})
        old = self.runtime.running_port

        status, body = self.write({})
        self.assertEqual(status, 200)
        self.assertTrue(body["restarting"])
        self.assertEqual(body["port"], wanted)
        self.assertTrue(body["portChanged"])

        code, health = self.health(wanted)
        self.assertEqual(code, 200)
        self.assertEqual(health["panel"]["port"], wanted)
        # The old socket is gone, so bookmarks do not silently keep working.
        with self.assertRaises(OSError):
            http("GET", self.base(old) + "/api/health", timeout=0.5)

    def test_restart_keeps_the_port_when_the_setting_says_auto(self):
        running = self.runtime.running_port
        self.runtime.settings.update({"host": "127.0.0.1", "port": 0})

        status, body = self.write({})
        self.assertEqual(status, 200)
        self.assertTrue(body["keptPort"])
        self.assertFalse(body["portChanged"])

        code, health = self.health(running)
        self.assertEqual(code, 200)
        self.assertEqual(health["panel"]["port"], running)

    def test_restart_can_widen_the_bind_address_on_the_same_port(self):
        port = self.runtime.running_port
        self.runtime.settings.update({"host": "0.0.0.0", "port": port})

        status, body = self.write({})
        self.assertEqual(status, 200)
        self.assertTrue(body["hostChanged"])

        code, health = self.health(
            port, until=lambda body: body["panel"]["host"] == "0.0.0.0")
        self.assertEqual(code, 200)
        self.assertEqual(health["panel"]["host"], "0.0.0.0")
        # Wildcard binds answer on loopback too, which is how the page survives.
        self.assertEqual(health["panel"]["port"], port)

    def test_settings_view_reports_restart_support(self):
        status, view = http("GET", self.base() + "/api/app/settings")
        self.assertEqual(status, 200)
        self.assertTrue(view["restartSupported"])

    def test_restart_needs_the_write_header(self):
        status, _ = http("POST", self.base() + "/api/app/restart", {})
        self.assertEqual(status, 403)

    def test_restart_rejects_a_foreign_origin(self):
        status, body = self.write({}, {"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "bad_origin")

    def test_restart_is_available_in_readonly_mode(self):
        # Read-only protects the tailnet, not the switch that turns it off.
        self.runtime.readonly = True
        status, _ = self.write({})
        self.assertEqual(status, 200)


class RestartFailureTests(ServiceTestCase):
    def test_busy_port_falls_back_to_the_old_address(self):
        import socket

        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        taken = blocker.getsockname()[1]
        self.addCleanup(blocker.close)

        old = self.runtime.running_port
        self.runtime.settings.update({"host": "127.0.0.1", "port": taken})
        with self.assertRaises(PanelError) as caught:
            self.service.restart()
        self.assertEqual(caught.exception.code, "restart_failed")

        code, health = self.health(old)
        self.assertEqual(code, 200)
        self.assertEqual(health["panel"]["port"], old)

    def test_unsupported_restart_is_reported(self):
        # A server built without the service has no socket owner to swap.
        from tailnet_panel.server import create_server

        runtime = Runtime(DemoTailscale(), DemoControlPlane(), host="127.0.0.1",
                          demo=True, settings=appconfig.sanitize({}))
        server = create_server(runtime, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever,
                                  kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        port = server.server_address[1]
        status, body = http("POST", "http://127.0.0.1:%d/api/app/restart" % port, {},
                            {"Content-Type": "application/json", "X-Panel": "1",
                             "Origin": "http://127.0.0.1:%d" % port})
        self.assertEqual(status, 409)
        self.assertEqual(body["code"], "restart_unsupported")


if __name__ == "__main__":
    unittest.main()
