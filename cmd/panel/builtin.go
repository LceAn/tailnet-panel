package main

import (
	"encoding/json"
	"fmt"
	"strings"
)

// The panel's own MCP tools. Same names, same scopes, same arguments as the
// Python catalogue — an agent configured against one engine works against the
// other.

type builtinTool struct {
	Name        string
	Scope       string
	Title       string
	Description string
	Schema      map[string]any
	Run         func(a *app, args map[string]any) (any, error)
}

func emptySchema() map[string]any {
	return map[string]any{"type": "object", "properties": map[string]any{}}
}

func schema(properties map[string]any, required []string) map[string]any {
	out := map[string]any{"type": "object", "properties": properties}
	if len(required) > 0 {
		out["required"] = required
	}
	return out
}

func builtinTools() []builtinTool {
	return []builtinTool{
		{
			Name: "approval_status", Scope: "read", Title: "查询待审批操作",
			Description: "查看被审计挂起、等待人工决定的操作。",
			Schema:      emptySchema(),
			Run: func(a *app, _ map[string]any) (any, error) {
				return map[string]any{"pending": []any{}, "count": 0,
					"note": "Go 引擎暂未接入审计队列；Python 版的挂起项不在这里"}, nil
			},
		},
		{
			Name: "tailnet_status", Scope: "read", Title: "Tailnet 状态",
			Description: "本机 tailscaled 的当前状态：后端状态、本机节点、所有 peer、在线与直连情况。只读，不访问控制面。",
			Schema:      emptySchema(),
			Run: func(a *app, _ map[string]any) (any, error) {
				body, code := a.snapshotJSON()
				var payload map[string]any
				if err := json.Unmarshal(body, &payload); err != nil {
					return nil, err
				}
				if code != 200 {
					return nil, fmt.Errorf("%v", payload["error"])
				}
				return payload, nil
			},
		},
		{
			Name: "list_devices", Scope: "read", Title: "设备清单",
			Description: "从控制面列出 tailnet 里的所有设备（名称、IPv4/IPv6、操作系统、标签、密钥过期、最后在线）。routes=true 会额外读取每台设备的已批准路由，速度慢一些。",
			Schema: schema(map[string]any{
				"routes": map[string]any{"type": "boolean", "description": "同时读取每台设备的路由"},
			}, nil),
			Run: func(a *app, args map[string]any) (any, error) {
				return a.cpDevices(truthy(args["routes"]))
			},
		},
		{
			Name: "get_device", Scope: "read", Title: "设备详情",
			Description: "单台设备的完整信息：密钥、节点属性、路由与客户端版本。",
			Schema: schema(map[string]any{
				"id": map[string]any{"type": "string", "description": "设备 ID"},
			}, []string{"id"}),
			Run: func(a *app, args map[string]any) (any, error) {
				id := text(args["id"])
				if id == "" {
					return nil, fmt.Errorf("缺少 id")
				}
				return a.cpDeviceDetail(id)
			},
		},
		{
			Name: "update_device", Scope: "devices:write", Title: "修改设备",
			Description: "修改一台设备。action=name（配 name）、tags（配 tags 数组）、authorized（配 authorized）、key（配 keyExpiryDisabled）、routes（配 routes 与 setExitNode）。",
			Schema: schema(map[string]any{
				"id":                map[string]any{"type": "string", "description": "设备 ID"},
				"action":            map[string]any{"type": "string", "enum": []string{"name", "tags", "authorized", "key", "routes"}},
				"name":              map[string]any{"type": "string"},
				"tags":              map[string]any{"type": "array", "items": map[string]any{"type": "string"}},
				"authorized":        map[string]any{"type": "boolean"},
				"keyExpiryDisabled": map[string]any{"type": "boolean"},
				"routes":            map[string]any{"type": "array", "items": map[string]any{"type": "string"}},
				"setExitNode":       map[string]any{"type": "boolean"},
			}, []string{"id", "action"}),
			Run: func(a *app, args map[string]any) (any, error) {
				return a.cpDeviceAction(text(args["id"]), text(args["action"]), args)
			},
		},
		{
			Name: "delete_device", Scope: "devices:delete", Title: "删除设备",
			Description: "把一台设备从 tailnet 移除。不可撤销，设备需要重新登录才能回来。",
			Schema: schema(map[string]any{
				"id": map[string]any{"type": "string", "description": "设备 ID"},
			}, []string{"id"}),
			Run: func(a *app, args map[string]any) (any, error) {
				id := text(args["id"])
				if id == "" {
					return nil, fmt.Errorf("缺少 id")
				}
				payload, err := a.cp("DELETE", "/device/"+id, nil, "", nil)
				if err != nil {
					return nil, err
				}
				return map[string]any{"ok": true, "result": payload}, nil
			},
		},
		{
			Name: "get_acl", Scope: "read", Title: "读取访问策略",
			Description: "当前的 ACL 策略文件原文与 etag。",
			Schema:      emptySchema(),
			Run: func(a *app, _ map[string]any) (any, error) {
				return a.cpACL()
			},
		},
		{
			Name: "set_acl", Scope: "policy:write", Title: "写入访问策略",
			Description: "用 HuJSON 文本整体替换 ACL。建议带上 get_acl 返回的 etag，避免覆盖别人的修改；不带则强制覆盖。",
			Schema: schema(map[string]any{
				"acl":  map[string]any{"type": "string", "description": "完整的 ACL 文本（HuJSON）"},
				"etag": map[string]any{"type": "string", "description": "上次读取时的 etag（可选）"},
			}, []string{"acl"}),
			Run: func(a *app, args map[string]any) (any, error) {
				return a.cpACLPut(text(args["acl"]), text(args["etag"]))
			},
		},
		{
			Name: "get_dns", Scope: "read", Title: "读取 DNS",
			Description: "MagicDNS 开关、域名服务器与搜索域。",
			Schema:      emptySchema(),
			Run: func(a *app, _ map[string]any) (any, error) {
				return a.cpDNS()
			},
		},
		{
			Name: "set_dns", Scope: "dns:write", Title: "修改 DNS",
			Description: "修改 DNS 设置。sub=preferences（配 magicDNS）、nameservers（配 dns 数组）、searchpaths（配 searchPaths 数组）。",
			Schema: schema(map[string]any{
				"sub":  map[string]any{"type": "string", "enum": []string{"preferences", "nameservers", "searchpaths"}},
				"body": map[string]any{"type": "object", "description": "控制面接受的字段"},
			}, []string{"sub", "body"}),
			Run: func(a *app, args map[string]any) (any, error) {
				body, _ := args["body"].(map[string]any)
				return a.cpDNSSet(text(args["sub"]), body)
			},
		},
		{
			Name: "whois", Scope: "read", Title: "查 IP 归属",
			Description: "本机 tailscale whois：一个 IP 属于哪台设备、哪个用户。",
			Schema: schema(map[string]any{
				"ip": map[string]any{"type": "string", "description": "IPv4 或 IPv6"},
			}, []string{"ip"}),
			Run: func(a *app, args map[string]any) (any, error) {
				ip := text(args["ip"])
				if ip == "" {
					return nil, fmt.Errorf("缺少 ip")
				}
				return a.whois(ip)
			},
		},
	}
}

