"""A scoped MCP server, so other tools never need the Tailscale API key.

The panel already holds a token that can delete devices. Handing that token to
every agent or CLI that wants to look at the tailnet is the wrong trade: it is
all-or-nothing, it is not revocable per client, and it leaves no trace of who
did what. This module exposes the panel itself over MCP instead:

* a client gets a **panel token** (``tnpmcp_…``), created in the UI, shown once,
  stored as a SHA-256 hash, revocable on its own;
* every token carries **scopes** — ``read``, ``devices:write``,
  ``devices:delete``, ``policy:write``, ``dns:write`` — and ``tools/list`` only
  advertises the tools a token may actually call, so an agent cannot even see
  what it is not allowed to do;
* each call is written to the audit log with the token's name, so "which client
  renamed this device" has an answer.

Transport is MCP "streamable HTTP" in its stateless form: one POST of JSON-RPC
to ``/mcp``, one JSON response. No SSE stream, no session id — a local tool that
makes three calls a minute does not need either, and statelessness keeps the
whole thing inside the panel's existing threaded server.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from . import guard as guard_mod
from .config import config_path, save_config
from .errors import PanelError

TOKEN_PREFIX = "tnpmcp_"
FILE_NAME = "mcp.json"
PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_NAME = 40
DEVICE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

#: Scope id -> what it unlocks. The order is the order the UI lists them in.
SCOPES: Tuple[Dict[str, str], ...] = (
    {"id": "read", "label": "读取",
     "desc": "查看状态、设备清单、DNS、访问策略，以及 whois 查询"},
    {"id": "devices:write", "label": "修改设备",
     "desc": "改名、改标签、批准设备、开关密钥过期、批准路由"},
    {"id": "devices:delete", "label": "移除设备",
     "desc": "把设备从 tailnet 里删掉，无法撤销"},
    {"id": "policy:write", "label": "修改访问策略",
     "desc": "写入 ACL 策略文件"},
    {"id": "dns:write", "label": "修改 DNS",
     "desc": "改 MagicDNS、域名服务器、搜索域"},
)
SCOPE_IDS = tuple(scope["id"] for scope in SCOPES)

DNS_SUBS = ("preferences", "nameservers", "searchpaths")


def default_path() -> Path:
    return config_path().parent / FILE_NAME


# --------------------------------------------------------------------- tokens
def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _stamp() -> str:
    return datetime.now().isoformat(timespec="seconds")


class TokenStore:
    """Panel-issued MCP tokens, hashed on disk.

    ``path=None`` keeps them in memory (tests, and a demo instance that should
    not leave credentials behind). A secret is returned exactly once, by
    :meth:`create`; nothing can read it back afterwards.
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = Path(path) if path is not None else None
        self._lock = threading.Lock()
        self._tokens: List[Dict[str, Any]] = self._load()

    # ------------------------------------------------------------------ store
    def _load(self) -> List[Dict[str, Any]]:
        if self._path is None:
            return []
        try:
            with self._path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return []
        items = data.get("tokens") if isinstance(data, dict) else None
        out: List[Dict[str, Any]] = []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            if not item.get("hash") or not item.get("id"):
                continue
            out.append({
                "id": str(item["id"]),
                "name": str(item.get("name") or "未命名")[:MAX_NAME],
                "prefix": str(item.get("prefix") or ""),
                "hash": str(item["hash"]),
                "scopes": [s for s in (item.get("scopes") or []) if s in SCOPE_IDS],
                # "" means the token reaches the panel's own tools; anything
                # else names a hub profile (see ``hub.py``). The two live in
                # one token file on purpose: one list to audit, one place to
                # revoke, one thing to understand.
                "profile": str(item.get("profile") or "")[:40],
                "created": str(item.get("created") or ""),
                "lastUsed": str(item.get("lastUsed") or ""),
                "calls": int(item.get("calls") or 0),
            })
        return out

    def _save(self) -> None:
        if self._path is None:
            return
        save_config({"version": 1, "tokens": self._tokens}, self._path)

    @property
    def path(self) -> str:
        return str(self._path) if self._path else ""

    # ------------------------------------------------------------------ reads
    def list(self) -> List[Dict[str, Any]]:
        """Public view: never includes the hash."""
        with self._lock:
            return [self._public(item) for item in self._tokens]

    @staticmethod
    def _public(item: Dict[str, Any]) -> Dict[str, Any]:
        return {key: item[key] for key in
                ("id", "name", "prefix", "scopes", "profile",
                 "created", "lastUsed", "calls")}

    def count(self) -> int:
        with self._lock:
            return len(self._tokens)

    def verify(self, secret: str) -> Optional[Dict[str, Any]]:
        """Return the token entry for a presented secret, or None."""
        secret = (secret or "").strip()
        if not secret.startswith(TOKEN_PREFIX):
            return None
        digest = _hash(secret)
        with self._lock:
            for item in self._tokens:
                if hmac.compare_digest(item["hash"], digest):
                    return dict(item)
        return None

    def touch(self, token_id: str) -> None:
        """Bump last-used metadata. Cheap: the file holds a handful of tokens."""
        with self._lock:
            for item in self._tokens:
                if item["id"] == token_id:
                    item["lastUsed"] = _stamp()
                    item["calls"] = int(item.get("calls") or 0) + 1
                    self._save()
                    return

    # ------------------------------------------------------------------ write
    def create(self, name: str, scopes: List[str],
               profile: str = "") -> Tuple[Dict[str, Any], str]:
        """Mint a token. ``profile`` makes it a hub token instead of a panel one.

        A hub token needs no panel scopes — its reach is decided by the profile
        it is bound to, one layer down. Requiring scopes there would be a second
        permission system that means nothing.
        """
        name = (name or "").strip()[:MAX_NAME]
        if not name:
            raise PanelError("令牌名称不能为空", code="bad_request", status=400)
        profile = (profile or "").strip()[:40]
        wanted = [s for s in scopes if s in SCOPE_IDS]
        wanted = list(dict.fromkeys(wanted))
        if not wanted and not profile:
            raise PanelError("至少选择一个权限，或指定一个 Profile", code="bad_request", status=400)
        secret = TOKEN_PREFIX + secrets.token_urlsafe(24)
        entry = {
            "id": "mt_" + secrets.token_hex(6),
            "name": name,
            "prefix": secret[:14],
            "hash": _hash(secret),
            "scopes": [] if profile else wanted,
            "profile": profile,
            "created": _stamp(),
            "lastUsed": "",
            "calls": 0,
        }
        with self._lock:
            self._tokens.append(entry)
            self._save()
        return self._public(entry), secret

    def revoke(self, token_id: str) -> bool:
        with self._lock:
            before = len(self._tokens)
            self._tokens = [item for item in self._tokens if item["id"] != token_id]
            changed = len(self._tokens) != before
            if changed:
                self._save()
        return changed


