# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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

[1.0.0]: https://github.com/LceAn/tailnet-panel/releases/tag/v1.0.0
