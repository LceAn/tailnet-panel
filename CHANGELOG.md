# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

[1.2.0]: https://github.com/LceAn/tailnet-panel/releases/tag/v1.2.0
[1.1.0]: https://github.com/LceAn/tailnet-panel/releases/tag/v1.1.0
[1.0.0]: https://github.com/LceAn/tailnet-panel/releases/tag/v1.0.0
