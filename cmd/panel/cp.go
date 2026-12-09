package main

import (
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"sort"
	"strings"
	"time"
)

// The control-plane half of the panel: everything that is about the tailnet
// rather than about this machine. Same API root, same auth shape (basic auth
// with an empty password), same error vocabulary as the Python build — the SPA
// is shared, so a different shape here would be a second front end.

const apiRoot = "https://api.tailscale.com/api/v2"

type cpErr struct {
	message string
	code    string
	status  int
	hint    string
}

func (e *cpErr) Error() string { return e.message }

func newCPErr(message, code string, status int, hint string) *cpErr {
	return &cpErr{message: message, code: code, status: status, hint: hint}
}

func cpConfigPath() string { return appDataPath("config.json") }

func readCPConfig() map[string]any {
	doc := map[string]any{}
	raw, err := os.ReadFile(cpConfigPath())
	if err != nil {
		return doc
	}
	json.Unmarshal(raw, &doc)
	return doc
}

func writeCPConfig(doc map[string]any) error {
	body, _ := json.MarshalIndent(doc, "", "  ")
	return os.WriteFile(cpConfigPath(), append(body, '\n'), 0o600)
}

func (a *app) cpKey() string {
	if token := strings.TrimSpace(os.Getenv("TAILSCALE_API_KEY")); token != "" {
		return token
	}
	token, _ := readCPConfig()["apiKey"].(string)
	return strings.TrimSpace(token)
}

func maskKey(key string) string {
	if len(key) < 4 {
		return ""
	}
	return key[len(key)-4:]
}

// cpRequest is the single place that talks to api.tailscale.com.
func (a *app) cpRequest(method, path string, body any, contentType string, headers map[string]string) (map[string]any, map[string]string, error) {
	token := a.cpKey()
	if token == "" {
		return nil, nil, newCPErr("未配置 API Key", "no_token", 401,
			"在「账户管理」里粘贴 tskey-api-… 令牌。")
	}

	var reader io.Reader
	if body != nil {
		switch typed := body.(type) {
		case string:
			reader = strings.NewReader(typed)
			if contentType == "" {
				contentType = "application/hujson"
			}
		case []byte:
			reader = strings.NewReader(string(typed))
			if contentType == "" {
				contentType = "application/hujson"
			}
		default:
			encoded, _ := json.Marshal(typed)
			reader = strings.NewReader(string(encoded))
			if contentType == "" {
				contentType = "application/json"
			}
		}
	}

	request, err := http.NewRequest(method, apiRoot+path, reader)
	if err != nil {
		return nil, nil, newCPErr(err.Error(), "api_bad_request", 502, "")
	}
	request.Header.Set("Authorization", "Basic "+
		base64.StdEncoding.EncodeToString([]byte(token+":")))
	request.Header.Set("Accept", "application/json")
	request.Header.Set("User-Agent", "tailnet-panel")
	if contentType != "" && body != nil {
		request.Header.Set("Content-Type", contentType)
	}
	for name, value := range headers {
		if value != "" {
			request.Header.Set(name, value)
		}
	}

	client := &http.Client{Timeout: 20 * time.Second}
	response, err := client.Do(request)
	if err != nil {
		return nil, nil, newCPErr("请求 api.tailscale.com 失败："+err.Error(), "api_unreachable", 502,
			"检查网络与代理设置。")
	}
	defer response.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(response.Body, 4<<20))

	if response.StatusCode >= 400 {
		detail := strings.TrimSpace(string(raw))
		if len(detail) > 500 {
			detail = detail[:500]
		}
		message := detail
		var envelope map[string]any
		if json.Unmarshal(raw, &envelope) == nil {
			if text, ok := envelope["message"].(string); ok && text != "" {
				message = text
			}
		}
		hint := ""
		switch response.StatusCode {
		case 401:
			hint = "令牌无效、已过期或被吊销，重新生成一个。"
		case 403:
			hint = "令牌权限不足：这次操作需要 devices:write / routes:write / dns / policy_file 中的对应一项。"
		case 404:
			hint = "设备不存在或不在这个令牌可管理的 tailnet 内。"
		case 412:
			hint = "这里的东西在你编辑期间被改过了，先重新载入再保存。"
		}
		return nil, nil, newCPErr(message, fmt.Sprintf("api_http_%d", response.StatusCode),
			response.StatusCode, hint)
	}

	respHeaders := map[string]string{}
	for name, values := range response.Header {
		if len(values) > 0 {
			respHeaders[strings.ToLower(name)] = values[0]
		}
	}
	if len(strings.TrimSpace(string(raw))) == 0 {
		return map[string]any{}, respHeaders, nil
	}
	var payload map[string]any
	if err := json.Unmarshal(raw, &payload); err != nil {
		return map[string]any{"raw": string(raw)}, respHeaders, nil
	}
	return payload, respHeaders, nil
}

