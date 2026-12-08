# 中枢设计：一个凭据中枢，而不是第二个 MCP 服务器

写于 2026-12-07。回答一个问题：**当这台机器上的面板要变成「所有设备共用的 MCP 中枢」时，
代码和数据长什么样。**

前提是用户在 2026-12-07 定下的：**不重写已有的 MCP 服务器，只做代理。** 这条改变了
`architecture.md` 的方向——那份文档假设每个厂商写一个原生 provider，现在只有
「上游不存在」的才自己写（目前只有 Tailscale）。

---

## 1. 一句话定位

> 中枢不生产工具，它生产**访问权**。

别人已经有 MCP 服务器了（GitHub、Cloudflare、Notion……），我们不重新实现它们的功能，
只做三件它们不做的事：

1. **替客户端保管凭据** —— 客户端只需要一个中枢令牌，永远看不到 GitHub PAT。
2. **把同一家厂商的多个身份分开** —— 一个 GitHub 上游，两个账号，两个虚拟服务器。
3. **一处审计 + 一处撤销** —— 谁在什么时候用哪个身份调了什么，笔记本丢了只吊销那一个。

这三件事，正是「不想每台电脑都去开一个官方 API key」的工程解法。

---

## 2. 先看别人做了什么

2026 年这个赛道已经拥挤，但**淘汰率也高**。选参考对象时先看仓库顶部的 `archived`。

| 项目 | 许可 / 语言 | 它解决什么 | 我们抄什么 | 不抄什么 |
| --- | --- | --- | --- | --- |
| **Obot** | MIT · Go | 注册表 + 托管 + 按组授权 + 出站隧道 + 虚拟 MCP 服务器 + 工具搜索 | 「虚拟服务器」与「按身份给不同工具集」；工具搜索（省上下文） | 面向企业的 IdP/RBAC 复杂度 |
| **IBM ContextForge** | Apache-2.0 · Python | MCP / A2A / REST / gRPC 汇聚到一个端点，虚拟服务器，**按用户的 OAuth 令牌**，加密凭据 | 凭据加密与「每用户令牌」的存法；插件式的上游适配 | 40 个插件、K8s 联邦——我们不需要 |
| **MCPJungle** | MPL-2.0 · Go | 小型自托管网关，**按客户端给工具白名单** | 令牌 → 工具组 的映射，最小心智负担 | 只做聚合，凭据多身份能力弱 |
| **agentgateway** | Apache-2.0 · Rust | 用 CEL 写每工具 RBAC，联邦 stdio/HTTP/SSE/Streamable | 「策略是数据不是代码」的思路 | CEL 语言本身——三个人的规模用不上 |
| **Docker MCP Gateway** | MIT · Go | 每个 stdio 上游跑在独立容器里，内置 OAuth 流程 | stdio 上游隔离；OAuth 流程的交互设计 | 依赖 Docker 运行时（我们目标是单文件桌面软件） |
| **ToolHive** | Apache-2.0 · Go | 容器隔离 + Cedar 策略 + OIDC | 同上：隔离优于信任 | 同上 |
| **Bifrost** | Apache-2.0 · Go | 一个网关同时管模型和工具，虚拟 key + 预算 | **虚拟 key** 的 UX：令牌是一个「对象」，不是一个字符串 | 模型路由不是我们的问题 |

**已经死掉，别照着写：**

* **MetaMCP**（metatool-ai/metamcp）——开源仓库 2026 年 11 月已归档，只读，最后一版 v2.4.22（2025-12-19）。
* **MCP Router**——2026-09-18 停止开发与安全更新，0.6.4 是最后一版，作者不建议新用。

结论三条：

1. **这个方向的抽象已经被验证过**（虚拟服务器 + 凭据注入 + 按调用方过滤工具），不是我们拍脑袋。
2. **但别把上游适配写厚**。这赛道一年内死了两个项目，说明上游协议还在动；适配层越薄，换代越便宜。
3. **没有一家把「同一厂商多账号」做成一等公民**。它们做的是「一用户一身份」。这恰好是我们最痛的点，
   也是我们唯一值得比它们多做一点的地方。

---

## 3. 四个对象

