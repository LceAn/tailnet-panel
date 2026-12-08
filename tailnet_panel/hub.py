"""The hub: this panel becomes the one MCP entry point for every other tool.

The problem it solves is narrower than a general MCP gateway, and that is on
purpose. A gateway tries to host arbitrary upstreams for a whole team: stdio
transport, container isolation, OAuth for twenty vendors, quotas, a dozen
admin pages. We need something else — *my* few accounts, reachable from *my*
few machines, without minting a new vendor token on every machine.

So the model is three objects, not seven:

``Binding``
    One upstream plus one credential. Two GitHub accounts are two bindings with
    the same URL and different tokens. This is the part no off-the-shelf
    gateway treats as a first-class citizen, which is exactly why it is here.

``Profile``
    A named set of bindings, plus a read-only switch. A client connects to
    ``/mcp/p/<profile>`` and sees the union of those bindings' tools.

``Token``
    Lives in :mod:`tailnet_panel.mcp` and now carries a ``profile`` id. One
    profile may have many tokens — one per device — so losing a laptop costs a
    revocation, not a credential rotation.

Narrowing happens twice on purpose. Locally the profile decides which tools are
advertised at all; upstream, the credential is narrowed with the headers each
vendor understands (GitHub: ``X-MCP-Readonly``, ``X-MCP-Toolsets``,
``X-MCP-Exclude-Tools``). Filtering only on our side would be a padlock on the
living-room door: the token itself would still be able to do everything.

Transport to upstreams is MCP streamable HTTP, stateless: one POST of JSON-RPC,
one JSON (or SSE-framed JSON) answer. ``urllib`` only — no new dependency for a
feature that is a few hundred lines of glue.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import __version__
from . import guard as guard_mod
from .config import config_path, save_config
from . import oauth
from .errors import PanelError
from .mcp import (INVALID_PARAMS, INVALID_REQUEST, METHOD_NOT_FOUND,
                  PROTOCOL_VERSION, SUPPORTED_PROTOCOLS, RpcError)

FILE_NAME = "hub.json"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
MAX_LABEL = 48
MAX_SECRET = 4096
CACHE_TTL = 300.0
TIMEOUT = 30.0

#: Kinds differ only in their default endpoint and in which narrowing headers
#: they accept. Everything else is generic JSON-RPC, which is the whole point
#: of MCP: an upstream we have never seen still works.
KINDS: Tuple[Dict[str, Any], ...] = (
    {"id": "github", "label": "GitHub",
     "url": "https://api.githubcopilot.com/mcp/",
     "credentialHint": "GitHub PAT（细粒度或经典），至少要有读取权限",
     "note": "支持 X-MCP-Readonly / X-MCP-Toolsets / X-MCP-Exclude-Tools 收窄"},
    {"id": "cloudflare", "label": "Cloudflare",
     "url": "https://mcp.cloudflare.com/mcp",
     "credentialHint": "Cloudflare API Token",
     "note": "按 zone 授权；写入权限请单独发一个 token"},
    {"id": "gitee", "label": "Gitee",
     "url": "https://api.gitee.com/mcp",
     "credentialHint": "Gitee 私人令牌（设置 → 私人令牌），按需勾选 projects / issues / pull_requests",
     "note": "官方 Remote MCP，凭据走 Authorization: Bearer；"
             "没有服务端只读头，所以「只读」由中枢在本地拦写工具"},
    {"id": "generic", "label": "其他 MCP 服务",
     "url": "",
     "credentialHint": "上游要求的 Bearer 令牌，没有就留空",
     "note": "任何返回 JSON 的 streamable HTTP 上游"},
)
KIND_IDS = tuple(kind["id"] for kind in KINDS)


def default_path():
    return config_path().parent / FILE_NAME


def default_url(kind: str) -> str:
    for item in KINDS:
        if item["id"] == kind:
            return item["url"]
    return ""


# --------------------------------------------------------------- credentials
#: A binding authenticates either with a stored token or with OAuth. The
#: difference is not cosmetic: OAuth tokens expire, so every call has to be able
#: to refresh one, and the refresh result has to reach the store or it is lost on
#: the next request.
AUTH_TYPES = ("token", "oauth")

_REFRESHER = None


def set_refresher(fn) -> None:
    """Let the store persist a token that was refreshed during a call."""
    global _REFRESHER
    _REFRESHER = fn


def clean_auth(raw: Any, previous: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Keep the OAuth client config. The secret can stay unset on edit."""
    raw = raw if isinstance(raw, dict) else {}
    previous = previous or {}
    kind = str(raw.get("type") or previous.get("type") or "token").lower()
    secret = str(raw.get("clientSecret") or "")
    return {
        "type": kind if kind in AUTH_TYPES else "token",
        "authorizeUrl": str(raw.get("authorizeUrl") or previous.get("authorizeUrl") or "")[:400],
        "tokenUrl": str(raw.get("tokenUrl") or previous.get("tokenUrl") or "")[:400],
        "clientId": str(raw.get("clientId") or previous.get("clientId") or "")[:200],
        "clientSecret": secret or str(previous.get("clientSecret") or ""),
        "scopes": str(raw.get("scopes") if raw.get("scopes") is not None
                      else previous.get("scopes") or "")[:300],
        "usePkce": bool(raw.get("usePkce", previous.get("usePkce", True))),
    }


