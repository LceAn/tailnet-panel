# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased] - 2026-12-31

### 修复

- Linux 和 macOS 的启动脚本现在能保留路径中的单引号和空格。测试分别验证 Windows 与 POSIX 的参数格式。
- Windows 桌面 CI 指定 `--onefile` 构建，确保启动验收和上传使用同一个文件。默认本地构建仍输出目录。

### 新增

- 桌面端与 Python 端的日志支持筛选后计数、分批加载和移动端阅读。写入与读取时过滤常见凭据，容忍中断的末行。桌面端补齐轮转、清空确认及操作记录。

## [2.0.0] — 2026-12-12

桌面程序换引擎了。同一个前端、同一份配置文件（`panel.json` / `config.json` /
`hub.json` / `mcp.json`），后端从 Python 换成 Go：**一个进程、一次启动、没有解包**。

### 现在能用的

* 概览、设备（只读 + 控制面动作）、网络、访问策略、账户、代码托管、
  MCP（令牌签发 / Profile / `/mcp` JSON-RPC）、本机设置、日志、关于、面板设置、
  常驻与开机自启
* 内建 MCP 工具 11 个（`tailnet_status` `list_devices` `get_device` `update_device`
  `delete_device` `get_acl` `set_acl` `get_dns` `set_dns` `whois` `approval_status`），
  按令牌作用域过滤
* 启动：从双击到能渲染约 0.1 s（进程内监听 1 ms），单进程

### 还没接的

* 审计队列（guard）：页面如实显示「已关闭 · 所有调用直接放行」，写入 501；
  调用仍逐条写入审计日志
* OAuth 授权：添加账号只支持访问令牌（PAT）
* `tailscale serve` 一键暴露：`/api/hub/serve` 返回未接管并给出等价命令
* 设置页的重启按钮（`restartSupported:false`）

Python 版仍在仓库里（`tailnet_panel/`），端口 8861 被 Go 版接走；要对照运行可用
`--port 8899` 起 Python 版。

## [1.11.2] — 2026-12-09

The one-file build was the wrong shape for a desktop app: it unpacked ~10 MB into
`%TEMP%` on every start, ran as two processes, and could delete its own assets
underneath a running server.

### Changed

* **The desktop build is a directory, not a single file.** `dist/Tailnet Panel/`
  starts in a fraction of a second instead of ~3 s, shows up as **one** process in
  Task Manager instead of two, and no longer has an unpack step that can vanish.
  `--onefile` still exists for anyone who wants the old shape.
* **One window is one process again.** 1.11.0 made the window start a headless
  hub behind your back, which doubled the process count for no visible reason.
  The window serves itself; 常驻 stays an explicit switch in the panel.
* **A second launch reliably raises the first window.** `FindWindowW` matched the
  title exactly, and this window's title is the page title — so it usually missed.
  Windows are now enumerated and matched by substring, with a short wait for the
  other instance to finish opening its window.

## [1.11.1] — 2026-12-09

1.11.0 read the separation too literally: it made the browser read-only, so a
device's key expiry or an ACL could not be changed from a browser tab at this
machine either. The line is not read-versus-write, it is *operate* versus
*reconfigure*.

### Changed

* Only 面板设置 is window-only now: `/api/app/settings`, `/api/app/key`,
  `/api/app/restart`, `/api/daemon` answer `403 desktop_only` to a browser.
  Device edits, policy saves, MCP tokens, hub accounts and audit approvals work
  from any tab at this machine again.
* The 「只读视图」 marker is gone — it was describing the wrong rule. A link to
  `#/settings` from a browser explains itself with a toast and lands on 概览.

## [1.11.0] — 2026-12-08

Two surfaces were being maintained as one. A browser tab could rewrite ACLs, mint
a token and retune the panel exactly like the window could, which meant every
feature had to be safe for both — and the double track is what made the last few
days look like whack-a-mole. This release picks one: **the window is the only
place that changes anything.**

### Changed

* **The browser view is read-only.** A browser attached to the desktop panel sees
  the same pages, minus 面板设置, with a 「只读视图」 marker in the header; every
  write to `/api/*` answers `403 desktop_only` with a sentence telling you where
  to do it instead. Reads, including 审计 and 日志, are untouched.
* **The window proves who it is.** It trades `?k=` for the `tp_shell` cookie at
  startup; when it attaches to an already-running `paneld` it fetches the token
  from `/api/app/shell-token` (loopback only) so it never arrives as an anonymous
  browser.
* **`archive/web-console/`** keeps the old shape — a terminal-launched server and
  a browser that could write — as a launcher plus a frozen snapshot, with a
  README explaining why it is archived. It runs; it just gives you the read-only
  view, because the writable browser path is gone on purpose.

### Notes

* A terminal-launched server (`python -m tailnet_panel`) still counts as an
  operator surface: there is no window, so the browser *is* the window there.
  Only the desktop build has the second, weaker surface to guard against.

## [1.10.4] — 2026-12-08

Two things a desktop app owes you: data on the first screen, and one window.

### Fixed

* **The windowed build could not read Tailscale at all.** A no-console process
  hands its children an invalid stdin handle, and `tailscale status` exited 1
  with no output — the panel showed 「读取 tailscale 状态失败」 on every page
  while the same command worked in a terminal. Children now get
  `stdin=DEVNULL`.
