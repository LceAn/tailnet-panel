"""Read and write access to the *local* ``tailscaled`` daemon.

Everything here goes through the ``tailscale`` CLI. That is deliberately less
elegant than talking to the LocalAPI socket/pipe directly: the LocalAPI is a
private, unstable interface, and binding to it is exactly why the existing
Windows GUI clients break whenever tailscaled ships a new build. The CLI only
calls documented subcommands, and works unprivileged for every command we use.

Functions prefixed ``parse_``/``build_`` are pure and covered by tests; the
``Tailscale`` class is the thin stateful wrapper used by the HTTP layer.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional

from .errors import TailscaleError

ENV_EXE = "TAILSCALE_EXE"

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

#: Seconds a snapshot is reused before re-shelling out to ``tailscale status``.
STATUS_TTL = 2.0
#: ``netcheck`` probes the network, so cache it longer.
NETCHECK_TTL = 120.0


def find_tailscale(explicit: Optional[str] = None) -> str:
    """Locate the ``tailscale`` executable.

    Order: explicit argument, ``$TAILSCALE_EXE``, well known install paths,
    then ``PATH``. Falls back to the bare name so ``run()`` raises a clear
    "not found" error instead of failing at import time.
    """
    for candidate in (explicit, os.environ.get(ENV_EXE)):
        if candidate and os.path.exists(candidate):
            return candidate

    paths: List[str] = []
    if os.name == "nt":
        for root in (os.environ.get("ProgramFiles"),
                     os.environ.get("ProgramFiles(x86)"),
                     os.environ.get("LOCALAPPDATA")):
            if root:
                paths.append(os.path.join(root, "Tailscale", "tailscale.exe"))
    else:
        paths += [
            "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
            "/opt/homebrew/bin/tailscale",
            "/usr/local/bin/tailscale",
            "/usr/bin/tailscale",
            "/snap/bin/tailscale",
        ]
    for path in paths:
        if os.path.exists(path):
            return path

    return shutil.which("tailscale") or "tailscale"


def _peer_ips(peer: Dict[str, Any]) -> tuple:
    ips = peer.get("TailscaleIPs") or []
    v4 = next((i for i in ips if ":" not in i), "")
    v6 = next((i for i in ips if ":" in i), "")
    return v4, v6


def norm_peer(peer: Dict[str, Any], users: Dict[Any, str]) -> Dict[str, Any]:
    """Flatten one entry of ``status --json`` into the shape the UI expects."""
    caps = peer.get("Capabilities") or []
    v4, v6 = _peer_ips(peer)
    return {
        "host": peer.get("HostName") or "",
        "dns": (peer.get("DNSName") or "").rstrip("."),
        "ipv4": v4,
        "ipv6": v6,
        "os": peer.get("OS") or "unknown",
        "online": bool(peer.get("Online")),
        "active": bool(peer.get("Active")),
        "lastSeen": peer.get("LastSeen") or "",
        "direct": bool(peer.get("CurAddr")),
        "curAddr": peer.get("CurAddr") or "",
        "relay": peer.get("Relay") or "",
        "rx": peer.get("RxBytes") or 0,
        "tx": peer.get("TxBytes") or 0,
        "exitNode": bool(peer.get("ExitNode")),
        "exitOption": bool(peer.get("ExitNodeOption")),
        "tags": peer.get("Tags") or [],
        "user": users.get(peer.get("UserID"), ""),
        "ssh": any("cap/ssh" in cap for cap in caps),
        "keyExpiry": peer.get("KeyExpiry") or "",
    }


def build_snapshot(data: Dict[str, Any]) -> Dict[str, Any]:
    """Turn the raw ``tailscale status --json`` document into an API payload."""
    users: Dict[Any, str] = {}
    for user in (data.get("User") or {}).values():
        if user.get("ID"):
            users[user["ID"]] = user.get("LoginName") or user.get("DisplayName") or ""

    self_peer = data.get("Self") or {}
    peers = [norm_peer(p, users) for p in (data.get("Peer") or {}).values()]
    peers.sort(key=lambda p: (not p["online"], not p["active"], p["host"].lower()))

    self_dns = (self_peer.get("DNSName") or "").rstrip(".")
    tailnet = self_dns.split(".", 1)[1] if "." in self_dns else ""
    self_v4, self_v6 = _peer_ips(self_peer)

    return {
        "self": {
            "host": self_peer.get("HostName") or "",
            "dns": self_dns,
            "ipv4": self_v4,
            "ipv6": self_v6,
            "os": self_peer.get("OS") or "",
            "relay": self_peer.get("Relay") or "",
            "online": bool(self_peer.get("Online")),
            "user": users.get(self_peer.get("UserID"), ""),
        },
        "peers": peers,
        "tailnet": tailnet,
        "version": data.get("Version") or "",
        "backendState": data.get("BackendState") or "",
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def parse_prefs(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise ``tailscale debug prefs`` into the panel's boolean vocabulary."""
    routes = raw.get("AdvertiseRoutes") or []
    return {
        "acceptRoutes": bool(raw.get("RouteAll")),
        "acceptDNS": bool(raw.get("CorpDNS")),
        "shieldsUp": bool(raw.get("ShieldsUp")),
        "exitNode": raw.get("ExitNodeIP") or "",
        "exitNodeAllowLAN": bool(raw.get("ExitNodeAllowLANAccess")),
        "hostname": raw.get("Hostname") or "",
        "running": bool(raw.get("WantRunning")) and not raw.get("LoggedOut"),
        "ssh": bool(raw.get("RunSSH")),
        "autoUpdate": bool(raw.get("AutoUpdate")),
        "advertiseExitNode": any(r in ("0.0.0.0/0", "::/0") for r in routes),
        "advertiseRoutes": [r for r in routes if r not in ("0.0.0.0/0", "::/0")],
        "advertiseTags": raw.get("AdvertiseTags") or [],
    }