def clean_tokens(raw: Any) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    return {
        "accessToken": str(raw.get("accessToken") or "")[:4000],
        "refreshToken": str(raw.get("refreshToken") or "")[:4000],
        "expiresAt": int(raw.get("expiresAt") or 0),
        "scope": str(raw.get("scope") or "")[:300],
        "tokenType": str(raw.get("tokenType") or "Bearer")[:40],
        "updatedAt": int(raw.get("updatedAt") or 0),
    }


def auth_type(binding: Dict[str, Any]) -> str:
    return str((binding.get("auth") or {}).get("type") or "token")


def _access_token(binding: Dict[str, Any]) -> str:
    """The bearer to send upstream, refreshing it first when it has expired."""
    if auth_type(binding) != "oauth":
        return str(binding.get("credential") or "")
    auth = binding.get("auth") or {}
    tokens = binding.get("oauth") or {}
    if tokens.get("accessToken") and not oauth.expired(tokens):
        return str(tokens["accessToken"])
    if tokens.get("refreshToken"):
        try:
            fresh = oauth.refresh(auth, str(tokens["refreshToken"]), tokens)
        except oauth.OAuthError as exc:
            raise UpstreamError("OAuth 令牌刷新失败，请重新授权：%s" % exc)
        binding["oauth"] = fresh
        if _REFRESHER is not None:
            _REFRESHER(binding)
        return str(fresh["accessToken"])
    if tokens.get("accessToken"):
        # Expired and not refreshable: let the upstream say 401 instead of
        # inventing a different error the operator cannot act on.
        return str(tokens["accessToken"])
    raise UpstreamError("这个账号还没完成 OAuth 授权")


# ------------------------------------------------------------------ upstream
class UpstreamError(Exception):
    """A call to an upstream failed. Message is safe to show a human."""


def _parse_body(raw: bytes, content_type: str) -> Any:
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return None
    if "text/event-stream" in (content_type or ""):
        # Some servers always answer in SSE even for a single request. Take the
        # last data frame that parses as JSON — that is the response, earlier
        # frames are progress notifications.
        frames: List[str] = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk and chunk != "[DONE]":
                    frames.append(chunk)
        for chunk in reversed(frames):
            try:
                parsed = json.loads(chunk)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                return parsed
        raise UpstreamError("上游返回的 SSE 流里没有 JSON-RPC 响应")
    try:
        return json.loads(text)
    except ValueError:
        raise UpstreamError("上游返回的不是 JSON：%s" % text[:160])


def _rpc_error_message(error: Any) -> str:
    if isinstance(error, dict):
        message = str(error.get("message") or "上游返回错误")
        code = error.get("code")
        return "%s（%s）" % (message, code) if code is not None else message
    return str(error)


