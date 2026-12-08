/* MCP: let other tools work with the tailnet — and, through the hub, with the
 * other services this machine holds credentials for.
 *
 * The page has one job beyond CRUD: make the permission model obvious. A token
 * is not a password, it is a key to one door, and the page always says which
 * door: the panel's own tools, or one hub profile.
 */

import { S } from "../state.js";
import { get, post, del } from "../api.js";
import { esc, icon, toast, copy, switchHtml, formModal, modal, confirmDialog, relTime } from "../ui.js";

export const meta = {
  id: "mcp",
  title: "MCP",
  subtitle: () => {
    const view = S.mcp;
    if (!view) return "把面板的能力借给其他工具，不必交出 API Key";
    if (!view.enabled) return "已关闭 · 打开后其他工具才能连接";
    const hubCount = (S.hub && S.hub.profiles || []).length;
    const tail = hubCount ? ` · 中枢 ${hubCount} 个 Profile` : "";
    return `${view.count} 个令牌 · ${view.tools.length} 个工具${tail}`;
  },
};

export async function render(root) {
  root.innerHTML = `<div class="stack"><div class="card"><div class="card-body">
    <div class="sk" style="height:220px"></div></div></div></div>`;
  await load(root);
}

async function load(root) {
  try {
    const [mcp, hub, daemon, serve] = await Promise.all([
      get("/api/mcp"), get("/api/hub"), get("/api/daemon").catch(() => null),
      get("/api/hub/serve").catch(() => null)]);
    S.mcp = mcp;
    S.hub = hub;
    S.daemon = daemon;
    S.serve = serve;
  } catch (err) {
    root.innerHTML = `<div class="card"><div class="card-body">
      <div class="result-line bad">${icon("alert", 14)}
        <span class="grow">读取 MCP 状态失败：${esc(err.hint || err.message)}</span></div>
    </div></div>`;
    return;
  }
  paint(root);
}

function paint(root) {
  const view = S.mcp;
  const hubView = S.hub || { bindings: [], profiles: [], kinds: [] };
  const tools = view.tools || [];
  const scopes = view.scopes || [];
  const tokens = view.tokens || [];
  const snippet = JSON.stringify({
    mcpServers: {
      "tailnet-panel": {
        type: "http",
        url: view.endpoint,
        headers: { Authorization: "Bearer <把令牌粘在这里>" },
      },
    },
  }, null, 2);

  root.innerHTML = `<div class="stack">
    ${hubCard(hubView)}
    ${daemonCard(S.daemon)}
    ${panelCard(view, snippet)}
    ${tokenCard(view, tokens)}
    <div class="card">
      <div class="card-head"><div class="grow"><h2>面板工具</h2>
        <p>令牌不绑定 Profile 时，能调用的就是这些；勾了什么权限，就只出现哪些工具</p></div></div>
      <div class="card-body" style="padding-top:0">
        ${scopes.map((scope) => `<div class="rowline">
          <div class="grow"><div class="lb">${esc(scope.label)} <span class="mono small muted-2">${esc(scope.id)}</span></div>
            <div class="dsc">${esc(scope.desc)}</div></div>
          <span class="pill outline">${tools.filter((tool) => tool.scope === scope.id).length} 个工具</span>
        </div>`).join("")}
      </div>
    </div>

    <div class="card">
      <div class="card-head"><div class="grow"><h2>工具</h2>
        <p>这是面板通过 MCP 暴露的全部能力，写操作都会进「日志」页</p></div></div>
      <div class="table-wrap"><table class="table">
        <thead><tr><th style="width:22%">工具</th><th style="width:16%">需要权限</th><th>说明</th></tr></thead>
        <tbody>${tools.map((tool) => `<tr>
          <td><div class="mono small">${esc(tool.name)}</div>
            <div class="small muted-2">${esc(tool.title)}</div></td>
          <td><span class="pill ${tool.scope === "read" ? "" : "warn"}">${esc(tool.scope)}</span></td>
          <td class="small muted">${esc(tool.description)}</td>
        </tr>`).join("")}</tbody>
      </table></div>
    </div>
  </div>`;

  root.querySelector("#mcpToggle").addEventListener("click", () => toggle(root));
  root.querySelector("#copyEndpoint").addEventListener("click", () => copy(view.endpoint, "端点已复制"));
  root.querySelector("#copySnippet").addEventListener("click", () => copy(snippet, "配置已复制"));
  root.querySelector("#newToken").addEventListener("click", () => newToken(root));
  root.querySelectorAll("[data-revoke]").forEach((btn) => {
    btn.addEventListener("click", () => revoke(root, btn.dataset.revoke, btn.dataset.name));
  });

  root.querySelector("#newBinding").addEventListener("click", () => bindingForm(root));
  root.querySelector("#newProfile").addEventListener("click", () => profileForm(root));
  if (root.querySelector("#daemonAuto")) {
    root.querySelector("#daemonAuto").addEventListener("click", () => daemonAction(root, "install"));
  }
  if (root.querySelector("#daemonAutoOff")) {
    root.querySelector("#daemonAutoOff").addEventListener("click", () => daemonAction(root, "uninstall"));
  }
  if (root.querySelector("#serveToggle")) {
    root.querySelector("#serveToggle").addEventListener("click", () => toggleServe(root));
  }
  if (root.querySelector("#daemonLog")) {
    root.querySelector("#daemonLog").addEventListener("click", () => daemonLog(root));
  }
  root.querySelectorAll("[data-test]").forEach((btn) => {
    btn.addEventListener("click", () => testBinding(root, btn));
  });
  root.querySelectorAll("[data-connect]").forEach((btn) => {
    btn.addEventListener("click", () => connectOauth(root, btn.dataset.connect));
  });
  root.querySelectorAll("[data-edit-binding]").forEach((btn) => {
    btn.addEventListener("click", () => bindingForm(root, findBinding(btn.dataset.editBinding)));
  });
  root.querySelectorAll("[data-del-binding]").forEach((btn) => {
    btn.addEventListener("click", () => removeBinding(root, btn.dataset.delBinding));
  });
  root.querySelectorAll("[data-edit-profile]").forEach((btn) => {
    btn.addEventListener("click", () => profileForm(root, findProfile(btn.dataset.editProfile)));
  });
  root.querySelectorAll("[data-del-profile]").forEach((btn) => {
    btn.addEventListener("click", () => removeProfile(root, btn.dataset.delProfile));
  });
  root.querySelectorAll("[data-copy-profile]").forEach((btn) => {
    btn.addEventListener("click", () => copy(btn.dataset.copyProfile, "端点已复制"));
  });
}

