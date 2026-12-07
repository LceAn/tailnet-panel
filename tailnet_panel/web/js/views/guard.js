/* 审计: the screen every tool call goes through.
 *
 * The page has to answer three questions in order, because that is the order
 * the decision happens in: is anything waiting for me (and what exactly would
 * it do), what is the rule set, and is a model helping. The queue is the hero —
 * a pending deletion that nobody notices is worse than no audit at all — so it
 * sits above the configuration and repaints itself while the page is open.
 */

import { S } from "../state.js";
import { get, post } from "../api.js";
import { esc, icon, toast, switchHtml, relTime, copy } from "../ui.js";

export const meta = {
  id: "guard",
  title: "审计",
  subtitle: () => {
    const view = S.guard;
    if (!view) return "规则、模型与人工审批：每一次工具调用都先过这里";
    if (!view.enabled) return "已关闭 · 所有调用直接放行";
    const mode = view.mode === "shadow" ? "影子模式 · 只记录不拦截" : "强制执行";
    const pending = (view.pending || []).length;
    const blocked = (view.stats.deny || 0) + (view.stats.review || 0);
    return `${mode}${pending ? ` · ${pending} 个待审批` : ""} · 拦下 ${blocked} 次`;
  },
};

const LEVEL = { allow: "放行", notice: "提示", review: "需人工", deny: "拒绝" };
const LEVEL_PILL = { allow: "ok", notice: "outline", review: "warn", deny: "bad" };
const STATUS = {
  pending: ["待审批", "warn"],
  approved: ["执行中", "warn"],
  done: ["已执行", "ok"],
  denied: ["已拒绝", "bad"],
  expired: ["已超时", "outline"],
  error: ["执行失败", "bad"],
};

let timer = 0;

export async function render(root) {
  if (timer) { clearInterval(timer); timer = 0; }
  root.innerHTML = `<div class="stack">
    <div class="card"><div class="card-body"><div class="sk" style="height:240px"></div></div></div>`;
  await load(root);
  timer = setInterval(() => {
    if (S.view !== "guard" || !root.querySelector("#gPending")) {
      clearInterval(timer); timer = 0; return;
    }
    if (!document.hidden) load(root, { quiet: true });
  }, 5000);
}

async function load(root, { quiet = false } = {}) {
  try {
    S.guard = await get("/api/guard");
  } catch (err) {
    if (quiet) return;
    root.innerHTML = `<div class="card"><div class="card-body">
      <div class="result-line bad">${icon("alert", 14)}
        <span class="grow">读取审计状态失败：${esc(err.hint || err.message)}</span></div>
    </div></div>`;
    return;
  }
  S.guardPending = (S.guard.pending || []).length;
  if (quiet) {
    refreshParts(root);
    return;
  }
  paint(root);
}

function refreshParts(root) {
  const view = S.guard;
  const stats = root.querySelector("#gStats");
  if (stats) stats.innerHTML = statHtml(view);
  paintPending(root);
  paintRecent(root);
  const sub = document.getElementById("psub");
  if (sub && S.view === "guard") sub.innerHTML = meta.subtitle();
}

/* --------------------------------------------------------------------- paint */
function paint(root) {
  const view = S.guard;
  root.innerHTML = `<div class="stack">
    <div class="toolbar">
      <span class="small muted-2" id="gState">${view.enabled
        ? (view.mode === "shadow" ? "影子模式：正在记录，但不拦截" : "强制执行中")
        : "审计已关闭"}</span>
      <span class="spacer"></span>
      <button class="btn sm" id="gReload">${icon("refresh", 12)} 重新读取</button>
      <button class="btn sm primary" id="gSave">${icon("check", 12)} 保存设置</button>
    </div>
    <div id="gPending"></div>
    ${statusCard(view)}
    ${modelCard(view)}
    ${rulesCard(view)}
    <div id="gRecent"></div>
    <p class="small muted-2">
      审计只在调用发生的地方生效：面板 MCP 与中枢 Profile 的每一次 tools/call。
      ${view.persistent ? `配置存放在 <span class="mono">${esc(view.path)}</span>。`
        : "演示模式下配置只在内存里。"}
    </p>
  </div>`;

  paintPending(root);
  paintRecent(root);
  bind(root);
}