def post_rpc(url: str, headers: Dict[str, str], payload: Dict[str, Any],
             timeout: float = TIMEOUT) -> Any:
    """One JSON-RPC round trip. Returns the ``result`` or raises."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
            ctype = response.headers.get("Content-Type") or ""
            raw = response.read()
    except urllib.error.HTTPError as exc:
        ctype = exc.headers.get("Content-Type") if exc.headers else ""
        raw = exc.read() if hasattr(exc, "read") else b""
        detail = ""
        try:
            parsed = _parse_body(raw, ctype or "")
        except UpstreamError:
            parsed = None
        if isinstance(parsed, dict) and parsed.get("error"):
            detail = _rpc_error_message(parsed["error"])
        if not detail:
            detail = raw[:200].decode("utf-8", "replace").strip()
        hint = ""
        if exc.code in (401, 403):
            hint = "（凭据无效或没有权限）"
        elif exc.code == 404:
            hint = "（端点地址不对）"
        elif exc.code == 429:
            hint = "（上游限流，稍后再试）"
        raise UpstreamError("HTTP %d%s %s" % (exc.code, hint, detail))
    except urllib.error.URLError as exc:
        raise UpstreamError("连不上上游：%s" % (exc.reason or exc))
    except OSError as exc:
        raise UpstreamError("连不上上游：%s" % exc)

    parsed = _parse_body(raw, ctype)
    if parsed is None:
        return None
    if isinstance(parsed, dict) and parsed.get("error"):
        raise UpstreamError(_rpc_error_message(parsed["error"]))
    if status >= 400:
        raise UpstreamError("HTTP %d" % status)
    return parsed.get("result") if isinstance(parsed, dict) else parsed


def upstream_headers(binding: Dict[str, Any]) -> Dict[str, str]:
    """The credential plus whatever narrowing the vendor understands."""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": "tailnet-panel/%s" % __version__,
    }
    credential = _access_token(binding)
    if credential:
        headers["Authorization"] = "Bearer " + credential
    if binding.get("kind") == "github":
        if binding.get("readonly"):
            headers["X-MCP-Readonly"] = "true"
        if binding.get("toolsets"):
            headers["X-MCP-Toolsets"] = ",".join(binding["toolsets"])
        if binding.get("excludeTools"):
            headers["X-MCP-Exclude-Tools"] = ",".join(binding["excludeTools"])
    return headers


_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_CACHE_LOCK = threading.Lock()


def _cache_key(binding: Dict[str, Any]) -> str:
    digest = hashlib.sha256((binding.get("credential") or "").encode("utf-8")).hexdigest()[:16]
    return "|".join((binding.get("url") or "", binding.get("kind") or "", digest,
                     "1" if binding.get("readonly") else "0",
                     ",".join(binding.get("toolsets") or []),
                     ",".join(binding.get("excludeTools") or [])))


def invalidate(binding: Optional[Dict[str, Any]] = None) -> None:
    """Drop cached tool lists (one binding, or everything when omitted)."""
    with _CACHE_LOCK:
        if binding is None:
            _CACHE.clear()
        else:
            _CACHE.pop(_cache_key(binding), None)


def upstream_tools(binding: Dict[str, Any], *, fresh: bool = False) -> List[Dict[str, Any]]:
    """``tools/list`` from one upstream, cached for a few minutes.

    Without the cache every ``tools/list`` would be a network round trip, and
    clients call it on connect — which is often right after a cold start, so
    the latency would land exactly where it is most annoying.
    """
    key = _cache_key(binding)
    now = time.time()
    if not fresh:
        with _CACHE_LOCK:
            hit = _CACHE.get(key)
        if hit and now - hit[0] < CACHE_TTL:
            return hit[1]
    result = post_rpc(binding["url"], upstream_headers(binding),
                      {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = (result or {}).get("tools") or []
    clean = [tool for tool in tools if isinstance(tool, dict) and tool.get("name")]
    with _CACHE_LOCK:
        _CACHE[key] = (now, clean)
    return clean


def test_binding(binding: Dict[str, Any]) -> Dict[str, Any]:
    """Fresh ``tools/list``, for the UI's 测试 button."""
    started = time.time()
    tools = upstream_tools(binding, fresh=True)
    return {"ok": True, "count": len(tools),
            "tools": [str(tool.get("name")) for tool in tools][:40],
            "ms": int((time.time() - started) * 1000)}