/* ------------------------------------------------------------------- hub */
function hubCard(hubView) {
  const bindings = hubView.bindings || [];
  const profiles = hubView.profiles || [];
  const empty = !bindings.length;
  const guard = hubView.guard;
  const guardPill = !guard ? "" : `<span class="pill ${guard.enabled
    ? (guard.mode === "shadow" ? "warn" : "ok") : "bad"}"
    title="所有调用都会经过审计；点左侧「审计」查看规则与待审批">${guard.enabled
      ? (guard.mode === "shadow" ? "影子审计" : "审计中") : "审计关"}
    ${guard.pending ? ` · ${guard.pending} 待审` : ""}</span>`;

  return `<div class="card">
    <div class="card-head">
      <div class="grow"><h2>${icon("bolt", 14)} 中枢</h2>
        <p>把外部 MCP 服务接到这里：凭据只留在这台机器，任何设备拿一个面板令牌就能用</p></div>
      <span class="inline-form">
        ${guardPill}
        <button class="btn sm" id="newBinding">${icon("plus", 12)} 添加账号</button>
        <button class="btn sm primary" id="newProfile" ${empty ? "disabled" : ""}>${icon("plus", 12)} 新建 Profile</button>
      </span>
    </div>
    <div class="card-body" style="padding-top:0">
      ${empty ? `<div class="empty" style="padding:22px 0">${icon("link", 20)}
        <div>还没有账号。${browserNote(hubView)}
          <div class="small muted-2" style="margin-top:6px">
            添加账号 → 建一个 Profile 把它们编成一组 → 建令牌绑到这个 Profile，
            然后在任何客户端里填 <span class="mono">/mcp/p/&lt;id&gt;</span>。</div>
        </div></div>`
      : `<div class="hub-sec">账号</div>
        ${bindings.map(bindingRow).join("")}`}

      ${profiles.length ? `<div class="hub-sec">Profile</div>
        ${profiles.map((profile) => profileRow(profile, bindings)).join("")}` : ""}

      ${hubView.serveCommand ? `<div class="hub-sec">其他设备怎么连</div>
        ${serveBlock(hubView)}` : ""}

      ${hubView.path ? `<div class="hint" style="margin-top:12px">
        存放位置：<span class="mono">${esc(hubView.path)}</span>
        · 凭据与面板配置文件同级，仅本机可读；不会通过任何接口返回明文</div>` : ""}
    </div>
  </div>`;
}

/* tailscale serve is the only exposure path: a real certificate, the tailnet ACL
 * applies, and no port is opened to the LAN. The command used to be printed for
 * the operator to paste; running it is one spawn, and the result is readable. */
function serveBlock(hubView) {
  const serve = S.serve || {};
  const on = !!serve.on;
  const unsupported = serve.supported === false;
  return `
    <div class="rowline">
      <div class="grow"><div class="lb">
        ${on ? `已暴露：<span class="mono">${esc(serve.url || "")}</span>`
          : "还没有通过 tailnet 暴露"}</div>
        <div class="dsc">${unsupported
          ? "当前是演示数据，没有 tailscale 命令可以执行"
          : "在本机把 443 反代到面板端口；证书由 Tailscale 签发，不开端口到局域网"}</div>
      </div>
      <span class="inline-form">
        <span class="pill ${on ? "ok" : "outline"}">${on ? "已开启" : "未开启"}</span>
        <button class="btn sm ${on ? "ghost" : "primary"}" id="serveToggle"
          ${unsupported ? "disabled" : ""}>${on ? "关闭" : "一键暴露"}</button>
      </span>
    </div>
    ${serve.error ? `<div class="hint" style="margin-top:8px">${esc(serve.error)}</div>` : ""}
    <pre class="code-block" style="margin-top:10px">${esc(hubView.serveCommand)}</pre>
    <div class="hint" style="margin-top:8px">之后在别的设备上，把客户端指向
      <span class="mono">https://${esc(hubView.tailnet)}/mcp/p/&lt;Profile&gt;</span>，
      Bearer 令牌用这台机器签发的那个。</div>`;
}

async function toggleServe(root) {
  const on = !!(S.serve && S.serve.on);
  const button = root.querySelector("#serveToggle");
  if (button) {
    button.disabled = true;
    button.textContent = on ? "关闭中…" : "执行中…";
  }
  try {
    const data = await post("/api/hub/serve", { action: on ? "off" : "on" });
    S.serve = data.serve;
    toast(on ? "已关闭 tailnet 暴露" : "已开启，地址在卡片里", "ok");
    paint(root);
  } catch (err) {
    toast(err.hint || err.message, "bad");
    if (button) { button.disabled = false; button.textContent = on ? "关闭" : "一键暴露"; }
  }
}

