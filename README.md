# Tailnet Panel

> A local web dashboard for your Tailscale tailnet — devices, connection paths,
> key expiry, DERP latency — read straight from the local `tailscaled`.

[![CI](https://github.com/LceAn/tailnet-panel/actions/workflows/ci.yml/badge.svg)](https://github.com/LceAn/tailnet-panel/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776ab.svg)](pyproject.toml)
[![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen.svg)](pyproject.toml)

English · [简体中文](README.zh-CN.md)

![Overview](docs/screenshots/overview.png)

Per-device management (key expiry, authorisation, exit node, approving the subnet routes a device actually advertises):

![Device management](docs/screenshots/device.png)

## Why this exists

The official admin console is a website: every glance at your devices costs a
login and a round trip. The open-source desktop clients are thin on the ground —
on Windows there is essentially one, and it stopped shipping in May 2025 because
it binds to tailscaled's private LocalAPI, which changes between releases.

Tailnet Panel takes the boring path instead. It shells out to the documented
`tailscale` subcommands (`status --json`, `netcheck`, `debug prefs`, `whois`,
`ping`, `set`), all of which work unprivileged on Windows, macOS and Linux. The
result is a page you keep open, not an app you launch.

* **No login, no token** for everything that matters — device list, IPs, direct
  vs relayed paths, per-peer latency, key expiry, DERP health.
* **No telemetry.** The server binds to `127.0.0.1` and only ever talks to the
  local daemon. Remote device administration is opt-in and is the only code path
  that can reach the internet.
* **Zero dependencies.** Standard library only, one process, one folder.

## What you get

| View | Needs an API token? | What it does |
| --- | --- | --- |
| **概览 / Overview** | no | Stat row with click-through filters, an 需要处理 list (expiring keys, unapproved routes, pending updates), this machine's status and a netcheck panel |
| **设备 / Devices** | no | Device table with MagicDNS name, IPv4, OS, direct-vs-DERP path (with relay name), key-expiry badges; click a row for a drawer that edits the control-plane side — tags, key expiry, authorisation, exit node, **per-route subnet approval** — as one diff |
| **网络 / Network** | yes (DNS writes) | MagicDNS, nameservers and search paths, plus `tailscale netcheck` with DERP latency bars |
| **访问策略 / Policy** | yes | HuJSON editor with syntax highlighting, gutter and soft wrap; 校验 dry-run, 模拟 (`/acl/preview`) that names the rule lines that match and jumps to them, a live structure outline, and rule snippets |
| **账户 / Account** | yes | Token setup/rotation, members, auth keys (create/revoke), tailnet settings (approvals, auto-update, HTTPS, flow logs, key duration), webhooks |
| **本机设置 / This machine** | no | Connect/disconnect, exit node picker, advertise subnet routes, accept routes, accept Tailscale DNS, ShieldsUp, exit-node LAN access, auto-update, `whois` lookup |

The UI ships in Chinese; the code, CLI and docs are in English. Adding a locale
switch is on the roadmap — the strings all live in one file, so it is a small
patch.

## Install

Requires Python 3.9+ and a working Tailscale install.

```bash
# recommended: isolated, on PATH, easy to upgrade
pipx install tailnet-panel
tailnet-panel

# or run from a clone without installing anything
python -m tailnet_panel

# or the plain pip route
pip install tailnet-panel
```

The browser opens automatically; `--no-open` suppresses that. On first run you
get something like:

```
  Tailnet Panel 1.0.0
  --------------------------------------------------------
  dashboard   http://127.0.0.1:8724
  tailscale   /usr/bin/tailscale
  devices     15 (8 online)
  config      /home/you/.config/tailnet-panel/config.json
  --------------------------------------------------------
  Ctrl+C to stop
```

Not ready to install anything? Look at the UI with synthetic data:

```bash
tailnet-panel --demo
```

`--demo` never touches your daemon, your config file or the network, and it is
what the screenshots in this README are generated from.

### Windows standalone build

```powershell
pip install pyinstaller
powershell -ExecutionPolicy Bypass -File scripts/build-exe.ps1
# -> dist\tailnet-panel.exe   (no Python needed on the target machine)
```

## Screenshots

The policy editor validates the draft, tells you which rule lines would let a
given user or `IP:port` through, and only then writes — with an `If-Match` guard:

![Policy editor](docs/screenshots/policy.png)

| Account, keys and tailnet settings | Network and DNS |
| --- | --- |
| ![Account](docs/screenshots/account.png) | ![Network](docs/screenshots/network.png) |

| This machine | |
| --- | --- |
| ![Local](docs/screenshots/local.png) | |

## How it works

```
browser  ──HTTP──▶  127.0.0.1:8724 (Python, stdlib)  ──CLI──▶  local tailscaled
                            │
                            └────HTTPS (only if you add a token)────▶ api.tailscale.com
```

The panel deliberately does **not** speak to the LocalAPI pipe/socket. That
interface is private and unstable; the CLI is slower but survives upgrades. Each
`tailscale status --json` call is cached for 2 seconds so a page refresh does not
spawn a process storm.

## Safety model

This thing can change network settings and, if you give it a token, delete
devices. So:

| Control | Behaviour |
| --- | --- |
| Bind address | `127.0.0.1` only. A non-loopback `--host` refuses to start unless you also pass `--allow-lan` |
| `Host` header check | Requests whose `Host` is not loopback/localhost are rejected — this is what stops DNS-rebinding attacks against a local server |
| Write guard | Every `POST`/`DELETE` needs the `X-Panel: 1` header *and* a same-origin `Origin`. Cross-site forms and `no-cors` fetches cannot produce either |
| CSP | `default-src 'self'` with no external origins, so the page cannot load or beacon anything out |
| Token at rest | Stored in the per-user config dir, mode `0600`, atomically replaced, never echoed back (the UI only sees the last 4 characters) |
| Token in transit | Only ever sent to `api.tailscale.com` over TLS, as HTTP Basic with an empty password |
| Read-only mode | `--readonly` rejects every write with `403 readonly` |
| Input validation | IP arguments are parsed as IP literals before being passed to a subprocess, and no shell is involved anywhere |

Threat model, in one line: a malicious web page in your browser, or another
unprivileged local user. Both are covered by the rows above. If you expose the
panel on a LAN, you are on your own — `--allow-lan` prints a warning for a
reason.

## Managing remote devices (optional)

1. Open <https://login.tailscale.com/admin/settings/keys> → **Generate access token**.
2. Grant the scopes you actually need:

   | Scope | Unlocks |
   | --- | --- |
   | `devices:read` | the account device table |
   | `devices:write` | rename, tags, key expiry, delete, auth keys |
   | `routes:write` | approving subnet routes / exit nodes |
   | `dns` | MagicDNS, nameservers, search paths |
   | `policy_file` | reading and writing the ACL policy |
   | `settings` | tailnet-wide toggles and key duration |

3. Paste it into **账户管理**. The panel validates it against
   `/tailnet/-/devices` before saving; a bad token is rejected and discarded.

Nothing is written to disk until that check passes.

## CLI

| Flag | Default | Meaning |
| --- | --- | --- |
| `-p, --port` | `8724` | port on the bind address (`$TAILNET_PANEL_PORT`) |
| `--host` | `127.0.0.1` | interface to bind (`$TAILNET_PANEL_HOST`) |
| `--tailscale PATH` | auto | explicit path to the `tailscale` binary (`$TAILSCALE_EXE`) |
| `--readonly` | off | reject all writes |
| `--demo` | off | synthetic data, no daemon access |
| `--allow-lan` | off | required with a non-loopback `--host` |
| `--open` / `--no-open` | open | browser launch |
| `--check` | — | print a diagnostic report and exit non-zero if the daemon is unreachable |
| `-v`, `-vv` | off | INFO / DEBUG logging (DEBUG logs every request) |

## HTTP API

All responses are JSON. Writes need `X-Panel: 1`.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | version, demo/readonly flags, resolved binary, config path |
| `GET` | `/api/status?force=1` | normalised `tailscale status` |
| `GET` | `/api/netcheck` | parsed `tailscale netcheck` (cached 120 s) |
| `GET` | `/api/local/prefs` | local connection preferences |
| `POST` | `/api/local/prefs` | `tailscale set` with only the fields you send |
| `POST` | `/api/local/conn?action=up\|down` | connect / disconnect |
| `GET` | `/api/local/whois?ip=` | `tailscale whois` |
| `GET` | `/api/ping?ip=` | `tailscale ping`, first 6 lines |
| `GET`/`POST`/`DELETE` | `/api/account` | token status, install, clear |
| `GET` | `/api/cp/devices?routes=1` | account-wide device list (`routes=1` also fetches per-device routes, one request each) |
| `GET` | `/api/cp/device?id=` | one device plus its `node:*` attributes |
| `POST`/`DELETE` | `/api/cp/device?id=&action=` | `name`, `tags`, `key`, `routes`, `authorized`; `DELETE` removes |
| `GET`/`POST` | `/api/cp/acl` | ACL policy text (HuJSON, ETag-aware) |
| `POST` | `/api/cp/acl/preview` | `/acl/preview` — which rule lines match `?type=user\|ipport` |
| `GET` | `/api/cp/users` · `/api/cp/keys` · `/api/cp/webhooks` | tailnet roster, auth keys, webhook endpoints |
| `POST`/`DELETE` | `/api/cp/keys` | create (capabilities + expiry) · revoke |
| `GET`/`PATCH` | `/api/cp/settings` | tailnet settings (PATCH applies only the fields you send) |
| `GET`/`POST` | `/api/cp/dns?sub=` | `nameservers`, `searchpaths`, `preferences` |

Errors look like `{"error": "…", "code": "tailscale_not_connected", "hint": "…"}`.

## Development

```bash
python -m unittest discover -s tests -v          # 63 tests, no deps, no network
node --test tests/hujson.test.mjs                # 5 tests for the HuJSON parser (Node 20+)
python -m tailnet_panel --demo            # manual poking
ruff check .                              # optional, config in pyproject.toml
```

```
tailnet_panel/
  cli.py           argument parsing, doctor, startup banner
  server.py        routing, static assets, security guard rails
  tailscale.py     local daemon access + pure parsers (tested)
  controlplane.py  api.tailscale.com client (tested)
  config.py        per-user config, atomic 0600 writes (tested)
  errors.py        error -> {code, hint, status} mapping
  demo.py          synthetic backends for --demo and screenshots
  web/             index.html + css/ (design tokens) + js/ (ES modules, no build step)
```

Adding an endpoint means three small edits: a route in `server.py`, a method on
the relevant backend class, and a case in `tests/test_server.py`.

## Limitations

* Read-only by design on other machines: anything about a *remote* device needs
  a control-plane token.
* Device posture conditions are readable (via `attributes`) but not editable:
  the API exposes no write path for them.
* `tailscale serve/funnel` and Taildrop have no control-plane or CLI surface that
  is safe to wrap from a local panel.
* Taildrop, file transfer and `tailscale serve/funnel` are not exposed.
* Requires a `tailscale` binary that speaks the documented subcommands (1.30+).
* The UI is Chinese-only for now.

## License

MIT — see [LICENSE](LICENSE).

Not affiliated with Tailscale Inc. "Tailscale" is a trademark of Tailscale Inc.;
this project merely talks to it.
