"""``paneld`` — the hub without a window.

The panel has always been one process that both serves HTTP and owns the window.
That is fine for a dashboard you open when curious, and wrong for an MCP endpoint
an agent calls at 3am: closing the window would take the hub with it.

This module separates the two. ``paneld`` is the server, headless and long-lived;
the window becomes just another client that happens to live on the same machine.
Concretely it owns four things:

* **a detached child.** ``start`` spawns this same program with no window and a
  marker in the environment, records its pid, and waits until ``/api/health``
  answers before reporting success. "Started" that has not bound a socket yet is
  not started.
* **a pid file that can be trusted.** A pid alone is not identity — Windows
  reuses them. Liveness is checked, then the port is probed, and only a healthy
  answer counts as running.
* **autostart, per user.** Not a service: a Windows *service* runs as SYSTEM and
  would read a different ``%APPDATA%`` than the one holding the hub's credentials.
  A logon task, a launchd agent and a systemd *user* unit all run as you, need no
  administrator, and inherit the same config file the panel just wrote.
* **a log file.** A daemon with no window and no console needs somewhere to put
  its tracebacks. One file, rotated by size, path shown in the UI.

Everything here is stdlib and per-platform, because the alternative is a
dependency that only exists to write eight lines of XML.
"""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .config import config_dir

ENV_DAEMON = "TAILNET_PANEL_DAEMON"
LAUNCHD_LABEL = "com.tailnetpanel.paneld"
SYSTEMD_UNIT = "tailnet-panel.service"

START_TIMEOUT = 20.0
STOP_TIMEOUT = 10.0
LOG_ROTATE_BYTES = 2 * 1024 * 1024


# --------------------------------------------------------------- state on disk
def state_dir() -> Path:
    return config_dir() / "paneld"


def pid_path() -> Path:
    return state_dir() / "pid.json"


def log_path() -> Path:
    return state_dir() / "paneld.log"


def cmd_path() -> Path:
    """The wrapper autostart points at, so quoting never bites us."""
    return state_dir() / ("paneld.cmd" if os.name == "nt" else "paneld.sh")


def read_state() -> Dict[str, Any]:
    try:
        with pid_path().open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(state: Dict[str, Any]) -> None:
    target = pid_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, target)


def clear_state() -> None:
    try:
        pid_path().unlink()
    except OSError:
        pass


# ------------------------------------------------------------------- liveness
def pid_alive(pid: int) -> bool:
    """True when this pid exists *now*. Says nothing about what it is running."""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        SYNCHRONIZE = 0x00100000
        WAIT_TIMEOUT = 0x00000102
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if not handle:
            return False
        try:
            # A still-running process has not signalled; a dead one has.
            return kernel32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError as exc:
        return getattr(exc, "errno", None) == 1  # EPERM: alive, just not ours
    return True


def probe(host: str, port: int, timeout: float = 1.5) -> Dict[str, Any]:
    """Ask the port who it is. Empty dict means nobody answered."""
    import json as _json

    if port <= 0:
        return {}
    name = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    url = "http://%s:%d/api/health" % (name, port)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            payload = _json.load(response)
    except (OSError, ValueError, urllib.error.URLError):
        return {}
    return payload if isinstance(payload, dict) else {}


def status() -> Dict[str, Any]:
    """One dict that answers 'is the hub up, and what is it doing'."""
    state = read_state()
    pid = int(state.get("pid") or 0)
    port = int(state.get("port") or 0)
    host = str(state.get("host") or "127.0.0.1")
    alive = pid_alive(pid)
    health = probe(host, port) if alive else {}
    running = alive and bool(health)
    url = "http://%s:%d" % ("127.0.0.1" if host in ("0.0.0.0", "::") else host, port) \
        if port else ""
    started = state.get("started") or ""
    uptime = 0
    if running and started:
        try:
            began = datetime.fromisoformat(started)
            uptime = max(0, int((datetime.now(timezone.utc) - began).total_seconds()))
        except ValueError:
            uptime = 0
    stale = bool(pid and not running)
    if stale:
        # A read that writes. The alternative is a pid file that points at a
        # reused pid forever, and "stale" shown on every page load. Clearing here
        # makes the next status honest by construction.
        clear_state()
    return {
        "running": running,
        "pid": pid if running else 0,
        "port": port if running else 0,
        "host": host,
        "url": url if running else "",
        "started": started if running else "",
        "uptimeSeconds": uptime,
        "version": health.get("version") or "",
        "stale": stale,
        "logPath": str(log_path()),
        "autostart": autostart_state(),
        "platform": sys.platform,
        "managed": bool(os.environ.get(ENV_DAEMON)),
    }