* **Edge replaced the window with 「无法更新 Microsoft Edge」.** The app window
  now launches with component updates and background networking off, so a
  blocked updater can no longer take over the only page we need it to render.
* **A second double-click opened a second window (and sometimes a second
  server).** A named mutex makes the window single-instance; the second launch
  restores and focuses the existing window instead of spawning anything.
* **The window now runs on a headless hub.** Window mode asks `paneld` to serve
  and only falls back to an in-process server if that fails, so closing the
  window no longer takes the MCP endpoint with it.
* **A failed status call is retried once.** On Windows the CLI occasionally
  exits with no output when spawned without a console; a silent exit is not
  evidence that Tailscale is down, and the error now names the exit code.

## [1.10.3] — 2026-12-08

`daemon start` with no flags ignored the panel's own settings and bound 8724
instead of the port configured in the UI — so "start the daemon" produced a
second, empty-looking hub on a port nobody was opening.

### Fixed

* `daemon start` now follows the saved host and port (then the last recorded
  port, then 8724). One command, the address you configured.
* The launcher on the desktop does the same thing and then opens the browser.

## [1.10.2] — 2026-12-08

The one-file build shipped without a working front end: `/api/health` answered,
every page answered 404 `index.html 缺失`. Two separate causes stacked up.

### Fixed

* **The daemon child inherited its parent's extraction directory.** A frozen
  parent passes `_MEIPASS2` down, and PyInstaller's child reuses it instead of
  unpacking its own copy. When `daemon start` exits, the bootloader deletes that
  directory — under a still-running server. Modules were already in memory, so
  the process looked healthy while every file on disk was gone. The child now
  gets a clean environment and extracts its own copy.
* **`_web_dir()` no longer trusts `__file__`.** In a frozen build it tries the
  package directory, then the unpack directory, then any `web/` inside it, and
  only accepts a directory that actually contains `index.html`.
* `/api/health` now reports `web.dir` and `web.assets`, because this class of
  failure is invisible until someone opens a page.

### Notes

* Tests cover both: the child environment, and a simulated bundle whose
  `__file__` points at nothing.

## [1.10.1] — 2026-12-08

A window that says "connection refused" is worse than no window: it looks like the
app is broken when the server simply left first.

### Fixed

* **A second launch no longer kills the first one's server.** Edge hands a URL to
  the instance already holding our profile and exits at once, which the shell read
  as "the user closed the window" — it then stopped the server, leaving a live
  window pointed at a dead port. An exit within two seconds is now treated as
  *delegated*: the panel keeps serving until it is really closed.
* Same fix covers the case where the browser process is reaped by whatever
  launched the app: the server no longer goes down with it.

## [1.10.0] — 2026-12-08

Two things a hub needs before it can be left alone: credentials that expire on
purpose, and an exposure path you can turn on without remembering a command.

### Added

* **Upstream OAuth 2.0** — authorization code with PKCE, a loopback redirect on
  the panel's own port, and refresh before the call rather than after a 401. A
  binding now chooses `token` or `oauth`; OAuth bindings carry
  authorize/token URLs, client id, optional secret and scopes, with presets for
  GitHub OAuth Apps and Gitee. Tokens are stored next to the credential
  (`hub.json`, 0600) and never returned by any endpoint — the UI sees
  `connected`, `expiresAt`, `scope` and the last four characters.
  * `POST /api/oauth/start` mints the consent URL; state is generated here, kept
    in memory for ten minutes, and consumed exactly once.
  * `GET /oauth/callback` is a browser navigation, so it bypasses the JSON write
    gate — but only from loopback, and it answers with a small HTML page rather
    than JSON so a human can read the result.
  * `POST /api/oauth/revoke` forgets the tokens and asks the provider to revoke
    them when the provider documents an endpoint.
  * Switching a binding back to `token` clears the OAuth tokens instead of
    leaving a live token in a file nothing will refresh or revoke.
* **一键暴露 (`tailscale serve`)** — the MCP page used to print the command and
  ask you to paste it. It now runs it: `serve --bg --https=443` for this port, and
  `serve reset` to take it down, with the current state (and the resulting
  `https://<tailnet>` URL) shown in the card. Local-only and audited as
  `hub.serve`; the command is still printed underneath for anyone who prefers a
  terminal.

### Notes

* GitHub's and Gitee's *Remote MCP* endpoints still authenticate with a PAT.
  OAuth here is for upstreams that speak standard authorization code — the
  presets exist because those two providers are where people already have OAuth
  apps, not because `api.githubcopilot.com` accepts them.
* A refreshed token is written back through a callback registered by the store,
  so the next request reuses it instead of refreshing again.

## [1.9.1] — 2026-12-08

Two smaller things that were missing rather than wrong: the hub could hold a
GitHub credential but had nowhere to look at it, and 面板设置 had grown into one
long scroll with six unrelated cards on it.

### Added

* **Gitee as a hub account kind.** `https://api.gitee.com/mcp`, a personal access
  token in `Authorization: Bearer`, exactly the shape GitHub uses. Deliberately no
  `X-MCP-*` narrowing headers: Gitee's Remote MCP does not document them, and
  sending a header the upstream ignores is worse than not sending it — the
  「只读」 switch still blocks write tools locally, it just cannot narrow the
  credential itself. The form says so.
