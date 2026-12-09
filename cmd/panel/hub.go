package main

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"
)

// 代码托管 + MCP 中枢.
//
// Same files, same shapes as the Python build: hub.json holds the accounts
// (bindings) and the profiles that group them; the MCP tokens live in mcp.json.
// Both engines can read the same directory, so switching between them does not
// lose the accounts you already configured.

type hubKind struct {
	ID             string `json:"id"`
	Label          string `json:"label"`
	URL            string `json:"url"`
	CredentialHint string `json:"credentialHint"`
	Note           string `json:"note"`
}

var hubKinds = []hubKind{
	{ID: "github", Label: "GitHub", URL: "https://api.githubcopilot.com/mcp/",
		CredentialHint: "GitHub PAT（细粒度或经典），至少要有读取权限",
		Note:           "支持 X-MCP-Readonly / X-MCP-Toolsets / X-MCP-Exclude-Tools 收窄"},
	{ID: "cloudflare", Label: "Cloudflare", URL: "https://mcp.cloudflare.com/mcp",
		CredentialHint: "Cloudflare API Token", Note: "按 zone 授权；写入权限请单独发一个 token"},
	{ID: "gitee", Label: "Gitee", URL: "https://api.gitee.com/mcp",
		CredentialHint: "Gitee 私人令牌（设置 → 私人令牌）",
		Note:           "官方 Remote MCP；「只读」由中枢在本地拦写工具"},
	{ID: "generic", Label: "其他 MCP 服务", URL: "",
		CredentialHint: "上游要求的 Bearer 令牌，没有就留空",
		Note:           "任何返回 JSON 的 streamable HTTP 上游"},
}

type binding struct {
	ID           string   `json:"id"`
	Kind         string   `json:"kind"`
	Label        string   `json:"label"`
	URL          string   `json:"url"`
	Readonly     bool     `json:"readonly"`
	Credential   string   `json:"credential"`
	Toolsets     []string `json:"toolsets"`
	ExcludeTools []string `json:"excludeTools"`
	Created      string   `json:"created"`
	Updated      string   `json:"updated"`
}

type profile struct {
	ID       string   `json:"id"`
	Label    string   `json:"label"`
	Readonly bool     `json:"readonly"`
	Bindings []string `json:"bindings"`
	Tools    []string `json:"tools"`
	Created  string   `json:"created"`
	Updated  string   `json:"updated"`
}

type hubStore struct {
	mu       sync.Mutex
	path     string
	Bindings []binding `json:"bindings"`
	Profiles []profile `json:"profiles"`
}

var identOK = regexp.MustCompile(`^[a-z0-9][a-z0-9._-]{0,39}$`)

func newHub() *hubStore {
	store := &hubStore{path: appDataPath("hub.json")}
	raw, err := os.ReadFile(store.path)
	if err == nil {
		json.Unmarshal(raw, store)
	}
	return store
}

func (s *hubStore) save() {
	// Same envelope the Python store writes, so both engines read the same file.
	body, _ := json.MarshalIndent(map[string]any{
		"version": 1, "bindings": s.Bindings, "profiles": s.Profiles,
	}, "", "  ")
	os.WriteFile(s.path, append(body, '\n'), 0o600)
}

func stamp() string { return time.Now().Format("2006-01-02T15:04:05") }

func slug(value, fallback string) string {
	clean := strings.ToLower(strings.TrimSpace(value))
	var out strings.Builder
	for _, char := range clean {
		switch {
		case char >= 'a' && char <= 'z', char >= '0' && char <= '9', char == '-', char == '_', char == '.':
			out.WriteRune(char)
		default:
			out.WriteRune('-')
		}
	}
	text := strings.Trim(out.String(), "-")
	if text == "" {
		return fallback
	}
	if len(text) > 40 {
		text = text[:40]
	}
	return text
}

func randomID(prefix string) string {
	buffer := make([]byte, 6)
	rand.Read(buffer)
	return prefix + hex.EncodeToString(buffer)
}

func kindKnown(id string) bool {
	for _, kind := range hubKinds {
		if kind.ID == id {
			return true
		}
	}
	return false
}

