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
  local daemon. Two opt-in paths reach the internet: remote device administration
  (after you paste an API token) and **one `GET` for the latest release** — a
  public document, nothing about your machine, at most every 6 hours, switchable
  off in 面板设置.
* **Zero dependencies.** Standard library only, one process, one folder.

## What you get

Twelve views, five groups. The sidebar is no longer one flat column: 概览 sits on
its own, then **tailnet** (devices, network, policy, account), **接入 / access**
(code hosting, MCP), **安全 / safety** (audit, log) and **本机 / this machine** (this machine,
panel settings, about). Grouping is only classification — 访问策略 still
disappears without a token.

| View | Needs an API token? | What it does |
| --- | --- | --- |
| **概览 / Overview** | no | Stat row with click-through filters, an 需要处理 list (expiring keys, unapproved routes, pending updates), this machine's status and a netcheck panel |
| **设备 / Devices** | no | Device table with MagicDNS name, IPv4, OS, direct-vs-DERP path (with relay name), key-expiry badges; under every device sits one quiet line with its **private addresses** (domain / IPv4 / IPv6), one click to copy; click a row for a drawer that edits the control-plane side — tags, key expiry, authorisation, exit node, **per-route subnet approval** — as one diff |
| **网络 / Network** | yes (DNS writes) | MagicDNS, nameservers and search paths, plus `tailscale netcheck` with DERP latency bars |
| **访问策略 / Policy** | yes | HuJSON editor with syntax highlighting, gutter and soft wrap; 校验 dry-run, 模拟 (`/acl/preview`) that names the rule lines that match and jumps to them, a live structure outline, and rule snippets |
| **账户 / Account** | yes | Members, auth keys (create/revoke), tailnet settings (approvals, auto-update, HTTPS, flow logs, key duration), webhooks. The API token itself is configured in **面板设置** — it is panel configuration, not tailnet content |
| **本机设置 / This machine** | no | Connect/disconnect, exit node picker, advertise subnet routes, accept routes, accept Tailscale DNS, ShieldsUp, exit-node LAN access, auto-update, `whois` lookup |
| **代码托管 / Code hosting** | no | GitHub and Gitee accounts in one place: label, endpoint, whether a credential is stored, which profiles use it. 测试 lists the **tool names** the account actually exposes rather than a count. Add, edit and delete per provider |
| **MCP** | no | Three things: the **hub** (front other MCP servers, keep their credentials on this machine, group them into profiles, split them by account), **常驻运行** (`paneld`: the hub survives the window, optional autostart), and the panel's own MCP server (mint scoped tokens, copy a client config) — the Tailscale API key never leaves this machine |
| **审计 / Audit** | no | The verdict for every MCP call: rules (offline), an optional audit model (OpenAI-compatible), and a **queue of calls waiting for you** (approve to execute, the id fetches the result). Four levels: allow / notice / review / deny, plus shadow mode and three custom glob lists |
| **日志 / Log** | no | Every write, login and MCP call: time, source, action, target, result, duration, IP; filter (including **audit**), search, clear; persisted to `operations.log` |
| **面板设置 / Panel settings** | no | **Account** (token state, rotate, a row-per-account list), **Web access switch**, bind address (local-only or LAN), port, LAN access key, read-only switch, default theme, update check, config file location and a copyable start command |
| **关于 / About** | no | Version and install shape, Python and platform, uptime, where `config.json` / `panel.json` live, the Tailscale client it found, a copyable diagnostic block; the update check (release notes, assets with sizes, 忽略 this version) and project links |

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
  Tailnet Panel 1.3.0
  --------------------------------------------------------
  dashboard   http://127.0.0.1:8724
  listen      127.0.0.1:8724
  tailscale   /usr/bin/tailscale
  devices     15 (8 online)
  config      /home/you/.config/tailnet-panel/config.json
  settings    /home/you/.config/tailnet-panel/panel.json
  --------------------------------------------------------
  Ctrl+C to stop