* **代码托管 page** (接入 group, above MCP). Accounts grouped by provider, one row
  each: label, id, endpoint host, whether a credential is stored, and which
  Profiles use it. 测试 now opens the **list of tool names** instead of a toast
  with a number — the names are the thing you read when deciding a token is too
  wide. Add / edit / delete per provider, with the token page linked.

### Changed

* **面板设置 split into four sub-pages**: 账户 / 访问 / 外观 / 关于, with real
  addresses (`#/settings/access`). 访问 holds Web 访问, 监听 and 访问控制 — the
  three cards you touch together when exposing the panel. The tab survives a
  repaint, so saving the port no longer throws you back to the first pane.
* Hash routing keeps a deeper path instead of flattening it to the view id. Both
  `#/settings/access` and the existing `#/devices/dev=…` links depend on that.
* `bindingForm` is exported and takes a preset kind + reload callback, so the new
  page reuses one form instead of a second copy that drifts.

## [1.9.0] — 2026-12-08

The hub could already be reached at 3am — as long as a window was open. That is
not a hub, it is a dashboard with a party trick: closing the window took the MCP
endpoint, the tokens and the audit queue down with it. This release separates the
core from the shell. `paneld` is the server; the window becomes a client that
happens to run on the same machine.

### Added

* **`paneld`, a headless hub.** `tailnet-panel daemon start` spawns a detached
  copy of this program with no window, writes a pid file, and only reports
  success once `/api/health` actually answers — "started" that has not bound a
  socket is not started. `stop`, `restart`, `status` and `logs` round it out;
  `status --json` is for scripts.
* **A pid file that can be trusted.** Windows reuses pids, so a pid alone proves
  nothing. Liveness is checked first, then the port is asked for its identity,
  and only a real health answer counts. A pid file pointing at nothing is
  reported as `stale` and cleaned up instead of pretending to be running.
* **Autostart, per user, no administrator.** Windows gets a `.cmd` in the user's
  Startup folder; macOS a launchd agent with `KeepAlive`; Linux a systemd *user*
  unit with `Restart=always`. Deliberately not a Windows service: a service runs
  as SYSTEM, reads a different `%APPDATA%`, and would find none of the hub's
  credentials. Every path is a file the user owns and can delete.
* **A log file, and a way to read it.** A daemon has no console, so tracebacks go
  to `paneld.log` (rotated at 2 MB) and the MCP page shows the tail in a modal.
* **「常驻运行」card on the MCP page.** It answers the only question that matters
  here — *will the hub still be up when I close this window* — with three states:
  `常驻中` (this page is served by paneld), `随窗口` (the server lives inside the
  window), and the autostart switch. The distinction is invisible from the
  outside and is exactly how agents end up calling a dead endpoint.
* `GET /api/daemon`, `GET /api/daemon/log`, `POST /api/daemon`
  (`install` / `uninstall`) — local-only, like every other credential write.

### Changed

* `tailnet-panel daemon …` is a subcommand with its own parser; the flag-only
  parser made `--port` ambiguous between "the server I am starting" and "the
  daemon I am inspecting".
* Autostart writes a launcher script rather than a command line full of quotes,
  and that script carries `PYTHONPATH` when running from a source checkout —
  `No module named tailnet_panel` at logon is otherwise indistinguishable from a
  broken feature.
* Audit gained the `daemon.` action family, so turning autostart on and off shows
  up in 日志.

### Notes

* The approval queue is still in memory, so restarting the daemon forgets
  anything waiting for a human. That was already true; it matters more now that
  restarts are routine — the caller gets 「审批请求已失效」 rather than silence.
* `tailscale serve` remains the exposure path (a real certificate, no open
  port). The one-click button is 1.10.0; the command is already on the MCP page.

## [1.8.0] — 2026-12-07

The hub made one machine hold every credential and hand them to any connected
agent. That is the point, and it is also the failure mode: an agent that
misreads one sentence can call `delete_repository` with `force: true`, and
permissions do not help because the token is *supposed* to be allowed to delete.
This release puts a screen in front of every call — rules first, a model second,
a human when it matters — because a 7×24 hub has to be able to say no on its own.

### Added

* **审计 page** (安全 group, with a live badge for pending calls). Every
  `tools/call` on both `/mcp` and `/mcp/p/<profile>` is classified before it
  reaches the upstream:
  * `allow` — reads and queries, pass through;
  * `notice` — writes; executed, with one line added to the result saying what
    the audit saw;
  * `review` — deleting, permission changes, ACL rewrites, exports; parked and
    waiting for a human;
  * `deny` — deleting an organisation/workspace, bulk credential export; refused
    outright, no approval offered.
* **Rules that work offline** — a small table over the tool name (`*delete*`,
  `*secret*`, `*set_acl*`, `*transfer*` …) plus argument heuristics that separate
  "delete a repo" from "delete every repo": `force`/`permanent`/`recursive`,
  wildcard targets, twenty-item batches, `limit: 5000` reads. Every verdict names
  the rule that produced it, so a false positive is a rule to edit, not a mystery.
