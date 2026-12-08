/* 代码托管: the GitHub and Gitee accounts the hub holds credentials for.
 *
 * These rows used to live inside the MCP page's 中枢 card, two clicks deep, next
 * to profiles and token minting. But "which accounts does this machine hold, and
 * which tools does each one expose" is its own question — the one you ask when a
 * token is too wide, or when an agent suddenly sees a tool you did not expect.
 * So they get a page, grouped by provider, with the tool list one click away.
 */

import { S } from "../state.js";
import { get, post, del } from "../api.js";
import { esc, icon, toast, confirmDialog } from "../ui.js";
import { bindingForm, showTools } from "./mcp.js";

const PROVIDERS = [
  { id: "github", label: "GitHub", icon: "code",
    hint: "PAT 决定能做什么；中枢只负责转发，不会扩权",
    tokenUrl: "https://github.com/settings/tokens" },
  { id: "gitee", label: "Gitee", icon: "code",
    hint: "私人令牌；远程 MCP 地址是 https://api.gitee.com/mcp",
    tokenUrl: "https://gitee.com/profile/personal_access_tokens" },
];

export const meta = {
  id: "repos",
  title: "代码托管",
  subtitle: () => {
    const bindings = (S.hub && S.hub.bindings) || [];
    const gh = bindings.filter((item) => item.kind === "github").length;
    const gitee = bindings.filter((item) => item.kind === "gitee").length;
    if (!gh && !gitee) return "GitHub 与 Gitee 的账号、凭据和工具清单";
    return [gh ? `${gh} 个 GitHub` : "", gitee ? `${gitee} 个 Gitee` : ""]
      .filter(Boolean).join(" · ");
  },
};

export async function render(root) {
  root.innerHTML = `<div class="stack"><div class="card"><div class="card-body">
    <div class="sk" style="height:180px"></div></div></div></div>`;
  await load(root);
}

async function load(root) {
  try {
    S.hub = await get("/api/hub");
  } catch (err) {
    root.innerHTML = `<div class="card"><div class="card-body">
      <div class="result-line bad">${icon("alert", 14)}
        <span class="grow">读取账号失败：${esc(err.hint || err.message)}</span></div>
    </div></div>`;
    return;
  }
  paint(root);
}

function paint(root) {
  const bindings = (S.hub && S.hub.bindings) || [];
  const profiles = (S.hub && S.hub.profiles) || [];

  root.innerHTML = `<div class="stack">
    ${PROVIDERS.map((provider) => providerCard(provider, bindings, profiles)).join("")}
    <div class="card">
      <div class="card-head"><div class="grow"><h2>${icon("info", 14)} 它们怎么被用到</h2></div></div>
      <div class="card-body" style="padding-top:0">
        <div class="hint">
          账号本身不直接对客户端开放。要让它出现在 <span class="mono">/mcp/p/&lt;Profile&gt;</span> 上，
          得先把账号编进一个 Profile（在「MCP」页），再给那台设备签发绑定该 Profile 的令牌。
          一个 Profile 里有两个以上账号时，工具名会带账号前缀，例如
          <span class="mono">gh-work__list_repos</span>。
        </div>
        ${bindings.length ? `<div class="hint" style="margin-top:8px">
          这些账号的每一次调用都会先过审计：删除、改权限、导出会被挂起等人工。</div>` : ""}
      </div>
    </div>
  </div>`;

  root.querySelectorAll("[data-add]").forEach((btn) => {
    btn.addEventListener("click", () =>
      bindingForm(root, null, { reload: load, kind: btn.dataset.add }));
  });
  root.querySelectorAll("[data-test]").forEach((btn) => {
    btn.addEventListener("click", () => testAccount(root, btn));
  });
  root.querySelectorAll("[data-edit]").forEach((btn) => {
    const item = bindings.find((row) => row.id === btn.dataset.edit);
    btn.addEventListener("click", () => bindingForm(root, item, { reload: load }));
  });
  root.querySelectorAll("[data-del]").forEach((btn) => {
    btn.addEventListener("click", () => removeAccount(root, btn.dataset.del));
  });
}

