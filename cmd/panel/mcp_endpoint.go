package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"sort"
	"strings"
	"sync"
	"time"
)

// The MCP endpoint. Stateless JSON-RPC over POST, exactly like the Python build:
// no SSE session, no session id — a tool call is one request and one answer.
//
// What is served: the tools of the upstream accounts grouped by the profile the
// token is bound to. What is not (yet): the panel's own builtin tools.

const mcpProtocol = "2025-06-18"

type upstreamTool struct {
	Name        string         `json:"name"`
	Title       string         `json:"title,omitempty"`
	Description string         `json:"description,omitempty"`
	InputSchema map[string]any `json:"inputSchema,omitempty"`
}

type toolCacheEntry struct {
	at    time.Time
	tools []upstreamTool
}

var (
	toolCacheMu sync.Mutex
	toolCache   = map[string]toolCacheEntry{}
)

func (a *app) mcpEndpoint(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, 405, map[string]any{"error": "只支持 POST", "code": "method_not_allowed"})
		return
	}
	secret := strings.TrimSpace(strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer "))
	if secret == "" {
		secret = r.URL.Query().Get("token")
	}
	entry, ok := a.tokens.verify(secret)
	if !ok {
		writeJSON(w, 401, map[string]any{"error": "令牌无效或已撤销", "code": "unauthorized"})
		return
	}
	a.tokens.touch(entry.ID)

	var request struct {
		JSONRPC string          `json:"jsonrpc"`
		ID      json.RawMessage `json:"id"`
		Method  string          `json:"method"`
		Params  json.RawMessage `json:"params"`
	}
	body, _ := io.ReadAll(io.LimitReader(r.Body, 4<<20))
	if err := json.Unmarshal(body, &request); err != nil {
		writeJSON(w, 200, rpcError(nil, -32700, "解析失败"))
		return
	}
	if request.Method == "" {
		writeJSON(w, 200, rpcError(request.ID, -32600, "不是合法的 JSON-RPC 请求"))
		return
	}

	switch request.Method {
	case "initialize":
		writeJSON(w, 200, rpcResult(request.ID, map[string]any{
			"protocolVersion": mcpProtocol,
			"capabilities":    map[string]any{"tools": map[string]any{"listChanged": false}},
			"serverInfo":      map[string]any{"name": "tailnet-panel", "version": version},
			"instructions":    "Tailnet Panel 中枢：工具来自绑定的上游账号。",
		}))
	case "notifications/initialized", "initialized":
		w.WriteHeader(202)
	case "ping":
		writeJSON(w, 200, rpcResult(request.ID, map[string]any{}))
	case "tools/list":
		tools, err := a.profileTools(entry)
		if err != nil {
			writeJSON(w, 200, rpcError(request.ID, -32603, err.Error()))
			return
		}
		writeJSON(w, 200, rpcResult(request.ID, map[string]any{"tools": tools}))
	case "tools/call":
		a.mcpCall(w, request.ID, entry, request.Params)
	default:
		writeJSON(w, 200, rpcError(request.ID, -32601, "不支持的方法："+request.Method))
	}
}

// profileTools aggregates tools/list across the profile's accounts. With more
// than one account the tool name is prefixed, otherwise two upstreams that both
// expose "list_repos" would collide into one.
func (a *app) profileTools(entry tokenEntry) ([]map[string]any, error) {
	out := []map[string]any{}
	if entry.Profile == "" {
		return out, nil // panel-scope token: builtin tools are not in this engine yet
	}
	prof, ok := a.hub.findProfile(entry.Profile)
	if !ok {
		return out, fmt.Errorf("令牌绑定的 Profile 已被删除")
	}
	multiple := len(prof.Bindings) > 1
	for _, bindingID := range prof.Bindings {
		bound, ok := a.hub.findBinding(bindingID)
		if !ok {
			continue
		}
		tools, err := a.upstreamTools(bound)
		if err != nil {
			continue // one broken account must not hide the others
		}
		for _, tool := range tools {
			name := tool.Name
			if multiple {
				name = bound.ID + "__" + tool.Name
			}
			item := map[string]any{
				"name": name, "description": tool.Description,
				"inputSchema": tool.InputSchema,
			}
			if tool.Title != "" {
				item["title"] = tool.Title
			}
			if item["inputSchema"] == nil {
				item["inputSchema"] = map[string]any{"type": "object", "properties": map[string]any{}}
			}
			out = append(out, item)
		}
	}
	sort.SliceStable(out, func(i, j int) bool {
		return fmt.Sprint(out[i]["name"]) < fmt.Sprint(out[j]["name"])
	})
	return out, nil
}

func (a *app) upstreamTools(bound binding) ([]upstreamTool, error) {
	toolCacheMu.Lock()
	cached, ok := toolCache[bound.ID]
	toolCacheMu.Unlock()
	if ok && time.Since(cached.at) < 5*time.Minute {
		return cached.tools, nil
	}

	payload := map[string]any{"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": map[string]any{}}
	answer, err := a.postRPC(bound, payload)
	if err != nil {
		return nil, err
	}
	result, _ := answer["result"].(map[string]any)
	rawTools, _ := result["tools"].([]any)
	tools := []upstreamTool{}
	for _, item := range rawTools {
		doc, _ := item.(map[string]any)
		if name := text(doc["name"]); name != "" {
			tools = append(tools, upstreamTool{
				Name: name, Title: text(doc["title"]), Description: text(doc["description"]),
				InputSchema: mapOf(doc["inputSchema"]),
			})
		}
	}
	toolCacheMu.Lock()
	toolCache[bound.ID] = toolCacheEntry{at: time.Now(), tools: tools}
	toolCacheMu.Unlock()
	return tools, nil
}

