// Command panel is the Go engine of the desktop app.
//
// Slice 1 (this file): the read-only main chain — process model, window, the
// real SPA, and the data behind 概览 / 设备 / 网络. Everything that changes
// something answers with a clear "not in this engine yet" instead of a
// half-working stub.
package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"time"

	webui "github.com/LceAn/tailnet-panel"
)

const (
	// A windowed process that spawns a console program without this flag hands it
	// a console of its own; tailscale answers exit 5 with an empty stdout there.
	createNoWindow = 0x08000000

	version     = "0.2.0-readonly"
	defaultPort = 8899
)

type app struct {
	started   time.Time
	port      int
	host      string
	token     string
	tailscale string
	readyMs   int64
	tsVersion string

	snapshot cached
	netcheck cached
	audit    *auditLog
	hub      *hubStore
	tokens   *tokenStore
	settings *settingsStore
	noWindow bool
}

// cached keeps one JSON body for a short while. The CLI is the slowest thing in
// the process, and three views ask for the same document.
type cached struct {
	at   time.Time
	code int
	body []byte
}

func (c *cached) fresh(ttl time.Duration) bool {
	return c.body != nil && time.Since(c.at) < ttl
}

func findTailscale() string {
	if explicit := os.Getenv("TAILSCALE_EXE"); explicit != "" {
		return explicit
	}
	candidates := []string{}
	for _, root := range []string{os.Getenv("ProgramFiles"), os.Getenv("ProgramFiles(x86)"), os.Getenv("LOCALAPPDATA")} {
		if root != "" {
			candidates = append(candidates, filepath.Join(root, "Tailscale", "tailscale.exe"))
		}
	}
	for _, candidate := range candidates {
		if info, err := os.Stat(candidate); err == nil && !info.IsDir() {
			return candidate
		}
	}
	if path, err := exec.LookPath("tailscale"); err == nil {
		return path
	}
	return ""
}

func (a *app) cli(args ...string) ([]byte, error) {
	if a.tailscale == "" {
		return nil, fmt.Errorf("找不到 tailscale 可执行文件")
	}
	started := time.Now()
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, a.tailscale, args...)
	cmd.Stdin = nil
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: createNoWindow}
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	a.logf("cli %v %dms err=%v bytes=%d stderr=%q", args, time.Since(started).Milliseconds(),
		err, len(out), strings.TrimSpace(stderr.String()))
	return out, err
}

// cliRetry exists because tailscaled occasionally refuses a command for a
// second or two while its backend reconfigures — it exits 5 with nothing on
// either stream, which is not the same thing as "Tailscale is down".
func (a *app) cliRetry(args ...string) ([]byte, error) {
	var out []byte
	var err error
	for _, wait := range []time.Duration{0, 250 * time.Millisecond, 700 * time.Millisecond} {
		if wait > 0 {
			time.Sleep(wait)
		}
		if out, err = a.cli(args...); err == nil {
			return out, nil
		}
	}
	return out, err
}

func (a *app) logf(format string, args ...any) {
	dir := filepath.Join(os.Getenv("APPDATA"), "TailnetPanel")
	os.MkdirAll(dir, 0o755)
	file, err := os.OpenFile(filepath.Join(dir, "go.log"), os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644)
	if err != nil {
		return
	}
	defer file.Close()
	fmt.Fprintf(file, "%s %s\n", time.Now().Format("15:04:05.000"), fmt.Sprintf(format, args...))
}

func (a *app) routes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/", a.api)
	mux.HandleFunc("/mcp", a.mcpEndpoint)
	mux.HandleFunc("/mcp/", a.mcpEndpoint)
	mux.Handle("/", http.FileServer(http.FS(webui.FS())))
	return mux
}

