// Command panel is the Go skeleton of the desktop app.
//
// It owns exactly the parts that the Python build is bad at: one process, a
// window in well under a second, and no unpacking. It deliberately implements
// almost no product surface — the self-check page tells you whether the engine,
// the single-instance guard and the tailscale CLI are working, and that is all
// it claims to do. The Python app stays the shipping product until the API is
// ported slice by slice.
package main

import (
	"bytes"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"time"
)

const (
	// A windowed process that spawns a console program without this flag hands it
	// a console of its own; tailscale answers exit 5 with an empty stdout there.
	createNoWindow = 0x08000000

	version     = "0.1.0-skeleton"
	defaultPort = 8899
)

type app struct {
	started   time.Time
	port      int
	token     string
	tailscale string
	readyMs   int64

	// The CLI is the slowest thing in the process (it talks to tailscaled). Health
	// must never wait on it: the version is filled once in the background, and the
	// status endpoint caches for a while.
	tsVersion string
	cache     cachedStatus
}

type cachedStatus struct {
	at   time.Time
	body map[string]any
	code int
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
	candidates = append(candidates, "tailscale")
	for _, candidate := range candidates {
		if candidate == "tailscale" {
			if path, err := exec.LookPath(candidate); err == nil {
				return path
			}
			continue
		}
		if info, err := os.Stat(candidate); err == nil && !info.IsDir() {
			return candidate
		}
	}
	return ""
}

// cli runs tailscale with a deadline. stdin is nil on purpose: a windowed
// process has invalid std handles, and the CLI answers with nothing at all when
// it inherits one — the exact failure that made the Python build look broken.
func (a *app) cli(args ...string) ([]byte, error) {
	if a.tailscale == "" {
		return nil, fmt.Errorf("找不到 tailscale 可执行文件")
	}
	started := time.Now()
	ctx, cancel := contextWithTimeout(20 * time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, a.tailscale, args...)
	cmd.Stdin = nil
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: createNoWindow}
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	a.logf("cli %v %dms err=%v bytes=%d stderr=%q", args, time.Since(started).Milliseconds(),
		err, len(out), strings.TrimSpace(stderr.String()))
	if err != nil {
		return out, err
	}
	return out, nil
}

// logf writes beside the panel's own files. A windowed build has no console, and
// "the CLI failed silently" is exactly the kind of thing you cannot debug from a
// screenshot.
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

func (a *app) versionOnce() {
	raw, err := a.cli("version")
	if err != nil {
		return
	}
	if fields := strings.Fields(string(raw)); len(fields) > 0 {
		a.tsVersion = fields[0]
	}
}

func (a *app) health(w http.ResponseWriter, _ *http.Request) {
	writeJSON(w, 200, map[string]any{
		"engine":  "go",
		"version": version,
		"demo":    false,
		"web":     map[string]any{"assets": 1, "dir": "go-skeleton"},
		"tailscale": map[string]any{
			"exe":     a.tailscale,
			"version": a.tsVersion,
		},
		"panel": map[string]any{
			"host": "127.0.0.1",
			"port": a.port,
		},
		"startupMs": a.readyMs,
	})
}

func (a *app) caps(w http.ResponseWriter, r *http.Request) {
	local := isLoopback(r.RemoteAddr)
	writeJSON(w, 200, map[string]any{
		"desktop":       local,
		"panelSettings": local,
		"readonly":      false,
		"version":       version,
	})
}

func (a *app) shellToken(w http.ResponseWriter, r *http.Request) {
	if !isLoopback(r.RemoteAddr) {
		writeJSON(w, 403, map[string]any{"error": "只在本机可用", "code": "forbidden"})
		return
	}
	writeJSON(w, 200, map[string]any{"token": a.token})
}

type peer struct {
	HostName     string
	DNSName      string
	OS           string
	Online       bool
	TailscaleIPs []string
	ExitNode     bool
}

type statusPayload struct {
	BackendState string
	Self         peer
	Peer         map[string]peer
	Version      string
}