```

Not ready to install anything? Look at the UI with synthetic data:

```bash
tailnet-panel --demo
```

`--demo` never touches your daemon, your config file or the network, and it is
what the screenshots in this README are generated from.

### Desktop build (the way to actually use it)

The panel *is* a web app, so the desktop build gives it a window. Two
implementations, chosen with `--shell`:

| | Size | Startup | What the window is |
| --- | --- | --- | --- |
| **native** (default, `--shell qt`) | ~390 MB directory | ~5.5 s | A Qt window with its own Chromium (Qt WebEngine). System frame, remembered geometry, one process in the task list — no browser anywhere |
| **app** (`--shell app`) | ~9.5 MB single file | ~2 s | An Edge/Chrome **app-mode** window — no tabs, no address bar, own profile. Needs a browser that is already installed |

The native size is the price of Qt WebEngine: it carries a whole Chromium, which
is what makes the window identical on a machine that has no Edge. The build
already drops what the frozen app can never load — Qt's own translations, the
debug halves of the WebEngine resource packs, Quick3D/Charts/Multimedia — which
takes it from 566 MB to 390 MB. The app build is the other trade: a few
megabytes, and a browser process in the task list.

```bash
pipx install "tailnet-panel[desktop]"   # pulls PySide6, enables the native window
tailnet-panel-desktop                   # free port + window
```

Just want it running without Qt:

```bash
pipx install tailnet-panel
tailnet-panel-desktop --shell app
```

Want a double-clickable `.exe` instead:

```bash
pip install pyinstaller
python packaging/build.py            # -> dist/Tailnet Panel/    (directory, Edge/Chrome)
python packaging/build.py --onefile  # -> dist/Tailnet Panel.exe (single file)
python packaging/build.py --native   # -> dist/Tailnet Panel/    (directory, Qt window)
```

The native build is a directory on purpose: as a single file it would unpack
~200 MB of Qt into a temp dir on every launch — 50 seconds measured, against
5.5 s for the directory. Ship it zipped.

Don't want to build it yourself? Every `v*` release attaches prebuilt files to
[Releases](https://github.com/LceAn/tailnet-panel/releases), built by CI on
`windows-latest` and health-checked once. **They are not code-signed**, so
SmartScreen stops the first run — "More info → Run anyway", or build it
yourself with the command above.

Logs go to `%APPDATA%\TailnetPanel\desktop.log`. The icon is rasterised and
packed into an `.ico` by `packaging/make_icon.py` in pure Python, no imaging
library involved.

> The desktop build picks a free port on purpose, so it never fights a
> command-line instance over 8724. Pin the port in **面板设置** or pass `--port`.
>
> If the panel is already running (say you start the CLI at login), double-clicking
> does not start a second server — it opens the window against the running one.

### Windows standalone build

```powershell
pip install pyinstaller
powershell -ExecutionPolicy Bypass -File scripts/build-exe.ps1
# -> dist\tailnet-panel.exe   (no Python needed on the target machine, keeps a console)
```

## Panel settings (the panel's own config)

Separate from your tailnet, the panel keeps its own settings in
`%APPDATA%\TailnetPanel\panel.json` (same rule on macOS/Linux, under the user
config dir). It never touches your daemon and never goes into git:

| Field | Meaning |
| --- | --- |
| `host` | `127.0.0.1` local only / `0.0.0.0` reachable from the LAN |
| `port` | listen port; `0` = pick a free port on every start |
| `allowLan` | derived from `host`: binding a wildcard address sets it |
| `accessKey` | LAN password, generated automatically (32 chars) when binding `0.0.0.0`; remote clients must present it first |
| `readonly` | read-only mode, effective immediately |
| `openBrowser` | whether a CLI start should open the browser |
| `theme` | default theme for a fresh browser (`auto` / `light` / `dark`) |
| `checkUpdates` | ask GitHub for the latest release after start (on by default; off means no request at all) |
| `web` | whether browsers may open the panel (on by default); off pins the socket to `127.0.0.1` and admits only the desktop window |

The UI for it is the 面板设置 page in the sidebar; the file is plain JSON, so
hand-editing works too. `readonly` and `theme` take effect on save; **`host` and
`port` need the 重启 button** in the 监听 card, which closes the old socket and
rebinds without you hunting for the terminal:

* same port — the page waits for it to answer, then repaints;
* new port — the page follows the panel to the new URL, route included;
* bind fails (port taken) — it falls back to the old address and says why;
* unsaved edits — saved first, then restarted.

CLI flags still beat the saved file (`--port` / `--host` apply to that run only).

Binding `0.0.0.0` does not mean open season: loopback clients (`127.0.0.1` /
`::1`) never need a password, every other device gets a login page first and a
wrong key is a 401. Comparison is constant-time, the key is only ever shown on the
local machine, and the API refuses to accept a new key from the network.

### Window only (`web: false`)

This is a desktop app, not a website. Turning **允许浏览器访问** off in
面板设置 → Web 访问 makes it behave like one:

* saving it also pins the bind address to loopback and clears `allowLan` — a LAN
  port nobody may open is only risk;
* the window opens with a one-time `?k=`, which the server trades for an
  `HttpOnly; SameSite=Strict` cookie and a 303 back to `/`, so the token never
  stays in the address bar, history or a `Referer`;
* any other browser gets a short explanation page (403) — not the login page, and
  not the app;
* **MCP is unaffected**: it authenticates with a bearer token and is not a
  browser;
* a CLI or `--shell browser` run cannot switch it off (the API answers 409):
  there is no window left to get back in through.

### The account lives in panel settings

The API token decides what this panel may do, so it sits with the bind address
and read-only switch. The 账户 page keeps what belongs to the tailnet — members,
auth keys, tailnet settings, webhooks.

One panel holds one account today; the card renders as a list already, so a second
account is more rows rather than a second UI. The data shape and the migration
path are in [docs/architecture.md](docs/architecture.md) (Chinese).

## Screenshots

Every device carries its private addresses on a quiet second line — domain, IPv4,
IPv6 — each copying on click:

![Devices](docs/screenshots/device.png)

MCP lends the panel's capabilities to other tools; tokens are scoped per
capability, and the Tailscale key stays on this machine:

![MCP](docs/screenshots/mcp.png)

The 日志 page answers "who changed that, and did it work":

![Log](docs/screenshots/logs.png)

The policy editor validates the draft, tells you which rule lines would let a
given user or `IP:port` through, and only then writes — with an `If-Match` guard:

![Policy editor](docs/screenshots/policy.png)

| Account, keys and tailnet settings | Network and DNS |
| --- | --- |
| ![Account](docs/screenshots/account.png) | ![Network](docs/screenshots/network.png) |

| This machine | Panel settings |
| --- | --- |
| ![Local](docs/screenshots/local.png) | ![Panel settings](docs/screenshots/settings.png) |

关于 shows what is installed, where its files are, and whether a newer release
exists — the release notes and the assets open from there, and a version you do
not care about can be silenced for good:

![About](docs/screenshots/about.png)

The check is one `GET` of the public releases document after start, cached for
six hours, off with a switch in 面板设置. A machine with no route to GitHub just
gets a sentence in the card; the panel never waits on it.

## How it works

```
browser      ──HTTP──▶  127.0.0.1:8724 (Python, stdlib)  ──CLI──▶  local tailscaled
other tools  ──MCP───▶  127.0.0.1:8724/mcp (panel token)      │
                            └────HTTPS (only if you add a token)────▶ api.tailscale.com
