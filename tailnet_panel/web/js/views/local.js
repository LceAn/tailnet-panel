/* This machine: connection state, local preferences, and whois lookup. */

import { S } from "../state.js";
import { loadPrefs, loadSnapshot, invalidate } from "../data.js";
import { get, post } from "../api.js";
import { esc, icon, toast, switchHtml, copy } from "../ui.js";

export const meta = {
  id: "local",
  title: "本机设置",
  subtitle: () => {
    const snap = S.snapshot;
    if (!snap) return "读取本机 tailscaled…";
    return `作用于这台机器 · ${esc(snap.self.host || "")} · ${esc(snap.backendState || "")}`;
  },
};

export async function render(root) {
  root.innerHTML = `<div class="stack">
    <div class="card" id="stateCard"></div>
    <div class="grid-2">
      <div class="card" id="prefsCard"></div>
      <div class="card" id="routingCard"></div>
    </div>
    <div class="card" id="whoisCard"></div>
  </div>`;

  await Promise.all([loadSnapshot().catch(() => {}), loadPrefs().catch(() => {})]);
  paintState(root);
  paintPrefs(root);
  paintRouting(root);
  paintWhois(root);
}

const readOnly = () => Boolean(S.health && S.health.readonly);

function paintState(root) {
  const card = root.querySelector("#stateCard");
  const snap = S.snapshot;
  const prefs = S.prefs || {};
  if (!snap) {
    card.innerHTML = `<div class="card-body"><div class="sk" style="width:50%"></div></div>`;
    return;
  }
  const self = snap.self || {};
  const running = prefs.running !== undefined ? prefs.running : snap.backendState === "Running";
  card.innerHTML = `
    <div class="hero">
      <div class="ring ${running ? "" : "off"}">${icon(running ? "wifi" : "alert", 20)}</div>
      <div class="grow">
        <h2>${esc(self.host || "本机")}</h2>
        <div class="sub">${esc(self.ipv4 || "—")} · ${esc(self.user || "")}</div>
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap">
        <button class="btn sm" id="connUp" ${running || readOnly() ? "" : ""}>连接</button>
        <button class="btn sm" id="connDown">断开</button>
      </div>
    </div>
    <div class="card-body" style="padding-top:0">
      <div class="fact-grid">
        <div class="fact"><div class="k">状态</div>
          <div class="v ${running ? "ok" : "warn"}">${esc(snap.backendState || "—")}</div></div>
        <div class="fact"><div class="k">客户端</div>
          <div class="v" style="font-size:11px">${esc(String(snap.version || "").split("-t")[0])}</div></div>
        <div class="fact"><div class="k">DERP</div>
          <div class="v">${esc(self.relay || "直连")}</div></div>
        <div class="fact"><div class="k">主机名</div>
          <div class="v" style="font-size:11px">${esc(prefs.hostname || self.dns || "—")}</div></div>
      </div>
      <div style="display:flex;align-items:center;gap:8px;margin-top:10px;flex-wrap:wrap">
        <span class="small muted-2">MagicDNS：</span>
        <span class="mono small">${esc(self.dns || "—")}</span>
        <button class="btn ghost sm" data-copy="${esc(self.dns || "")}">${icon("copy", 12)}</button>
      </div>
    </div>`;

  const conn = async (action) => {
    try {
      S.prefs = await post("/api/local/conn?action=" + action);
      invalidate("snapshot");
      await loadSnapshot(true);
      toast(action === "up" ? "已连接" : "已断开", "ok");
      paintState(root);
      paintPrefs(root);
    } catch (err) {
      toast("操作失败：" + err.message, "bad");
    }
  };
  card.querySelector("#connUp").addEventListener("click", () => conn("up"));
  card.querySelector("#connDown").addEventListener("click", () => conn("down"));
  card.querySelectorAll("[data-copy]").forEach((el) =>
    el.addEventListener("click", () => el.dataset.copy && copy(el.dataset.copy, "已复制")));
}