# --------------------------------------------------------------------- store
def _text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _list(value: Any) -> List[str]:
    if isinstance(value, str):
        value = [part.strip() for part in re.split(r"[,\s]+", value) if part.strip()]
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text[:80])
    return out


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _slug(text: str, fallback: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return (out or fallback)[:40]


class HubStore:
    """Bindings and profiles, in ``hub.json`` next to the panel's other files.

    ``path=None`` keeps everything in memory: a demo instance must not leave a
    real-looking credential on disk, and tests should not touch the user's home.
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = Path(path) if path is not None else None
        self._lock = threading.Lock()
        data = self._load()
        self._bindings: List[Dict[str, Any]] = data["bindings"]
        self._profiles: List[Dict[str, Any]] = data["profiles"]

    # ------------------------------------------------------------------ io
    def _load(self) -> Dict[str, List[Dict[str, Any]]]:
        empty: Dict[str, List[Dict[str, Any]]] = {"bindings": [], "profiles": []}
        if self._path is None:
            return empty
        try:
            with self._path.open("r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            return empty
        if not isinstance(raw, dict):
            return empty

        bindings: List[Dict[str, Any]] = []
        seen = set()
        for item in raw.get("bindings") or []:
            if not isinstance(item, dict):
                continue
            ident = _text(item.get("id"), 40)
            if not ID_RE.match(ident) or ident in seen:
                continue
            seen.add(ident)
            kind = _text(item.get("kind"), 20) or "generic"
            bindings.append({
                "id": ident,
                "kind": kind if kind in KIND_IDS else "generic",
                "label": _text(item.get("label"), MAX_LABEL) or ident,
                "url": _text(item.get("url"), 400) or default_url(kind),
                "credential": _text(item.get("credential"), MAX_SECRET),
                "readonly": _flag(item.get("readonly")),
                "toolsets": _list(item.get("toolsets")),
                "excludeTools": _list(item.get("excludeTools")),
                "auth": clean_auth(item.get("auth")),
                "oauth": clean_tokens(item.get("oauth")),
            })

        known = {item["id"] for item in bindings}
        profiles: List[Dict[str, Any]] = []
        seen = set()
        for item in raw.get("profiles") or []:
            if not isinstance(item, dict):
                continue
            ident = _text(item.get("id"), 40)
            if not ID_RE.match(ident) or ident in seen:
                continue
            members = [b for b in _list(item.get("bindings")) if b in known]
            if not members:
                continue
            seen.add(ident)
            profiles.append({
                "id": ident,
                "label": _text(item.get("label"), MAX_LABEL) or ident,
                "bindings": members,
                "readonly": _flag(item.get("readonly")),
                "tools": _list(item.get("tools")),
            })
        return {"bindings": bindings, "profiles": profiles}

    def _save(self) -> None:
        if self._path is None:
            return
        save_config({"version": 1, "bindings": self._bindings,
                     "profiles": self._profiles}, self._path)

    @property
    def path(self) -> str:
        return str(self._path) if self._path else ""

    # --------------------------------------------------------------- reads
    def binding(self, binding_id: str) -> Optional[Dict[str, Any]]:
        """Full entry, credential included — internal use only."""
        with self._lock:
            for item in self._bindings:
                if item["id"] == binding_id:
                    return dict(item)
        return None

    def profile(self, profile_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for item in self._profiles:
                if item["id"] == profile_id:
                    return dict(item)
        return None

    def bindings(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self._public_binding(item) for item in self._bindings]

    def profiles(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._profiles]

    @staticmethod
    def _public_binding(item: Dict[str, Any]) -> Dict[str, Any]:
        credential = item.get("credential") or ""
        return {
            "id": item["id"], "kind": item["kind"], "label": item["label"],
            "url": item["url"], "readonly": item["readonly"],
            "toolsets": list(item["toolsets"]),
            "excludeTools": list(item["excludeTools"]),
            # The secret never leaves the process; the tail is enough to tell
            # two accounts apart in a list.
            "credentialSet": bool(credential),
            "credentialTail": credential[-4:] if len(credential) >= 4 else "",
            "authType": auth_type(item),
            "auth": {
                "type": auth_type(item),
                "clientId": str((item.get("auth") or {}).get("clientId") or ""),
                "authorizeUrl": str((item.get("auth") or {}).get("authorizeUrl") or ""),
                "tokenUrl": str((item.get("auth") or {}).get("tokenUrl") or ""),
                "scopes": str((item.get("auth") or {}).get("scopes") or ""),
                "usePkce": bool((item.get("auth") or {}).get("usePkce", True)),
                "hasSecret": bool((item.get("auth") or {}).get("clientSecret")),
            },
            "oauth": oauth.describe(item.get("oauth")),
        }

    # --------------------------------------------------------------- write
    def save_binding(self, body: Dict[str, Any]) -> Dict[str, Any]:
        label = _text(body.get("label"), MAX_LABEL)
        kind = _text(body.get("kind"), 20) or "generic"
        if kind not in KIND_IDS:
            raise PanelError("未知的上游类型：%s" % kind, code="bad_request", status=400)
        ident = _text(body.get("id"), 40)
        if not ident:
            ident = _slug(label or kind, "binding")
        if not ID_RE.match(ident):
            raise PanelError("id 只能是小写字母、数字、点、横线、下划线，最长 40", code="bad_request", status=400)
        if not label:
            label = ident

        with self._lock:
            current = next((item for item in self._bindings if item["id"] == ident), None)
            entry = dict(current) if current else {
                "id": ident, "credential": "", "toolsets": [], "excludeTools": [],
                "readonly": False, "auth": clean_auth({}), "oauth": clean_tokens({}),
            }
            entry["kind"] = kind
            entry["label"] = label
            entry["url"] = _text(body.get("url"), 400) or default_url(kind) or entry.get("url", "")
            if not entry["url"]:
                raise PanelError("这个上游需要一个地址", code="bad_request", status=400)
            # Absent means "unchanged"; an explicit empty string clears it.
            # That is what lets the edit form leave the password box blank.
            if body.get("credential") is not None:
                entry["credential"] = _text(body.get("credential"), MAX_SECRET)
            entry["readonly"] = _flag(body.get("readonly"))
            if body.get("toolsets") is not None:
                entry["toolsets"] = _list(body.get("toolsets"))
            if body.get("excludeTools") is not None:
                entry["excludeTools"] = _list(body.get("excludeTools"))
            if body.get("auth") is not None:
                entry["auth"] = clean_auth(body.get("auth"), entry.get("auth"))
            entry.setdefault("auth", clean_auth({}))
            entry.setdefault("oauth", clean_tokens({}))
            if auth_type(entry) != "oauth":
                # Switching back to a token must not leave a live OAuth token
                # lying in the file where nothing will ever revoke it.
                entry["oauth"] = clean_tokens({})
            if current is None:
                self._bindings.append(entry)
            else:
                for index, item in enumerate(self._bindings):
                    if item["id"] == ident:
                        self._bindings[index] = entry
                        break
            self._save()
            invalidate(entry)
            return self._public_binding(entry)

    def update_oauth(self, binding_id: str, tokens: Dict[str, Any]) -> bool:
        """Persist a freshly refreshed token. Called from a request thread."""
        with self._lock:
            for item in self._bindings:
                if item["id"] == binding_id:
                    item["oauth"] = clean_tokens(tokens)
                    self._save()
                    return True
        return False

    def save_profile(self, body: Dict[str, Any]) -> Dict[str, Any]:
        label = _text(body.get("label"), MAX_LABEL)
        ident = _text(body.get("id"), 40)
        if not ident:
            ident = _slug(label, "profile")
        if not ID_RE.match(ident):
            raise PanelError("id 只能是小写字母、数字、点、横线、下划线，最长 40", code="bad_request", status=400)

        with self._lock:
            known = {item["id"] for item in self._bindings}
            members = [b for b in _list(body.get("bindings")) if b in known]
            if not members:
                raise PanelError("至少选一个绑定", code="bad_request", status=400)
            current = next((item for item in self._profiles if item["id"] == ident), None)
            entry = dict(current) if current else {"id": ident, "tools": []}
            entry["label"] = label or ident
            entry["bindings"] = members
            entry["readonly"] = _flag(body.get("readonly"))
            if body.get("tools") is not None:
                entry["tools"] = _list(body.get("tools"))
            if current is None:
                self._profiles.append(entry)
            else:
                for index, item in enumerate(self._profiles):
                    if item["id"] == ident:
                        self._profiles[index] = entry
                        break
            self._save()
            return dict(entry)

    def remove_binding(self, binding_id: str) -> bool:
        with self._lock:
            before = len(self._bindings)
            target = next((item for item in self._bindings if item["id"] == binding_id), None)
            self._bindings = [item for item in self._bindings if item["id"] != binding_id]
            if len(self._bindings) == before:
                return False
            # A profile pointing at a deleted binding would advertise a tool that
            # always fails; drop the reference and let the profile keep working
            # if it still has others.
            for profile in self._profiles:
                profile["bindings"] = [b for b in profile["bindings"] if b != binding_id]
            self._profiles = [p for p in self._profiles if p["bindings"]]
            self._save()
            if target:
                invalidate(target)
            return True

    def remove_profile(self, profile_id: str) -> bool:
        with self._lock:
            before = len(self._profiles)
            self._profiles = [item for item in self._profiles if item["id"] != profile_id]
            changed = len(self._profiles) != before
            if changed:
                self._save()
            return changed


# ------------------------------------------------------------------- catalog
def _entry(tool: Dict[str, Any], binding: Dict[str, Any], multi: bool) -> Dict[str, Any]:
    name = str(tool.get("name"))
    exposed = "%s__%s" % (binding["id"], name) if multi else name
    return {
        "name": exposed,
        "upstreamName": name,
        "binding": binding["id"],
        "title": str(tool.get("title") or name),
        "description": str(tool.get("description") or ""),
        "inputSchema": tool.get("inputSchema") or {"type": "object", "properties": {}},
        "annotations": tool.get("annotations") or {},
    }


def catalog(store: HubStore, profile: Dict[str, Any],
            *, fresh: bool = False) -> Tuple[List[Dict[str, Any]], List[Tuple[str, str]]]:
    """Resolve a profile into exposed tools, plus the bindings that failed.

    A broken account must not blind an agent to the good ones: unreachable
    bindings are reported and skipped.
    """
    members: List[Dict[str, Any]] = []
    errors: List[Tuple[str, str]] = []
    for binding_id in profile.get("bindings") or []:
        binding = store.binding(binding_id)
        if binding is None:
            errors.append((binding_id, "绑定不存在"))
            continue
        members.append(binding)

    multi = len(members) > 1
    allow = set(profile.get("tools") or [])
    tools: List[Dict[str, Any]] = []
    seen: Dict[str, str] = {}
    for binding in members:
        try:
            found = upstream_tools(binding, fresh=fresh)
        except UpstreamError as exc:
            errors.append((binding["id"], str(exc)))
            continue
        for tool in found:
            if allow and str(tool.get("name")) not in allow:
                continue
            item = _entry(tool, binding, multi)
            key = item["name"]
            if key in seen:
                # Two bindings exposing the same upstream name is exactly the
                # case the prefix exists for; if it still collides, the ids are
                # equal, which the checks above already prevent.
                continue
            seen[key] = binding["id"]
            tools.append(item)
    return tools, errors


#: Tools the hub answers itself, in every profile. ``approval_status`` is how a
#: caller picks up a call the audit parked, so it has to exist even when no
#: upstream is reachable — otherwise a pending decision would be unreachable.
BUILTIN_TOOLS: List[Dict[str, Any]] = [{
    "name": guard_mod.APPROVAL_TOOL_NAME,
    "upstreamName": guard_mod.APPROVAL_TOOL_NAME,
    "binding": "",
    "title": guard_mod.APPROVAL_TOOL["title"],
    "description": guard_mod.APPROVAL_TOOL["description"],
    "inputSchema": guard_mod.APPROVAL_TOOL["inputSchema"],
    "annotations": dict(guard_mod.APPROVAL_TOOL["annotations"]),
}]


def catalog_with_builtins(runtime: Any, profile: Dict[str, Any],
                          *, fresh: bool = False) -> Tuple[List[Dict[str, Any]],
                                                           List[Tuple[str, str]]]:
    tools, errors = catalog(runtime.hub, profile, fresh=fresh)
    return tools + [dict(item) for item in BUILTIN_TOOLS], errors


def resolve(tools: Sequence[Dict[str, Any]], name: str,
            args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Find the tool a client meant.

    Two spellings are supported because clients differ: the prefixed name
    (``gh-work__list_repos``) needs no arguments, while the bare name plus
    ``account: "gh-work"`` is what an agent that receives a bare name from
    somewhere else will try.
    """
    for tool in tools:
        if tool["name"] == name:
            return tool
    account = _text(args.get("account") or args.get("_account"), 40)
    if account:
        for tool in tools:
            if tool["binding"] == account and tool["upstreamName"] == name:
                return tool
    if "__" in name:
        prefix, _, rest = name.partition("__")
        for tool in tools:
            if tool["binding"] == prefix and tool["upstreamName"] == rest:
                return tool
    return None


def _public_tool(tool: Dict[str, Any]) -> Dict[str, Any]:
    out = {"name": tool["name"], "title": tool["title"],
           "description": tool["description"], "inputSchema": tool["inputSchema"]}
    if tool.get("annotations"):
        out["annotations"] = tool["annotations"]
    return out


def instructions(profile: Dict[str, Any], tools: Sequence[Dict[str, Any]],
                 errors: Sequence[Tuple[str, str]]) -> str:
    accounts = sorted({tool["binding"] for tool in tools if tool.get("binding")})
    label = profile.get("label") or profile.get("id") or ""
    text = "这是 tailnet-panel 中枢的 profile「%s」。" % label
    if accounts:
        text += "它后面是这些账号：%s。" % "、".join(accounts)
    if len(accounts) > 1:
        text += ("多个账号时工具名带账号前缀，例如 gh-work__list_repos；"
                 "也可以传 account 参数指定账号。")
    text += ("所有调用都会经过面板的审计：读取直接放行，写入会附一条提示，"
             "删除、改权限、导出全量数据等会被挂起等待人工批准；"
             "被挂起时返回里带审批编号，之后用 approval_status 取回结果。")
    if errors:
        text += ("以下账号暂时不可用，工具没有列出：%s。" %
                 "；".join("%s（%s）" % pair for pair in errors))
    return text


def _audit(runtime: Any, entry: Dict[str, Any], client_ip: str, profile_id: str,
           tool: Optional[str], binding: str, result: str, error: str,
           started: float, action: str = "") -> None:
    audit = getattr(runtime, "audit", None)
    if audit is None:
        return
    name = action or ("hub.%s.%s" % (profile_id, tool or "list"))
    audit.record(name, actor=entry.get("name") or "mcp", source="mcp",
                 target=binding or profile_id, result=result, error=error,
                 detail={"profile": profile_id, "binding": binding,
                         "tool": tool or ""},
                 ip=client_ip, ms=int((time.time() - started) * 1000))


def _error_result(message: str) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _dump(value: Any) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, indent=2, default=str)
    except (TypeError, ValueError):
        text = str(value)
    if len(text) > 120_000:
        text = text[:120_000] + "\n… 结果过长，已截断"
    return text