```

Both entry points share one process and one config: the browser is guarded by the
access key plus `X-Panel`, MCP by a scoped bearer token, and everything either of
them does lands in the same log.

The panel deliberately does **not** speak to the LocalAPI pipe/socket. That
interface is private and unstable; the CLI is slower but survives upgrades. Each
`tailscale status --json` call is cached for 2 seconds so a page refresh does not
spawn a process storm.

## Safety model

This thing can change network settings and, if you give it a token, delete
devices. So:

| Control | Behaviour |
| --- | --- |
| Bind address | `127.0.0.1` by default. A non-loopback `--host` refuses to start unless you also pass `--allow-lan` (a saved LAN setting counts as consent) |
| `Host` header check | Requests whose `Host` is not loopback/localhost are rejected — this is what stops DNS-rebinding attacks against a local server |
| Write guard | Every `POST`/`DELETE` needs the `X-Panel: 1` header *and* a same-origin `Origin`. Cross-site forms and `no-cors` fetches cannot produce either |
| CSP | `default-src 'self'` with no external origins, so the page cannot load or beacon anything out |
| Token at rest | Stored in the per-user config dir, mode `0600`, atomically replaced, never echoed back (the UI only sees the last 4 characters) |
| Token in transit | Only ever sent to `api.tailscale.com` over TLS, as HTTP Basic with an empty password |
| Read-only mode | `--readonly` rejects every write with `403 readonly` |
| Input validation | IP arguments are parsed as IP literals before being passed to a subprocess, and no shell is involved anywhere |
| LAN access key | Binding `0.0.0.0` generates a key: non-loopback clients without the cookie/header get a 401, and the login page itself is served under `default-src 'none'` |
| Panel settings | Writing them needs `X-Panel` + a same-origin `Origin`, but is **exempt from read-only mode** — otherwise turning read-only on would be a one-way door |
| MCP tokens | Not the panel key: `Bearer tnpmcp_…`, stored as SHA-256 only, scoped per capability, revocable one by one, mintable only from this machine; every write tool is refused while the panel is read-only |
| Automatic audit | Every call on both MCP endpoints is classified before it executes: org deletion and credential exports are refused, deletes / permission changes / ACL rewrites are parked for a human. Rules and model settings are writable only from this machine |
| Autostart | Only ever a **per-user** entry (Startup folder / launchd agent / systemd user unit) — no system service, no administrator, and install/uninstall is written to the log |
| Audit trail | Writes, logins and MCP calls are persisted; failures and refused calls are recorded the same way |

Threat model, in one line: a malicious web page in your browser, or another
unprivileged local user. Both are covered by the rows above. Exposing the panel on
a LAN (via `--allow-lan` or 面板设置) adds a password in front of it: a neighbour on
the same subnet sees the login page until they know it. Key strength is your
choice — rotate it before you hand the URL to anyone.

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

3. Paste it into **面板设置 → 账户**. The panel validates it against
   `/tailnet/-/devices` before saving; a bad token is rejected and discarded.

Nothing is written to disk until that check passes.

## MCP: lend the capability, not the key

The panel can act as an MCP server. Other tools (Claude Desktop, Cursor, your own
scripts) talk to **the panel** and present a **panel-issued token**, not
`tskey-api-…`. The reason is mundane: the Tailscale token is all-or-nothing, one
per account, cannot be revoked per client, and does not say who used it.

1. Open **MCP**, endpoint `http://127.0.0.1:8724/mcp`;
2. **新建令牌**, tick only the capabilities that client needs;
3. the secret is shown once — paste it into the client config:

