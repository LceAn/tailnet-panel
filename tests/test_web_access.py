"""The Web 访问 switch: a desktop-first panel that can refuse browsers.

The switch is not a firewall — the socket still exists, because the desktop
window loads its own UI over loopback. What changes is who may speak to it:
the window arrives with a one-time token in the URL, trades it for a cookie,
and everyone else gets a page saying where to go instead.

Two things are worth pinning down here, because getting them wrong locks the
operator out of their own panel:

* a CLI or browser launch must never be able to save "web off" (there is no
  window left to get back in through), and
* turning it off must not cut off a window that is already open.
"""

from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, Optional

from tailnet_panel import appconfig
from tailnet_panel.demo import DemoControlPlane, DemoTailscale
from tailnet_panel.server import COOKIE_SHELL, Runtime, create_server


class WebCase(unittest.TestCase):
    """A real server, so the cookie and the redirect are exercised for real."""

    desktop = True
    settings: Dict[str, Any] = {"web": False}

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._old = os.environ.get(appconfig.ENV_SETTINGS)
        os.environ[appconfig.ENV_SETTINGS] = str(Path(self._tmp.name) / "panel.json")
        self.addCleanup(self._restore_env)

        settings = appconfig.sanitize(dict(self.settings))
        self.runtime = Runtime(DemoTailscale(), DemoControlPlane(), host="127.0.0.1",
                               demo=True, settings=settings, desktop=self.desktop)
        self.server = create_server(self.runtime, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _restore_env(self):
        if self._old is None:
            os.environ.pop(appconfig.ENV_SETTINGS, None)
        else:
            os.environ[appconfig.ENV_SETTINGS] = self._old

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method: str, path: str, body: Optional[Dict[str, Any]] = None,
             headers: Optional[Dict[str, str]] = None):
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
            return response.status, dict(response.getheaders()), raw
        finally:
            conn.close()

    def get(self, path: str, headers: Optional[Dict[str, str]] = None):
        status, head, raw = self.call("GET", path, headers=headers)
        return status, (self.json_body(status, head, raw) if raw else {})

    def post(self, path: str, body: Optional[Dict[str, Any]] = None,
             headers: Optional[Dict[str, str]] = None):
        sent = {"X-Panel": "1"}
        sent.update(headers or {})
        status, head, raw = self.call("POST", path, body, sent)
        return status, (self.json_body(status, head, raw) if raw else {})

    def json_body(self, status, headers, raw):
        self.assertIn("application/json", headers.get("Content-Type", ""))
        return json.loads(raw.decode("utf-8"))


class GateOnTests(WebCase):
    def test_a_browser_gets_an_explanation_not_the_app(self):
        status, headers, raw = self.call("GET", "/")
        self.assertEqual(status, 403)
        self.assertIn("text/html", headers["Content-Type"])
        text = raw.decode("utf-8")
        self.assertIn("Web 访问已关闭", text)
        self.assertNotIn("<title>Tailnet Panel</title>", text)

    def test_the_api_says_why_in_a_machine_readable_way(self):
        status, headers, raw = self.call("GET", "/api/status")
        self.assertEqual(status, 403)
        self.assertEqual(self.json_body(status, headers, raw)["code"], "web_closed")

    def test_writes_are_refused_before_any_parsing(self):
        status, headers, raw = self.call("POST", "/api/cp/dns", {"nameservers": ["1.1.1.1"]},
                                         {"X-Panel": "1"})
        self.assertEqual(status, 403)
        self.assertEqual(self.json_body(status, headers, raw)["code"], "web_closed")

    def test_assets_do_not_leak_the_ui(self):
        status, headers, raw = self.call("GET", "/js/app.js")
        self.assertEqual(status, 403)
        self.assertNotIn(b"paintNav", raw)

    def test_the_window_trades_its_token_for_a_cookie(self):
        token = self.runtime.shell_token
        self.assertTrue(token)
        status, headers, raw = self.call("GET", "/?k=" + token)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/")
        cookie = headers["Set-Cookie"]
        self.assertTrue(cookie.startswith(COOKIE_SHELL + "="))
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        # Empty body: nothing to render between the request and the redirect.
        self.assertEqual(raw, b"")

    def test_the_cookie_is_what_opens_the_panel(self):
        token = self.runtime.shell_token
        status, headers, raw = self.call("GET", "/", headers={"Cookie": COOKIE_SHELL + "=" + token})
        self.assertEqual(status, 200)
        self.assertIn("<title>Tailnet Panel</title>", raw.decode("utf-8"))

    def test_a_wrong_token_is_treated_like_any_other_browser(self):
        status, headers, raw = self.call("GET", "/?k=not-the-token")
        self.assertEqual(status, 403)
        self.assertNotIn("Set-Cookie", headers)

    def test_a_wrong_cookie_does_not_open_it_either(self):
        status, _, _ = self.call("GET", "/", headers={"Cookie": COOKIE_SHELL + "=nope"})
        self.assertEqual(status, 403)

    def test_mcp_is_not_a_browser_and_keeps_its_own_answer(self):
        """A panel token is how MCP authenticates; the web switch is unrelated."""
        status, headers, raw = self.call("POST", "/mcp", {"jsonrpc": "2.0", "id": 1,
                                                        "method": "ping"})
        self.assertEqual(status, 401)
        payload = self.json_body(status, headers, raw)
        self.assertIn("error", payload)
        self.assertNotEqual(payload["error"].get("code"), "web_closed")

    def test_health_stays_readable_for_the_already_running_probe(self):
        status, headers, raw = self.call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertIn("version", self.json_body(status, headers, raw))

    def test_settings_page_reports_the_gate(self):
        token = self.runtime.shell_token
        status, headers, raw = self.call(
            "GET", "/api/app/settings", headers={"Cookie": COOKIE_SHELL + "=" + token})
        self.assertEqual(status, 200)
        view = self.json_body(status, headers, raw)
        self.assertFalse(view["web"])
        self.assertTrue(view["webGated"])
        self.assertTrue(view["desktop"])

    def test_switching_it_back_on_lifts_the_gate_immediately(self):
        token = self.runtime.shell_token
        status, headers, raw = self.call(
            "POST", "/api/app/settings", {"web": True},
            {"Cookie": COOKIE_SHELL + "=" + token, "X-Panel": "1"})
        self.assertEqual(status, 200)
        self.assertFalse(self.json_body(status, headers, raw)["webGated"])
        # Same request, no cookie: the gate is gone, not just bypassed.
        status, _, _ = self.call("GET", "/")
        self.assertEqual(status, 200)