* **An optional model as a second opinion** — any OpenAI-compatible endpoint
  (OpenAI, DeepSeek, local Ollama), URL + model + key, `writes` or `all` scope,
  timeout, and a "model broken → use rules / park the call" switch. It sees a
  redacted copy of the arguments, and its prompt says the tool name and
  description are untrusted data — a hostile MCP server can put instructions in
  a tool description. By default it can only *raise* the level; lowering
  `review` to `notice` is a checkbox that is off.
* **A real approval queue** — approving runs the call once, in the background,
  and stores its result; `approval_status` (a tool both endpoints now advertise)
  fetches it, or lists what is still waiting. `waitSeconds` can hold the MCP
  request open instead, for clients that would rather block than poll. Requests
  expire after 30 minutes; nothing is written to disk, because a restart also
  loses the caller.
* **Shadow mode** — record what *would* have been refused and let everything
  through. The way to find out whether the rules fit before they start refusing
  work.
* **Three custom lists** — always deny, always ask, always allow (glob per line).
  The allow list can clear a `review`, but not the two built-in `deny` rules:
  "delete the organisation" and "export the credentials" stay refused.
* **`guard.*` in the audit log** — review, deny, approve, reject, shadow,
  settings changes and model tests, with level, rule, and the model's verdict.
  The 日志 page has a 审计 filter and a separate source pill.

### Changed

* `delete_device` and `set_acl` from the panel's own MCP now park for approval by
  default; renaming a device still goes straight through with a notice.
* `tools/list` includes `approval_status`, so a client that received an approval
  id can always come back for the result even when the upstream is offline.
* `guard.json` (next to `config.json`, written atomically with `0600`) holds the
  rule set and the model key. The key is never returned by the API — only "set"
  and the last four characters.

### Notes

* Approvals live in memory only: a restart forgets them. That is honest — the
  caller is gone too — but it is also why `paneld` (a 7×24 host for the hub)
  moved to 1.9.0: a service wrapper without this screen would just be a nicer
  way to delete a repository at 3am.
* The model is a convenience, not a dependency. With no key and no internet the
  rule table still decides everything; the panel never needs to phone home for
  the guard to work.

## [1.7.0] — 2026-12-07

The panel stops being only a panel. It can now front other MCP servers, so one
credential stored on this machine serves every agent and every device — without
each of them getting its own vendor token, and without the second GitHub account
needing a second install.

### Added

* **The hub** (MCP 页 → 中枢) — three objects, deliberately:
  * a **binding** is one upstream plus one credential (two GitHub accounts = two
    bindings, same URL, different tokens);
  * a **profile** is a named set of bindings plus a read-only switch;
  * a **token** (already existed) now carries a `profile`, so one profile can
    have one token per device and losing a laptop costs a revocation.
* **`POST /mcp/p/<profile>`** — a separate MCP endpoint per profile.
  `tools/list` is the union of that profile's bindings; with more than one
  account the tool names are prefixed (`gh-work__list_repos`) so they cannot
  collide, and a bare name plus `"account": "gh-work"` also works for agents
  that only pass arguments.
* **Narrowed twice, on purpose** — the profile decides which tools are advertised
  at all, and the credential is narrowed upstream with the headers the vendor
  understands: `X-MCP-Readonly`, `X-MCP-Toolsets`, `X-MCP-Exclude-Tools` for
  GitHub. Filtering only locally would leave a token that can still do
  everything if it leaks.
* **One broken account does not blind the others** — an unreachable binding is
  reported and skipped; only a profile with no working binding fails.
* **测试 button** per account: one fresh `tools/list`, with the upstream's own
  words when it fails (`HTTP 401（凭据无效或没有权限） unauthorized: token
  authentication failed` rather than "network error").
* **Where other devices connect** — the page shows the `tailscale serve --bg
  --https=443` command and the resulting `https://<host>.<tailnet>.ts.net/mcp/p/…`
  address. The panel does not run it: that changes system state and may need
  elevation, so it stays a copyable command.

### Changed

* Tokens are now either *panel* tokens (scopes, as before) or *hub* tokens
  (`profile`). A hub token cannot call the panel's own tools and a panel token
  cannot open a profile; the error says which door the token belongs to.
* Tool lists from upstreams are cached for five minutes, so a client's
  reconnect does not pay for a network round trip.

### Notes

* `hub.json` holds upstream credentials, so it is written with the same atomic
  `0600` path as `config.json`. Plaintext on disk is still plaintext; keyring and
  1Password references are 1.9.0, not here.
* `paneld` (running the hub without the window, as a service) moved to 1.8.0 —
  a 7×24 shell around an empty hub would have been the wrong order.

## [1.6.0] — 2026-12-07

The sidebar stopped being a pile, and the panel stopped being a website that
happens to have a window: browser access is now a switch, and the API token
moved to where the rest of the panel's own configuration lives.

### Added

* **Web access switch** (`panel.json: web`, 面板设置 → Web 访问) — off means the
  desktop window is the only client. The socket is pinned to `127.0.0.1`, the
  window trades a one-time `?k=` for an `HttpOnly; SameSite=Strict` cookie and a
  303 back to `/`, and every other browser gets an explanation page (403) instead
  of the app. MCP is unaffected: it authenticates with a bearer token.
  A CLI or `--shell browser` run cannot save it (409) — there would be no window
  left to get back in through.
