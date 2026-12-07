# 扩展架构：从一个 tailnet 面板到多能力面板

> **2026-12-07 更新：方向调整。** 用户定下「不重写已有的 MCP 服务器，只做代理」。所以
> 下面这份「每个厂商写一个原生 provider」的方案，只适用于**没有上游 MCP 的厂商**
> （目前只有 Tailscale 自己）。Cloudflare、GitHub 这类已经有官方 MCP 的，改为在
> `docs/hub-design.md` 的 upstream / binding / profile 模型里代理，不在这里写 provider。
> 本文保留的价值：provider/account/capability 的拆分、配置 v2 的形状、MCP 命名空间与
> scope 兼容策略——这三块在新设计里仍然成立。

这份文档回答一个问题：以后要接 Cloudflare（或别的什么）时，代码长什么样，才不会
变成第二个 `server.py`。

现在的代码只有一条主线：本机 daemon（`tailscale.py`）＋ 控制面 API（`controlplane.py`）
＋ 一套固定页面（`web/js/views/*`）＋ 一组固定 MCP 工具（`mcp.py`）。这条主线对
「一个 tailnet」是对的，对「两个厂商、三个账户」不够用。下面是把它拆开的办法，以及
为什么这么拆。

---

## 1. 现在缺的是什么

| 位置 | 现状 | 加第二个厂商会怎样 |
| --- | --- | --- |
| `Runtime.backend` / `Runtime.cp` | 各一个实例，构造时就定死 | 要么复制一份 Runtime，要么在里面塞 `if provider ==` |
| `config.json` | `{"apiKey": "tskey-…"}` | 一个文件放两家密钥，语义不清 |
| `web/js/app.js` 的 `NAV_GROUPS` | 手写的四个组 | 每加一家就要改这里和 `VIEWS` |
| `mcp.py` 的工具名 | `list_devices`、`get_acl`…… 无前缀 | `cloudflare` 也有「DNS」，重名只能改名 |
| MCP 权限（scope） | `read`、`dns:write`…… 隐含是 tailnet 的 | 分不清「谁的 dns:write」 |
| 页面 | 每个页面直接 `get("/api/cp/…")` | 路径平铺，来自哪个 provider 只能靠记 |

结论：**先把「provider」变成一个明确的类型，再往里加第二家**。不是先写 Cloudflare
代码，最后发现账户、权限、路由全要重来。

---

## 2. 核心概念

三层，职责不重叠：

```
Provider  ← 一个外部系统（tailscale / cloudflare / …），代码，不是配置
  └ Account  ← 一个凭据 + 一个命名空间（一个 tailnet、一个 CF 账户）
      └ Client ← 用该凭据发请求的东西，有缓存、有限流、没有 UI
Capability  ← provider 声称会做的事：devices / dns / acl / tunnels / zones …
```

`Capability` 是关键：页面和 MCP 工具挂能力，不挂厂商。`devices` 页面只需要
`list_devices()`，谁实现都行；`dns` 页面拿到的是一个「记录列表」形状，不是
Cloudflare 的 zone 对象。

```python
# tailnet_panel/providers/base.py（示意）
class Provider(Protocol):
    id: str                     # "tailscale" / "cloudflare"
    label: str                  # 侧栏分组标题
    icon: str
    capabilities: set[str]      # {"devices", "dns", "acl", "keys"}

    def accounts(self) -> list[Account]: ...
    def client(self, account: Account) -> ProviderClient: ...
    def tools(self) -> list[Tool]: ...   # 声明，不执行
    def health(self) -> dict: ...
```

`ProviderClient` 只做四件事：`read(op, **kw)`、`write(op, **kw)`、`cache_key()`、
`limits()`。页面和 MCP 都调它，谁都不直接 `urllib`。

---

## 3. 账户：从一条密钥到一张表

现在的 `config.json` 是 v1：

```json
{ "apiKey": "tskey-api-…" }
```

v2 直接按「多账户」的形状存，即使这一版只有一个：

```json
{
  "version": 2,
  "accounts": [
    {
      "id": "ts_6f2a",
      "provider": "tailscale",
      "label": "personal",
      "tailnet": "example.com",
      "secret": "tskey-api-…",        // 见下：将来换 keyring 只改这里
      "createdAt": "2026-12-07T02:10:00Z"
    }
  ],
  "active": "ts_6f2a"
}
```

规则：

1. **迁移是读时发生，不是写时。** 读到 v1 就在内存里转成 v2 的一条，下次保存时落
   v2；不写迁移脚本，也不备份用户文件。
2. **`active` 只有一个。** 界面允许切换，MCP 默认用 active；工具可以显式带
   `account` 参数，这是多账户真正有用的地方（生产 tailnet 只读、实验 tailnet 可写）。
3. **`secret` 字段是可替换的接缝。** 现在明文 0600（和 v1 一样），将来换
   Windows DPAPI / macOS Keychain 时，只有读写这一处的代码变，`accounts` 的结构不变。
