/* 日志: what the panel actually did, and what it refused to do.
 *
 * The table is append-only and newest-first, because that is how someone reads
 * it after something went wrong: start at the top, scroll until it looks normal.
 */

import { S } from "../state.js";
import { get, del } from "../api.js";
import { esc, icon, toast, confirmDialog, prettyPath } from "../ui.js";

export const meta = {
  id: "logs",
  title: "日志",
  subtitle: () => {
    const log = S.log;
    if (!log) return "写操作、认证与 MCP 调用的记录";
    const where = log.persistent ? prettyPath(log.path) : "仅本次运行（演示模式）";
    return `最近 ${esc(log.total)} 条 · ${esc(where)}`;
  },
};

const FILTERS = [
  { id: "", label: "全部" },
  { id: "panel", label: "面板" },
  { id: "mcp", label: "MCP" },
  { id: "guard", label: "审计" },
  { id: "auth", label: "登录" },
  { id: "error", label: "失败" },
];

/* Raw ids stay available in the tooltip; the table itself should be readable. */
const LABELS = {
  "panel.settings": "保存面板设置",
  "panel.key": "重置访问口令",
  "panel.restart": "重启面板",
  "device.name": "重命名设备",
  "device.tags": "改设备标签",
  "device.authorized": "批准 / 吊销设备",
  "device.key": "改密钥过期",
  "device.routes": "改子网路由",
  "device.delete": "删除设备",
  "acl.save": "写入访问策略",
  "dns.preferences": "改 DNS 偏好",
  "dns.nameservers": "改域名服务器",
  "dns.searchpaths": "改搜索域",
  "key.create": "创建认证密钥",
  "key.delete": "吊销认证密钥",
  "account.token": "保存 API 令牌",
  "account.token.clear": "清除 API 令牌",
  "local.prefs": "改本机偏好",
  "local.conn": "连接 / 断开 tailscale",
  "tailnet.settings": "改 tailnet 设置",
  "mcp.token.create": "创建 MCP 令牌",
  "mcp.token.revoke": "撤销 MCP 令牌",
  "guard.shadow": "影子审计（只记录）",
  "guard.review": "审计挂起，等待人工",
  "guard.deny": "审计拒绝",
  "guard.approve": "人工批准",
  "guard.reject": "人工拒绝",
  "guard.settings": "修改审计设置",
  "guard.model.test": "测试审计模型",
  "guard.error": "审计引擎异常",
  "log.clear": "清空日志",
  "auth.login": "面板登录",
  "auth.mcp": "MCP 认证失败",
};

let kind = "";
let query = "";
let revision = 0;
let limit = 200;

export async function render(root) {
  root.innerHTML = shell();
  bind(root);
  await load(root);
}

function shell() {
  return `<div class="stack log-page">
    <div class="toolbar">
      <div class="search-inline grow">
        ${icon("search", 14)}
        <input class="input" id="logSearch" aria-label="搜索日志" placeholder="搜索动作、设备、令牌名、错误…" autocomplete="off" spellcheck="false" value="${esc(query)}">
      </div>
      <div class="filters">
        ${FILTERS.map((f) => `<button data-kind="${f.id}" aria-pressed="${f.id === kind}">${esc(f.label)}</button>`).join("")}
      </div>
      <button class="btn sm" id="logReload">${icon("refresh", 12)} 刷新</button>
      <button class="btn sm ghost" id="logClear">${icon("trash", 12)} 清空</button>
    </div>
    <div class="card"><div id="logBody"><div class="card-body"><div class="sk" style="height:200px"></div></div></div></div>
    <div class="toolbar">
      <span id="logSummary" class="small muted grow" role="status"></span>
      <button id="logMore" class="btn sm" hidden>加载更多</button>
    </div>
    <p class="small muted-2">
      显示最近 2,000 条记录。操作、认证与 MCP 调用会写入日志，来源和耗时以实际记录为准。
    </p>
  </div>`;
}

function bind(root) {
  const body = root.querySelector("#logBody");
  let timer = 0;
  root.querySelectorAll("[data-kind]").forEach((btn) => {
    btn.addEventListener("click", () => {
      kind = btn.dataset.kind;
      clearTimeout(timer);
      limit = 200;
      root.querySelectorAll("[data-kind]").forEach((other) =>
        other.setAttribute("aria-pressed", other.dataset.kind === kind ? "true" : "false"));
      load(root);
    });
  });
  root.querySelector("#logSearch").addEventListener("input", (ev) => {
    query = ev.target.value;
    revision++;
    limit = 200;
    root.querySelector("#logMore").hidden = true;
    clearTimeout(timer);
    timer = setTimeout(() => { if (body.isConnected) load(root); }, 250);
  });
  root.querySelector("#logReload").addEventListener("click", () => {
    clearTimeout(timer);
    load(root);
  });
  root.querySelector("#logMore").addEventListener("click", () => {
    limit = Math.min(2000, limit + 200);
    load(root);
  });
  root.querySelector("#logClear").addEventListener("click", () => clear(root));
}