# ---------------------------------------------------------------------- tools
class ToolError(PanelError):
    code = "tool_error"
    status = 400


def _arg_str(args: Dict[str, Any], key: str, *, required: bool = True,
             limit: int = 200) -> str:
    value = args.get(key)
    if value is None or value == "":
        if required:
            raise ToolError("缺少参数 %s" % key, code="bad_request")
        return ""
    text = str(value).strip()
    if len(text) > limit:
        raise ToolError("参数 %s 过长" % key, code="bad_request")
    return text


def _arg_bool(args: Dict[str, Any], key: str, default: bool = False) -> bool:
    value = args.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _arg_list(args: Dict[str, Any], key: str) -> List[str]:
    value = args.get(key)
    if value is None:
        return []
    if isinstance(value, str):
        value = [part.strip() for part in value.replace(",", " ").split()]
    if not isinstance(value, list):
        raise ToolError("参数 %s 必须是字符串数组" % key, code="bad_request")
    return [str(item).strip() for item in value if str(item).strip()]


def _device_id(args: Dict[str, Any]) -> str:
    device_id = _arg_str(args, "id", limit=64)
    if not DEVICE_ID_RE.fullmatch(device_id):
        raise ToolError("id 不合法", code="bad_request")
    return device_id


def _devices(runtime: Any, args: Dict[str, Any]) -> Any:
    return runtime.cp.devices(with_routes=_arg_bool(args, "routes"))


