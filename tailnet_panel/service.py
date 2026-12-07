"""Owns the listening socket, so the panel can restart itself in place.

``ThreadingHTTPServer`` binds once, inside its constructor. That is fine until
you change the bind address or the port from the settings page — then the change
is saved but nothing is listening on it until you find the terminal and press
Ctrl+C. This module fills that gap: one supervisor thread serves whatever server
is current, and a restart swaps that server without touching the process.

Why not re-exec the interpreter? Because in desktop mode the process is also the
window's parent: ``os.execv`` there would either orphan the window or open a
second one. Swapping the socket works identically for the CLI, the desktop build
and the frozen exe, and keeps the browser's other requests alive.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, Optional, Tuple

from . import __version__
from .errors import PanelError
from .server import PanelServer, Runtime, create_server, local_lan_ip, panel_url

LOG = logging.getLogger("tailnet_panel")


class PanelService:
    """Runs a :class:`Runtime` behind a swappable listening socket."""

    def __init__(self, runtime: Runtime, host: str, port: int) -> None:
        self.runtime = runtime
        self._cv = threading.Condition()
        self._server: Optional[PanelServer] = None
        self._serving: Optional[PanelServer] = None
        self._stopped = False
        self._thread: Optional[threading.Thread] = None
        self._restart_lock = threading.Lock()
        self._timers: list = []
        self._host = host
        self._port = port
        self.restarts = 0
        self.last_error = ""

    # ------------------------------------------------------------- lifecycle
    def start(self) -> "PanelService":
        """Bind the socket and start serving. Raises ``OSError`` on a bad bind."""
        server = self._bind(self._host, self._port)
        with self._cv:
            self._server = server
            self._thread = threading.Thread(target=self._serve, name="panel-serve",
                                            daemon=True)
            self._thread.start()
        return self

    def _bind(self, host: str, port: int) -> PanelServer:
        server = create_server(self.runtime, host, port)
        # Handlers reach the restart hook through the runtime they already have.
        self.runtime.restart = self.request_restart
        return server

    def _serve(self) -> None:
        while True:
            with self._cv:
                while self._server is None and not self._stopped:
                    self._cv.wait()
                if self._stopped:
                    return
                server = self._server
                self._serving = server
            try:
                server.serve_forever(poll_interval=0.2)
            except Exception:  # noqa: BLE001 - the supervisor must survive
                LOG.exception("serve_forever stopped unexpectedly")
            with self._cv:
                if self._serving is server:
                    self._serving = None
                if self._server is server:  # nobody swapped it out
                    self._server = None
                self._cv.notify_all()

    @property
    def running(self) -> Tuple[str, int]:
        return self.runtime.running_host, self.runtime.running_port

    @property
    def server(self) -> Optional[PanelServer]:
        with self._cv:
            return self._server

    def url(self) -> str:
        return panel_url(self.runtime.running_host, self.runtime.running_port)

    def shell_url(self) -> str:
        """The address the desktop window opens (carries its session token)."""
        return self.runtime.shell_url()

    def wait(self) -> None:
        """Block the calling thread until :meth:`stop` (or Ctrl+C)."""
        while True:
            with self._cv:
                if self._stopped:
                    return
            if self._thread is None:
                return
            self._thread.join(timeout=0.5)

    def stop(self) -> None:
        with self._cv:
            self._stopped = True
            server = self._server
            self._server = None
            timers, self._timers = self._timers, []
            self._cv.notify_all()
        for timer in timers:  # a restart queued but not started yet
            timer.cancel()
        if server is not None:
            _close(server, self._serving)

    # --------------------------------------------------------------- restart
    def target(self) -> Dict[str, Any]:
        """Where the next bind would go, given the saved settings.

        ``port = 0`` means "pick something free at startup" — but a restart
        should not move the panel to a new random port and break every bookmark,
        so an automatic port is taken to mean "keep the one we have".
        """
        settings = self.runtime.settings
        host = str(settings.get("host") or "127.0.0.1")
        saved_port = int(settings.get("port") or 0)
        port = saved_port or self.runtime.running_port
        return {
            "host": host,
            "port": port,
            "savedPort": saved_port,
            "keptPort": saved_port == 0,
            "portChanged": port != self.runtime.running_port,
            "hostChanged": host != self.runtime.running_host,
            "loopback": _is_loopback(host),
        }

    def describe_target(self) -> Dict[str, Any]:
        """``target()`` plus the URLs a browser would need to follow it."""
        target = self.target()
        host, port = target["host"], target["port"]
        lan_url = ""
        if not target["loopback"]:
            address = local_lan_ip()
            if address:
                lan_url = "http://%s:%d" % (address, port)
        target.update({"url": panel_url(host, port), "lanUrl": lan_url,
                       "version": __version__})
        return target

    def request_restart(self, delay: float = 0.35) -> Dict[str, Any]:
        """Answer now, rebind shortly after — the caller is a live request.

        The response has to reach the browser before the socket it came from
        goes away, and the front end wants the target URL in hand so it can
        follow the panel to a new port.
        """
        target = self.describe_target()
        timer = threading.Timer(delay, self._restart_quietly)
        timer.daemon = True
        with self._cv:
            self._timers.append(timer)
        timer.start()
        LOG.info("panel restart requested — %s:%s", target["host"], target["port"])
        target.update({"ok": True, "restarting": True, "delayMs": int(delay * 1000)})
        return target

    def _restart_quietly(self) -> None:
        """A queued restart must never blow up a bare timer thread."""
        try:
            self.restart()
        except PanelError as exc:
            self.last_error = exc.message
            LOG.warning("scheduled restart did not happen: %s", exc.message)

    def restart(self) -> Dict[str, Any]:
        """Close the current socket and bind the target one.

        If the new address cannot be bound the old one is restored, because a
        failed restart must not leave the operator with no panel at all.
        """
        with self._restart_lock:
            with self._cv:
                if self._stopped:
                    raise PanelError("面板已停止，无法重启", code="restart_stopped", status=409)
                old = self._server
                if old is None:
                    raise PanelError("面板正在重启，请稍候", code="restarting", status=409)
                self._server = None
                self._cv.notify_all()
                old_host, old_port = old.server_address[0], old.server_address[1]

            _close(old, self._serving)

            wanted = self.target()
            failure = ""
            try:
                server = self._bind(wanted["host"], wanted["port"])
            except OSError as exc:
                failure = str(exc) or exc.__class__.__name__
                LOG.warning("restart could not bind %s:%s (%s); keeping %s:%s",
                            wanted["host"], wanted["port"], failure, old_host, old_port)
                try:
                    server = self._bind(old_host, old_port)
                except OSError as again:  # pragma: no cover - extremely unlikely
                    self.last_error = "%s / %s" % (failure, again)
                    LOG.error("restart could not restore %s:%s either (%s)",
                              old_host, old_port, again)
                    raise PanelError(
                        "重启失败：%s:%s 和原地址 %s:%s 都无法绑定"
                        % (wanted["host"], wanted["port"], old_host, old_port),
                        code="restart_failed", status=500)

            with self._cv:
                self._server = server
                self._cv.notify_all()

            host, port = self.runtime.running_host, self.runtime.running_port
            if failure:
                self.last_error = failure
                raise PanelError(
                    "新地址绑不上（%s），已退回 %s:%d" % (failure, host, port),
                    code="restart_failed", status=500)

            self.restarts += 1
            self.last_error = ""
            LOG.info("panel restarted on %s:%d (#%d)", host, port, self.restarts)
            result = self.describe_target()
            result.update({"ok": True, "restarts": self.restarts})
            return result


def _close(server: PanelServer, serving: Optional[PanelServer]) -> None:
    """Shut one server down without deadlocking the supervisor thread."""
    try:
        if serving is server:
            server.shutdown()  # blocks until serve_forever returns
    except Exception:  # noqa: BLE001 - already gone
        pass
    try:
        server.server_close()
    except Exception:  # noqa: BLE001
        pass


def _is_loopback(host: str) -> bool:
    import ipaddress

    if host in ("localhost", "::1", "[::1]"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