function paintPrefs(root) {
  const card = root.querySelector("#prefsCard");
  if (!card) return;
  const prefs = S.prefs;
  if (!prefs) {
    card.innerHTML = `<div class="card-head"><h2>偏好</h2></div>
      <div class="card-body"><div class="sk" style="width:60%"></div></div>`;
    return;
  }

  const rows = [
    ["acceptRoutes", "接受子网路由", "使用其他设备宣告的网段（如办公室 192.168.1.0/24）"],
    ["acceptDNS", "接受 tailnet DNS", "使用 tailnet 的 MagicDNS 与名称服务器"],
    ["shieldsUp", "屏蔽入站连接", "拒绝其他设备主动连进来，只允许本机发起"],
    ["exitNodeAllowLAN", "访问出口节点所在局域网", "走出口节点时仍能访问它所在的本地网段"],
    ["ssh", "Tailscale SSH", "允许通过 tailnet 身份直接 SSH 到这台机器"],
    ["autoUpdate", "自动更新", "保持客户端为最新版本"],
  ];

  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("laptop", 14)} 偏好</h2>
        <p>等价于 <code>tailscale set</code>，立即生效</p></div>
    </div>
    <div class="card-body" style="padding-top:4px">
      ${rows.map(([key, label, desc]) => `
        <div class="rowline">
          <div class="grow">
            <div class="lb">${esc(label)}</div>
            <div class="dsc">${esc(desc)}</div>
          </div>
          ${switchHtml("sw_" + key, Boolean(prefs[key]), readOnly())}
        </div>`).join("")}
    </div>`;

  rows.forEach(([key]) => {
    const sw = card.querySelector("#sw_" + key);
    if (!sw) return;
    sw.addEventListener("click", async () => {
      const next = sw.getAttribute("aria-checked") !== "true";
      sw.setAttribute("aria-checked", next ? "true" : "false");
      try {
        S.prefs = await post("/api/local/prefs", { [key]: next });
        toast("已更新", "ok");
        invalidate("snapshot");
      } catch (err) {
        sw.setAttribute("aria-checked", next ? "false" : "true");
        toast("更新失败：" + err.message, "bad");
      }
    });
  });
}

function paintRouting(root) {
  const card = root.querySelector("#routingCard");
  if (!card) return;
  const prefs = S.prefs;
  const snap = S.snapshot;
  if (!prefs || !snap) {
    card.innerHTML = `<div class="card-head"><h2>出口与宣告</h2></div>
      <div class="card-body"><div class="sk" style="width:70%"></div></div>`;
    return;
  }

  const exitOptions = (snap.peers || []).filter((peer) => peer.exitOption && peer.ipv4);
  const currentExit = prefs.exitNode || "";

  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("route", 14)} 出口与宣告</h2>
        <p>本机用谁出网，以及本机替谁转发</p></div>
    </div>
    <div class="card-body" style="padding-top:4px">
      <div class="field" style="margin-bottom:10px">
        <label>出口节点</label>
        <div class="inline-form">
          <select class="select" id="exitSel" ${readOnly() ? "disabled" : ""}>
            <option value="">不使用（直接出网）</option>
            ${exitOptions.map((peer) => `<option value="${esc(peer.ipv4)}" ${peer.ipv4 === currentExit ? "selected" : ""}>
              ${esc(peer.host)} · ${esc(peer.ipv4)}</option>`).join("")}
          </select>
          <button class="btn" id="exitSave">应用</button>
        </div>
        <div class="hint">${currentExit
          ? `当前经 <code>${esc(currentExit)}</code> 出网。切换后会短暂断流。`
          : "当前直接出网。"}</div>
      </div>

      <div class="rowline">
        <div class="grow">
          <div class="lb">宣告为出口节点</div>
          <div class="dsc">让其他设备可以把流量交给你转发</div>
        </div>
        ${switchHtml("swAdvExit", Boolean(prefs.advertiseExitNode), readOnly())}
      </div>

      <div style="margin-top:10px">
        <div class="lb" style="font-size:12px;font-weight:600">宣告子网路由</div>
        <div class="dsc" style="margin-bottom:6px">让其他设备能访问你所在的这些网段</div>
        <div id="advList"></div>
        <div class="inline-form" style="margin-top:8px">
          <input class="input mono" id="advInput" placeholder="192.168.1.0/24" autocomplete="off" spellcheck="false">
          <button class="btn" id="advAdd">${icon("plus", 12)} 添加</button>
          <button class="btn primary" id="advSave" disabled>保存</button>
        </div>
        <div class="hint" style="margin-top:6px">
          宣告后还要在「设备」里批准，其他设备才真的能走这条路由。
        </div>
      </div>
    </div>`;

  const draft = [...(prefs.advertiseRoutes || [])];
  const paintList = () => {
    const list = card.querySelector("#advList");
    list.innerHTML = draft.length
      ? draft.map((route, index) => `<div class="list-item">
          <span class="mono">${esc(route)}</span><div class="grow"></div>
          ${readOnly() ? "" : `<button class="btn ghost sm" data-adv="${index}">${icon("x", 12)}</button>`}
        </div>`).join("")
      : `<div class="small muted">没有宣告任何网段。</div>`;
    list.querySelectorAll("[data-adv]").forEach((btn) => btn.addEventListener("click", () => {
      draft.splice(Number(btn.dataset.adv), 1);
      paintList();
    }));
    const save = card.querySelector("#advSave");
    if (save) save.disabled = draft.join("|") === (prefs.advertiseRoutes || []).join("|");
  };
  paintList();

  card.querySelector("#advAdd").addEventListener("click", () => {
    const input = card.querySelector("#advInput");
    const value = input.value.trim();
    if (!value) return;
    if (!/^[0-9a-fA-F:.]+\/\d{1,3}$/.test(value)) { toast("形如 192.168.1.0/24", "bad"); return; }
    if (!draft.includes(value)) draft.push(value);
    input.value = "";
    paintList();
  });
  card.querySelector("#advInput").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); card.querySelector("#advAdd").click(); }
  });
  card.querySelector("#advSave").addEventListener("click", async (ev) => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    try {
      S.prefs = await post("/api/local/prefs", { advertiseRoutes: draft });
      toast("已宣告", "ok");
      paintRouting(root);
    } catch (err) {
      toast("保存失败：" + err.message, "bad");
      btn.disabled = false;
    }
  });

  const exitSel = card.querySelector("#exitSel");
  card.querySelector("#exitSave").addEventListener("click", async () => {
    const value = exitSel.value;
    try {
      S.prefs = await post("/api/local/prefs", { exitNode: value });
      invalidate("snapshot");
      toast(value ? "出口节点已切换" : "已取消出口节点", "ok");
      paintRouting(root);
      paintPrefs(root);
    } catch (err) {
      toast("切换失败：" + err.message, "bad");
    }
  });

  const sw = card.querySelector("#swAdvExit");
  sw.addEventListener("click", async () => {
    const next = sw.getAttribute("aria-checked") !== "true";
    sw.setAttribute("aria-checked", next ? "true" : "false");
    try {
      S.prefs = await post("/api/local/prefs", { advertiseExitNode: next });
      toast("已更新", "ok");
    } catch (err) {
      sw.setAttribute("aria-checked", next ? "false" : "true");
      toast("更新失败：" + err.message, "bad");
    }
  });
}