整个中枢只有四种东西，其余都是它们的视图。

```
Upstream   一个外部 MCP 服务器（github / cloudflare / notion …）
Binding    Upstream × 一份凭据（pat-work / pat-personal）  ← 多账号在这里
Profile    一组 Binding + 工具白名单 + scope              ← 客户端连的是它
Token      Profile 的一个访问凭据，一台设备一个             ← 可单独吊销
```

`config.json`（v2，接着上一版的多账户结构往下长）：

```json
{
  "version": 2,
  "upstreams": [
    {
      "id": "github",
      "transport": "http",
      "url": "https://api.githubcopilot.com/mcp/",
      "headers": { "X-MCP-Toolsets": "repos,issues,pull_requests" }
    }
  ],
  "bindings": [
    { "id": "gh-work",     "upstream": "github", "label": "工作号",
      "headers": { "Authorization": "Bearer op://Private/github-work/credential" } },
    { "id": "gh-personal", "upstream": "github", "label": "私人号",
      "headers": { "Authorization": "Bearer ghp_…" } }
  ],
  "profiles": [
    { "id": "dev", "label": "开发",
      "bindings": ["gh-work", "gh-personal", "cf-main"],
      "allow": ["repos:*", "issues:read", "dns:read"],
      "readonly": false }
  ]
}
```

规则：

* **凭据可以是一个引用**（`op://…`），由 1Password 服务账户在运行时解析；也可以直接放值，
  但值只允许落在系统钥匙串（DPAPI / Keychain / libsecret），配置文件里只留 `keyring:gh-work`。
* **`headers` 是 binding 级别的**，因为上游的收窄手段通常就是请求头——见第 6 节。
* **Profile 不持有凭据**，只持有 binding 的 id。所以「把 dev 的 GitHub 从工作号换成私人号」是
  改一个数组，不是迁移秘密。

---

## 4. 「一个 key 到处用」的正确实现

用户的原话是「一个 key，他可以直接去读 GitHub 的信息，就能直接用了」。这个诉求要满足，
但**不能让所有设备共用一个字符串**——笔记本丢了就得把所有东西重配一遍。

所以：**一个 Profile，每台设备一个 Token。**

```
Profile "dev"  ──┬── token  laptop-2026     （笔记本）
                 ├── token  desktop-lab      （台式）
                 └── token  iphone-shortcut  （手机上的快捷指令）
```

界面上就是一张表：设备名、最后使用、调用次数、吊销。吊销一台不影响其他设备，也不影响 Profile。
这就是现在 MCP 页那张令牌表的自然延伸——只是多了「属于哪个 Profile」一列。

在客户端里，它表现为一条配置：

```json
{ "mcpServers": { "hub": {
  "type": "http",
  "url": "https://mcp.example-tailnet.ts.net/mcp",
  "headers": { "Authorization": "Bearer tnpmcp_…" }
} } }
```

客户端只认识这一个地址和这一个令牌。GitHub 的 PAT、Cloudflare 的 token、以后 Notion 的集成密钥，
全部在核里。

---

## 5. 两个 GitHub 账号：落到工具名和路径

MCP 的工具名在**一个服务器内**必须唯一，所以两家账号的 `list_repos` 不能同时裸着出现。
两条路都做，因为客户端能力不一样：

**（a）按 Profile 分端点**（兼容性最好，任何客户端都能用）

```
/mcp/p/dev        → 聚合，工具名带前缀：gh-work__list_repos、gh-personal__list_repos
/mcp/p/gh-work    → 只绑定工作号，工具名保持上游原名：list_repos
/mcp/p/gh-personal
```

一个只支持「一个 URL 一个服务器」的客户端（大多数桌面客户端），连 `/mcp/p/gh-work` 就够了，
不需要理解 `account` 参数。

**（b）聚合端点上的 `account` 参数**（给会传参的 agent）

```json
{ "name": "list_repos", "arguments": { "account": "work" } }
```

实现上不复杂：请求进来时按 `account` 选 binding，把该 binding 的 headers 拼上去转发。
难的是**错误要说人话**——`account` 不存在时回「这个 Profile 里没有叫 work 的账号，可用：work、personal」，
而不是上游的 401。