function browserNote(hubView) {
  const kind = (hubView.kinds || [])[0];
  return kind ? `支持 ${(hubView.kinds || []).map((item) => esc(item.label)).join(" / ")}。` : "";
}

/* ---------------------------------------------------------------- daemon */
function uptime(seconds) {
  const total = Math.max(0, Number(seconds) || 0);
  if (total < 60) return `${total} 秒`;
  if (total < 3600) return `${Math.floor(total / 60)} 分钟`;
  if (total < 86400) return `${Math.floor(total / 3600)} 小时 ${Math.floor((total % 3600) / 60)} 分`;
  return `${Math.floor(total / 86400)} 天 ${Math.floor((total % 86400) / 3600)} 小时`;
}

/* The question this card answers is not "is it running" but "will it still be
 * running when I close this window" — those are different, and only the second
 * one matters to an agent that calls the hub at 3am. */
function daemonCard(daemon) {
  if (!daemon) return "";
  const auto = daemon.autostart || {};
  const outlives = !!daemon.outlivesWindow;
  const serving = outlives || !!daemon.selfServing;

  const pill = outlives ? `<span class="pill ok">常驻中</span>`
    : serving ? `<span class="pill warn">随窗口</span>`
      : `<span class="pill bad">未运行</span>`;

  const state = outlives
    ? `这个页面由 <span class="mono">paneld</span> 提供（pid ${daemon.pid}，已运行 ${uptime(daemon.uptimeSeconds)}）。关掉窗口不影响 MCP。`
    : serving
      ? `服务跑在当前窗口的进程里——关掉窗口，MCP 端点就跟着停了。`
      : `没有读到在跑的服务：如果这个页面还能打开，说明它来自另一个进程；刷新一次再看。`;

  const next = outlives
    ? (auto.enabled
      ? `已设为登录时自动启动，机器重启后由 paneld 接管。`
      : `想让它在重启后自己回来，打开「开机自启」。`)
    : (auto.enabled
      ? `开机自启已设置：下次登录时 paneld 会先起来，窗口再连上去。`
      : `装「开机自启」后，下次登录 paneld 会先起来，这个窗口就只是客户端了。`);

  return `<div class="card">
    <div class="card-head">
      <div class="grow"><h2>${icon("server", 14)} 常驻运行</h2>
        <p>agent 不会等你打开窗口。这里决定关掉窗口之后中枢还在不在</p></div>
      <span class="inline-form">
        ${pill}
        ${auto.enabled
          ? `<button class="btn sm" id="daemonAutoOff">取消开机自启</button>`
          : `<button class="btn sm" id="daemonAuto">${icon("check", 12)} 开机自启</button>`}
        <button class="btn sm ghost" id="daemonLog">日志</button>
      </span>
    </div>
    <div class="card-body" style="padding-top:0">
      <div class="rowline">
        <div class="grow"><div class="lb">${state}</div>
          <div class="dsc">${next}</div></div>
        <span class="pill ${auto.enabled ? "ok" : "outline"}"
          title="${esc(auto.path || "")}">${auto.enabled ? "开机自启已开" : "开机不自启"}</span>
      </div>
      <div class="hint" style="margin-top:10px">
        命令行也可以：<span class="mono">tailnet-panel daemon start</span> /
        <span class="mono">status</span> / <span class="mono">stop</span>。
        自启用的是当前用户的启动项，不需要管理员，也不会以 SYSTEM 身份读另一份配置。
      </div>
    </div>
  </div>`;
}

async function daemonAction(root, action) {
  try {
    const data = await post("/api/daemon", { action });
    if (data.daemon) S.daemon = data.daemon;
    toast(action === "install" ? "已设置开机自启" : "已取消开机自启");
    paint(root);
  } catch (err) {
    toast(err.hint || err.message, "bad");
  }
}

async function daemonLog(root) {
  let data;
  try {
    data = await get("/api/daemon/log?lines=200");
  } catch (err) {
    toast(err.hint || err.message, "bad");
    return;
  }
  modal({
    title: "paneld 日志",
    body: `<pre class="code-block" style="max-height:52vh;overflow:auto">${esc(data.text || "（还没有输出）")}</pre>
      <div class="hint" style="margin-top:8px">${esc(data.path)}</div>`,
    actions: [{ label: "关闭", value: "close" }],
  });
}

function bindingRow(binding) {
  const oauthMode = binding.authType === "oauth";
  const oauth = binding.oauth || {};
  const secret = oauthMode
    ? (oauth.connected
      ? `<span class="pill ${oauth.expiresAt && oauth.expiresAt * 1000 < Date.now() ? "warn" : "ok"}"
           style="font-size:10px">${oauth.expiresAt && oauth.expiresAt * 1000 < Date.now()
             ? "令牌已过期" : "已授权"}</span>`
      : `<span class="warn-text">还没授权</span>`)
    : (binding.credentialSet
      ? `<span class="mono">…${esc(binding.credentialTail)}</span>`
      : `<span class="warn-text">没有凭据</span>`);
  return `<div class="rowline">
    <div class="grow">
      <div class="lb">${esc(binding.label)}
        <span class="pill outline mono" style="font-size:10px">${esc(binding.id)}</span>
        <span class="pill outline" style="font-size:10px">${esc(binding.kind)}</span>
        ${binding.readonly ? `<span class="pill warn" style="font-size:10px">只读</span>` : ""}</div>
      <div class="dsc mono small muted-2">${esc(binding.url)}</div>
      <div class="dsc small muted-2">${oauthMode ? "OAuth" : "凭据"} ${secret}
        ${oauthMode && oauth.scope ? ` · scope ${esc(oauth.scope)}` : ""}
        ${binding.toolsets && binding.toolsets.length ? ` · 工具集 ${esc(binding.toolsets.join(", "))}` : ""}</div>
    </div>
    <div class="acts">
      ${oauthMode ? `<button class="btn ghost sm" data-connect="${esc(binding.id)}"
        title="打开授权页，拿一个可刷新的令牌">
        ${icon("key", 12)} ${oauth.connected ? "重新授权" : "连接"}</button>` : ""}
      <button class="btn ghost sm" data-test="${esc(binding.id)}" title="调一次上游的 tools/list">
        ${icon("play", 12)} 测试</button>
      <button class="btn ghost sm" data-edit-binding="${esc(binding.id)}">编辑</button>
      <button class="btn ghost sm" data-del-binding="${esc(binding.id)}"
        title="删除这个账号">${icon("trash", 13)}</button>
    </div>
  </div>`;
}