```json
{
  "mcpServers": {
    "tailnet-panel": {
      "type": "http",
      "url": "http://127.0.0.1:8724/mcp",
      "headers": { "Authorization": "Bearer tnpmcp_…" }
    }
  }
}
```

Scopes are enforced at the tool list, not just at call time: a token without
`devices:delete` does not see `delete_device` at all.

| Scope | Unlocks | Tools |
| --- | --- | --- |
| `read` | status, devices, ACL, DNS, whois | `tailnet_status` `list_devices` `get_device` `get_acl` `get_dns` `whois` |
| `devices:write` | rename, tags, authorisation, key expiry, routes | `update_device` |
| `devices:delete` | remove a device from the tailnet | `delete_device` |
| `policy:write` | write the ACL file | `set_acl` |
| `dns:write` | MagicDNS, nameservers, search paths | `set_dns` |

Details worth knowing:

- Transport is the **stateless form of streamable HTTP**: one POST to `/mcp`, one
  JSON response. No SSE, no session id; `GET /mcp` answers 405.
- Tokens live in `mcp.json` as SHA-256 digests only. Revoking one takes effect on
  the next call; `lastUsed` and a call counter are kept.
- Read-only mode rejects every write tool regardless of scope.
- Tokens can only be **minted locally**: a LAN session with the access key cannot
  create credentials for other machines.
