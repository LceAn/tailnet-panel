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
| `tailscale status --json` | ✅ 约 200–300 ms，带 15 s 缓存 |
| `/api/health` `/api/app/caps` `/api/app/shell-token` `/api/tailscale` | ✅ |
| 页面 | 一张自检页（服务端渲染数字），不是产品 UI |

## 它不做什么（故意的）

设备编辑、ACL、密钥过期、MCP 中枢、审计、guard、设置页——都还在 Python 版里。
`TailnetPanel.exe`（Python + Edge 窗口）仍是唯一可用的产品，Go 版在端口 8899 上另起，
两者互不干扰（`Local\TailnetPanelGo` 与 `Local\TailnetPanelWindow` 是两个互斥量）。

## 这一块已经证实的一件事

从**窗口进程**（GUI 子系统、没有控制台）里 `exec` 一个控制台程序，如果不加
`CREATE_NO_WINDOW`，`tailscale status` 会以**退出码 5、stdout 为空**结束——看起来
像「Tailscale 没连上」，实际上只是它的控制台被换掉了。加上该标志后同一条命令
200 ms 返回。Python 版里对应的偶发失败，很可能也是同一类问题。

## 下一块

按 `docs/` 里的迁移顺序：只读主链路（status/devices/netcheck）→ 写操作
（prefs/路由/ACL）→ 中枢（hub/token/audit）。每一块过测试才替换，Python 版在旁边
继续可用。