function profileRow(profile, bindings) {
  const labels = profile.bindings.map((id) => {
    const found = bindings.find((item) => item.id === id);
    return `<span class="pill outline mono" style="font-size:10px">${esc(found ? found.label : id)}</span>`;
  }).join(" ");
  const address = profile.tailnetEndpoint || profile.endpoint;
  return `<div class="rowline">
    <div class="grow">
      <div class="lb">${esc(profile.label)}
        <span class="mono small muted-2">/mcp/p/${esc(profile.id)}</span>
        ${profile.readonly ? `<span class="pill warn" style="font-size:10px">只读</span>` : ""}</div>
      <div class="dsc"><span class="inline-form" style="gap:4px;flex-wrap:wrap">${labels}</span></div>
      <div class="dsc mono small muted-2">${esc(address)}</div>
    </div>
    <div class="acts">
      <button class="btn ghost sm" data-copy-profile="${esc(address)}"
        title="复制这个 Profile 的端点">${icon("copy", 12)} 端点</button>
      <button class="btn ghost sm" data-edit-profile="${esc(profile.id)}">编辑</button>
      <button class="btn ghost sm" data-del-profile="${esc(profile.id)}"
        title="删除这个 Profile">${icon("trash", 13)}</button>
    </div>
  </div>`;
}

const findBinding = (id) => (S.hub.bindings || []).find((item) => item.id === id);
const findProfile = (id) => (S.hub.profiles || []).find((item) => item.id === id);