function bind(root) {
  root.querySelector("#gReload").addEventListener("click", () => load(root));
  root.querySelector("#gSave").addEventListener("click", () => save(root));
  root.querySelector("#gEnabled").addEventListener("click", () => toggle(root));
  root.querySelector("#gModelOn").addEventListener("click", () => {
    const sw = root.querySelector("#gModelOn");
    sw.setAttribute("aria-checked", sw.getAttribute("aria-checked") === "true" ? "false" : "true");
  });
  root.querySelector("#gTest").addEventListener("click", () => testModel(root));
}

function statHtml(view) {
  const stats = view.stats || {};
  const pending = (view.pending || []).length;
  return `<div class="stats">
    <div class="stat ok"><div class="n">${stats.allow || 0}</div>
      <div class="l">放行</div><div class="h">读取与查询</div></div>
    <div class="stat"><div class="n">${stats.notice || 0}</div>
      <div class="l">提示</div><div class="h">写操作，附一条审计提示</div></div>
    <div class="stat warn"><div class="n">${pending}</div>
      <div class="l">待审批</div><div class="h">累计挂起 ${stats.review || 0} 次</div></div>
    <div class="stat bad"><div class="n">${stats.deny || 0}</div>
      <div class="l">拒绝</div><div class="h">直接没有执行</div></div>
    <div class="stat"><div class="n">${stats.approve || 0} / ${stats.reject || 0}</div>
      <div class="l">批准 / 拒绝</div><div class="h">自这次启动</div></div>
  </div>`;
}

function statusCard(view) {
  const disabled = view.enabled ? "" : "disabled";
  return `<div class="card">
    <div class="card-head">
      <div class="grow"><h2>${icon("eye", 14)} 自动审计</h2>
        <p>规则离线判定，模型再看一眼，拿不准的交给人在面板上决定</p></div>
      ${switchHtml("gEnabled", view.enabled, false, view.enabled ? "关闭审计" : "打开审计")}
    </div>
    <div class="card-body" style="padding-top:0">
      <div id="gStats">${statHtml(view)}</div>
      <div class="settings-grid" style="margin-top:14px">
        <div class="field">
          <label>执行方式</label>
          <select class="select" id="gMode" ${disabled}>
            <option value="enforce" ${view.mode === "enforce" ? "selected" : ""}>强制执行 — 高危调用挂起等人工</option>
            <option value="shadow" ${view.mode === "shadow" ? "selected" : ""}>影子模式 — 只记录，不拦截</option>
          </select>
          <div class="hint">换规则之前先用影子模式跑两天：日志里会写着「本来会拦」，不会真的拦。</div>
        </div>
        <div class="field">
          <label>等待时间（秒）</label>
          <input class="input" id="gWait" type="number" min="0" max="120"
            value="${Number(view.waitSeconds) || 0}" ${disabled}>
          <div class="hint">0 表示不占住调用：立刻返回审批编号，批准后用
            <span class="mono">approval_status</span> 取结果。填 20 就等 20 秒，期间有人批准就直接返回。</div>
        </div>
      </div>
      <div class="notice" style="margin-top:12px">${icon("info", 13)}
        <div><b>规则</b> 看工具名、参数与上游声明 → <b>模型</b>（可选）只审拿不准的调用 →
          <b>人</b> 批准之后才执行。规则完全离线；模型只能加重谨慎，默认不能替你放行。</div>
      </div>
      ${view.enabled ? "" : `<div class="notice warn" style="margin-top:10px">${icon("alert", 13)}
        <div>审计关掉了：所有调用直接透传，包括删除和导出凭据。打开开关会立刻恢复拦截。</div></div>`}
      <div class="hint" style="margin-top:12px">规则与模型的修改只允许在面板所在的这台机器上保存。</div>
    </div>
  </div>`;
}

