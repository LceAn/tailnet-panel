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
    def __init__(self, payload=None, path=None):
        super().__init__(path=path)
        self.payload = DEVICES if payload is None else payload
        self.calls = []

    def request(self, method, path, body=None, key=None):
        self.calls.append((method, path, body, key))
        return self.payload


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
        self.assertTrue(router["isExitNode"])
        self.assertTrue(mac["keyExpiryDisabled"])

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
        self.assertEqual(plane.calls[-1][1], "/device/d1/tags")
        self.assertEqual(plane.calls[-1][2], {"tags": ["tag:prod"]})

    def test_unknown_action(self):
        with self.assertRaises(ControlPlaneError):
            StubPlane().device_action("d1", "explode", {})

    def test_key_and_routes_payloads(self):
        plane = StubPlane()
        plane.device_action("d1", "key", {"keyExpiryDisabled": True})
        self.assertEqual(plane.calls[-1][2], {"keyExpiryDisabled": True})
        plane.device_action("d1", "routes",
                            {"routes": ["192.168.50.0/24"], "setExitNode": False})
        self.assertEqual(plane.calls[-1][2],
                         {"routes": ["192.168.50.0/24"], "setExitNode": False})

    def test_dns_subresource_routing(self):
        plane = StubPlane()
        plane.dns_set("nameservers", {"nameservers": ["1.1.1.1"]})
        self.assertTrue(plane.calls[-1][1].endswith("/dns/nameservers"))
        with self.assertRaises(ControlPlaneError):
            plane.dns_set("nope", {})

    def test_empty_acl_rejected(self):
        with self.assertRaises(ControlPlaneError):
            StubPlane().acl_put("   ")


if __name__ == "__main__":
    unittest.main()