export async function bindingForm(root, existing = null, options = {}) {
  const { reload = load, kind: preset = null } = options;
  const kinds = S.hub.kinds || [];
  const editing = Boolean(existing);
  const kind = existing ? existing.kind : (preset || (kinds[0] ? kinds[0].id : "generic"));

  const payload = await formModal({
    title: editing ? "编辑账号" : "添加账号",
    submitText: editing ? "保存" : "添加",
    body: `<div class="field">
        <label>类型</label>
        <select class="select" id="bKind" ${editing ? "disabled" : ""}>
          ${kinds.map((item) => `<option value="${item.id}"
            ${item.id === kind ? "selected" : ""}>${esc(item.label)}</option>`).join("")}
        </select>
        <div class="hint" id="bKindHint">${esc(kindNote(kind, kinds))}</div>
      </div>
      <div class="field">
        <label>名称</label>
        <input class="input" id="bLabel" maxlength="48" autocomplete="off"
          value="${esc(existing ? existing.label : "")}" placeholder="例如 GitHub 工作号">
        <div class="hint">只用来分辨账号，可以随时改。</div>
      </div>
      <div class="field">
        <label>标识</label>
        <input class="input mono" id="bId" maxlength="40" autocomplete="off"
          value="${esc(existing ? existing.id : "")}" placeholder="gh-work"
          ${editing ? "readonly" : ""}>
        <div class="hint">小写字母、数字、点、横线。一个 Profile 里有两个以上账号时，
          它是工具名前缀，例如 <span class="mono">gh-work__list_repos</span>。</div>
      </div>
      <div class="field">
        <label>上游地址</label>
        <input class="input mono" id="bUrl" spellcheck="false"
          value="${esc(existing ? existing.url : "")}">
      </div>
      <div class="field">
        <label>认证方式</label>
        <select class="select" id="bAuth">
          <option value="token" ${(existing && existing.authType === "oauth") ? "" : "selected"}>令牌 / PAT（长期有效）</option>
          <option value="oauth" ${(existing && existing.authType === "oauth") ? "selected" : ""}>OAuth（可刷新、可撤销）</option>
        </select>
        <div class="hint">OAuth 的令牌会过期，中枢在用之前自动刷新；PAT 不会过期，但也收不回来。</div>
      </div>

      <div id="bTokenFields">
        <div class="field">
          <label>凭据</label>
          <input class="input mono" id="bSecret" type="password" autocomplete="new-password"
            placeholder="${existing && existing.credentialSet ? "已保存，留空则不修改" : "粘贴令牌"}">
          <div class="hint">只存在这台机器上，不会通过接口返回；请求上游时以
            <span class="mono">Authorization: Bearer</span> 发出。</div>
        </div>
      </div>

      <div id="bOauthFields" hidden>
        <div class="field">
          <label>客户端预设</label>
          <div class="inline-form">
            <button class="btn sm ghost" type="button" data-oauth-preset="github">GitHub OAuth App</button>
            <button class="btn sm ghost" type="button" data-oauth-preset="gitee">Gitee 第三方应用</button>
          </div>
          <div class="hint">只填地址和 scope，Client ID / Secret 还是要你自己建。</div>
        </div>
        <div class="field">
          <label>授权地址</label>
          <input class="input mono" id="bAuthorizeUrl" spellcheck="false"
            value="${esc((existing && existing.auth && existing.auth.authorizeUrl) || "")}"
            placeholder="https://github.com/login/oauth/authorize">
        </div>
        <div class="field">
          <label>令牌地址</label>
          <input class="input mono" id="bTokenUrl" spellcheck="false"
            value="${esc((existing && existing.auth && existing.auth.tokenUrl) || "")}"
            placeholder="https://github.com/login/oauth/access_token">
        </div>
        <div class="field">
          <label>Client ID</label>
          <input class="input mono" id="bClientId" spellcheck="false"
            value="${esc((existing && existing.auth && existing.auth.clientId) || "")}">
        </div>
        <div class="field">
          <label>Client Secret</label>
          <input class="input mono" id="bClientSecret" type="password" autocomplete="new-password"
            placeholder="${existing && existing.auth && existing.auth.hasSecret ? "已保存，留空则不修改" : "公共客户端可以留空"}">
        </div>
        <div class="field">
          <label>Scope</label>
          <input class="input mono" id="bScopes" spellcheck="false"
            value="${esc((existing && existing.auth && existing.auth.scopes) || "")}"
            placeholder="repo read:org">
          <div class="hint">空格分隔。权限越窄越好——这也是 OAuth 比 PAT 值钱的地方。</div>
        </div>
        <label class="scope-pick" style="margin-top:2px">
          <input type="checkbox" id="bPkce" ${!existing || !existing.auth || existing.auth.usePkce ? "checked" : ""}>
          <span><b>PKCE</b>
            <span class="dsc">公共客户端（没有 secret）必须开；GitHub 的 OAuth App 请关掉。</span></span>
        </label>
      </div>
      <label class="scope-pick" style="margin-top:2px">
        <input type="checkbox" id="bReadonly" ${existing && existing.readonly ? "checked" : ""}>
        <span><b>只读</b>
          <span class="dsc">拒绝会修改上游数据的工具，并把只读意图传给上游（GitHub 会用
            <span class="mono">X-MCP-Readonly</span> 收窄凭据本身）</span></span>
      </label>
      <div id="bGitHubFields" ${kind === "github" ? "" : "hidden"}>
        <div class="field">
          <label>工具集（可选）</label>
          <input class="input mono" id="bToolsets" autocomplete="off"
            value="${esc((existing && existing.toolsets || []).join(", "))}"
            placeholder="repos, issues">
          <div class="hint">只加载这些工具集，其余不加载；留空表示全部。</div>
        </div>
        <div class="field">
          <label>排除工具（可选）</label>
          <input class="input mono" id="bExclude" autocomplete="off"
            value="${esc((existing && existing.excludeTools || []).join(", "))}"
            placeholder="delete_repo">
          <div class="hint">按名字摘掉单个工具，优先级高于工具集。</div>
        </div>
      </div>`,
    onMount: (host) => {
      const kindSelect = host.querySelector("#bKind");
      const url = host.querySelector("#bUrl");
      const label = host.querySelector("#bLabel");
      const ident = host.querySelector("#bId");
      const sync = () => {
        const found = kinds.find((item) => item.id === kindSelect.value);
        if (found && !url.value.trim()) url.value = found.url;
        host.querySelector("#bKindHint").textContent = kindNote(kindSelect.value, kinds);
        host.querySelector("#bGitHubFields").hidden = kindSelect.value !== "github";
      };
      kindSelect.addEventListener("change", sync);

      const authSelect = host.querySelector("#bAuth");
      const tokenFields = host.querySelector("#bTokenFields");
      const oauthFields = host.querySelector("#bOauthFields");
      const syncAuth = () => {
        const oauthMode = authSelect.value === "oauth";
        tokenFields.hidden = oauthMode;
        oauthFields.hidden = !oauthMode;
      };
      authSelect.addEventListener("change", syncAuth);
      syncAuth();
      host.querySelectorAll("[data-oauth-preset]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const preset = btn.dataset.oauthPreset;
          if (preset === "github") {
            host.querySelector("#bAuthorizeUrl").value = "https://github.com/login/oauth/authorize";
            host.querySelector("#bTokenUrl").value = "https://github.com/login/oauth/access_token";
            host.querySelector("#bScopes").value = "repo read:org";
            host.querySelector("#bPkce").checked = false;
          } else {
            host.querySelector("#bAuthorizeUrl").value = "https://gitee.com/oauth/authorize";
            host.querySelector("#bTokenUrl").value = "https://gitee.com/oauth/token";
            host.querySelector("#bScopes").value = "projects issues pull_requests";
            host.querySelector("#bPkce").checked = false;
          }
          authSelect.value = "oauth";
          syncAuth();
        });
      });

      if (!editing) {
        label.addEventListener("input", () => {
          ident.value = label.value.toLowerCase()
            .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);
        });
      }
      sync();
      if (!editing && !url.value.trim()) {
        const found = kinds.find((item) => item.id === kind);
        if (found) url.value = found.url;
      }
    },
    collect: (host) => {
      const data = {
        kind: host.querySelector("#bKind").value,
        label: host.querySelector("#bLabel").value.trim(),
        id: host.querySelector("#bId").value.trim(),
        url: host.querySelector("#bUrl").value.trim(),
        readonly: host.querySelector("#bReadonly").checked,
      };
      const authKind = host.querySelector("#bAuth").value;
      if (authKind === "oauth") {
        data.auth = {
          type: "oauth",
          authorizeUrl: host.querySelector("#bAuthorizeUrl").value.trim(),
          tokenUrl: host.querySelector("#bTokenUrl").value.trim(),
          clientId: host.querySelector("#bClientId").value.trim(),
          clientSecret: host.querySelector("#bClientSecret").value.trim(),
          scopes: host.querySelector("#bScopes").value.trim(),
          usePkce: host.querySelector("#bPkce").checked,
        };
        if (!data.auth.authorizeUrl || !data.auth.tokenUrl || !data.auth.clientId) {
          toast("OAuth 需要授权地址、令牌地址和 Client ID", "bad");
          return null;
        }
      } else {
        data.auth = { type: "token" };
        const secret = host.querySelector("#bSecret").value.trim();
        // Omitting the key entirely is how "keep the stored one" is expressed.
        if (secret || !editing) data.credential = secret;
      }
      if (data.kind === "github") {
        data.toolsets = host.querySelector("#bToolsets").value;
        data.excludeTools = host.querySelector("#bExclude").value;
      }
      return data;
    },
  });
  if (!payload) return;
  if (!payload.id) {
    toast("请填一个标识", "bad");
    return;
  }
  try {
    await post("/api/hub/binding", payload);
    toast(editing ? "已保存" : "账号已添加", "ok");
    await reload(root);
  } catch (err) {
    toast(err.message, "bad");
  }
}

