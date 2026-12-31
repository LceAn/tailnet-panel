"""HTTP layer: routing, static assets and the security guard rails.

Threat model for a tool like this: it listens on loopback, can change network
settings, and may hold an API token that can delete devices. So beyond the
obvious "bind to 127.0.0.1" it also:

* validates the ``Host`` header, which blocks DNS-rebinding attacks that would
  otherwise let a malicious page talk to this server from the browser;
* requires both a custom header (``X-Panel``) and a same-origin ``Origin`` on
  every write, so cross-site form posts and ``no-cors`` fetches fail;
* sends a restrictive CSP so the page cannot load or push data to any origin
  other than itself;
* caps request bodies and sets timeouts, so a stuck thread cannot pin the app.

Requests are handled on threads, so the shared backend objects do their own
locking (see :mod:`tailnet_panel.tailscale`).
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import platform
import re
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import __version__, appconfig, update
from . import audit as audit_mod
from . import guard as guard_mod
from . import hub as hub_mod
from . import mcp as mcp_mod
from . import oauth as oauth_mod
from . import paneld as paneld_mod
from .config import config_path
from .errors import PanelError, ReadOnlyError

LOG = logging.getLogger("tailnet_panel")

def _web_dir() -> Path:
    """Where the front end lives, in a checkout and inside a frozen bundle.

    ``__file__`` is not trustworthy in a one-file build: it can point at the
    archive's virtual path, at the machine the bundle was built on, or at a
    directory that exists but is empty. The symptom is a page that answers 404
    "index.html 缺失" while the assets sit right there in the bundle. So: try the
    usual place, then PyInstaller's unpack directory, and accept only a directory
    that actually contains the page.
    """
    here = Path(__file__).resolve().parent / "web"
    candidates = [here]
    unpacked = getattr(sys, "_MEIPASS", None)
    if unpacked:
        base = Path(unpacked)
        candidates.append(base / "tailnet_panel" / "web")
        candidates.extend(sorted(base.glob("**/web"))[:4])
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return here


WEB_DIR = _web_dir()
MAX_BODY = 2 * 1024 * 1024  # ACL policies are big, but not that big.

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".woff2": "font/woff2",
}

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    # Everything the UI needs is served from this origin; no CDNs, no beacons.
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "form-action 'none'; "
        "frame-ancestors 'none'; "
        "base-uri 'none'"
    ),
}

#: The login page needs inline script and nothing else, so it gets its own
#: policy instead of inheriting the app's (the two would intersect and block it).
LOGIN_CSP = (
    "default-src 'none'; "
    "script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; "
    "connect-src 'self'; "
    "form-action 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'"
)

COOKIE_NAME = "tp_key"
COOKIE_MAX_AGE = 30 * 24 * 3600  # a month; the key itself does not expire
#: Names the desktop window's session, so 面板设置 can turn browser access off
#: without also locking the window out of the server it is showing.
COOKIE_SHELL = "tp_shell"
#: The handful of endpoints that reconfigure the program itself. Everything else
#: is tailnet work, which a browser at this machine may do.
DESKTOP_ONLY_PATHS = ("/api/app/settings", "/api/app/key",
                      "/api/app/restart", "/api/daemon")

IP_RE = re.compile(r"^[0-9A-Fa-f:.]{3,45}$")


def valid_ip(value: str) -> bool:
    """Accept only literal IPv4/IPv6 so the value can never be an argv flag."""
    if not value or not IP_RE.match(value):
        return False
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def static_assets() -> Dict[str, Path]:
    """Map URL path -> file for every asset shipped in ``web/``.

    Walks subdirectories too, so the front end can be split into ``css/`` and
    ``js/`` modules instead of one 900-line script.
    """
    assets: Dict[str, Path] = {}
    if WEB_DIR.is_dir():
        for path in WEB_DIR.rglob("*"):
            if path.is_file() and path.suffix in CONTENT_TYPES:
                rel = path.relative_to(WEB_DIR).as_posix()
                assets["/" + rel] = path
    return assets


class Runtime:
    """Everything the request handlers need, injected once at startup."""

    def __init__(self, backend: Any, controlplane: Any, *, host: str,
                 readonly: bool = False, demo: bool = False,
                 settings: Optional[Dict[str, Any]] = None,
                 access_key: str = "",
                 updates: Optional[update.UpdateChecker] = None,
                 audit: Optional[audit_mod.AuditLog] = None,
                 mcp_tokens: Optional[mcp_mod.TokenStore] = None,
                 hub_store: Optional[hub_mod.HubStore] = None,
                 guard_store: Optional[guard_mod.GuardStore] = None,
                 desktop: bool = False) -> None:
        self.backend = backend
        self.cp = controlplane
        self.readonly = readonly
        self.demo = demo
        # Defaults come from the code, not from disk: a test or an embedder that
        # does not pass settings must behave the same on every machine.
        self.settings = (dict(settings) if settings is not None
                         else appconfig.sanitize({}))
        self.access_key = (access_key or self.settings.get("accessKey") or "").strip()
        # A key is only enforced when the socket is reachable from outside this
        # machine; on loopback there is nothing to authenticate against.
        self.requires_key = (appconfig.needs_access_key(self.settings)
                             and bool(self.access_key))
        self.running_host = host
        self.running_port = 0
        self.started = time.time()
        # Only a desktop run can afford to refuse browsers: it owns a window
        # that can still reach the server. A CLI or browser launch would be
        # locking its own operator out, so 面板设置 will not let them turn web
        # access off (see save_panel_settings).
        self.desktop = bool(desktop)
        self.shell_token = secrets.token_urlsafe(24) if self.desktop else ""
        # Injectable so tests can answer "a release exists" without the network.
        self.updates = updates or update.UpdateChecker(__version__)
        self.assets = static_assets()
        self.allowed_hosts: set = set()
        self.any_host = False
        self.apply_host(host)
        self.config_file = str(config_path())
        self.settings_file = str(appconfig.settings_path())
        # Demo data is fake, so fake history and fake credentials must not
        # outlive the process: both stores go memory-only there.
        if audit is None:
            audit = audit_mod.AuditLog(None if demo else audit_mod.default_path())
        if mcp_tokens is None:
            mcp_tokens = mcp_mod.TokenStore(None if demo else mcp_mod.default_path())
        if hub_store is None:
            hub_store = hub_mod.HubStore(None if demo else hub_mod.default_path())
        if guard_store is None:
            guard_store = guard_mod.GuardStore(None if demo else guard_mod.default_path())
        self.audit = audit
        self.mcp = mcp_tokens
        self.hub = hub_store
        self.guard = guard_store
        # A refreshed OAuth token has to reach the file, or the next request
        # refreshes again and the provider eventually rate-limits us.
        hub_mod.set_refresher(
            lambda binding: hub_store.update_oauth(binding.get("id") or "",
                                                   binding.get("oauth") or {}))
        # Set by whoever owns the listening socket (see service.PanelService).
        # With it the panel can apply a new bind address without the operator
        # hunting down the terminal, so a missing hook is a real limitation and
        # the UI says so instead of offering a button that cannot work.
        self.restart = None  # type: Optional[Callable[[], Dict[str, Any]]]

    def apply_host(self, host: str) -> None:
        """Recompute the host-derived rules after a rebind."""
        self.running_host = host
        # Host allow-list defeats DNS rebinding: a hostile page cannot make the
        # browser send a request with one of these Host values.
        hosts = {"127.0.0.1", "localhost", "::1", "[::1]"}
        # Binding a wildcard address is already gated behind --allow-lan, so the
        # Host check cannot be useful there; turn it off instead of breaking it.
        self.any_host = host in ("0.0.0.0", "::")
        if host and not self.any_host:
            hosts.add(host.lower())
        self.allowed_hosts = hosts

    def lan_url(self) -> str:
        """The URL another device on this network would open, or ""."""
        if not appconfig.is_wildcard(self.running_host):
            return ""
        address = local_lan_ip()
        return "http://%s:%d" % (address, self.running_port) if address else ""

    def panel_url(self) -> str:
        return panel_url(self.running_host, self.running_port)

    @property
    def web_gated(self) -> bool:
        """True when only the desktop window may talk to this server.

        The desktop window always presents a session token, so the gate can be
        switched on while it is running — it would otherwise shut out the very
        page that holds the switch. A CLI or browser launch has no window, so
        the gate never engages there and 面板设置 refuses to save it.
        """
        return bool(self.desktop and self.shell_token
                    and not self.settings.get("web", True))

    def shell_url(self) -> str:
        """The URL the desktop window should open.

        Always carries the session token: that is what plants the cookie, and
        doing it unconditionally means turning browser access off mid-session
        does not cut the window off on its next reload.
        """
        url = self.panel_url()
        if not (self.desktop and self.shell_token):
            return url
        return "%s/?k=%s" % (url.rstrip("/"), self.shell_token)

    def health(self) -> Dict[str, Any]:
        info = self.backend.info()
        return {
            "version": __version__,
            "demo": self.demo,
            "readonly": self.readonly,
            # Diagnostics for the one thing that has silently broken a release:
            # a frozen build that cannot find its own front end.
            "web": {"dir": str(WEB_DIR), "assets": len(self.assets),
                    "sample": sorted(self.assets)[:3]},
            "config": {"path": self.config_file,
                       "configured": bool(self.cp.configured())},
            "panel": {
                "host": self.running_host,
                "port": self.running_port,
                "allowLan": bool(self.settings.get("allowLan")),
                "needsKey": bool(self.requires_key),
                "settingsPath": self.settings_file,
            },
            "tailscale": info,
        }


class PanelServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: Tuple[str, int], runtime: Runtime) -> None:
        self.runtime = runtime
        super().__init__(address, make_handler(runtime))
        # ``port=0`` means "pick one"; the UI has to show what was actually bound.
        runtime.apply_host(self.server_address[0])
        runtime.running_port = self.server_address[1]

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Clients that close a keep-alive socket early are not errors.

        Browsers do this constantly (page reloads, cancelled fetches), and the
        default handler would print a full traceback for every one of them.
        """
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError,
                            ConnectionError)):
            return
        super().handle_error(request, client_address)