func (a *app) tailscaleStatus(w http.ResponseWriter, r *http.Request) {
	a.logf("GET /api/tailscale from %s ua=%q", r.RemoteAddr, r.UserAgent())
	if time.Since(a.cache.at) < 15*time.Second && a.cache.body != nil {
		writeJSON(w, a.cache.code, a.cache.body)
		return
	}
	raw, err := a.cli("status", "--json")
	if err != nil {
		// The CLI occasionally exits with nothing at all when spawned without a
		// console; a silent failure is not evidence that Tailscale is down.
		time.Sleep(300 * time.Millisecond)
		raw, err = a.cli("status", "--json")
	}
	if err != nil {
		body := map[string]any{"error": "读取 tailscale 状态失败", "code": "tailscale_not_connected",
			"hint": "确认 Tailscale 已登录并正在运行。"}
		// A failure is not cached: the next request should try again rather than
		// repeat a stale verdict for fifteen seconds.
		writeJSON(w, 502, body)
		return
	}
	var payload statusPayload
	if err := json.Unmarshal(raw, &payload); err != nil {
		writeJSON(w, 502, map[string]any{"error": "tailscale 返回的不是 JSON", "code": "tailscale_bad_output"})
		return
	}
	online := 0
	for _, item := range payload.Peer {
		if item.Online {
			online++
		}
	}
	writeJSON(w, 200, map[string]any{
		"state":   payload.BackendState,
		"self":    payload.Self.HostName,
		"dns":     strings.TrimSuffix(payload.Self.DNSName, "."),
		"peers":   len(payload.Peer),
		"online":  online,
		"version": payload.Version,
	})
}

func (a *app) index(w http.ResponseWriter, r *http.Request) {
	if r.URL.Path != "/" {
		http.NotFound(w, r)
		return
	}
	// Render the numbers here instead of asking the page to fetch them: a
	// skeleton whose only job is to prove the engine works should not have a
	// second way to fail.
	devices, class := a.devicesText()
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	tsClass, tsText := "bad", a.tsVersion
	if a.tsVersion != "" {
		tsClass = "ok"
	}
	io.WriteString(w, fmt.Sprintf(indexHTML, version, runtime.Version(), a.port,
		tsClass, tsText, class, devices))
}

// devicesText returns a one-line summary and the css class for it.
func (a *app) devicesText() (string, string) {
	if time.Since(a.cache.at) < 15*time.Second && a.cache.body != nil {
		if summary, ok := a.cache.body["summary"].(string); ok {
			return summary, "ok"
		}
	}
	raw, err := a.cli("status", "--json")
	if err != nil {
		return "读取失败：" + err.Error(), "bad"
	}
	var payload statusPayload
	if err := json.Unmarshal(raw, &payload); err != nil {
		return "返回的不是 JSON", "bad"
	}
	online := 0
	for _, item := range payload.Peer {
		if item.Online {
			online++
		}
	}
	summary := fmt.Sprintf("%d 台（%d 在线）", len(payload.Peer), online)
	a.cache = cachedStatus{at: time.Now(), code: 200, body: map[string]any{"summary": summary}}
	return summary, "ok"
}

func writeJSON(w http.ResponseWriter, code int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(code)
	json.NewEncoder(w).Encode(payload)
}

func isLoopback(remote string) bool {
	host, _, err := net.SplitHostPort(remote)
	if err != nil {
		return false
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback()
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

	a := &app{started: started, port: *port, tailscale: findTailscale(), token: newToken()}
	a.readyMs = time.Since(started).Milliseconds()
	listener, err := net.Listen("tcp", fmt.Sprintf("%s:%d", *host, *port))
	if err != nil {
		fmt.Fprintf(os.Stderr, "端口被占用或无法监听：%v\n", err)
		os.Exit(2)
	}
	url := fmt.Sprintf("http://127.0.0.1:%d/", *port)
	ready := time.Since(started)

	server := &http.Server{Handler: a.routes(), ReadHeaderTimeout: 10 * time.Second}
	fmt.Printf("Tailnet Panel go-skeleton %s — %s（%.0f ms）\n", version, url, float64(ready.Microseconds())/1000)
	fmt.Printf("tailscale: %s\n", a.tailscale)
	go a.versionOnce()

	if *noWindow {
		server.Serve(listener)
		return
	}

	go func() {
		if err := server.Serve(listener); err != nil && err != http.ErrServerClosed {
			fmt.Fprintf(os.Stderr, "server: %v\n", err)
		}
	}()
	code := openWindow(url + "?k=" + a.token)
	fmt.Println("窗口关闭，退出")
	server.Close()
	os.Exit(code)
}