func defaultURL(kind string) string {
	for _, item := range hubKinds {
		if item.ID == kind {
			return item.URL
		}
	}
	return ""
}

func (s *hubStore) publicBinding(item binding) map[string]any {
	tail := ""
	if len(item.Credential) >= 4 {
		tail = item.Credential[len(item.Credential)-4:]
	}
	return map[string]any{
		"id": item.ID, "kind": item.Kind, "label": item.Label, "url": item.URL,
		"readonly": item.Readonly, "toolsets": item.Toolsets,
		"excludeTools": item.ExcludeTools, "credentialSet": item.Credential != "",
		"credentialTail": tail, "authType": "bearer", "auth": map[string]any{"type": "bearer"},
		"created": item.Created, "updated": item.Updated,
	}
}

func (s *hubStore) saveBinding(body map[string]any) (map[string]any, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	id := strings.TrimSpace(text(body["id"]))
	kind := textOr(body["kind"], "generic")
	if !kindKnown(kind) {
		return nil, newCPErr("未知的服务类型："+kind, "bad_request", 400, "")
	}
	label := strings.TrimSpace(text(body["label"]))
	url := strings.TrimSpace(text(body["url"]))
	if url == "" {
		url = defaultURL(kind)
	}
	if url == "" {
		return nil, newCPErr("远程地址不能为空", "bad_request", 400, "")
	}
	if label == "" {
		label = strings.TrimSpace(text(body["id"]))
	}
	if label == "" {
		label = kind
	}
	if len(label) > 48 {
		label = label[:48]
	}
	if id == "" {
		id = slug(label, kind)
	}
	if !identOK.MatchString(id) {
		return nil, newCPErr("标识只能用小写字母、数字、点、下划线和连字符", "bad_request", 400, "")
	}
	// OAuth is a browser flow with its own state machine; the Go engine only does
	// bearer credentials for now. Saying so is better than storing an empty secret
	// and failing later with "401 from upstream".
	if auth, ok := body["auth"].(map[string]any); ok {
		if text(auth["type"]) == "oauth" {
			return nil, newCPErr("Go 引擎暂不支持 OAuth 授权，请改用访问令牌（PAT）",
				"not_implemented", 501, "GitHub: Settings → Developer settings → Personal access tokens")
		}
	}
	credential := strings.TrimSpace(text(body["credential"]))
	if len(credential) > 4096 {
		return nil, newCPErr("凭据过长", "bad_request", 400, "")
	}

	index := -1
	for position, item := range s.Bindings {
		if item.ID == id {
			index = position
		}
	}
	if index >= 0 {
		if credential == "" {
			credential = s.Bindings[index].Credential // keep the stored secret
		}
		s.Bindings[index].Kind = kind
		s.Bindings[index].Label = label
		s.Bindings[index].URL = url
		s.Bindings[index].Readonly = truthy(body["readonly"])
		s.Bindings[index].Credential = credential
		s.Bindings[index].Toolsets = toStrings(body["toolsets"])
		s.Bindings[index].ExcludeTools = toStrings(body["excludeTools"])
		s.Bindings[index].Updated = stamp()
		s.save()
		return s.publicBinding(s.Bindings[index]), nil
	}

	entry := binding{
		ID: id, Kind: kind, Label: label, URL: url,
		Readonly: truthy(body["readonly"]), Credential: credential,
		Toolsets: toStrings(body["toolsets"]), ExcludeTools: toStrings(body["excludeTools"]),
		Created: stamp(), Updated: stamp(),
	}
	s.Bindings = append(s.Bindings, entry)
	s.save()
	return s.publicBinding(entry), nil
}

func (s *hubStore) removeBinding(id string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	before := len(s.Bindings)
	kept := s.Bindings[:0]
	for _, item := range s.Bindings {
		if item.ID != id {
			kept = append(kept, item)
		}
	}
	s.Bindings = kept
	if len(s.Bindings) == before {
		return false
	}
	// A profile that pointed at it would silently serve nothing.
	for index := range s.Profiles {
		filtered := []string{}
		for _, bound := range s.Profiles[index].Bindings {
			if bound != id {
				filtered = append(filtered, bound)
			}
		}
		s.Profiles[index].Bindings = filtered
	}
	s.save()
	return true
}