// ------------------------------------------------------------------- devices

func (a *app) cpDevices(withRoutes bool) (map[string]any, error) {
	payload, _, err := a.cpRequest("GET", "/tailnet/-/devices", nil, "", nil)
	if err != nil {
		return nil, err
	}
	devices := []map[string]any{}
	list, _ := payload["devices"].([]any)
	for _, item := range list {
		doc, _ := item.(map[string]any)
		addresses := []string{}
		if raw, ok := doc["addresses"].([]any); ok {
			for _, address := range raw {
				addresses = append(addresses, fmt.Sprint(address))
			}
		}
		ipv4, ipv6 := "", ""
		for _, address := range addresses {
			if strings.Contains(address, ":") && ipv6 == "" {
				ipv6 = address
			} else if !strings.Contains(address, ":") && ipv4 == "" {
				ipv4 = address
			}
		}
		devices = append(devices, map[string]any{
			"id":                 text(doc["id"]),
			"name":               strings.TrimSuffix(text(doc["name"]), "."),
			"hostname":           text(doc["hostname"]),
			"os":                 text(doc["os"]),
			"ipv4":               ipv4,
			"ipv6":               ipv6,
			"tags":               asList(doc["tags"]),
			"keyExpiryDisabled":  truthy(doc["keyExpiryDisabled"]),
			"expires":            text(doc["expires"]),
			"authorized":         boolOr(doc["authorized"], true),
			"lastSeen":           text(doc["lastSeen"]),
			"created":            text(doc["created"]),
			"clientVersion":      text(doc["clientVersion"]),
			"user":               text(doc["user"]),
			"blocksIncoming":     truthy(doc["blocksIncomingConnections"]),
			"updateAvailable":    truthy(doc["updateAvailable"]),
			"connectedToControl": boolOr(doc["connectedToControl"], true),
			"advertisedRoutes":   []string{},
			"enabledRoutes":      []string{},
			"isExitNode":         false,
		})
	}
	sort.SliceStable(devices, func(i, j int) bool {
		return strings.ToLower(text(devices[i]["hostname"])+text(devices[i]["name"])) <
			strings.ToLower(text(devices[j]["hostname"])+text(devices[j]["name"]))
	})
	return map[string]any{"devices": devices, "count": len(devices)}, nil
}