function providerCard(provider, bindings, profiles) {
  const rows = bindings.filter((item) => item.kind === provider.id);
  return `<div class="card">
    <div class="card-head">
      <div class="grow"><h2>${icon(provider.icon, 14)} ${esc(provider.label)}</h2>
        <p>${esc(provider.hint)}</p></div>
      <span class="inline-form">
        <span class="pill ${rows.length ? "outline" : ""}">${rows.length} 个账号</span>
        <button class="btn sm" data-add="${provider.id}">${icon("plus", 12)} 添加账号</button>
      </span>
    </div>
    <div class="card-body" style="padding-top:0">
      ${rows.length ? rows.map((row) => accountRow(row, profiles)).join("") : `
        <div class="empty" style="padding:20px 0">${icon("key", 18)}
          <div>还没有 ${esc(provider.label)} 账号。
            <div class="small muted-2" style="margin-top:6px">
              令牌在
              <a class="link" href="${esc(provider.tokenUrl)}" target="_blank" rel="noreferrer">
                这里生成 ↗</a>，只存在这台机器上。</div>
          </div></div>`}
    </div>
  </div>`;
}

function accountRow(row, profiles) {
  const used = profiles.filter((profile) => (profile.bindings || []).includes(row.id));
  let host = row.url || "";
  try { host = new URL(row.url).host; } catch { /* keep the raw string */ }
  return `<div class="rowline">
    <div class="grow">
      <div class="lb">${esc(row.label || row.id)}
        <span class="mono small muted-2">${esc(row.id)}</span>
        ${row.readonly ? `<span class="pill">只读</span>` : ""}
        ${row.credentialSet ? "" : `<span class="pill warn">缺凭据</span>`}
      </div>
      <div class="dsc">${esc(host)}
        ${used.length ? ` · 用于 ${used.map((p) => esc(p.label || p.id)).join("、")}`
          : " · 还没编进 Profile"}</div>
    </div>
    <span class="inline-form">
      <button class="btn sm ghost" data-test="${esc(row.id)}">${icon("refresh", 11)} 测试</button>
      <button class="btn sm ghost" data-edit="${esc(row.id)}">编辑</button>
      <button class="btn sm ghost" data-del="${esc(row.id)}">${icon("trash", 11)}</button>
    </span>
  </div>`;
}

async function testAccount(root, button) {
  const id = button.dataset.test;
  const original = button.innerHTML;
  button.disabled = true;
  button.innerHTML = `${icon("refresh", 11)} 连接中…`;
  try {
    const result = await post("/api/hub/test?id=" + encodeURIComponent(id), {});
    toast(`连上了，${result.count} 个工具 · ${result.ms} ms`, "ok");
    showTools(id, result);
  } catch (err) {
    toast(err.hint || err.message, "bad");
  } finally {
    button.disabled = false;
    button.innerHTML = original;
  }
}

async function removeAccount(root, id) {
  const row = ((S.hub && S.hub.bindings) || []).find((item) => item.id === id) || {};
  const users = ((S.hub && S.hub.profiles) || [])
    .filter((profile) => (profile.bindings || []).includes(id));
  const ok = await confirmDialog({
    title: "删除账号",
    body: `删除 <b>${esc(row.label || id)}</b> 会同时从
      ${users.length ? users.map((p) => `<b>${esc(p.label || p.id)}</b>`).join("、") : "所有 Profile"}
      里移除它，客户端下次 <span class="mono">tools/list</span> 就看不到它的工具了。凭据随记录一起删除。`,
    confirmText: "删除",
    danger: true,
  });
  if (!ok) return;
  try {
    await del("/api/hub/binding?id=" + encodeURIComponent(id));
    toast("账号已删除", "ok");
    await load(root);
  } catch (err) {
    toast(err.hint || err.message, "bad");
  }
}