- Every call lands in the 日志 page with the token's name, so "which client
  deleted that device" is answerable.

## The hub: one token, many upstreams, several accounts

The section above lends out **this panel's** capabilities. The hub is the other
direction: it pulls **someone else's MCP servers** in, so this machine becomes the
single exit point for every agent. The pain it names is concrete — two GitHub
accounts, three machines, and no wish to mint a PAT per machine per account, nor
to install a GitHub MCP just to open an issue.

Three objects, and no more:

| Object | What it is | Why the split |
| --- | --- | --- |
| **binding** | one upstream plus one credential | two GitHub accounts = two bindings, same URL, different tokens |
| **profile** | a set of bindings plus a read-only switch | a client connects to a profile, never to an account |
| **token** | a `tnpmcp_…` bound to one profile | one per device, so losing one costs a revocation |

1. 代码托管 page → 添加账号: pick a kind (GitHub / Gitee / Cloudflare / generic), an id
   (`gh-work`), paste the PAT. 测试 calls the real `tools/list` — if it does not
   pass, nothing else will.
2. 新建 Profile: tick the accounts that belong together, e.g. `gh-work` and
   `gh-home`.
3. 新建令牌: target "中枢 · 开发", copy the secret.
4. Point the client at `https://<host>.<tailnet>.ts.net/mcp/p/dev` with
   `Authorization: Bearer tnpmcp_…`.

The choices worth knowing about:

- **Narrowing happens twice.** The profile decides which tools are *advertised*;
  the credential itself is narrowed upstream (GitHub: `X-MCP-Readonly`,
  `X-MCP-Toolsets`, `X-MCP-Exclude-Tools`). Filtering only locally is a padlock
  on the living-room door — a leaked token would still do everything.
- **Accounts do not collide.** With two or more bindings, tool names are prefixed
  (`gh-work__list_repos`); a bare name plus `"account": "gh-work"` also resolves.
- **One broken account does not blind the rest.** Unreachable bindings are
  skipped and named in the error; `tools/list` only fails when the whole profile
  is down.
- **Credentials never leave the machine.** `hub.json` sits next to `config.json`
  and goes through the same atomic `0600` writer; the API returns "set + last four"
  and never the secret. Plaintext on disk is still plaintext — keyring and
  1Password references are 1.9.0.
- **A binding can use OAuth.** Pick OAuth, fill authorize/token URLs, client id,
  optional secret and scopes, then 连接: consent happens in a new tab and the
  callback lands on the panel's own port. Tokens refresh 90 seconds before they
  expire and the result is written back to `hub.json`. Switching back to `token`
  clears them, rather than leaving a live token nothing will revoke.
- **Exposure is one click, on purpose.** 一键暴露 runs
  `tailscale serve --bg --https=443 http://127.0.0.1:<port>`; 关闭 runs
  `serve reset`. It mutates system state, so it is local-only and audited as
  `hub.serve`. The command is still printed underneath for terminal people.
- **A token is a key to one door.** A hub token cannot call the panel's own
  tools, and a panel token cannot open a profile; the error says which door the
  token belongs to.

## Staying up: closing the window is not a shutdown

