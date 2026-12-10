# Go 骨架（`cmd/panel`）

这是桌面版的 Go 引擎的第一块：**只证明引擎本身**，不碰产品功能。

```bash
go build -trimpath -ldflags "-s -w -H windowsgui" -o "dist/TailnetPanel-go.exe" ./cmd/panel
"dist/TailnetPanel-go.exe"        # 窗口 + 服务，端口 8899
"dist/TailnetPanel-go.exe" --no-window --port 8899   # 只起服务
```

## 它现在做什么

| 能力 | 状态 |
| --- | --- |
| 单实例（命名互斥量） | ✅ 第二次启动只把已有窗口顶到前面 |
| 一个进程（无 bootloader、无解包） | ✅ Task Manager 里只有一条 |
| 窗口（Edge app 模式，独立 profile） | ✅ 与 Python 版同样的启动参数 |
| 服务启动耗时 | ✅ 约 1 ms 进入监听 |
| `tailscale status --json` | ✅ 约 150–300 ms，5 s 缓存 + 失败回退上次快照 |
| `/api/health` `/api/app/caps` `/api/app/shell-token` `/api/status` `/api/netcheck` | ✅ |
| 页面 | ✅ **真前端**（内嵌同一份 SPA）：概览、设备、网络 |
| `/api/local/prefs`（读/写） | ✅ 与 Python 同一套 CLI 标志与校验 |
| `/api/local/whois` | ✅ |
| `/api/log`（读/删） | ✅ 自己的 `audit-go.jsonl` |
| `/api/app/about` | ✅ |
| `/api/cp/*`（设备授权/密钥/路由、ACL、DNS、用户、设置、webhook） | ✅ 与 Python 同一套请求与错误语义 |
| `/api/account`（读/写令牌） | ✅ 写入前先验证能列设备 |
| `/api/hub*`（账号、Profile、测试） | ✅ 与 Python 共用 hub.json |
| `/api/mcp`、`/api/mcp/token` | ✅ 令牌签发/撤销，共用 mcp.json |
| `/mcp`、`/mcp/p/<profile>` | ✅ initialize / tools/list / tools/call（上游代理） |
| 面板内建 MCP 工具（7 个只读 + 4 个写，按令牌作用域过滤） | ✅ 与 Python 同名同参 |
| OAuth 授权、tailscale serve | ⛔ 明确 501 |
| `/api/app/settings`（读/写 panel.json） | ✅ 与 Python 同一套字段与校验 |
| `/api/daemon`（状态 + 开机自启） | ✅ Startup 文件夹脚本；启停仍走命令行 |
| 审计(guard) | ⛔ 501 `not_implemented` |

## 它现在能看的

- **概览**：15 台设备、在线/直连/中继统计、本机卡片、netcheck（UDP/IPv4/IPv6/DERP 延迟）
- **设备**：列表、搜索、在线与直连状态、密钥到期、最后在线
- **网络**：netcheck 解析结果（与 Python 版同一套字段名）

## 它不做什么（故意的）

设备编辑、ACL、密钥过期、MCP 中枢、审计、guard、设置页——都还在 Python 版里。
写操作一律 501，`caps` 也声明 `desktop:false`，所以侧栏不会显示「面板设置」。
`TailnetPanel.exe`（Python + Edge 窗口）仍是唯一可用的产品，Go 版在端口 8899 上另起，
两者互不干扰（`Local\TailnetPanelGo` 与 `Local\TailnetPanelWindow` 是两个互斥量）。

## 这一块已经证实的一件事

从**窗口进程**（GUI 子系统、没有控制台）里 `exec` 一个控制台程序，如果不加
`CREATE_NO_WINDOW`，`tailscale status` 会以**退出码 5、stdout 为空**结束——看起来
像「Tailscale 没连上」，实际上只是它的控制台被换掉了。加上该标志后同一条命令
200 ms 返回。Python 版里对应的偶发失败，很可能也是同一类问题。

## 下一块

写操作（prefs / 路由 / ACL）→ 中枢（hub/token/audit）。每一块过测试才替换，
Python 版在旁边继续可用。