func (a *app) mcpCall(w http.ResponseWriter, id json.RawMessage, entry tokenEntry, params json.RawMessage) {
	var call struct {
		Name      string         `json:"name"`
		Arguments map[string]any `json:"arguments"`
	}
	if err := json.Unmarshal(params, &call); err != nil || call.Name == "" {
		writeJSON(w, 200, rpcError(id, -32602, "缺少工具名"))
		return
	}
	if entry.Profile == "" {
		writeJSON(w, 200, rpcError(id, -32601,
			"Go 引擎还没有内建工具；请用绑定 Profile 的令牌调用中枢账号的工具"))
		return
	}
	prof, ok := a.hub.findProfile(entry.Profile)
	if !ok {
		writeJSON(w, 200, rpcError(id, -32603, "令牌绑定的 Profile 已被删除"))
		return
	}
	multiple := len(prof.Bindings) > 1
	target := ""
	toolName := call.Name
	if multiple {
		if index := strings.Index(call.Name, "__"); index > 0 {
			target = call.Name[:index]
			toolName = call.Name[index+2:]
		}
	}
	if target == "" {
		for _, bindingID := range prof.Bindings {
			bound, ok := a.hub.findBinding(bindingID)
			if !ok {
				continue
			}
			tools, err := a.upstreamTools(bound)
			if err != nil {
				continue
			}
			for _, tool := range tools {
				if tool.Name == toolName {
					target = bindingID
					break
				}
			}
			if target != "" {
				break
			}
		}
	}
	bound, ok := a.hub.findBinding(target)
	if !ok {
		writeJSON(w, 200, rpcError(id, -32601, "没有这个工具："+call.Name))
		return
	}

	a.audit.record("mcp.call", bound.ID+"."+toolName, "ok", "", nil)
	payload := map[string]any{
		"jsonrpc": "2.0", "id": 2, "method": "tools/call",
		"params": map[string]any{"name": toolName, "arguments": call.Arguments},
	}
	answer, err := a.postRPC(bound, payload)
	if err != nil {
		writeJSON(w, 200, rpcError(id, -32603, err.Error()))
		return
	}
	if result, ok := answer["result"]; ok {
		writeJSON(w, 200, rpcResult(id, result))
		return
	}
	if failure, ok := answer["error"]; ok {
		writeJSON(w, 200, rpcError(id, -32603, fmt.Sprint(failure)))
		return
	}
	writeJSON(w, 200, rpcResult(id, map[string]any{}))
}

// postRPC is one JSON-RPC round trip to an upstream. The answer may be plain
// JSON or SSE-framed ("data: {...}") — streamable HTTP allows both.
func (a *app) postRPC(bound binding, payload map[string]any) (map[string]any, error) {
	body, _ := json.Marshal(payload)
	request, err := http.NewRequest("POST", bound.URL, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("Accept", "application/json, text/event-stream")
	if bound.Credential != "" {
		request.Header.Set("Authorization", "Bearer "+bound.Credential)
	}
	if bound.Readonly {
		request.Header.Set("X-MCP-Readonly", "true")
	}
	for _, toolset := range bound.Toolsets {
		request.Header.Add("X-MCP-Toolsets", toolset)
	}
	for _, excluded := range bound.ExcludeTools {
		request.Header.Add("X-MCP-Exclude-Tools", excluded)
	}

	client := &http.Client{Timeout: 30 * time.Second}
	response, err := client.Do(request)
	if err != nil {
		return nil, fmt.Errorf("连不上 %s：%v", bound.URL, err)
	}
	defer response.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(response.Body, 4<<20))
	if response.StatusCode >= 400 {
		return nil, fmt.Errorf("上游返回 %d：%s", response.StatusCode,
			strings.TrimSpace(string(raw))[:min(200, len(raw))])
	}

	payloadText := strings.TrimSpace(string(raw))
	if strings.Contains(payloadText, "data:") {
		for _, line := range strings.Split(payloadText, "\n") {
			line = strings.TrimSpace(line)
			if strings.HasPrefix(line, "data:") {
				payloadText = strings.TrimSpace(strings.TrimPrefix(line, "data:"))
			}
		}
	}
	var answer map[string]any
	if err := json.Unmarshal([]byte(payloadText), &answer); err != nil {
		return nil, fmt.Errorf("上游返回的不是 JSON-RPC")
	}
	return answer, nil
}

func rpcResult(id json.RawMessage, result any) map[string]any {
	return map[string]any{"jsonrpc": "2.0", "id": rawID(id), "result": result}
}

func rpcError(id json.RawMessage, code int, message string) map[string]any {
	return map[string]any{"jsonrpc": "2.0", "id": rawID(id),
		"error": map[string]any{"code": code, "message": message}}
}

func rawID(id json.RawMessage) any {
	if len(id) == 0 {
		return nil
	}
	var value any
	if err := json.Unmarshal(id, &value); err != nil {
		return nil
	}
	return value
}

func mapOf(value any) map[string]any {
	if doc, ok := value.(map[string]any); ok {
		return doc
	}
	return nil
}

func min(a, b int) int {
	if a < b {
		return a
	}
	return b
}