/* ------------------------------------------------------------------- pending */
function paintPending(root) {
  const host = root.querySelector("#gPending");
  if (!host) return;
  const view = S.guard;
  const pending = view.pending || [];
  if (!pending.length) {
    host.innerHTML = `<div class="card"><div class="card-body">
      <div class="result-line good">${icon("check", 14)}
        <span class="grow">没有待审批的调用。高危操作会先出现在这里，而不是直接执行。</span>
        <span class="small muted-2">${view.ttlMinutes} 分钟内有效</span>
      </div></div></div>`;
    return;
  }
  host.innerHTML = `<div class="card approval-live">
    <div class="card-head">
      <div class="grow"><h2>${icon("alert", 14)} 待审批 · ${pending.length}</h2>
        <p>这些调用已经发出，但还没有碰到上游；批准后会在后台执行</p></div>
    </div>
    <div class="card-body" style="padding-top:0">
      ${pending.map(pendingRow).join("")}
    </div>
  </div>`;
  host.querySelectorAll("[data-approve]").forEach((btn) => {
    btn.addEventListener("click", () => decide(root, btn.dataset.approve, true, btn));
  });
  host.querySelectorAll("[data-reject]").forEach((btn) => {
    btn.addEventListener("click", () => decide(root, btn.dataset.reject, false, btn));
  });
  host.querySelectorAll("[data-copy-id]").forEach((btn) => {
    btn.addEventListener("click", () => copy(btn.dataset.copyId, "审批编号已复制"));
  });
}

function pendingRow(item) {
  const reasons = (item.reasons || []).filter(Boolean);
  const who = [...new Set([item.profileLabel, item.bindingLabel,
    item.token && `令牌 ${item.token}`, item.ip].filter(Boolean))]
    .map(esc).join(" · ");
  return `<div class="rowline appr">
    <div class="grow">
      <div class="lb">
        <span class="mono">${esc(item.tool)}</span>
        <span class="pill ${LEVEL_PILL[item.level] || "warn"}">${LEVEL[item.level] || item.level}</span>
        <button class="linkbtn mono small" data-copy-id="${esc(item.id)}"
          title="复制审批编号">${esc(item.id)}</button>
      </div>
      <div class="dsc"><b>${esc(item.why || "高风险操作")}</b>${reasons.length
        ? " · " + esc(reasons.join(" · ")) : ""}</div>
      <div class="dsc small muted-2">${who} · ${esc(relTime(item.at) || item.at)}</div>
      <details class="appr-args">
        <summary>参数（敏感字段已打码）</summary>
        <pre class="code-block">${esc(item.preview || "{}")}</pre>
      </details>
    </div>
    <div class="acts">
      <button class="btn sm primary" data-approve="${esc(item.id)}">${icon("check", 12)} 批准并执行</button>
      <button class="btn sm ghost" data-reject="${esc(item.id)}">拒绝</button>
    </div>
  </div>`;
}

async function decide(root, id, approve, button) {
  const row = button.closest(".rowline");
  row.querySelectorAll("button").forEach((btn) => { btn.disabled = true; });
  try {
    await post(approve ? "/api/guard/approve" : "/api/guard/deny", { id, by: "面板" });
    toast(approve ? "已批准，正在执行" : "已拒绝，没有执行", approve ? "ok" : "");
    await load(root, { quiet: true });
  } catch (err) {
    toast(err.message, "bad");
    row.querySelectorAll("button").forEach((btn) => { btn.disabled = false; });
  }
}