---

## 6. 上游凭据必须真收窄，否则 scope 是装饰

这是最容易做假的一环。如果中枢用一个全权限 GitHub PAT 转发，你在界面上写「只读」也是假的——
上游那个 `delete_repository` 工具拿着你的 token 一样能删。

所以收窄要在**两个地方同时**发生：

**第一层，上游凭据本身的权限。** GitHub 的远程 MCP 支持这些收窄手段（都已实测存在于文档）：

| 手段 | 效果 |
| --- | --- |
| `Authorization: Bearer <PAT>`（fine-grained） | 只给指定仓库、指定权限 |
| `X-MCP-Readonly: true` 或路径 `/mcp/x/all/readonly` | 上游直接不暴露写工具 |
| `X-MCP-Toolsets: repos,issues` | 只加载指定工具集（`actions`、`code_security` 默认就是关的） |
| `X-MCP-Exclude-Tools: merge_pull_request,…` | 单个工具摘掉 |

**第二层，中枢的工具白名单。** `Profile.allow` 决定 `tools/list` 里出现什么。

两层都收窄才算数。反过来，只做第二层（本地过滤）等于把门锁在客厅——
客户端绕不过 `tools/list`，但上游凭据一旦泄漏就什么都能做。

Cloudflare 同理：官方 MCP 用你的 CF API token 的权限，所以**按 Profile 配不同 token**
（只读一个、可写一个），比在中枢里写一堆 `if` 更可靠。

---

## 7. 7×24 小时：守护进程 + tailnet 暴露

用户明确要求中枢常驻。三件事：

**（1）核与壳分开。** `paneld` 是无界面的：上游、binding、profile、MCP、审计、令牌。
窗口是它的一个客户端。窗口关掉，`paneld` 还在。自启按**用户**装，不装系统服务：

| 平台 | 方式 | 为什么不是"服务" |
| --- | --- | --- |
| Windows | 启动文件夹里一个 `.cmd` | 服务以 `SYSTEM` 跑，读的是另一份 `%APPDATA%`，找不到你的凭据 |
| macOS | launchd agent（`KeepAlive`） | 同在 `~/Library/LaunchAgents`，不需要 root |
| Linux | `systemd --user`（`Restart=always`） | 用户单元，不开系统级 |

一开始写的是「`sc create` / systemd unit」，实现时改了：系统服务跑在另一个账户下，
DPAPI 加密的凭据和 `panel.json` 都读不到，装上去只会起一个空面板。要求管理员换来的
不是可靠性，是「启动成功但什么都没接上」这种更难查的故障。

**（2）暴露用 `tailscale serve`，不要开端口。** 它给 tailnet 内一个真 HTTPS 证书：

```
tailscale serve --bg --https=443 http://127.0.0.1:8765
→ https://<host>.<tailnet>.ts.net
```

好处：不监听 `0.0.0.0`、不需要自签证书、tailnet 的 ACL 直接生效、任何设备加进来就能连。
而且 Serve 会注入 `Tailscale-User-Login` 身份头——可以写进审计，作为令牌之外的第二重证据。
（**不用 Funnel**：那是公网。）

**（3）主机可迁移用 Tailscale Service。** `svc:mcp` 是一个虚拟 IP，客户端连的是
`https://mcp.<tailnet>.ts.net`，后面是哪台机器在跑由 Service 决定。换机器（笔记本合盖、台式关机）
客户端不用改配置——这正是「7×24」在单机崩溃时的兜底。Service 需要在 ACL 里配 auto-approver。

---

## 8. 工具太多会撑爆上下文

三个上游 × 每个 30 个工具 = 90 个 schema，还没开始干活就把上下文吃掉一半。这是 Obot 和
Cloudflare（Code Mode）都在解决的问题，我们迟早会遇到。

按代价从小到大：

1. **Profile 白名单**（1.8.0 就有）——最有效，也最土：不给的就不出现。
2. **`hub_search_tools` 元工具**（1.10.0）——`tools/list` 只返回常用工具 + 一个搜索工具，
   模型自己找。Obot 就是这么做的。