def _device(runtime: Any, args: Dict[str, Any]) -> Any:
    return runtime.cp.device_detail(_device_id(args))


def _status(runtime: Any, args: Dict[str, Any]) -> Any:
    return runtime.backend.snapshot()


def _update_device(runtime: Any, args: Dict[str, Any]) -> Any:
    device_id = _device_id(args)
    action = _arg_str(args, "action", limit=24)
    if action == "name":
        return runtime.cp.device_action(device_id, "name", {"name": _arg_str(args, "name", limit=63)})
    if action == "tags":
        tags = _arg_list(args, "tags")
        if any(not tag.startswith("tag:") for tag in tags):
            raise ToolError("标签必须以 tag: 开头", code="bad_request")
        return runtime.cp.device_action(device_id, "tags", {"tags": tags})
    if action == "authorized":
        return runtime.cp.device_action(device_id, "authorized",
                                        {"authorized": _arg_bool(args, "authorized", True)})
    if action == "key":
        return runtime.cp.device_action(device_id, "key",
                                        {"keyExpiryDisabled": _arg_bool(args, "keyExpiryDisabled")})
    if action == "routes":
        return runtime.cp.device_action(device_id, "routes",
                                        {"routes": _arg_list(args, "routes"),
                                         "setExitNode": _arg_bool(args, "setExitNode")})
    raise ToolError("action 只能是 name / tags / authorized / key / routes",
                    code="bad_request")


def _delete_device(runtime: Any, args: Dict[str, Any]) -> Any:
    return runtime.cp.device_delete(_device_id(args))


def _get_acl(runtime: Any, args: Dict[str, Any]) -> Any:
    return runtime.cp.acl_get()


def _set_acl(runtime: Any, args: Dict[str, Any]) -> Any:
    text = _arg_str(args, "acl", limit=512 * 1024)
    return runtime.cp.acl_put(text, _arg_str(args, "etag", required=False, limit=128))


def _get_dns(runtime: Any, args: Dict[str, Any]) -> Any:
    return runtime.cp.dns_get()


def _set_dns(runtime: Any, args: Dict[str, Any]) -> Any:
    sub = _arg_str(args, "sub", limit=24) or "preferences"
    if sub not in DNS_SUBS:
        raise ToolError("sub 只能是 %s" % " / ".join(DNS_SUBS), code="bad_request")
    body = args.get("body")
    if not isinstance(body, dict):
        raise ToolError("body 必须是对象", code="bad_request")
    return runtime.cp.dns_set(sub, body)


def _whois(runtime: Any, args: Dict[str, Any]) -> Any:
    import ipaddress

    ip = _arg_str(args, "ip", limit=45)
    try:
        ipaddress.ip_address(ip)
    except ValueError:
        raise ToolError("ip 不合法", code="bad_request")
    return {"ip": ip, "text": runtime.backend.whois(ip)}


def _schema(properties: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required,
            "additionalProperties": False}


_EMPTY = _schema({}, [])


def _approval_status(runtime: Any, args: Dict[str, Any]) -> Any:
    store = getattr(runtime, "guard", None)
    if store is None:
        raise ToolError("这个面板没有启用审计")
    return guard_mod.approval_result(store, args)