# -------------------------------------------------------------------- children
def _launch_command() -> List[str]:
    """How to start a headless server with *this* installation.

    Frozen builds have no ``-m``; the source tree does. The frozen entry point is
    the *window* one, so it needs ``--no-window`` to stay in the background —
    without it the autostart task would pop a window at every logon. Getting this
    wrong is the difference between a daemon and a nuisance.
    """
    if getattr(sys, "frozen", False):
        return [sys.executable, "--no-window"]
    return [sys.executable, "-m", "tailnet_panel"]


def _source_root() -> Optional[Path]:
    """Where ``python -m tailnet_panel`` can find the package, or None if frozen.

    A *source* checkout is not on ``sys.path`` for a child process started in some
    other directory — ``Subprocess: No module named tailnet_panel`` is exactly the
    kind of failure that makes a daemon look broken. An installed or frozen build
    does not need any of this.
    """
    if getattr(sys, "frozen", False):
        return None
    root = Path(__file__).resolve().parent.parent
    return root if (root / "tailnet_panel" / "__init__.py").is_file() else None


def _child_env() -> Dict[str, str]:
    env = dict(os.environ)
    env[ENV_DAEMON] = "1"
    # Keep the child out of any console that happens to own the parent.
    env.pop("PYTHONSTARTUP", None)
    # A frozen parent hands its extraction directory down through these. The child
    # then reuses _MEIPASS instead of unpacking its own copy — and when the parent
    # exits, the bootloader deletes that directory underneath a running server:
    # every module is already in memory, but every file on disk is gone, so the
    # panel serves 404 for its own front end. Let the child extract its own.
    for key in [name for name in env if name.startswith("_PYI") or name == "_MEIPASS2"]:
        env.pop(key, None)
    root = _source_root()
    if root:
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(root) + (os.pathsep + existing if existing else "")
    return env


