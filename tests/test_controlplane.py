"""Control-plane client: validation happens before any network call."""

import tempfile
import unittest
from pathlib import Path

from tailnet_panel.controlplane import ControlPlane
from tailnet_panel.errors import ControlPlaneError

DEVICES = {
    "devices": [
        {
            "id": "d1",
            "name": "router.demo.ts.net",
            "hostname": "router",
            "os": "linux",
            "addresses": ["100.101.1.12", "fd7a:115c:a1e0::2"],
            "tags": ["tag:router"],
            "keyExpiryDisabled": False,
            "expires": "2027-01-01T00:00:00Z",
            "authorized": True,
            "lastSeen": "2026-12-05T10:00:00Z",
            "advertisedRoutes": ["192.168.50.0/24"],
            "enabledRoutes": [],
            "isExitNode": True,
        },
        {
            "id": "d2",
            "name": "mac.demo.ts.net",
            "hostname": "mac",
            "os": "macOS",
            "addresses": ["100.101.1.11"],
            "tags": [],
            "keyExpiryDisabled": True,
            "authorized": False,
        },
    ]
}


class StubPlane(ControlPlane):
    """Records calls and hands back canned payloads, per path suffix."""

    def __init__(self, payload=None, path=None, headers=None, routes=None,
                 per_path=None):
        super().__init__(path=path)
        self.payload = DEVICES if payload is None else payload
        self.resp_headers = headers or {}
        self.routes_payload = routes
        self.per_path = per_path or {}
        self.calls = []

    def request(self, method, path, body=None, key=None, headers=None,
                content_type=None, want_headers=False):
        self.calls.append({
            "method": method, "path": path, "body": body, "key": key,
            "headers": headers or {}, "content_type": content_type,
        })
        payload = self.payload
        for suffix, value in self.per_path.items():
            if path.endswith(suffix) or suffix in path:
                payload = value
                break
        if self.routes_payload is not None and path.endswith("/routes"):
            payload = self.routes_payload
        if want_headers:
            return payload, self.resp_headers
        return payload


class AuthTests(unittest.TestCase):
    def test_no_token_is_rejected_locally(self):
        with tempfile.TemporaryDirectory() as tmp:
            plane = ControlPlane(path=str(Path(tmp) / "config.json"))
            self.assertFalse(plane.configured())
            with self.assertRaises(ControlPlaneError) as ctx:
                plane.request("GET", "/tailnet/-/devices")
            self.assertEqual(ctx.exception.code, "no_token")
            self.assertEqual(ctx.exception.status, 401)

    def test_install_persists_only_after_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            plane = StubPlane(path=str(cfg))
            count = plane.install("tskey-api-real", "demo.ts.net")
            self.assertEqual(count, 2)
            self.assertTrue(plane.configured())
            self.assertEqual(plane.tail(), "real")
            self.assertEqual(plane.tailnet_name(), "demo.ts.net")

    def test_failed_verification_does_not_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            plane = StubPlane(payload={"message": "bad token"}, path=str(cfg))
            with self.assertRaises(ControlPlaneError):
                plane.install("tskey-api-bogus")
            self.assertFalse(cfg.exists())

    def test_clear_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            plane = StubPlane(path=str(Path(tmp) / "config.json"))
            plane.save_token("tskey-api-x123")
            self.assertTrue(plane.configured())
            plane.clear_token()
            self.assertFalse(plane.configured())


