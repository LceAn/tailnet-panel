package main

import (
	"encoding/json"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"syscall"
	"time"
	"unsafe"
)

// 常驻运行 / 开机自启.
//
// The Go engine has no supervisor: the window *is* the server, so "does it
// outlive the window" is answered by how this process was started. Autostart is
// a .cmd in the Startup folder, which is the same mechanism the Python build
// uses and needs no service account.

type daemonState struct {
	PID     int    `json:"pid"`
	Port    int    `json:"port"`
	Host    string `json:"host"`
	Started string `json:"started"`
	Version string `json:"version"`
}

func daemonStatePath() string { return appDataPath("paneld-go/pid.json") }

func readDaemonState() daemonState {
	state := daemonState{}
	raw, err := os.ReadFile(daemonStatePath())
	if err == nil {
		json.Unmarshal(raw, &state)
	}
	return state
}

// pidAlive asks the kernel. A pid file that survives a crash is the normal case,
// so "the file exists" says nothing.
func pidAlive(pid int) bool {
	if pid <= 0 {
		return false
	}
	const processQueryLimitedInformation = 0x1000
	kernel32 := syscall.NewLazyDLL("kernel32.dll")
	openProcess := kernel32.NewProc("OpenProcess")
	getExitCode := kernel32.NewProc("GetExitCodeProcess")
	handle, _, _ := openProcess.Call(processQueryLimitedInformation, 0, uintptr(pid))
	if handle == 0 {
		return false
	}
	defer kernel32.NewProc("CloseHandle").Call(handle)
	var code uint32
	getExitCode.Call(handle, uintptr(unsafe.Pointer(&code)))
	return code == 259 // STILL_ACTIVE
}

func autostartPath() string {
	base := os.Getenv("APPDATA")
	return filepath.Join(base, "Microsoft", "Windows", "Start Menu", "Programs", "Startup",
		"tailnet-panel-go.cmd")
}

func autostartInstalled() bool {
	_, err := os.Stat(autostartPath())
	return err == nil
}

func daemonView(selfPID int, host string, port int, noWindow bool) map[string]any {
	state := readDaemonState()
	running := state.PID != 0 && state.PID != selfPID && pidAlive(state.PID)
	view := map[string]any{
		"running": running,
		"pid":     0,
		"port":    0,
		"host":    "",
		"started": "",
		"version": "",
		"autostart": map[string]any{"installed": autostartInstalled(), "kind": "startup-folder",
			"path": autostartPath()},
		"selfPid":        selfPID,
		"selfManaged":    noWindow,
		"outlivesWindow": noWindow,
		"servingPort":    port,
		"servingHost":    host,
		"selfServing":    true,
		"engine":         "go",
	}
	if running {
		view["pid"] = state.PID
		view["port"] = state.Port
		view["host"] = state.Host
		view["started"] = state.Started
		view["version"] = state.Version
	}
	return view
}

// writeDaemonState is only called by a headless instance, so a window does not
// claim to be a daemon it is not.
func writeDaemonState(host string, port int) {
	dir := filepath.Dir(daemonStatePath())
	os.MkdirAll(dir, 0o755)
	body, _ := json.MarshalIndent(daemonState{
		PID: os.Getpid(), Port: port, Host: host,
		Started: time.Now().Format(time.RFC3339), Version: version,
	}, "", "  ")
	os.WriteFile(daemonStatePath(), append(body, '\n'), 0o644)
}

func installAutostart() (map[string]any, error) {
	exe, err := os.Executable()
	if err != nil {
		return nil, err
	}
	script := "@echo off\r\nrem 由 Tailnet Panel 写入：开机后在后台提供面板与 MCP。\r\n" +
		"start \"\" \"" + exe + "\" --no-window\r\n"
	if err := os.MkdirAll(filepath.Dir(autostartPath()), 0o755); err != nil {
		return nil, err
	}
	if err := os.WriteFile(autostartPath(), []byte(script), 0o644); err != nil {
		return nil, err
	}
	return map[string]any{"ok": true, "kind": "startup-folder", "path": autostartPath()}, nil
}

func removeAutostart() (map[string]any, error) {
	err := os.Remove(autostartPath())
	if err != nil && !os.IsNotExist(err) {
		return nil, err
	}
	return map[string]any{"ok": true, "path": autostartPath()}, nil
}

// focusWindow is also used by the daemon page: "open the window that is there"
// is the same operation as a second launch.
func openPanelWindow(port int) {
	exe, err := os.Executable()
	if err != nil {
		return
	}
	exec.Command(exe, strconv.Itoa(port)).Start()
}

// daemonWrite only flips the Startup-folder entry: starting and stopping is a
// command-line act, because a process cannot reliably replace itself here.
func (a *app) daemonWrite(w http.ResponseWriter, r *http.Request) {
	if r.Header.Get("X-Panel") != "1" {
		writeJSON(w, 403, map[string]any{"error": "缺少 X-Panel 请求头", "code": "missing_header"})
		return
	}
	body, err := readJSONBody(r)
	if err != nil {
		writeJSON(w, 400, map[string]any{"error": "请求体不是 JSON", "code": "bad_request"})
		return
	}
	action := text(body["action"])
	var result map[string]any
	switch action {
	case "install":
		result, err = installAutostart()
	case "uninstall":
		result, err = removeAutostart()
	default:
		writeJSON(w, 400, map[string]any{
			"error": "只支持 install / uninstall；启动与停止走命令行", "code": "bad_request"})
		return
	}
	if err != nil {
		a.audit.record("daemon.autostart", action, "error", err.Error(), nil)
		writeJSON(w, 500, map[string]any{"error": err.Error(), "code": "io_error"})
		return
	}
	a.audit.record("daemon.autostart", action, "ok", "", nil)
	writeJSON(w, 200, map[string]any{"ok": true, "result": result,
		"daemon": daemonView(os.Getpid(), a.host, a.port, a.noWindow)})
}