class BaseHandler(BaseHTTPRequestHandler):
    server_version = "TailnetPanel/" + __version__
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 60

    runtime: Runtime  # set on the subclass created by make_handler()

    # ------------------------------------------------------------------ output
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        LOG.debug("%s - %s", self.address_string(), fmt % args)

    def send_payload(self, code: int, body: bytes, ctype: str,
                     extra: Optional[Dict[str, str]] = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        overrides = {name.lower() for name in (extra or {})}
        for key, value in SECURITY_HEADERS.items():
            if key.lower() in overrides:  # e.g. the login page's own CSP
                continue
            self.send_header(key, value)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_payload(code, body, "application/json; charset=utf-8")

    def fail(self, exc: Exception) -> None:
        if isinstance(exc, PanelError):
            body = exc.to_dict()
            body["status"] = exc.status
            self.send_json(exc.status, body)
            return
        LOG.exception("unhandled error")
        self.send_json(500, {"error": str(exc), "code": "internal"})

    def api(self, fn: Callable[[], Any]) -> None:
        try:
            self.send_json(200, fn())
        except Exception as exc:  # noqa: BLE001 - mapped to a JSON error
            self.fail(exc)

    # -------------------------------------------------------------- guard rails
    def host_allowed(self) -> bool:
        if self.runtime.any_host:
            return True
        raw = (self.headers.get("Host") or "").strip().lower()
        if not raw:
            return False
        if raw.startswith("["):
            host = raw.split("]")[0] + "]"
        else:
            host = raw.split(":", 1)[0]
        return host in self.runtime.allowed_hosts

    def origin_allowed(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        if origin == "null":
            return False
        try:
            parsed = urlparse(origin)
        except ValueError:
            return False
        if self.runtime.any_host:
            # Bound to 0.0.0.0: any LAN name may legitimately appear in Host, so
            # "same origin" is the strongest rule that still works — compare the
            # origin against the Host header this very request carried.
            host_header = (self.headers.get("Host") or "").strip()
            if host_header.startswith("["):
                host_only = host_header.split("]")[0].lstrip("[")
            else:
                host_only = host_header.split(":", 1)[0]
            return bool(host_only) and (parsed.hostname or "").lower() == host_only.lower()
        return (parsed.hostname or "").lower() in self.runtime.allowed_hosts

    def require_write(self) -> bool:
        """Gate every mutating request. Returns False after writing the error."""
        if not self.host_allowed():
            self.send_json(403, {"error": "Host 头不在允许列表内", "code": "bad_host"})
            return False
        if not self.origin_allowed():
            self.send_json(403, {"error": "跨站请求被拒绝", "code": "bad_origin"})
            return False
        if self.headers.get("X-Panel") != "1":
            self.send_json(403, {"error": "缺少 X-Panel 请求头", "code": "missing_header"})
            return False
        if self.runtime.readonly:
            self.fail(ReadOnlyError("只读模式：写操作已禁用"))
            return False
        return True

    # ------------------------------------------------------- panel access gate
    def client_is_local(self) -> bool:
        """Requests from this machine never need the access key."""
        address = (self.client_address or ("",))[0]
        if address in ("127.0.0.1", "::1", ""):
            return True
        try:
            return ipaddress.ip_address(address).is_loopback
        except ValueError:
            return False

    def presented_key(self) -> str:
        header = (self.headers.get("X-Panel-Key") or "").strip()
        if header:
            return header
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE_NAME:
                return value.strip()
        return ""

    def key_ok(self) -> bool:
        expected = self.runtime.access_key
        if not expected:
            return False  # fail closed: a gate with no key configured
        return hmac.compare_digest(self.presented_key(), expected)

    def authorized(self) -> bool:
        if not self.runtime.requires_key:
            return True
        return self.client_is_local() or self.key_ok()

    def is_desktop_shell(self) -> bool:
        """True only for the window this program opened itself.

        The window gets a one-time token in its URL, trades it for a cookie, and
        every later request carries that cookie. A browser cannot guess it, and a
        LAN client cannot get one — so this is the line between "the operator at
        this machine" and "a page someone else opened".
        """
        if not self.runtime.desktop or not self.runtime.shell_token:
            return False
        cookies = self.headers.get("Cookie") or ""
        for part in cookies.split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE_SHELL and hmac.compare_digest(value, self.runtime.shell_token):
                return True
        return False

    def shell_token_view(self) -> Dict[str, Any]:
        """Hand the window its cookie token.

        Loopback only. The window and a local browser tab are the same person at
        the same machine, so this is not a new trust boundary — it exists so a
        window attached to an *already running* daemon can still identify itself
        instead of arriving as an anonymous browser and landing in read-only.
        """
        if not self.client_is_local():
            raise PanelError("只在本机可用", code="forbidden", status=403)
        return {"token": self.runtime.shell_token or ""}

    def caps_view(self) -> Dict[str, Any]:
        return {
            # A terminal-launched server has no window, so the browser *is* the
            # operator there. Only the desktop build has a second, weaker surface.
            "desktop": self.is_desktop_shell() or not self.runtime.desktop,
            "panelSettings": self.is_desktop_shell() or not self.runtime.desktop,
            "readonly": bool(self.runtime.readonly),
            "version": __version__,
        }

    def panel_write(self) -> bool:
        """Panel settings are writable even in read-only mode.

        Read-only exists to protect the tailnet, not to lock the operator out of
        turning it off again, so this checks provenance but not ``readonly``.
        """
        if not self.host_allowed():
            self.send_json(403, {"error": "Host 头不在允许列表内", "code": "bad_host"})
            return False
        if not self.origin_allowed():
            self.send_json(403, {"error": "跨站请求被拒绝", "code": "bad_origin"})
            return False
        if self.headers.get("X-Panel") != "1":
            self.send_json(403, {"error": "缺少 X-Panel 请求头", "code": "missing_header"})
            return False
        if not self.authorized():
            self.send_json(401, {"error": "需要面板访问口令", "code": "unauthorized"})
            return False
        return True

    # ---------------------------------------------------------- browser access
    def shell_session(self) -> bool:
        """True when this request comes from the window that owns the panel."""
        token = self.runtime.shell_token
        if not token:
            return False
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE_SHELL and value:
                return hmac.compare_digest(value.strip(), token)
        return False

    def web_allowed(self) -> bool:
        """Browser access gate. Off means "the window, and nothing else"."""
        return not self.runtime.web_gated or self.shell_session()

    def accept_shell_token(self, query: Dict[str, list]) -> bool:
        """Trade the one-time ``?k=`` for a cookie, then drop it from the URL.

        The token is in a link, so it must not linger in history, in a Referer,
        or in the address bar of a window someone screenshots.
        """
        token = self.runtime.shell_token
        if not token:
            return False
        offered = (query.get("k") or [""])[0]
        if not offered or not hmac.compare_digest(offered, token):
            return False
        cookie = "%s=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d" % (
            COOKIE_SHELL, token, COOKIE_MAX_AGE)
        self.send_payload(303, b"", "text/plain; charset=utf-8",
                          extra={"Location": "/", "Set-Cookie": cookie})
        return True

    def send_web_closed(self) -> None:
        """A browser asked for a panel that is deliberately window-only."""
        page = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Web 访问已关闭 · Tailnet Panel</title>
<style>
 :root{color-scheme:light dark}
 body{margin:0;min-height:100vh;display:grid;place-items:center;
   font:15px/1.7 system-ui,-apple-system,"Segoe UI",sans-serif;
   background:#f6f7f9;color:#1c1f24}
 .card{max-width:520px;padding:32px 34px;border-radius:16px;background:#fff;
   box-shadow:0 10px 40px -24px rgba(16,24,40,.35)}
 h1{margin:0 0 10px;font-size:18px;letter-spacing:-.01em}
 p{margin:0 0 10px;color:#475467}
 code{background:#f2f4f7;padding:1px 5px;border-radius:5px;font-size:13px}
 .hint{font-size:13px;color:#667085}
 @media (prefers-color-scheme:dark){
  body{background:#121417;color:#e6e8ec}
  .card{background:#1a1d21;box-shadow:none;border:1px solid #282c31}
  p{color:#a3aab5}code{background:#23272c}.hint{color:#8b93a0}}
</style></head><body><div class="card">
 <h1>Web 访问已关闭</h1>
 <p>这个面板被设置为<strong>只在桌面窗口里使用</strong>，浏览器访问一律拒绝。</p>
 <p class="hint">请在面板所在的电脑上打开桌面窗口；想恢复浏览器访问，到
 <code>面板设置 → Web 访问</code> 重新打开。</p>
</div></body></html>"""
        self.send_payload(403, page.encode("utf-8"), "text/html; charset=utf-8")

    # ------------------------------------------------------------- audit trail
    def client_ip(self) -> str:
        address = (self.client_address or ("",))[0]
        return str(address or "")

    def record(self, action: str, *, actor: str = "panel", source: str = "web",
               target: str = "", result: str = "ok", error: str = "",
               detail: Optional[Dict[str, Any]] = None,
               ms: Optional[int] = None) -> None:
        self.runtime.audit.record(action, actor=actor, source=source, target=target,
                                  result=result, error=error, detail=detail,
                                  ip=self.client_ip(), ms=ms)

    def audited(self, action: str, fn: Callable[[], Any], *, target: str = "",
                detail: Optional[Dict[str, Any]] = None) -> Any:
        """Run a write, then record it — success and failure alike.

        The failure is recorded *and* re-raised: the caller's normal error path
        still decides the HTTP status, this only makes sure the attempt left a
        trace, which is the half of an audit trail that matters.
        """
        started = time.time()
        try:
            value = fn()
        except Exception as exc:  # noqa: BLE001 - recorded, then handled by api()
            self.record(action, target=target, result="error", error=str(exc),
                        detail=detail, ms=int((time.time() - started) * 1000))
            raise
        self.record(action, target=target, result="ok", detail=detail,
                    ms=int((time.time() - started) * 1000))
        return value

    def send_login_page(self, note: str = "") -> None:
        body = login_page(note).encode("utf-8")
        self.send_payload(401, body, "text/html; charset=utf-8",
                          extra={"Content-Security-Policy": LOGIN_CSP,
                                 "Cache-Control": "no-store"})

    def read_raw(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise PanelError("Content-Length 不合法", code="bad_request", status=400)
        if length > MAX_BODY:
            raise PanelError("请求体过大", code="too_large", status=413)
        if length <= 0:
            return b""
        return self.rfile.read(length)

    # --------------------------------------------------------------------- MCP
    def bearer(self) -> str:
        raw = (self.headers.get("Authorization") or "").strip()
        if raw.lower().startswith("bearer "):
            return raw[7:].strip()
        return ""

    def send_mcp_error(self, status: int, message: str,
                       code: int = -32000) -> None:
        body = json.dumps({"jsonrpc": "2.0", "id": None,
                           "error": {"code": code, "message": message}},
                          ensure_ascii=False).encode("utf-8")
        self.send_payload(status, body, "application/json; charset=utf-8")

    def handle_mcp(self, profile_id: str = "") -> None:
        """The MCP endpoint: one JSON-RPC POST, one JSON answer.

        No session id and no SSE stream — this is the stateless form of the
        streamable HTTP transport, which is all a local tool needs. Auth is a
        panel token, not the panel's access key: the key is for humans at a
        browser, the token is for programs and carries its own scopes.

        ``profile_id`` non-empty means this is the hub (``/mcp/p/<profile>``):
        the token must be bound to that exact profile, because a device token
        for "work" has no business reading "personal".
        """
        if not self.host_allowed():
            return self.send_mcp_error(403, "Host 头不在允许列表内")
        if not self.origin_allowed():
            return self.send_mcp_error(403, "跨站请求被拒绝")
        if not self.runtime.settings.get("mcp", True):
            return self.send_mcp_error(403, "MCP 服务已在面板设置里关闭")

        profile = None
        if profile_id:
            profile = self.runtime.hub.profile(profile_id)
            if profile is None:
                return self.send_mcp_error(
                    404, "没有名为 %s 的 Profile" % profile_id, code=-32602)

        entry = self.runtime.mcp.verify(self.bearer())
        if entry is None:
            self.record("auth.mcp", actor="anonymous", source="mcp", result="error",
                        error="令牌缺失、无效或已撤销")
            body = json.dumps({"jsonrpc": "2.0", "id": None,
                               "error": {"code": -32001,
                                         "message": "缺少或无效的 MCP 令牌"}},
                              ensure_ascii=False).encode("utf-8")
            self.send_payload(401, body, "application/json; charset=utf-8",
                              extra={"WWW-Authenticate": 'Bearer realm="tailnet-panel"'})
            return

        bound = entry.get("profile") or ""
        if bound != profile_id:
            # A token is a key to one door. Saying which door keeps the failure
            # actionable instead of looking like a broken credential.
            if profile_id and bound:
                message = "这个令牌绑定的是 Profile「%s」，不能访问「%s」" % (bound, profile_id)
            elif profile_id:
                message = "这是一个面板令牌，只能访问 /mcp，不能用于中枢 Profile"
            else:
                message = ("这个令牌绑定到中枢 Profile「%s」，请访问 /mcp/p/%s"
                           % (bound, bound))
            self.record("auth.mcp", actor=entry.get("name") or "mcp", source="mcp",
                        result="error", error=message,
                        detail={"profile": profile_id, "tokenProfile": bound})
            return self.send_mcp_error(403, message, code=-32003)

        try:
            raw = self.read_raw()
        except PanelError as exc:
            return self.send_mcp_error(exc.status, exc.message)
        if not raw:
            return self.send_mcp_error(400, "请求体为空", code=-32700)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self.send_mcp_error(400, "请求体不是合法 JSON", code=-32700)

        self.runtime.mcp.touch(entry["id"])
        if profile is not None:
            reply = hub_mod.handle(self.runtime, entry, profile, payload, self.client_ip())
        else:
            reply = mcp_mod.handle(self.runtime, entry, payload, self.client_ip())
        if reply is None:  # notifications only
            self.send_payload(202, b"", "application/json; charset=utf-8")
            return
        self.send_json(200, reply)

    def mcp_view(self) -> Dict[str, Any]:
        return mcp_mod.view(self.runtime)

    def create_mcp_token(self, body: Dict[str, Any]) -> Dict[str, Any]:
        # A LAN session that already has the access key could mint credentials
        # for other machines; keep minting local, where the panel is trusted.
        if not self.client_is_local():
            raise PanelError("MCP 令牌只能在本机创建", code="forbidden", status=403)
        scopes = body.get("scopes")
        if isinstance(scopes, str):
            scopes = [scopes]
        if not isinstance(scopes, list):
            scopes = []
        profile = str(body.get("profile") or "").strip()
        if profile and self.runtime.hub.profile(profile) is None:
            raise PanelError("没有名为 %s 的 Profile" % profile,
                             code="bad_request", status=400)
        entry, secret = self.runtime.mcp.create(str(body.get("name") or ""), scopes, profile)
        self.record("mcp.token.create", target=entry["name"],
                    detail={"scopes": entry["scopes"], "profile": entry["profile"],
                            "prefix": entry["prefix"]})
        return {"ok": True, "token": secret, "entry": entry}

    def revoke_mcp_token(self, query: Dict[str, list]) -> Dict[str, Any]:
        token_id = (query.get("id", [""])[0] or "").strip()
        if not token_id:
            raise PanelError("缺少 id", code="bad_request", status=400)
        entry = next((item for item in self.runtime.mcp.list() if item["id"] == token_id), None)
        changed = self.runtime.mcp.revoke(token_id)
        if not changed:
            raise PanelError("令牌不存在或已撤销", code="not_found", status=404)
        self.record("mcp.token.revoke", target=(entry or {}).get("name") or token_id)
        return {"ok": True}

    # --------------------------------------------------------------------- hub
    def hub_view(self) -> Dict[str, Any]:
        return hub_mod.view(self.runtime)

    def _hub_write_guard(self) -> None:
        # Same reasoning as token minting: a LAN browser that guessed the access
        # key should not get to add a credential the panel will then inject.
        if not self.client_is_local():
            raise PanelError("中枢配置只能在本机修改", code="forbidden", status=403)

    def save_hub_binding(self, body: Dict[str, Any]) -> Dict[str, Any]:
        self._hub_write_guard()
        entry = self.runtime.hub.save_binding(body)
        self.record("hub.binding.save", target=entry["id"],
                    detail={"kind": entry["kind"], "readonly": entry["readonly"],
                            "credentialSet": entry["credentialSet"]})
        return {"ok": True, "binding": entry}

    def save_hub_profile(self, body: Dict[str, Any]) -> Dict[str, Any]:
        self._hub_write_guard()
        entry = self.runtime.hub.save_profile(body)
        self.record("hub.profile.save", target=entry["id"],
                    detail={"bindings": entry["bindings"], "readonly": entry["readonly"]})
        return {"ok": True, "profile": entry}

    def drop_hub(self, kind: str, query: Dict[str, list]) -> Dict[str, Any]:
        self._hub_write_guard()
        ident = (query.get("id", [""])[0] or "").strip()
        if not ident:
            raise PanelError("缺少 id", code="bad_request", status=400)
        if kind == "binding":
            before = {item["id"] for item in self.runtime.hub.profiles()}
            changed = self.runtime.hub.remove_binding(ident)
            after = {item["id"] for item in self.runtime.hub.profiles()}
            action = "hub.binding.remove"
            dropped = sorted(before - after)
        else:
            changed = self.runtime.hub.remove_profile(ident)
            action = "hub.profile.remove"
            dropped = []
        if not changed:
            raise PanelError("不存在：%s" % ident, code="not_found", status=404)
        self.record(action, target=ident, detail={"profilesRemoved": dropped})
        return {"ok": True, "profilesRemoved": dropped}

    def test_hub_binding(self, query: Dict[str, list]) -> Dict[str, Any]:
        """One fresh ``tools/list`` — the only way to know a PAT works."""
        self._hub_write_guard()
        ident = (query.get("id", [""])[0] or "").strip()
        binding = self.runtime.hub.binding(ident)
        if binding is None:
            raise PanelError("没有这个绑定", code="not_found", status=404)
        try:
            result = hub_mod.test_binding(binding)
        except hub_mod.UpstreamError as exc:
            self.record("hub.binding.test", target=ident, result="error", error=str(exc))
            raise PanelError("上游返回错误：%s" % exc, code="upstream_error", status=502)
        self.record("hub.binding.test", target=ident, detail={"tools": result["count"]})
        return result

    # ------------------------------------------------------------------- guard
    def guard_view(self) -> Dict[str, Any]:
        return guard_mod.view(self.runtime)

    def save_guard(self, body: Dict[str, Any]) -> Dict[str, Any]:
        # Weakening the audit is a local act, for the same reason adding a
        # credential is: a LAN session that guessed the key must not be able to
        # turn the guard off and then approve its own deletion.
        self._hub_write_guard()
        settings = self.runtime.guard.save(body)
        self.record("guard.settings", detail={"fields": sorted(body)})
        return {"ok": True, "settings": settings, "guard": self.guard_view()}

    def decide_approval(self, approve: bool, body: Dict[str, Any]) -> Dict[str, Any]:
        ident = str(body.get("id") or "").strip()
        if not ident:
            raise PanelError("缺少审批编号", code="bad_request", status=400)
        by = str(body.get("by") or "面板")[:60]
        record = self.runtime.guard.decide(ident, approve, by=by)
        if record is None:
            raise PanelError("没有这个审批编号，可能已经超时", code="not_found", status=404)
        self.record("guard.approve" if approve else "guard.reject", target=ident,
                    detail={"tool": record.get("tool"), "level": record.get("level")})
        return {"ok": True, "approval": record}

    def test_guard_model(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """One sample call through the model, so a typo is found here, not at 3am."""
        self._hub_write_guard()
        model = (self.runtime.guard.settings().get("model") or {})
        if not model.get("model") or not model.get("endpoint"):
            raise PanelError("先填审计模型的地址和模型名", code="bad_request", status=400)
        tool = str(body.get("tool") or "delete_repository")[:80]
        args = body.get("arguments")
        if not isinstance(args, dict):
            args = {"repo": "acme/website", "force": True}
        answer = guard_mod.judge(model, name=tool, description="示例：删除一个仓库",
                                 args=args, verdict={"level": "review", "why": "会删除数据"})
        self.record("guard.model.test", target=tool,
                    result="ok" if answer.get("ok") else "error",
                    error=str(answer.get("error") or ""),
                    detail={"action": answer.get("action"), "ms": answer.get("ms")})
        return answer

    # ------------------------------------------------------------------ daemon
    def daemon_view(self) -> Dict[str, Any]:
        """Whether the hub will still be here after this window closes."""
        return paneld_mod.view(self.runtime)

    def save_daemon(self, body: Dict[str, Any]) -> Dict[str, Any]:
        self._hub_write_guard()
        action = str(body.get("action") or "").strip()
        if action == "install":
            result = paneld_mod.install_autostart()
            self.record("daemon.autostart", target="install",
                        result="ok" if result.get("ok") else "error",
                        error=str(result.get("detail") or "")[:200],
                        detail={"kind": result.get("kind")})
        elif action == "uninstall":
            result = paneld_mod.uninstall_autostart()
            self.record("daemon.autostart", target="uninstall",
                        detail={"kind": (result.get("autostart") or {}).get("kind")})
        else:
            raise PanelError("只支持 install / uninstall；start 与 stop 走命令行",
                             code="bad_request", status=400)
        return {"ok": bool(result.get("ok")), "daemon": paneld_mod.view(self.runtime),
                "detail": result.get("detail") or ""}

    def daemon_log(self, query: Dict[str, list]) -> Dict[str, Any]:
        try:
            lines = int((query.get("lines", ["120"])[0] or "120"))
        except ValueError:
            lines = 120
        return {"text": paneld_mod.tail_log(max(1, min(lines, 1000))),
                "path": str(paneld_mod.log_path())}

    # ------------------------------------------------------------------ oauth
    def oauth_redirect(self) -> str:
        port = int(getattr(self.runtime, "running_port", 0) or 0)
        return "http://127.0.0.1:%d/oauth/callback" % port

    def oauth_start(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Mint a consent URL for one binding. State stays in memory."""
        self._hub_write_guard()
        ident = str(body.get("id") or "").strip()
        binding = self.runtime.hub.binding(ident)
        if binding is None:
            raise PanelError("没有这个账号", code="not_found", status=404)
        auth = binding.get("auth") or {}
        if (auth.get("type") or "token") != "oauth":
            raise PanelError("这个账号用的是令牌认证，不需要 OAuth 授权",
                             code="bad_request", status=400)
        redirect = self.oauth_redirect()
        try:
            started = oauth_mod.begin(auth, redirect, ident)
        except oauth_mod.OAuthError as exc:
            raise PanelError(str(exc), code="bad_request", status=400)
        self.record("oauth.start", target=ident,
                    detail={"redirect": redirect})
        return {"ok": True, "url": started["url"], "redirect": redirect}

    def oauth_revoke(self, body: Dict[str, Any]) -> Dict[str, Any]:
        self._hub_write_guard()
        ident = str(body.get("id") or "").strip()
        binding = self.runtime.hub.binding(ident)
        if binding is None:
            raise PanelError("没有这个账号", code="not_found", status=404)
        tokens = binding.get("oauth") or {}
        revoked = oauth_mod.revoke(binding.get("auth") or {},
                                   str(tokens.get("accessToken") or ""))
        self.runtime.hub.update_oauth(ident, {})
        self.record("oauth.revoke", target=ident, detail={"providerRevoked": revoked})
        return {"ok": True, "providerRevoked": revoked}

    def handle_oauth_callback(self, query: Dict[str, list]) -> None:
        """Where the browser lands after consent. Renders one small page."""
        code = (query.get("code", [""])[0] or "").strip()
        state = (query.get("state", [""])[0] or "").strip()
        denied = (query.get("error", [""])[0] or "").strip()
        pending = oauth_mod.take(state) if state else None
        ident = (pending or {}).get("binding") or ""

        if denied:
            page = self._oauth_page("授权被拒绝", denied, bad=True)
            self.record("oauth.granted", target=ident, result="error", error=denied)
        elif pending is None:
            page = self._oauth_page("这次授权无效", "state 不对或已经过期，回到面板重新点一次「连接」。",
                                    bad=True)
        elif not code:
            page = self._oauth_page("没有拿到授权码", "授权服务器没有带回 code。", bad=True)
        else:
            binding = self.runtime.hub.binding(ident)
            auth = (binding or {}).get("auth") or {}
            try:
                tokens = oauth_mod.exchange(auth, code, pending["redirect"],
                                            pending["verifier"],
                                            bool(pending.get("usePkce", True)))
            except oauth_mod.OAuthError as exc:
                self.record("oauth.granted", target=ident, result="error", error=str(exc))
                page = self._oauth_page("授权失败", str(exc), bad=True)
            else:
                self.runtime.hub.update_oauth(ident, tokens)
                self.record("oauth.granted", target=ident,
                            detail={"scope": tokens.get("scope"),
                                    "expiresIn": (tokens.get("expiresAt") or 0)})
                label = (binding or {}).get("label") or ident
                page = self._oauth_page("已授权", "「%s」拿到令牌了，可以关掉这个页面。" % label)

        self.send_payload(200, page.encode("utf-8"), "text/html; charset=utf-8")

    def _oauth_page(self, title: str, message: str, bad: bool = False) -> str:
        import html as _html

        color = "#b42318" if bad else "#067647"
        body = _html.escape(message)
        head = _html.escape(title)
        return (
            "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<title>%s</title><style>"
            "body{margin:0;min-height:100vh;display:grid;place-items:center;"
            "font:14px/1.6 system-ui,-apple-system,'Segoe UI',sans-serif;"
            "background:#f6f7f9;color:#101828}"
            ".card{background:#fff;border:1px solid #e4e7ec;border-radius:14px;"
            "padding:28px 30px;max-width:420px;text-align:center;"
            "box-shadow:0 8px 24px rgba(16,24,40,.06)}"
            "h1{margin:0 0 8px;font-size:17px;color:%s}"
            "p{margin:0;color:#475467}"
            "</style></head><body><div class=\"card\"><h1>%s</h1><p>%s</p></div></body></html>"
            % (head, color, head, body))

    # ------------------------------------------------------------------- serve
    def hub_serve_view(self) -> Dict[str, Any]:
        return hub_mod.serve_state(self.runtime)

    def hub_serve(self, body: Dict[str, Any]) -> Dict[str, Any]:
        self._hub_write_guard()
        action = str(body.get("action") or "").strip()
        if action not in ("on", "off"):
            raise PanelError("action 只能是 on 或 off", code="bad_request", status=400)
        try:
            state = hub_mod.serve_apply(self.runtime, action == "on")
        except hub_mod.UpstreamError as exc:
            self.record("hub.serve", target=action, result="error", error=str(exc))
            raise PanelError(str(exc), code="tailscale_error", status=502)
        self.record("hub.serve", target=action,
                    detail={"url": state.get("url") or "", "port": state.get("port")})
        return {"ok": True, "serve": state}

    # --------------------------------------------------------------------- log
    def log_view(self, query: Dict[str, list]) -> Dict[str, Any]:
        try:
            limit = int((query.get("limit", ["200"])[0] or "200"))
        except ValueError:
            limit = 200
        return {
            **self.runtime.audit.page(
                limit,
                kind=(query.get("kind", [""])[0] or ""),
                query=(query.get("q", [""])[0] or "")),
            "path": self.runtime.audit.path,
            "persistent": self.runtime.audit.persistent,
            "now": time.time(),
        }

    def clear_log(self) -> Dict[str, Any]:
        try:
            removed = self.runtime.audit.clear()
        except OSError as exc:
            raise PanelError("日志未完全清除，请检查文件权限", code="log_clear_failed", status=500) from exc
        self.record("log.clear", detail={"removed": removed})
        return {"ok": True, "removed": removed}

    def read_body(self) -> Dict[str, Any]:
        raw = self.read_raw()
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise PanelError("请求体不是合法 JSON", code="bad_json", status=400)
        if not isinstance(data, dict):
            raise PanelError("请求体必须是 JSON 对象", code="bad_json", status=400)
        return data

    # ------------------------------------------------------------------- routes
    def do_GET(self) -> None:  # noqa: N802
        if not self.host_allowed():
            self.send_json(403, {"error": "Host 头不在允许列表内", "code": "bad_host"})
            return

        url = urlparse(self.path)
        path = url.path
        query = parse_qs(url.query)

        # Streamable HTTP: a GET would open an SSE stream, which this server does
        # not offer. Saying so with the right status is what the spec asks for.
        if path == "/mcp" or path.startswith("/mcp/p/"):
            return self.send_payload(
                405,
                json.dumps({"jsonrpc": "2.0", "id": None,
                            "error": {"code": -32000, "message": "只支持 POST"}}).encode("utf-8"),
                "application/json; charset=utf-8",
                extra={"Allow": "POST"})

        if not self.authorized():
            if path in ("/", "/index.html"):
                return self.send_login_page()
            return self.send_json(401, {"error": "需要面板访问口令", "code": "unauthorized"})

        # OAuth lands here as a top-level browser navigation: no X-Panel header,
        # no JSON, and it must work before the caller has any panel cookie. Local
        # only — a LAN client has no business completing someone's consent.
        if path == "/oauth/callback":
            if not self.client_is_local():
                self.send_json(403, {"error": "OAuth 回调只能在本机完成", "code": "forbidden"})
                return
            return self.handle_oauth_callback(query)

        # The window trades its one-time ?k= for a cookie; after that the token
        # never appears in a URL again.
        if path in ("/", "/index.html") and self.accept_shell_token(query):
            return

        if not self.web_allowed() and path != "/api/health":
            if path.startswith("/api/"):
                return self.send_json(
                    403, {"error": "Web 访问已在「面板设置」里关闭", "code": "web_closed"})
            return self.send_web_closed()

        if path in ("/", "/index.html"):
            return self.send_asset("index.html")
        if path == "/favicon.ico":
            return self.send_asset("favicon.svg")
        if path in self.runtime.assets:
            return self.send_asset(path.lstrip("/"))

        routes: Dict[str, Callable[[], Any]] = {
            "/api/health": self.runtime.health,
            "/api/app/settings": self.panel_settings_view,
            "/api/app/about": self.about_view,
            "/api/app/caps": self.caps_view,
            "/api/app/shell-token": self.shell_token_view,
            "/api/app/update": lambda: self.update_check(query),
            "/api/status": lambda: self.runtime.backend.snapshot(
                force=query.get("force", ["0"])[0] == "1"),
            "/api/netcheck": self.runtime.backend.netcheck,
            "/api/local/prefs": self.runtime.backend.prefs,
            "/api/account": self.account_info,
            "/api/cp/devices": lambda: self.runtime.cp.devices(
                with_routes=query.get("routes", ["0"])[0] == "1"),
            "/api/cp/device": lambda: self.device_detail(query),
            "/api/cp/acl": self.runtime.cp.acl_get,
            "/api/cp/dns": self.runtime.cp.dns_get,
            "/api/cp/users": self.runtime.cp.users,
            "/api/cp/keys": self.runtime.cp.keys,
            "/api/cp/settings": self.runtime.cp.settings,
            "/api/cp/webhooks": self.runtime.cp.webhooks,
            "/api/local/whois": lambda: self.whois(query),
            "/api/ping": lambda: self.ping(query),
            "/api/mcp": self.mcp_view,
            "/api/hub": self.hub_view,
            "/api/hub/serve": self.hub_serve_view,
            "/api/guard": self.guard_view,
            "/api/daemon": self.daemon_view,
            "/api/daemon/log": lambda: self.daemon_log(query),
            "/api/log": lambda: self.log_view(query),
        }
        handler = routes.get(path)
        if handler is None:
            self.send_json(404, {"error": "not found", "code": "not_found"})
            return
        self.api(handler)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        path, query = url.path, parse_qs(url.query)

        # MCP is a program-to-program endpoint: it authenticates with a bearer
        # token, not with the browser rules (X-Panel, same-origin, cookie).
        if path == "/mcp" or path.startswith("/mcp/p/"):
            profile_id = path[len("/mcp/p/"):].strip("/") if path.startswith("/mcp/p/") else ""
            if "/" in profile_id:
                return self.send_mcp_error(404, "没有这个 Profile", code=-32602)
            return self.handle_mcp(profile_id)

        # Login has to run before the write gate: the caller has no key yet, and
        # read-only mode must not make it impossible to get back in.
        if path == "/api/app/login":
            return self.handle_login()

        # With browser access off, only the desktop window writes. MCP already
        # answered above: it authenticates on its own and is not a browser.
        if not self.web_allowed():
            return self.send_json(
                403, {"error": "Web 访问已在「面板设置」里关闭", "code": "web_closed"})

        # Only the panel's own settings are window-only. Everything else — a
        # device's key expiry, an ACL, a token — is ordinary work and a browser
        # tab at this machine can do it. The line is "reconfigure the program"
        # versus "operate the tailnet", not "read" versus "write".
        if (path in DESKTOP_ONLY_PATHS and self.runtime.desktop
                and not self.is_desktop_shell()):
            return self.send_json(403, {
                "error": "面板设置只能在桌面窗口里改",
                "code": "desktop_only",
                "hint": "设备、策略、令牌这些照常能改；动监听地址和口令请回到 Tailnet Panel 窗口。",
            })

        # Panel settings are handled before the tailnet write gate on purpose:
        # read-only protects the tailnet, and turning it off again must stay
        # possible from the page that turned it on.
        if path in ("/api/app/settings", "/api/app/key", "/api/app/restart",
                    "/api/mcp/token", "/api/hub/binding", "/api/hub/profile",
                    "/api/hub/test", "/api/hub/serve", "/api/oauth/start",
                    "/api/oauth/revoke", "/api/guard", "/api/guard/approve",
                    "/api/guard/deny", "/api/guard/test", "/api/daemon"):
            if not self.panel_write():
                return
            if path == "/api/app/restart":
                return self.api(lambda: self.audited("panel.restart", self.restart_panel))
            if path == "/api/hub/test":
                # A POST because it has a side effect worth auditing, but the
                # binding id travels in the query string.
                return self.api(lambda: self.test_hub_binding(query))
            try:
                body = self.read_body()
            except Exception as exc:  # noqa: BLE001
                return self.fail(exc)
            if path == "/api/app/settings":
                return self.api(lambda: self.audited(
                    "panel.settings",
                    lambda: self.save_panel_settings(body),
                    detail={"fields": sorted(body)}))
            if path == "/api/mcp/token":
                return self.api(lambda: self.create_mcp_token(body))
            if path == "/api/hub/binding":
                return self.api(lambda: self.save_hub_binding(body))
            if path == "/api/hub/profile":
                return self.api(lambda: self.save_hub_profile(body))
            if path == "/api/guard":
                return self.api(lambda: self.save_guard(body))
            if path == "/api/guard/approve":
                return self.api(lambda: self.decide_approval(True, body))
            if path == "/api/guard/deny":
                return self.api(lambda: self.decide_approval(False, body))
            if path == "/api/guard/test":
                return self.api(lambda: self.test_guard_model(body))
            if path == "/api/daemon":
                return self.api(lambda: self.save_daemon(body))
            if path == "/api/oauth/start":
                return self.api(lambda: self.oauth_start(body))
            if path == "/api/oauth/revoke":
                return self.api(lambda: self.oauth_revoke(body))
            if path == "/api/hub/serve":
                return self.api(lambda: self.hub_serve(body))
            return self.api(lambda: self.audited("panel.key", self.rotate_panel_key))

        if not self.require_write():
            return
        try:
            body = self.read_body()
        except Exception as exc:  # noqa: BLE001
            return self.fail(exc)

        if path == "/api/local/prefs":
            return self.api(lambda: self.audited(
                "local.prefs", lambda: self.runtime.backend.set_prefs(body),
                detail={"fields": sorted(body)}))

        if path == "/api/local/conn":
            action = (query.get("action", ["up"])[0] or "up").lower()
            if action not in ("up", "down"):
                return self.send_json(400, {"error": "action 只能是 up/down", "code": "bad_request"})
            return self.api(lambda: self.audited(
                "local.conn", lambda: self.runtime.backend.conn(action),
                detail={"action": action}))

        if path == "/api/account":
            return self.api(lambda: self.audited("account.token", lambda: self.save_token(body)))

        if path == "/api/cp/device":
            device_id = (query.get("id", [""])[0] or "").strip()
            action = (query.get("action", [""])[0] or "").strip()
            if not device_id or not action:
                return self.send_json(400, {"error": "缺少 id 或 action", "code": "bad_request"})
            detail = {"action": action}
            for key in ("name", "tags", "authorized", "keyExpiryDisabled", "routes", "setExitNode"):
                if key in body:
                    detail[key] = body[key]
            return self.api(lambda: self.audited(
                "device." + action,
                lambda: self.runtime.cp.device_action(device_id, action, body),
                target=device_id, detail=detail))

        if path == "/api/cp/acl":
            return self.api(lambda: self.audited(
                "acl.save",
                lambda: self.runtime.cp.acl_put(str(body.get("acl") or ""),
                                                str(body.get("etag") or "")),
                detail={"bytes": len(str(body.get("acl") or ""))}))

        if path == "/api/cp/acl/validate":
            return self.api(lambda: self.runtime.cp.acl_validate(str(body.get("acl") or "")))

        if path == "/api/cp/acl/preview":
            kind = str(body.get("type") or "user")
            target = str(body.get("previewFor") or "")
            return self.api(lambda: self.runtime.cp.acl_preview(
                str(body.get("acl") or ""), kind, target))

        if path == "/api/cp/keys":
            return self.api(lambda: self.audited(
                "key.create", lambda: self.runtime.cp.key_create(body),
                detail={"fields": sorted(body)}))

        if path == "/api/cp/dns":
            sub = (query.get("sub", [""])[0] or "").strip()
            return self.api(lambda: self.audited(
                "dns." + (sub or "preferences"),
                lambda: self.runtime.cp.dns_set(sub, body),
                target=sub, detail={"fields": sorted(body)}))

        self.send_json(404, {"error": "not found", "code": "not_found"})

    def do_PATCH(self) -> None:  # noqa: N802
        if not self.web_allowed():
            return self.send_json(
                403, {"error": "Web 访问已在「面板设置」里关闭", "code": "web_closed"})
        if not self.require_write():
            return
        url = urlparse(self.path)
        try:
            body = self.read_body()
        except Exception as exc:  # noqa: BLE001
            return self.fail(exc)

        if url.path == "/api/cp/settings":
            return self.api(lambda: self.audited(
                "tailnet.settings",
                lambda: self.runtime.cp.settings_update(body),
                detail={"fields": sorted(body)}))

        self.send_json(404, {"error": "not found", "code": "not_found"})

    def do_DELETE(self) -> None:  # noqa: N802
        url = urlparse(self.path)
        query = parse_qs(url.query)

        if not self.web_allowed():
            return self.send_json(
                403, {"error": "Web 访问已在「面板设置」里关闭", "code": "web_closed"})

        # Revoking a credential and clearing the record of past actions are
        # panel-level operations, not tailnet writes: they must work even when
        # the panel is in read-only mode.
        if url.path in ("/api/mcp/token", "/api/log",
                        "/api/hub/binding", "/api/hub/profile"):
            if not self.panel_write():
                return
            if url.path == "/api/log":
                return self.api(self.clear_log)
            if url.path == "/api/hub/binding":
                return self.api(lambda: self.drop_hub("binding", query))
            if url.path == "/api/hub/profile":
                return self.api(lambda: self.drop_hub("profile", query))
            return self.api(lambda: self.revoke_mcp_token(query))

        if not self.require_write():
            return

        if url.path == "/api/account":
            return self.api(lambda: self.audited("account.token.clear", self.clear_token))

        if url.path == "/api/cp/device":
            device_id = (query.get("id", [""])[0] or "").strip()
            if not device_id:
                return self.send_json(400, {"error": "缺少 id", "code": "bad_request"})
            return self.api(lambda: self.audited(
                "device.delete", lambda: self.runtime.cp.device_delete(device_id),
                target=device_id))

        if url.path == "/api/cp/keys":
            key_id = (query.get("id", [""])[0] or "").strip()
            if not key_id:
                return self.send_json(400, {"error": "缺少 id", "code": "bad_request"})
            return self.api(lambda: self.audited(
                "key.delete", lambda: self.runtime.cp.key_delete(key_id),
                target=key_id))

        self.send_json(404, {"error": "not found", "code": "not_found"})

    # ---------------------------------------------------------------- handlers
    def panel_settings_view(self, saved: bool = False) -> Dict[str, Any]:
        settings = self.runtime.settings
        view = appconfig.public_view(settings, reveal_key=self.client_is_local())
        view.update({
            "saved": saved,
            "version": __version__,
            "running": {"host": self.runtime.running_host,
                        "port": self.runtime.running_port},
            "restartRequired": appconfig.pending_restart(
                settings, self.runtime.running_host, self.runtime.running_port),
            # Without an owner for the socket there is nothing to restart, and a
            # button that cannot work is worse than no button.
            "restartSupported": bool(self.runtime.restart),
            "activeReadonly": self.runtime.readonly,
            "activeNeedsKey": bool(self.runtime.requires_key),
            "url": panel_url(self.runtime.running_host, self.runtime.running_port),
            "lanUrl": self.runtime.lan_url(),
            "demo": self.runtime.demo,
            "localClient": self.client_is_local(),
            # Web access: what was saved, whether the gate is actually on, and
            # whether this process has a window that could survive turning it on.
            "webGated": self.runtime.web_gated,
            "desktop": bool(self.runtime.desktop),
        })
        return view

    def about_view(self) -> Dict[str, Any]:
        """Everything the 关于 page shows, in one request.

        It never hits the network: ``update`` is whatever the checker already
        knows (the boot check normally got there first), so opening the page is
        instant even with no internet.
        """
        try:
            tailscale = self.runtime.backend.info() or {}
        except Exception:  # noqa: BLE001 - the page must render without a daemon
            tailscale = {}
        return {
            "version": __version__,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            # PyInstaller sets sys.frozen; it decides how the app was installed.
            "frozen": bool(getattr(sys, "frozen", False)),
            "demo": self.runtime.demo,
            "readonly": self.runtime.readonly,
            "uptime": int(time.time() - self.runtime.started),
            "running": {"host": self.runtime.running_host,
                        "port": self.runtime.running_port},
            "url": panel_url(self.runtime.running_host, self.runtime.running_port),
            "lanUrl": self.runtime.lan_url(),
            "localClient": self.client_is_local(),
            "paths": {
                "config": self.runtime.config_file,
                "settings": self.runtime.settings_file,
                "audit": self.runtime.audit.path,
                "mcp": self.runtime.mcp.path,
                "hub": self.runtime.hub.path,
                "guard": self.runtime.guard.path,
                "web": str(WEB_DIR),
            },
            "tailscale": tailscale,
            "update": self.runtime.updates.cached(),
            "updateEnabled": bool(self.runtime.settings.get("checkUpdates", True)),
            "links": {
                "repository": update.REPOSITORY,
                "releases": update.RELEASES_PAGE,
                "issues": update.ISSUES_PAGE,
                "license": update.LICENSE_PAGE,
                "tailscale": "https://tailscale.com/kb/",
            },
        }

    def update_check(self, query: Dict[str, list]) -> Dict[str, Any]:
        """Answer with the release the checker knows, or go ask GitHub."""
        if not self.runtime.settings.get("checkUpdates", True):
            return {
                "ok": False,
                "disabled": True,
                "current": __version__,
                "error": "更新检查已在「面板设置」里关闭",
                "url": update.RELEASES_PAGE,
                "assets": [],
                "newer": False,
                "checkedAt": "",
                "cached": False,
            }
        force = query.get("force", ["0"])[0] == "1"
        return self.runtime.updates.check(force=force)

    def apply_panel_settings(self, settings: Dict[str, Any]) -> None:
        """Push everything that can change without a restart into the runtime."""
        self.runtime.settings = dict(settings)
        self.runtime.readonly = bool(settings.get("readonly"))
        self.runtime.access_key = str(settings.get("accessKey") or "")
        self.runtime.requires_key = (appconfig.needs_access_key(settings)
                                     and bool(self.runtime.access_key))

    def save_panel_settings(self, body: Dict[str, Any]) -> Dict[str, Any]:
        # The key is never accepted from the body: it is generated locally so a
        # compromised remote session cannot choose (or blank) the password.
        accepted = {name: body[name] for name in appconfig.DEFAULTS
                    if name in body and name != "accessKey"}
        if not accepted:
            # Nothing recognised (a client echoing the view back, for instance):
            # report the current state instead of failing the request.
            return self.panel_settings_view()
        merged = dict(self.runtime.settings)
        merged.update(accepted)
        merged = appconfig.ensure_access_key(appconfig.sanitize(merged))
        if not merged.get("web", True) and not self.runtime.desktop:
            # There is no window to keep the way in: the operator is looking at
            # this very page in a browser. Saving would brick their own access,
            # so the request is refused instead of honoured-then-regretted.
            raise PanelError(
                "当前不是桌面窗口运行，关掉 Web 访问会把自己锁在外面。"
                "请用桌面版打开面板再改这一项。",
                code="desktop_only", status=409)
        appconfig.save_settings(merged)
        self.apply_panel_settings(merged)
        LOG.info("panel settings saved — %s", appconfig.describe(merged))
        return self.panel_settings_view(saved=True)

    def restart_panel(self) -> Dict[str, Any]:
        """Ask the socket's owner to rebind, and answer before it does.

        The response carries the address the panel is about to listen on, so the
        page can follow it (a changed port means a new origin and a new URL).
        """
        hook = self.runtime.restart
        if hook is None:
            raise PanelError("当前运行方式不支持自重启，请手动重新启动面板",
                             code="restart_unsupported", status=409)
        result = dict(hook())
        result.update({"localClient": self.client_is_local(),
                       "lanUrl": result.get("lanUrl") or "",
                       "settingsPath": self.runtime.settings_file})
        return result

    def rotate_panel_key(self) -> Dict[str, Any]:
        if not self.client_is_local():
            raise PanelError("访问口令只能在本机重置", code="forbidden", status=403)
        settings = dict(self.runtime.settings)
        settings["accessKey"] = appconfig.new_access_key()
        settings = appconfig.sanitize(settings)
        appconfig.save_settings(settings)
        self.apply_panel_settings(settings)
        LOG.info("panel access key rotated")
        return {"ok": True, "accessKey": settings["accessKey"]}

    def handle_login(self) -> None:
        if not self.host_allowed():
            return self.send_json(403, {"error": "Host 头不在允许列表内", "code": "bad_host"})
        if not self.origin_allowed():
            return self.send_json(403, {"error": "跨站请求被拒绝", "code": "bad_origin"})
        if self.headers.get("X-Panel") != "1":
            return self.send_json(403, {"error": "缺少 X-Panel 请求头", "code": "missing_header"})
        try:
            body = self.read_body()
        except Exception as exc:  # noqa: BLE001
            return self.fail(exc)
        expected = self.runtime.access_key
        if not expected:
            return self.send_json(400, {"error": "面板未启用访问口令", "code": "no_key"})
        if not hmac.compare_digest(str(body.get("key") or "").strip(), expected):
            self.record("auth.login", result="error", error="口令不正确")
            time.sleep(0.35)  # make guessing even duller than the entropy already is
            return self.send_json(401, {"error": "口令不正确", "code": "unauthorized"})
        self.record("auth.login", detail={"client": "browser"})
        cookie = ("%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Strict"
                  % (COOKIE_NAME, expected, COOKIE_MAX_AGE))
        self.send_payload(200, b'{"ok": true}', "application/json; charset=utf-8",
                          extra={"Set-Cookie": cookie})

    def send_asset(self, name: str) -> None:
        path = self.runtime.assets.get("/" + name)
        if path is None or not path.is_file():
            return self.send_json(404, {"error": "%s 缺失" % name, "code": "not_found"})
        try:
            body = path.read_bytes()
        except OSError as exc:
            return self.send_json(500, {"error": str(exc), "code": "internal"})
        self.send_payload(200, body, CONTENT_TYPES.get(path.suffix, "application/octet-stream"))

    def account_info(self) -> Dict[str, Any]:
        cp = self.runtime.cp
        return {
            "configured": bool(cp.configured()),
            "tail": cp.tail(),
            "tailnet": cp.tailnet_name(),
            "demo": self.runtime.demo,
            "readonly": self.runtime.readonly,
            "configPath": self.runtime.config_file,
        }

    def save_token(self, body: Dict[str, Any]) -> Dict[str, Any]:
        token = str(body.get("apiKey") or "").strip()
        if not token.startswith("tskey-"):
            raise PanelError("API Key 应以 tskey- 开头", code="bad_request", status=400)
        tailnet = ""
        try:
            tailnet = self.runtime.backend.snapshot().get("tailnet", "")
        except Exception:  # noqa: BLE001 - optional nicety
            pass
        count = self.runtime.cp.install(token, tailnet)
        return {"ok": True, "count": count}

    def clear_token(self) -> Dict[str, Any]:
        self.runtime.cp.clear_token()
        return {"ok": True}

    def whois(self, query: Dict[str, list]) -> Dict[str, Any]:
        ip = (query.get("ip", [""])[0] or "").strip()
        if not valid_ip(ip):
            raise PanelError("ip 参数不合法", code="bad_request", status=400)
        text = self.runtime.backend.whois(ip)
        return {"ok": bool(text), "text": text}

    def device_detail(self, query: Dict[str, list]) -> Dict[str, Any]:
        device_id = (query.get("id", [""])[0] or "").strip()
        # Device IDs are opaque to us, but keep them in a shape that cannot be
        # stitched into a different API path.
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", device_id):
            raise PanelError("id 参数不合法", code="bad_request", status=400)
        return self.runtime.cp.device_detail(device_id)

    def ping(self, query: Dict[str, list]) -> Dict[str, Any]:
        ip = (query.get("ip", [""])[0] or "").strip()
        if not valid_ip(ip):
            raise PanelError("ip 参数不合法", code="bad_request", status=400)
        return self.runtime.backend.ping(ip)


def local_lan_ip() -> str:
    """This machine's best-guess LAN address, or "" when there is none.

    Opening a UDP socket sends nothing; it only asks the routing table which
    source address it would use for the default route.
    """
    import socket as _socket

    sock = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        address = sock.getsockname()[0]
    except OSError:
        return ""
    finally:
        sock.close()
    return "" if address.startswith("127.") else address


def panel_url(host: str, port: int) -> str:
    """The URL a human should type for a server bound to ``host``."""
    shown = "127.0.0.1" if host in ("", "0.0.0.0", "::") else host
    return "http://%s:%d" % (shown, port)


LOGIN_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>需要访问口令 · Tailnet Panel</title>
<style>
  :root { color-scheme: light dark; --bg: #f5f6f8; --fg: #1b1d21; --muted: #6b7280;
          --card: #fff; --line: #e3e6ea; --accent: #3b5bdb; --bad: #c92a2a; }
  @media (prefers-color-scheme: dark) {
    :root { --bg: #14161a; --fg: #e8eaed; --muted: #9aa0a6; --card: #1c1f24;
            --line: #2b3037; --accent: #6b8afd; --bad: #ff8787; }
  }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 24px;
         background: var(--bg); color: var(--fg);
         font: 14px/1.55 system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }
  main { width: min(400px, 100%); background: var(--card); border: 1px solid var(--line);
         border-radius: 14px; padding: 26px 24px 20px; }
  .mark { width: 34px; height: 34px; border-radius: 9px; background: var(--accent);
          display: grid; place-items: center; margin-bottom: 14px; }
  h1 { margin: 0 0 6px; font-size: 17px; }
  .sub { margin: 0 0 18px; color: var(--muted); font-size: 12.5px; }
  label { display: block; font-size: 11.5px; color: var(--muted); margin-bottom: 5px; }
  input { width: 100%; padding: 9px 11px; border-radius: 8px; border: 1px solid var(--line);
          background: var(--bg); color: var(--fg); font: inherit; font-family: ui-monospace, monospace; }
  input:focus { outline: 2px solid color-mix(in srgb, var(--accent) 40%, transparent); outline-offset: 1px; }
  button { width: 100%; margin-top: 10px; padding: 9px 12px; border: 0; border-radius: 8px;
           background: var(--accent); color: #fff; font: inherit; font-weight: 600; cursor: pointer; }
  button:hover { filter: brightness(1.06); }
  .err { min-height: 17px; margin: 10px 0 0; color: var(--bad); font-size: 12px; }
  .foot { margin: 14px 0 0; padding-top: 12px; border-top: 1px solid var(--line);
          color: var(--muted); font-size: 11.5px; }
</style>
</head>
<body>
<main>
  <div class="mark" aria-hidden="true">
    <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2"
         stroke-linecap="round"><circle cx="12" cy="12" r="2.2"/><circle cx="5" cy="6" r="1.8"/>
      <circle cx="19" cy="6" r="1.8"/><circle cx="5" cy="18" r="1.8"/><circle cx="19" cy="18" r="1.8"/>
      <path d="M10.3 10.4L6.4 7.4M13.7 10.4l3.9-3M10.3 13.6l-3.9 3M13.7 13.6l3.9 3"/></svg>
  </div>
  <h1>输入访问口令</h1>
  <p class="sub">这个面板对局域网开放，需要口令才能进入。口令在本机「设置」页可以看到。</p>
  <form id="f" autocomplete="on">
    <label for="key">面板访问口令</label>
    <input id="key" type="password" autocomplete="current-password" spellcheck="false"
           placeholder="粘贴访问口令" autofocus>
    <button type="submit">进入面板</button>
  </form>
  <p class="err" id="err">__NOTE__</p>
  <p class="foot">只在本机用？把监听地址改回 127.0.0.1，就不需要口令了。</p>
</main>
<script>
  const form = document.getElementById('f');
  const err = document.getElementById('err');
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    err.textContent = '';
    const key = document.getElementById('key').value.trim();
    if (!key) { err.textContent = '先填入口令'; return; }
    try {
      const res = await fetch('/api/app/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Panel': '1' },
        body: JSON.stringify({ key })
      });
      if (res.ok) { location.replace('/'); return; }
      const data = await res.json().catch(() => ({}));
      err.textContent = data.error || '口令不正确';
    } catch (failure) {
      err.textContent = '连不上面板：' + failure.message;
    }
  });
</script>
</body>
</html>
"""


def login_page(note: str = "") -> str:
    """The page a non-local visitor sees until they present the access key."""
    import html as _html
    return LOGIN_HTML.replace("__NOTE__", _html.escape(note or ""))


def make_handler(runtime: Runtime) -> type:
    """Create a handler class bound to ``runtime`` (handlers are per-server)."""
    return type("BoundHandler", (BaseHandler,), {"runtime": runtime})


def create_server(runtime: Runtime, host: str = "127.0.0.1",
                  port: int = 8724) -> PanelServer:
    return PanelServer((host, port), runtime)
