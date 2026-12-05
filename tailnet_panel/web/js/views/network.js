/* Network view: tailnet DNS plus the local netcheck panel. */

import { S, hasToken } from "../state.js";
import { loadDns, loadSnapshot } from "../data.js";
import { post } from "../api.js";
import { esc, icon, toast, switchHtml } from "../ui.js";
import { mountNetcheck } from "../netcheck.js";

export const meta = {
  id: "network",
  title: "网络",
  subtitle: () => {
    if (!hasToken()) return "DNS 需要 API 令牌；体检只看本机";
    const dns = S.dns;
    if (!dns) return "DNS 与连通性";
    return `全局 DNS · ${dns.nameservers.length} 个名称服务器 · MagicDNS ${dns.preferences && dns.preferences.magicDNS ? "开" : "关"}`;
  },
};

export async function render(root) {
  root.innerHTML = `<div class="stack">
    <div id="dnsArea"></div>
    <div class="card" id="healthCard"></div>
  </div>`;

  await Promise.all([loadSnapshot().catch(() => {}), hasToken() ? loadDns().catch(() => {}) : null]);
  paintDns(root);
  mountNetcheck(root.querySelector("#healthCard"));
}

function paintDns(root) {
  const host = root.querySelector("#dnsArea");
  if (!host) return;

  if (!hasToken()) {
    host.innerHTML = `<div class="card"><div class="card-body" style="text-align:center;padding:30px 20px">
      <div style="color:var(--muted-2);margin-bottom:8px">${icon("lock", 24)}</div>
      <h2>tailnet DNS 需要 API 令牌</h2>
      <p class="small muted" style="margin:6px 0 14px">名称服务器、搜索域和 MagicDNS 都属于控制面设置。</p>
      <button class="btn primary" onclick="location.hash='#/account'">去配置令牌</button>
    </div></div>`;
    return;
  }

  const dns = S.dns;
  if (!dns) {
    host.innerHTML = `<div class="card"><div class="card-body"><div class="sk" style="width:40%"></div></div></div>`;
    return;
  }

  const magic = Boolean(dns.preferences && dns.preferences.magicDNS);
  const readOnly = S.health && S.health.readonly;

  host.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <div class="card-head">
          <div class="grow"><h2>${icon("globe", 14)} MagicDNS</h2>
            <p>用 <code>hostname.tailnet.ts.net</code> 而不是 IP 互相访问</p></div>
          ${switchHtml("swMagic", magic, readOnly)}
        </div>
        <div class="card-body">
          <div class="small muted">
            ${magic ? "已启用。设备名改动会立刻反映到 DNS 里。"
              : "已关闭。设备只能用 100.x 地址访问，直到重新打开。"}
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <div class="grow"><h2>${icon("link", 14)} 分域 DNS</h2><p>把特定域名交给指定解析器</p></div>
        </div>
        <div class="card-body">
          <div class="small muted">
            分域 DNS 的写入接口还没有稳定文档，这里不冒险替你改。需要的话到官方后台的
            <a href="https://login.tailscale.com/admin/dns" target="_blank" rel="noopener">DNS 页面</a>设置。
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head">
        <div class="grow"><h2>全局名称服务器</h2>
          <p>所有设备都会用这些解析器，按顺序尝试</p></div>
        <span class="pill ${dns.nameservers.length ? "acc" : "outline"}">${dns.nameservers.length} 个</span>
      </div>
      <div class="card-body">
        <div id="nsList"></div>
        <div class="inline-form" style="margin-top:10px">
          <input class="input mono" id="nsInput" placeholder="1.1.1.1 或 100.x.y.z" autocomplete="off" spellcheck="false">
          <button class="btn" id="nsAdd">${icon("plus", 12)} 添加</button>
          <button class="btn primary" id="nsSave" disabled>保存</button>
        </div>
        <div class="hint" style="margin-top:6px">
          可以是公网解析器，也可以是 tailnet 里的自建 DNS（100.64.0.0/10 内的地址）。
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head">
        <div class="grow"><h2>搜索域</h2>
          <p>短主机名会依次补上这些后缀</p></div>
        <span class="pill ${dns.searchPaths.length ? "acc" : "outline"}">${dns.searchPaths.length} 个</span>
      </div>
      <div class="card-body">
        <div id="spList"></div>
        <div class="inline-form" style="margin-top:10px">
          <input class="input mono" id="spInput" placeholder="corp.example.com" autocomplete="off" spellcheck="false">
          <button class="btn" id="spAdd">${icon("plus", 12)} 添加</button>
          <button class="btn primary" id="spSave" disabled>保存</button>
        </div>
      </div>
    </div>`;

  const nsDraft = [...(dns.nameservers || [])];
  const spDraft = [...(dns.searchPaths || [])];

  const paintNs = () => {
    const list = host.querySelector("#nsList");
    list.innerHTML = nsDraft.length
      ? nsDraft.map((value, index) => `<div class="list-item">
          <span class="mono">${esc(value)}</span>
          <div class="grow"></div>
          ${readOnly ? "" : `<button class="btn ghost sm" data-ns="${index}" title="移除">${icon("x", 12)}</button>`}
        </div>`).join("")
      : `<div class="small muted">还没有自定义名称服务器，设备会用系统默认解析器。</div>`;
    list.querySelectorAll("[data-ns]").forEach((btn) => btn.addEventListener("click", () => {
      nsDraft.splice(Number(btn.dataset.ns), 1);
      paintNs();
    }));
    host.querySelector("#nsSave").disabled =
      nsDraft.join("|") === (dns.nameservers || []).join("|");
  };

  const paintSp = () => {
    const list = host.querySelector("#spList");
    list.innerHTML = spDraft.length
      ? spDraft.map((value, index) => `<div class="list-item">
          <span class="mono">${esc(value)}</span>
          <div class="grow"></div>
          ${readOnly ? "" : `<button class="btn ghost sm" data-sp="${index}" title="移除">${icon("x", 12)}</button>`}
        </div>`).join("")
      : `<div class="small muted">没有搜索域。</div>`;
    list.querySelectorAll("[data-sp]").forEach((btn) => btn.addEventListener("click", () => {
      spDraft.splice(Number(btn.dataset.sp), 1);
      paintSp();
    }));
    host.querySelector("#spSave").disabled =
      spDraft.join("|") === (dns.searchPaths || []).join("|");
  };

  paintNs();
  paintSp();

  const addNs = () => {
    const input = host.querySelector("#nsInput");
    const value = input.value.trim();
    if (!value) return;
    if (!/^[0-9a-fA-F:.]+$/.test(value)) { toast("只接受 IP 地址", "bad"); return; }
    if (!nsDraft.includes(value)) nsDraft.push(value);
    input.value = "";
    paintNs();
  };
  host.querySelector("#nsAdd").addEventListener("click", addNs);
  host.querySelector("#nsInput").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); addNs(); }
  });
  host.querySelector("#nsSave").addEventListener("click", async (ev) => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    try {
      await post("/api/cp/dns?sub=nameservers", { nameservers: nsDraft });
      dns.nameservers = [...nsDraft];
      paintNs();
      toast("名称服务器已保存", "ok");
    } catch (err) {
      toast("保存失败：" + err.message, "bad");
      btn.disabled = false;
    }
  });

  const addSp = () => {
    const input = host.querySelector("#spInput");
    const value = input.value.trim();
    if (!value) return;
    if (!/^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/.test(value)) { toast("看起来不是域名", "bad"); return; }
    if (!spDraft.includes(value)) spDraft.push(value);
    input.value = "";
    paintSp();
  };
  host.querySelector("#spAdd").addEventListener("click", addSp);
  host.querySelector("#spInput").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); addSp(); }
  });
  host.querySelector("#spSave").addEventListener("click", async (ev) => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    try {
      await post("/api/cp/dns?sub=searchpaths", { searchPaths: spDraft });
      dns.searchPaths = [...spDraft];
      paintSp();
      toast("搜索域已保存", "ok");
    } catch (err) {
      toast("保存失败：" + err.message, "bad");
      btn.disabled = false;
    }
  });

  const magicSw = host.querySelector("#swMagic");
  if (magicSw) magicSw.addEventListener("click", async () => {
    if (readOnly) return;
    const next = magicSw.getAttribute("aria-checked") !== "true";
    magicSw.setAttribute("aria-checked", next ? "true" : "false");
    try {
      await post("/api/cp/dns?sub=preferences", { magicDNS: next });
      dns.preferences = { ...(dns.preferences || {}), magicDNS: next };
      toast(next ? "MagicDNS 已启用" : "MagicDNS 已关闭", "ok");
    } catch (err) {
      magicSw.setAttribute("aria-checked", next ? "false" : "true");
      toast("切换失败：" + err.message, "bad");
    }
  });
}
