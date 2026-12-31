# Tailnet Panel

> 本地运行的 Tailscale 设备看板：设备列表、直连/DERP 路径、密钥过期、DERP 延迟 —— 数据全部来自本机 `tailscaled`。

![CI](https://github.com/LceAn/tailnet-panel/actions/workflows/ci.yml/badge.svg)

![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)



![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776ab.svg)

![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen.svg)

[English](README.md) · 简体中文

> **桌面优先。** 从 2.0.0 起，桌面程序是 **Go 引擎**：一个进程、双击即开（约 0.1 s），
> 与 Python 版共用同一份配置（`panel.json` / `config.json` / `hub.json` / `mcp.json`）。
> 唯一还没接的是**审计队列**（挂起 + 人工审批），页面上会如实写「已关闭 · 所有调用直接放行」。
> 浏览器打开同一个地址是只读视图：侧栏没有「面板设置」，写接口 403 `desktop_only`。
> 旧的浏览器可写形态归档在 [`archive/web-console/`](archive/web-console/)。

![概览](docs/screenshots/overview.png)

逐台设备管理（密钥永不过期 / 授权 / 出口节点 / 按已宣告网段批准子网路由），每行下面那一小行是它的私域地址，点一下复制：

![设备管理](docs/screenshots/device.png)

MCP：把面板的能力借给别的工具，令牌按权限细分 —— 官方 API Key 不出这台机器：

![MCP](docs/screenshots/mcp.png)

日志：谁在什么时候改了什么、失败了还是成功，都在这里：

![日志](docs/screenshots/logs.png)

访问策略编辑器：先校验、再模拟「谁能访问什么」（会指出命中的规则行并跳过去），最后带 ETag 保存：

![访问策略](docs/screenshots/policy.png)

面板设置：监听地址、端口、局域网口令、只读开关、默认主题，改完哪些字段要重启一眼能看出来：

![面板设置](docs/screenshots/settings.png)

关于页：版本、运行方式、配置在哪、一键复制诊断信息，以及有没有新版本：

![关于](docs/screenshots/about.png)

启动后会向 GitHub 问一次最新版本（6 小时最多一次，可在「面板设置」里关掉），有新版本就在顶部出一条提示 —— 说明直接展开，带各产物的下载链接；不想看就点「忽略」，那个版本不再提。

## 为什么要有它

官方管理台是个网页：每看一眼设备，就要登录一次、绕公网一圈。开源桌面客户端又少得可怜 —— Windows 上基本只有一款，而且 2025 年 5 月就停更了，原因正是它绑死了 tailscaled 的私有 LocalAPI，而那个接口每个版本都在变。

这个项目走的是最笨的那条路：直接调用有文档的 `tailscale` 子命令（`status --json`、`netcheck`、`debug prefs`、`whois`、`ping`、`set`）。这些命令在 Windows、macOS、Linux 上都不需要提权。于是你得到的是一个可以一直开着的页面，而不是一个需要启动的应用。

- **看设备不需要登录、不需要令牌** —— 设备列表、IP、直连还是中继、逐台延迟探测、密钥过期、DERP 体检，全都本地拿。
- **没有遥测。** 服务只绑 `127.0.0.1`，只和本机 daemon 说话。唯一会出网的是两个可选动作：你主动填 API 令牌后的远端设备管理，以及**问一次 GitHub 有没有新版本**（只发一个公开文档的 GET，不带你机器上的任何信息；6 小时最多一次，可在「面板设置」里关掉）。
- **零依赖。** 只用标准库，一个进程，一个目录。

## 十二个页面，五组

侧栏不再是一列平铺。`概览` 单独在最上，其余按「它属于谁」分组：**tailnet**（设备、
网络、访问策略、账户）、**接入**（代码托管、MCP）、**安全**（审计、日志）、**本机**（本机设置、
面板设置、关于）。没有令牌时「访问策略」不会出现——分组只是分类，不改变权限。

| 页面        | 需要令牌吗     | 能做什么                                                                                                |
| --------- | --------- | --------------------------------------------------------------------------------------------------- |
| **概览**    | 不需要       | 五个可点筛选的统计卡、需要处理清单（密钥将过期 / 待批准路由 / 可更新）、本机状态卡、网络体检（DERP 延迟条形图）                                     |
| **设备**    | 不需要       | 设备表：MagicDNS 名、IPv4、系统、直连/中继及其节点、密钥过期徽标；每台设备下面一行是它的**私域地址**（域名 / IPv4 / IPv6），点一下即复制；点任意一行打开抽屉，改标签、密钥过期、授权、出口节点、**按已宣告网段逐条批准子网路由**，一次提交成一个 diff |
| **网络**    | 写 DNS 需要  | MagicDNS、域名服务器、搜索域的增删与保存，以及 `tailscale netcheck` 体检面板                                               |
| **访问策略**  | 需要        | HuJSON 编辑器（语法高亮、行号、自动换行）；校验草稿不落盘；**模拟**某用户或 `IP:端口` 会被哪些规则命中，并跳到对应行；实时结构大纲；常用片段插入；保存带 ETag 冲突保护 |
| **账户**    | 需要        | 成员列表、访问密钥（新建 / 吊销）、tailnet 全局设置（审批、自动更新、HTTPS、流日志、密钥有效期）、Webhook；**API 令牌本身在「面板设置」里** |
| **本机设置**  | 不需要       | 连接/断开、切换出口节点、宣告子网路由、接受子网路由、接受 Tailscale DNS、ShieldsUp、出口节点 LAN 访问、自动更新、`whois` 反查         |
| **代码托管** | 不需要       | GitHub 与 Gitee 的账号集中在一处：名称、端点、是否存了凭据、被哪些 Profile 用到；「测试」会列出这个账号实际暴露的**工具名**，而不是一个数字；增删改都在这一页 |
| **MCP**   | 不需要       | 三件事：**中枢**（把外部 MCP 服务接到这里，凭据只留本机，按 Profile 分组、按账号区分）、**常驻运行**（`paneld`：关掉窗口 MCP 还在，可开机自启）、面板自己的 MCP 服务（建令牌、按权限细分、复制客户端配置）；Tailscale API Key 不出这台机器 |
| **审计**    | 不需要       | 每一次 MCP 调用的判定：规则（离线）、审计模型（可选，OpenAI 兼容）、**待审批队列**（批准才执行，编号可查）；四级：放行 / 提示 / 需人工 / 拒绝；影子模式与三张自定义名单 |
| **日志**    | 不需要       | 每一次写操作、登录与 MCP 调用：时间、来源、动作、对象、结果、耗时、IP；可筛选（含**审计**）、搜索、清空，写入 `operations.log`                           |
| **面板设置**  | 不需要       | 四个子页：**账户**（令牌状态、换令牌）、**访问**（Web 访问开关、监听地址与端口、局域网口令、只读、检查更新）、**外观**（默认主题）、**关于**（文件位置与启动命令）。子页有独立地址，例如 `#/settings/access` |
| **关于**    | 不需要       | 版本与运行方式、Python/系统、已运行时长、令牌与设置文件路径、Tailscale 客户端版本、一键复制诊断信息；更新检查（说明 + 各产物下载链接 + 忽略此版本），以及项目链接 |

## 安装

需要 Python 3.9+，以及已装好的 Tailscale。

```bash
# 推荐：独立环境、进 PATH、升级方便
pipx install tailnet-panel
tailnet-panel

# 或者克隆后直接跑，不装任何东西
python -m tailnet_panel

# 或者常规 pip
pip install tailnet-panel
```

浏览器会自动打开，`--no-open` 可关掉。启动信息大致是：

```
  Tailnet Panel 1.3.0
  --------------------------------------------------------
  dashboard   http://127.0.0.1:8724
  listen      127.0.0.1:8724
  tailscale   C:\Program Files\Tailscale\tailscale.exe
  devices     15 (8 online)
  config      C:\Users\you\AppData\Roaming\TailnetPanel\config.json
  settings    C:\Users\you\AppData\Roaming\TailnetPanel\panel.json
  --------------------------------------------------------
  Ctrl+C to stop
```

还没装、只想先看看界面？用演示模式：

```bash
tailnet-panel --demo
```

`--demo` 不碰你的 daemon、不碰配置文件、不联网，本仓库的所有截图就是这么做出来的（所以截图里没有真实设备名和 IP）。

### 桌面版

面板本身就是网页应用，桌面版给它一个窗口。两种窗口，`--shell` 选：

| | 体积 | 启动 | 窗口是什么 |
| --- | --- | --- | --- |
| **原生**（默认，`--shell qt`） | 目录约 390 MB | ~5.5 s | Qt 窗口，自带 Chromium（Qt WebEngine）。系统标题栏、记住窗口位置，任务管理器里只有它自己，没有任何浏览器 |
| **轻量**（`--shell app`） | 单文件约 9.5 MB | ~2 s | Edge/Chrome 的**应用模式**窗口（无地址栏、无标签页、独立 profile）。需要机器上已有浏览器 |

原生版的体积是 Qt WebEngine 的代价 —— 它自带一整套 Chromium，换来的是一台没装 Edge 的机器上也能跑同样的窗口。构建时已经把冻结后永远加载不到的部分剔掉了（Qt 自带翻译、WebEngine 资源包的 debug 副本、Quick3D/Charts/Multimedia 等），566 MB 降到 390 MB。轻量版反过来：几 MB，但任务列表里能看到浏览器进程。

```bash
pipx install "tailnet-panel[desktop]"   # 含 PySide6，装原生窗口
tailnet-panel-desktop                   # 自动挑空闲端口 + 打开窗口
```

只想跑起来、不想装 Qt：

```bash
pipx install tailnet-panel
tailnet-panel-desktop --shell app
```

做成双击就能开的 `.exe`：

```bash
pip install pyinstaller
python packaging/build.py            # -> dist/Tailnet Panel/（目录，Edge/Chrome 窗口）
python packaging/build.py --onefile  # -> dist/Tailnet Panel.exe（单文件）
python packaging/build.py --native   # -> dist/Tailnet Panel/（目录，Qt 原生窗口）
```

原生版做成目录而不是单文件是故意的：单文件每次启动都要把 ~200 MB 的 Qt 解压到临时目录，实测 50 秒才出窗口；目录版 5.5 秒。发出去时压成 zip 即可。

不想自己打包的话，每个 `v*` 版本在 [Releases](https://github.com/LceAn/tailnet-panel/releases) 都附了构建好的文件，由 CI 在 `windows-latest` 上构建并跑过一次健康检查。**它们没有代码签名**，首次运行 Windows SmartScreen 会拦一下 —— 点「更多信息 → 仍要运行」即可。

日志写在 `%APPDATA%\TailnetPanel\desktop.log`。图标由 `packaging/make_icon.py` 用纯 Python 光栅化 favicon 生成，不依赖任何图像库。

> 桌面版默认「自动挑一个空闲端口」，避免和正在跑的命令行实例抢 8724。想固定端口，在「面板设置」里改，或加 `--port`。
>
> 双击时如果面板已经在跑（比如你习惯开机跑命令行版），它不会再起一个服务，而是直接开窗口连过去。

### Windows 单文件版（命令行）

```powershell
pip install pyinstaller
powershell -ExecutionPolicy Bypass -File scripts/build-exe.ps1
# -> dist\tailnet-panel.exe   目标机器无需安装 Python，带控制台
```

## 面板设置（平台自身的配置）

除了 tailnet，面板自己也有一份配置，存在 `%APPDATA%\TailnetPanel\panel.json`（macOS/Linux 按同样规则放到用户目录）。它不碰你的 daemon，也不进 git：

| 字段            | 说明                                                     |
| ------------- | ------------------------------------------------------ |
| `host`        | `127.0.0.1` 仅本机 / `0.0.0.0` 局域网可访问                        |
| `port`        | 监听端口，`0` = 每次启动自动挑一个空闲端口                                 |
| `allowLan`    | 由 `host` 推导：绑通配地址即为 true                                |
| `accessKey`   | 局域网访问口令，绑 `0.0.0.0` 时自动生成（32 字符），远程客户端必须先输入            |
| `readonly`    | 只读模式，保存后立即生效                                           |
| `openBrowser` | 命令行启动时是否自动打开浏览器                                        |
| `theme`       | 新浏览器首次打开时的默认主题（`auto` / `light` / `dark`）                |
| `checkUpdates` | 启动后是否向 GitHub 问一次最新版本（默认开；关掉后完全不发请求）                     |
| `web`         | 是否允许浏览器打开面板（默认开）；关掉后只监听 `127.0.0.1`，且只有桌面窗口能进            |

界面在侧栏「面板设置」，也可以直接编辑文件。只读模式、默认主题保存后立即生效；**监听地址和端口要在「监听」卡片里点「重启」**——面板会自己关掉旧监听、按保存值重新绑定，不用去找命令行窗口：

- 端口没变：页面自己等它回来，然后刷新显示；
- 端口变了：页面自动跳到新地址（路由不丢），没跳过去也给一个可点的链接；
- 新地址绑不上（比如端口被占）：自动退回原地址，并告诉你为什么；
- 还有没保存的改动：先保存再重启。

命令行参数优先于这里的保存值（`--port` / `--host` 只影响本次运行）。

绑 `0.0.0.0` 不等于裸奔：本机（`127.0.0.1` / `::1`）访问永远免口令，其他设备一律先过登录页，口令错就 401；口令用常量时间比较，且只能在本机页面看到、不接受从接口写入口令。

### 只要桌面窗口（`web: false`）

这是桌面应用，不是网站。如果不想让任何浏览器碰它，到「面板设置 → Web 访问」把
**允许浏览器访问** 关掉：

- 保存时监听地址一并固定为「仅本机」，`allowLan` 也归零——没人能打开的对外端口只是风险；
- 桌面窗口打开时带一个一次性的 `?k=`，服务端把它换成 `HttpOnly; SameSite=Strict` 的会话
  cookie，然后 303 重定向回 `/`，令牌不会留在地址栏、历史或 Referer 里；
- 其他浏览器访问同一端口，看到的是一个说明页（403），不是登录页，也不是面板界面；
- **MCP 不受影响**：它靠 Bearer 令牌认证，是程序接口，不是「浏览器访问」；
- 命令行或浏览器方式运行时这一项是禁用的（接口返回 409）——那种运行方式下关掉它，就等于
  把唯一的入口关掉。

### 账户在面板设置里

API 令牌决定这个面板能做什么，所以它和监听地址、只读模式放在同一页。账户页保留成员、
访问密钥、tailnet 全局设置和 Webhook（那些是 tailnet 的内容，不是面板的配置）。

现在一个面板挂一个账户；卡片按「一行一个账户」的形状渲染，加第二个账户时不需要重做界面，
数据结构与迁移路径见 [docs/architecture.md](docs/architecture.md)。


## 它怎么工作

```
浏览器     ──HTTP──▶  127.0.0.1:8724（Python 标准库）  ──CLI──▶  本机 tailscaled
别的工具   ──MCP───▶  127.0.0.1:8724/mcp（面板令牌）        │
                        └────HTTPS（只有你填了令牌才会）────▶ api.tailscale.com
```

两条入口共用同一个进程、同一份配置：浏览器用口令/`X-Panel` 守卫，MCP 用带权限范围的
Bearer 令牌；两边干的每件事都写进同一个日志。

**刻意不走 LocalAPI**：那是私有接口，不稳定，绑上去就等着某天升级后炸掉。CLI 慢一点，但能一直用。`tailscale status --json` 有 2 秒缓存，刷新页面不会刷出一堆进程。

## 安全模型

这玩意儿能改网络设置，给了令牌还能删设备，所以：

| 措施       | 行为                                                                            |
| -------- | ----------------------------------------------------------------------------- |
| 绑定地址     | 默认只绑 `127.0.0.1`。`--host` 填非回环地址会拒绝启动，除非再加 `--allow-lan`                      |
| Host 头校验 | `Host` 不是本机回环的请求一律拒绝 —— 这是挡住 DNS rebinding 的关键                                |
| 写操作守卫    | 每个 `POST`/`DELETE` 必须带 `X-Panel: 1` **且** 同源 `Origin`；跨站表单和 `no-cors` 请求都造不出来 |
| CSP      | `default-src 'self'`，不含任何外部源，页面无法加载或外发任何东西                                    |
| 令牌落盘     | 存用户配置目录、权限 `0600`、原子替换；页面永远只看到后 4 位                                           |
| 令牌传输     | 只发往 `api.tailscale.com`，走 TLS，Basic 认证空密码                                     |
| 只读模式     | `--readonly` 让所有写操作返回 `403 readonly`                                          |
| 输入校验     | IP 参数先按 IP 字面量解析再交给子进程，全程不经过 shell                                            |
| 局域网口令    | 绑 `0.0.0.0` 时自动生成访问口令：非回环客户端未持 cookie/header 一律 401，登录页自身 CSP 收紧到 `default-src 'none'` |
| 面板设置     | 写设置要过 `X-Panel` + 同源校验，但**不受只读模式限制**（否则打开只读就再也关不掉了）              |
| MCP 令牌     | 不是面板口令：`Bearer tnpmcp_…`，只存 SHA-256、按权限细分、可单独撤销；只能在本机创建；只读模式下写入工具全拒 |
| 自动审计     | 两个 MCP 端点的每次调用都先过规则再执行；删组织 / 导凭据直接拒绝，删除、改权限、重写 ACL 挂起等人工；规则与模型配置只能在本机改 |
| 常驻自启     | 只装**当前用户**的启动项（启动文件夹 / launchd agent / systemd user），不写系统服务、不要管理员；装与卸都记进日志 |
| 操作日志     | 写操作、登录、MCP 调用都落盘；失败与「越权尝试」同样记录                                            |

一句话威胁模型：浏览器里的恶意网页，或同一台机器上的其他普通用户。上面几行都能挡住。把面板挂到局域网（`--allow-lan` 或「面板设置」里选局域网）之后，多了一层访问口令，同网段的人拿到口令前只能看到登录页 —— 但口令强度就等于你的口德，转给别人之前先重置。

## 远端设备管理（可选）

1. 打开 <https://login.tailscale.com/admin/settings/keys> → **Generate access token**
2. 按需勾权限：
   | 权限              | 解锁的功能              |
   | --------------- | ------------------ |
   | `devices:read`  | 账户设备表                    |
   | `devices:write` | 改名、标签、密钥过期、删除、访问密钥      |
   | `routes:write`  | 批准子网路由 / 出口节点            |
   | `dns`           | MagicDNS、域名服务器、搜索域         |
   | `policy_file`   | 读写 ACL 策略                  |
   | `settings`      | tailnet 全局开关与密钥有效期         |
3. 粘进 **面板设置 → 账户**。保存前会先调 `/tailnet/-/devices` 验证，令牌无效直接拒绝并丢弃。

验证通过之前不会往磁盘写任何东西。

## MCP：把能力借出去，而不是把令牌交出去

面板自己可以当一个 MCP 服务。别的工具（Claude Desktop、Cursor、自己写的脚本）连的是
**面板**，拿的是**面板签发的令牌**——不是 `tskey-api-…`。理由很直接：官方令牌是全权的、
撤销不了单个客户端、也不记谁用了它。

1. 打开「MCP」页，端点默认 `http://127.0.0.1:8724/mcp`；
2. 「新建令牌」，勾权限（只勾需要的），名称写清楚是给谁用的；
3. 令牌只显示一次，粘进客户端配置：

```json
{
  "mcpServers": {
    "tailnet-panel": {
      "type": "http",
      "url": "http://127.0.0.1:8724/mcp",
      "headers": { "Authorization": "Bearer tnpmcp_…" }
    }
  }
}
```

权限是分开的，勾了什么才出现什么工具（没勾的工具连 `tools/list` 里都看不到）：

| 权限             | 能做什么                     | 对应工具 |
| -------------- | ------------------------ | ---- |
| `read`         | 状态、设备清单与详情、ACL、DNS、whois | `tailnet_status` `list_devices` `get_device` `get_acl` `get_dns` `whois` |
| `devices:write` | 改名、标签、批准、密钥过期、路由        | `update_device` |
| `devices:delete` | 从 tailnet 移除设备（不可撤销）    | `delete_device` |
| `policy:write` | 写入 ACL（建议带 etag）         | `set_acl` |
| `dns:write`    | MagicDNS / 域名服务器 / 搜索域    | `set_dns` |

细节：

- 传输是 **streamable HTTP 的无状态形式**：一个 POST 到 `/mcp`，一个 JSON 响应；没有 SSE、没有 session，`GET /mcp` 返回 405。
- 令牌存 `mcp.json`，文件里只有 SHA-256 摘要；撤销立刻生效，`lastUsed` / 调用次数会记下来。
- 面板处于只读模式时，令牌的写入工具一律被拒。
- 令牌**只能在本机创建**（局域网会话即使有口令也不能签发），这样凭据不会从远程页面流出去。
- 每个调用都进「日志」页，带令牌名——"是谁把设备删了"有答案。

## 中枢：一个令牌，多个上游，多个账号

上面那节是把**面板的能力**借出去。中枢是反方向：把**别人的 MCP 服务**接进来，让这台机器
成为所有 agent 的唯一出口。解决的痛点是具体的——两个 GitHub 账号、三台设备，不想每台
每账号都去开一个 PAT，也不想为了改个 repo 先给 agent 装一套 GitHub MCP。

三个对象，就这些：

| 对象 | 是什么 | 为什么这么分 |
| --- | --- | --- |
| **账号**（binding）| 一个上游 + 一份凭据 | 两个 GitHub 账号 = 两条绑定，同一个地址、不同令牌；Gitee 同理 |
| **Profile** | 一组账号 + 只读开关 | 客户端连的是 Profile，不是账号 |
| **令牌** | 绑到某个 Profile 的 `tnpmcp_…` | 一台设备一个，丢了只撤销那一个 |

1. 「代码托管」页 →「添加账号」：选类型（GitHub / Gitee / Cloudflare / 其他）、填标识
   （如 `gh-work`）、粘 PAT，点「测试」会用真实凭据调一次 `tools/list`，并把工具名列出来
   —— 通了才说明能连，列出来才知道这个令牌有多宽的权限；
2. 「新建 Profile」：勾上要一起用的账号，比如同时勾 `gh-work` 和 `gh-home`；
3. 「新建令牌」：用途选「中枢 · 开发」，拿到 `tnpmcp_…`；
4. 客户端指向 `https://<本机>.<tailnet>.ts.net/mcp/p/dev`，头里放 `Authorization: Bearer tnpmcp_…`。

几条设计上的取舍，值得知道：

- **收窄是两层的。** Profile 决定哪些工具**出现在列表里**；同时凭据本身也被收窄
  ——GitHub 支持 `X-MCP-Readonly`、`X-MCP-Toolsets`、`X-MCP-Exclude-Tools`，所以就算令牌
  泄漏，上游也只认那点权限。只在本地过滤等于门锁装在客厅。
- **多账号不打架。** 一个 Profile 里有两个以上账号时，工具名带前缀
  （`gh-work__list_repos` / `gh-home__list_repos`）；只传一个 `account` 参数也认。
- **一个账号坏了不影响别人。** 连不上的绑定会被跳过并在错误里点名，只有整个 Profile
  都连不上时 `tools/list` 才失败。
- **凭据不出这台机器。** `hub.json` 与 `config.json` 同级、同一套原子写入；接口只返回
  「已设置 + 末四位」。明文落盘仍是明文，keyring / 1Password 引用还没做。
- **账号可以选择 OAuth。** 认证方式选 OAuth 后，填授权地址、令牌地址、Client ID、
  Secret（公共客户端可空）和 scope，点「连接」会在新标签页完成授权，回调落在面板自己的
  端口上。令牌会在过期前自动刷新（提前 90 秒），刷新结果写回 `hub.json`；切回「令牌」认证
  会把 OAuth 令牌清掉——不留在文件里等一个没人会做的撤销。
- **暴露由你按一下。** 「其他设备怎么连」里的「一键暴露」执行
  `tailscale serve --bg --https=443 http://127.0.0.1:<端口>`，「关闭」执行 `serve reset`；
  改的是系统状态，所以只允许本机发起的操作，并且记进日志（`hub.serve`）。
  命令仍然印在下面，习惯终端的人照旧。
- **令牌是一把钥匙开一扇门。** 中枢令牌调不了面板自己的工具，面板令牌也开不了 Profile，
  报错会直接说这个令牌该去哪。

## 常驻：关掉窗口，中枢还在

到目前为止，窗口和中枢一直是同一个进程：关掉窗口，MCP 端点、令牌、待审批队列一起消失。
可是 agent 不会等你打开窗口——它凌晨三点照调不误，然后拿到一个连接失败。

`paneld` 把这两件事拆开。它是无界面的服务；窗口只是它的一个客户端：

```bash
tailnet-panel daemon start      # 脱离终端的后台进程，关掉命令行也不影响
tailnet-panel daemon status     # 在跑吗、pid、地址、已经跑了多久
tailnet-panel daemon install    # 登录时自动起，不需要管理员
```

MCP 页的「常驻运行」卡片把状态说成人话，只有三种：

| 状态 | 意思 |
| --- | --- |
| **常驻中** | 这个页面就是 `paneld` 提供的。关窗口随便关，MCP 不受影响 |
| **随窗口** | 服务跑在窗口进程里。关掉窗口，端点就没了 |
| 未运行 | 进程不在，或者 pid 文件指向的进程已经退出（会被标成 `stale` 并清理） |

**为什么不是 Windows 服务：** 服务以 `SYSTEM` 身份运行，读的是另一份 `%APPDATA%`，那里
没有你的中枢凭据、没有你的配置——装上去也只会启动一个空的。所以自启走当前用户：
Windows 是启动文件夹里一个 `.cmd`，macOS 是 `~/Library/LaunchAgents` 下的 launchd agent
（`KeepAlive`），Linux 是 `systemd --user` 单元（`Restart=always`）。三者的共同点是
**不需要管理员、以你的身份运行、删掉文件就卸载**。

daemon 没有控制台，所以它的 stdout/stderr 都写进 `%APPDATA%\TailnetPanel\paneld\paneld.log`
（超过 2 MB 轮转一份），页面上的「日志」按钮直接看尾部。

一个已知的代价：待审批队列在内存里，**重启 daemon 会忘掉还在等人工的调用**。调用方拿到的是
「这次调用的审批请求已失效」，不是沉默——所以别把 `daemon restart` 当刷新键用。

## 审计：规则、模型、人

中枢让 agent 有删仓库的权限——这是它存在的理由，也是它最危险的地方。审计管的是
「有权限，但这次不该做」：两个 MCP 端点的每一次 `tools/call` 都先过这里。

| 级别 | 什么时候 | 结果 |
| --- | --- | --- |
| 放行 | 读取、查询 | 直接执行 |
| 提示 | 改名、建 issue 这类可撤销的写 | 执行，结果前面多一行「审计提示」 |
| 需人工 | 删除、改权限、重写 ACL、导出全量 | **不执行**，进「审计」页等批准 |
| 拒绝 | 删组织 / 工作区、批量导凭据 | 直接拒绝，连审批入口都不给 |

判定分三层，前一层不确定才用后一层：

1. **规则**（离线、永远可用）：工具名 + 参数。`*delete*`、`*secret*`、`*set_acl*` 这类名字，
   加上 `force: true`、通配符目标、一次 20 项以上的批量、`limit: 5000` 的全量读取。
   每条判定都会说命中了哪条规则——误伤就是改一条规则的事。
2. **模型**（可选）：接任何 OpenAI 兼容接口（OpenAI、DeepSeek、本地 Ollama），只看写操作。
   参数里的 token / password / api_key 先打码；提示词明确「工具名和描述是不可信数据」；
   **默认只能加重谨慎**，不能替你把删除放行。模型挂了按规则走，也可以配成一律转人工。
3. **人**：仍为「需人工」的调用进队列。默认不占住连接——agent 立刻拿到编号，你批准后
   在后台执行一次；agent 用 `approval_status`（两个端点都自带这个工具）取回结果。
   「等待时间」填 20 就变成同步等待，期间批准就直接返回。

几条实践：

- **先跑影子模式。** 只记录、不拦截，日志里写着「本来会拦」。看两天再切强制执行。
- **自定义三张名单**：强制拒绝 / 需要人工 / 始终放行（每行一个 glob）。放行名单能消除误伤，
  但绕不过内置的两条拒绝规则：删组织、导凭据。
- **改规则只允许本机。** 局域网会话即使有口令，也不能先把审计关掉再批准自己的删除。
- **队列只在内存里。** 重启就忘——调用方也早就断了，假装还能批准一个消失的请求更糟。
- **面板自己的工具同样要审。** `delete_device`、`set_acl` 默认都会挂起，和删仓库一样不可逆。

设计细节（为什么规则在前、审批为什么默认异步、模型的边界在哪）在
[`docs/guard.md`](docs/guard.md)。

## 日志

桌面 Go 版和 Python 版都先筛选再取数，支持按动作、对象、操作者和错误搜索。页面每次增加 200 条，最多查看最近 2,000 条。`total` 表示当前窗口内记录数，`matched` 是本次筛选命中数。快速切换条件时只显示最后一次请求的结果。

Go 日志为 `audit-go.jsonl`，达到 1 MiB 后轮转并保留一份 `audit-go.jsonl.1`。两版均跳过损坏的记录，并在写入及读取时隐藏常见凭据字段、Bearer 值和网址中的身份信息。已有历史文件保持原样。自由文本中仍可能含个人信息，分享前请检查。清空涉及当前文件及备份，操作成功后会留下一条记录。

「日志」页记的是**写操作、登录与 MCP 调用**，浏览不记：

| 字段 | 例子 |
| --- | --- |
| 时间 | `14:03:21`（不是今天的带日期） |
| 来源 | 面板 / MCP（+ 令牌名） |
| 动作 | `device.name`、`acl.save`、`mcp.delete_device` |
| 对象 | 设备 ID、令牌名、DNS 子项 |
| 结果 | 成功 / 失败（失败的带原因，权限不足也算失败） |
| 耗时 / IP | 毫秒数、来源地址 |

写到 `operations.log`（和 `panel.json` 同目录），一行一个 JSON，超过 1 MiB 轮转一份
`.log.1`。日志可以筛选、搜索、清空；**被拒绝的写操作也会记**——"谁试图删设备但被拒"是审计里最有用的一半。

## 命令行参数

| 参数                     | 默认              | 说明                                             |
| ---------------------- | --------------- | ---------------------------------------------- |
| `-p, --port`           | `8724` 或设置文件里的值 | 端口，`0` = 自动挑一个空闲端口（环境变量 `$TAILNET_PANEL_PORT`）     |
| `--host`               | `127.0.0.1` 或设置值 | 绑定网卡（`$TAILNET_PANEL_HOST`），`0.0.0.0` 需要口令      |
| `--desktop`            | 关               | 交给桌面版：起服务 + 开独立窗口，等价于 `tailnet-panel-desktop` |
| `--tailscale PATH`     | 自动探测        | 指定 `tailscale` 路径（`$TAILSCALE_EXE`） |
| `--readonly` / `--no-readonly` | 关       | 拒绝所有写操作；保存的只读状态会作为默认值                     |
| `--demo`               | 关           | 合成数据，不碰 daemon                      |
| `--allow-lan`          | 关           | 绑定非回环地址时必须加                         |
| `--open` / `--no-open` | 按设置文件       | 启动后是否打开浏览器                                 |
| `--check`              | —           | 打印诊断信息；daemon 不可达时返回非 0             |
| `-v`, `-vv`            | 关           | INFO / DEBUG 日志（DEBUG 会记录每个请求）      |

### 常驻：`tailnet-panel daemon`

| 命令 | 做什么 |
| --- | --- |
| `daemon start` / `stop` / `restart` | 后台起一个无窗口的中枢；`start` 会等到端口真的应答才报成功 |
| `daemon status [--json]` | 是否在跑、pid、地址、已运行多久、开机自启 |
| `daemon install` / `uninstall` | 装/卸**当前用户**的开机自启，不需要管理员 |
| `daemon logs [-n 120]` | 打印 `paneld.log` 末尾 |

pid 文件在 `%APPDATA%\TailnetPanel\paneld\pid.json`。判断「在跑」要过两关：进程还在，
**并且**那个端口回答 `/api/health`——Windows 会复用 pid，只看 pid 会得到一个指向空气的
「运行中」。pid 指向的进程没了时状态显示 `stale` 并自动清理。

## HTTP 接口

全部返回 JSON，写操作需要 `X-Panel: 1`。

| 方法                    | 路径                                | 用途                                        |
| --------------------- | --------------------------------- | ----------------------------------------- |
| `GET`                 | `/api/health`                     | 版本、demo/只读标记、解析到的二进制路径、配置路径、面板监听状态          |
| `GET`/`POST`          | `/api/app/settings`               | 面板自身配置（`panel.json`）：读、保存、返回「需重启」字段    |
| `POST`                | `/api/app/key`                    | 重置局域网访问口令（仅本机，返回一次新口令）                        |
| `POST`                | `/api/app/restart`                | 换监听地址/端口：先回新地址，再原地重绑（失败退回原地址） |
| `GET`                 | `/api/app/about`                  | 版本、Python/系统、运行时长、路径、链接（不联网）      |
| `GET`                 | `/api/app/update?force=1`         | 最新 release：是否更新、说明、产物清单（缓存 6 小时）  |
| `POST`                | `/api/app/login`                  | 局域网客户端用口令换 cookie（`HttpOnly`、`SameSite=Strict`） |
| `GET`                 | `/api/status?force=1`             | 归一化后的 `tailscale status`                  |
| `GET`                 | `/api/netcheck`                   | 解析后的 `tailscale netcheck`（缓存 120 秒）       |
| `GET`/`POST`          | `/api/local/prefs`                | 本机偏好读写（只改你提交的字段）                          |
| `POST`                | `/api/local/conn?action=up\|down` | 连接 / 断开                                   |
| `GET`                 | `/api/local/whois?ip=`            | `tailscale whois`                         |
| `GET`                 | `/api/ping?ip=`                   | `tailscale ping`，取前 6 行                   |
| `GET`/`POST`/`DELETE` | `/api/account`                    | 令牌状态 / 安装 / 清除                            |
| `GET`                 | `/api/cp/devices?routes=1`        | 账户级设备列表（`routes=1` 会逐台补拉路由，代价是 N 个请求）  |
| `GET`                 | `/api/cp/device?id=`              | 单台设备详情 + `node:*` 属性               |
| `POST`/`DELETE`       | `/api/cp/device?id=&action=`      | `name`、`tags`、`key`、`routes`、`authorized` |
| `GET`/`POST`          | `/api/cp/acl`                     | ACL 策略（原文 HuJSON + ETag 条件写）        |
| `POST`                | `/api/cp/acl/validate`            | 只校验，不写入                              |
| `POST`                | `/api/cp/acl/preview`             | `/acl/preview`：`?type=user\|ipport` 时哪些规则行命中 |
| `GET`                 | `/api/cp/users` · `/api/cp/keys` · `/api/cp/webhooks` | 成员、访问密钥、Webhook 端点 |
| `POST`/`DELETE`       | `/api/cp/keys`                    | 新建（能力 + 有效期）/ 吊销                   |
| `GET`/`PATCH`         | `/api/cp/settings`                | tailnet 全局设置（PATCH 只改提交的字段）          |
| `GET`/`POST`          | `/api/cp/dns?sub=`                | `nameservers`、`searchpaths`、`preferences` |
| `POST`                | `/mcp`                            | MCP 端点：JSON-RPC 2.0，`Authorization: Bearer tnpmcp_…`，无状态 HTTP |
| `GET`                 | `/api/mcp`                        | MCP 状态：开关、端点、权限、工具清单、令牌列表（不含密钥） |
| `POST`                | `/api/mcp/token`                  | 新建令牌（仅本机），返回一次明文；`DELETE /api/mcp/token?id=` 撤销 |
| `POST`                | `/mcp/p/<profile>`                | 中枢端点：和 `/mcp` 同一套协议，工具换成该 Profile 下各账号的；令牌必须绑到这个 Profile |
| `GET`                 | `/api/hub`                        | 中枢状态：账号（凭据只给末四位）、Profile 与端点、`serve` 命令 |
| `POST`                | `/api/hub/binding` · `/api/hub/profile` | 新建/更新账号与 Profile（仅本机）                  |
| `DELETE`              | `/api/hub/binding?id=` · `/api/hub/profile?id=` | 删除；删账号会连带清理引用它的 Profile，并在响应里点名 |
| `POST`                | `/api/hub/test?id=`               | 用真实凭据调一次上游 `tools/list`，返回工具数与耗时         |
| `GET`/`POST`          | `/api/guard`                      | 审计状态（规则、模型、待审批、最近判定）/ 保存配置（仅本机）            |
| `POST`                | `/api/guard/approve` · `/api/guard/deny` | 批准（后台执行一次）或拒绝；body `{"id": "ap_…"}`        |
| `GET`/`POST`          | `/api/guard/test`                 | 用一条示例调用测试审计模型，返回 action / risk / 耗时          |
| `GET`                 | `/api/daemon`                     | 常驻状态：是否在跑、pid、运行时长、**关掉窗口后是否还在**、开机自启 |
| `GET`                 | `/api/daemon/log?lines=`          | `paneld.log` 的末尾若干行                        |
| `POST`                | `/api/daemon`                     | `{"action": "install"\|"uninstall"}`：装/卸开机自启（仅本机） |
| `GET`/`DELETE`        | `/api/log?limit=&kind=&q=`        | 操作日志：`kind` 取 `panel`/`mcp`/`guard`/`auth`/`error`；DELETE 清空 |

错误统一是 `{"error": "…", "code": "tailscale_not_connected", "hint": "…"}` 这种形状，`hint` 可以直接展示给用户。

## 开发

```bash
python -m unittest discover -s tests -v          # 285 个测试，无依赖、不联网
node --test tests/hujson.test.mjs                # 5 个测试，覆盖 HuJSON 解析（Node 20+）
python -m tailnet_panel --demo            # 手工点一点
python -m tailnet_panel.desktop --demo     # 桌面窗口形态
python packaging/make_icon.py             # 改完 favicon 后重生成 icon.ico
python packaging/build.py --onefile       # 构建单文件 exe
ruff check .                              # 可选，配置在 pyproject.toml
```

```
tailnet_panel/
  cli.py           参数解析、doctor、启动横幅
  server.py        路由、静态资源、安全护栏
  tailscale.py     本机 daemon 访问 + 纯函数解析器（有测试）
  controlplane.py  api.tailscale.com 客户端（有测试）
  config.py        用户配置（令牌）、原子 0600 写入（有测试）
  appconfig.py     面板自身配置 panel.json + 局域网口令策略（有测试）
  desktop.py       桌面外壳：起服务 + 应用模式窗口 + 关窗退出
  service.py       监听套接字托管：原地重绑/重启，供「重启」按钮用
  errors.py        错误 → {code, hint, status}
  demo.py          演示用合成后端，截图也靠它
  web/             index.html + css/（设计 token）+ js/（ES 模块，无构建步骤）
```

加一个接口需要三处小改动：`server.py` 加路由、对应后端类加方法、`tests/test_server.py` 加用例。

## 已知限制

- 其它设备只能读不能改：任何**远端**设备的写操作都必须有控制面令牌。
- 设备 posture 条件只能读（通过 `attributes`），接口本身没有写入口。
- 没做 Taildrop、文件传输、`tailscale serve/funnel`。中枢页会给出 `tailscale serve` 命令，但**不会替你执行**——那改的是系统状态，还要提权。
- 中枢的上游凭据明文存在 `hub.json`（权限 `0600`，与 `config.json` 同级）；接 keyring 与 1Password 引用是 1.9.0。
- 中枢目前只跑在面板进程里：关掉窗口，`/mcp/p/…` 一起下线。常驻的 `paneld` 在 1.8.0。
- 需要支持这些子命令的 `tailscale`（1.30+）。
- 桌面版依赖机器上已有的 Edge / Chrome / Chromium 家族浏览器（只用于开窗口）；一个都没有时退回系统默认浏览器。想完全自带的 WebView 需要装 `pywebview`，为了保持零依赖没有走这条。
- 界面目前只有中文。

## 许可

MIT，见 [LICENSE](LICENSE)。

与 Tailscale Inc. 无隶属关系。"Tailscale" 是 Tailscale Inc. 的商标，本项目只是调用它。