func (a *app) api(w http.ResponseWriter, r *http.Request) {
	switch r.URL.Path {
	case "/api/local/prefs":
		if r.Method == http.MethodPost {
			a.writePrefs(w, r)
			return
		}
		value, err := a.prefs()
		if err != nil {
			writeJSON(w, 502, map[string]any{"error": "读取本机偏好失败", "code": "prefs_failed",
				"hint": err.Error()})
			return
		}
		writeJSON(w, 200, value)
	case "/api/local/whois":
		ip := r.URL.Query().Get("ip")
		if ip == "" {
			writeJSON(w, 400, map[string]any{"error": "缺少 ip 参数", "code": "bad_request"})
			return
		}
		value, err := a.whois(ip)
		if err != nil {
			writeJSON(w, 502, map[string]any{"error": "whois 失败", "code": "whois_failed"})
			return
		}
		writeJSON(w, 200, value)
	case "/api/log":
		if r.Method == http.MethodDelete {
			a.audit.clear()
			writeJSON(w, 200, map[string]any{"ok": true})
			return
		}
		limit := 200
		if raw := r.URL.Query().Get("limit"); raw != "" {
			fmt.Sscanf(raw, "%d", &limit)
		}
		entries := a.audit.read(limit)
		writeJSON(w, 200, map[string]any{"entries": entries, "total": len(entries)})
	case "/api/account":
		if r.Method == http.MethodPost {
			body, err := readJSONBody(r)
			if err != nil {
				writeJSON(w, 400, map[string]any{"error": "请求体不是 JSON", "code": "bad_request"})
				return
			}
			result, err := a.installToken(text(body["token"]), text(body["tailnet"]))
			if err != nil {
				writeCPError(w, err)
				return
			}
			a.audit.record("account.token", "API 令牌", "ok", "", nil)
			writeJSON(w, 200, result)
			return
		}
		writeJSON(w, 200, a.cpAccount())
	case "/api/app/settings":
		if r.Method == http.MethodPost {
			a.settingsWrite(w, r)
			return
		}
		writeJSON(w, 200, a.publicSettings(isLoopback(r.RemoteAddr)))
	case "/api/daemon":
		if r.Method == http.MethodPost {
			a.daemonWrite(w, r)
			return
		}
		writeJSON(w, 200, daemonView(os.Getpid(), a.host, a.port, a.noWindow))
	case "/api/hub":
		writeJSON(w, 200, a.hubView())
	case "/api/hub/serve":
		a.hubServe(w, r)
	case "/api/mcp":
		writeJSON(w, 200, a.mcpView())
	case "/api/mcp/token":
		a.mcpToken(w, r)
	case "/api/hub/binding", "/api/hub/profile", "/api/hub/test":
		a.hubAPI(w, r)
	case "/api/app/about":
		writeJSON(w, 200, map[string]any{
			"version": version, "python": "go " + goVersion(), "platform": "windows",
			"engine": "go", "assets": 26,
			"tailscale":  map[string]any{"exe": a.tailscale, "version": a.tsVersion},
			"configPath": appDataPath("panel.json"),
		})
	case "/api/health":
		a.health(w)
	case "/api/status":
		a.status(w)
	case "/api/netcheck":
		a.netcheckView(w)
	case "/api/app/caps":
		writeJSON(w, 200, map[string]any{
			"desktop": true, "panelSettings": true, "readonly": false, "version": version,
		})
	case "/api/app/shell-token":
		if !isLoopback(r.RemoteAddr) {
			writeJSON(w, 403, map[string]any{"error": "只在本机可用", "code": "forbidden"})
			return
		}
		writeJSON(w, 200, map[string]any{"token": a.token})
	case "/api/cp/devices", "/api/cp/device", "/api/cp/acl", "/api/cp/acl/validate",
		"/api/cp/acl/preview", "/api/cp/keys", "/api/cp/dns", "/api/cp/users",
		"/api/cp/settings", "/api/cp/webhooks":
		a.cpAPI(w, r)
	case "/api/app/update":
		writeJSON(w, 200, map[string]any{
			"ok": false, "disabled": true, "current": version,
			"error": "Go 引擎暂不检查更新", "url": "https://github.com/LceAn/tailnet-panel/releases",
			"assets": []any{}, "newer": false, "checkedAt": "", "cached": false,
		})
	default:
		writeJSON(w, 501, map[string]any{
			"error": "Go 引擎还没实现这个接口",
			"code":  "not_implemented",
			"hint":  "概览 / 设备 / 网络 可读；改东西请用桌面版 Tailnet Panel.exe。",
		})
	}
}

func (a *app) health(w http.ResponseWriter) {
	writeJSON(w, 200, map[string]any{
		"version":   version,
		"demo":      false,
		"readonly":  false,
		"config":    map[string]any{"path": "", "configured": false},
		"web":       map[string]any{"dir": "embedded", "assets": 26},
		"tailscale": map[string]any{"exe": a.tailscale, "version": a.tsVersion},
		"panel": map[string]any{
			"host": a.host, "port": a.port, "allowLan": false,
			"needsKey": false, "settingsPath": "",
		},
		"engine":    "go",
		"startupMs": a.readyMs,
	})
}

func (a *app) status(w http.ResponseWriter) {
	body, code := a.snapshotJSON()
	writeRaw(w, code, body)
}

// snapshotJSON is the one place that decides what a status request gets: fresh
// data when the CLI answers, the previous document when it does not, and only
// then an error. Both the page and the MCP tool go through it, so they cannot
// disagree about whether Tailscale is up.
func (a *app) snapshotJSON() ([]byte, int) {
	if a.snapshot.fresh(5 * time.Second) {
		return a.snapshot.body, a.snapshot.code
	}
	raw, err := a.cliRetry("status", "--json")
	if err == nil {
		if snapshot, buildErr := buildSnapshot(raw); buildErr == nil {
			body, _ := json.Marshal(snapshot)
			a.snapshot = cached{at: time.Now(), code: 200, body: body}
			return body, 200
		}
	}
	if a.snapshot.body != nil {
		return a.snapshot.body, a.snapshot.code
	}
	message := "读取 tailscale 状态失败"
	if err != nil {
		message += "（" + friendlyCLIError(err) + "）"
	}
	body, _ := json.Marshal(map[string]any{
		"error": message, "code": "tailscale_not_connected",
		"hint": "确认 Tailscale 已登录并正在运行。",
	})
	return body, 502
}