function paintWhois(root) {
  const card = root.querySelector("#whoisCard");
  if (!card) return;
  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("search", 14)} whois 反查</h2>
        <p>给一个 tailnet 地址，看它属于哪台设备、哪个账号</p></div>
    </div>
    <div class="card-body">
      <div class="inline-form">
        <input class="input mono" id="whoisInput" placeholder="100.101.1.13" autocomplete="off" spellcheck="false">
        <button class="btn primary" id="whoisRun">查询</button>
      </div>
      <div id="whoisOut">
        <div class="hint" style="margin-top:8px">回车即可查询，填 IP（100.101.1.13）或设备主机名都行。</div>
      </div>
    </div>`;

  const input = card.querySelector("#whoisInput");
  const out = card.querySelector("#whoisOut");
  const run = async () => {
    const ip = input.value.trim();
    if (!ip) return;
    out.innerHTML = `<div class="pinglog">查询中…</div>`;
    try {
      const res = await get("/api/local/whois?ip=" + encodeURIComponent(ip));
      out.innerHTML = `<div class="pinglog ${res.ok ? "" : "bad"}">${esc(res.text || "没有匹配结果")}</div>`;
    } catch (err) {
      out.innerHTML = `<div class="pinglog bad">${esc(err.message)}</div>`;
    }
  };
  card.querySelector("#whoisRun").addEventListener("click", run);
  input.addEventListener("keydown", (ev) => { if (ev.key === "Enter") run(); });
}