/* --------------------------------------------------------------------- model */
function modelCard(view) {
  const model = view.model || {};
  const state = view.modelState || {};
  const last = state.error
    ? `<span class="warn-text">上次失败：${esc(state.error)}</span>`
    : state.action
      ? `上次判定 <span class="pill ${LEVEL_PILL[state.action] || ""}">${LEVEL[state.action] || state.action}</span>
         ${state.reason ? `· ${esc(state.reason)}` : ""} · ${state.ms}ms`
      : "还没有调用过模型。";
  return `<div class="card">
    <div class="card-head">
      <div class="grow"><h2>${icon("spark", 14)} 审计模型</h2>
        <p>第二意见，不是第一名裁判：接任何 OpenAI 兼容接口（OpenAI、DeepSeek、本地 Ollama）</p></div>
      ${switchHtml("gModelOn", Boolean(model.enabled))}
    </div>
    <div class="card-body" style="padding-top:0">
      <div class="settings-grid">
        <div class="field">
          <label>接口地址</label>
          <input class="input mono" id="gEndpoint" placeholder="https://api.openai.com/v1"
            value="${esc(model.endpoint || "")}">
          <div class="hint">填到 <span class="mono">/v1</span> 为止；本地 Ollama 是
            <span class="mono">http://127.0.0.1:11434/v1</span>。</div>
        </div>
        <div class="field">
          <label>模型</label>
          <input class="input mono" id="gModel" placeholder="gpt-4o-mini / deepseek-chat"
            value="${esc(model.model || "")}">
        </div>
        <div class="field">
          <label>API Key</label>
          <input class="input mono" id="gKey" type="password" autocomplete="new-password"
            placeholder="${model.keySet ? `已保存 …${esc(model.keyTail)}，留空则不修改` : "本地模型可以留空"}">
          <div class="hint">只存在这台机器上，不会出现在接口返回或日志里。</div>
        </div>
        <div class="field">
          <label>审哪些调用</label>
          <select class="select" id="gScope">
            <option value="writes" ${model.scope !== "all" ? "selected" : ""}>只看写操作（推荐）</option>
            <option value="all" ${model.scope === "all" ? "selected" : ""}>全部调用，包括读取</option>
          </select>
          <div class="hint">读取调用通常没有必要花一次模型请求。</div>
        </div>
        <div class="field">
          <label>模型出错时</label>
          <select class="select" id="gOnError">
            <option value="rules" ${model.onError !== "review" ? "selected" : ""}>按规则结果执行（快）</option>
            <option value="review" ${model.onError === "review" ? "selected" : ""}>一律转人工（稳）</option>
          </select>
        </div>
        <div class="field">
          <label>超时（秒）</label>
          <input class="input" id="gTimeout" type="number" min="2" max="30"
            value="${Number(model.timeout) || 8}">
        </div>
      </div>
      <label class="scope-pick" style="margin-top:10px">
        <input type="checkbox" id="gCanAllow" ${model.canAllow ? "checked" : ""}>
        <span><b>允许模型把「人工」降为「提示」</b>
          <span class="dsc">默认关闭：模型可以加重谨慎，但不能替你把删除放行。开启后最低也只降到「提示」。</span></span>
      </label>
      <div class="inline-form" style="margin-top:12px">
        <button class="btn sm" id="gTest">${icon("play", 12)} 用一条示例调用测试</button>
        <span class="small muted-2 grow" id="gTestOut">${last}</span>
      </div>
    </div>
  </div>`;
}

async function testModel(root) {
  const out = root.querySelector("#gTestOut");
  const button = root.querySelector("#gTest");
  out.innerHTML = "调用中…";
  button.disabled = true;
  try {
    const answer = await post("/api/guard/test", {});
    if (!answer.ok) {
      out.innerHTML = `<span class="warn-text">失败：${esc(answer.error || "模型没有给出判定")}</span>`;
      return;
    }
    out.innerHTML = `判定 <span class="pill ${LEVEL_PILL[answer.action] || ""}">${esc(LEVEL[answer.action] || answer.action)}</span>
      · 风险 ${esc(answer.risk || "?")} · ${esc(answer.reason || "")} · ${answer.ms}ms`;
  } catch (err) {
    out.innerHTML = `<span class="warn-text">${esc(err.message)}</span>`;
  } finally {
    button.disabled = false;
  }
}

/* --------------------------------------------------------------------- rules */
function rulesCard(view) {
  const custom = view.custom || {};
  return `<div class="card">
    <div class="card-head"><div class="grow"><h2>${icon("shield", 14)} 规则</h2>
      <p>内置规则按工具名匹配，离线生效；下面三张名单叠加在它上面</p></div></div>
    <div class="table-wrap"><table class="table">
      <thead><tr><th style="width:15%">级别</th><th style="width:22%">规则</th>
        <th style="width:23%">说明</th><th>匹配</th></tr></thead>
      <tbody>${(view.rules || []).map((rule) => `<tr>
        <td><span class="pill ${LEVEL_PILL[rule.level]}">${LEVEL[rule.level]}</span></td>
        <td class="mono small">${esc(rule.id)}</td>
        <td class="small">${esc(rule.why)}</td>
        <td class="mono small muted-2">${esc(rule.patterns.join("  "))}</td>
      </tr>`).join("")}</tbody>
    </table></div>
    <div class="card-body">
      <div class="settings-grid">
        <div class="field">
          <label>强制拒绝（每行一个）</label>
          <textarea class="textarea mono" id="gDeny" rows="3"
            placeholder="*prod*">${esc((custom.deny || []).join("\n"))}</textarea>
          <div class="hint">连人工审批都不给，直接拒绝。适合「永远不要发生」的动作。</div>
        </div>
        <div class="field">
          <label>需要人工（每行一个）</label>
          <textarea class="textarea mono" id="gReview" rows="3"
            placeholder="deploy_*">${esc((custom.review || []).join("\n"))}</textarea>
          <div class="hint">挂起，等你在面板上点批准。</div>
        </div>
        <div class="field">
          <label>始终放行（每行一个）</label>
          <textarea class="textarea mono" id="gAllow" rows="3"
            placeholder="delete_draft">${esc((custom.allow || []).join("\n"))}</textarea>
          <div class="hint">用来消除误伤。不能绕过内置的两条拒绝规则：删组织、导凭据。</div>
        </div>
      </div>
      <div class="hint" style="margin-top:10px">通配符用 <span class="mono">*</span>，匹配的是工具名（不含账号前缀），
        例如 <span class="mono">*delete*</span>、<span class="mono">gh-work__*</span> 不生效。</div>
    </div>
  </div>`;
}