DERP_LINE = re.compile(r"^([\w.-]+):\s*([\d.]+)\s*ms\s*(?:\((.+)\))?")


def parse_netcheck(text: str) -> Dict[str, Any]:
    """Parse the ``Report:`` block of ``tailscale netcheck``.

    Layout::

        Report:
            * UDP: true
            * IPv4: yes, 203.0.113.7:41641
            * Nearest DERP: Tokyo
            * DERP latency:
                - tok: 31.2 ms  (Tokyo)
    """
    fields: Dict[str, str] = {}
    derp: List[Dict[str, Any]] = []
    in_report = False

    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("Report:"):
            in_report = True
            continue
        if not in_report:
            continue
        if line.startswith("*"):
            body = line[1:].strip()
            if ":" in body:
                key, value = body.split(":", 1)
                fields[key.strip()] = value.strip()
        elif line.startswith("-"):
            match = DERP_LINE.match(line[1:].strip())
            if match:
                derp.append({
                    "id": match.group(1),
                    "ms": float(match.group(2)),
                    "region": (match.group(3) or "").strip(),
                })

    derp.sort(key=lambda item: item["ms"])
    keep = ("UDP", "IPv4", "IPv6", "MappingVariesByDestIP", "PortMapping",
            "CaptivePortal", "Nearest DERP")
    return {"fields": {k: fields.get(k, "") for k in keep}, "derp": derp}