def call_tool(runtime: Any, entry: Dict[str, Any], profile: Dict[str, Any],
              params: Dict[str, Any], client_ip: str) -> Dict[str, Any]:
    started = time.time()
    name = str(params.get("name") or "")
    args = params.get("arguments") or {}
    if not isinstance(args, dict):
        raise RpcError(INVALID_PARAMS, "arguments 必须是对象")

    profile_id = profile["id"]
    tools, errors = catalog_with_builtins(runtime, profile)

    # Answered by the hub itself, before any upstream is resolved: a parked call
    # must stay reachable even when every account is offline.
    if name == guard_mod.APPROVAL_TOOL_NAME:
        store = getattr(runtime, "guard", None)
        if store is None:
            return _error_result("这个面板没有启用审计，没有审批记录。")
        result = guard_mod.approval_result(store, args)
        _audit(runtime, entry, client_ip, profile_id, name, "",
               "error" if result.get("isError") else "ok", "", started)
        return result

    tool = resolve(tools, name, args)

    if tool is None:
        upstream = [item for item in tools if item.get("binding")]
        if not upstream and errors:
            message = "；".join("%s：%s" % pair for pair in errors)
            _audit(runtime, entry, client_ip, profile_id, name, "", "error", message, started)
            return _error_result("没有可用的上游工具。" + message)
        known = ", ".join(item["name"] for item in tools[:12]) or "（无）"
        message = "这个 profile 里没有工具 %s。可用：%s" % (name, known)
        _audit(runtime, entry, client_ip, profile_id, name, "", "error", message, started)
        return _error_result(message)

    binding = runtime.hub.binding(tool["binding"])
    if binding is None:
        message = "绑定 %s 已被删除" % tool["binding"]
        _audit(runtime, entry, client_ip, profile_id, name, "", "error", message, started)
        return _error_result(message)

    annotations = tool.get("annotations") or {}
    readonly = bool(profile.get("readonly")) or bool(binding.get("readonly"))
    if readonly and annotations.get("readOnlyHint") is False:
        message = "profile「%s」是只读的，%s 会修改上游数据" % (
            profile.get("label") or profile_id, tool["upstreamName"])
        _audit(runtime, entry, client_ip, profile_id, name, binding["id"],
               "error", "只读 profile", started)
        return _error_result(message)
    if getattr(runtime, "readonly", False) and annotations.get("destructiveHint") is True:
        message = "面板处于只读模式，拒绝调用会破坏数据的 %s" % tool["upstreamName"]
        _audit(runtime, entry, client_ip, profile_id, name, binding["id"],
               "error", "面板只读", started)
        return _error_result(message)

    forwarded = {key: value for key, value in args.items()
                 if key not in ("account", "_account")}

    def run() -> Dict[str, Any]:
        try:
            result = post_rpc(binding["url"], upstream_headers(binding),
                              {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                               "params": {"name": tool["upstreamName"],
                                          "arguments": forwarded}})
        except UpstreamError as exc:
            _audit(runtime, entry, client_ip, profile_id, name, binding["id"],
                   "error", str(exc), started)
            return _error_result("%s 调用失败：%s" % (tool["binding"], exc))

        failed = bool(isinstance(result, dict) and result.get("isError"))
        _audit(runtime, entry, client_ip, profile_id, name, binding["id"],
               "error" if failed else "ok", "上游返回错误" if failed else "", started)
        if isinstance(result, dict) and result.get("content") is not None:
            return result
        return {"content": [{"type": "text", "text": _dump(result)}], "isError": False}

    return guard_mod.guarded(
        runtime, name=tool["upstreamName"], exposed=tool["name"], args=forwarded,
        annotations=annotations, profile=profile, binding=binding, entry=entry,
        ip=client_ip, description=tool.get("description") or "", run=run)


