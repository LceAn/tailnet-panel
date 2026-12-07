/* Device list: filters, grouping by connection state, and the drawer entry. */

import { S, hasToken } from "../state.js";
import { loadSnapshot, loadDevices, loadAccount } from "../data.js";
import { esc, icon, bytes, relTime, expiryPill, osLabel, osName, toast, switchHtml, copy } from "../ui.js";
import { openDeviceDrawer } from "../device-drawer.js";

export const meta = {
  id: "devices",
  title: "设备",
  subtitle: () => {
    const rows = deviceRows();
    const online = rows.filter((r) => r.online).length;
    const source = hasToken() ? "控制面 + 本机" : "仅本机可见";
    return `${rows.length} 台设备 · 在线 ${online} · 数据来源：${source}`;
  },
};

const FILTERS = [
  { id: "all", label: "全部" },
  { id: "online", label: "在线" },
  { id: "offline", label: "离线" },
  { id: "relay", label: "走中继" },
  { id: "expiring", label: "密钥告警" },
  { id: "pending", label: "待批准路由" },
  { id: "updates", label: "可更新" },
];

/** Merge control-plane rows with local connection facts (matched by IP). */
export function deviceRows() {
  const peers = (S.snapshot && S.snapshot.peers) || [];
  const byIp = new Map();
  for (const peer of peers) {
    if (peer.ipv4) byIp.set(peer.ipv4, peer);
    if (peer.ipv6) byIp.set(peer.ipv6, peer);
  }
  const enrich = (row) => {
    const local = byIp.get(row.ipv4) || byIp.get(row.ipv6) || null;
    return {
      ...row,
      local,
      online: local ? local.online : Boolean(row.lastSeen && withinMinutes(row.lastSeen, 3)) && row.authorized !== false,
      name: row.hostname || row.name || "",
      pendingRoutes: row.pendingRoutes || [],
    };
  };

  if (hasToken() && S.devices) return S.devices.devices.map(enrich);
  return peers.map((peer) => enrich({
    id: "",
    hostname: peer.host,
    name: peer.host,
    os: peer.os,
    ipv4: peer.ipv4,
    ipv6: peer.ipv6,
    tags: peer.tags || [],
    user: peer.user || "",
    expires: peer.keyExpiry || "",
    keyExpiryDisabled: !peer.keyExpiry,
    authorized: true,
    advertisedRoutes: [],
    enabledRoutes: [],
    isExitNode: peer.exitNode || false,
  }));
}

function withinMinutes(iso, minutes) {
  const at = new Date(iso).getTime();
  if (Number.isNaN(at)) return false;
  return Date.now() - at < minutes * 60000;
}

function matches(row, filter) {
  switch (filter) {
    case "online": return row.online;
    case "offline": return !row.online;
    case "relay": return Boolean(row.local && !row.local.direct && row.local.relay);
    case "expiring": {
      if (row.keyExpiryDisabled) return false;
      const at = new Date(row.expires || "").getTime();
      return !Number.isNaN(at) && at - Date.now() < 30 * 86400000;
    }
    case "pending": return row.pendingRoutes.length > 0;
    case "updates": return Boolean(row.updateAvailable);
    default: return true;
  }
}

function applyQuery(rows, query) {
  const q = query.trim().toLowerCase();
  if (!q) return rows;
  return rows.filter((row) =>
    [row.hostname, row.name, row.ipv4, row.ipv6, row.os, row.user, ...(row.tags || [])]
      .filter(Boolean).join(" ").toLowerCase().includes(q));
}

export function visibleRows() {
  const rows = deviceRows().filter((row) => matches(row, S.filter));
  const searched = applyQuery(rows, S.query);
  return searched.sort((a, b) => (b.online - a.online) || String(a.name).localeCompare(String(b.name)));
}

export async function render(root) {
  root.innerHTML = shellHtml();
  await Promise.all([loadSnapshot(), loadAccount(), hasToken() ? loadDevices() : null]);

  const tbody = root.querySelector("#devRows");
  const paint = () => {
    tbody.innerHTML = rowsHtml();
    root.querySelector("#count").textContent = `${visibleRows().length} / ${deviceRows().length}`;
  };
  paint();

  // Route state is one request per device, so it lands after the first paint.
  if (hasToken() && !S.routesKnown) {
    const note = root.querySelector("#routesNote");
    if (note) note.textContent = "正在读取路由…";
    loadDevices({ routes: true })
      .then(() => { if (document.body.contains(tbody)) paint(); })
      .catch(() => {})
      .finally(() => { const el = root.querySelector("#routesNote"); if (el) el.textContent = ""; });
  }

  root.querySelector("#devSearch").value = S.query;
  root.querySelector("#devSearch").addEventListener("input", (ev) => {
    S.query = ev.target.value;
    paint();
  });
  root.querySelectorAll("[data-filter]").forEach((btn) => {
    btn.setAttribute("aria-pressed", btn.dataset.filter === S.filter ? "true" : "false");
    btn.addEventListener("click", () => {
      S.filter = btn.dataset.filter;
      root.querySelectorAll("[data-filter]").forEach((other) =>
        other.setAttribute("aria-pressed", other.dataset.filter === S.filter ? "true" : "false"));
      paint();
    });
  });

  root.addEventListener("click", (ev) => {
    const act = ev.target.closest("[data-act]");
    if (act) {
      // Address chips carry their own value, so they work without a row index.
      if (act.dataset.act === "copy") {
        ev.stopPropagation();
        copy(act.dataset.value, act.dataset.label || "已复制");
        return;
      }
      const row = visibleRows()[Number(act.dataset.row)];
      if (!row) return;
      ev.stopPropagation();
      handleRowAction(act.dataset.act, row);
      return;
    }
    const tr = ev.target.closest("tr[data-row]");
    if (tr) {
      const row = visibleRows()[Number(tr.dataset.row)];
      if (row) openDeviceDrawer(row, { onChanged: () => loadDevices({ force: true }).then(paint).catch(() => {}) });
    }
  });
}