* **Account card in 面板设置** — token state, rotate, clear, and the same
  create-and-verify form the 账户 page used to hold. Rendered as a one-row list,
  so a second account is more rows rather than a second UI.
* `docs/architecture.md` — how a second provider (Cloudflare and friends) plugs
  in: provider/account/client, capability-based pages, `config.json` v2, and MCP
  tool namespacing with backward-compatible aliases.

### Changed

* **Sidebar grouping** (`app.js`) — 概览, then **tailnet** (设备 / 网络 / 访问策略 /
  账户), **接入** (MCP / 日志), **本机** (本机设置 / 面板设置 / 关于). Ten items in one
  column read as a pile; the groups are air, not rules.
* **账户 page** keeps members, auth keys, tailnet settings and webhooks — the
  things that belong to the tailnet — and shows the token's state with a link to
  面板设置 instead of asking for it in a second place.
* `panel.json` with `web: false` forces `host` to loopback and `allowLan` off, so
  a hand-edited file cannot leave a LAN listener with a gate nobody can pass.

### Fixed

* `desktop.py` annotated `Optional[Dict[str, Any]]` without importing `Dict` or
  `Any` (`from __future__ import annotations` hid it at runtime, ruff did not).

## [1.5.0] — 2026-12-07

The panel stopped being only a place where *you* click things: it now lends its
capabilities to other tools through MCP, with scopes instead of the account-wide
Tailscale key, and it writes down everything it did.

### Added

* **MCP server** (`tailnet_panel/mcp.py`, `POST /mcp`) — streamable HTTP,
  stateless: one JSON-RPC POST, one JSON answer. Tools: `tailnet_status`,
  `list_devices`, `get_device`, `update_device`, `delete_device`, `get_acl`,
  `set_acl`, `get_dns`, `set_dns`, `whois`.
* **Scoped tokens** (`tnpmcp_…`): `read`, `devices:write`, `devices:delete`,
  `policy:write`, `dns:write`. `tools/list` only advertises what the token may
  call, so a read-only token cannot even see `delete_device`. Secrets are stored
  as SHA-256, shown once, revocable individually, counted and timestamped on use;
  minting is local-only so a LAN session cannot create credentials.
* **MCP page** — switch, endpoint with copy, a ready-to-paste client config, the
  token table, the scope/permission matrix and the tool catalogue.
* **Audit log** (`tailnet_panel/audit.py`, `operations.log`) — one JSON object per
  line, rotated at 1 MiB with one backup. Every write (panel settings, device
  actions, ACL, DNS, keys, tokens), every login attempt and every MCP call is
  recorded with actor, source IP, result and duration. Refused writes are kept
  too, including "this token tried to delete a device without the scope".
* **日志 page** — newest first, filters (面板 / MCP / 失败), search, one-click
  clear (which is itself recorded).
* `mcp` in `panel.json` turns the endpoint off entirely.

### Changed

* `/api/app/about` now reports the audit and MCP file paths.
* The device table gained a quiet second line under every device with its
  **private addresses** — MagicDNS name, IPv4, IPv6 — each copying on click. The
  address you paste into `ssh` was previously something you selected by hand out
  of a table cell.

### Notes

* The audit log is deliberately not a request log: a page that refreshes every
  two seconds would bury the one line that matters.
* Demo mode keeps both stores in memory, so a `--demo` run leaves no fake
  history or credentials behind.

## [1.4.0] — 2026-12-06

There is now a 关于 page, and the panel tells you when a newer release exists
instead of leaving you to check the repository by hand.

### Added

* **关于 page** (`web/js/views/about.js`, `/api/app/about`) — version, how it was
  installed (packaged exe vs `pip`), Python and platform, uptime, the paths of
  `config.json` / `panel.json`, the Tailscale client it found, and a one-click
  diagnostic block for issue reports. No network, so it renders instantly.
* **Update hint** (`update.py`, `/api/app/update`) — asks the GitHub releases API
  once after start and shows a slim accent banner ("有新版本 v1.4.0") with the
  release notes, the assets with sizes, and a 忽略 button that remembers the tag
  in `localStorage`. The sidebar carries a 可更新 pill while it is unseen.
* `checkUpdates` in `panel.json` (on by default) turns the check off; with it off
  `/api/app/update` answers `disabled: true` and never opens a socket.
* The native window sends off-origin links to the system browser instead of
  navigating its own Chromium away from the panel (`target="_blank"` used to open
  nothing at all). `same_origin()` decides that, and is unit-tested without Qt.

### Changed

* The update check is the only request this app makes outside your own network:
  one call per 6 hours at most, failures cached for 10 minutes, and a machine
  with no route to GitHub just gets a sentence instead of a hang. Nothing about
  the machine is sent — it is a plain `GET` of a public release document.
* 关于 card in 面板设置 gained a **版本与更新** button, and the 检查更新 switch
  sits next to 只读模式 / 启动时打开浏览器 (it applies on save, no restart).

### Fixed

