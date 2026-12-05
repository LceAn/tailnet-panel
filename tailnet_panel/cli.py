"""Command line entry point.

``python -m tailnet_panel`` and the installed ``tailnet-panel`` script both land
here. The CLI stays deliberately small: start a server, or run a doctor check.
"""

from __future__ import annotations

import argparse
import errno
import ipaddress
import logging
import os
import socket
import sys
import threading
import webbrowser
from typing import List, Optional

from . import __version__
from .config import config_path
from .controlplane import ControlPlane
from .server import Runtime, create_server, static_assets
from .tailscale import Tailscale

ENV_PORT = "TAILNET_PANEL_PORT"
ENV_HOST = "TAILNET_PANEL_HOST"
DEFAULT_PORT = 8724
DEFAULT_HOST = "127.0.0.1"

LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tailnet-panel",
        description="Local web dashboard for a Tailscale tailnet. "
                    "Reads devices from the local tailscaled; never phones home.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""examples:
  tailnet-panel                     # http://127.0.0.1:8724, opens the browser
  tailnet-panel --port 9000 --no-open
  tailnet-panel --demo              # synthetic data, nothing touched
  tailnet-panel --readonly          # browse only, all writes rejected
  tailnet-panel --check             # doctor: is tailscaled reachable?
""",
    )
    parser.add_argument("-p", "--port", type=int,
                        default=int(os.environ.get(ENV_PORT, DEFAULT_PORT)),
                        help="TCP port on loopback (default: %(default)s)")
    parser.add_argument("--host", default=os.environ.get(ENV_HOST, DEFAULT_HOST),
                        help="interface to bind (default: %(default)s)")
    parser.add_argument("--tailscale", metavar="PATH", default=None,
                        help="path to the tailscale executable")
    parser.add_argument("--readonly", action="store_true",
                        help="reject every write request")
    parser.add_argument("--demo", action="store_true",
                        help="serve synthetic data instead of the local daemon")
    parser.add_argument("--allow-lan", action="store_true",
                        help="required together with a non-loopback --host")
    parser.add_argument("--open", dest="open_browser", action="store_true",
                        default=True, help="open the dashboard (default)")
    parser.add_argument("--no-open", dest="open_browser", action="store_false",
                        help="do not open a browser window")
    parser.add_argument("--check", action="store_true",
                        help="print a diagnostic report and exit")
    parser.add_argument("-v", "--verbose", action="count", default=0,
                        help="more logging (-vv for request logs)")
    parser.add_argument("--version", action="version",
                        version="tailnet-panel " + __version__)
    return parser


def is_loopback(host: str) -> bool:
    if host in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def configure_logging(verbosity: int) -> None:
    level = logging.WARNING
    if verbosity == 1:
        level = logging.INFO
    elif verbosity >= 2:
        level = logging.DEBUG
    logging.basicConfig(level=level, format="%(levelname)s %(message)s")


def pick_backend(args: argparse.Namespace):
    """Return ``(backend, control_plane)`` for real or demo mode."""
    if args.demo:
        from .demo import DemoControlPlane, DemoTailscale
        return DemoTailscale(), DemoControlPlane()
    return Tailscale(args.tailscale), ControlPlane()


def doctor(args: argparse.Namespace) -> int:
    backend, cp = pick_backend(args)
    report = backend.doctor()
    line = "-" * 58
    print(line)
    print("Tailnet Panel %s — diagnostic" % __version__)
    print(line)
    print("platform      %s %s" % (sys.platform, sys.version.split()[0]))
    print("tailscale     %s" % report.get("exe"))
    print("version       %s" % (report.get("version") or "unknown"))
    print("connected     %s" % ("yes" if report.get("connected") else "NO"))
    if report.get("connected"):
        print("tailnet       %s" % (report.get("tailnet") or "?"))
        print("devices       %d (%d online)"
              % (report.get("peers", 0), report.get("online", 0)))
        print("backendState  %s" % (report.get("backendState") or "?"))
    else:
        print("error         %s" % report.get("error"))
        if report.get("hint"):
            print("hint          %s" % report["hint"])
    print("api token     %s" % ("configured (…%s)" % cp.tail() if cp.configured() else "not set"))
    print("config file   %s" % config_path())
    print("web assets    %d" % len(static_assets()))
    print(line)
    return 0 if report.get("connected") or args.demo else 1


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(args.verbose)

    if args.check:
        return doctor(args)

    if not is_loopback(args.host) and not args.allow_lan:
        print("refusing to bind %s: this panel can change network settings and may\n"
              "hold an API token. Add --allow-lan if you really mean to expose it."
              % args.host, file=sys.stderr)
        return 2

    backend, cp = pick_backend(args)
    runtime = Runtime(backend, cp, host=args.host,
                      readonly=args.readonly, demo=args.demo)

    try:
        server = create_server(runtime, args.host, args.port)
    except OSError as exc:
        if exc.errno in (errno.EADDRINUSE, 10048):
            print("port %d is already in use — try --port %d"
                  % (args.port, args.port + 1), file=sys.stderr)
        elif exc.errno in (errno.EACCES, 10013):
            print("not allowed to bind port %d — pick a port above 1024" % args.port,
                  file=sys.stderr)
        else:
            print("cannot start server: %s" % exc, file=sys.stderr)
        return 2

    port = server.server_address[1]
    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = "http://%s:%d" % (display_host, port)

    info = backend.info()
    counts = ""
    try:
        snapshot = backend.snapshot(force=True)
        counts = "%d (%d online)" % (len(snapshot["peers"]),
                                     sum(1 for p in snapshot["peers"] if p["online"]))
    except Exception as exc:  # noqa: BLE001 - the panel still works read-wise
        counts = "unavailable — %s" % getattr(exc, "message", exc)

    print("")
    print("  Tailnet Panel %s%s" % (__version__, "  [demo data]" if args.demo else ""))
    print("  " + "-" * 56)
    print("  dashboard   %s" % url)
    print("  tailscale   %s" % info.get("exe"))
    print("  devices     %s" % counts)
    print("  config      %s" % config_path())
    if args.readonly:
        print("  mode        read-only")
    print("  " + "-" * 56)
    print("  Ctrl+C to stop")
    print("")

    if args.open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        print("\nstopping…")
    finally:
        server.server_close()
    return 0


def _free_port(host: str) -> int:  # pragma: no cover - helper for tests/docs
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
