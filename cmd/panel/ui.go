package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"net/http"
	"time"
)

func (a *app) routes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/", a.index)
	mux.HandleFunc("/api/health", a.health)
	mux.HandleFunc("/api/app/caps", a.caps)
	mux.HandleFunc("/api/app/shell-token", a.shellToken)
	mux.HandleFunc("/api/tailscale", a.tailscaleStatus)
	return mux
}

func contextWithTimeout(d time.Duration) (context.Context, context.CancelFunc) {
	return context.WithTimeout(context.Background(), d)
}

func newToken() string {
	buffer := make([]byte, 16)
	if _, err := rand.Read(buffer); err != nil {
		return ""
	}
	return hex.EncodeToString(buffer)
}

// indexHTML is the whole product surface of the skeleton on purpose: it answers
// "does this engine start, how fast, and can it read tailscale" and nothing else.
// The real UI arrives with the API port, not before it.
const indexHTML = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tailnet Panel (Go) — 骨架</title>
<style>
  :root { color-scheme: light dark; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center;
         font: 14px/1.6 system-ui, -apple-system, "Segoe UI", sans-serif;
         background: #0f1216; color: #e6e9ef; }
  .card { width: min(560px, 92vw); background: #161b22; border: 1px solid #232a34;
          border-radius: 14px; padding: 26px 28px; box-shadow: 0 12px 40px rgba(0,0,0,.45); }
  h1 { margin: 0 0 4px; font-size: 18px; font-weight: 600; }
  .sub { margin: 0 0 18px; color: #8b949e; font-size: 12.5px; }
  .row { display: flex; justify-content: space-between; gap: 12px; padding: 9px 0;
         border-top: 1px solid #21262d; }
  .row:first-of-type { border-top: 0; }
  .k { color: #8b949e; }
  .v { font-family: ui-monospace, "Cascadia Mono", Consolas, monospace; text-align: right; }
  .ok { color: #3fb950; } .bad { color: #f85149; }
  .note { margin-top: 18px; padding-top: 14px; border-top: 1px solid #21262d;
          color: #8b949e; font-size: 12px; }
  code { background: #0d1117; padding: 1px 5px; border-radius: 4px; }
</style>
</head>
<body>
  <div class="card">
    <h1>Tailnet Panel · Go 骨架</h1>
    <p class="sub">只验证引擎：单进程、单实例、窗口、tailscale 读取。产品功能仍在 Python 版里。</p>
    <div class="row"><span class="k">版本</span><span class="v">%s</span></div>
    <div class="row"><span class="k">运行时</span><span class="v">%s</span></div>
    <div class="row"><span class="k">端口</span><span class="v">%d</span></div>
    <div class="row"><span class="k">进程</span><span class="v">1</span></div>
    <div class="row"><span class="k">tailscale</span><span class="v %s">%s</span></div>
    <div class="row"><span class="k">设备</span><span class="v %s">%s</span></div>
    <p class="note">这是骨架页，不是产品界面。要看真面板，用桌面版
      <code>Tailnet Panel.exe</code>（Python + Edge 窗口）。</p>
  </div>
</body>
</html>`
