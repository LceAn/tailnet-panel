package main

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

const auditBytes = 1 << 20
const auditCount = 2000

var (
	privateField     = regexp.MustCompile(`(?i)(secret|token|password|passwd|apikey|authkey|privatekey|credential|authorization|cookie|session|accesskey|signingkey)s?$`)
	fieldPunctuation = strings.NewReplacer("-", "", "_", "", ".", "", " ", "")
	bearerText       = regexp.MustCompile(`(?i)\b(bearer|basic)\s+[^\s,"'<>;]+`)
	assignedText     = regexp.MustCompile(`(?i)(\b([\w.-]{0,64}(token|secret|password|passwd|api[_-]?key|auth[_-]?key)|cookie)\s*=\s*)[^&\s,"'<>;]+`)
	userInfoText     = regexp.MustCompile(`(?i)(https?://)[^/?#@\s]+@`)
)

// Only call this on a JSON-decoded copy. The original detail map may still
// belong to a command or to the caller.
func privateAudit(v any, depth int) any {
	if depth > 12 {
		return "[…]"
	}
	switch item := v.(type) {
	case map[string]any:
		for k, child := range item {
			if privateField.MatchString(fieldPunctuation.Replace(k)) {
				item[k] = "***"
			} else {
				item[k] = privateAudit(child, depth+1)
			}
		}
	case []any:
		for i, child := range item {
			item[i] = privateAudit(child, depth+1)
		}
	case string:
		value := bearerText.ReplaceAllString(item, "${1} ***")
		value = assignedText.ReplaceAllString(value, "${1}***")
		return userInfoText.ReplaceAllString(value, "${1}***@")
	}
	return v
}

func decodeAudit(line []byte) auditEntry {
	var value map[string]any
	if json.Unmarshal(line, &value) != nil || value == nil {
		return nil
	}
	privateAudit(value, 0)
	return auditEntry(value)
}

type auditEntry map[string]any

type auditLog struct {
	path string
	mu   sync.Mutex
}

func newAudit() *auditLog {
	dir := filepath.Join(os.Getenv("APPDATA"), "TailnetPanel")
	os.MkdirAll(dir, 0o700)
	return &auditLog{path: filepath.Join(dir, "audit-go.jsonl")}
}