function kindNote(kind, kinds) {
  const found = (kinds || []).find((item) => item.id === kind);
  if (!found) return "";
  return [found.credentialHint, found.note].filter(Boolean).join(" · ");
}

async function profileForm(root, existing) {
  const bindings = S.hub.bindings || [];
  if (!bindings.length) {
    toast("先添加一个账号", "bad");
    return;
  }
  const editing = Boolean(existing);
  const chosen = new Set(existing ? existing.bindings : [bindings[0].id]);

  const payload = await formModal({
    title: editing ? "编辑 Profile" : "新建 Profile",
    submitText: editing ? "保存" : "创建",
    body: `<div class="field">
        <label>名称</label>
        <input class="input" id="pLabel" maxlength="48" autocomplete="off"
          value="${esc(existing ? existing.label : "")}" placeholder="例如 开发、工作">
        <div class="hint">一个 Profile 是一组账号，客户端连它就同时拥有这些账号的工具。</div>
      </div>
      <div class="field">
        <label>标识</label>
        <input class="input mono" id="pId" maxlength="40" autocomplete="off"
          value="${esc(existing ? existing.id : "")}" placeholder="dev" ${editing ? "readonly" : ""}>
        <div class="hint">端点会是 <span class="mono">/mcp/p/&lt;标识&gt;</span>。</div>
      </div>
      <div class="field">
        <label>包含哪些账号</label>
        <div class="scope-picks">
          ${bindings.map((binding) => `<label class="scope-pick">
            <input type="checkbox" data-bind="${esc(binding.id)}"
              ${chosen.has(binding.id) ? "checked" : ""}>
            <span><b>${esc(binding.label)}</b>
              <span class="mono small muted-2">${esc(binding.id)}</span>
              <span class="dsc">${esc(binding.url)}</span></span>
          </label>`).join("")}
        </div>
        <div class="hint">两个以上账号时，工具名会带账号前缀，避免同名工具打架。</div>
      </div>
      <label class="scope-pick" style="margin-top:2px">
        <input type="checkbox" id="pReadonly" ${existing && existing.readonly ? "checked" : ""}>
        <span><b>只读</b>
          <span class="dsc">整个 Profile 都拒绝会修改数据的工具，不管账号本身怎么设</span></span>
      </label>`,
    onMount: (host) => {
      const label = host.querySelector("#pLabel");
      const ident = host.querySelector("#pId");
      if (!editing) {
        label.addEventListener("input", () => {
          ident.value = label.value.toLowerCase()
            .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);
        });
      }
    },
    collect: (host) => ({
      label: host.querySelector("#pLabel").value.trim(),
      id: host.querySelector("#pId").value.trim(),
      bindings: [...host.querySelectorAll("input[data-bind]:checked")]
        .map((input) => input.dataset.bind),
      readonly: host.querySelector("#pReadonly").checked,
    }),
  });
  if (!payload) return;
  if (!payload.id) {
    toast("请填一个标识", "bad");
    return;
  }
  if (!payload.bindings.length) {
    toast("至少选一个账号", "bad");
    return;
  }
  try {
    await post("/api/hub/profile", payload);
    toast(editing ? "已保存" : "Profile 已创建", "ok");
    await load(root);
  } catch (err) {
    toast(err.message, "bad");
  }
}

async function testBinding(root, button) {
  const id = button.dataset.test;
  const original = button.innerHTML;
  button.disabled = true;
  button.innerHTML = `${icon("refresh", 12)} 测试中…`;
  try {
    const result = await post("/api/hub/test?id=" + encodeURIComponent(id), {});
    toast(`连上了，${result.count} 个工具 · ${result.ms} ms`, "ok");
    showTools(id, result);
  } catch (err) {
    // The upstream's own words matter here: "401" and "404" send you to
    // different places, and the panel cannot guess which one it is.
    toast(err.hint || err.message, "bad");
  } finally {
    button.disabled = false;
    button.innerHTML = original;
  }
}

/* The account row says how many tools, which is a number, not information. This
 * is the list an operator actually reads when deciding whether a token is too
 * wide: the names are what the agent will be able to call. */
export function showTools(id, result) {
  const binding = findBinding(id) || {};
  const names = result.tools || [];
  const more = Math.max(0, (result.count || 0) - names.length);
  modal({
    title: `${binding.label || id} 的工具`,
    body: `<div class="hint" style="margin-bottom:10px">
        上游这次返回 ${result.count} 个工具，用时 ${result.ms} ms。
        同一个 Profile 里有两个以上账号时，客户端看到的是
        <span class="mono">${esc(binding.id || id)}__工具名</span>。</div>
      <div class="toolgrid">${names.map((name) => `<span class="mono">${esc(name)}</span>`).join("")}</div>
      ${more ? `<div class="hint" style="margin-top:8px">还有 ${more} 个未列出。</div>` : ""}`,
    actions: [{ label: "关闭", value: "close" }],
  });
}