* `packaging/build.py` (single-file build) produced a 210 MB exe on a machine
  that had PySide6 installed for the native build: the recipe named Qt as a
  hidden import, and PyInstaller copies whatever it is told to keep. The small
  build now excludes `PySide6`/`shiboken6` outright — it is the Edge-window
  build, and `qt_window.available()` already handles Qt being absent.
  `tests/test_packaging.py` reads both recipes so the split cannot drift again.

## [1.3.3] — 2026-12-06

The desktop build was an Edge window in everything but name. It now has a second
window implementation that is a real application: Qt WebEngine, its own
Chromium, no browser process anywhere.

### Added

* **原生窗口** (`tailnet_panel/qt_window.py`) — a Qt window with system frame, our
  icon, remembered position and size. Geometry is clamped so unplugging a monitor
  cannot strand the window off-screen. One process, and the renderer is
  `QtWebEngineProcess.exe`, not `msedge.exe`.
* `--shell {auto,qt,app,browser}` — `auto` uses the native window when PySide6 is
  importable and falls back to the Edge app window otherwise; `--shell app` forces
  the light path (useful on a machine you do not want to install 200 MB of Qt on).
* `packaging/build.py --native` + `tailnet-panel-native.spec`: a **directory**
  build, because a single file has to unpack ~200 MB of Qt on every launch
  (50 s measured) while the directory starts in 5.5 s.
* CI builds the native package on a tag and attaches it next to the light exe;
  15 tests for geometry and state handling (136 total).

### Changed

* The native build prunes what a frozen widgets + WebEngine app can never load —
  Qt's 164 translation files, the `.debug.pak` / `.debug.bin` halves of the
  WebEngine resource packs, and the Quick3D / Charts / Multimedia / 3D modules
  with their qml trees and plugins. 566 MB → 390 MB, and the panel still renders
  the dashboard in the same window.
* `desktop` extra pulls `PySide6-Essentials` + `PySide6-Addons` +
  `PySide6-WebEngine` (WebEngine became its own wheel in 6.12). The base install
  still has no dependencies at all.

### Fixed

* CI: `ubuntu-latest` is Ubuntu 26.04 now and `setup-python` has no 3.9 build for
  it, so that cell failed before running a test — which, because every other job
  needed it, also skipped the desktop build and the release. 3.9 moved to
  `ubuntu-22.04`, actions moved to `checkout@v5` / `setup-python@v6`.
* The desktop build ignored `port` and `host` from 面板设置 and always used 8724
  (see 1.3.2).

## [1.3.2] — 2026-12-06

The desktop build ignored the port saved in 面板设置: it took 8724 from the
parser's default regardless, which is exactly the port a running CLI instance
holds. Double-clicking then silently attached to that other panel instead of
starting its own.

### Fixed

* `tailnet-panel-desktop` now builds its parser from the saved settings, so
  `port` and `host` from 面板设置 are the defaults. The stock 8724 still becomes
  "any free port" (two copies should not fight), a port you pinned is honoured,
  and `0` keeps meaning auto.
* The saved `host` is respected too — a panel configured for `0.0.0.0` opens the
  window against the same binding instead of quietly falling back to loopback.
* `desktop.pick_port()` extracted so the rule is testable; 5 tests (121 total).

## [1.3.1] — 2026-12-06

Changing the bind address or the port used to mean finding the terminal and
pressing Ctrl+C. Now the settings page restarts the panel itself.

### Added

* **重启面板** — a button in 面板设置 (in the 监听 card's header, and again in the
  "changes pending" notice). It closes the listening socket and rebinds to the
  saved address without touching the process, so the desktop window survives and
  a running `tailscale` is unaffected. Same port: the page polls until it answers
  and repaints. New port: the page follows the panel to the new URL, keeping the
  current route hash. Unsaved edits are saved first; a bind that fails falls back
  to the old address and the page says so instead of going dark.
* `POST /api/app/restart` — returns the address it is about to bind, then rebinds
  ~350 ms later (after the response is written). Guarded by the same
  `X-Panel`/`Origin`/access-key rules as the rest of `/api/app/*`, and usable in
  read-only mode, because lockout should not be a one-way door.
* `tailnet_panel/service.py` — a supervisor that owns the socket: one thread
  serves whatever server is current, which is what makes an in-place rebind
  possible for both the CLI and the desktop window (re-exec would orphan one).
* 9 tests (116 total) for the swap: port move, port kept when set to auto, host
  widening on the same port, bind failure with fallback, and the guards.

### Changed

* `cli.start_server()` now returns a `PanelService` instead of a
  `(server, runtime)` tuple — the socket owner is the thing both front ends need.
* `Runtime` recomputes the `Host` allow-list on rebind (`apply_host`), so changing
  127.0.0.1 ⇄ 0.0.0.0 does not need a restart of the process.

## [1.3.0] — 2026-12-06

The panel stops being just a web page: it gets a window you can launch, its own
settings file, and a password in front of LAN access — so the "expose it to the
LAN" case is no longer something you have to be brave about.

### Added

* **Desktop build.** `tailnet-panel-desktop` (or `tailnet-panel --desktop`) starts
  the same server on a free private port and opens it with Edge/Chrome in **app
  mode** — no address bar, no tabs, a dedicated profile so the window size
  survives restarts. One window is one process: closing it shuts the server down,
  nothing is left listening. No new dependencies.
