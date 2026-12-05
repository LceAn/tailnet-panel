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

import ipaddress
import json
import logging
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import __version__
from .config import config_path
from .errors import PanelError, ReadOnlyError

LOG = logging.getLogger("tailnet_panel")

WEB_DIR = Path(__file__).resolve().parent / "web"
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
                 readonly: bool = False, demo: bool = False) -> None:
        self.backend = backend
        self.cp = controlplane
        self.readonly = readonly
        self.demo = demo
        self.assets = static_assets()
        # Host allow-list defeats DNS rebinding: a hostile page cannot make the
        # browser send a request with one of these Host values.
        self.allowed_hosts = {"127.0.0.1", "localhost", "::1", "[::1]"}
        if host and host not in ("0.0.0.0", "::"):
            self.allowed_hosts.add(host.lower())
        # Binding a wildcard address is already gated behind --allow-lan, so the
        # Host check cannot be useful there; turn it off instead of breaking it.
        self.any_host = host in ("0.0.0.0", "::")
        self.config_file = str(config_path())

    def health(self) -> Dict[str, Any]:
        info = self.backend.info()
        return {
            "version": __version__,
            "demo": self.demo,
            "readonly": self.readonly,
            "config": {"path": self.config_file,
                       "configured": bool(self.cp.configured())},
            "tailscale": info,
        }


class PanelServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: Tuple[str, int], runtime: Runtime) -> None:
        self.runtime = runtime
        super().__init__(address, make_handler(runtime))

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
        for key, value in SECURITY_HEADERS.items():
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

    def read_body(self) -> Dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise PanelError("Content-Length 不合法", code="bad_request", status=400)
        if length > MAX_BODY:
            raise PanelError("请求体过大", code="too_large", status=413)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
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

        if path in ("/", "/index.html"):
            return self.send_asset("index.html")
        if path == "/favicon.ico":
            return self.send_asset("favicon.svg")
        if path in self.runtime.assets:
            return self.send_asset(path.lstrip("/"))

        routes: Dict[str, Callable[[], Any]] = {
            "/api/health": self.runtime.health,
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
        }
        handler = routes.get(path)
        if handler is None:
            self.send_json(404, {"error": "not found", "code": "not_found"})
            return
        self.api(handler)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        if not self.require_write():
            return
        url = urlparse(self.path)
        path, query = url.path, parse_qs(url.query)
        try:
            body = self.read_body()
        except Exception as exc:  # noqa: BLE001
            return self.fail(exc)

        if path == "/api/local/prefs":
            return self.api(lambda: self.runtime.backend.set_prefs(body))

        if path == "/api/local/conn":
            action = (query.get("action", ["up"])[0] or "up").lower()
            if action not in ("up", "down"):
                return self.send_json(400, {"error": "action 只能是 up/down", "code": "bad_request"})
            return self.api(lambda: self.runtime.backend.conn(action))

        if path == "/api/account":
            return self.api(lambda: self.save_token(body))

        if path == "/api/cp/device":
            device_id = (query.get("id", [""])[0] or "").strip()
            action = (query.get("action", [""])[0] or "").strip()
            if not device_id or not action:
                return self.send_json(400, {"error": "缺少 id 或 action", "code": "bad_request"})
            return self.api(lambda: self.runtime.cp.device_action(device_id, action, body))

        if path == "/api/cp/acl":
            return self.api(lambda: self.runtime.cp.acl_put(
                str(body.get("acl") or ""), str(body.get("etag") or "")))

        if path == "/api/cp/acl/validate":
            return self.api(lambda: self.runtime.cp.acl_validate(str(body.get("acl") or "")))

        if path == "/api/cp/acl/preview":
            kind = str(body.get("type") or "user")
            target = str(body.get("previewFor") or "")
            return self.api(lambda: self.runtime.cp.acl_preview(
                str(body.get("acl") or ""), kind, target))

        if path == "/api/cp/keys":
            return self.api(lambda: self.runtime.cp.key_create(body))

        if path == "/api/cp/dns":
            sub = (query.get("sub", [""])[0] or "").strip()
            return self.api(lambda: self.runtime.cp.dns_set(sub, body))

        self.send_json(404, {"error": "not found", "code": "not_found"})

    def do_PATCH(self) -> None:  # noqa: N802
        if not self.require_write():
            return
        url = urlparse(self.path)
        try:
            body = self.read_body()
        except Exception as exc:  # noqa: BLE001
            return self.fail(exc)

        if url.path == "/api/cp/settings":
            return self.api(lambda: self.runtime.cp.settings_update(body))

        self.send_json(404, {"error": "not found", "code": "not_found"})

    def do_DELETE(self) -> None:  # noqa: N802
        if not self.require_write():
            return
        url = urlparse(self.path)

        if url.path == "/api/account":
            return self.api(self.clear_token)

        if url.path == "/api/cp/device":
            device_id = (parse_qs(url.query).get("id", [""])[0] or "").strip()
            if not device_id:
                return self.send_json(400, {"error": "缺少 id", "code": "bad_request"})
            return self.api(lambda: self.runtime.cp.device_delete(device_id))

        if url.path == "/api/cp/keys":
            key_id = (parse_qs(url.query).get("id", [""])[0] or "").strip()
            if not key_id:
                return self.send_json(400, {"error": "缺少 id", "code": "bad_request"})
            return self.api(lambda: self.runtime.cp.key_delete(key_id))

        self.send_json(404, {"error": "not found", "code": "not_found"})

    # ---------------------------------------------------------------- handlers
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


def make_handler(runtime: Runtime) -> type:
    """Create a handler class bound to ``runtime`` (handlers are per-server)."""
    return type("BoundHandler", (BaseHandler,), {"runtime": runtime})


def create_server(runtime: Runtime, host: str = "127.0.0.1",
                  port: int = 8724) -> PanelServer:
    return PanelServer((host, port), runtime)
