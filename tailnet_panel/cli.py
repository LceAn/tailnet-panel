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
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import __version__, appconfig
from .config import config_path
from .controlplane import ControlPlane
from .server import Runtime, static_assets
from .service import PanelService
from .tailscale import Tailscale

ENV_PORT = "TAILNET_PANEL_PORT"
ENV_HOST = "TAILNET_PANEL_HOST"
DEFAULT_PORT = 8724
DEFAULT_HOST = "127.0.0.1"

LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}


def build_parser(settings: Optional[Dict[str, Any]] = None) -> argparse.ArgumentParser:
    """Build the CLI. Saved panel settings provide the defaults, flags win."""
    cfg = settings if settings is not None else appconfig.sanitize({})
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
  tailnet-panel daemon start        # headless hub that outlives the window
  tailnet-panel daemon install      # start it at logon (no administrator)
""",
    )
    parser.add_argument("-p", "--port", type=int,
                        default=int(os.environ.get(ENV_PORT) or cfg["port"]),
                        help="TCP port to bind, 0 = pick a free one (default: %(default)s)")
    parser.add_argument("--host", default=os.environ.get(ENV_HOST) or cfg["host"],
                        help="interface to bind; 0.0.0.0 needs an access key (default: %(default)s)")
    parser.add_argument("--tailscale", metavar="PATH", default=None,
                        help="path to the tailscale executable")
    parser.add_argument("--readonly", action=argparse.BooleanOptionalAction,
                        default=bool(cfg["readonly"]),
                        help="reject every write request (default: %(default)s)")
    parser.add_argument("--demo", action="store_true",
                        help="serve synthetic data instead of the local daemon")
    parser.add_argument("--allow-lan", action="store_true", default=False,
                        help="required together with a non-loopback --host "
                             "(saved settings already count as consent)")
    parser.add_argument("--open", dest="open_browser", action="store_true",
                        default=bool(cfg["openBrowser"]),
                        help="open the dashboard on start (default: %(default)s)")
    parser.add_argument("--no-open", dest="open_browser", action="store_false",
                        help="do not open a browser window")
    parser.add_argument("--check", action="store_true",
                        help="print a diagnostic report and exit")
    parser.add_argument("--desktop", action="store_true",
                        help="open the dashboard in its own window (see tailnet-panel-desktop)")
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


def doctor(args: argparse.Namespace,
           settings: Optional[Dict[str, Any]] = None) -> int:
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
    cfg = settings if settings is not None else appconfig.load_settings()
    print("panel         %s" % appconfig.describe(cfg))
    print("settings file %s" % (cfg.get("_path") or appconfig.settings_path()))
    print("config file   %s" % config_path())
    print("web assets    %d" % len(static_assets()))
    print(line)
    return 0 if report.get("connected") or args.demo else 1


def start_server(args: argparse.Namespace,
                 settings: Dict[str, Any],
                 desktop: bool = False) -> "PanelService":
    """Build the backend, bind the socket and start serving.

    Split out so the desktop shell and the CLI share every startup detail: the
    returned service owns the socket, which is what makes "restart from the
    settings page" possible without the operator finding a terminal.

    ``desktop`` says a window will be attached to this process. It is what makes
    "turn browser access off" survivable: the window can still get in, so the
    gate can never shut out the only client that exists.
    """
    backend, cp = pick_backend(args)
    runtime = Runtime(backend, cp, host=args.host,
                      readonly=settings["readonly"], demo=args.demo,
                      settings=settings, access_key=settings["accessKey"],
                      desktop=desktop)
    return PanelService(runtime, args.host, args.port).start()


def main(argv: Optional[List[str]] = None) -> int:
    tokens = list(argv) if argv is not None else sys.argv[1:]

    # ``daemon`` owns its own parser: mixing subcommands into the flag-only parser
    # makes ``--port`` ambiguous between "the server I am starting" and "the
    # daemon I am inspecting".
    if tokens[:1] == ["daemon"]:
        from . import paneld
        return paneld.main(tokens[1:])

    saved = appconfig.load_settings()
    args = build_parser(saved).parse_args(argv)
    configure_logging(args.verbose)

    if args.check:
        return doctor(args, saved)

    if getattr(args, "desktop", False):
        from .desktop import main as desktop_main
        passthrough = [tok for tok in (argv if argv is not None else sys.argv[1:])
                       if tok != "--desktop"]
        return desktop_main(passthrough)

    # Saved settings count as consent to listen on the LAN, because that is what
    # the settings page asked for; a bare --host flag on the command line does
    # not, and still needs --allow-lan.
    if not is_loopback(args.host) and not (args.allow_lan or saved.get("allowLan")):
        print("refusing to bind %s: this panel can change network settings and may\n"
              "hold an API token. Add --allow-lan if you really mean to expose it."
              % args.host, file=sys.stderr)
        return 2

    # Flags override saved settings for this run; the one thing that has to
    # survive a restart is a freshly generated access key, so it is written back.
    settings = appconfig.sanitize({**saved, "host": args.host, "port": args.port,
                                  "readonly": args.readonly,
                                  "openBrowser": args.open_browser})
    key_before = settings["accessKey"]
    settings = appconfig.ensure_access_key(settings)
    if settings["accessKey"] and settings["accessKey"] != key_before:
        try:
            appconfig.save_settings(settings)
            print("generated an access key for LAN access — written to %s"
                  % appconfig.settings_path(), file=sys.stderr)
        except OSError as exc:
            print("could not persist the access key: %s" % exc, file=sys.stderr)

    try:
        service = start_server(args, settings)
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

    runtime = service.runtime
    port = runtime.running_port
    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = "http://%s:%d" % (display_host, port)

    # When paneld spawned us, the pid file is ours to own: the parent's optimistic
    # entry points at this process, and only this process knows it actually bound.
    from . import paneld as paneld_mod
    daemon_mode = bool(os.environ.get(paneld_mod.ENV_DAEMON))
    if daemon_mode:
        try:
            paneld_mod.write_state({
                "pid": os.getpid(), "port": port, "host": args.host,
                "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "version": __version__, "command": list(tokens),
            })
        except OSError as exc:
            print("could not write the pid file: %s" % exc, file=sys.stderr)

    # A forced snapshot here blocks the first painted frame: `tailscale status`
    # is the slowest thing in the process, and the page asks for it anyway. The
    # window build waits for nobody; the CLI banner still reports real numbers
    # because a terminal user is watching for them.
    if desktop:
        info = {"exe": getattr(runtime.backend, "exe", "")}
        counts = "见页面"
    else:
        info = runtime.backend.info()
        counts = ""
        try:
            snapshot = runtime.backend.snapshot(force=True)
            counts = "%d (%d online)" % (len(snapshot["peers"]),
                                         sum(1 for p in snapshot["peers"] if p["online"]))
        except Exception as exc:  # noqa: BLE001 - the panel still works read-wise
            counts = "unavailable — %s" % getattr(exc, "message", exc)

    listen = "%s:%d" % (args.host, port)
    lan = runtime.requires_key
    print("")
    print("  Tailnet Panel %s%s" % (__version__, "  [demo data]" if args.demo else ""))
    print("  " + "-" * 56)
    print("  dashboard   %s" % url)
    print("  listen      %s%s" % (listen, "  (LAN)" if lan else ""))
    if lan:
        print("  access key  %s" % runtime.access_key)
        print("              non-local clients need this; also stored in panel.json")
    print("  tailscale   %s" % info.get("exe"))
    print("  devices     %s" % counts)
    print("  config      %s" % config_path())
    print("  settings    %s" % appconfig.settings_path())
    if runtime.readonly:
        print("  mode        read-only")
    print("  " + "-" * 56)
    print("  Ctrl+C to stop")
    print("")

    if args.open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        service.wait()
    except KeyboardInterrupt:
        print("\nstopping…")
    finally:
        service.stop()
        if daemon_mode:
            paneld_mod.clear_state()
    return 0


def _free_port(host: str) -> int:  # pragma: no cover - helper for tests/docs
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