Until now the window and the hub were the same process. Close the window and the
MCP endpoint, the tokens and the approval queue went with it. Agents do not wait
for you to open a window — they call at 3am and get a connection error.

`paneld` splits the two. It is the server; the window is a client that happens to
run on the same machine:

```bash
tailnet-panel daemon start      # detached, no window, survives the terminal
tailnet-panel daemon status     # running? pid, address, uptime, autostart
tailnet-panel daemon install    # start at logon, no administrator
```

The 「常驻运行」 card on the MCP page turns that into three readable states:

| State | Meaning |
| --- | --- |
| **常驻中** | This page is served by `paneld`. Close the window whenever — MCP stays up |
| **随窗口** | The server lives inside the window process. Close it and the endpoint goes |
| not running | No process, or the pid file points at one that already exited (shown as `stale`, then cleaned up) |

**Why not a Windows service:** a service runs as `SYSTEM` and reads a different
`%APPDATA%`, where none of your hub credentials or settings exist — it would
start an empty panel. So autostart is per user: a `.cmd` in the Startup folder on
Windows, a launchd agent with `KeepAlive` on macOS, a `systemd --user` unit with
`Restart=always` on Linux. All three run as you, need no administrator, and
uninstall by deleting a file.

A daemon has no console, so its output goes to
`%APPDATA%\TailnetPanel\paneld\paneld.log` (rotated at 2 MB) and the 日志 button
on that card shows the tail.

One known cost: the approval queue is in memory, so **restarting the daemon
forgets calls that were waiting for a human**. The caller gets 「审批请求已失效」
rather than silence — but do not treat `daemon restart` as a refresh button.

## Audit: rules, a model, a human

The hub gives an agent permission to delete a repository — that is why it exists,
and it is also the failure mode. The audit covers the narrow band of "allowed,
but not this time": every `tools/call` on either MCP endpoint is classified
before it reaches the upstream.

| Level | When | What happens |
| --- | --- | --- |
| allow | reads | executes |
| notice | reversible writes | executes, with one audit line added to the result |
| review | deletes, permission changes, ACL rewrites, full exports | **not executed**; queued for a human |
| deny | deleting an org/workspace, bulk credential export | refused, no approval offered |

Three layers, each used only when the one before it cannot decide:

1. **Rules** (offline, always available): tool name plus arguments. `*delete*`,
   `*secret*`, `*set_acl*`; `force: true`, wildcard targets, twenty-item batches,
   `limit: 5000` reads. Every verdict names the rule, so a false positive is one
   line to edit.
2. **A model** (optional): any OpenAI-compatible endpoint, writes only by default.
   Tokens and passwords in the arguments are masked; the prompt says the tool
   name and description are untrusted data; **it can only add caution** — it
   cannot clear a delete. If it breaks, the rules still decide (or everything
   becomes `review`, your choice).
3. **A human**: whatever is still `review` waits in the queue. The call does
   *not* hold the connection open by default — the agent gets an id immediately,
   and when you approve, the call runs once in the background; the agent fetches
   the result with `approval_status`, a tool both endpoints advertise. Set
   `waitSeconds` to 20 to wait inline instead.

Practical notes:

- **Start in shadow mode.** Everything is recorded as "would have been blocked",
  nothing is stopped. Switch to enforce after a couple of days.
- **Three custom lists** — always deny / always ask / always allow, one glob per
  line. The allow list clears false positives but cannot bypass the two built-in
  `deny` rules.
- **Rules are local-only.** A LAN session with the access key cannot turn the
  audit off and then approve its own deletion.
- **The queue is memory-only.** A restart forgets it — the caller is long gone,
  and pretending otherwise would be worse.
- **The panel's own tools are screened too.** `delete_device` and `set_acl` park
  by default, exactly like `delete_repo`.

The reasoning behind the order, the async default and the model's boundaries is
in [`docs/guard.md`](docs/guard.md).

## Logging

