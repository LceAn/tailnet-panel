package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"
)

// ---------------------------------------------------------------- preferences

type prefs struct {
	AcceptRoutes     bool     `json:"acceptRoutes"`
	AcceptDNS        bool     `json:"acceptDNS"`
	ShieldsUp        bool     `json:"shieldsUp"`
	ExitNode         string   `json:"exitNode"`
	ExitNodeAllowLAN bool     `json:"exitNodeAllowLAN"`
	Hostname         string   `json:"hostname"`
	Running          bool     `json:"running"`
	SSH              bool     `json:"ssh"`
	AutoUpdate       bool     `json:"autoUpdate"`
	AdvertiseExit    bool     `json:"advertiseExitNode"`
	AdvertiseRoutes  []string `json:"advertiseRoutes"`
	AdvertiseTags    []string `json:"advertiseTags"`
}

type rawPrefs struct {
	RouteAll         bool     `json:"RouteAll"`
	CorpDNS          bool     `json:"CorpDNS"`
	ShieldsUp        bool     `json:"ShieldsUp"`
	ExitNodeIP       string   `json:"ExitNodeIP"`
	ExitNodeAllowLAN bool     `json:"ExitNodeAllowLANAccess"`
	Hostname         string   `json:"Hostname"`
	WantRunning      bool     `json:"WantRunning"`
	LoggedOut        bool     `json:"LoggedOut"`
	RunSSH           bool     `json:"RunSSH"`
	AutoUpdate       any      `json:"AutoUpdate"`
	AdvertiseRoutes  []string `json:"AdvertiseRoutes"`
	AdvertiseTags    []string `json:"AdvertiseTags"`
}

func (a *app) prefs() (prefs, error) {
	raw, err := a.cliRetry("debug", "prefs")
	if err != nil {
		// Exit code 5 is Windows' access-denied: the CLI could reach tailscaled but
		// was not allowed to read the privileged pipe. Running the app as the
		// logged-in user (double-click) is the normal case; a service account or a
		// restricted token is not.
		if strings.Contains(err.Error(), "exit status 5") {
			return prefs{}, fmt.Errorf("没有权限读取 tailscaled 的偏好（退出码 5）——用当前登录用户启动面板，别用受限账户或服务运行")
		}
		return prefs{}, err
	}
	var doc rawPrefs
	if err := json.Unmarshal(raw, &doc); err != nil {
		return prefs{}, err
	}
	out := prefs{
		AcceptRoutes:     doc.RouteAll,
		AcceptDNS:        doc.CorpDNS,
		ShieldsUp:        doc.ShieldsUp,
		ExitNode:         doc.ExitNodeIP,
		ExitNodeAllowLAN: doc.ExitNodeAllowLAN,
		Hostname:         doc.Hostname,
		Running:          doc.WantRunning && !doc.LoggedOut,
		SSH:              doc.RunSSH,
		AutoUpdate:       truthy(doc.AutoUpdate),
		AdvertiseTags:    doc.AdvertiseTags,
	}
	if out.AdvertiseTags == nil {
		out.AdvertiseTags = []string{}
	}
	out.AdvertiseRoutes = []string{}
	for _, route := range doc.AdvertiseRoutes {
		switch route {
		case "0.0.0.0/0", "::/0":
			out.AdvertiseExit = true
		default:
			out.AdvertiseRoutes = append(out.AdvertiseRoutes, route)
		}
	}
	return out, nil
}

