"""Pure parsing helpers — these are what break first when Tailscale changes."""

import unittest

from tailnet_panel.tailscale import build_snapshot, parse_netcheck, parse_prefs

NETCHECK = """Report:
\t* UDP: true
\t* IPv4: yes, 203.0.113.7:41641
\t* IPv6: no, but OS has support
\t* MappingVariesByDestIP: true
\t* PortMapping:
\t* CaptivePortal: false
\t* Nearest DERP: Tokyo
\t* DERP latency:
\t\t- tok: 31.2 ms  (Tokyo)
\t\t- sfo: 210.4 ms (San Francisco)
\t\t- hkg: 8.4 ms   (Hong Kong)
"""

STATUS = {
    "Version": "1.86.2-t123abc",
    "BackendState": "Running",
    "User": {
        "1": {"ID": 1, "LoginName": "demo@example.com"},
    },
    "Self": {
        "HostName": "workstation-01",
        "DNSName": "workstation-01.demo.ts.net.",
        "TailscaleIPs": ["100.101.1.10", "fd7a:115c:a1e0::a"],
        "OS": "windows",
        "Online": True,
        "UserID": 1,
    },
    "Peer": {
        "p1": {
            "HostName": "router",
            "DNSName": "router.demo.ts.net.",
            "TailscaleIPs": ["100.101.1.12"],
            "OS": "linux",
            "Online": True,
            "Active": True,
            "CurAddr": "192.0.2.44:41641",
            "RxBytes": 100,
            "TxBytes": 50,
            "ExitNode": True,
            "ExitNodeOption": True,
            "Tags": ["tag:router"],
            "UserID": 1,
            "KeyExpiry": "2027-01-01T00:00:00Z",
            "Capabilities": ["https://tailscale.com/cap/ssh"],
        },
        "p2": {
            "HostName": "mac",
            "DNSName": "mac.demo.ts.net.",
            "TailscaleIPs": ["100.101.1.11"],
            "OS": "macOS",
            "Online": False,
            "Relay": "hkg",
            "LastSeen": "2026-12-05T10:00:00Z",
            "UserID": 1,
        },
    },
}


class NetcheckTests(unittest.TestCase):
    def test_fields_and_derp(self):
        parsed = parse_netcheck(NETCHECK)
        self.assertEqual(parsed["fields"]["UDP"], "true")
        self.assertEqual(parsed["fields"]["IPv4"], "yes, 203.0.113.7:41641")
        self.assertEqual(parsed["fields"]["Nearest DERP"], "Tokyo")
        self.assertEqual(parsed["fields"]["PortMapping"], "")
        self.assertEqual([d["id"] for d in parsed["derp"]], ["hkg", "tok", "sfo"])
        self.assertAlmostEqual(parsed["derp"][0]["ms"], 8.4)
        self.assertEqual(parsed["derp"][0]["region"], "Hong Kong")

    def test_empty_output_is_not_an_exception(self):
        parsed = parse_netcheck("")
        self.assertEqual(parsed["derp"], [])
        self.assertTrue(all(v == "" for v in parsed["fields"].values()))

    def test_only_report_section_counts(self):
        noisy = "Probe results:\n\t- xyz: 1.0 ms (Nowhere)\n" + NETCHECK
        ids = [d["id"] for d in parse_netcheck(noisy)["derp"]]
        self.assertNotIn("xyz", ids)


class SnapshotTests(unittest.TestCase):
    def test_header_and_self(self):
        snap = build_snapshot(STATUS)
        self.assertEqual(snap["tailnet"], "demo.ts.net")
        self.assertEqual(snap["version"], "1.86.2-t123abc")
        self.assertEqual(snap["self"]["ipv4"], "100.101.1.10")
        self.assertEqual(snap["self"]["ipv6"], "fd7a:115c:a1e0::a")
        self.assertEqual(snap["self"]["user"], "demo@example.com")

    def test_peers_sorted_online_first(self):
        snap = build_snapshot(STATUS)
        self.assertEqual([p["host"] for p in snap["peers"]], ["router", "mac"])

    def test_peer_normalisation(self):
        router = build_snapshot(STATUS)["peers"][0]
        self.assertTrue(router["direct"])
        self.assertTrue(router["exitNode"])
        self.assertTrue(router["ssh"])
        self.assertEqual(router["tags"], ["tag:router"])
        mac = build_snapshot(STATUS)["peers"][1]
        self.assertFalse(mac["direct"])
        self.assertEqual(mac["relay"], "hkg")
        self.assertEqual(mac["ipv4"], "100.101.1.11")
        self.assertEqual(mac["ipv6"], "")

    def test_missing_fields_do_not_crash(self):
        snap = build_snapshot({})
        self.assertEqual(snap["peers"], [])
        self.assertEqual(snap["tailnet"], "")
        self.assertEqual(snap["self"]["host"], "")


class PrefsTests(unittest.TestCase):
    def test_mapping(self):
        prefs = parse_prefs({
            "RouteAll": True,
            "CorpDNS": False,
            "ShieldsUp": True,
            "ExitNodeIP": "100.101.1.12",
            "ExitNodeAllowLANAccess": True,
            "Hostname": "my-host",
            "WantRunning": True,
            "LoggedOut": False,
            "RunSSH": True,
            "AdvertiseRoutes": ["192.168.50.0/24", "0.0.0.0/0"],
        })
        self.assertTrue(prefs["acceptRoutes"])
        self.assertFalse(prefs["acceptDNS"])
        self.assertTrue(prefs["shieldsUp"])
        self.assertEqual(prefs["exitNode"], "100.101.1.12")
        self.assertTrue(prefs["running"])
        self.assertTrue(prefs["advertiseExitNode"])

    def test_logged_out_is_not_running(self):
        prefs = parse_prefs({"WantRunning": True, "LoggedOut": True})
        self.assertFalse(prefs["running"])


if __name__ == "__main__":
    unittest.main()