func scopeAllows(scopes []string, needed string) bool {
	for _, scope := range scopes {
		if scope == needed {
			return true
		}
	}
	return false
}

// builtinCatalog lists what this token may see, in the shape tools/list wants.
func builtinCatalog(scopes []string) []map[string]any {
	out := []map[string]any{}
	for _, tool := range builtinTools() {
		if !scopeAllows(scopes, tool.Scope) {
			continue
		}
		entry := map[string]any{
			"name": tool.Name, "title": tool.Title, "description": tool.Description,
			"inputSchema": tool.Schema,
		}
		out = append(out, entry)
	}
	return out
}

func builtinMetadata() []map[string]any {
	out := []map[string]any{}
	for _, tool := range builtinTools() {
		out = append(out, map[string]any{
			"name": tool.Name, "title": tool.Title,
			"description": tool.Description, "scope": tool.Scope,
		})
	}
	return out
}

func dumpToolResult(value any) string {
	body, err := json.MarshalIndent(value, "", "  ")
	if err != nil {
		return fmt.Sprint(value)
	}
	return string(body)
}

func toolResult(value any) map[string]any {
	return map[string]any{"content": []map[string]any{
		{"type": "text", "text": dumpToolResult(value)},
	}}
}

func toolError(message string) map[string]any {
	return map[string]any{"content": []map[string]any{
		{"type": "text", "text": message},
	}, "isError": true}
}

// callBuiltin runs one catalog tool for a panel-scope token.
func (a *app) callBuiltin(entry tokenEntry, name string, args map[string]any) map[string]any {
	for _, tool := range builtinTools() {
		if tool.Name != name {
			continue
		}
		if !scopeAllows(entry.Scopes, tool.Scope) {
			return toolError("这个令牌没有 " + tool.Scope + " 权限")
		}
		value, err := tool.Run(a, args)
		if err != nil {
			a.audit.record("mcp.tool."+name, name, "error", err.Error(), nil)
			return toolError(strings.TrimSpace(err.Error()))
		}
		a.audit.record("mcp.tool."+name, name, "ok", "", nil)
		return toolResult(value)
	}
	return toolError("没有这个工具：" + name)
}
