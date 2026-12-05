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
import urllib.error
import urllib.request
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
    def request(self, method: str, path: str, body: Optional[Dict[str, Any]] = None,
                key: Optional[str] = None) -> Any:
        token = (key or self.key).strip()
        if not token:
            raise ControlPlaneError("未配置 API Key", code="no_token", status=401,
                                    hint="在「账户管理」里粘贴 tskey-api-… 令牌。")

        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(API_ROOT + path, data=data, method=method)
        # Basic auth with an empty password is how Tailscale expects the token.
        credential = base64.b64encode((token + ":").encode()).decode()
        req.add_header("Authorization", "Basic " + credential)
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "tailnet-panel")
        if data is not None:
            req.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            hint = ""
            if exc.code == 401:
                hint = "令牌无效、已过期或被吊销，重新生成一个。"
            elif exc.code == 403:
                hint = "令牌权限不足：需要 devices:write / routes:write / dns / policy_file。"
            raise ControlPlaneError(detail or ("HTTP %d" % exc.code),
                                    code="api_http_%d" % exc.code,
                                    status=exc.code if 400 <= exc.code < 600 else 502,
                                    hint=hint)
        except Exception as exc:  # URLError, timeout, TLS, DNS
            raise ControlPlaneError("请求 api.tailscale.com 失败：%s" % exc,
                                    code="api_unreachable", status=502,
                                    hint="检查网络与代理设置。")

        if not raw.strip():
            return {}
        try:
            return json.loads(raw)
        except ValueError:
            return {"raw": raw}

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
    def devices(self) -> Dict[str, Any]:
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
                "advertisedRoutes": item.get("advertisedRoutes") or [],
                "enabledRoutes": item.get("enabledRoutes") or [],
                "isExitNode": bool(item.get("isExitNode")),
                "user": item.get("user") or "",
                "blocksIncoming": bool(item.get("blocksIncomingConnections")),
            })
        out.sort(key=lambda d: (d["hostname"] or d["name"]).lower())
        return {"devices": out, "count": len(out)}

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

    # -------------------------------------------------------------------- acl
    def acl_get(self) -> Any:
        return self.request("GET", "/tailnet/-/acl")

    def acl_put(self, text: str) -> Any:
        if not text.strip():
            raise ControlPlaneError("策略内容为空", code="bad_request", status=400)
        return self.request("POST", "/tailnet/-/acl", {"acl": text})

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