4. **一个账户一条凭据，不共享。** 「同一个令牌给两个 tailnet 用」是用户的错觉，
   Tailscale 的令牌本来就绑账户。

界面上，面板设置里的「账户」卡片从单条变成列表：一行一个账户，`provider` 图标 +
`label` + 状态胶囊 + 「设为当前 / 编辑 / 移除」。单账户时这张表和现在长得一样，所以
不需要两套 UI。

---

## 4. 路由与页面

`/api/cp/*` 这个名字已经不准了（它不是「control plane」，是「tailscale 的控制面」）。
新路径按 provider 分段：

```
/api/p/tailscale/devices
/api/p/tailscale/acl
/api/p/cloudflare/zones
/api/p/cloudflare/zones/<id>/dns
```

旧路径保留为别名（`/api/cp/devices` → 默认账户的 `/api/p/tailscale/devices`），因为：

* MCP 工具的 `run()` 已经在用 `runtime.cp`，一次全改会把这一版的 diff 撑爆；
* 书签和脚本不该因为一次重构失效。

侧栏分组由 registry 生成：

```js
// app.js 里手写的 NAV_GROUPS 变成
const groups = registry.map((p) => ({
  id: p.id, label: p.label,
  items: p.pages,        // 每个 provider 自己声明页面与所需能力
}));
```

`panel` 自己的三页（本机设置 / 面板设置 / 关于）保持手写，它们不属于任何 provider。

页面模块按能力注册，不按厂商：

```js
// views/devices.js
export const capability = "devices";
```

某个 provider 没有 `dns` 能力，DNS 页就不出现在它的组里，而不是出现了再报 501。

---

## 5. MCP：命名空间与权限

工具名带前缀，是最小代价的兼容方案：

| 现在 | 以后 |
| --- | --- |
| `list_devices` | `tailscale_list_devices`（旧名保留为别名） |
| `get_dns` | `tailscale_get_dns` |
| — | `cloudflare_list_zones` |
| — | `cloudflare_set_dns_record` |

权限（scope）跟着分段：`tailscale:read`、`tailscale:dns:write`、
`cloudflare:zones:read`。现有令牌里的 `read` / `dns:write` 在加载时映射成
`tailscale:` 前缀的版本，`tools/list` 的输出因此不变——已经发出去的令牌不会因为
升级而失效。

工具声明里多一个字段 `provider`，`_call_tool` 用它决定去哪个 client 找实现；
剩下的（越权、只读、审计）完全复用现在这套，没有第二份权限逻辑。

`tools/list` 的过滤规则不变：**没有权限的工具连列表都不出现**。这条在多 provider
下更重要——一个只读令牌不应该看到「云防火墙」这种听起来能改东西的名字。

---

## 6. 分四步落地，每步都能单独发布

| 步骤 | 内容 | 风险 | 可回退 |
| --- | --- | --- | --- |
| 1 | 抽 `providers/tailscale.py`，把现有 `backend`+`cp` 包进去；registry 只注册一家；路由加 `/api/p/tailscale/*` 别名 | 低（纯搬家，行为不变） | 是 |
| 2 | `config.json` v2 + 账户列表 UI + active 切换 | 中（碰到用户凭据） | 是（v1 结构仍在读时支持） |
| 3 | Cloudflare provider：zones / DNS records / tunnels，页面复用表格与抽屉 | 中（新代码，不动旧的） | 是（能力不注册就不出现） |
| 4 | MCP 工具前缀 + scope 映射 + 旧名别名 | 中（对外契约） | 是（别名双向） |

顺序不能反：先有 provider 抽象，账户才有地方放；先有账户，Cloudflare 的「选哪个
zone」才有上下文。

---

## 7. 明确不做的事

* **不做「任意 API 的配置化面板」。** provider 是代码：它知道自己的分页、限流、
  错误码。把它做成 JSON 配置，最后会得到一门只有作者会写的 DSL。
* **不引入 DI 框架 / 插件热加载。** 四个 provider 以内，一个 `dict` 注册表足够；
  热加载会让「这个工具从哪来」变成需要运行才能回答的问题。
* **不让 provider 直接写 `panel.json`。** 面板设置是面板的，账户是账户的，混在一起
  就会出现「关掉 Web 访问顺手把 Cloudflare 密钥清了」这种事。
* **不在 MCP 里做跨 provider 的联合查询。** 「列出所有 DNS 记录」听起来方便，实际
  输出无法统一（tailnet 的 MagicDNS 和 CF 的 zone 不是同一种东西）。要联合，让调用
  方自己调两次。

---

## 8. 这一版已经为它留好的位置

* `panel.json` 的 `web` / `mcp` 已经是「能力开关」的形状，provider 开关可以照抄；
* `Runtime` 已经接受注入（`audit`、`mcp_tokens`、`updates`、`desktop`），再加
  `registry` 不需要改构造签名之外的任何东西；
* MCP 的 `SCOPES` 是一张表，加前缀是改数据不是改逻辑；
* 侧栏 `NAV_GROUPS` 已经独立于 `VIEWS`，换成 registry 生成时页面模块不用动。