class OpenTests(WebCase):
    """Control: the same server with the switch on behaves like before."""

    settings = {"web": True}

    def test_browsers_are_welcome_again(self):
        status, _, raw = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("<title>Tailnet Panel</title>", raw.decode("utf-8"))

    def test_no_gate_no_token_needed(self):
        self.assertFalse(self.runtime.web_gated)


class CommandLineTests(WebCase):
    """No window: the switch must not be savable, and must not engage."""

    desktop = False
    settings = {"web": False}

    def test_a_cli_run_ignores_a_saved_off_value(self):
        self.assertFalse(self.runtime.web_gated)
        status, _, raw = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("<title>Tailnet Panel</title>", raw.decode("utf-8"))

    def test_saving_it_from_a_browser_is_refused(self):
        status, headers, raw = self.call("POST", "/api/app/settings", {"web": False},
                                         {"X-Panel": "1"})
        self.assertEqual(status, 409)
        payload = self.json_body(status, headers, raw)
        self.assertEqual(payload["code"], "desktop_only")


class SettingsFileTests(unittest.TestCase):
    def test_web_is_on_by_default(self):
        self.assertTrue(appconfig.sanitize({})["web"])

    def test_turning_it_off_forces_loopback(self):
        settings = appconfig.sanitize({"web": False, "host": "0.0.0.0", "allowLan": True})
        self.assertFalse(settings["web"])
        self.assertEqual(settings["host"], "127.0.0.1")
        self.assertFalse(settings["allowLan"])

    def test_turning_it_back_on_does_not_reopen_the_lan(self):
        # Opening the LAN is a separate decision; the switch must not undo the
        # safe state by remembering an old choice.
        settings = appconfig.sanitize({"web": True})
        self.assertEqual(settings["host"], "127.0.0.1")
        self.assertFalse(settings["allowLan"])

    def test_a_hand_edited_file_cannot_have_both(self):
        settings = appconfig.sanitize({"web": False, "host": "0.0.0.0"})
        self.assertEqual(settings["host"], "127.0.0.1")


if __name__ == "__main__":
    unittest.main()

class DesktopOnlyTests(WebCase):
    """A browser tab attached to the desktop panel is a viewer, not an operator."""

    settings = {"web": True}

    def setUp(self):
        super().setUp()
        # The desktop build always has a shell token; without it the window could
        # not load its own page either.
        self.runtime.shell_token = "shell-secret"

    def test_the_capability_view_says_who_is_asking(self):
        status, body = self.get("/api/app/caps")
        self.assertEqual(status, 200)
        self.assertFalse(body["desktop"], "no shell cookie means a browser")
        self.assertFalse(body["panelSettings"])

        status, body = self.get("/api/app/caps", headers={"Cookie": "tp_shell=shell-secret"})
        self.assertTrue(body["desktop"])

    def test_the_window_gets_its_token_locally(self):
        # Loopback only: this is how a window attached to an existing daemon
        # identifies itself instead of arriving as an anonymous browser.
        status, body = self.get("/api/app/shell-token")
        self.assertEqual(status, 200)
        self.assertEqual(body["token"], "shell-secret")

    def test_a_browser_cannot_touch_the_panel_settings(self):
        status, body = self.post("/api/app/settings", {"theme": "dark"})
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "desktop_only")
        self.assertIn("桌面", body["error"])

    def test_everything_else_is_still_operable_from_a_browser(self):
        # Device and tailnet work is ordinary operation, not reconfiguration.
        status, body = self.post("/api/local/prefs", {"shieldsUp": True})
        self.assertEqual(status, 200, body)

    def test_the_window_can(self):
        status, body = self.post("/api/app/settings", {"theme": "dark"},
                                 headers={"Cookie": "tp_shell=shell-secret"})
        self.assertEqual(status, 200, body)