def _initialize(profile: Dict[str, Any], tools: Sequence[Dict[str, Any]],
                errors: Sequence[Tuple[str, str]], params: Dict[str, Any]) -> Dict[str, Any]:
    asked = str(params.get("protocolVersion") or "")
    return {
        "protocolVersion": asked if asked in SUPPORTED_PROTOCOLS else PROTOCOL_VERSION,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "tailnet-panel-hub", "title": "Tailnet Panel Hub",
                       "version": __version__},
        "instructions": instructions(profile, tools, errors),
    }


def _handle_one(runtime: Any, entry: Dict[str, Any], profile: Dict[str, Any],
                message: Dict[str, Any], client_ip: str) -> Optional[Dict[str, Any]]:
    if not isinstance(message, dict):
        raise RpcError(INVALID_REQUEST, "请求必须是 JSON 对象")
    method = message.get("method")
    message_id = message.get("id")
    if "id" not in message:
        return None
    params = message.get("params") or {}
    if not isinstance(params, dict):
        raise RpcError(INVALID_PARAMS, "params 必须是对象")
    if not isinstance(method, str):
        raise RpcError(INVALID_REQUEST, "缺少 method")

    if method == "initialize":
        started = time.time()
        tools, errors = catalog_with_builtins(runtime, profile)
        _audit(runtime, entry, client_ip, profile["id"], None, "",
               "ok", "", started, action="hub.connect")
        return {"jsonrpc": "2.0", "id": message_id,
                "result": _initialize(profile, tools, errors, params)}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": message_id, "result": {}}
    if method == "tools/list":
        started = time.time()
        tools, errors = catalog_with_builtins(runtime, profile)
        if not any(tool.get("binding") for tool in tools) and errors:
            message_text = "；".join("%s：%s" % pair for pair in errors)
            _audit(runtime, entry, client_ip, profile["id"], None, "",
                   "error", message_text, started)
            raise RpcError(-32002, "上游不可用：" + message_text)
        _audit(runtime, entry, client_ip, profile["id"], None, "",
               "ok", "", started)
        return {"jsonrpc": "2.0", "id": message_id,
                "result": {"tools": [_public_tool(tool) for tool in tools]}}
    if method == "tools/call":
        return {"jsonrpc": "2.0", "id": message_id,
                "result": call_tool(runtime, entry, profile, params, client_ip)}

    raise RpcError(METHOD_NOT_FOUND, "不支持的方法：%s" % method)


