package main

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"sort"
	"strings"
	"sync"
	"time"
)

// Panel-issued MCP tokens. Hashed on disk with the same sha256 the Python build
// uses, so a token minted by one engine verifies in the other.

const tokenPrefix = "tnpmcp_"

var tokenScopes = []map[string]string{
	{"id": "read", "label": "读取", "desc": "查看状态、设备清单、DNS、访问策略，以及 whois 查询"},
	{"id": "devices:write", "label": "修改设备", "desc": "改名、改标签、批准设备、开关密钥过期、批准路由"},
	{"id": "devices:delete", "label": "移除设备", "desc": "把设备从 tailnet 里删掉，无法撤销"},
	{"id": "policy:write", "label": "修改访问策略", "desc": "写入 ACL 策略文件"},
	{"id": "dns:write", "label": "修改 DNS", "desc": "改 MagicDNS、域名服务器、搜索域"},
}

type tokenEntry struct {
	ID       string   `json:"id"`
	Name     string   `json:"name"`
	Prefix   string   `json:"prefix"`
	Hash     string   `json:"hash"`
	Scopes   []string `json:"scopes"`
	Profile  string   `json:"profile"`
	Created  string   `json:"created"`
	LastUsed string   `json:"lastUsed"`
	Calls    int      `json:"calls"`
}

type tokenStore struct {
	mu     sync.Mutex
	path   string
	Tokens []tokenEntry `json:"tokens"`
}

func hashSecret(secret string) string {
	sum := sha256.Sum256([]byte(secret))
	return hex.EncodeToString(sum[:])
}

func newTokens() *tokenStore {
	store := &tokenStore{path: appDataPath("mcp.json")}
	raw, err := os.ReadFile(store.path)
	if err == nil {
		json.Unmarshal(raw, store)
	}
	return store
}

func (s *tokenStore) save() {
	body, _ := json.MarshalIndent(map[string]any{
		"version": 1, "tokens": s.Tokens,
	}, "", "  ")
	os.WriteFile(s.path, append(body, '\n'), 0o600)
}

func (s *tokenStore) public(item tokenEntry) map[string]any {
	return map[string]any{
		"id": item.ID, "name": item.Name, "prefix": item.Prefix,
		"scopes": item.Scopes, "profile": item.Profile,
		"created": item.Created, "lastUsed": item.LastUsed, "calls": item.Calls,
	}
}

func (s *tokenStore) list() []map[string]any {
	s.mu.Lock()
	defer s.mu.Unlock()
	out := []map[string]any{}
	for _, item := range s.Tokens {
		out = append(out, s.public(item))
	}
	sort.SliceStable(out, func(i, j int) bool {
		return fmt.Sprint(out[i]["created"]) > fmt.Sprint(out[j]["created"])
	})
	return out
}

func (s *tokenStore) create(name string, scopes []string, profile string) (map[string]any, string, error) {
	name = strings.TrimSpace(name)
	if name == "" {
		return nil, "", newCPErr("令牌名称不能为空", "bad_request", 400, "")
	}
	if len(name) > 40 {
		name = name[:40]
	}
	known := map[string]bool{}
	for _, scope := range tokenScopes {
		known[scope["id"]] = true
	}
	wanted := []string{}
	seen := map[string]bool{}
	for _, scope := range scopes {
		if known[scope] && !seen[scope] {
			seen[scope] = true
			wanted = append(wanted, scope)
		}
	}
	if len(wanted) == 0 && strings.TrimSpace(profile) == "" {
		return nil, "", newCPErr("至少选择一个权限，或指定一个 Profile", "bad_request", 400, "")
	}

	buffer := make([]byte, 24)
	rand.Read(buffer)
	secret := tokenPrefix + base64.RawURLEncoding.EncodeToString(buffer)
	entry := tokenEntry{
		ID: randomID("mt_"), Name: name, Prefix: secret[:14], Hash: hashSecret(secret),
		Scopes: []string{}, Profile: strings.TrimSpace(profile),
		Created: stamp(), LastUsed: "", Calls: 0,
	}
	if entry.Profile == "" {
		entry.Scopes = wanted
	}
	s.mu.Lock()
	s.Tokens = append(s.Tokens, entry)
	s.save()
	s.mu.Unlock()
	return s.public(entry), secret, nil
}

func (s *tokenStore) verify(secret string) (tokenEntry, bool) {
	secret = strings.TrimSpace(secret)
	if !strings.HasPrefix(secret, tokenPrefix) {
		return tokenEntry{}, false
	}
	digest := hashSecret(secret)
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, item := range s.Tokens {
		if item.Hash == digest {
			return item, true
		}
	}
	return tokenEntry{}, false
}

func (s *tokenStore) touch(id string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for index := range s.Tokens {
		if s.Tokens[index].ID == id {
			s.Tokens[index].LastUsed = stamp()
			s.Tokens[index].Calls++
			s.save()
			return
		}
	}
}

func (s *tokenStore) revoke(id string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	before := len(s.Tokens)
	kept := s.Tokens[:0]
	for _, item := range s.Tokens {
		if item.ID != id {
			kept = append(kept, item)
		}
	}
	s.Tokens = kept
	if len(s.Tokens) == before {
		return false
	}
	s.save()
	return true
}

func (a *app) mcpView() map[string]any {
	tokens := a.tokens.list()
	base := fmt.Sprintf("http://%s:%d", a.host, a.port)
	return map[string]any{
		"enabled":  true,
		"endpoint": base + "/mcp",
		"path":     a.tokens.path,
		"readonly": false,
		"scopes":   tokenScopes,
		"tools":    []any{},
		"tokens":   tokens,
		"count":    len(tokens),
		"guard":    nil,
		"audit":    true,
		"engine":   "go",
		"toolsUnavailable": "面板内建工具（devices/ACL/DNS）在 Go 引擎里还没接入；" +
			"中枢账号的工具可用。",
	}
}

// jwtStub exists only to keep the JSON-RPC error messages honest about what this
// engine implements today.
func jwtStub() string { return time.Now().Format(time.RFC3339) }