class Tailscale:
    """Stateful facade over the local ``tailscale`` binary.

    One instance is shared by the HTTP server; caches are guarded by a lock
    because requests are handled on multiple threads.
    """

    def __init__(self, exe: Optional[str] = None) -> None:
        self.exe = find_tailscale(exe)
        self._lock = threading.Lock()
        self._nc_lock = threading.Lock()
        self._status: Optional[Dict[str, Any]] = None
        self._status_at = 0.0
        self._netcheck: Optional[Dict[str, Any]] = None
        self._netcheck_at = 0.0

    # ---------------------------------------------------------------- helpers
    def run(self, args: List[str], timeout: float = 20.0) -> subprocess.CompletedProcess:
        # stdin is left as DEVNULL on purpose: a windowed (no console) build has
        # invalid std handles, and inheriting one makes some console programs exit
        # non-zero with no output at all — which the panel then reports as
        # "tailscale 未连接" while the CLI works fine in a terminal.
        kwargs: Dict[str, Any] = dict(capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", timeout=timeout,
                                      stdin=subprocess.DEVNULL)
        if os.name == "nt":
            kwargs["creationflags"] = CREATE_NO_WINDOW
        try:
            return subprocess.run([self.exe] + args, **kwargs)
        except FileNotFoundError:
            raise TailscaleError(
                "找不到 tailscale 可执行文件",
                code="tailscale_not_found",
                hint="请先安装 Tailscale 客户端，或用 --tailscale 指定路径。",
            )
        except subprocess.TimeoutExpired:
            raise TailscaleError(
                "%s 超时（%.0fs）" % (" ".join(args), timeout),
                code="tailscale_timeout",
                hint="本机 tailscaled 可能无响应，检查它的服务状态。",
            )
        except OSError as exc:
            raise TailscaleError(
                "无法执行 tailscale：%s" % exc,
                code="tailscale_not_found",
                hint="确认路径正确，并且当前用户有执行权限。",
            )

    def _must(self, args: List[str], timeout: float = 20.0) -> str:
        result = self.run(args, timeout=timeout)
        if result.returncode != 0:
            message = (result.stderr or result.stdout or "").strip()
            raise TailscaleError(message[:800] or ("tailscale %s 失败" % " ".join(args)),
                                code="tailscale_failed")
        return result.stdout or ""

    # ------------------------------------------------------------- versioning
    def version(self) -> str:
        try:
            out = self._must(["version"], timeout=10.0)
        except TailscaleError:
            return ""
        return (out.strip().splitlines() or [""])[0].strip()

    def info(self) -> Dict[str, Any]:
        return {"exe": self.exe, "version": self.version()}

    # ----------------------------------------------------------------- status
    def snapshot(self, force: bool = False) -> Dict[str, Any]:
        with self._lock:
            fresh = self._status is not None and time.time() - self._status_at < STATUS_TTL
            if fresh and not force:
                return self._status  # type: ignore[return-value]

            # Run outside the cache check so parallel requests coalesce on the
            # lock instead of each spawning a process.
            # One retry on purpose: on Windows the CLI occasionally exits 1 with
            # no output at all when it is spawned from a process without a console
            # (antivirus interception, a half-started tailscaled). A silent exit
            # is not evidence that Tailscale is down.
            result = self.run(["status", "--json"], timeout=25.0)
            if result.returncode != 0:
                time.sleep(0.4)
                retry = self.run(["status", "--json"], timeout=25.0)
                if retry.returncode == 0:
                    result = retry
            if result.returncode != 0:
                message = (result.stderr or result.stdout or "").strip()
                raise TailscaleError(
                    message[:800] or "读取 tailscale 状态失败（退出码 %d）" % result.returncode,
                    code="tailscale_not_connected",
                    hint="确认 Tailscale 已登录并正在运行。")
            try:
                data = json.loads(result.stdout or "{}")
            except ValueError:
                raise TailscaleError("tailscale status 返回的不是合法 JSON",
                                     code="tailscale_bad_output")

            payload = build_snapshot(data)
            if payload["backendState"] in ("NeedsLogin", "Stopped", "NoState"):
                raise TailscaleError(
                    "Tailscale 当前状态为 %s" % payload["backendState"],
                    code="tailscale_not_connected",
                    hint="在终端运行 tailscale up 完成登录后再刷新。",
                )
            self._status, self._status_at = payload, time.time()
            return payload

    # --------------------------------------------------------------- netcheck
    def netcheck(self) -> Dict[str, Any]:
        with self._lock:
            if self._netcheck is not None and time.time() - self._netcheck_at < NETCHECK_TTL:
                return self._netcheck

        with self._nc_lock:
            if self._netcheck is not None and time.time() - self._netcheck_at < NETCHECK_TTL:
                return self._netcheck
            result = self.run(["netcheck"], timeout=60.0)
            out = parse_netcheck(result.stdout or "")
            out["ok"] = result.returncode == 0 and bool(out["derp"] or out["fields"])
            if not out["ok"]:
                out["error"] = ((result.stderr or "") + (result.stdout or "")).strip()[-400:]
            with self._lock:
                self._netcheck, self._netcheck_at = out, time.time()
            return out

    # ------------------------------------------------------------------ prefs
    def prefs(self) -> Dict[str, Any]:
        raw = self._must(["debug", "prefs"], timeout=15.0)
        try:
            return parse_prefs(json.loads(raw or "{}"))
        except ValueError:
            raise TailscaleError("tailscale debug prefs 返回的不是合法 JSON",
                                 code="tailscale_bad_output")

    def set_prefs(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        args = ["set"]
        flags = (
            ("acceptRoutes", "--accept-routes"),
            ("acceptDNS", "--accept-dns"),
            ("shieldsUp", "--shields-up"),
            ("exitNodeAllowLAN", "--exit-node-allow-lan-access"),
            ("ssh", "--ssh"),
            ("autoUpdate", "--auto-update"),
            ("advertiseExitNode", "--advertise-exit-node"),
        )
        for key, flag in flags:
            if key in patch:
                args.append("%s=%s" % (flag, "true" if patch[key] else "false"))
        if "exitNode" in patch:
            args.append("--exit-node=" + str(patch["exitNode"] or "").strip())
        if "hostname" in patch:
            hostname = str(patch["hostname"]).strip()
            if hostname:
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,62}", hostname):
                    raise TailscaleError("主机名只能包含字母、数字、点与连字符",
                                         code="bad_request", status=400)
                args.append("--hostname=" + hostname)
        if "advertiseRoutes" in patch:
            routes = patch["advertiseRoutes"] or []
            if isinstance(routes, str):
                routes = [r for r in routes.replace(" ", "").split(",") if r]
            clean = [str(r).strip() for r in routes if str(r).strip()]
            for cidr in clean:
                try:
                    ipaddress.ip_network(cidr, strict=False)
                except ValueError:
                    raise TailscaleError(
                        "「%s」不是合法的网段，应形如 192.168.1.0/24" % cidr,
                        code="bad_request", status=400)
            # An empty list must clear the advertisement, which the CLI spells
            # as --advertise-routes= (an empty value), not by omitting the flag.
            args.append("--advertise-routes=" + ",".join(clean))

        if len(args) == 1:
            return self.prefs()
        result = self.run(args, timeout=45.0)
        if result.returncode != 0:
            raise TailscaleError((result.stderr or result.stdout or "").strip()[:800]
                                 or "写入本机偏好失败", code="tailscale_failed")
        with self._lock:
            self._status = None
        return self.prefs()

    def conn(self, action: str) -> Dict[str, Any]:
        result = self.run([action], timeout=45.0)
        if result.returncode != 0:
            raise TailscaleError((result.stderr or result.stdout or "").strip()[:800]
                                 or ("tailscale %s 失败" % action), code="tailscale_failed")
        with self._lock:
            self._status = None
        return self.prefs()

    # ------------------------------------------------------------- diagnostics
    def whois(self, ip: str) -> str:
        result = self.run(["whois", ip], timeout=15.0)
        text = ((result.stdout or "") + (result.stderr or "")).strip()
        if result.returncode != 0 and not text:
            raise TailscaleError("whois 查询失败", code="tailscale_failed")
        return text

    def ping(self, ip: str) -> Dict[str, Any]:
        try:
            result = self.run(["ping", "-c", "3", "--timeout", "3s", ip], timeout=25.0)
        except TailscaleError as exc:
            if exc.code == "tailscale_timeout":
                return {"ok": False, "lines": ["探测超时"]}
            raise
        out = (result.stdout or "") + (result.stderr or "")
        lines = [line for line in out.strip().splitlines() if line.strip()]
        return {"ok": result.returncode == 0, "lines": lines[:6]}

    # ------------------------------------------------------------------- misc
    def doctor(self) -> Dict[str, Any]:
        """Cheap self-check used by ``--check`` and ``/api/health``."""
        report: Dict[str, Any] = {"exe": self.exe, "version": self.version(),
                                  "connected": False, "peers": 0}
        try:
            snap = self.snapshot(force=True)
            report.update({
                "connected": True,
                "peers": len(snap["peers"]),
                "online": sum(1 for p in snap["peers"] if p["online"]),
                "tailnet": snap["tailnet"],
                "backendState": snap["backendState"],
            })
        except TailscaleError as exc:
            report.update({"connected": False, "error": exc.message, "hint": exc.hint})
        return report


def platform_label() -> str:
    if os.name == "nt":
        return "Windows"
    if sys.platform == "darwin":
        return "macOS"
    return "Linux"
