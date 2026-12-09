package main

import (
	"net/http"
	"strings"
)

// hubAPI handles the 代码托管 surface: accounts (bindings) and the profiles that
// group them. Tokens minted against a profile are what clients actually use.
func (a *app) hubAPI(w http.ResponseWriter, r *http.Request) {
	query := r.URL.Query()
	path := r.URL.Path

	if r.Method == http.MethodDelete {
		id := strings.TrimSpace(query.Get("id"))
		if id == "" {
			writeJSON(w, 400, map[string]any{"error": "缺少 id", "code": "bad_request"})
			return
		}
		switch path {
		case "/api/hub/binding":
			if !a.hub.removeBinding(id) {
				writeJSON(w, 404, map[string]any{"error": "没有这个账号", "code": "not_found"})
				return
			}
			a.audit.record("hub.binding.delete", id, "ok", "", nil)
			writeJSON(w, 200, map[string]any{"ok": true})
		case "/api/hub/profile":
			if !a.hub.removeProfile(id) {
				writeJSON(w, 404, map[string]any{"error": "没有这个 Profile", "code": "not_found"})
				return
			}
			a.audit.record("hub.profile.delete", id, "ok", "", nil)
			writeJSON(w, 200, map[string]any{"ok": true})
		default:
			writeJSON(w, 405, map[string]any{"error": "不支持的方法", "code": "method_not_allowed"})
		}
		return
	}

	if r.Method != http.MethodPost {
		writeJSON(w, 405, map[string]any{"error": "不支持的方法", "code": "method_not_allowed"})
		return
	}
	if r.Header.Get("X-Panel") != "1" {
		writeJSON(w, 403, map[string]any{"error": "缺少 X-Panel 请求头", "code": "missing_header"})
		return
	}

	body, err := readJSONBody(r)
	if err != nil {
		writeJSON(w, 400, map[string]any{"error": "请求体不是 JSON", "code": "bad_request"})
		return
	}

	switch path {
	case "/api/hub/binding":
		entry, err := a.hub.saveBinding(body)
		if err != nil {
			a.audit.record("hub.binding.save", text(body["id"]), "error", err.Error(), nil)
			writeCPError(w, err)
			return
		}
		a.audit.record("hub.binding.save", text(entry["id"]), "ok", "", nil)
		writeJSON(w, 200, map[string]any{"ok": true, "binding": entry})
	case "/api/hub/profile":
		entry, err := a.hub.saveProfile(body)
		if err != nil {
			a.audit.record("hub.profile.save", text(body["id"]), "error", err.Error(), nil)
			writeCPError(w, err)
			return
		}
		a.audit.record("hub.profile.save", text(entry["id"]), "ok", "", nil)
		writeJSON(w, 200, map[string]any{"ok": true, "profile": entry})
	case "/api/hub/test":
		id := strings.TrimSpace(query.Get("id"))
		bound, ok := a.hub.findBinding(id)
		if !ok {
			writeJSON(w, 404, map[string]any{"error": "没有这个账号", "code": "not_found"})
			return
		}
		tools, err := a.upstreamTools(bound)
		if err != nil {
			a.audit.record("hub.test", id, "error", err.Error(), nil)
			writeJSON(w, 502, map[string]any{"error": err.Error(), "code": "upstream_failed",
				"hint": "检查地址与令牌；GitHub 用 api.githubcopilot.com/mcp/"})
			return
		}
		a.audit.record("hub.test", id, "ok", "", map[string]any{"tools": len(tools)})
		writeJSON(w, 200, map[string]any{"ok": true, "tools": tools, "count": len(tools)})
	}
}

// hubServe reports tailscale serve state. The Go engine does not drive `tailscale
// serve` yet, and pretending otherwise would leave a switch that does nothing.
func (a *app) hubServe(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, 200, map[string]any{
			"on": false, "supported": false,
			"error": "Go 引擎暂未接管 tailscale serve；先用命令行：tailscale serve --bg " +
				"/mcp http://127.0.0.1:" + itoa(a.port) + "/mcp",
		})
		return
	}
	writeJSON(w, 501, map[string]any{
		"error": "Go 引擎暂未接管 tailscale serve", "code": "not_implemented",
		"hint": "先在命令行执行：" + a.hubView()["serveCommand"].(string),
	})
}

func itoa(value int) string {
	if value == 0 {
		return "0"
	}
	digits := ""
	for value > 0 {
		digits = string(rune('0'+value%10)) + digits
		value /= 10
	}
	return digits
}

// mcpToken mints and revokes panel tokens.
func (a *app) mcpToken(w http.ResponseWriter, r *http.Request) {
	switch r.Method {
	case http.MethodPost:
		if r.Header.Get("X-Panel") != "1" {
			writeJSON(w, 403, map[string]any{"error": "缺少 X-Panel 请求头", "code": "missing_header"})
			return
		}
		body, err := readJSONBody(r)
		if err != nil {
			writeJSON(w, 400, map[string]any{"error": "请求体不是 JSON", "code": "bad_request"})
			return
		}
		scopes := toStrings(body["scopes"])
		profile := text(body["profile"])
		if profile != "" {
			if _, ok := a.hub.findProfile(profile); !ok {
				writeJSON(w, 400, map[string]any{"error": "没有名为 " + profile + " 的 Profile",
					"code": "bad_request"})
				return
			}
		}
		entry, secret, err := a.tokens.create(text(body["name"]), scopes, profile)
		if err != nil {
			writeCPError(w, err)
			return
		}
		a.audit.record("mcp.token.create", text(entry["name"]), "ok", "",
			map[string]any{"profile": profile, "prefix": entry["prefix"]})
		writeJSON(w, 200, map[string]any{"ok": true, "token": secret, "entry": entry})
	case http.MethodDelete:
		id := r.URL.Query().Get("id")
		if id == "" {
			writeJSON(w, 400, map[string]any{"error": "缺少 id", "code": "bad_request"})
			return
		}
		if !a.tokens.revoke(id) {
			writeJSON(w, 404, map[string]any{"error": "令牌不存在或已撤销", "code": "not_found"})
			return
		}
		a.audit.record("mcp.token.revoke", id, "ok", "", nil)
		writeJSON(w, 200, map[string]any{"ok": true})
	default:
		writeJSON(w, 405, map[string]any{"error": "不支持的方法", "code": "method_not_allowed"})
	}
}