func (a *app) cpDeviceAction(id, action string, body map[string]any) (map[string]any, error) {
	base := "/device/" + id
	switch action {
	case "name":
		name := strings.TrimSpace(text(body["name"]))
		if name == "" {
			return nil, newCPErr("名称不能为空", "bad_request", 400, "")
		}
		if len(name) > 63 {
			return nil, newCPErr("名称过长（上限 63 字符）", "bad_request", 400, "")
		}
		return a.cp("POST", base+"/name", map[string]any{"name": name}, "", nil)
	case "tags":
		tags := toStrings(body["tags"])
		for _, tag := range tags {
			if !strings.HasPrefix(tag, "tag:") {
				return nil, newCPErr("标签必须以 tag: 开头", "bad_request", 400, "")
			}
		}
		return a.cp("POST", base+"/tags", map[string]any{"tags": tags}, "", nil)
	case "key":
		return a.cp("POST", base+"/key",
			map[string]any{"keyExpiryDisabled": truthy(body["keyExpiryDisabled"])}, "", nil)
	case "routes":
		return a.cp("POST", base+"/routes", map[string]any{
			"routes":      toStrings(body["routes"]),
			"setExitNode": truthy(body["setExitNode"]),
		}, "", nil)
	case "authorized":
		return a.cp("POST", base+"/authorized",
			map[string]any{"authorized": truthy(body["authorized"])}, "", nil)
	}
	return nil, newCPErr("未知操作："+action, "bad_request", 400, "")
}

// ---------------------------------------------------------------------- keys

func (a *app) cpKeys() (map[string]any, error) {
	payload, _, err := a.cpRequest("GET", "/tailnet/-/keys?all=true", nil, "", nil)
	if err != nil {
		return nil, err
	}
	keys := []map[string]any{}
	if list, ok := payload["keys"].([]any); ok {
		for _, item := range list {
			doc, _ := item.(map[string]any)
			keys = append(keys, map[string]any{
				"id": text(doc["id"]), "description": text(doc["description"]),
				"keyType": textOr(doc["keyType"], "auth"), "created": text(doc["created"]),
				"expires": text(doc["expires"]), "expirySeconds": doc["expirySeconds"],
				"scopes": asList(doc["scopes"]), "userId": text(doc["userId"]),
				"revoked": truthy(doc["revoked"]),
			})
		}
	}
	sort.SliceStable(keys, func(i, j int) bool {
		return text(keys[i]["created"]) > text(keys[j]["created"])
	})
	return map[string]any{"keys": keys, "count": len(keys)}, nil
}

func (a *app) cpKeyCreate(body map[string]any) (map[string]any, error) {
	tags := toStrings(body["tags"])
	for _, tag := range tags {
		if !strings.HasPrefix(tag, "tag:") {
			return nil, newCPErr("标签必须以 tag: 开头", "bad_request", 400, "")
		}
	}
	expiry := 7776000
	if raw, ok := body["expirySeconds"].(float64); ok {
		expiry = int(raw)
	}
	switch expiry {
	case 3600, 86400, 604800, 7776000:
	default:
		return nil, newCPErr("有效期只能是 1 小时 / 1 天 / 7 天 / 90 天", "bad_request", 400, "")
	}
	payload := map[string]any{
		"capabilities": map[string]any{
			"devices": map[string]any{
				"create": map[string]any{
					"reusable":      truthy(body["reusable"]),
					"ephemeral":     truthy(body["ephemeral"]),
					"preauthorized": truthy(body["preauthorized"]),
					"tags":          tags,
				},
			},
		},
		"expirySeconds": expiry,
	}
	if description := strings.TrimSpace(text(body["description"])); description != "" {
		if len(description) > 50 {
			description = description[:50]
		}
		payload["description"] = description
	}
	created, _, err := a.cpRequest("POST", "/tailnet/-/keys", payload, "", nil)
	if err != nil {
		return nil, err
	}
	return map[string]any{"ok": true, "key": text(created["key"]), "id": text(created["id"]),
		"expires": text(created["expires"])}, nil
}

// ----------------------------------------------------------------------- acl

const aclAccept = "application/hujson"

func (a *app) cpACL() (map[string]any, error) {
	payload, headers, err := a.cpRequest("GET", "/tailnet/-/acl", nil, "",
		map[string]string{"Accept": aclAccept})
	if err != nil {
		return nil, err
	}
	raw, ok := payload["raw"].(string)
	if !ok {
		encoded, _ := json.MarshalIndent(payload, "", "  ")
		raw = string(encoded)
	}
	tailnet, _ := readCPConfig()["tailnet"].(string)
	return map[string]any{"raw": raw, "etag": headers["etag"], "format": "hujson",
		"tailnet": tailnet}, nil
}

