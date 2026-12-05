/* Overview: how the tailnet is doing right now, and what needs attention. */

import { S, hasToken, emit } from "../state.js";
import { loadSnapshot, loadAccount, loadDevices } from "../data.js";
import { mountNetcheck } from "../netcheck.js";
import { esc, icon, bytes, relTime, daysUntil, num, toast } from "../ui.js";
import { deviceRows } from "./devices.js";

export const meta = {
  id: "overview",
  title: "概览",
  subtitle: () => {
    const snap = S.snapshot;
    if (!snap) return "正在读取本机状态…";
    return `tailnet <code>${esc(snap.tailnet || "—")}</code> · 客户端 <code>${esc(String(snap.version || "").split("-t")[0])}</code> · ${esc(snap.backendState || "")}`;
  },
};

const SEV_ORDER = { bad: 0, warn: 1, info: 2 };

function attentionItems() {
  const rows = deviceRows();
  const items = [];

  if (!hasToken()) {
    items.push({
      sev: "info", icon: "lock", view: "account",
      t: "还没有配置 API 令牌",
      s: "现在只能看到本机视角。配置一次令牌后可管理远端设备、DNS 与访问策略。",
      go: "配置",
    });
  }

  const expiring = rows.filter((row) => {
    if (row.keyExpiryDisabled) return false;
    const days = daysUntil(row.expires);
    return days != null && days <= 30;
  });
  if (expiring.length) {
    const bad = expiring.filter((row) => daysUntil(row.expires) <= 7);
    items.push({
      sev: bad.length ? "bad" : "warn", icon: "key", view: "devices", filter: "expiring",
      t: `${expiring.length} 台设备密钥 30 天内到期`,
      s: expiring.slice(0, 4).map((row) => `${row.name} ${describeDays(daysUntil(row.expires))}`).join(" · ")
        + (expiring.length > 4 ? ` 等 ${expiring.length} 台` : ""),
      go: "查看设备",
    });
  }

  const pending = rows.filter((row) => row.pendingRoutes.length);
  if (pending.length) {
    const count = pending.reduce((sum, row) => sum + row.pendingRoutes.length, 0);
    items.push({
      sev: "warn", icon: "route", view: "devices", filter: "pending",
      t: `${count} 条子网路由等待批准`,
      s: pending.map((row) => `${row.name}：${row.pendingRoutes.join("、")}`).slice(0, 3).join(" · "),
      go: "去批准",
    });
  }

  const unauth = rows.filter((row) => row.authorized === false);
  if (unauth.length) {
    items.push({
      sev: "bad", icon: "shield", view: "devices",
      t: `${unauth.length} 台设备未授权`,
      s: unauth.slice(0, 4).map((row) => row.name).join(" · "),
      go: "处理",
    });
  }

  const stale = rows.filter((row) => !row.online && isStale(row.lastSeen, 30));
  if (stale.length) {
    items.push({
      sev: "info", icon: "clock", view: "devices", filter: "offline",
      t: `${stale.length} 台设备超过 30 天没上线`,
      s: stale.slice(0, 4).map((row) => row.name).join(" · "),
      go: "看看",
    });
  }

  const updates = rows.filter((row) => row.updateAvailable);
  if (updates.length) {
    items.push({
      sev: "info", icon: "bolt", view: "devices", filter: "updates",
      t: `${updates.length} 台设备有可用更新`,
      s: updates.slice(0, 4).map((row) => row.name).join(" · "),
      go: "查看",
    });
  }

  return items.sort((a, b) => SEV_ORDER[a.sev] - SEV_ORDER[b.sev]);
}

function describeDays(days) {
  if (days == null) return "";
  if (days < 0) return `已过期 ${Math.abs(days)} 天`;
  if (days === 0) return "今天到期";
  return `${days} 天后`;
}

function isStale(iso, days) {
  if (!iso) return false;
  const at = new Date(iso).getTime();
  if (Number.isNaN(at)) return false;
  return Date.now() - at > days * 86400000;
}

export async function render(root) {
  root.innerHTML = `<div class="stack">
    <div class="stats" id="stats"></div>
    <div class="grid-2">
      <div class="card" id="attnCard"></div>
      <div class="card" id="selfCard"></div>
    </div>
    <div class="card" id="healthCard"></div>
  </div>`;

  paintStats(root);
  paintAttention(root);
  paintSelf(root);

  mountNetcheck(root.querySelector("#healthCard"));

  root.addEventListener("click", (ev) => {
    const item = ev.target.closest("[data-go]");
    if (!item) return;
    emit("go", { view: item.dataset.go, filter: item.dataset.filter || null });
  });

  await Promise.all([loadSnapshot(), loadAccount()]);
  paintStats(root);
  paintAttention(root);
  paintSelf(root);

  if (hasToken() && !S.routesKnown) {
    loadDevices({ routes: true }).then(() => {
      if (!document.body.contains(root)) return;
      paintStats(root);
      paintAttention(root);
    }).catch(() => {});
  }
}