/* -------------------------------------------------------------------- recent */
function paintRecent(root) {
  const host = root.querySelector("#gRecent");
  if (!host) return;
  const recent = (S.guard.recent || []).slice(0, 12);
  host.innerHTML = `<div class="card">
    <div class="card-head"><div class="grow"><h2>最近判定</h2>
      <p>批准、拒绝、超时与执行结果；完整历史在「日志」页的审计筛选里</p></div></div>
    ${recent.length ? `<div class="table-wrap"><table class="table">
      <thead><tr><th style="width:12%">时间</th><th style="width:26%">工具</th>
        <th style="width:12%">结果</th><th>原因</th></tr></thead>
      <tbody>${recent.map(recentRow).join("")}</tbody></table></div>`
      : `<div class="card-body"><div class="empty" style="padding:20px 0">
        ${icon("clock", 20)}<div>还没有经过人工的调用。</div></div></div>`}
  </div>`;
}

function recentRow(item) {
  const [label, pill] = STATUS[item.status] || [item.status, "outline"];
  const note = item.error || item.why || "";
  return `<tr>
    <td class="small mono muted">${esc(relTime(item.at) || "—")}</td>
    <td><div class="small mono">${esc(item.tool)}</div>
      <div class="small muted-2">${esc(item.bindingLabel || item.profileLabel || "面板工具")}
        ${item.decidedBy ? " · " + esc(item.decidedBy) : ""}</div></td>
    <td><span class="pill ${pill}">${esc(label)}</span></td>
    <td class="small muted">${esc(note)}</td>
  </tr>`;
}

/* ---------------------------------------------------------------------- save */
function lines(value) {
  return value.split("\n").map((part) => part.trim()).filter(Boolean);
}

async function save(root) {
  const button = root.querySelector("#gSave");
  const modelOn = root.querySelector("#gModelOn").getAttribute("aria-checked") === "true";
  const model = {
    enabled: modelOn,
    endpoint: root.querySelector("#gEndpoint").value.trim(),
    model: root.querySelector("#gModel").value.trim(),
    scope: root.querySelector("#gScope").value,
    onError: root.querySelector("#gOnError").value,
    timeout: Number(root.querySelector("#gTimeout").value) || 8,
    canAllow: root.querySelector("#gCanAllow").checked,
  };
  const key = root.querySelector("#gKey").value.trim();
  if (key) model.key = key;  // omitted means "keep the stored key"

  const body = {
    mode: root.querySelector("#gMode").value,
    waitSeconds: Number(root.querySelector("#gWait").value) || 0,
    deny: lines(root.querySelector("#gDeny").value),
    review: lines(root.querySelector("#gReview").value),
    allow: lines(root.querySelector("#gAllow").value),
    model,
  };
  button.disabled = true;
  try {
    await post("/api/guard", body);
    toast("审计设置已保存", "ok");
    await load(root);
  } catch (err) {
    toast(err.message, "bad");
  } finally {
    button.disabled = false;
  }
}

async function toggle(root) {
  const sw = root.querySelector("#gEnabled");
  const next = sw.getAttribute("aria-checked") !== "true";
  sw.disabled = true;
  try {
    await post("/api/guard", { enabled: next });
    toast(next ? "审计已打开" : "审计已关闭 · 调用将直接放行", next ? "ok" : "bad");
    await load(root);
  } catch (err) {
    toast(err.message, "bad");
    sw.disabled = false;
  }
}