def handle(runtime: Any, entry: Dict[str, Any], profile: Dict[str, Any],
           payload: Any, client_ip: str = "") -> Optional[Any]:
    if isinstance(payload, list):
        if not payload:
            raise RpcError(INVALID_REQUEST, "空的批量请求")
        responses = []
        for message in payload:
            try:
                reply = _handle_one(runtime, entry, profile, message, client_ip)
            except RpcError as exc:
                reply = {"jsonrpc": "2.0",
                         "id": message.get("id") if isinstance(message, dict) else None,
                         "error": exc.to_dict()}
            if reply is not None:
                responses.append(reply)
        return responses or None
    try:
        return _handle_one(runtime, entry, profile, payload, client_ip)
    except RpcError as exc:
        ident = payload.get("id") if isinstance(payload, dict) else None
        return {"jsonrpc": "2.0", "id": ident, "error": exc.to_dict()}


# ---------------------------------------------------------------------- view
def _tailnet_name(runtime: Any) -> str:
    """This machine's MagicDNS name, or "" when tailscaled is not running.

    Used only to *show* the address another device would use. The panel never
    runs ``tailscale serve`` itself: that changes system state, may need
    elevation, and would be a surprising side effect of opening a page.
    """
    try:
        snapshot = runtime.backend.snapshot()
    except Exception:  # noqa: BLE001 - a missing CLI must not break the page
        return ""
    return str(((snapshot or {}).get("self") or {}).get("dns") or "").rstrip(".")