func (l *auditLog) record(action, target, result, errText string, detail map[string]any) {
	now := float64(time.Now().UnixNano()) / 1e9
	entry := auditEntry{
		"action": action, "actor": "panel", "source": "web", "result": result,
		"ts": round3(now), "at": time.Now().Format("2006-01-02T15:04:05"),
	}
	if action == "mcp.call" || strings.HasPrefix(action, "mcp.tool.") {
		entry["source"] = "mcp"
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
	raw, err := json.Marshal(entry)
	if err != nil {
		return
	}
	line, err := json.Marshal(decodeAudit(raw))
	if err != nil {
		return
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	if s, err := os.Stat(l.path); err == nil && s.Size() >= auditBytes {
		// A failed rotation leaves the original log in place.
		_ = os.Rename(l.path, l.path+".1")
	}
	file, err := os.OpenFile(l.path, os.O_APPEND|os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		return
	}
	defer file.Close()
	if s, err := file.Stat(); err == nil && s.Size() > 0 {
		var last [1]byte
		if _, err := file.ReadAt(last[:], s.Size()-1); err == nil && last[0] != '\n' {
			line = append([]byte{'\n'}, line...)
		}
	}
	_, _ = file.Write(append(line, '\n'))
}

// Read at most two rotation windows from each file, even after upgrading
// from an older desktop build with a large unbounded file.
func auditTail(path string) []byte {
	file, err := os.Open(path)
	if err != nil {
		return nil
	}
	defer file.Close()
	size, err := file.Seek(0, io.SeekEnd)
	if err != nil {
		return nil
	}
	start := size - 2*auditBytes
	if start < 0 {
		start = 0
	}
	if _, err = file.Seek(start, io.SeekStart); err != nil {
		return nil
	}
	data, err := io.ReadAll(io.LimitReader(file, 2*auditBytes))
	if err != nil {
		return nil
	}
	if start > 0 {
		_, data, _ = bytes.Cut(data, []byte{'\n'})
	}
	return data
}

func (l *auditLog) snapshotLocked() []auditEntry {
	rows := make([]auditEntry, 0)
	for _, path := range []string{l.path, l.path + ".1"} {
		lines := bytes.Split(auditTail(path), []byte{'\n'})
		for i := len(lines) - 1; i >= 0; i-- {
			if entry := decodeAudit(lines[i]); entry != nil {
				rows = append(rows, entry)
				if len(rows) == auditCount {
					return rows
				}
			}
		}
	}
	return rows
}

func matchesAudit(e auditEntry, kind, query string) bool {
	switch kind {
	case "mcp":
		if e["source"] != "mcp" {
			return false
		}
	case "panel":
		if e["source"] == "mcp" {
			return false
		}
	case "error":
		if e["result"] == "ok" {
			return false
		}
	case "guard", "auth":
		if !strings.HasPrefix(text(e["action"]), kind+".") {
			return false
		}
	}
	if query == "" {
		return true
	}
	for _, key := range []string{"action", "actor", "target", "error", "ip"} {
		if strings.Contains(strings.ToLower(text(e[key])), query) {
			return true
		}
	}
	if detail, ok := e["detail"].(map[string]any); ok {
		for _, v := range detail {
			raw, _ := json.Marshal(v)
			if strings.Contains(strings.ToLower(string(raw)), query) {
				return true
			}
		}
	}
	return false
}

func (l *auditLog) page(limit int, kind, query string) ([]auditEntry, int, int) {
	if limit == 0 {
		limit = 200
	}
	limit = max(1, min(limit, auditCount))
	kind = strings.ToLower(strings.TrimSpace(kind))
	query = strings.ToLower(strings.TrimSpace(query))
	l.mu.Lock()
	all := l.snapshotLocked()
	l.mu.Unlock()
	rows := []auditEntry{}
	matched := 0
	for _, item := range all {
		if matchesAudit(item, kind, query) {
			matched++
			if len(rows) < limit {
				rows = append(rows, item)
			}
		}
	}
	return rows, len(all), matched
}

func (l *auditLog) read(limit int) []auditEntry {
	rows, _, _ := l.page(limit, "", "")
	return rows
}

func (l *auditLog) clear() (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	count := len(l.snapshotLocked())
	for _, path := range []string{l.path + ".1", l.path} {
		if err := os.Remove(path); err != nil && !os.IsNotExist(err) {
			return 0, err
		}
	}
	return count, nil
}

func (l *auditLog) serve(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	switch r.Method {
	case http.MethodDelete:
		if r.Header.Get("X-Panel") != "1" {
			writeJSON(w, 403, map[string]any{"error": "清空日志需要面板确认"})
			return
		}
		removed, err := l.clear()
		if err != nil {
			writeJSON(w, 500, map[string]any{"error": "日志未完全清除，请检查文件权限"})
			return
		}
		l.record("log.clear", "", "ok", "", map[string]any{"removed": removed})
		writeJSON(w, 200, map[string]any{"ok": true, "removed": removed})
	case http.MethodGet:
		q := r.URL.Query()
		limit, err := strconv.Atoi(q.Get("limit"))
		if err != nil {
			limit = 200
		}
		entries, total, matched := l.page(limit, q.Get("kind"), q.Get("q"))
		writeJSON(w, 200, map[string]any{"entries": entries, "total": total, "matched": matched, "persistent": true, "path": l.path})
	default:
		w.Header().Set("Allow", "GET, DELETE")
		writeJSON(w, 405, map[string]any{"error": "不支持的请求方法"})
	}
}

func round3(value float64) float64 {
	return float64(int64(value*1000+0.5)) / 1000
}