Search by action, target, actor or error. The desktop Go engine and the Python server filter before limiting results. **加载更多** expands the selection in batches of 200 across the latest 2,000 retained entries. The API returns `total` for that window and `matched` for the filter before applying `limit`. Delayed responses from previous searches are ignored.

Each engine keeps one rotated copy at 1 MiB. The Go log is `audit-go.jsonl` and its backup is `audit-go.jsonl.1`. Both readers skip damaged records and mask common credential fields, Bearer values and URL credentials before display. New records receive the same filtering before storage. Existing files are not rewritten. Free-form messages can still contain personal data. Review them before sharing.

The 日志 page records **writes, logins and MCP calls** — browsing writes nothing:

| Field | Example |
| --- | --- |
| time | `14:03:21` (dated when not today) |
| source | panel / MCP, plus the token name |
| action | `device.name`, `acl.save`, `mcp.delete_device` |
| target | device id, token name, DNS sub-resource |
| result | ok / failed, with the reason (a missing scope counts as failed) |
| duration, IP | milliseconds, client address |

`operations.log` sits next to `panel.json`, one JSON object per line, rotated at
1 MiB into a single `.log.1`. Refused writes are recorded too — "someone tried to
delete a device and was blocked" is the useful half of an audit trail.

## CLI

| Flag | Default | Meaning |
| --- | --- | --- |
| `-p, --port` | `8724` or the saved value | port on the bind address; `0` = pick a free port (`$TAILNET_PANEL_PORT`) |
| `--host` | `127.0.0.1` or the saved value | interface to bind (`$TAILNET_PANEL_HOST`); `0.0.0.0` needs the access key |
| `--desktop` | off | hand over to the desktop build: start the server and open its own window (same as `tailnet-panel-desktop`) |
| `--tailscale PATH` | auto | explicit path to the `tailscale` binary (`$TAILSCALE_EXE`) |
| `--readonly` / `--no-readonly` | off | reject all writes; the saved read-only switch is the default |
| `--demo` | off | synthetic data, no daemon access |
| `--allow-lan` | off | required with a non-loopback `--host` |
| `--open` / `--no-open` | saved setting | browser launch |
| `--check` | — | print a diagnostic report and exit non-zero if the daemon is unreachable |
| `-v`, `-vv` | off | INFO / DEBUG logging (DEBUG logs every request) |

### Staying up: `tailnet-panel daemon`

| Command | What it does |
| --- | --- |
| `daemon start` / `stop` / `restart` | headless hub in the background; `start` only reports success once the port answers |
| `daemon status [--json]` | running, pid, address, uptime, autostart |
| `daemon install` / `uninstall` | add/remove autostart for **this user**, no administrator |
| `daemon logs [-n 120]` | tail `paneld.log` |

The pid file lives in `%APPDATA%\TailnetPanel\paneld\pid.json`. "Running" takes
two checks: the process is alive **and** that port answers `/api/health` — Windows
reuses pids, and a pid alone yields a confident "running" that points at nothing.
When the process is gone the state reads `stale` and is cleared.

## HTTP API

