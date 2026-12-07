/* MCP: let other tools work with the tailnet through this panel.
 *
 * The page has one job beyond CRUD: make the permission model obvious. A token
 * is not a password, it is a set of capabilities, and the tool list shows which
 * capability each tool needs — so "why can't my agent delete a device" answers
 * itself.
 */

import { S } from "../state.js";
import { get, post, del } from "../api.js";
import { esc, icon, toast, copy, switchHtml, formModal, modal, confirmDialog, relTime } from "../ui.js";

export const meta = {
  id: "mcp",
  title: "MCP",
  subtitle: () => {
    const view = S.mcp;
    if (!view) return "把面板的能力借给其他工具，不必交出 Tailscale API Key";
    if (!view.enabled) return "已关闭 · 打开后其他工具才能连接";
    return `${view.count} 个令牌 · ${view.tools.length} 个工具 · ${view.endpoint}`;
  },
};

export async function render(root) {
  root.innerHTML = `<div class="stack"><div class="card"><div class="card-body">
    <div class="sk" style="height:220px"></div></div></div></div>`;
  await load(root);
}

async function load(root) {
  try {
    S.mcp = await get("/api/mcp");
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
    <div class="card">
      <div class="card-head">
        <div class="grow">
          <h2>${icon("code", 14)} MCP 服务</h2>
          <p>其他工具在这里调用面板，用的是面板签发的令牌；Tailscale 的 API Key 始终只留在这台机器上</p>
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
          ${icon("alert", 14)}<span class="grow">MCP 已关闭，端点会直接拒绝请求。上面这个开关可以打开。</span></div>`}
        ${view.readonly ? `<div class="result-line warn" style="margin-top:10px">
          ${icon("lock", 14)}<span class="grow">面板处于只读模式，令牌里的写入工具会被拒绝。</span></div>` : ""}
      </div>
    </div>

    <div class="card">
      <div class="card-head">
        <div class="grow"><h2>客户端配置</h2>
          <p>把这段贴进支持 MCP 的客户端（Claude Desktop、Cursor、自己的脚本都一样），URL 指向本机</p></div>
        <button class="btn sm" id="copySnippet">${icon("copy", 12)} 复制配置</button>
      </div>
      <div class="card-body" style="padding-top:0">
        <pre class="code-block">${esc(snippet)}</pre>
      </div>
    </div>

    <div class="card">
      <div class="card-head">
        <div class="grow"><h2>令牌</h2>
          <p>每个令牌一把，按用途分配权限；不用了随时撤销，删掉立刻失效</p></div>
        <button class="btn sm primary" id="newToken">${icon("plus", 12)} 新建令牌</button>
      </div>
      ${tokens.length ? `<div class="table-wrap"><table class="table">
        <thead><tr>
          <th style="width:30%">名称</th><th style="width:30%">权限</th>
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
    </div>

    <div class="card">
      <div class="card-head"><div class="grow"><h2>权限</h2>
        <p>令牌勾了什么，就只出现哪些工具；没勾的工具连列表里都看不到</p></div></div>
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

  root.querySelector("#copyEndpoint").addEventListener("click", () => copy(view.endpoint, "端点已复制"));
  root.querySelector("#copySnippet").addEventListener("click", () => copy(snippet, "配置已复制"));
  root.querySelector("#newToken").addEventListener("click", () => newToken(root));
  root.querySelector("#mcpToggle").addEventListener("click", () => toggle(root));
  root.querySelectorAll("[data-revoke]").forEach((btn) => {
    btn.addEventListener("click", () => revoke(root, btn.dataset.revoke, btn.dataset.name));
  });
}

function tokenRow(token) {
  const scopes = (token.scopes || []).map((scope) =>
    `<span class="pill outline mono" style="font-size:10px">${esc(scope)}</span>`).join(" ");
  return `<tr>
    <td><div class="small"><b>${esc(token.name)}</b></div>
      <div class="mono small muted-2">${esc(token.prefix)}…</div></td>
    <td><div class="inline-form" style="flex-wrap:wrap;gap:4px">${scopes}</div></td>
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
  const payload = await formModal({
    title: "新建 MCP 令牌",
    submitText: "创建",
    body: `<div class="field">
        <label>名称</label>
        <input class="input" id="tkName" placeholder="例如 Claude Desktop、CI 脚本" maxlength="40" autocomplete="off">
        <div class="hint">只用来分辨是谁在用，改不了权限。</div>
      </div>
      <div class="field">
        <label>权限</label>
        <div class="scope-picks">
          ${scopes.map((scope) => `<label class="scope-pick">
            <input type="checkbox" data-scope="${esc(scope.id)}" ${scope.id === "read" ? "checked" : ""}>
            <span><b>${esc(scope.label)}</b> <span class="mono small muted-2">${esc(scope.id)}</span>
              <span class="dsc">${esc(scope.desc)}</span></span>
          </label>`).join("")}
        </div>
      </div>`,
    collect: (host) => ({
      name: host.querySelector("#tkName").value.trim(),
      scopes: [...host.querySelectorAll("input[data-scope]:checked")].map((input) => input.dataset.scope),
    }),
  });
  if (!payload) return;
  try {
    const created = await post("/api/mcp/token", payload);
    await showSecret(created.token);
    await load(root);
  } catch (err) {
    toast(err.message, "bad");
  }
}

/* The secret exists in this one response and nowhere else; the modal stays open
   until the person has copied it, and the copy button works from inside it. */
function showSecret(secret) {
  return modal({
    title: "令牌已创建",
    body: `<div class="hint" style="margin-bottom:8px">
        这是它唯一一次出现在屏幕上。关掉之后只能重新创建。</div>
      <pre class="code-block" id="secretBox">${esc(secret)}</pre>
      <div class="inline-form" style="margin-top:10px">
        <button class="btn sm primary" id="copySecret">${icon("copy", 12)} 复制令牌</button>
      </div>`,
    actions: [{ label: "完成", value: "ok", kind: "ghost" }],
    onMount: (host) => {
      const button = host.querySelector("#copySecret");
      button.addEventListener("click", () => {
        copy(secret, "令牌已复制");
        button.innerHTML = `${icon("check", 12)} 已复制`;
      });
    },
  });
}