class DeviceTests(unittest.TestCase):
    def test_devices_are_normalised_and_sorted(self):
        out = StubPlane().devices()
        self.assertEqual(out["count"], 2)
        mac, router = out["devices"]
        self.assertEqual(mac["hostname"], "mac")
        self.assertEqual(mac["ipv4"], "100.101.1.11")
        self.assertEqual(router["ipv6"], "fd7a:115c:a1e0::2")
        self.assertTrue(mac["keyExpiryDisabled"])

    def test_device_list_does_not_invent_route_state(self):
        """The list endpoint no longer reports routes; never fake them.

        Showing an exit-node or 待批准 badge from stale/absent data is worse
        than showing nothing, so route state is only filled in on request.
        """
        for device in StubPlane().devices()["devices"]:
            self.assertEqual(device["advertisedRoutes"], [])
            self.assertEqual(device["enabledRoutes"], [])
            self.assertFalse(device["isExitNode"])

    def test_with_routes_fills_in_advertised_and_enabled(self):
        plane = StubPlane(routes={"advertisedRoutes": ["10.0.0.0/8", "0.0.0.0/0"],
                                  "enabledRoutes": ["10.0.0.0/8"]})
        out = plane.devices(with_routes=True)
        device = out["devices"][0]
        self.assertEqual(device["enabledRoutes"], ["10.0.0.0/8"])
        # Exit routes are approved through setExitNode, not the routes list, so
        # they must not show up as "pending approval".
        self.assertEqual(device["pendingRoutes"], [])
        self.assertFalse(device["isExitNode"])
        route_calls = [c for c in plane.calls if c["path"].endswith("/routes")]
        self.assertEqual(len(route_calls), 2, "one lookup per device")

    def test_exit_node_is_derived_from_enabled_routes(self):
        plane = StubPlane(routes={"advertisedRoutes": ["0.0.0.0/0"],
                                  "enabledRoutes": ["0.0.0.0/0"]})
        self.assertTrue(plane.devices(with_routes=True)["devices"][0]["isExitNode"])

    def test_name_validation(self):
        plane = StubPlane()
        with self.assertRaises(ControlPlaneError):
            plane.device_action("d1", "name", {"name": "  "})
        with self.assertRaises(ControlPlaneError):
            plane.device_action("d1", "name", {"name": "x" * 64})

    def test_tag_must_be_prefixed(self):
        plane = StubPlane()
        with self.assertRaises(ControlPlaneError):
            plane.device_action("d1", "tags", {"tags": ["prod"]})
        plane.device_action("d1", "tags", {"tags": ["tag:prod"]})
        self.assertEqual(plane.calls[-1]["path"], "/device/d1/tags")
        self.assertEqual(plane.calls[-1]["body"], {"tags": ["tag:prod"]})

    def test_unknown_action(self):
        with self.assertRaises(ControlPlaneError):
            StubPlane().device_action("d1", "explode", {})

    def test_key_and_routes_payloads(self):
        plane = StubPlane()
        plane.device_action("d1", "key", {"keyExpiryDisabled": True})
        self.assertEqual(plane.calls[-1]["body"], {"keyExpiryDisabled": True})
        plane.device_action("d1", "routes",
                            {"routes": ["192.168.50.0/24"], "setExitNode": False})
        self.assertEqual(plane.calls[-1]["body"],
                         {"routes": ["192.168.50.0/24"], "setExitNode": False})

    def test_dns_subresource_routing(self):
        plane = StubPlane()
        plane.dns_set("nameservers", {"nameservers": ["1.1.1.1"]})
        self.assertTrue(plane.calls[-1]["path"].endswith("/dns/nameservers"))
        with self.assertRaises(ControlPlaneError):
            plane.dns_set("nope", {})

    def test_empty_acl_rejected(self):
        with self.assertRaises(ControlPlaneError):
            StubPlane().acl_put("   ")

class AclTests(unittest.TestCase):
    """The policy file is HuJSON and must be round-tripped verbatim."""

    HJSON = '{\n\t// 保留注释\n\t"acls": [{"action": "accept", "src": ["*"], "dst": ["*:*"]}]\n}\n'

    def test_get_asks_for_hujson_and_returns_etag(self):
        plane = StubPlane(payload={"raw": self.HJSON}, headers={"etag": '"abc"'})
        out = plane.acl_get()
        self.assertEqual(out["raw"], self.HJSON)
        self.assertEqual(out["etag"], '"abc"')
        self.assertEqual(plane.calls[-1]["headers"], {"Accept": "application/hujson"})

    def test_get_falls_back_to_json_body(self):
        out = StubPlane(payload={"acls": []}).acl_get()
        self.assertIn('"acls"', out["raw"])

    def test_validate_surfaces_message_sent_with_http_200(self):
        plane = StubPlane(payload={"message": 'action="nope" is not supported'})
        with self.assertRaises(ControlPlaneError) as ctx:
            plane.acl_validate(self.HJSON)
        self.assertEqual(ctx.exception.code, "invalid_policy")
        self.assertIn("nope", str(ctx.exception))

    def test_put_sends_raw_hujson_guarded_by_etag(self):
        plane = StubPlane(payload={}, headers={"etag": '"new"'})
        out = plane.acl_put(self.HJSON, '"old"')
        put = plane.calls[-1]
        self.assertEqual(put["method"], "POST")
        self.assertEqual(put["path"], "/tailnet/-/acl")
        self.assertIsInstance(put["body"], str, "must not be an {\"acl\": ...} envelope")
        self.assertEqual(put["headers"]["If-Match"], '"old"')
        self.assertEqual(out["etag"], '"new"')

    def test_put_validates_before_writing(self):
        plane = StubPlane(payload={"message": "boom"})
        with self.assertRaises(ControlPlaneError):
            plane.acl_put(self.HJSON, "")
        self.assertEqual([c["path"] for c in plane.calls], ["/tailnet/-/acl/validate"])

    def test_put_without_etag_is_unconditional(self):
        plane = StubPlane(payload={}, headers={})
        plane.acl_put(self.HJSON, "")
        self.assertEqual(plane.calls[-1]["headers"], {})


if __name__ == "__main__":
    unittest.main()