All responses are JSON. Writes need `X-Panel: 1`.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | version, demo/readonly flags, resolved binary, config path, panel listen state |
| `GET`/`POST` | `/api/app/settings` | the panel's own config (`panel.json`): read, save, plus which fields need a restart |
| `POST` | `/api/app/key` | rotate the LAN access key (local clients only; the new key is returned once) |
| `POST` | `/api/app/restart` | apply a new bind address/port: answers with the target, then rebinds in place (falls back on failure) |
| `GET` | `/api/app/about` | version, Python/platform, uptime, paths, links (never touches the network) |
| `GET` | `/api/app/update?force=1` | latest release: whether it is newer, notes, assets (cached 6 h) |
| `POST` | `/api/app/login` | exchange the key for a cookie from a LAN client (`HttpOnly`, `SameSite=Strict`) |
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
| `POST` | `/mcp` | the MCP endpoint: JSON-RPC 2.0, `Authorization: Bearer tnpmcp_…`, stateless HTTP |
| `GET` | `/api/mcp` | MCP state: switch, endpoint, scopes, tools, tokens (never secrets) |
| `POST` | `/api/mcp/token` | mint a token (local clients only), returned once; `DELETE /api/mcp/token?id=` revokes |
| `POST` | `/mcp/p/<profile>` | hub endpoint: same protocol as `/mcp`, tools are the union of that profile's accounts; the token must be bound to it |
| `GET` | `/api/hub` | hub state: bindings (credential tail only), profiles with endpoints, the `serve` command |
| `POST` | `/api/hub/binding` · `/api/hub/profile` | create or update an account or a profile (local clients only) |
| `DELETE` | `/api/hub/binding?id=` · `/api/hub/profile?id=` | delete; removing an account prunes profiles that referenced it and names them in the response |
| `POST` | `/api/hub/test?id=` | one real `tools/list` against the upstream; returns the tool count and the round-trip time |
| `GET`/`POST` | `/api/guard` | audit state (rules, model, pending queue, recent verdicts) · save config (local clients only) |
| `POST` | `/api/guard/approve` · `/api/guard/deny` | approve (runs the call once in the background) or refuse; body `{"id": "ap_…"}` |
| `POST` | `/api/guard/test` | one sample call through the audit model; returns action / risk / duration |
| `GET` | `/api/daemon` | daemon state: running, pid, uptime, **whether it outlives the window**, autostart |
| `GET` | `/api/daemon/log?lines=` | tail of `paneld.log` |
| `POST` | `/api/daemon` | `{"action": "install"\|"uninstall"}` for autostart (local only) |
| `GET`/`DELETE` | `/api/log?limit=&kind=&q=` | the audit log; `kind` is `panel`/`mcp`/`guard`/`auth`/`error`; DELETE clears it |

Errors look like `{"error": "…", "code": "tailscale_not_connected", "hint": "…"}`.

## Development

```bash
python -m unittest discover -s tests -v          # 285 tests, no deps, no network
node --test tests/hujson.test.mjs                # 5 tests for the HuJSON parser (Node 20+)
python -m tailnet_panel --demo            # manual poking
python -m tailnet_panel.desktop --demo     # the desktop window, same data
python packaging/make_icon.py             # regenerate icon.ico after editing the favicon
python packaging/build.py --onefile       # build the single-file exe
ruff check .                              # optional, config in pyproject.toml
```

```
tailnet_panel/
  cli.py           argument parsing, doctor, startup banner
  server.py        routing, static assets, security guard rails
  tailscale.py     local daemon access + pure parsers (tested)
  controlplane.py  api.tailscale.com client (tested)
  config.py        per-user token config, atomic 0600 writes (tested)
  appconfig.py     panel.json + LAN access-key policy (tested)
  desktop.py       desktop shell: server + app-mode window, exits with the window
  service.py       owns the listening socket: in-place rebind for the 重启 button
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
* Taildrop, file transfer and `tailscale serve/funnel` are not exposed. The hub
  page prints the `tailscale serve` command but **does not run it** — that changes
  system state and may need elevation.
* Hub credentials sit in `hub.json` in plaintext (mode `0600`, next to
  `config.json`); keyring and 1Password references are 1.9.0.
* The hub lives inside the panel process: close the window and `/mcp/p/…` goes
  with it. A resident `paneld` is 1.8.0.
* Requires a `tailscale` binary that speaks the documented subcommands (1.30+).
* The desktop window needs an Edge/Chrome/Chromium-family browser on the machine
  (it is only used to draw the window); without one it falls back to the default
  browser. Bundling a real WebView would mean `pywebview`, which we skipped to stay
  dependency-free.
* The UI is Chinese-only for now.

## License

MIT — see [LICENSE](LICENSE).

Not affiliated with Tailscale Inc. "Tailscale" is a trademark of Tailscale Inc.;
this project merely talks to it.
