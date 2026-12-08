"""OAuth 2.0 for upstream bindings — authorization code, PKCE, and refresh.

A PAT is a password that never expires and cannot be scoped per machine. OAuth
is the alternative: the upstream issues a token with a scope and an expiry, the
hub refreshes it quietly, and revoking it upstream stops every wired client at
once. This module implements the client half, deliberately small:

* **PKCE by default.** A public client with no secret is the common case for a
  desktop tool, and PKCE is what makes that safe. GitHub's OAuth apps want a
  secret, so ``usePkce`` is per-binding rather than global.
* **Loopback redirect.** ``http://127.0.0.1:<port>/oauth/callback`` — the
  authorization server redirects the *browser*, not the hub, so the code arrives
  on the same socket the panel already listens on. No second listener.
* **State + TTL.** The state token is generated here, kept in memory for ten
  minutes, and consumed exactly once. A callback with an unknown state is
  refused without touching the network.

Refresh is not automatic in this module: ``refresh()`` is a pure function so the
caller (the hub store) decides where the new token is written.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

STATE_TTL = 600.0
TIMEOUT = 20.0

#: Two providers that speak plain OAuth 2.0 and whose tokens people actually
#: have. Everything else is "custom" and takes four URLs by hand.
PRESETS: Tuple[Dict[str, Any], ...] = (
    {"id": "github", "label": "GitHub OAuth App",
     "authorizeUrl": "https://github.com/login/oauth/authorize",
     "tokenUrl": "https://github.com/login/oauth/access_token",
     "scopes": "repo read:org", "usePkce": False,
     "note": "需要先建一个 OAuth App，回调填 http://127.0.0.1:<端口>/oauth/callback"},
    {"id": "gitee", "label": "Gitee 第三方应用",
     "authorizeUrl": "https://gitee.com/oauth/authorize",
     "tokenUrl": "https://gitee.com/oauth/token",
     "scopes": "projects issues pull_requests", "usePkce": False,
     "note": "Gitee 的回调同样填本机地址"},
)

_PENDING: Dict[str, Dict[str, Any]] = {}


class OAuthError(Exception):
    """A failure a human can act on. Never contains a token."""


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def new_verifier() -> str:
    return _b64(os.urandom(32))


def challenge_for(verifier: str) -> str:
    return _b64(hashlib.sha256(verifier.encode("ascii")).digest())


def _sweep() -> None:
    now = time.time()
    for state in [key for key, item in _PENDING.items() if now - item["at"] > STATE_TTL]:
        _PENDING.pop(state, None)


def begin(auth: Dict[str, Any], redirect_uri: str, binding_id: str = "") -> Dict[str, str]:
    """Build the consent URL and remember the state that must come back."""
    if not auth.get("authorizeUrl") or not auth.get("clientId"):
        raise OAuthError("先填授权地址和 Client ID")
    _sweep()
    state = secrets.token_urlsafe(16)
    verifier = new_verifier()
    _PENDING[state] = {"binding": binding_id, "verifier": verifier,
                       "redirect": redirect_uri, "at": time.time(),
                       "usePkce": bool(auth.get("usePkce", True))}
    params = {
        "response_type": "code",
        "client_id": auth["clientId"],
        "redirect_uri": redirect_uri,
        "state": state,
        "scope": auth.get("scopes") or "",
    }
    if auth.get("usePkce", True):
        params["code_challenge"] = challenge_for(verifier)
        params["code_challenge_method"] = "S256"
    if auth.get("audience"):
        params["audience"] = auth["audience"]
    separator = "&" if "?" in auth["authorizeUrl"] else "?"
    url = auth["authorizeUrl"] + separator + urllib.parse.urlencode(
        {key: value for key, value in params.items() if value})
    return {"url": url, "state": state}


def take(state: str) -> Optional[Dict[str, Any]]:
    """Consume a state token. Returns None for unknown or expired ones."""
    _sweep()
    item = _PENDING.pop(state, None)
    if not item:
        return None
    if time.time() - item["at"] > STATE_TTL:
        return None
    return item


def _post(url: str, data: Dict[str, str]) -> Dict[str, Any]:
    body = urllib.parse.urlencode(data).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": "tailnet-panel-oauth",
    })
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read()
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise OAuthError("授权服务器返回 %d：%s" % (exc.code, detail or "没有说明"))
    except (OSError, urllib.error.URLError) as exc:
        raise OAuthError("连不上授权服务器：%s" % exc)

    text = raw.decode("utf-8", "replace").strip()
    if "json" in content_type or text.startswith("{"):
        try:
            payload = json.loads(text)
        except ValueError:
            raise OAuthError("授权服务器返回的不是 JSON")
    else:
        # GitHub answers form-encoded unless asked otherwise; old servers too.
        payload = {key: values[0] for key, values in urllib.parse.parse_qs(text).items()}
    if not isinstance(payload, dict):
        raise OAuthError("授权服务器返回了意外的内容")
    if payload.get("error"):
        description = payload.get("error_description") or payload.get("error")
        raise OAuthError("授权失败：%s" % description)
    return payload


def exchange(auth: Dict[str, Any], code: str, redirect_uri: str,
             verifier: str, use_pkce: bool = True) -> Dict[str, Any]:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": auth["clientId"],
    }
    if auth.get("clientSecret"):
        data["client_secret"] = auth["clientSecret"]
    if use_pkce:
        data["code_verifier"] = verifier
    return normalize(_post(auth["tokenUrl"], data))


def refresh(auth: Dict[str, Any], refresh_token: str,
            previous: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": auth["clientId"],
    }
    if auth.get("clientSecret"):
        data["client_secret"] = auth["clientSecret"]
    return normalize(_post(auth["tokenUrl"], data), previous)


def revoke(auth: Dict[str, Any], token: str) -> bool:
    """Best effort: RFC 7009 is optional, and providers disagree about it."""
    url = auth.get("revokeUrl")
    if not url or not token:
        return False
    try:
        _post(url, {"token": token, "client_id": auth["clientId"]})
        return True
    except OAuthError:
        return False


def normalize(payload: Dict[str, Any], previous: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Shape a token response into what the store keeps."""
    now = int(time.time())
    access = str(payload.get("access_token") or "")
    if not access:
        raise OAuthError("授权服务器没有返回 access_token")
    expires_in = payload.get("expires_in")
    expires_at = 0
    if expires_in:
        try:
            expires_at = now + max(0, int(expires_in))
        except (TypeError, ValueError):
            expires_at = 0
    refresh_token = str(payload.get("refresh_token") or "")
    if not refresh_token and previous:
        refresh_token = str(previous.get("refreshToken") or "")
    return {
        "accessToken": access,
        "refreshToken": refresh_token,
        "expiresAt": expires_at,
        "scope": str(payload.get("scope") or ""),
        "tokenType": str(payload.get("token_type") or "Bearer"),
        "updatedAt": now,
    }


def expired(tokens: Dict[str, Any], skew: int = 90) -> bool:
    expires_at = int((tokens or {}).get("expiresAt") or 0)
    return bool(expires_at) and time.time() > expires_at - skew


def describe(tokens: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What the UI may know: existence and expiry, never the token."""
    tokens = tokens or {}
    access = str(tokens.get("accessToken") or "")
    return {
        "connected": bool(access),
        "expiresAt": int(tokens.get("expiresAt") or 0),
        "scope": str(tokens.get("scope") or ""),
        "refreshable": bool(tokens.get("refreshToken")),
        "tail": access[-4:] if len(access) >= 4 else "",
    }
