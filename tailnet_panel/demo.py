"""Synthetic backends used by ``--demo``.

Two reasons this exists:

* People can try the UI before installing anything (and before trusting it).
* Screenshots and docs can be produced without leaking real hostnames, users,
  tailnet names or IP addresses.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from .errors import ControlPlaneError

DEMO_TAILNET = "demo-armadillo.ts.net"
DEMO_USER = "demo@example.com"


def _ago(**kwargs: float) -> str:
    seconds = kwargs.get("hours", 0) * 3600 + kwargs.get("minutes", 0) * 60
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))


def _future(days: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + days * 86400))


PEERS = [
    {"host": "studio-mac", "dns": "studio-mac." + DEMO_TAILNET, "ipv4": "100.101.1.11",
     "ipv6": "fd7a:115c:a1e0::1", "os": "macOS", "online": True, "direct": True,
     "curAddr": "203.0.113.18:41641", "relay": "", "rx": 91_234_567, "tx": 12_004_112,
     "exitOption": False, "tags": [], "keyExpiry": _future(240), "lastSeen": "",
     "active": True},
    {"host": "edge-router", "dns": "edge-router." + DEMO_TAILNET, "ipv4": "100.101.1.12",
     "ipv6": "fd7a:115c:a1e0::2", "os": "linux", "online": True, "direct": True,
     "curAddr": "192.0.2.44:41641", "relay": "", "rx": 7_991_002_233, "tx": 1_204_993_881,
     "exitOption": True, "exitNode": True, "tags": ["tag:router"], "keyExpiry": "",
     "lastSeen": "", "active": False},
    {"host": "lab-nuc", "dns": "lab-nuc." + DEMO_TAILNET, "ipv4": "100.101.1.13",
     "ipv6": "fd7a:115c:a1e0::3", "os": "linux", "online": True, "direct": False,
     "curAddr": "", "relay": "fra", "rx": 481_220_004, "tx": 98_120_333,
     "exitOption": False, "tags": ["tag:lab", "tag:prod"], "keyExpiry": _future(4),
     "lastSeen": "", "active": False},
    {"host": "build-runner", "dns": "build-runner." + DEMO_TAILNET, "ipv4": "100.101.1.14",
     "ipv6": "", "os": "linux", "online": True, "direct": False, "curAddr": "",
     "relay": "hkg", "rx": 55_001_119, "tx": 8_115_004, "exitOption": False,
     "tags": ["tag:ci"], "keyExpiry": _future(88), "lastSeen": "", "active": False},
    {"host": "pixel-8", "dns": "pixel-8." + DEMO_TAILNET, "ipv4": "100.101.1.15",
     "ipv6": "", "os": "android", "online": True, "direct": True,
     "curAddr": "198.51.100.9:52341", "relay": "", "rx": 22_480_001, "tx": 5_002_331,
     "exitOption": False, "tags": [], "keyExpiry": _future(19), "lastSeen": "",
     "active": False},
    {"host": "ipad-air", "dns": "ipad-air." + DEMO_TAILNET, "ipv4": "100.101.1.16",
     "ipv6": "", "os": "iOS", "online": False, "direct": False, "curAddr": "",
     "relay": "", "rx": 1_204_002, "tx": 401_119, "exitOption": False, "tags": [],
     "keyExpiry": _future(120), "lastSeen": _ago(hours=6), "active": False},
    {"host": "vps-tokyo", "dns": "vps-tokyo." + DEMO_TAILNET, "ipv4": "100.101.1.17",
     "ipv6": "fd7a:115c:a1e0::7", "os": "linux", "online": True, "direct": True,
     "curAddr": "192.0.2.91:41641", "relay": "", "rx": 310_004_881, "tx": 44_119_002,
     "exitOption": True, "tags": ["tag:server"], "keyExpiry": "",
     "lastSeen": "", "active": False},
    {"host": "old-laptop", "dns": "old-laptop." + DEMO_TAILNET, "ipv4": "100.101.1.18",
     "ipv6": "", "os": "windows", "online": False, "direct": False, "curAddr": "",
     "relay": "", "rx": 98_112, "tx": 12_004, "exitOption": False, "tags": [],
     "keyExpiry": _future(-3), "lastSeen": _ago(minutes=52), "active": False},
]

SELF = {"host": "workstation-01", "dns": "workstation-01." + DEMO_TAILNET,
        "ipv4": "100.101.1.10", "ipv6": "fd7a:115c:a1e0::a", "os": "windows",
        "relay": "hkg", "online": True, "user": DEMO_USER}

DEMO_DERP = [
    {"id": "hkg", "ms": 8.4, "region": "Hong Kong"},
    {"id": "sin", "ms": 38.2, "region": "Singapore"},
    {"id": "tok", "ms": 71.6, "region": "Tokyo"},
    {"id": "fra", "ms": 188.9, "region": "Frankfurt"},
    {"id": "sfo", "ms": 224.5, "region": "San Francisco"},
    {"id": "nyc", "ms": 251.1, "region": "New York"},
]

DEMO_FACTS = {
    "UDP": "true",
    "IPv4": "yes, 203.0.113.18:41641",
    "IPv6": "no",
    "MappingVariesByDestIP": "true",
    "PortMapping": "no",
    "CaptivePortal": "false",
    "Nearest DERP": "Hong Kong",
}


class DemoTailscale:
    """Drop-in stand-in for :class:`tailnet_panel.tailscale.Tailscale`."""

    demo = True

    def __init__(self) -> None:
        self.exe = "(demo)"
        self._prefs = {
            "acceptRoutes": True,
            "acceptDNS": True,
            "shieldsUp": False,
            "exitNode": "",
            "exitNodeAllowLAN": False,
            "hostname": "",
            "running": True,
            "ssh": False,
            "advertiseExitNode": False,
            "advertiseRoutes": [],
        }

    # interface parity -------------------------------------------------------
    def version(self) -> str:
        return "1.86.2-tdemo"

    def info(self) -> Dict[str, Any]:
        return {"exe": self.exe, "version": self.version()}

    def snapshot(self, force: bool = False) -> Dict[str, Any]:
        peers = [dict(p) for p in PEERS]
        for peer in peers:
            peer.setdefault("user", DEMO_USER)
            peer.setdefault("ssh", peer["os"] != "iOS")
        peers.sort(key=lambda p: (not p["online"], not p["active"], p["host"].lower()))
        return {
            "self": dict(SELF),
            "peers": peers,
            "tailnet": DEMO_TAILNET,
            "version": self.version(),
            "backendState": "Running",
            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    def netcheck(self) -> Dict[str, Any]:
        return {"ok": True, "fields": dict(DEMO_FACTS), "derp": [dict(d) for d in DEMO_DERP]}

    def prefs(self) -> Dict[str, Any]:
        return dict(self._prefs)

    def set_prefs(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        for key in ("acceptRoutes", "acceptDNS", "shieldsUp", "exitNodeAllowLAN", "ssh"):
            if key in patch:
                self._prefs[key] = bool(patch[key])
        if "exitNode" in patch:
            self._prefs["exitNode"] = str(patch["exitNode"] or "").strip()
        if "hostname" in patch:
            self._prefs["hostname"] = str(patch["hostname"]).strip()
        return self.prefs()

    def conn(self, action: str) -> Dict[str, Any]:
        self._prefs["running"] = action == "up"
        return self.prefs()

    def whois(self, ip: str) -> str:
        peer = next((p for p in PEERS if p["ipv4"] == ip), None)
        if not peer:
            return "no match for IP: %s" % ip
        return ("Machine:\n  Name: %s\n  ID: demo%d\n  Addresses: %s\n"
                "  OS: %s\n  Tags: %s\nUser:\n  LoginName: %s"
                % (peer["dns"], abs(hash(ip)) % 10000, peer["ipv4"], peer["os"],
                   ",".join(peer.get("tags") or []) or "-", DEMO_USER))

    def ping(self, ip: str) -> Dict[str, Any]:
        return {"ok": True, "lines": [
            "pong from %s (%s) via DERP(hkg) in 12ms" % ("studio-mac", ip),
            "pong from %s (%s) via DERP(hkg) in 11ms" % ("studio-mac", ip),
            "pong from %s (%s) via DERP(hkg) in 13ms" % ("studio-mac", ip),
        ]}

    def doctor(self) -> Dict[str, Any]:
        return {"exe": self.exe, "version": self.version(), "connected": True,
                "peers": len(PEERS), "online": sum(1 for p in PEERS if p["online"]),
                "tailnet": DEMO_TAILNET, "backendState": "Running"}


DEMO_DEVICES = [
    {"id": "demo-1", "name": "studio-mac." + DEMO_TAILNET, "hostname": "studio-mac",
     "os": "macOS", "ipv4": "100.101.1.11", "ipv6": "", "tags": [],
     "keyExpiryDisabled": False, "expires": _future(240), "authorized": True,
     "lastSeen": _ago(minutes=1), "created": _ago(hours=9000),
     "clientVersion": "1.86.2", "advertisedRoutes": [], "enabledRoutes": [],
     "isExitNode": False, "user": DEMO_USER, "blocksIncoming": False},
    {"id": "demo-2", "name": "edge-router." + DEMO_TAILNET, "hostname": "edge-router",
     "os": "linux", "ipv4": "100.101.1.12", "ipv6": "fd7a:115c:a1e0::2",
     "tags": ["tag:router"], "keyExpiryDisabled": True, "expires": "",
     "authorized": True, "lastSeen": _ago(minutes=2), "created": _ago(hours=14000),
     "clientVersion": "1.86.2", "advertisedRoutes": ["192.168.50.0/24", "0.0.0.0/0"],
     "enabledRoutes": ["192.168.50.0/24"], "isExitNode": True, "user": DEMO_USER,
     "blocksIncoming": False},
    {"id": "demo-3", "name": "lab-nuc." + DEMO_TAILNET, "hostname": "lab-nuc",
     "os": "linux", "ipv4": "100.101.1.13", "ipv6": "",
     "tags": ["tag:lab", "tag:prod"], "keyExpiryDisabled": False, "expires": _future(4),
     "authorized": True, "lastSeen": _ago(minutes=3), "created": _ago(hours=2000),
     "clientVersion": "1.86.2", "advertisedRoutes": [], "enabledRoutes": [],
     "isExitNode": False, "user": DEMO_USER, "blocksIncoming": True},
    {"id": "demo-4", "name": "build-runner." + DEMO_TAILNET, "hostname": "build-runner",
     "os": "linux", "ipv4": "100.101.1.14", "ipv6": "", "tags": ["tag:ci"],
     "keyExpiryDisabled": False, "expires": _future(88), "authorized": True,
     "lastSeen": _ago(minutes=4), "created": _ago(hours=1500),
     "clientVersion": "1.86.2", "advertisedRoutes": [], "enabledRoutes": [],
     "isExitNode": False, "user": DEMO_USER, "blocksIncoming": False},
    {"id": "demo-5", "name": "old-laptop." + DEMO_TAILNET, "hostname": "old-laptop",
     "os": "windows", "ipv4": "100.101.1.18", "ipv6": "", "tags": [],
     "keyExpiryDisabled": False, "expires": _future(-3), "authorized": True,
     "lastSeen": _ago(minutes=52), "created": _ago(hours=6000),
     "clientVersion": "1.74.0", "advertisedRoutes": [], "enabledRoutes": [],
     "isExitNode": False, "user": DEMO_USER, "blocksIncoming": False},
]

DEMO_DNS = {
    "nameservers": ["1.1.1.1", "8.8.8.8"],
    "searchPaths": ["corp.example.com"],
    "preferences": {"magicDNS": True},
}

DEMO_ACL = """// Demo policy — edits are accepted but discarded when the demo exits.
{
  "acls": [
    {"action": "accept", "src": ["autogroup:member"], "dst": ["*:*"]},
    {"action": "accept", "src": ["tag:ci"], "dst": ["tag:lab:22"]}
  ],
  "tagOwners": {
    "tag:router": ["autogroup:admin"],
    "tag:lab": ["autogroup:admin"],
    "tag:prod": ["autogroup:admin"],
    "tag:ci": ["autogroup:admin"]
  }
}
"""


class DemoControlPlane:
    """In-memory stand-in for :class:`tailnet_panel.controlplane.ControlPlane`."""

    demo = True

    def __init__(self) -> None:
        self._devices = [dict(d) for d in DEMO_DEVICES]
        self._dns = {k: (list(v) if isinstance(v, list) else dict(v))
                     for k, v in DEMO_DNS.items()}
        self._acl = DEMO_ACL
        self._configured = True

    # credentials ------------------------------------------------------------
    def configured(self) -> bool:
        return self._configured

    def tail(self) -> str:
        return "demo"

    def tailnet_name(self) -> str:
        return DEMO_TAILNET

    def install(self, token: str, tailnet: str = "") -> int:
        if not token.startswith("tskey-"):
            raise ControlPlaneError("API Key 应以 tskey- 开头", code="bad_request", status=400)
        self._configured = True
        return len(self._devices)

    def clear_token(self) -> None:
        self._configured = False

    # devices ----------------------------------------------------------------
    def devices(self) -> Dict[str, Any]:
        if not self._configured:
            raise ControlPlaneError("未配置 API Key", code="no_token", status=401)
        rows: List[Dict[str, Any]] = [dict(d) for d in self._devices]
        rows.sort(key=lambda d: (d.get("hostname") or d.get("name") or "").lower())
        return {"devices": rows, "count": len(rows)}

    def _find(self, device_id: str) -> Dict[str, Any]:
        for row in self._devices:
            if row["id"] == device_id:
                return row
        raise ControlPlaneError("设备不存在：%s" % device_id, code="not_found", status=404)

    def device_action(self, device_id: str, action: str,
                      body: Optional[Dict[str, Any]] = None) -> Any:
        body = body or {}
        row = self._find(device_id)
        if action == "name":
            row["hostname"] = str(body.get("name") or row["hostname"])
        elif action == "tags":
            row["tags"] = [str(t) for t in (body.get("tags") or [])]
        elif action == "key":
            row["keyExpiryDisabled"] = bool(body.get("keyExpiryDisabled"))
            if row["keyExpiryDisabled"]:
                row["expires"] = ""
        elif action == "routes":
            row["enabledRoutes"] = [str(r) for r in (body.get("routes") or [])]
            row["isExitNode"] = bool(body.get("setExitNode"))
        elif action == "authorized":
            row["authorized"] = bool(body.get("authorized"))
        else:
            raise ControlPlaneError("未知操作：%s" % action, code="bad_request", status=400)
        return {"ok": True}

    def device_delete(self, device_id: str) -> Any:
        self._devices = [d for d in self._devices if d["id"] != device_id]
        return {"ok": True}

    # acl / dns --------------------------------------------------------------
    def _etag(self) -> str:
        import hashlib
        return '"%s"' % hashlib.sha256(self._acl.encode("utf-8")).hexdigest()[:16]

    def acl_get(self) -> Any:
        return {"raw": self._acl, "etag": self._etag(), "format": "hujson"}

    def acl_validate(self, text: str) -> Any:
        if not text.strip():
            raise ControlPlaneError("策略内容为空", code="bad_request", status=400)
        if text.count("{") != text.count("}"):
            raise ControlPlaneError("策略括号不配对", code="invalid_policy", status=400,
                                    hint="策略没有通过校验，未写入任何东西。")
        return {"ok": True}

    def acl_put(self, text: str, etag: str = "") -> Any:
        self.acl_validate(text)
        if etag and etag != self._etag():
            raise ControlPlaneError("策略在编辑期间被改过（ETag 不匹配）", code="etag_mismatch",
                                    status=409, hint="重新载入后再保存。")
        self._acl = text
        return {"ok": True, "etag": self._etag()}

    def dns_get(self) -> Dict[str, Any]:
        return {
            "nameservers": list(self._dns["nameservers"]),
            "searchPaths": list(self._dns["searchPaths"]),
            "preferences": dict(self._dns["preferences"]),
        }

    def dns_set(self, sub: str, body: Dict[str, Any]) -> Any:
        if sub == "nameservers":
            self._dns["nameservers"] = list(body.get("nameservers") or [])
        elif sub == "searchpaths":
            self._dns["searchPaths"] = list(body.get("searchPaths") or [])
        elif sub == "preferences":
            self._dns["preferences"].update(
                {k: v for k, v in body.items() if k in ("magicDNS",)})
        else:
            raise ControlPlaneError("未知 DNS 项：%s" % sub, code="bad_request", status=400)
        return {"ok": True}