func (s *hubStore) saveProfile(body map[string]any) (map[string]any, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	label := strings.TrimSpace(text(body["label"]))
	id := strings.TrimSpace(text(body["id"]))
	if label == "" {
		return nil, newCPErr("Profile 名称不能为空", "bad_request", 400, "")
	}
	if id == "" {
		id = slug(label, "profile")
	}
	if !identOK.MatchString(id) {
		return nil, newCPErr("标识只能用小写字母、数字、点、下划线和连字符", "bad_request", 400, "")
	}
	known := map[string]bool{}
	for _, item := range s.Bindings {
		known[item.ID] = true
	}
	bound := []string{}
	for _, ref := range toStrings(body["bindings"]) {
		if !known[ref] {
			return nil, newCPErr("没有名为 "+ref+" 的账号", "bad_request", 400, "")
		}
		bound = append(bound, ref)
	}
	if len(bound) == 0 {
		return nil, newCPErr("至少选择一个账号", "bad_request", 400, "")
	}

	entry := profile{ID: id, Label: label, Readonly: truthy(body["readonly"]),
		Bindings: bound, Tools: []string{}, Created: stamp(), Updated: stamp()}
	for position, item := range s.Profiles {
		if item.ID == id {
			entry.Created = item.Created
			s.Profiles[position] = entry
			s.save()
			return map[string]any{"id": entry.ID, "label": entry.Label,
				"readonly": entry.Readonly, "bindings": entry.Bindings,
				"tools": entry.Tools}, nil
		}
	}
	s.Profiles = append(s.Profiles, entry)
	s.save()
	return map[string]any{"id": entry.ID, "label": entry.Label,
		"readonly": entry.Readonly, "bindings": entry.Bindings, "tools": entry.Tools}, nil
}

func (s *hubStore) removeProfile(id string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	before := len(s.Profiles)
	kept := s.Profiles[:0]
	for _, item := range s.Profiles {
		if item.ID != id {
			kept = append(kept, item)
		}
	}
	s.Profiles = kept
	if len(s.Profiles) == before {
		return false
	}
	s.save()
	return true
}

func (s *hubStore) findBinding(id string) (binding, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, item := range s.Bindings {
		if item.ID == id {
			return item, true
		}
	}
	return binding{}, false
}

func (s *hubStore) findProfile(id string) (profile, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, item := range s.Profiles {
		if item.ID == id {
			return item, true
		}
	}
	return profile{}, false
}

func (s *hubStore) publicProfiles() []map[string]any {
	s.mu.Lock()
	defer s.mu.Unlock()
	out := []map[string]any{}
	for _, item := range s.Profiles {
		out = append(out, map[string]any{
			"id": item.ID, "label": item.Label, "readonly": item.Readonly,
			"bindings": item.Bindings, "tools": item.Tools,
		})
	}
	sort.SliceStable(out, func(i, j int) bool {
		return fmt.Sprint(out[i]["label"]) < fmt.Sprint(out[j]["label"])
	})
	return out
}

func (a *app) hubView() map[string]any {
	base := fmt.Sprintf("http://%s:%d", a.host, a.port)
	profiles := []map[string]any{}
	for _, item := range a.hub.publicProfiles() {
		profiles = append(profiles, map[string]any{
			"id": item["id"], "label": item["label"], "readonly": item["readonly"],
			"bindings": item["bindings"], "tools": item["tools"],
			"endpoint": base + "/mcp/p/" + text(item["id"]),
			"path":     "/mcp/p/" + text(item["id"]),
		})
	}
	bindings := []map[string]any{}
	a.hub.mu.Lock()
	for _, item := range a.hub.Bindings {
		bindings = append(bindings, a.hub.publicBinding(item))
	}
	a.hub.mu.Unlock()
	return map[string]any{
		"enabled":  true,
		"kinds":    hubKinds,
		"bindings": bindings,
		"profiles": profiles,
		"path":     a.hub.path,
		"guard":    nil,
		"serveCommand": fmt.Sprintf(
			"tailscale serve --bg --set-path /mcp http://127.0.0.1:%d/mcp", a.port),
	}
}