def tools() -> List[Dict[str, Any]]:
    """The catalogue. Each entry: metadata, required scope, and a runner."""
    return [
        {
            "name": guard_mod.APPROVAL_TOOL_NAME,
            "scope": "read",
            "title": guard_mod.APPROVAL_TOOL["title"],
            "description": guard_mod.APPROVAL_TOOL["description"],
            "inputSchema": guard_mod.APPROVAL_TOOL["inputSchema"],
            "run": _approval_status,
        },
        {
            "name": "tailnet_status",
            "scope": "read",
            "title": "Tailnet 状态",
            "description": "本机 tailscaled 的当前状态：后端状态、本机节点、所有 peer、"
                           "在线与直连情况。只读，不访问控制面。",
            "inputSchema": _EMPTY,
            "run": _status,
        },
        {
            "name": "list_devices",
            "scope": "read",
            "title": "设备清单",
            "description": "从控制面列出 tailnet 里的所有设备（名称、IPv4/IPv6、操作系统、"
                           "标签、密钥过期、最后在线）。routes=true 会额外读取每台设备的"
                           "已批准路由，速度慢一些。",
            "inputSchema": _schema({"routes": {"type": "boolean",
                                               "description": "同时读取每台设备的路由"}}, []),
            "run": _devices,
        },
        {
            "name": "get_device",
            "scope": "read",
            "title": "设备详情",
            "description": "单台设备的完整信息：密钥、节点属性、路由与客户端版本。",
            "inputSchema": _schema({"id": {"type": "string", "description": "设备 ID"}}, ["id"]),
            "run": _device,
        },
        {
            "name": "update_device",
            "scope": "devices:write",
            "title": "修改设备",
            "description": "修改一台设备。action=name（改显示名，配 name）、tags（配 tags 数组，"
                           "以 tag: 开头）、authorized（配 authorized）、key（配 "
                           "keyExpiryDisabled）、routes（配 routes 数组与 setExitNode）。",
            "inputSchema": _schema({
                "id": {"type": "string", "description": "设备 ID"},
                "action": {"type": "string", "enum": ["name", "tags", "authorized", "key", "routes"]},
                "name": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "authorized": {"type": "boolean"},
                "keyExpiryDisabled": {"type": "boolean"},
                "routes": {"type": "array", "items": {"type": "string"}},
                "setExitNode": {"type": "boolean"},
            }, ["id", "action"]),
            "run": _update_device,
        },
        {
            "name": "delete_device",
            "scope": "devices:delete",
            "title": "删除设备",
            "description": "把一台设备从 tailnet 移除。不可撤销，设备需要重新登录才能回来。",
            "inputSchema": _schema({"id": {"type": "string", "description": "设备 ID"}}, ["id"]),
            "run": _delete_device,
        },
        {
            "name": "get_acl",
            "scope": "read",
            "title": "读取访问策略",
            "description": "当前的 ACL 策略文件原文与 etag。",
            "inputSchema": _EMPTY,
            "run": _get_acl,
        },
        {
            "name": "set_acl",
            "scope": "policy:write",
            "title": "写入访问策略",
            "description": "用 HuJSON 文本整体替换 ACL。建议带上 get_acl 返回的 etag，"
                           "避免覆盖别人的修改；不带则强制覆盖。",
            "inputSchema": _schema({
                "acl": {"type": "string", "description": "完整的 ACL 文本（HuJSON）"},
                "etag": {"type": "string", "description": "上次读取时的 etag（可选）"},
            }, ["acl"]),
            "run": _set_acl,
        },
        {
            "name": "get_dns",
            "scope": "read",
            "title": "读取 DNS",
            "description": "MagicDNS 开关、域名服务器与搜索域。",
            "inputSchema": _EMPTY,
            "run": _get_dns,
        },
        {
            "name": "set_dns",
            "scope": "dns:write",
            "title": "修改 DNS",
            "description": "修改 DNS 设置。sub=preferences（配 magicDNS 布尔值）、"
                           "nameservers（配 dns 数组）、searchpaths（配 searchPaths 数组）；"
                           "body 是直接提交给控制面的对象。",
            "inputSchema": _schema({
                "sub": {"type": "string", "enum": list(DNS_SUBS)},
                "body": {"type": "object", "description": "控制面接受的字段"},
            }, ["sub", "body"]),
            "run": _set_dns,
        },
        {
            "name": "whois",
            "scope": "read",
            "title": "查 IP 归属",
            "description": "本机 tailscale whois：一个 IP 属于哪台设备、哪个用户。",
            "inputSchema": _schema({"ip": {"type": "string", "description": "IPv4 或 IPv6"}}, ["ip"]),
            "run": _whois,
        },
    ]


def tools_for(scopes: List[str]) -> List[Dict[str, Any]]:
    allowed = set(scopes or [])
    return [tool for tool in tools() if tool["scope"] in allowed]


def _public_tool(tool: Dict[str, Any]) -> Dict[str, Any]:
    return {"name": tool["name"], "title": tool["title"],
            "description": tool["description"], "inputSchema": tool["inputSchema"]}


