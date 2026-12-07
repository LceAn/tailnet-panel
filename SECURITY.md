# Security policy

## Reporting a vulnerability

Open a private report through GitHub's **Security → Report a vulnerability** tab
rather than a public issue. Please include the version (`tailnet-panel --version`),
your OS, and a minimal reproduction. Expect an initial reply within a week; this
is a volunteer project, so there is no paid bounty.

## Supported versions

Only the latest release receives fixes.

## What counts as a vulnerability here

Tailnet Panel runs on loopback, can change network settings and may hold an API
token, so the interesting bug classes are:

* Escaping the loopback/lock-down defaults (a remote page or a LAN peer reaching
  `/api/*` and mutating state).
* Bypassing the write guard (`X-Panel` header, `Origin`/`Host` checks) or the
  `--readonly` flag.
* Reading the stored token from the UI, a response body, a log line, or a world
  readable file.
* Command injection through the IP, hostname, tag, device-id or ACL fields that
  are forwarded to the `tailscale` CLI or to the control-plane API.
* Leaking data to a third-party origin (CSP bypass, unexpected outbound request).
* Bypassing the audit: a tool call that reaches an upstream without being
  classified, an approval that executes without a decision or twice, or a secret
  (token, password, API key) reaching the audit model or the audit log.

## Explicit non-goals

* Running with `--allow-lan` on an untrusted network. That flag is documented as
  your own risk: there is no authentication layer, by design — it is a personal
  dashboard, not a multi-user service.
* An attacker who already has your user account, or who can write to the config
  file. At that point they can read the token directly.
* Tailscale itself, the `tailscale` CLI, or `api.tailscale.com`. Report those
  upstream.

## Design notes for reviewers

* `tailnet_panel/server.py` contains every HTTP entry point; the guard rails are
  `host_allowed`, `origin_allowed`, `require_write`, `read_body`.
* `tailnet_panel/config.py` is the only module that writes secrets.
* No shell is ever involved: `subprocess.run` is called with a list, and IP-like
  arguments are parsed with `ipaddress.ip_address` first.
* Outbound code paths are few and named: the control-plane client
  (`controlplane.py`, hard-coded to `https://api.tailscale.com/api/v2`), the hub's
  upstream MCP calls (`hub.py`, to the URLs you configure), the release check
  (`update.py`), and — only when you configure a model — the audit judge
  (`guard.py`). All of them go through `urllib` and none runs a shell.