async function load(root) {
  const body = root.querySelector("#logBody");
  if (!body) return;
  const current = ++revision;
  const more = root.querySelector("#logMore");
  const summary = root.querySelector("#logSummary");
  more.hidden = true;
  summary.textContent = "正在读取…";
  try {
    const params = new URLSearchParams({ limit: String(limit) });
    if (kind) params.set("kind", kind);
    if (query.trim()) params.set("q", query.trim());
    const page = await get("/api/log?" + params.toString());
    if (current !== revision || !body.isConnected) return;
    S.log = page;
  } catch (err) {
    if (current !== revision || !body.isConnected) return;
    summary.textContent = "读取失败，请刷新重试";
    body.innerHTML = `<div class="card-body"><div class="result-line bad">${icon("alert", 14)}
      <span class="grow">读取日志失败：${esc(err.hint || err.message)}</span></div></div>`;
    return;
  }
  body.innerHTML = table(S.log.entries || []);
  const shown = (S.log.entries || []).length;
  const matched = S.log.matched ?? shown;
  summary.textContent = `已显示 ${shown} 条，匹配 ${matched} 条`;
  more.hidden = shown >= matched || limit >= 2000;
  const sub = document.getElementById("psub");
  if (sub && S.view === "logs") sub.innerHTML = meta.subtitle();
}

function table(entries) {
  if (!entries.length) {
    return `<div class="card-body"><div class="empty">${icon("wrap", 22)}
      <div>${query || kind ? "没有匹配的记录" : "还没有记录。改一次设置或点一次设备操作就会出现在这里。"}</div>
    </div></div>`;
  }
  return `<div class="table-wrap"><table class="table">
    <thead><tr>
      <th style="width:11%">时间</th>
      <th style="width:11%">来源</th>
      <th style="width:26%">动作</th>
      <th style="width:17%">对象</th>
      <th style="width:10%">结果</th>
      <th style="width:8%">耗时</th>
      <th style="width:12%">来源 IP</th>
    </tr></thead>
    <tbody>${entries.map(row).join("")}</tbody>
  </table></div>`;
}

function row(entry) {
  const isMcp = entry.source === "mcp";
  const isGuard = String(entry.action || "").startsWith("guard.");
  const failed = entry.result && entry.result !== "ok";
  const detail = entry.detail ? JSON.stringify(entry.detail) : "";
  return `<tr title="${esc(detail)}">
    <td class="small mono muted">${esc(clock(entry.ts))}</td>
    <td>${isGuard
      ? `<span class="pill warn">审计</span>`
      : isMcp
        ? `<span class="pill acc">MCP</span>`
        : `<span class="pill outline">面板</span>`}</td>
    <td>
      <div class="small">${esc(label(entry.action))}</div>
      <div class="mono small muted-2" style="font-size:10px">${esc(entry.action)}${entry.actor && entry.actor !== "panel" ? " · " + esc(entry.actor) : ""}</div>
      ${failed && entry.error ? `<div class="small" style="color:var(--bad);font-size:10.5px;margin-top:1px">${esc(clip(entry.error, 90))}</div>` : ""}
    </td>
    <td class="mono small">${entry.target ? esc(entry.target) : "—"}</td>
    <td>${failed
      ? `<span class="pill bad" title="${esc(entry.error || "")}">失败</span>`
      : `<span class="pill ok"><span class="dt"></span>成功</span>`}</td>
    <td class="small mono muted">${entry.ms === undefined ? "—" : esc(entry.ms) + "ms"}</td>
    <td class="small mono muted">${esc(entry.ip || "—")}</td>
  </tr>`;
}

function label(action) {
  const text = String(action || "");
  if (LABELS[text]) return LABELS[text];
  if (text.startsWith("mcp.")) return "MCP · " + text.slice(4);
  return text || "—";
}

function clip(text, limit) {
  const value = String(text || "");
  return value.length > limit ? value.slice(0, limit) + "…" : value;
}

function clock(ts) {
  const at = new Date((Number(ts) || 0) * 1000);
  if (Number.isNaN(at.getTime())) return "—";
  const pad = (n) => String(n).padStart(2, "0");
  const time = `${pad(at.getHours())}:${pad(at.getMinutes())}:${pad(at.getSeconds())}`;
  const today = new Date();
  const sameDay = at.toDateString() === today.toDateString();
  return sameDay ? time : `${at.getMonth() + 1}/${at.getDate()} ${time.slice(0, 5)}`;
}

async function clear(root) {
  const ok = await confirmDialog({
    title: "清空日志",
    body: `当前日志和轮转备份都会删除，包括筛选后隐藏的记录。此操作无法撤销，清空动作会保留一条记录。`,
    confirmText: "清空",
    danger: true,
  });
  if (!ok) return;
  try {
    const result = await del("/api/log");
    toast(`已清空 ${result.removed} 条`, "ok");
    await load(root);
  } catch (err) {
    toast(err.message, "bad");
  }
}