# -------------------------------------------------------------------- JSON-RPC
class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            out["data"] = self.data
        return out


PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


def instructions() -> str:
    return (
        "Tailnet Panel 的 MCP 服务。它代理本机已配置的 Tailscale 控制面，"
        "权限由面板签发的令牌决定：没有写入权限的令牌看不到写入工具。"
        "读取类操作不消耗额外凭据；写入类操作都会记录在面板的「日志」页。"
        "所有调用还会经过面板的自动审计：删除设备、重写 ACL 这类动作会被挂起，"
        "等待人工批准，返回里带审批编号，之后用 approval_status 取回结果。"
    )


def _initialize(params: Dict[str, Any]) -> Dict[str, Any]:
    asked = str(params.get("protocolVersion") or "")
    return {
        "protocolVersion": asked if asked in SUPPORTED_PROTOCOLS else PROTOCOL_VERSION,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "tailnet-panel", "title": "Tailnet Panel",
                       "version": __version__},
        "instructions": instructions(),
    }


def _call_tool(runtime: Any, entry: Dict[str, Any], params: Dict[str, Any],
               client_ip: str) -> Dict[str, Any]:
    name = str(params.get("name") or "")
    args = params.get("arguments") or {}
    if not isinstance(args, dict):
        raise RpcError(INVALID_PARAMS, "arguments 必须是对象")

    # Answered before the scope check: a token whose call is parked must be able
    # to come back and read the decision, even if it never had another scope.
    if name == guard_mod.APPROVAL_TOOL_NAME:
        store = getattr(runtime, "guard", None)
        if store is None:
            return _error_result("这个面板没有启用审计，没有审批记录。")
        # Listing the queue is a read; fetching one id is not, because the id is
        # already the caller's own — that way a delete-only token can still see
        # the outcome of the call it just made.
        if not str(args.get("id") or "").strip() \
                and "read" not in (entry.get("scopes") or []):
            return _error_result("列出待审批需要 read 权限；带上审批编号查询则不需要。")
        result = guard_mod.approval_result(store, args)
        _audit(runtime, entry, client_ip, name, args,
               "error" if result.get("isError") else "ok", "", time.time())
        return result

    tool = next((item for item in tools() if item["name"] == name), None)
    if tool is None:
        raise RpcError(INVALID_PARAMS, "未知工具：%s" % name)
    if tool["scope"] not in (entry.get("scopes") or []):
        # A refused call is worth recording: "this token tried to delete a
        # device and was not allowed to" is exactly what an audit trail is for.
        _audit(runtime, entry, client_ip, name, args, "error",
               "缺少 %s 权限" % tool["scope"], time.time())
        return _error_result("令牌没有 %s 权限，无法调用 %s" % (tool["scope"], name))
    if tool["scope"] != "read" and getattr(runtime, "readonly", False):
        _audit(runtime, entry, client_ip, name, args, "error", "只读模式", time.time())
        return _error_result("面板处于只读模式，MCP 写入已被拒绝")

    def run() -> Dict[str, Any]:
        started = time.time()
        try:
            value = tool["run"](runtime, args)
        except PanelError as exc:
            _audit(runtime, entry, client_ip, name, args, "error", exc.message, started)
            return _error_result("%s：%s" % (exc.message, exc.hint) if exc.hint else exc.message)
        except Exception as exc:  # noqa: BLE001 - a tool failure is a result, not a crash
            _audit(runtime, entry, client_ip, name, args, "error", str(exc), started)
            return _error_result("调用失败：%s" % exc)

        _audit(runtime, entry, client_ip, name, args, "ok", "", started)
        return {
            "content": [{"type": "text", "text": _dump(value)}],
            "isError": False,
        }

    return guard_mod.guarded(
        runtime, name=name, exposed=name, args=args,
        annotations={"readOnlyHint": tool["scope"] == "read"},
        profile={"id": "", "label": "面板工具"},
        binding={"id": "", "label": "面板工具"}, entry=entry, ip=client_ip,
        description=tool.get("description") or "", run=run)