async function handleRowAction(action, row) {
  if (action === "copy-ip") {
    return copy(row.ipv4 || row.ipv6, "IP 已复制");
  }
  if (action === "drawer") {
    return openDeviceDrawer(row, { onChanged: () => render(document.getElementById("view")) });
  }
  return null;
}

/* The private side of a device: what you would actually type into ssh, a
   browser, or a config file. One line, one click per value — this is the thing
   people copy all day, and picking it out of the IP column character by
   character was the annoying part. */
function addrLine(row) {
  const chips = [];
  const fqdn = row.name && row.name.includes(".") && row.name !== row.hostname ? row.name : "";
  if (fqdn) chips.push(chip(fqdn, "域名已复制"));
  if (row.ipv4) chips.push(chip(row.ipv4, "IPv4 已复制"));
  if (row.ipv6) chips.push(chip(row.ipv6, "IPv6 已复制"));
  if (!chips.length) return "";
  return `<div class="devaddr">${icon("link", 11)}${chips.join(`<span class="dsep">·</span>`)}</div>`;
}

function chip(value, note) {
  return `<button type="button" class="addr" data-act="copy" data-value="${esc(value)}"
    data-label="${esc(note)}" title="点击复制 ${esc(value)}">${esc(value)}</button>`;
}

function shellHtml() {
  const counts = {};
  for (const filter of FILTERS) counts[filter.id] = deviceRows().filter((row) => matches(row, filter.id)).length;
  return `
    <div class="toolbar">
      <div class="search-inline grow">
        ${icon("search", 14)}
        <input class="input" id="devSearch" placeholder="搜索主机名、IP、标签、用户…" autocomplete="off" spellcheck="false">
      </div>
      <div class="filters">
        ${FILTERS.map((f) => `<button data-filter="${f.id}" aria-pressed="${f.id === S.filter}">
          ${esc(f.label)}${counts[f.id] ? `<span class="n">${counts[f.id]}</span>` : ""}
        </button>`).join("")}
      </div>
      <span class="small muted-2" id="count"></span>
      <span class="small muted-2" id="routesNote"></span>
    </div>
    <div class="card">
      <div class="table-wrap">
        <table class="table">
          <thead><tr>
            <th style="width:31%">设备</th>
            <th style="width:14%">IP</th>
            <th style="width:19%">连接</th>
            <th style="width:16%">密钥</th>
            <th style="width:12%">最后在线</th>
            <th style="width:8%"></th>
          </tr></thead>
          <tbody id="devRows">${rowsHtml()}</tbody>
        </table>
      </div>
    </div>
    <p class="small muted-2" style="margin-top:10px">
      点击任意一行打开设备面板。连接状态来自本机 tailscaled；标签、密钥与路由来自控制面。
    </p>`;
}

function rowsHtml() {
  const rows = visibleRows();
  if (!rows.length) {
    const hint = S.query
      ? `没有匹配「${esc(S.query)}」的设备`
      : S.filter !== "all" ? "当前筛选下没有设备" : "还没有设备";
    return `<tr><td colspan="6" class="empty">${icon("search", 22)}<div>${hint}</div></td></tr>`;
  }
  return rows.map((row, index) => {
    const local = row.local;
    let conn = `<span class="small muted-2">未知</span>`;
    if (row.online) {
      conn = local
        ? (local.direct
          ? `<span class="pill ok"><span class="dt"></span>直连</span>
             <div class="small muted-2 mono" style="margin-top:3px">${esc(local.curAddr)}</div>`
          : `<span class="pill warn"><span class="dt"></span>中继</span>
             <div class="small muted-2 mono" style="margin-top:3px">via ${esc(local.relay || "DERP")}</div>`)
        : `<span class="pill ok"><span class="dt"></span>在线</span>`;
    } else {
      conn = `<span class="pill"><span class="dt"></span>离线</span>`;
    }

    const badges = [];
    if (row.isExitNode) badges.push(`<span class="pill acc">出口</span>`);
    if (row.pendingRoutes && row.pendingRoutes.length) {
      badges.push(`<span class="pill warn" title="${esc(row.pendingRoutes.join("\n"))}">待批准 ${row.pendingRoutes.length}</span>`);
    }
    if (row.updateAvailable) badges.push(`<span class="pill outline">可更新</span>`);
    if (row.authorized === false) badges.push(`<span class="pill bad">未授权</span>`);

    return `<tr data-row="${index}" class="clickable">
      <td>
        <div class="devname">
          <div class="os">${esc(osLabel(row.os))}</div>
          <div class="txt">
            <div class="host">
              <span class="dot ${row.online ? "on" : "off"}"></span>
              ${esc(row.name)}
              ${badges.join(" ")}
            </div>
            <div class="sub">${esc(row.user || row.name)}</div>
            ${addrLine(row)}
          </div>
        </div>
      </td>
      <td class="mono small">${esc(row.ipv4 || "—")}</td>
      <td>${conn}</td>
      <td>${expiryPill(row.expires, row.keyExpiryDisabled)}</td>
      <td class="small muted">${esc(row.online ? "在线" : relTime(row.lastSeen || (local && local.lastSeen)) || "—")}</td>
      <td>
        <div class="acts">
          <button class="btn ghost sm" data-act="copy-ip" title="复制 IP">${icon("copy", 13)}</button>
          <button class="btn ghost sm" data-act="drawer" title="打开面板">${icon("chevron", 13)}</button>
        </div>
      </td>
    </tr>`;
  }).join("");
}