* **`dist/Tailnet Panel.exe`** — a single-file, windowed PyInstaller build
  (~9.5 MB, no console) via `python packaging/build.py`. Logs land in
  `%APPDATA%\TailnetPanel\desktop.log`.
* **Icon pipeline.** `packaging/make_icon.py` rasterises the favicon mark and
  packs it into a multi-size `.ico` with nothing but the standard library.
* **Panel settings page (面板设置)** and `panel.json` in the user config dir —
  the panel's own configuration, deliberately separate from the API token file:
  `host`, `port`, `allowLan`, `readonly`, `openBrowser`, `theme`, `accessKey`.
  Restart-only fields are flagged in the UI, which also hands you a copyable start
  command; everything else takes effect immediately.
* **LAN access gate.** Binding `0.0.0.0` generates a 32-character key. Loopback
  clients stay password-free; every other client gets a login page and a key sent
  as `X-Panel-Key` or the `tp_key` cookie (`HttpOnly`, `SameSite=Strict`, 30 days),
  compared with `hmac.compare_digest`. Failures are delayed, and the API refuses
  to accept a new key from the network.
* `/api/app/settings`, `/api/app/key`, `/api/app/login`; `/api/health` now reports
  the panel's listen state, whether a key is required and where the file lives.
* 26 new tests (107 total) covering `panel.json` sanitising, the settings API and
  the gate against real non-loopback sockets, plus the desktop shell's argument
  handling.

### Changed

* CLI defaults now come from `panel.json`; flags override them for that run.
  `--readonly` gained a `--no-readonly` counterpart, and `--port 0` means "pick
  something free" (what the desktop build does by default, so it never fights a
  command-line instance over 8724).
* Panel settings writes bypass `readonly` — otherwise turning read-only on would
  be a one-way door. They still require `X-Panel`, a same-origin `Origin` and,
  on the LAN, the key.
* The login page is served under its own `Content-Security-Policy`
  (`default-src 'none'`), and stays usable when the panel's JS is not.
* Sidebar is now seven pages; 面板设置 is where 端口 / 监听地址 / 局域网口令 /
  只读 / 默认主题 live.

### Fixed

* Two `Content-Security-Policy` headers were sent whenever a handler supplied its
  own, which browsers treat as the intersection — the login page would have been
  blank.
* With a wildcard bind, the same-origin check rejected legitimate writes because
  it compared `Origin` against `127.0.0.1`; it now falls back to the request's
  `Host` header.
* The 面板设置 page collapsed into a single narrow column at 700–1100 px, and long
  config paths wrapped mid-character. Paths in the UI now show as `~\AppData\…`.
* `Runtime` defaulted to whatever `panel.json` happened to be on the machine,
  which made tests order- and machine-dependent; defaults now come from code.

## [1.2.0] — 2026-12-06

Closes the feature gaps against the control-plane API and rebuilds the UI as a
design-system front end, because the panel is meant to be maintained rather than
demoed once.

### Added

* **Policy editor you can actually work in.** Syntax-highlighted HuJSON with a
  line-number gutter, soft-wrap toggle, Tab indent and `Ctrl/⌘+S`; 校验 runs the
  draft through `/acl/validate` without writing; 模拟 asks `/acl/preview` which
  rule lines would let a given user or `IP:port` through and jumps to them; 结构
  parses `groups` / `tagOwners` / `hosts` / `acls` into a readable outline; 片段
  inserts common rule snippets at the caret. Saves still carry `If-Match`, and a
  `412` reloads instead of overwriting.
* **Auth keys** — list, create (one-time reveal with copy, expiry presets,
  capability preview) and revoke.
* **Tailnet settings** — approval toggles, auto-updates, HTTPS certificates, flow
  logs, posture collection and key duration, written with `PATCH /tailnet/-/settings`.
* **Members and webhooks** — read-only tailnet roster with roles/status, and the
  webhook endpoints with their event subscriptions.
* **Device drawer** — one panel for addresses, ping, `tailscale ssh`, connection
  facts, tags, key expiry, authorisation, exit-node approval, per-route subnet
  approval and device deletion, applied as a single diff.
* **Command palette** (`Ctrl/⌘+K`), light/dark/auto theme, deep links to a device
  (`#/devices/dev=<id-or-ip>`).
* Responsive layout down to phone width.

### Changed

* **Front end rebuilt as ES modules over design tokens** (`css/tokens.css` +
  components/views, `js/views/*`), with a single API layer that adds the write
  header, and cached, de-duplicated loaders. No build step, no dependencies.
* Route state is now read per device (`GET /device/{id}/routes`). The list
  endpoint stopped returning `advertisedRoutes` / `enabledRoutes` / `isExitNode`,
  which is why route approvals used to show up empty.
* 网络 replaces the old 体检 tab and owns DNS; the netcheck panel is shared with
  概览.

### Fixed

* An empty drawer (560 px, `display: flex`) stayed in the layout and covered the
  right half of every page. `[hidden]` now wins globally.
* DERP latency bars were invisible: the track and fill were `<span>`s, so
  `height` and percentage `width` were ignored.
* Editor line numbers drifted out of alignment with the code, and wrapped lines
  lost their numbering.