var hostnameOK = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9.-]{0,62}$`)
var cidrOK = regexp.MustCompile(`^[0-9a-fA-F:.]+\/\d{1,3}$`)

// setPrefs mirrors tailnet_panel.tailscale.set_prefs flag for flag: same flags,
// same validation messages, same "an empty list must be sent explicitly" rule.
func (a *app) setPrefs(patch map[string]any) (prefs, error) {
	args := []string{"set"}
	flags := []struct {
		key  string
		flag string
	}{
		{"acceptRoutes", "--accept-routes"},
		{"acceptDNS", "--accept-dns"},
		{"shieldsUp", "--shields-up"},
		{"exitNodeAllowLAN", "--exit-node-allow-lan-access"},
		{"ssh", "--ssh"},
		{"autoUpdate", "--auto-update"},
		{"advertiseExitNode", "--advertise-exit-node"},
	}
	for _, item := range flags {
		value, ok := patch[item.key]
		if !ok {
			continue
		}
		on, _ := value.(bool)
		args = append(args, fmt.Sprintf("%s=%t", item.flag, on))
	}
	if value, ok := patch["exitNode"]; ok {
		text, _ := value.(string)
		args = append(args, "--exit-node="+strings.TrimSpace(text))
	}
	if value, ok := patch["hostname"]; ok {
		text, _ := value.(string)
		text = strings.TrimSpace(text)
		if text != "" {
			if !hostnameOK.MatchString(text) {
				return prefs{}, fmt.Errorf("主机名只能包含字母、数字、点与连字符")
			}
			args = append(args, "--hostname="+text)
		}
	}
	if value, ok := patch["advertiseRoutes"]; ok {
		routes := toStrings(value)
		for _, cidr := range routes {
			if !cidrOK.MatchString(cidr) {
				return prefs{}, fmt.Errorf("「%s」不是合法的网段，应形如 192.168.1.0/24", cidr)
			}
		}
		// An empty list must clear the advertisement, which the CLI spells as an
		// empty value rather than an omitted flag.
		args = append(args, "--advertise-routes="+strings.Join(routes, ","))
	}
	if len(args) == 1 {
		return a.prefs()
	}
	if _, err := a.cliRetry(args...); err != nil {
		if strings.Contains(err.Error(), "exit status 5") {
			return prefs{}, fmt.Errorf("没有权限修改 tailscaled 的偏好（退出码 5）——用当前登录用户启动面板")
		}
		return prefs{}, err
	}
	a.snapshot = cached{} // the next status call must see the new state
	return a.prefs()
}

// truthy reads a field that has changed shape across tailscale releases:
// AutoUpdate used to be a bool and is now {"Check":true,"Apply":false}.
func truthy(value any) bool {
	switch typed := value.(type) {
	case bool:
		return typed
	case map[string]any:
		for _, key := range []string{"Check", "Apply"} {
			if flag, ok := typed[key].(bool); ok && flag {
				return true
			}
		}
		return false
	case nil:
		return false
	}
	return false
}

func toStrings(value any) []string {
	switch typed := value.(type) {
	case []any:
		out := make([]string, 0, len(typed))
		for _, item := range typed {
			if text := strings.TrimSpace(fmt.Sprint(item)); text != "" {
				out = append(out, text)
			}
		}
		return out
	case string:
		out := []string{}
		for _, part := range strings.Split(strings.ReplaceAll(typed, " ", ""), ",") {
			if part != "" {
				out = append(out, part)
			}
		}
		return out
	}
	return []string{}
}

// --------------------------------------------------------------------- whois

func (a *app) whois(ip string) (map[string]any, error) {
	raw, err := a.cliRetry("whois", "--json", ip)
	if err != nil {
		return nil, fmt.Errorf("whois 失败（%s）", friendlyCLIError(err))
	}
	var doc map[string]any
	if err := json.Unmarshal(raw, &doc); err != nil {
		return nil, err
	}
	return doc, nil
}

// --------------------------------------------------------------------- audit

type auditEntry map[string]any

type auditLog struct {
	path string
	mu   sync.Mutex
}

func newAudit() *auditLog {
	dir := filepath.Join(os.Getenv("APPDATA"), "TailnetPanel")
	os.MkdirAll(dir, 0o755)
	return &auditLog{path: filepath.Join(dir, "audit-go.jsonl")}
}

func (l *auditLog) record(action, target, result, errText string, detail map[string]any) {
	now := float64(time.Now().UnixNano()) / 1e9
	entry := auditEntry{
		"action": action, "actor": "panel", "source": "web", "result": result,
		"ts": round3(now), "at": time.Now().Format("2006-01-02T15:04:05"),
	}
	if target != "" {
		entry["target"] = target
	}
	if errText != "" {
		entry["error"] = errText
	}
	if detail != nil {
		entry["detail"] = detail
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	file, err := os.OpenFile(l.path, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644)
	if err != nil {
		return
	}
	defer file.Close()
	line, _ := json.Marshal(entry)
	file.Write(append(line, '\n'))
}

func (l *auditLog) read(limit int) []auditEntry {
	l.mu.Lock()
	defer l.mu.Unlock()
	file, err := os.Open(l.path)
	if err != nil {
		return []auditEntry{}
	}
	defer file.Close()
	entries := []auditEntry{}
	scanner := bufio.NewScanner(file)
	scanner.Buffer(make([]byte, 0, 64*1024), 1024*1024)
	for scanner.Scan() {
		var entry auditEntry
		if err := json.Unmarshal(scanner.Bytes(), &entry); err == nil {
			entries = append(entries, entry)
		}
	}
	// Newest first, like the Python reader.
	for left, right := 0, len(entries)-1; left < right; left, right = left+1, right-1 {
		entries[left], entries[right] = entries[right], entries[left]
	}
	if limit > 0 && len(entries) > limit {
		entries = entries[:limit]
	}
	return entries
}

func (l *auditLog) clear() {
	l.mu.Lock()
	defer l.mu.Unlock()
	os.Remove(l.path)
}

func round3(value float64) float64 {
	return float64(int64(value*1000+0.5)) / 1000
}