def view(runtime: Any) -> Dict[str, Any]:
    """State for the MCP page's hub card. Never includes a credential."""
    store: HubStore = runtime.hub
    base = runtime.panel_url()
    name = _tailnet_name(runtime)
    port = int(getattr(runtime, "running_port", 0) or 0)

    profiles = []
    for profile in store.profiles():
        profiles.append({
            "id": profile["id"],
            "label": profile["label"],
            "readonly": profile["readonly"],
            "bindings": list(profile["bindings"]),
            "tools": list(profile.get("tools") or []),
            "endpoint": "%s/mcp/p/%s" % (base, profile["id"]),
            "tailnetEndpoint": ("https://%s/mcp/p/%s" % (name, profile["id"])
                                if name else ""),
            "path": "/mcp/p/%s" % profile["id"],
        })
    guard_store = getattr(runtime, "guard", None)
    guard = None
    if guard_store is not None:
        guard = {"enabled": guard_store.enabled, "mode": guard_store.mode,
                 "pending": len(guard_store.pending())}
    return {
        "enabled": bool(runtime.settings.get("mcp", True)),
        "kinds": [dict(kind) for kind in KINDS],
        "bindings": store.bindings(),
        "profiles": profiles,
        "guard": guard,
        "path": store.path,
        "tailnet": name,
        "serveCommand": ("tailscale serve --bg --https=443 http://127.0.0.1:%d" % port
                         if name and port else ""),
    }


# ---------------------------------------------------------------------- serve
# ``tailscale serve`` is the only supported way to expose the hub: it terminates
# TLS with a real certificate, injects the caller's identity, and never opens a
# port to the LAN. The button here runs the same command the page used to only
# print — one process spawn, no shell, no arguments built from user input.
def _runner(runtime: Any):
    return getattr(runtime.backend, "run", None)


def serve_state(runtime: Any) -> Dict[str, Any]:
    """What ``tailscale serve`` currently points at, if anything."""
    name = _tailnet_name(runtime)
    port = int(getattr(runtime, "running_port", 0) or 0)
    state: Dict[str, Any] = {
        "supported": _runner(runtime) is not None,
        "tailnet": name,
        "port": port,
        "on": False,
        "url": "",
        "command": ("tailscale serve --bg --https=443 http://127.0.0.1:%d" % port
                    if port else ""),
        "raw": "",
        "error": "",
    }
    if not state["supported"]:
        return state
    try:
        result = _runner(runtime)(["serve", "status", "--json"], timeout=15.0)
    except Exception as exc:  # noqa: BLE001 - a missing CLI is not a crash
        state["error"] = str(exc)
        return state
    text = (getattr(result, "stdout", "") or "").strip()
    state["raw"] = text[:4000]
    if port and ("127.0.0.1:%d" % port) in text:
        state["on"] = True
    if state["on"] and name:
        state["url"] = "https://%s" % name
    return state


def serve_apply(runtime: Any, on: bool) -> Dict[str, Any]:
    """Turn the tailnet exposure on or off, then report the new state."""
    runner = _runner(runtime)
    if runner is None:
        raise UpstreamError("演示数据没有 tailscale 命令可以执行")
    port = int(getattr(runtime, "running_port", 0) or 0)
    if on:
        if not port:
            raise UpstreamError("面板还没绑定端口，先启动服务再暴露")
        args = ["serve", "--bg", "--https=443", "http://127.0.0.1:%d" % port]
    else:
        args = ["serve", "reset"]
    try:
        result = runner(args, timeout=30.0)
    except Exception as exc:  # noqa: BLE001
        raise UpstreamError("执行 tailscale 失败：%s" % exc)
    code = int(getattr(result, "returncode", 0) or 0)
    if code != 0:
        message = (getattr(result, "stderr", "") or getattr(result, "stdout", "") or "").strip()
        raise UpstreamError("tailscale 返回 %d：%s" % (code, message[:300] or "没有输出"))
    return serve_state(runtime)