* `#/devices/dev=<ipv4>` deep links did not parse because IPv4 dots were not
  allowed by the route pattern.
* The 结构 outline rejected Tailscale's own policy file: HuJSON allows trailing
  commas and the parser only stripped comments. A 96-line real policy reported
  `Expected double-quoted property name` and the outline came up empty. The
  parser now lives in `js/hujson.js` with its own tests.
* Opening 访问策略 scrolled the page ~1400 px down, because focusing the textarea
  pulled the (unbounded) editor into view; the same growth pushed the rail out of
  reach. Focusing no longer scrolls, and the editor card caps at the fold so long
  files scroll their own text.

## [1.1.0] — 2026-12-06

Fixes the two things that made the account tab feel half-finished once a real
token was pasted: the policy editor could not actually write, and per-device
settings were hidden behind blind yes/no prompts.

### Fixed

* **ACL edits were silently dropped.** The client posted `{"acl": "<text>"}`,
  but the policy endpoints take the HuJSON file as the raw request body — so
  every save came back as a validation error while the UI reported it as
  accepted. The body is now sent verbatim with `Content-Type: application/hujson`.
* **Policy reads stripped comments.** `GET /acl` was requested with
  `Accept: application/json`, which returns a normalised blob; the editor now
  asks for `application/hujson`, so comments and formatting survive a
  round-trip.
* **Concurrent edits could be overwritten.** Writes now carry the ETag from the
  last read in `If-Match`; a stale editor gets `412` and an actionable hint
  instead of clobbering someone else's change.
* Noisy `ConnectionAbortedError` tracebacks when a browser cancelled a fetch.

### Added

* Per-device management panel: key expiry (永不过期), device authorisation,
  exit-node approval, **subnet route approval as checkboxes** over the routes
  the device actually advertises, tags and rename — all diffed and applied in
  one go, with partial-failure reporting.
* ACL panel: 校验 (dry-run, nothing written), 保存 with ETag guard, 重新载入,
  and a parsed summary of `groups` / `hosts` / `acls` so the policy is readable
  without staring at raw JSON. `#account/dev=<id>` deep-links a device.
* Advertised-but-unapproved routes surface as a 待批准 badge in the device table.
* 6 new unit tests for the policy client (raw body, ETag, 200-with-message).

## [1.0.0] — 2026-12-05

First release. The feature set was built and validated against a real
16-device tailnet (Tailscale 1.104.7 on Windows 11) and a demo backend.

### Added

* Device dashboard read from `tailscale status --json`: MagicDNS name, IPv4/IPv6,
  OS, direct vs DERP path with relay node, RX/TX counters, online/offline with
  relative last-seen, tags, exit-node markers, click-to-copy IPs.
* Key-expiry warnings with four severity levels (expired, ≤7 days, ≤30 days,
  ≤60 days), with an aggregate counter in the stat row.
* `tailscale ping` probe rendered inline, including the DERP path it reports.
* Network health panel from `tailscale netcheck`: UDP hole punching, public
  IPv4/IPv6, port mapping, NAT type, nearest DERP, and latency bars for every
  DERP region.
* "This machine" settings via `tailscale set`: connect/disconnect, exit node,
  accept routes, accept DNS, ShieldsUp, exit-node LAN access, hostname, plus a
  `whois` lookup.
* Optional account management through the control-plane API: rename, tags, key
  expiry, approved routes, delete, tailnet DNS and the ACL policy editor.
* API token handling that validates against `/tailnet/-/devices` *before*
  persisting; stored atomically with mode `0600`, never echoed to the page.
* `--demo` mode with a fully synthetic tailnet, used for docs screenshots.
* `--readonly`, `--check`, `--allow-lan`, configurable port/host/binary path.
* Hardened local server: loopback-only default, `Host` allow-list against DNS
  rebinding, `X-Panel` + `Origin` guard on writes, restrictive CSP, 2 MiB body
  cap, no-store caching, request timeouts.
* 51 unit and end-to-end tests (stdlib `unittest`, no network), GitHub Actions
  matrix over Windows/macOS/Linux and Python 3.9–3.13.
* Packaged as a `pipx`-installable CLI with a PyInstaller build script for a
  standalone Windows executable.

### Known limitations

* Remote device writes require a control-plane token; the local daemon can only
  manage the machine it runs on.
* Auth keys, webhooks, device posture, Taildrop and `serve/funnel` are not
  wrapped.
* The UI is Chinese-only; strings are ready for a locale switch but the switch
  itself does not exist yet.

[1.3.3]: https://github.com/LceAn/tailnet-panel/releases/tag/v1.3.3
[1.3.2]: https://github.com/LceAn/tailnet-panel/releases/tag/v1.3.2
[1.3.1]: https://github.com/LceAn/tailnet-panel/releases/tag/v1.3.1
[1.3.0]: https://github.com/LceAn/tailnet-panel/releases/tag/v1.3.0
[1.2.0]: https://github.com/LceAn/tailnet-panel/releases/tag/v1.2.0
[1.1.0]: https://github.com/LceAn/tailnet-panel/releases/tag/v1.1.0
[1.0.0]: https://github.com/LceAn/tailnet-panel/releases/tag/v1.0.0