3. **不做到**：把每个上游都换成 Code Mode（两个工具跑代码）。那是另一种产品。

---

## 9. 凭据落盘

| 层 | 存法 |
| --- | --- |
| 引用 | `op://vault/item/field`，运行时由 1Password 服务账户解析，解析结果只进内存 |
| 值 | 系统钥匙串（DPAPI / Keychain / libsecret），`config.json` 只存 `keyring:<id>` |
| 中枢令牌 | 只存 SHA-256，明文只在创建时出现一次（现在的做法，不改） |
| 审计 | 记「解析了哪个引用」，**不记解析结果** |

1Password 那条要注意：服务账户的权限创建后不能收窄，只能过期重发；Teams 档每 token 每小时
1000 次读，所以解析结果要按 binding 缓存在内存里，别每次调用都去解析。

---

## 10. 不做什么

* **不重写上游。** 已有官方 MCP 的一律代理；只有 Tailscale 这种没有上游的才自己实现。
* **不做跨上游的联合查询。** 「列出所有 DNS」在 GitHub 的语境里没有意义。
* **不把上游工具直接透传。** 没有白名单的透传等于把上游凭据的权限原样借出去，scope 就白写了。
* **不做多租户。** 这是一个人的中枢，不是公司的平台。所有「按组授权」都简化为「按 Profile」。
* **不做 Funnel。** 中枢永远不出 tailnet。

---

## 11. 版本路线

| 版本 | 内容 | 为什么这个顺序 |
| --- | --- | --- |
| ~~**1.7.0**~~ ✅ 已发布 | **改成了：binding / profile / token 三张表 + `/mcp/p/<profile>`**；GitHub 多账号；两次收窄 | 先证明「一个上游、两个账号、两台设备」真的能跑通，再谈常驻 |
| ~~**1.8.0**~~ ✅ 已发布 | **改成了：自动审计（规则 / 模型 / 人工审批）**，见 [`guard.md`](guard.md) | 常驻之前必须先能自己说「不」；没有审计的 7×24 中枢，只是凌晨三点删库的一个更好姿势 |
| ~~**1.9.0**~~ ✅ 已发布 | **`paneld` 守护进程**（`daemon start/stop/status/install/logs`）+ 按用户的开机自启 + 「常驻运行」卡片；`tailscale serve` 一键按钮推到 1.10.0 | 有了可代理的上游、也有了能拒绝的闸门，常驻才开始有意义 |
| ~~**1.10.0**~~ ✅ 已发布 | **上游 OAuth（授权码 + PKCE + 刷新）**、`tailscale serve` 一键暴露；1Password 引用源推到 1.11.0 | OAuth 让「不用手工开 key」更彻底，但可以先跑 PAT |
| **1.11.0** | `hub_search_tools`；stdio 上游容器隔离（借 Docker MCP Gateway 的做法） | 工具多了才需要，早做是浪费 |

原计划把 `paneld` 放在 1.7.0，实际实现时调换了顺序：没有上游可代理的时候，
一个 7×24 的空壳只是在证明「进程不会崩」。所以 1.7.0 先做中枢本身；而做完中枢就发现
「一个能删仓库的 agent 常驻着」比「进程会崩」危险得多，于是 1.8.0 又插了审计。

1.7.0 的验收（已达成）：一个 GitHub 上游、两条绑定（工作号 / 私人号）、一个 Profile、
两台设备的令牌；`tools/list` 给出带前缀的工具名，`tools/call` 用对应账号的凭据转发，
越权与只读都在本地被拒且进审计。

1.8.0 的验收（已达成）：`delete_repo` 命中 `review` 后不触达上游，面板出现待审批；
批准后只执行一次，调用方用 `approval_status` 拿到原结果；`delete_organization` 直接
`deny`；影子模式下同样的调用放行但留 `guard.shadow`。

1.9.0 的验收（已达成）：`daemon start` 之后关掉窗口（乃至关掉终端），`/api/health` 与
`/mcp/p/<profile>` 仍然应答；`daemon stop` 之后 pid 文件消失、端口不再监听；
`daemon install` 只往当前用户的启动项里写一个文件，不弹 UAC。