func (a *app) cpACLValidate(textBody string) (map[string]any, error) {
	if strings.TrimSpace(textBody) == "" {
		return nil, newCPErr("策略内容为空", "bad_request", 400, "")
	}
	payload, _, err := a.cpRequest("POST", "/tailnet/-/acl/validate", textBody, aclAccept, nil)
	if err != nil {
		return nil, err
	}
	if message, ok := payload["message"].(string); ok && message != "" {
		return nil, newCPErr(message, "invalid_policy", 400, "策略没有通过校验，未写入任何东西。")
	}
	return map[string]any{"ok": true}, nil
}

func (a *app) cpACLPut(textBody, etag string) (map[string]any, error) {
	if strings.TrimSpace(textBody) == "" {
		return nil, newCPErr("策略内容为空", "bad_request", 400, "")
	}
	if _, err := a.cpACLValidate(textBody); err != nil {
		return nil, err
	}
	headers := map[string]string{"Accept": aclAccept}
	if etag != "" {
		headers["If-Match"] = etag
	}
	payload, resp, err := a.cpRequest("POST", "/tailnet/-/acl", textBody, aclAccept, headers)
	if err != nil {
		return nil, err
	}
	return map[string]any{"ok": true, "etag": resp["etag"], "result": payload}, nil
}

func (a *app) cpACLPreview(textBody, kind, target string) (map[string]any, error) {
	if strings.TrimSpace(textBody) == "" {
		return nil, newCPErr("策略内容为空", "bad_request", 400, "")
	}
	if kind != "user" && kind != "ipport" {
		return nil, newCPErr("type 只能是 user 或 ipport", "bad_request", 400, "")
	}
	path := fmt.Sprintf("/tailnet/-/acl/preview?type=%s&previewFor=%s", kind, target)
	payload, _, err := a.cpRequest("POST", path, textBody, aclAccept, nil)
	if err != nil {
		return nil, err
	}
	return payload, nil
}

// ----------------------------------------------------------------------- dns

func (a *app) cpDNS() (map[string]any, error) {
	nameservers, _, err := a.cpRequest("GET", "/tailnet/-/dns/nameservers", nil, "", nil)
	if err != nil {
		return nil, err
	}
	searchPaths, _, err := a.cpRequest("GET", "/tailnet/-/dns/searchpaths", nil, "", nil)
	if err != nil {
		return nil, err
	}
	preferences, _, err := a.cpRequest("GET", "/tailnet/-/dns/preferences", nil, "", nil)
	if err != nil {
		return nil, err
	}
	return map[string]any{
		"nameservers": asList(nameservers["nameservers"]),
		"searchPaths": asList(searchPaths["searchPaths"]),
		"preferences": preferences,
	}, nil
}

func (a *app) cpDNSSet(sub string, body map[string]any) (map[string]any, error) {
	switch sub {
	case "nameservers":
		return a.cp("POST", "/tailnet/-/dns/nameservers",
			map[string]any{"nameservers": toStrings(body["nameservers"])}, "", nil)
	case "searchpaths":
		return a.cp("POST", "/tailnet/-/dns/searchpaths",
			map[string]any{"searchPaths": toStrings(body["searchPaths"])}, "", nil)
	case "preferences":
		patch := map[string]any{}
		if value, ok := body["magicDNS"]; ok {
			patch["magicDNS"] = truthy(value)
		}
		if len(patch) == 0 {
			return nil, newCPErr("没有可更新的偏好项", "bad_request", 400, "")
		}
		return a.cp("POST", "/tailnet/-/dns/preferences", patch, "", nil)
	}
	return nil, newCPErr("未知 DNS 项："+sub, "bad_request", 400, "")
}

// --------------------------------------------------------------- small views