def _dump(value: Any) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, indent=2, default=str)
    except (TypeError, ValueError):
        text = str(value)
    # A snapshot with a thousand peers should not fill a model's context.
    if len(text) > 120_000:
        text = text[:120_000] + "\n… 结果过长，已截断"
    return text


def _error_result(message: str) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _audit(runtime: Any, entry: Dict[str, Any], client_ip: str, tool: str,
           args: Dict[str, Any], result: str, error: str, started: float) -> None:
    audit = getattr(runtime, "audit", None)
    if audit is None:
        return
    target = str(args.get("id") or args.get("ip") or args.get("sub") or "")
    detail = {"tool": tool}
    if args.get("action"):
        detail["action"] = str(args["action"])
    audit.record("mcp." + tool, actor=entry.get("name") or "mcp", source="mcp",
                 target=target, result=result, error=error,
                 detail=detail, ip=client_ip,
                 ms=int((time.time() - started) * 1000))


def _handle_one(runtime: Any, entry: Dict[str, Any], message: Dict[str, Any],
                client_ip: str) -> Optional[Dict[str, Any]]:
    """One JSON-RPC message. Returns None for a notification."""
    if not isinstance(message, dict):
        raise RpcError(INVALID_REQUEST, "请求必须是 JSON 对象")
    method = message.get("method")
    message_id = message.get("id")
    is_notification = "id" not in message
    params = message.get("params") or {}
    if not isinstance(params, dict):
        raise RpcError(INVALID_PARAMS, "params 必须是对象")

    if is_notification:
        # notifications/initialized, notifications/cancelled: nothing to do.
        return None

    if not isinstance(method, str):
        raise RpcError(INVALID_REQUEST, "缺少 method")

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": message_id, "result": _initialize(params)}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": message_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": message_id,
                "result": {"tools": [_public_tool(tool) for tool in tools_for(entry["scopes"])]}}
    if method == "tools/call":
        return {"jsonrpc": "2.0", "id": message_id,
                "result": _call_tool(runtime, entry, params, client_ip)}

    raise RpcError(METHOD_NOT_FOUND, "不支持的方法：%s" % method)


def handle(runtime: Any, entry: Dict[str, Any], payload: Any,
           client_ip: str = "") -> Optional[Any]:
    """Dispatch a parsed JSON-RPC payload.

    Returns the response object (or list for a batch), or None when the payload
    contained only notifications — the caller answers 202 with no body then.
    """
    if isinstance(payload, list):
        if not payload:
            raise RpcError(INVALID_REQUEST, "空的批量请求")
        responses = []
        for message in payload:
            try:
                reply = _handle_one(runtime, entry, message, client_ip)
            except RpcError as exc:
                reply = {"jsonrpc": "2.0",
                         "id": message.get("id") if isinstance(message, dict) else None,
                         "error": exc.to_dict()}
            if reply is not None:
                responses.append(reply)
        return responses or None

    try:
        return _handle_one(runtime, entry, payload, client_ip)
    except RpcError as exc:
        ident = payload.get("id") if isinstance(payload, dict) else None
        return {"jsonrpc": "2.0", "id": ident, "error": exc.to_dict()}


def view(runtime: Any) -> Dict[str, Any]:
    """State for the MCP page: settings, endpoint, scopes, tools, tokens."""
    store: TokenStore = runtime.mcp
    tokens = store.list()
    guard_store = getattr(runtime, "guard", None)
    guard = None
    if guard_store is not None:
        guard = {"enabled": guard_store.enabled, "mode": guard_store.mode,
                 "pending": len(guard_store.pending())}
    return {
        "enabled": bool(runtime.settings.get("mcp", True)),
        "endpoint": "%s/mcp" % runtime.panel_url(),
        "path": store.path,
        "readonly": bool(runtime.readonly),
        "scopes": [dict(scope) for scope in SCOPES],
        "tools": [{"name": tool["name"], "title": tool["title"],
                   "description": tool["description"], "scope": tool["scope"]}
                  for tool in tools()],
        "tokens": tokens,
        "count": len(tokens),
        "guard": guard,
        "audit": bool(getattr(runtime, "audit", None)),
    }