async function connectOauth(root, id) {
  try {
    const data = await post("/api/oauth/start", { id });
    // A new tab, not a redirect: the panel stays open so the operator can watch
    // the row flip to 已授权 after consent.
    window.open(data.url, "_blank", "noopener");
    toast("已打开授权页；同意之后回到这里刷新", "ok");
  } catch (err) {
    toast(err.hint || err.message, "bad");
  }
}

async function removeBinding(root, id) {
  const binding = findBinding(id);
  const users = (S.hub.profiles || []).filter((profile) => profile.bindings.includes(id));
  const ok = await confirmDialog({
    title: "删除账号",
    body: `删除 <b>${esc(binding ? binding.label : id)}</b> 后，它的凭据会从这台机器上移除。`
      + (users.length ? `<br>用到它的 Profile 会一起受影响：${users.map((p) => esc(p.label)).join("、")}。` : ""),
    confirmText: "删除",
    danger: true,
  });
  if (!ok) return;
  try {
    await del("/api/hub/binding?id=" + encodeURIComponent(id));
    toast("账号已删除", "ok");
    await load(root);
  } catch (err) {
    toast(err.message, "bad");
  }
}

async function removeProfile(root, id) {
  const profile = findProfile(id);
  const ok = await confirmDialog({
    title: "删除 Profile",
    body: `删除 <b>${esc(profile ? profile.label : id)}</b> 后，<span class="mono">/mcp/p/${esc(id)}</span>
      立刻失效；绑定到它的令牌也会失去作用。账号本身不受影响。`,
    confirmText: "删除",
    danger: true,
  });
  if (!ok) return;
  try {
    await del("/api/hub/profile?id=" + encodeURIComponent(id));
    toast("Profile 已删除", "ok");
    await load(root);
  } catch (err) {
    toast(err.message, "bad");
  }
}

/* ----------------------------------------------------------- panel tools */
function panelCard(view, snippet) {
  return `<div class="card">
    <div class="card-head">
      <div class="grow">
        <h2>${icon("code", 14)} 面板服务</h2>
        <p>其他工具在这里调用面板自己的工具；Tailscale 的 API Key 始终只留在这台机器上</p>
      </div>
      ${switchHtml("mcpToggle", view.enabled, false, view.enabled ? "关闭 MCP" : "打开 MCP")}
    </div>
    <div class="card-body" style="padding-top:0">
      <div class="field">
        <label>端点</label>
        <div class="inline-form">
          <input class="input mono grow" id="mcpEndpoint" value="${esc(view.endpoint)}" readonly spellcheck="false">
          <button class="btn sm" id="copyEndpoint">${icon("copy", 12)} 复制</button>
        </div>
        <div class="hint">只支持 POST（JSON-RPC 2.0，streamable HTTP 的无状态形式）。GET 会返回 405。</div>
      </div>
      ${view.enabled ? "" : `<div class="result-line warn" style="margin-top:12px">
        ${icon("alert", 14)}<span class="grow">MCP 已关闭，两个端点都会直接拒绝请求。上面这个开关可以打开。</span></div>`}
      ${view.readonly ? `<div class="result-line warn" style="margin-top:10px">
        ${icon("lock", 14)}<span class="grow">面板处于只读模式，写入类工具会被拒绝。</span></div>` : ""}
      <div class="hub-sec">客户端配置</div>
      <pre class="code-block">${esc(snippet)}</pre>
      <div class="inline-form" style="margin-top:10px">
        <button class="btn sm" id="copySnippet">${icon("copy", 12)} 复制配置</button>
      </div>
    </div>
  </div>`;
}

function tokenCard(view, tokens) {
  return `<div class="card">
    <div class="card-head">
      <div class="grow"><h2>令牌</h2>
        <p>一台设备一个。绑到中枢 Profile 的令牌只能走那个 Profile，其余令牌只调用面板工具</p></div>
      <button class="btn sm primary" id="newToken">${icon("plus", 12)} 新建令牌</button>
    </div>
    ${tokens.length ? `<div class="table-wrap"><table class="table">
      <thead><tr>
        <th style="width:30%">名称</th><th style="width:30%">用途</th>
        <th style="width:14%">最近使用</th><th style="width:10%">调用</th><th style="width:16%"></th>
      </tr></thead>
      <tbody>${tokens.map(tokenRow).join("")}</tbody>
    </table></div>` : `<div class="card-body" style="padding-top:0">
      <div class="empty" style="padding:26px 0">${icon("key", 20)}
        <div>还没有令牌。没有令牌时 <span class="mono">/mcp</span> 一律返回 401。</div></div>
    </div>`}
    <div class="card-body" style="padding-top:10px">
      <div class="hint">存放位置：<span class="mono">${esc(view.path || "仅内存（演示模式）")}</span>
        · 文件里只有 SHA-256 摘要，令牌本身创建后无法再读出来</div>
    </div>
  </div>`;
}