func (a *app) cpUsers() (map[string]any, error) {
	return a.cp("GET", "/tailnet/-/users", nil, "", nil)
}

func (a *app) cpWebhooks() (map[string]any, error) {
	return a.cp("GET", "/tailnet/-/webhooks", nil, "", nil)
}

func (a *app) cpSettings() (map[string]any, error) {
	return a.cp("GET", "/tailnet/-/settings", nil, "", nil)
}

var writableSettings = map[string]bool{
	"devicesApprovalOn": true, "devicesAutoUpdatesOn": true, "devicesKeyDurationDays": true,
	"httpsEnabled": true, "networkFlowLoggingOn": true, "postureIdentityCollectionOn": true,
	"usersApprovalOn": true,
}

func (a *app) cpSettingsUpdate(patch map[string]any) (map[string]any, error) {
	clean := map[string]any{}
	for key, value := range patch {
		if writableSettings[key] {
			clean[key] = value
		}
	}
	if len(clean) == 0 {
		return nil, newCPErr("没有可写入的设置项", "bad_request", 400, "")
	}
	return a.cp("PATCH", "/tailnet/-/settings", clean, "", nil)
}

func (a *app) cpAccount() map[string]any {
	config := readCPConfig()
	key := a.cpKey()
	tailnet, _ := config["tailnet"].(string)
	return map[string]any{
		"configured": key != "", "tail": maskKey(key), "tailnet": tailnet,
		"demo": false, "readonly": true, "configPath": cpConfigPath(),
	}
}

// installToken proves a token before storing it: a key that cannot list devices
// is not a key the rest of the panel can use.
func (a *app) installToken(token, tailnet string) (map[string]any, error) {
	token = strings.TrimSpace(token)
	if token == "" {
		return nil, newCPErr("令牌不能为空", "bad_request", 400, "")
	}
	if !strings.HasPrefix(token, "tskey-") {
		return nil, newCPErr("这不像一个 Tailscale 令牌（应以 tskey- 开头）", "bad_request", 400, "")
	}
	previous := os.Getenv("TAILSCALE_API_KEY")
	os.Setenv("TAILSCALE_API_KEY", token)
	payload, _, err := a.cpRequest("GET", "/tailnet/-/devices", nil, "", nil)
	if previous == "" {
		os.Unsetenv("TAILSCALE_API_KEY")
	} else {
		os.Setenv("TAILSCALE_API_KEY", previous)
	}
	if err != nil {
		return nil, err
	}
	if _, ok := payload["devices"]; !ok {
		return nil, newCPErr("令牌可用，但返回内容不是设备列表", "api_bad_output", 502, "")
	}
	config := readCPConfig()
	config["apiKey"] = token
	if strings.TrimSpace(tailnet) != "" {
		config["tailnet"] = strings.TrimSpace(tailnet)
	}
	if err := writeCPConfig(config); err != nil {
		return nil, newCPErr("保存令牌失败："+err.Error(), "io_error", 500, "")
	}
	return map[string]any{"ok": true, "account": a.cpAccount(),
		"devices": len(asList(payload["devices"]))}, nil
}

// cp is cpRequest minus the headers, for the calls that only need a body.
func (a *app) cp(method, path string, body any, contentType string, headers map[string]string) (map[string]any, error) {
	payload, _, err := a.cpRequest(method, path, body, contentType, headers)
	return payload, err
}

// ------------------------------------------------------------------- helpers

func text(value any) string {
	if value == nil {
		return ""
	}
	if typed, ok := value.(string); ok {
		return typed
	}
	return fmt.Sprint(value)
}

func textOr(value any, fallback string) string {
	if output := text(value); output != "" {
		return output
	}
	return fallback
}

func asList(value any) []any {
	if items, ok := value.([]any); ok {
		return items
	}
	return []any{}
}

func boolOr(value any, fallback bool) bool {
	if value == nil {
		return fallback
	}
	return truthy(value)
}