def start(host: str = "", port: int = 0, *, wait: bool = True) -> Dict[str, Any]:
    """Spawn a detached server. Returns the same shape as :func:`status`.

    With no arguments it follows the panel's own saved settings — that is the
    address the user configured in the UI, and silently falling back to 8724
    produced a second, empty-looking hub on a port nobody was looking at.
    """
    current = status()
    if current["running"]:
        return {**current, "changed": False, "message": "守护进程已经在运行"}

    saved_host, saved_port = _default_endpoint()
    if port <= 0:
        port = int(read_state().get("port") or 0) or saved_port
    if port <= 0:
        from .cli import DEFAULT_PORT
        port = DEFAULT_PORT
    if not host:
        host = saved_host or "127.0.0.1"

    target = log_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    _rotate_log(target)

    command = _launch_command() + ["--host", host, "--port", str(port), "--no-open"]
    root = _source_root()
    kwargs: Dict[str, Any] = {
        "cwd": str(root or Path.home()),
        "env": _child_env(),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    with target.open("ab") as log:
        kwargs["stdout"] = log
        kwargs["stderr"] = log
        if os.name == "nt":
            DETACHED_PROCESS = 0x00000008
            CREATE_NEW_PROCESS_GROUP = 0x00000200
            kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        child = subprocess.Popen(command, **kwargs)

    write_state({
        "pid": child.pid,
        "port": port,
        "host": host,
        "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": __version__,
        "command": command,
    })

    if not wait:
        return {**status(), "changed": True, "message": "已启动"}

    deadline = time.time() + START_TIMEOUT
    while time.time() < deadline:
        if probe(host, port):
            return {**status(), "changed": True, "message": "守护进程已启动"}
        if child.poll() is not None:
            clear_state()
            return {**status(), "changed": True,
                    "message": "启动失败，退出码 %s，日志：%s" % (child.returncode, target)}
        time.sleep(0.25)
    return {**status(), "changed": True,
            "message": "启动超时（%d 秒），请查看日志：%s" % (int(START_TIMEOUT), target)}


def stop(*, wait: bool = True) -> Dict[str, Any]:
    state = read_state()
    pid = int(state.get("pid") or 0)
    if not pid or not pid_alive(pid):
        clear_state()
        return {**status(), "changed": False, "message": "守护进程没有在运行"}

    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        if os.name == "nt":
            _run(["taskkill", "/F", "/PID", str(pid)])
    if wait:
        deadline = time.time() + STOP_TIMEOUT
        while time.time() < deadline and pid_alive(pid):
            time.sleep(0.2)
        if pid_alive(pid) and os.name == "nt":
            _run(["taskkill", "/F", "/PID", str(pid)])
    clear_state()
    return {**status(), "changed": True, "message": "守护进程已停止"}


def restart(host: str = "127.0.0.1", port: int = 0) -> Dict[str, Any]:
    stop()
    return start(host, port)


def _rotate_log(target: Path) -> None:
    try:
        if target.exists() and target.stat().st_size > LOG_ROTATE_BYTES:
            backup = target.with_suffix(".log.1")
            try:
                backup.unlink()
            except OSError:
                pass
            target.replace(backup)
    except OSError:
        pass


def tail_log(lines: int = 120) -> str:
    target = log_path()
    try:
        with target.open("r", encoding="utf-8", errors="replace") as fh:
            chunk = fh.readlines()[-lines:]
    except OSError:
        return ""
    return "".join(chunk)


def view(runtime: Any = None) -> Dict[str, Any]:
    """Status plus the two facts a page needs to explain itself.

    ``outlivesWindow`` is the one that matters: the panel can be the daemon, or it
    can be a window with a server trapped inside it. Users cannot tell those apart
    from the UI, and the difference is exactly "close the window and my agents
    break".
    """
    data = status()
    data["selfPid"] = os.getpid()
    data["selfManaged"] = bool(os.environ.get(ENV_DAEMON))
    data["outlivesWindow"] = bool(data["selfManaged"])
    if runtime is not None:
        data["servingPort"] = getattr(runtime, "running_port", 0) or 0
        data["servingHost"] = getattr(runtime, "host", "") or ""
    # ``running`` means "a daemon is up". ``selfServing`` means "this request was
    # answered by a live server in this process" — which is true for a window too,
    # and is what the page needs to say 「随窗口」 instead of 「未运行」.
    data["selfServing"] = bool(data.get("servingPort"))
    return data


# ------------------------------------------------------------------- autostart
def _startup_dir() -> Path:
    """Per-user Startup folder — the Windows equivalent of a launchd agent.

    A logon *task* would be the textbook answer, but it means shelling out to
    ``schtasks``: another process, another policy that can say no, and a command
    line full of quotes. Dropping a ``.cmd`` in the Startup folder is the same
    per-user, no-administrator behaviour using nothing but a file write.
    """
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _startup_entry() -> Path:
    return _startup_dir() / "TailnetPanel.cmd"


def _run(command: List[str]) -> Tuple[int, str]:
    """Run a helper, tolerating both a missing binary and a policy that blocks it."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return result.returncode, (result.stdout or result.stderr or "").strip()


def _wrapper_script(host: str, port: int) -> str:
    """A one-line launcher per platform.

    Autostart entries quote poorly: a path with spaces inside XML inside a
    registry value is where these features usually die. Writing the command to a
    file and pointing the scheduler at *that* sidesteps every level of quoting.
    """
    command = _launch_command() + ["--host", host, "--port", str(port), "--no-open"]
    root = _source_root()
    if os.name == "nt":
        quoted = " ".join('"%s"' % part if " " in part else part for part in command)
        where = 'cd /d "%s"\r\n' % root if root else ""
        path = 'set "PYTHONPATH=%s"\r\n' % root if root else ""
        return "@echo off\r\n%s%s%s\r\n" % (where, path, quoted)
    quoted = shlex.join(command)
    quoted_root = shlex.quote(str(root)) if root else ""
    path = "export PYTHONPATH=%s\n" % quoted_root if root else ""
    where = "cd %s\n" % quoted_root if root else ""
    return "#!/bin/sh\nexport %s=1\n%s%s%s\n" % (ENV_DAEMON, path, where, quoted)


def autostart_state() -> Dict[str, Any]:
    """Is the machine going to start the hub for us at logon?"""
    if os.name == "nt":
        entry = _startup_entry()
        return {"enabled": entry.is_file(), "kind": "startup-folder",
                "id": entry.name, "path": str(entry)}
    if sys.platform == "darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / (LAUNCHD_LABEL + ".plist")
        return {"enabled": plist.is_file(), "kind": "launchd-agent",
                "id": LAUNCHD_LABEL, "path": str(plist)}
    unit = Path.home() / ".config" / "systemd" / "user" / SYSTEMD_UNIT
    return {"enabled": unit.is_file(), "kind": "systemd-user", "id": SYSTEMD_UNIT,
            "path": str(unit)}


def _default_endpoint() -> Tuple[str, int]:
    from . import appconfig

    settings = appconfig.load_settings()
    return str(settings.get("host") or "127.0.0.1"), int(settings.get("port") or 0)


def install_autostart(host: Optional[str] = None, port: Optional[int] = None) -> Dict[str, Any]:
    """Register a per-user autostart entry. Never needs an administrator."""
    if not host or not port:
        saved_host, saved_port = _default_endpoint()
        host = host or saved_host
        port = port or saved_port
    if port <= 0:
        from .cli import DEFAULT_PORT
        port = DEFAULT_PORT

    state_dir().mkdir(parents=True, exist_ok=True)
    script = cmd_path()
    script.write_text(_wrapper_script(host, port), encoding="utf-8")
    if os.name != "nt":
        script.chmod(0o755)

    if os.name == "nt":
        entry = _startup_entry()
        try:
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_text(_wrapper_script(host, port), encoding="utf-8")
            ok, detail = True, "已写入启动目录"
        except OSError as exc:
            ok, detail = False, str(exc)
    elif sys.platform == "darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / (LAUNCHD_LABEL + ".plist")
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_text(_launchd_plist(script), encoding="utf-8")
        _run(["launchctl", "unload", str(plist)])
        code, detail = _run(["launchctl", "load", "-w", str(plist)])
        ok = code == 0
    else:
        unit = Path.home() / ".config" / "systemd" / "user" / SYSTEMD_UNIT
        unit.parent.mkdir(parents=True, exist_ok=True)
        unit.write_text(_systemd_unit(script), encoding="utf-8")
        _run(["systemctl", "--user", "daemon-reload"])
        code, detail = _run(["systemctl", "--user", "enable", "--now", SYSTEMD_UNIT])
        ok = code == 0

    return {"ok": ok, "kind": autostart_state()["kind"], "script": str(script),
            "entry": autostart_state().get("path", ""),
            "detail": detail, "autostart": autostart_state()}


def uninstall_autostart() -> Dict[str, Any]:
    detail = ""
    if os.name == "nt":
        entry = _startup_entry()
        try:
            entry.unlink()
            detail = "已移出启动目录"
        except FileNotFoundError:
            detail = "启动目录里没有这个条目"
        except OSError as exc:
            detail = str(exc)
    elif sys.platform == "darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / (LAUNCHD_LABEL + ".plist")
        _run(["launchctl", "unload", "-w", str(plist)])
        try:
            plist.unlink()
            detail = "removed " + str(plist)
        except OSError as exc:
            detail = str(exc)
    else:
        unit = Path.home() / ".config" / "systemd" / "user" / SYSTEMD_UNIT
        _run(["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT])
        try:
            unit.unlink()
            detail = "removed " + str(unit)
        except OSError as exc:
            detail = str(exc)
        _run(["systemctl", "--user", "daemon-reload"])
    try:
        cmd_path().unlink()
    except OSError:
        pass
    return {"ok": True, "detail": detail, "autostart": autostart_state()}


def _launchd_plist(script: Path) -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" \
"http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>%s</string>
  <key>ProgramArguments</key>
  <array><string>%s</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>%s</string>
  <key>StandardErrorPath</key><string>%s</string>
</dict>
</plist>
""" % (LAUNCHD_LABEL, script, log_path(), log_path())


def _systemd_unit(script: Path) -> str:
    return """[Unit]
Description=Tailnet Panel hub (MCP endpoint and dashboard)
After=network-online.target

[Service]
Type=simple
ExecStart=%s
Restart=always
RestartSec=3
StandardOutput=append:%s
StandardError=append:%s

[Install]
WantedBy=default.target
""" % (script, log_path(), log_path())


# ------------------------------------------------------------------------ CLI
def main(argv: Optional[List[str]] = None) -> int:
    """``tailnet-panel daemon <action>``."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="tailnet-panel daemon",
        description="Run the hub headless, and start it at logon.",
        epilog="""examples:
  tailnet-panel daemon start            # background, survives this terminal
  tailnet-panel daemon status --json
  tailnet-panel daemon install          # start at logon, no administrator
  tailnet-panel daemon logs -n 60
""",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", nargs="?", default="status",
                        choices=["start", "stop", "restart", "status",
                                 "install", "uninstall", "logs"])
    parser.add_argument("-p", "--port", type=int, default=0)
    parser.add_argument("--host", default="")
    parser.add_argument("-n", "--lines", type=int, default=120)
    parser.add_argument("--json", action="store_true", help="machine readable output")
    args = parser.parse_args(argv)

    if args.action == "start":
        result = start(args.host or "", args.port)
    elif args.action == "stop":
        result = stop()
    elif args.action == "restart":
        result = restart(args.host or "", args.port)
    elif args.action == "install":
        result = install_autostart(args.host or None, args.port or None)
    elif args.action == "uninstall":
        result = uninstall_autostart()
    elif args.action == "logs":
        text = tail_log(args.lines)
        print(text or "（日志为空）%s" % log_path())
        return 0
    else:
        result = status()

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_describe(result, args.action))
    return 0 if result.get("ok", True) else 1


def _describe(result: Dict[str, Any], action: str) -> str:
    if action in ("install", "uninstall"):
        head = "开机自启已安装" if result.get("ok") and action == "install" \
            else ("开机自启已移除" if action == "uninstall" else "操作失败")
        bits = [head]
        if result.get("script"):
            bits.append("启动脚本  %s" % result["script"])
        if result.get("detail"):
            bits.append("系统返回  %s" % result["detail"])
        if not result.get("ok"):
            bits.append("提示      在 Windows 上任务计划可能需要交互式登录会话")
        return "\n".join(bits)

    if result.get("message") and action != "status":
        head = result["message"]
    else:
        head = "运行中" if result.get("running") else "未运行"
    bits = [head]
    if result.get("running"):
        bits.append("地址    %s" % result.get("url"))
        bits.append("pid     %s   版本 %s" % (result.get("pid"), result.get("version")))
        bits.append("已运行  %s" % _duration(int(result.get("uptimeSeconds") or 0)))
    if result.get("stale"):
        bits.append("提示    pid 文件指向的进程已不存在，状态已重置")
    auto = result.get("autostart") or {}
    bits.append("开机自启  %s（%s）" % ("已开启" if auto.get("enabled") else "未开启",
                                        auto.get("kind") or "?"))
    bits.append("日志    %s" % result.get("logPath"))
    return "\n".join(bits)


def _duration(seconds: int) -> str:
    if seconds < 60:
        return "%d 秒" % seconds
    if seconds < 3600:
        return "%d 分钟" % (seconds // 60)
    if seconds < 86400:
        return "%d 小时 %d 分" % (seconds // 3600, (seconds % 3600) // 60)
    return "%d 天 %d 小时" % (seconds // 86400, (seconds % 86400) // 3600)