function tokenRow(token) {
  let reach;
  if (token.profile) {
    const profile = findProfile(token.profile);
    reach = `<span class="pill">中枢 · ${esc(profile ? profile.label : token.profile)}</span>`;
  } else {
    reach = (token.scopes || []).map((scope) =>
      `<span class="pill outline mono" style="font-size:10px">${esc(scope)}</span>`).join(" ");
  }
  return `<tr>
    <td><div class="small"><b>${esc(token.name)}</b></div>
      <div class="mono small muted-2">${esc(token.prefix)}…</div></td>
    <td><div class="inline-form" style="flex-wrap:wrap;gap:4px">${reach}</div></td>
    <td class="small muted">${token.lastUsed ? esc(relTime(token.lastUsed)) : "从未"}</td>
    <td class="small mono">${Number(token.calls) || 0}</td>
    <td><div class="acts">
      <button class="btn ghost sm" data-revoke="${esc(token.id)}" data-name="${esc(token.name)}"
        title="撤销这个令牌">${icon("trash", 13)} 撤销</button>
    </div></td>
  </tr>`;
}

async function toggle(root) {
  const next = !S.mcp.enabled;
  try {
    await post("/api/app/settings", { mcp: next });
    toast(next ? "MCP 已打开" : "MCP 已关闭", next ? "ok" : "");
    await load(root);
  } catch (err) {
    toast(err.message, "bad");
  }
}

async function revoke(root, id, name) {
  const ok = await confirmDialog({
    title: "撤销令牌",
    body: `撤销后 <b>${esc(name)}</b> 立刻失去访问权，正在使用它的工具下一次调用就会收到 401。`,
    confirmText: "撤销",
    danger: true,
  });
  if (!ok) return;
  try {
    await del("/api/mcp/token?id=" + encodeURIComponent(id));
    toast("令牌已撤销", "ok");
    await load(root);
  } catch (err) {
    toast(err.message, "bad");
  }
}

async function newToken(root) {
  const scopes = S.mcp.scopes || [];
  const profiles = S.hub.profiles || [];

  const payload = await formModal({
    title: "新建 MCP 令牌",
    submitText: "创建",
    body: `<div class="field">
        <label>名称</label>
        <input class="input" id="tkName" placeholder="例如 笔记本、Claude Desktop" maxlength="40" autocomplete="off">
        <div class="hint">用来分辨是哪台设备在用；丢了只撤销这一条。</div>
      </div>
      <div class="field">
        <label>用途</label>
        <select class="select" id="tkTarget">
          <option value="">面板工具（Tailscale）</option>
          ${profiles.map((profile) => `<option value="${esc(profile.id)}">中枢 · ${esc(profile.label)}</option>`).join("")}
        </select>
        <div class="hint" id="tkTargetHint">只能调用本页列出的面板工具，权限按下面勾选。</div>
      </div>
      <div class="field" id="tkScopes">
        <label>权限</label>
        <div class="scope-picks">
          ${scopes.map((scope) => `<label class="scope-pick">
            <input type="checkbox" data-scope="${esc(scope.id)}" ${scope.id === "read" ? "checked" : ""}>
            <span><b>${esc(scope.label)}</b> <span class="mono small muted-2">${esc(scope.id)}</span>
              <span class="dsc">${esc(scope.desc)}</span></span>
          </label>`).join("")}
        </div>
      </div>`,
    onMount: (host) => {
      const target = host.querySelector("#tkTarget");
      const hint = host.querySelector("#tkTargetHint");
      target.addEventListener("change", () => {
        const chosen = profiles.find((item) => item.id === target.value);
        host.querySelector("#tkScopes").hidden = Boolean(chosen);
        hint.textContent = chosen
          ? `端点 ${chosen.endpoint}；权限由 Profile 决定，不受下面勾选影响。`
          : "只能调用本页列出的面板工具，权限按下面勾选。";
      });
    },
    collect: (host) => {
      const profile = host.querySelector("#tkTarget").value;
      return {
        name: host.querySelector("#tkName").value.trim(),
        profile,
        scopes: profile ? [] : [...host.querySelectorAll("input[data-scope]:checked")]
          .map((input) => input.dataset.scope),
      };
    },
  });
  if (!payload) return;
  if (!payload.name) {
    toast("请给令牌起个名字", "bad");
    return;
  }
  if (!payload.profile && !payload.scopes.length) {
    toast("至少选一个权限", "bad");
    return;
  }
  try {
    const created = await post("/api/mcp/token", payload);
    await showSecret(created.token, payload.profile);
    await load(root);
  } catch (err) {
    toast(err.message, "bad");
  }
}

/* The secret exists in this one response and nowhere else; the modal stays open
   until the person has copied it, and the copy button works from inside it. */
function showSecret(secret, profile) {
  const profileRow = profile ? findProfile(profile) : null;
  const endpoint = profileRow ? profileRow.endpoint : (S.mcp ? S.mcp.endpoint : "");
  return modal({
    title: "令牌已创建",
    body: `<div class="hint" style="margin-bottom:8px">
        这是它唯一一次出现在屏幕上。关掉之后只能重新创建。</div>
      <pre class="code-block" id="secretBox">${esc(secret)}</pre>
      ${endpoint ? `<div class="hint" style="margin-top:10px">
        端点：<span class="mono">${esc(endpoint)}</span></div>` : ""}
      <div class="inline-form" style="margin-top:10px">
        <button class="btn sm primary" id="copySecret">${icon("copy", 12)} 复制令牌</button>
        <button class="btn sm" id="copyPair">${icon("copy", 12)} 复制端点 + 令牌</button>
      </div>`,
    actions: [{ label: "完成", value: "ok", kind: "ghost" }],
    onMount: (host) => {
      const button = host.querySelector("#copySecret");
      button.addEventListener("click", () => {
        copy(secret, "令牌已复制");
        button.innerHTML = `${icon("check", 12)} 已复制`;
      });
      host.querySelector("#copyPair").addEventListener("click", () => {
        copy(`${endpoint}\nAuthorization: Bearer ${secret}`, "端点与令牌已复制");
      });
    },
  });
}
