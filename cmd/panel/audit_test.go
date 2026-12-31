package main

import (
	"encoding/json"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func tempAudit(t *testing.T) *auditLog {
	t.Helper()
	return &auditLog{path: filepath.Join(t.TempDir(), "ops.jsonl")}
}

func TestFilteredAuditAPI(t *testing.T) {
	l := tempAudit(t)
	l.record("mcp.call", "Lab", "error", "failed", nil)
	l.record("mcp.call", "LAB2", "error", "failed", nil)
	l.record("panel.settings", "demo", "ok", "", nil)
	a := &app{audit: l}
	for _, tc := range []struct {
		query   string
		matched int
		action  string
	}{
		{"kind=mcp&q=lab", 2, "mcp.call"}, {"kind=error", 2, "mcp.call"}, {"kind=panel", 1, "panel.settings"}, {"q=no-result", 0, ""},
	} {
		w := httptest.NewRecorder()
		a.api(w, httptest.NewRequest("GET", "/api/log?limit=1&"+tc.query, nil))
		var r struct {
			Entries        []auditEntry
			Total, Matched int
			Persistent     bool
		}
		if err := json.Unmarshal(w.Body.Bytes(), &r); err != nil {
			t.Fatal(err)
		}
		if !r.Persistent || r.Total != 3 || r.Matched != tc.matched || len(r.Entries) != min(1, tc.matched) {
			t.Errorf("wrong counts for %s: %+v", tc.query, r)
		}
		if tc.action != "" && len(r.Entries) > 0 && r.Entries[0]["action"] != tc.action {
			t.Errorf("wrong action for %s", tc.query)
		}
	}
}

func TestPrivateAndTornAudit(t *testing.T) {
	l := tempAudit(t)
	if err := os.WriteFile(l.path, []byte("{\"action\":\"ok\",\"detail\":{\"client_secret\":\"fixture-old\"}}\n{\"torn\":"), 0600); err != nil {
		t.Fatal(err)
	}
	l.record("local.prefs", "https://demo.invalid/?access_token=fixture-url", "error", "upstream Bearer fixture-header", map[string]any{"items": []any{map[string]any{"apiKey": "fixture-key", "label": "office"}}})
	raw, err := os.ReadFile(l.path)
	if err != nil || strings.Contains(strings.ReplaceAll(string(raw), "fixture-old", ""), "fixture-") {
		t.Fatal("unsanitised record")
	}
	entries := l.read(10)
	encoded, _ := json.Marshal(entries)
	if len(entries) != 2 || strings.Contains(string(encoded), "fixture-") || !strings.Contains(string(encoded), "office") {
		t.Fatal("expected two private entries")
	}
}

func TestRotationAndClear(t *testing.T) {
	l := tempAudit(t)
	if err := os.WriteFile(l.path, []byte(strings.Repeat("x", 1024*1024)+"\n{\"action\":\"previous\"}\n"), 0600); err != nil {
		t.Fatal(err)
	}
	l.record("new", "", "ok", "", nil)
	if _, err := os.Stat(l.path + ".1"); err != nil {
		t.Fatal(err)
	}
	if rows := l.read(2); len(rows) != 2 || rows[0]["action"] != "new" || rows[1]["action"] != "previous" {
		t.Fatal("history lost after rotation")
	}
	l.clear()
	if len(l.read(10)) != 0 {
		t.Fatal("old page after clearing")
	}
}

func TestOnlyPanelCanClearAndRetainReceipt(t *testing.T) {
	l := tempAudit(t)
	l.record("panel.settings", "", "ok", "", nil)
	a := &app{audit: l}
	req := httptest.NewRequest("DELETE", "/api/log", nil)
	w := httptest.NewRecorder()
	a.api(w, req)
	if w.Code != 403 || len(l.read(10)) != 1 {
		t.Fatalf("unguarded clear %d", w.Code)
	}
	req.Header.Set("X-Panel", "1")
	w = httptest.NewRecorder()
	a.api(w, req)
	if w.Code != 200 || !strings.Contains(w.Body.String(), "\"removed\":1") {
		t.Fatalf("wrong receipt %s", w.Body.String())
	}
	rows := l.read(10)
	if len(rows) != 1 || rows[0]["action"] != "log.clear" {
		t.Fatalf("missing clear record: %v", rows)
	}
}
