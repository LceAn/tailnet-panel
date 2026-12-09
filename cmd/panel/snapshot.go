package main

import (
	"encoding/json"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
)

// The raw document is large and loosely typed; only the fields the panel shows
// are named here. Everything else passes through untouched.
type rawPeer struct {
	HostName       string   `json:"HostName"`
	DNSName        string   `json:"DNSName"`
	OS             string   `json:"OS"`
	Online         bool     `json:"Online"`
	Active         bool     `json:"Active"`
	LastSeen       string   `json:"LastSeen"`
	CurAddr        string   `json:"CurAddr"`
	Relay          string   `json:"Relay"`
	RxBytes        int64    `json:"RxBytes"`
	TxBytes        int64    `json:"TxBytes"`
	ExitNode       bool     `json:"ExitNode"`
	ExitNodeOption bool     `json:"ExitNodeOption"`
	Tags           []string `json:"Tags"`
	UserID         int64    `json:"UserID"`
	KeyExpiry      string   `json:"KeyExpiry"`
	Capabilities   []string `json:"Capabilities"`
	TailscaleIPs   []string `json:"TailscaleIPs"`
}

type rawStatus struct {
	Version      string             `json:"Version"`
	BackendState string             `json:"BackendState"`
	Self         rawPeer            `json:"Self"`
	Peer         map[string]rawPeer `json:"Peer"`
	User         map[string]rawUser `json:"User"`
}

type rawUser struct {
	ID          int64  `json:"ID"`
	LoginName   string `json:"LoginName"`
	DisplayName string `json:"DisplayName"`
}

func splitIPs(peer rawPeer) (string, string) {
	v4, v6 := "", ""
	for _, ip := range peer.TailscaleIPs {
		if strings.Contains(ip, ":") {
			if v6 == "" {
				v6 = ip
			}
		} else if v4 == "" {
			v4 = ip
		}
	}
	return v4, v6
}

func userNames(users map[string]rawUser) map[int64]string {
	names := map[int64]string{}
	for _, user := range users {
		if user.ID != 0 {
			name := user.LoginName
			if name == "" {
				name = user.DisplayName
			}
			names[user.ID] = name
		}
	}
	return names
}

func normPeer(peer rawPeer, users map[int64]string) map[string]any {
	v4, v6 := splitIPs(peer)
	os := peer.OS
	if os == "" {
		os = "unknown"
	}
	ssh := false
	for _, capability := range peer.Capabilities {
		if strings.Contains(capability, "cap/ssh") {
			ssh = true
			break
		}
	}
	tags := peer.Tags
	if tags == nil {
		tags = []string{}
	}
	return map[string]any{
		"host":       peer.HostName,
		"dns":        strings.TrimSuffix(peer.DNSName, "."),
		"ipv4":       v4,
		"ipv6":       v6,
		"os":         os,
		"online":     peer.Online,
		"active":     peer.Active,
		"lastSeen":   peer.LastSeen,
		"direct":     peer.CurAddr != "",
		"curAddr":    peer.CurAddr,
		"relay":      peer.Relay,
		"rx":         peer.RxBytes,
		"tx":         peer.TxBytes,
		"exitNode":   peer.ExitNode,
		"exitOption": peer.ExitNodeOption,
		"tags":       tags,
		"user":       users[peer.UserID],
		"ssh":        ssh,
		"keyExpiry":  peer.KeyExpiry,
	}
}

// buildSnapshot mirrors tailnet_panel.tailscale.build_snapshot field for field:
// the SPA is shared, so a different shape here would be a second front end.
func buildSnapshot(raw []byte) (map[string]any, error) {
	var data rawStatus
	if err := json.Unmarshal(raw, &data); err != nil {
		return nil, err
	}
	users := userNames(data.User)

	peers := make([]map[string]any, 0, len(data.Peer))
	for _, peer := range data.Peer {
		peers = append(peers, normPeer(peer, users))
	}
	sort.SliceStable(peers, func(i, j int) bool {
		a, b := peers[i], peers[j]
		if a["online"] != b["online"] {
			return a["online"].(bool)
		}
		if a["active"] != b["active"] {
			return a["active"].(bool)
		}
		return strings.ToLower(a["host"].(string)) < strings.ToLower(b["host"].(string))
	})

	selfDNS := strings.TrimSuffix(data.Self.DNSName, ".")
	tailnet := ""
	if index := strings.Index(selfDNS, "."); index >= 0 {
		tailnet = selfDNS[index+1:]
	}
	selfV4, selfV6 := splitIPs(data.Self)

	return map[string]any{
		"self": map[string]any{
			"host":   data.Self.HostName,
			"dns":    selfDNS,
			"ipv4":   selfV4,
			"ipv6":   selfV6,
			"os":     data.Self.OS,
			"relay":  data.Self.Relay,
			"online": data.Self.Online,
			"user":   users[data.Self.UserID],
		},
		"peers":        peers,
		"tailnet":      tailnet,
		"version":      data.Version,
		"backendState": data.BackendState,
		"generated":    time.Now().Format("2006-01-02 15:04:05"),
	}, nil
}

var derpLine = regexp.MustCompile(`^([\w.-]+):\s*([\d.]+)\s*ms\s*(?:\((.+)\))?`)

// parseNetcheck reads the "Report:" block of `tailscale netcheck` the same way
// the Python parser does, including the field names the page looks up.
func parseNetcheck(text string) map[string]any {
	fields := map[string]string{}
	derp := []map[string]any{}
	inReport := false

	for _, raw := range strings.Split(text, "\n") {
		line := strings.TrimSpace(raw)
		if strings.HasPrefix(line, "Report:") {
			inReport = true
			continue
		}
		if !inReport {
			continue
		}
		if strings.HasPrefix(line, "*") {
			body := strings.TrimSpace(line[1:])
			if index := strings.Index(body, ":"); index >= 0 {
				fields[strings.TrimSpace(body[:index])] = strings.TrimSpace(body[index+1:])
			}
		} else if strings.HasPrefix(line, "-") {
			if match := derpLine.FindStringSubmatch(strings.TrimSpace(line[1:])); match != nil {
				ms, err := strconv.ParseFloat(match[2], 64)
				if err != nil {
					continue
				}
				derp = append(derp, map[string]any{
					"id": match[1], "ms": ms, "region": strings.TrimSpace(match[3]),
				})
			}
		}
	}

	sort.SliceStable(derp, func(i, j int) bool {
		return derp[i]["ms"].(float64) < derp[j]["ms"].(float64)
	})
	keep := []string{"UDP", "IPv4", "IPv6", "MappingVariesByDestIP", "PortMapping",
		"CaptivePortal", "Nearest DERP"}
	out := map[string]string{}
	for _, key := range keep {
		out[key] = fields[key]
	}
	return map[string]any{"fields": out, "derp": derp}
}