// friendlyCLIError turns the CLI's exit codes into something a caller can act on.
func friendlyCLIError(err error) string {
	text := err.Error()
	if strings.Contains(text, "exit status 5") {
		return "退出码 5，访问被拒绝：确认 Tailscale 正在运行，且面板用当前登录用户启动"
	}
	if strings.Contains(text, "context deadline") {
		return "tailscaled 在规定时间内没有应答"
	}
	return text
}

func (a *app) netcheckView(w http.ResponseWriter) {
	if a.netcheck.fresh(120 * time.Second) {
		writeRaw(w, a.netcheck.code, a.netcheck.body)
		return
	}
	raw, err := a.cliRetry("netcheck")
	if err != nil {
		body, _ := json.Marshal(map[string]any{
			"error": "netcheck 失败", "code": "netcheck_failed", "hint": "确认 Tailscale 正在运行。",
		})
		writeRaw(w, 502, body)
		return
	}
	body, _ := json.Marshal(parseNetcheck(string(raw)))
	a.netcheck = cached{at: time.Now(), code: 200, body: body}
	writeRaw(w, 200, body)
}

func (a *app) writePrefs(w http.ResponseWriter, r *http.Request) {
	if r.Header.Get("X-Panel") != "1" {
		writeJSON(w, 403, map[string]any{"error": "缺少 X-Panel 请求头", "code": "missing_header"})
		return
	}
	var patch map[string]any
	body := make([]byte, 0, 4096)
	limited := http.MaxBytesReader(w, r.Body, 2<<20)
	buffer := make([]byte, 4096)
	for {
		n, err := limited.Read(buffer)
		body = append(body, buffer[:n]...)
		if err != nil {
			break
		}
	}
	if err := json.Unmarshal(body, &patch); err != nil {
		writeJSON(w, 400, map[string]any{"error": "请求体不是 JSON", "code": "bad_request"})
		return
	}
	value, err := a.setPrefs(patch)
	if err != nil {
		a.audit.record("local.prefs", "本机偏好", "error", err.Error(), patch)
		writeJSON(w, 400, map[string]any{"error": err.Error(), "code": "bad_request"})
		return
	}
	a.audit.record("local.prefs", "本机偏好", "ok", "", patch)
	writeJSON(w, 200, value)
}

func goVersion() string { return runtime.Version() }

func appDataPath(name string) string {
	return filepath.Join(os.Getenv("APPDATA"), "TailnetPanel", name)
}

func writeJSON(w http.ResponseWriter, code int, payload any) {
	body, _ := json.Marshal(payload)
	writeRaw(w, code, body)
}

func writeRaw(w http.ResponseWriter, code int, body []byte) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(code)
	w.Write(body)
}

func isLoopback(remote string) bool {
	host, _, err := net.SplitHostPort(remote)
	if err != nil {
		return false
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback()
}

func newToken() string {
	buffer := make([]byte, 16)
	if _, err := rand.Read(buffer); err != nil {
		return ""
	}
	return hex.EncodeToString(buffer)
}

func (a *app) versionOnce() {
	raw, err := a.cli("version")
	if err != nil {
		return
	}
	if fields := strings.Fields(string(raw)); len(fields) > 0 {
		a.tsVersion = fields[0]
	}
}

func main() {
	port := flag.Int("port", defaultPort, "监听端口")
	host := flag.String("host", "127.0.0.1", "监听地址")
	noWindow := flag.Bool("no-window", false, "只起服务，不开窗口")
	flag.Parse()

	started := time.Now()
	if !singleInstance() {
		if focusWindow(windowTitle) {
			fmt.Println("已经在运行，已切到那个窗口")
			return
		}
		fmt.Println("已经在运行")
		return
	}

	a := &app{started: started, port: *port, host: *host, tailscale: findTailscale(),
		token: newToken(), audit: newAudit(), hub: newHub(), tokens: newTokens(),
		settings: newSettings(), noWindow: *noWindow}
	listener, err := net.Listen("tcp", fmt.Sprintf("%s:%d", *host, *port))
	if err != nil {
		fmt.Fprintf(os.Stderr, "端口被占用或无法监听：%v\n", err)
		os.Exit(2)
	}
	url := fmt.Sprintf("http://127.0.0.1:%d/", *port)
	a.readyMs = time.Since(started).Milliseconds()

	server := &http.Server{Handler: a.routes(), ReadHeaderTimeout: 10 * time.Second}
	fmt.Printf("Tailnet Panel go %s — %s（%d ms）\n", version, url, a.readyMs)
	go a.versionOnce()

	if *noWindow {
		writeDaemonState(*host, *port)
		server.Serve(listener)
		return
	}

	go func() {
		if err := server.Serve(listener); err != nil && err != http.ErrServerClosed {
			fmt.Fprintf(os.Stderr, "server: %v\n", err)
		}
	}()
	code := openWindow(url + "?k=" + a.token)
	server.Close()
	os.Exit(code)
}
