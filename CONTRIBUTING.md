# Contributing

Thanks for taking a look. This is a small, dependency-free project — keeping it
that way is the main design constraint.

## Ground rules

* **No third-party dependencies.** Standard library only, for the package and
  for the tests. `pyinstaller` in `scripts/` is the single exception, and it is
  a build-time tool.
* **No shelling out to anything but `tailscale`.** Values that reach a subprocess
  must be validated first; see `valid_ip` and the `--hostname` check in
  `tailscale.py`.
* **No new outbound hosts.** `api.tailscale.com` is the only one, and only via
  `controlplane.py`.
* **The UI is not allowed to trust the backend.** Every dynamic string goes
  through `esc()`; every write goes through `X()` so the `X-Panel` header is set.

## Getting set up

```bash
git clone https://github.com/LceAn/tailnet-panel.git
cd tailnet-panel
python -m unittest discover -s tests -v   # no install step needed
python -m tailnet_panel --demo            # synthetic data, safe to poke
```

Python 3.9 is the floor; avoid syntax newer than that (no `match`, no
`X | Y` annotations at runtime).

## Adding an endpoint

1. Route it in `tailnet_panel/server.py` (`do_GET` / `do_POST` / `do_DELETE`).
2. Implement it on `Tailscale` (local) or `ControlPlane` (remote), and add the
   same method to the demo backend in `demo.py` so `--demo` keeps working.
3. Cover it in `tests/test_server.py`; if it parses command output, add a pure
   parser plus a fixture test in `tests/test_tailscale.py`.
4. If it changes data the overview table shows, update `web/app.js` accordingly.

## Before opening a PR

```bash
python -m unittest discover -s tests -v
ruff check .          # optional but appreciated
```

Screenshots for the README must come from `--demo`, never from a real tailnet:
hostnames, tailnet names, IPs and account emails are all visible in a capture.

## Commit messages

Imperative mood, one logical change per commit, body wrapped at 72 characters.
Example: `Add DERP latency cache so netcheck is not re-run per refresh`.
