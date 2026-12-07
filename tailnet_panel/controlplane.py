"""Client for the official Tailscale control-plane API (api.tailscale.com).

Only this module ever makes an outbound request, and only when the user has
pasted an API token. Tokens are sent as HTTP Basic credentials with an empty
password, exactly as documented at https://tailscale.com/api — they never leave
the machine otherwise, and the UI only ever sees the last four characters.

Tailnet scoping uses the ``-`` shorthand, which resolves to the tailnet that
owns the token, so the user never has to type their tailnet name.
"""

from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from .config import config_path, load_config, masked, save_config
from .errors import ControlPlaneError

API_ROOT = "https://api.tailscale.com/api/v2"
DEFAULT_TIMEOUT = 25.0

#: Paths that need no token; useful for tests.
KEY_PREFIX = "tskey-"


class ControlPlane:
    """Thin, dependency-free wrapper around the endpoints the panel needs."""

    def __init__(self, path: Optional[str] = None, timeout: float = DEFAULT_TIMEOUT) -> None:
        self.path = path
        self.timeout = timeout

    # ------------------------------------------------------------- credentials
    @property
    def config_file(self) -> Any:
        return config_path() if self.path is None else self.path

    def _read(self) -> Dict[str, Any]:
        return load_config(self.config_file)

    def _write(self, cfg: Dict[str, Any]) -> None:
        save_config(cfg, self.config_file)

    @property
    def key(self) -> str:
        return str(self._read().get("apiKey") or "").strip()

    def configured(self) -> bool:
        return bool(self.key)

    def tail(self) -> str:
        return masked(self.key)

    def tailnet_name(self) -> str:
        return str(self._read().get("tailnet") or "")

    def set_tailnet(self, name: str) -> None:
        cfg = self._read()
        cfg["tailnet"] = name
        self._write(cfg)

    def save_token(self, token: str) -> None:
        cfg = self._read()
        cfg["apiKey"] = token
        self._write(cfg)

    def clear_token(self) -> None:
        cfg = self._read()
        cfg.pop("apiKey", None)
        self._write(cfg)

    # ----------------------------------------------------------------- plumbing
    def request(self, method: str, path: str,
                body: Optional[Any] = None,
                key: Optional[str] = None,
                headers: Optional[Dict[str, str]] = None,
                content_type: Optional[str] = None,
                want_headers: bool = False) -> Any:
        """One call to the control-plane API.

        ``body`` may be a dict (encoded as JSON) or a raw ``str``/``bytes``
        payload. The latter is what the policy-file endpoints need: they accept
        HuJSON verbatim, so comments and formatting survive a round-trip.
        """
        token = (key or self.key).strip()
        if not token:
            raise ControlPlaneError("未配置 API Key", code="no_token", status=401,
                                    hint="在「账户管理」里粘贴 tskey-api-… 令牌。")

        data = None
        ctype = content_type
        if body is not None:
            if isinstance(body, bytes):
                data, ctype = body, ctype or "application/hujson"
            elif isinstance(body, str):
                data, ctype = body.encode("utf-8"), ctype or "application/hujson"
            else:
                data, ctype = json.dumps(body).encode("utf-8"), ctype or "application/json"

        req = urllib.request.Request(API_ROOT + path, data=data, method=method)
        # Basic auth with an empty password is how Tailscale expects the token.
        credential = base64.b64encode((token + ":").encode()).decode()
        req.add_header("Authorization", "Basic " + credential)
        req.add_header("Accept", headers.get("Accept", "application/json") if headers else "application/json")
        req.add_header("User-Agent", "tailnet-panel")
        if data is not None:
            req.add_header("Content-Type", ctype or "application/json")
        for name, value in (headers or {}).items():
            if name.lower() == "accept" or not value:
                continue
            req.add_header(name, value)

        resp_headers: Dict[str, str] = {}
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            try:
                message = json.loads(detail).get("message") or detail
            except Exception:  # noqa: BLE001 - non-JSON error bodies happen
                message = detail
            hint = ""
            if exc.code == 401:
                hint = "令牌无效、已过期或被吊销，重新生成一个。"
            elif exc.code == 403:
                hint = ("令牌权限不足：这次操作需要 devices:write / routes:write / "
                        "dns / policy_file 中的对应一项。")
            elif exc.code == 404:
                hint = "设备不存在或不在这个令牌可管理的 tailnet 内。"
            elif exc.code == 412:
                hint = "这里的东西在你编辑期间被改过了，先重新载入再保存。"
            raise ControlPlaneError(message or ("HTTP %d" % exc.code),
                                    code="api_http_%d" % exc.code,
                                    status=exc.code if 400 <= exc.code < 600 else 502,
                                    hint=hint)
        except Exception as exc:  # URLError, timeout, TLS, DNS
            raise ControlPlaneError("请求 api.tailscale.com 失败：%s" % exc,
                                    code="api_unreachable", status=502,
                                    hint="检查网络与代理设置。")

        if want_headers and not raw.strip():
            return {}, resp_headers
        if not raw.strip():
            return {}
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"raw": raw}
        return (payload, resp_headers) if want_headers else payload

    def verify(self, token: str) -> Dict[str, Any]:
        """Validate a token without persisting it. Returns the device payload."""
        payload = self.request("GET", "/tailnet/-/devices", key=token)
        if not isinstance(payload, dict) or "devices" not in payload:
            raise ControlPlaneError("令牌可用，但返回内容不是设备列表",
                                    code="api_bad_output", status=502)
        return payload

    def install(self, token: str, tailnet: str = "") -> int:
        """Persist a token after it has been proven to work."""
        payload = self.verify(token)
        cfg = self._read()
        cfg["apiKey"] = token
        if tailnet:
            cfg["tailnet"] = tailnet
        self._write(cfg)
        return len(payload.get("devices") or [])

    # ---------------------------------------------------------------- devices
    def devices(self, with_routes: bool = False) -> Dict[str, Any]:
        """List devices, optionally with per-device route state.

        The list endpoint stopped returning ``advertisedRoutes`` /
        ``enabledRoutes`` / ``isExitNode``, so anything that needs to know
        whether a subnet router is *approved* has to ask each device. That is
        one extra request per device, hence the opt-in flag and the small
        thread pool.
        """
        payload = self.request("GET", "/tailnet/-/devices")
        out: List[Dict[str, Any]] = []
        for item in payload.get("devices") or []:
            addrs = item.get("addresses") or []
            out.append({
                "id": item.get("id") or "",
                "name": (item.get("name") or "").rstrip("."),
                "hostname": item.get("hostname") or "",
                "os": item.get("os") or "",
                "ipv4": next((a for a in addrs if ":" not in a), ""),
                "ipv6": next((a for a in addrs if ":" in a), ""),
                "tags": item.get("tags") or [],
                "keyExpiryDisabled": bool(item.get("keyExpiryDisabled")),
                "expires": item.get("expires") or "",
                "authorized": bool(item.get("authorized", True)),
                "lastSeen": item.get("lastSeen") or "",
                "created": item.get("created") or "",
                "clientVersion": item.get("clientVersion") or "",
                "user": item.get("user") or "",
                "blocksIncoming": bool(item.get("blocksIncomingConnections")),
                "updateAvailable": bool(item.get("updateAvailable")),
                "connectedToControl": bool(item.get("connectedToControl", True)),
                # Deliberately not read from this payload: the list endpoint no
                # longer reports route state, and guessing it from a stale field
                # would put an "exit node" badge on the wrong device. Ask the
                # device when it matters (``with_routes``).
                "advertisedRoutes": [],
                "enabledRoutes": [],
                "isExitNode": False,
            })
        if with_routes and out:
            self._attach_routes(out)
        out.sort(key=lambda d: (d["hostname"] or d["name"]).lower())
        return {"devices": out, "count": len(out)}

    def _attach_routes(self, devices: List[Dict[str, Any]]) -> None:
        """Fill in route state for every device, tolerating individual failures."""
        def fetch(device: Dict[str, Any]) -> None:
            if not device.get("id"):
                return
            try:
                routes = self.request("GET", "/device/%s/routes" % device["id"])
            except ControlPlaneError:
                return
            advertised = [r for r in (routes.get("advertisedRoutes") or []) if r]
            enabled = [r for r in (routes.get("enabledRoutes") or []) if r]
            device["advertisedRoutes"] = advertised
            device["enabledRoutes"] = enabled
            device["isExitNode"] = any(r in ("0.0.0.0/0", "::/0") for r in enabled)
            device["pendingRoutes"] = [r for r in advertised
                                       if r not in enabled and r not in ("0.0.0.0/0", "::/0")]

        # One request per device, so the pool size is what decides the wall-clock
        # time here. Sixteen parallel calls keep a normal tailnet under one round
        # trip without hammering the API for very large ones.
        workers = min(16, max(4, len(devices)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(fetch, devices))

    def device_action(self, device_id: str, action: str,
                      body: Optional[Dict[str, Any]] = None) -> Any:
        body = body or {}
        base = "/device/%s" % device_id

        if action == "name":
            name = str(body.get("name") or "").strip()
            if not name:
                raise ControlPlaneError("名称不能为空", code="bad_request", status=400)
            if len(name) > 63:
                raise ControlPlaneError("名称过长（上限 63 字符）", code="bad_request", status=400)
            return self.request("POST", base + "/name", {"name": name})

        if action == "tags":
            tags = [str(t).strip() for t in (body.get("tags") or []) if str(t).strip()]
            for tag in tags:
                if not tag.startswith("tag:"):
                    raise ControlPlaneError("标签必须以 tag: 开头", code="bad_request", status=400)
            return self.request("POST", base + "/tags", {"tags": tags})

        if action == "key":
            return self.request("POST", base + "/key",
                                {"keyExpiryDisabled": bool(body.get("keyExpiryDisabled"))})

        if action == "routes":
            routes = [str(r).strip() for r in (body.get("routes") or []) if str(r).strip()]
            return self.request("POST", base + "/routes",
                                {"routes": routes, "setExitNode": bool(body.get("setExitNode"))})

        if action == "authorized":
            return self.request("POST", base + "/authorized",
                                {"authorized": bool(body.get("authorized"))})

        raise ControlPlaneError("未知操作：%s" % action, code="bad_request", status=400)

    def device_delete(self, device_id: str) -> Any:
        return self.request("DELETE", "/device/%s" % device_id)

    def device_detail(self, device_id: str) -> Dict[str, Any]:
        """One device, with the route and node-attribute views merged in.

        The detail endpoint carries the keys and TSN metadata; the two
        sub-resources add what the UI actually shows (approved routes, the
        client build, whether this node is a subnet router at all).
        """
        info = self.request("GET", "/device/%s" % device_id)
        routes: Dict[str, Any] = {}
        try:
            routes = self.request("GET", "/device/%s/routes" % device_id)
        except ControlPlaneError:
            pass
        attrs: Dict[str, Any] = {}
        try:
            attrs = self.request("GET", "/device/%s/attributes" % device_id)
        except ControlPlaneError:
            pass

        advertised = [r for r in (routes.get("advertisedRoutes") or []) if r]
        enabled = [r for r in (routes.get("enabledRoutes") or []) if r]
        addresses = info.get("addresses") or []
        return {
            "id": info.get("id") or device_id,
            "nodeId": info.get("nodeId") or "",
            "name": (info.get("name") or "").rstrip("."),
            "hostname": info.get("hostname") or "",
            "os": info.get("os") or "",
            "user": info.get("user") or "",
            "clientVersion": info.get("clientVersion") or "",
            "updateAvailable": bool(info.get("updateAvailable")),
            "created": info.get("created") or "",
            "lastSeen": info.get("lastSeen") or "",
            "expires": info.get("expires") or "",
            "keyExpiryDisabled": bool(info.get("keyExpiryDisabled")),
            "authorized": bool(info.get("authorized", True)),
            "isExternal": bool(info.get("isExternal")),
            "connectedToControl": bool(info.get("connectedToControl", True)),
            "blocksIncoming": bool(info.get("blocksIncomingConnections")),
            "tailnetLockError": info.get("tailnetLockError") or "",
            "ipv4": next((a for a in addresses if ":" not in a), ""),
            "ipv6": next((a for a in addresses if ":" in a), ""),
            "machineKey": info.get("machineKey") or "",
            "nodeKey": info.get("nodeKey") or "",
            "advertisedRoutes": advertised,
            "enabledRoutes": enabled,
            "pendingRoutes": [r for r in advertised if r not in enabled],
            "isExitNode": any(r in ("0.0.0.0/0", "::/0") for r in enabled),
            "attributes": (attrs.get("attributes") or {}) if isinstance(attrs, dict) else {},
        }

    # ------------------------------------------------------------ users & keys
    def users(self) -> Dict[str, Any]:
        payload = self.request("GET", "/tailnet/-/users?type=all")
        out = []
        for item in payload.get("users") or []:
            out.append({
                "id": item.get("id") or "",
                "displayName": item.get("displayName") or "",
                "loginName": item.get("loginName") or "",
                "avatar": item.get("profilePicUrl") or "",
                "role": item.get("role") or "member",
                "type": item.get("type") or "",
                "status": item.get("status") or "",
                "created": item.get("created") or "",
                "lastSeen": item.get("lastSeen") or "",
            })
        out.sort(key=lambda u: u["loginName"])
        return {"users": out, "count": len(out)}

    #: Descriptions reject punctuation upstream, so keep it boring.
    KEY_DESC_RE = re.compile(r"[^A-Za-z0-9 ._-]+")
    #: Upstream only accepts a fixed set of lifetimes.
    KEY_EXPIRY = (3600, 86400, 604800, 7776000)

    def keys(self) -> Dict[str, Any]:
        payload = self.request("GET", "/tailnet/-/keys?all=true")
        out = []
        for item in payload.get("keys") or []:
            out.append({
                "id": item.get("id") or "",
                "description": item.get("description") or "",
                "keyType": item.get("keyType") or "auth",
                "created": item.get("created") or "",
                "expires": item.get("expires") or "",
                "expirySeconds": item.get("expirySeconds") or 0,
                "scopes": item.get("scopes") or [],
                "userId": item.get("userId") or "",
                "revoked": bool(item.get("revoked")),
            })
        out.sort(key=lambda k: k["created"], reverse=True)
        return {"keys": out, "count": len(out)}

    def key_create(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Mint a new auth key.

        Returns the key material once — the API never shows it again, so the UI
        has to offer a copy button right away.
        """
        tags = [str(t).strip() for t in (body.get("tags") or []) if str(t).strip()]
        for tag in tags:
            if not tag.startswith("tag:"):
                raise ControlPlaneError("标签必须以 tag: 开头", code="bad_request", status=400)
        try:
            expiry = int(body.get("expirySeconds") or 7776000)
        except (TypeError, ValueError):
            raise ControlPlaneError("有效期不合法", code="bad_request", status=400)
        if expiry not in self.KEY_EXPIRY:
            raise ControlPlaneError("有效期只能是 1 小时 / 1 天 / 7 天 / 90 天",
                                    code="bad_request", status=400)
        description = self.KEY_DESC_RE.sub(" ", str(body.get("description") or "")).strip()[:50]

        payload = {
            "capabilities": {
                "devices": {
                    "create": {
                        "reusable": bool(body.get("reusable")),
                        "ephemeral": bool(body.get("ephemeral")),
                        "preauthorized": bool(body.get("preauthorized")),
                        "tags": tags,
                    }
                }
            },
            "expirySeconds": expiry,
        }
        if description:
            payload["description"] = description
        created = self.request("POST", "/tailnet/-/keys", payload)
        return {"ok": True, "key": created.get("key") or "",
                "id": created.get("id") or "", "expires": created.get("expires") or ""}

    def key_delete(self, key_id: str) -> Any:
        if not key_id:
            raise ControlPlaneError("缺少密钥 id", code="bad_request", status=400)
        return {"ok": True, "result": self.request("DELETE", "/tailnet/-/keys/%s" % key_id)}

    # ------------------------------------------------------- tailnet settings
    #: Only these are safe to flip from here. Everything else (external ACL
    #: management, route selection) has consequences the UI cannot explain.
    SETTINGS_WRITABLE = (
        "devicesApprovalOn",
        "devicesAutoUpdatesOn",
        "devicesKeyDurationDays",
        "httpsEnabled",
        "networkFlowLoggingOn",
        "postureIdentityCollectionOn",
        "usersApprovalOn",
    )

    def settings(self) -> Dict[str, Any]:
        return self.request("GET", "/tailnet/-/settings")

    def settings_update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        """Partial update. The endpoint only answers to PATCH, and rejects
        anything it does not recognise, so filter aggressively first."""
        clean: Dict[str, Any] = {}
        for key, value in (patch or {}).items():
            if key not in self.SETTINGS_WRITABLE:
                continue
            if key == "devicesKeyDurationDays":
                try:
                    days = int(value)
                except (TypeError, ValueError):
                    raise ControlPlaneError("密钥有效期必须是 1–180 之间的整数",
                                            code="bad_request", status=400)
                if not 1 <= days <= 180:
                    raise ControlPlaneError("密钥有效期只能是 1–180 天",
                                            code="bad_request", status=400)
                clean[key] = days
            else:
                clean[key] = bool(value)
        if not clean:
            raise ControlPlaneError("没有可更新的设置项", code="bad_request", status=400)
        self.request("PATCH", "/tailnet/-/settings", clean)
        return self.settings()

    def webhooks(self) -> Dict[str, Any]:
        payload = self.request("GET", "/tailnet/-/webhooks")
        return {"webhooks": payload.get("webhooks") or []}

    # -------------------------------------------------------------------- acl
    #: The policy file is HuJSON (JSON with comments). Ask for it verbatim so
    #: the editor round-trips the user's own formatting instead of a normalised
    #: blob that would silently drop every comment on save.
    ACL_ACCEPT = "application/hujson"

    def acl_get(self) -> Dict[str, Any]:
        payload, headers = self.request("GET", "/tailnet/-/acl",
                                        headers={"Accept": self.ACL_ACCEPT},
                                        want_headers=True)
        if isinstance(payload, dict) and "raw" in payload:
            raw = payload["raw"]
        else:
            raw = json.dumps(payload, indent=2, ensure_ascii=False)
        return {
            "raw": raw,
            "etag": headers.get("etag", ""),
            "format": "hujson",
            "tailnet": self.tailnet_name(),
        }

    def acl_validate(self, text: str) -> Dict[str, Any]:
        """Dry-run the policy. Never writes anything.

        Note: the upstream endpoint answers ``200`` even for an invalid policy
        and puts the reason in ``message``, so the status code alone is useless.
        """
        if not text.strip():
            raise ControlPlaneError("策略内容为空", code="bad_request", status=400)
        payload = self.request("POST", "/tailnet/-/acl/validate", text,
                               content_type=self.ACL_ACCEPT)
        if isinstance(payload, dict) and payload.get("message"):
            raise ControlPlaneError(str(payload["message"]), code="invalid_policy",
                                    status=400, hint="策略没有通过校验，未写入任何东西。")
        return {"ok": True}

    def acl_put(self, text: str, etag: str = "") -> Dict[str, Any]:
        """Replace the policy file. Raw HuJSON body, guarded by ``If-Match``.

        Tailscale rejects a bare ``{"acl": "..."}`` envelope, and without the
        ETag a concurrent edit by someone else in the admin console would be
        silently overwritten.
        """
        if not text.strip():
            raise ControlPlaneError("策略内容为空", code="bad_request", status=400)
        self.acl_validate(text)
        headers = {"If-Match": etag} if etag else {}
        payload, resp = self.request("POST", "/tailnet/-/acl", text,
                                     headers=headers,
                                     content_type=self.ACL_ACCEPT,
                                     want_headers=True)
        return {"ok": True, "etag": resp.get("etag", ""), "result": payload}

    PREVIEW_KINDS = ("user", "ipport")

    def acl_preview(self, text: str, kind: str = "user", target: str = "") -> Dict[str, Any]:
        """Ask the control plane which rules would match a given source.

        This is the one API that makes a policy editor honest: the draft policy
        goes up as the body (nothing is written) and the answer names the rule
        *lines* that allow the traffic, so the UI can jump to them.
        """
        if not text.strip():
            raise ControlPlaneError("策略内容为空", code="bad_request", status=400)
        if kind not in self.PREVIEW_KINDS:
            raise ControlPlaneError("type 只能是 user 或 ipport", code="bad_request", status=400)
        target = (target or "").strip()
        if not target:
            raise ControlPlaneError(
                "user 模式填登录邮箱；ipport 模式填 100.x.y.z:端口",
                code="bad_request", status=400)

        query = urllib.parse.urlencode({"type": kind, "previewFor": target})
        payload = self.request("POST", "/tailnet/-/acl/preview?" + query, text,
                               content_type=self.ACL_ACCEPT)
        matches = []
        for item in payload.get("matches") or []:
            matches.append({
                "users": item.get("users") or [],
                "ports": item.get("ports") or [],
                "lineNumber": item.get("lineNumber") or 0,
                "postures": item.get("postures") or [],
            })
        return {"ok": True, "matches": matches, "type": kind, "previewFor": target,
                "allowed": bool(matches)}

    # -------------------------------------------------------------------- dns
    def dns_get(self) -> Dict[str, Any]:
        return {
            "nameservers": self.request("GET", "/tailnet/-/dns/nameservers").get("nameservers", []),
            "searchPaths": self.request("GET", "/tailnet/-/dns/searchpaths").get("searchPaths", []),
            "preferences": self.request("GET", "/tailnet/-/dns/preferences"),
        }

    def dns_set(self, sub: str, body: Dict[str, Any]) -> Any:
        if sub == "nameservers":
            return self.request("POST", "/tailnet/-/dns/nameservers",
                                {"nameservers": body.get("nameservers") or []})
        if sub == "searchpaths":
            return self.request("POST", "/tailnet/-/dns/searchpaths",
                                {"searchPaths": body.get("searchPaths") or []})
        if sub == "preferences":
            payload = {k: v for k, v in body.items() if k in ("magicDNS",)}
            if not payload:
                raise ControlPlaneError("没有可更新的偏好项", code="bad_request", status=400)
            return self.request("POST", "/tailnet/-/dns/preferences", payload)
        raise ControlPlaneError("未知 DNS 项：%s" % sub, code="bad_request", status=400)
