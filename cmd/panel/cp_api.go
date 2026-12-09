package main

import (
	"encoding/json"
	"io"
	"net/http"
)

// cpAPI dispatches the control-plane surface. Reads first, then the writes that
// the four pages actually perform; anything else answers 405 rather than
// pretending the call worked.
func (a *app) cpAPI(w http.ResponseWriter, r *http.Request) {
	query := r.URL.Query()
	path := r.URL.Path

	if r.Method == http.MethodGet {
		var (
			payload any
			err     error
		)
		switch path {
		case "/api/cp/devices":
			payload, err = a.cpDevices(query.Get("routes") == "1")
		case "/api/cp/device":
			id := query.Get("id")
			if id == "" {
				writeJSON(w, 400, map[string]any{"error": "缺少 id", "code": "bad_request"})
				return
			}
			payload, err = a.cpDeviceDetail(id)
		case "/api/cp/acl":
			payload, err = a.cpACL()
		case "/api/cp/keys":
			payload, err = a.cpKeys()
		case "/api/cp/dns":
			payload, err = a.cpDNS()
		case "/api/cp/users":
			payload, err = a.cpUsers()
		case "/api/cp/settings":
			payload, err = a.cpSettings()
		case "/api/cp/webhooks":
			payload, err = a.cpWebhooks()
		}
		if err != nil {
			writeCPError(w, err)
			return
		}
		writeJSON(w, 200, payload)
		return
	}

	body, err := readJSONBody(r)
	if err != nil && r.Method != http.MethodDelete {
		writeJSON(w, 400, map[string]any{"error": "请求体不是 JSON", "code": "bad_request"})
		return
	}

	switch r.Method {
	case http.MethodPost:
		switch path {
		case "/api/cp/device":
			id, action := query.Get("id"), query.Get("action")
			if id == "" || action == "" {
				writeJSON(w, 400, map[string]any{"error": "缺少 id 或 action", "code": "bad_request"})
				return
			}
			result, err := a.cpDeviceAction(id, action, body)
			if err != nil {
				a.audit.record("device."+action, id, "error", err.Error(), nil)
				writeCPError(w, err)
				return
			}
			a.audit.record("device."+action, id, "ok", "", body)
			writeJSON(w, 200, result)
		case "/api/cp/acl":
			result, err := a.cpACLPut(text(body["acl"]), text(body["etag"]))
			if err != nil {
				a.audit.record("acl.save", "策略文件", "error", err.Error(), nil)
				writeCPError(w, err)
				return
			}
			a.audit.record("acl.save", "策略文件", "ok", "", map[string]any{"bytes": len(text(body["acl"]))})
			writeJSON(w, 200, result)
		case "/api/cp/acl/validate":
			result, err := a.cpACLValidate(text(body["acl"]))
			if err != nil {
				writeCPError(w, err)
				return
			}
			writeJSON(w, 200, result)
		case "/api/cp/acl/preview":
			kind := textOr(body["type"], "user")
			result, err := a.cpACLPreview(text(body["acl"]), kind, text(body["previewFor"]))
			if err != nil {
				writeCPError(w, err)
				return
			}
			writeJSON(w, 200, result)
		case "/api/cp/keys":
			result, err := a.cpKeyCreate(body)
			if err != nil {
				a.audit.record("key.create", "认证密钥", "error", err.Error(), nil)
				writeCPError(w, err)
				return
			}
			a.audit.record("key.create", "认证密钥", "ok", "", nil)
			writeJSON(w, 200, result)
		case "/api/cp/dns":
			sub := query.Get("sub")
			result, err := a.cpDNSSet(sub, body)
			if err != nil {
				a.audit.record("dns."+textOr(sub, "preferences"), "DNS", "error", err.Error(), nil)
				writeCPError(w, err)
				return
			}
			a.audit.record("dns."+textOr(sub, "preferences"), "DNS", "ok", "", nil)
			writeJSON(w, 200, result)
		default:
			writeJSON(w, 405, map[string]any{"error": "不支持的方法", "code": "method_not_allowed"})
		}
	case http.MethodPatch:
		if path != "/api/cp/settings" {
			writeJSON(w, 405, map[string]any{"error": "不支持的方法", "code": "method_not_allowed"})
			return
		}
		result, err := a.cpSettingsUpdate(body)
		if err != nil {
			a.audit.record("tailnet.settings", "tailnet 设置", "error", err.Error(), nil)
			writeCPError(w, err)
			return
		}
		a.audit.record("tailnet.settings", "tailnet 设置", "ok", "", body)
		writeJSON(w, 200, result)
	case http.MethodDelete:
		if path != "/api/cp/keys" {
			writeJSON(w, 405, map[string]any{"error": "不支持的方法", "code": "method_not_allowed"})
			return
		}
		id := query.Get("id")
		if id == "" {
			writeJSON(w, 400, map[string]any{"error": "缺少 id", "code": "bad_request"})
			return
		}
		result, _, err := a.cpRequest("DELETE", "/tailnet/-/keys/"+id, nil, "", nil)
		if err != nil {
			a.audit.record("key.delete", id, "error", err.Error(), nil)
			writeCPError(w, err)
			return
		}
		a.audit.record("key.delete", id, "ok", "", nil)
		writeJSON(w, 200, map[string]any{"ok": true, "result": result})
	default:
		writeJSON(w, 405, map[string]any{"error": "不支持的方法", "code": "method_not_allowed"})
	}
}

func (a *app) cpDeviceDetail(id string) (map[string]any, error) {
	info, _, err := a.cpRequest("GET", "/device/"+id, nil, "", nil)
	if err != nil {
		return nil, err
	}
	routes, _, err := a.cpRequest("GET", "/device/"+id+"/routes", nil, "", nil)
	if err == nil {
		for key, value := range routes {
			info[key] = value
		}
	}
	attrs, _, err := a.cpRequest("GET", "/device/"+id+"/attributes", nil, "", nil)
	if err == nil {
		for key, value := range attrs {
			info[key] = value
		}
	}
	return info, nil
}

func readJSONBody(r *http.Request) (map[string]any, error) {
	var out map[string]any
	if r.Body == nil {
		return map[string]any{}, nil
	}
	raw, err := io.ReadAll(io.LimitReader(r.Body, 4<<20))
	if err != nil {
		return nil, err
	}
	if len(raw) == 0 {
		return map[string]any{}, nil
	}
	if err := json.Unmarshal(raw, &out); err != nil {
		return nil, err
	}
	return out, nil
}

func writeCPError(w http.ResponseWriter, err error) {
	if typed, ok := err.(*cpErr); ok {
		payload := map[string]any{"error": typed.message, "code": typed.code}
		if typed.hint != "" {
			payload["hint"] = typed.hint
		}
		writeJSON(w, typed.status, payload)
		return
	}
	writeJSON(w, 502, map[string]any{"error": err.Error(), "code": "api_error"})
}
