package main

import (
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"
)

// panel.json — the program's own settings. Same file, same keys, same
// sanitising rules as the Python build: a hand-edited typo falls back to the
// default instead of stopping the panel.

var settingsDefaults = map[string]any{
	"host": "127.0.0.1", "port": 8724, "allowLan": false, "readonly": false,
	"openBrowser": true, "theme": "auto", "accessKey": "",
	"checkUpdates": true, "mcp": true, "web": true,
}

var keyOK = regexp.MustCompile(`^[A-Za-z0-9_-]{16,64}$`)

type settingsStore struct {
	mu   sync.Mutex
	path string
}

func newSettings() *settingsStore {
	return &settingsStore{path: appDataPath("panel.json")}
}

func (s *settingsStore) load() map[string]any {
	doc := map[string]any{}
	raw, err := os.ReadFile(s.path)
	if err == nil {
		json.Unmarshal(raw, &doc)
	}
	return doc
}

func boolSetting(doc map[string]any, key string) bool {
	if value, ok := doc[key].(bool); ok {
		return value
	}
	if fallback, ok := settingsDefaults[key].(bool); ok {
		return fallback
	}
	return false
}

func textSetting(doc map[string]any, key string) string {
	if value, ok := doc[key].(string); ok {
		return value
	}
	return fmt.Sprint(settingsDefaults[key])
}

func intSetting(doc map[string]any, key string) int {
	switch typed := doc[key].(type) {
	case float64:
		return int(typed)
	case int:
		return typed
	case string:
		if parsed, err := strconv.Atoi(strings.TrimSpace(typed)); err == nil {
			return parsed
		}
	}
	if fallback, ok := settingsDefaults[key].(int); ok {
		return fallback
	}
	return 0
}

// sanitize coerces a patch into something the server can bind to.
func (s *settingsStore) sanitize(patch map[string]any) (map[string]any, error) {
	doc := s.load()
	for key := range settingsDefaults {
		if value, ok := patch[key]; ok {
			doc[key] = value
		}
	}

	host := strings.TrimSpace(fmt.Sprint(doc["host"]))
	if host == "" || strings.EqualFold(host, "localhost") {
		host = "127.0.0.1"
	}
	if net.ParseIP(host) == nil {
		host = "127.0.0.1"
	}
	doc["host"] = host

	port := 0
	switch typed := doc["port"].(type) {
	case float64:
		port = int(typed)
	case string:
		if parsed, err := strconv.Atoi(strings.TrimSpace(typed)); err == nil {
			port = parsed
		}
	case int:
		port = typed
	}
	if port < 0 || port > 65535 {
		port = 8724
	}
	doc["port"] = port

	for _, key := range []string{"allowLan", "readonly", "openBrowser", "checkUpdates", "mcp", "web"} {
		if _, ok := doc[key].(bool); !ok {
			doc[key] = settingsDefaults[key]
		}
	}
	theme := strings.TrimSpace(fmt.Sprint(doc["theme"]))
	if theme != "auto" && theme != "light" && theme != "dark" {
		theme = "auto"
	}
	doc["theme"] = theme

	key := strings.TrimSpace(fmt.Sprint(doc["accessKey"]))
	if key == "…" {
		key = ""
	}
	if key != "" && !keyOK.MatchString(key) {
		return nil, fmt.Errorf("访问口令只能是 16–64 位的字母、数字、下划线和连字符")
	}
	doc["accessKey"] = key

	// A LAN listener without a key is an open door; turning web access off makes
	// the listener moot, so it collapses back to loopback.
	needsKey := host != "127.0.0.1" && host != "::1"
	if !boolSetting(doc, "web") {
		doc["host"] = "127.0.0.1"
		needsKey = false
	}
	if needsKey && doc["accessKey"] == "" {
		doc["accessKey"] = randomKey()
	}
	return doc, nil
}

func (s *settingsStore) save(doc map[string]any) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	body, _ := json.MarshalIndent(doc, "", "  ")
	return os.WriteFile(s.path, append(body, '\n'), 0o600)
}

func randomKey() string {
	buffer := make([]byte, 24)
	rand.Read(buffer)
	return base64.RawURLEncoding.EncodeToString(buffer)
}

// publicSettings is what the settings page may see. The key is masked unless the
// caller is local — a LAN browser must not read back the password it just used.
func (a *app) publicSettings(reveal bool) map[string]any {
	doc := a.settings.load()
	view := map[string]any{}
	for key := range settingsDefaults {
		if value, ok := doc[key]; ok {
			view[key] = value
		} else {
			view[key] = settingsDefaults[key]
		}
	}
	key := textSetting(doc, "accessKey")
	view["accessKeySet"] = key != ""
	if reveal {
		view["accessKey"] = key
	} else if key != "" {
		view["accessKey"] = "…" + key[max(0, len(key)-4):]
	} else {
		view["accessKey"] = ""
	}
	view["path"] = a.settings.path
	view["exists"] = fileExists(a.settings.path)
	view["needsKey"] = boolSetting(doc, "allowLan") || textSetting(doc, "host") != "127.0.0.1"
	view["restartFields"] = []string{"host", "port", "allowLan"}
	view["saved"] = false
	view["version"] = version
	view["running"] = map[string]any{"host": a.host, "port": a.port}
	view["restartRequired"] = false
	view["restartSupported"] = false
	view["activeReadonly"] = boolSetting(doc, "readonly")
	view["activeNeedsKey"] = view["needsKey"]
	view["url"] = fmt.Sprintf("http://%s:%d", a.host, a.port)
	view["lanUrl"] = ""
	view["demo"] = false
	view["localClient"] = true
	view["engine"] = "go"
	return view
}

func fileExists(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}

func max(a, b int) int {
	if a > b {
		return a
	}
	return b
}

// settingsWrite persists a patch. host/port/allowLan need a restart to take
// effect, which this engine reports instead of pretending.
func (a *app) settingsWrite(w http.ResponseWriter, r *http.Request) {
	if r.Header.Get("X-Panel") != "1" {
		writeJSON(w, 403, map[string]any{"error": "缺少 X-Panel 请求头", "code": "missing_header"})
		return
	}
	body, err := readJSONBody(r)
	if err != nil {
		writeJSON(w, 400, map[string]any{"error": "请求体不是 JSON", "code": "bad_request"})
		return
	}
	doc, err := a.settings.sanitize(body)
	if err != nil {
		writeJSON(w, 400, map[string]any{"error": err.Error(), "code": "bad_request"})
		return
	}
	if err := a.settings.save(doc); err != nil {
		writeJSON(w, 500, map[string]any{"error": "保存失败：" + err.Error(), "code": "io_error"})
		return
	}
	a.audit.record("panel.settings", "面板设置", "ok", "", map[string]any{"fields": keysOf(body)})
	view := a.publicSettings(true)
	view["saved"] = true
	runningHost, runningPort := a.host, a.port
	view["restartRequired"] = textSetting(doc, "host") != runningHost || intSetting(doc, "port") != runningPort
	writeJSON(w, 200, view)
}

func keysOf(doc map[string]any) []string {
	out := []string{}
	for key := range doc {
		out = append(out, key)
	}
	sortStrings(out)
	return out
}

func sortStrings(items []string) {
	for i := 1; i < len(items); i++ {
		for j := i; j > 0 && items[j] < items[j-1]; j-- {
			items[j], items[j-1] = items[j-1], items[j]
		}
	}
}