function paintStats(root) {
  const host = root.querySelector("#stats");
  if (!host) return;
  const rows = deviceRows();
  const online = rows.filter((row) => row.online);
  const direct = online.filter((row) => row.local && row.local.direct);
  const relay = online.filter((row) => row.local && !row.local.direct && row.local.relay);
  const attention = attentionItems();

  const cells = [
    { key: "all", label: "设备总数", value: rows.length, hint: hasToken() ? "控制面" : "本机可见" },
    { key: "online", label: "在线", value: online.length, hint: rows.length ? `${Math.round((online.length / rows.length) * 100)}%` : "", tone: "ok" },
    { key: "relay", label: "直连", value: direct.length, hint: direct.length ? "打洞成功" : "无" },
    { key: "relay", label: "走中继", value: relay.length, hint: relay.length ? "DERP 转发" : "无", tone: relay.length ? "warn" : "" },
    { key: "_attention", label: "待处理", value: attention.filter((i) => i.sev !== "info").length, hint: attention.length ? "需关注" : "一切正常", tone: attention.some((i) => i.sev === "bad") ? "bad" : attention.length ? "warn" : "ok" },
  ];

  host.innerHTML = cells.map((cell) => `
    <button class="stat ${cell.tone || ""}" data-stat="${cell.key}" ${cell.key === "_attention" ? `data-go="devices"` : `data-go="devices" data-filter="${cell.key}"`}>
      <div class="n">${num(cell.value)}</div>
      <div class="l">${esc(cell.label)}</div>
      ${cell.hint ? `<div class="h">${esc(cell.hint)}</div>` : ""}
    </button>`).join("");
}

function paintAttention(root) {
  const card = root.querySelector("#attnCard");
  if (!card) return;
  const items = attentionItems();
  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("alert", 14)} 需要处理</h2>
        <p>${items.length ? `${items.length} 项待办` : "没有发现需要处理的事"}</p></div>
    </div>
    ${items.length ? `<div class="attn">${items.map((item) => `
      <div class="attn-item sev-${item.sev}" data-go="${item.view}" data-filter="${item.filter || ""}" role="button" tabindex="0">
        ${icon(item.icon, 15)}
        <div class="grow">
          <div class="t">${esc(item.t)}</div>
          <div class="s">${esc(item.s)}</div>
        </div>
        <span class="go">${esc(item.go)} ${icon("chevron", 12)}</span>
      </div>`).join("")}</div>`
      : `<div class="attn-empty">${icon("check", 22)}<div>密钥、路由与设备授权都没有异常</div></div>`}`;
}

function paintSelf(root) {
  const card = root.querySelector("#selfCard");
  if (!card) return;
  const snap = S.snapshot;
  if (!snap) {
    card.innerHTML = `<div class="card-head"><h2>本机</h2></div>
      <div class="card-body"><div class="sk" style="width:60%"></div></div>`;
    return;
  }
  const self = snap.self || {};
  const tone = self.online ? "ok" : "off";
  card.innerHTML = `
    <div class="hero">
      <div class="ring ${self.online ? "" : "off"}">${icon(self.online ? "wifi" : "alert", 20)}</div>
      <div class="grow">
        <h2>${esc(self.host || "本机")}</h2>
        <div class="sub">${esc(self.ipv4 || "—")} · ${esc(self.user || "")}</div>
      </div>
      <span class="pill ${self.online ? "ok" : "bad"}"><span class="dt"></span>${esc(snap.backendState || "unknown")}</span>
    </div>
    <div class="card-body" style="padding-top:0">
      <div class="fact-grid">
        <div class="fact"><div class="k">出口节点</div><div class="v">${esc(self.relay ? "via " + self.relay : "—")}</div></div>
        <div class="fact"><div class="k">MagicDNS</div><div class="v" style="font-size:11px">${esc(self.dns || "—")}</div></div>
        <div class="fact"><div class="k">对端</div><div class="v">${num((snap.peers || []).length)}</div></div>
      </div>
      <div style="display:flex;gap:6px;margin-top:11px;flex-wrap:wrap;align-items:center">
        <button class="btn sm" data-go="local">本机设置</button>
        <button class="btn sm" data-go="network">DNS 与体检</button>
        <span class="small muted-2" style="margin-left:auto">读取于 ${esc(snap.generated || "—")}</span>
      </div>
    </div>`;
}
