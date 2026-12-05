/* The device drawer: one screen for everything about a single machine.
   Local facts come from tailscaled, managed settings from the control plane. */

import { S, hasToken } from "./state.js";
import { loadDeviceDetail, loadDevices } from "./data.js";
import { post, del } from "./api.js";
import {
  icon, esc, copy, toast, openDrawer, closeDrawer, osName, osLabel,
  bytes, relTime, expiryPill, confirmDialog, switchHtml,
} from "./ui.js";

export async function openDeviceDrawer(row, { onChanged, onClose } = {}) {
  const canManage = Boolean(row.id) && hasToken() && !(S.health && S.health.readonly);

  openDrawer(drawerShell(row, null, { loading: canManage }), onClose);
  let detail = null;
  let loadError = "";
  if (canManage) {
    try {
      detail = await loadDeviceDetail(row.id);
    } catch (err) {
      loadError = err.message;
    }
  }

  const mount = (data) => {
    openDrawer(drawerShell(row, data, { loadError, canManage }), onClose);
    bind(row, data, onChanged);
  };
  mount(detail);

  if (canManage && !detail) {
    // Detail fetch failed: keep the local view usable and explain why.
    toast(loadError || "读取设备详情失败", "bad");
  }
}

function peerOf(row) {
  return row.local || (S.snapshot && S.snapshot.peers.find((p) =>
    (row.ipv4 && p.ipv4 === row.ipv4) || (row.ipv6 && p.ipv6 === row.ipv6))) || null;
}

function drawerShell(row, data, { loading = false, loadError = "", canManage = false } = {}) {
  const peer = peerOf(row);
  const d = data || {};
  const host = d.hostname || row.hostname || row.name;
  const online = peer ? peer.online : Boolean(row.online);
  const os = d.os || row.os;
  const ip = d.ipv4 || row.ipv4;
  const ip6 = d.ipv6 || row.ipv6;
  const owner = d.user || row.user;
  const tags = d.tags || row.tags || [];
  const expires = d.expires || row.expires || "";
  const keyOff = d.keyExpiryDisabled != null ? d.keyExpiryDisabled : row.keyExpiryDisabled;
  const authorized = d.authorized != null ? d.authorized : row.authorized !== false;
  const attributes = d.attributes || {};
  const advertised = d.advertisedRoutes || row.advertisedRoutes || [];
  const enabled = d.enabledRoutes || row.enabledRoutes || [];
  const isExit = d.isExitNode != null ? d.isExitNode : row.isExitNode;
  const pending = advertised.filter((r) => !enabled.includes(r) && r !== "0.0.0.0/0" && r !== "::/0");

  const badges = [];
  if (isExit) badges.push(`<span class="pill acc">出口节点</span>`);
  if (pending.length) badges.push(`<span class="pill warn">待批准 ${pending.length}</span>`);
  if (d.updateAvailable) badges.push(`<span class="pill outline">可更新</span>`);
  if (!authorized) badges.push(`<span class="pill bad">未授权</span>`);
  if (row.blocksIncoming || d.blocksIncoming) badges.push(`<span class="pill">屏蔽入站</span>`);

  return `
    <div class="drawer-head">
      <div class="os" style="width:38px;height:38px;border-radius:10px;background:var(--surface-3);display:grid;place-items:center;font-family:var(--mono);font-size:11px;font-weight:700;color:var(--text-2)">
        ${esc(osLabel(os))}
      </div>
      <div class="grow">
        <h2 style="display:flex;align-items:center;gap:7px">
          <span class="dot ${online ? "on" : "off"}"></span>${esc(host)}
        </h2>
        <div class="small muted" style="margin-top:2px">
          ${esc(osName(os))} · ${esc(owner || "—")} · ${online ? "在线" : "离线"}
        </div>
        <div style="display:flex;gap:5px;flex-wrap:wrap;margin-top:7px">${badges.join(" ")}</div>
      </div>
      <button class="icon-btn" data-close aria-label="关闭">${icon("x", 15)}</button>
    </div>

    <div class="drawer-body">
      ${loadError ? `<div class="result-line bad" style="margin-top:12px">${icon("alert", 14)}
        <span class="grow">${esc(loadError)}</span></div>` : ""}

      <section class="drawer-sec">
        <h3>地址与操作</h3>
        <div style="display:flex;flex-direction:column;gap:6px">
          ${ip ? `<div class="list-item"><span class="mono copyable" data-copy="${esc(ip)}">${esc(ip)}</span>
            <span class="small muted-2">IPv4</span></div>` : ""}
          ${ip6 ? `<div class="list-item"><span class="mono copyable" data-copy="${esc(ip6)}">${esc(ip6)}</span>
            <span class="small muted-2">IPv6</span></div>` : ""}
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:9px">
          <button class="btn sm" data-act="ping">${icon("wifi", 13)} Ping 探测</button>
          <button class="btn sm" data-act="copy-ssh">${icon("code", 13)} 复制 SSH 命令</button>
          ${ip ? `<button class="btn sm" data-act="open-web">${icon("ext", 13)} 浏览器打开</button>` : ""}
        </div>
        <div id="pingOut"></div>
      </section>

      <section class="drawer-sec">
        <h3>连接</h3>
        ${peer ? `
          <div class="dmeta">
            <div class="fact"><div class="k">路径</div>
              <div class="v ${peer.direct ? "ok" : "warn"}">${peer.direct ? "直连" : "中继 " + esc(peer.relay || "")}</div></div>
            <div class="fact"><div class="k">端点</div>
              <div class="v" style="font-size:11px">${esc(peer.direct ? peer.curAddr : "via " + (peer.relay || "DERP"))}</div></div>
            <div class="fact"><div class="k">流量 ↓</div><div class="v">${esc(bytes(peer.rx))}</div></div>
            <div class="fact"><div class="k">流量 ↑</div><div class="v">${esc(bytes(peer.tx))}</div></div>
          </div>` : `<div class="small muted">本机 tailscaled 看不到这台设备（离线，或属于其他 tailnet）。</div>`}
      </section>

      ${canManage ? managementSection({ host, tags, keyOff, authorized, expires, advertised, enabled, isExit, pending })
        : `<section class="drawer-sec">
            <h3>远端管理</h3>
            <div class="rt-note">${icon("lock", 13)} 需要 API 令牌才能改名、打标签、批准路由或删除设备。
              到「账户」页粘贴一次即可。</div>
          </section>`}

      ${d.id ? `
      <section class="drawer-sec">
        <h3>元数据</h3>
        <dl class="kv">
          ${d.nodeId ? `<dt>节点 ID</dt><dd class="copyable" data-copy="${esc(d.nodeId)}">${esc(d.nodeId)}</dd>` : ""}
          ${d.clientVersion ? `<dt>客户端</dt><dd>${esc(d.clientVersion)}</dd>` : ""}
          ${attributes["node:osVersion"] ? `<dt>系统版本</dt><dd>${esc(attributes["node:osVersion"])}</dd>` : ""}
          ${attributes["node:tsReleaseTrack"] ? `<dt>发布通道</dt><dd>${esc(attributes["node:tsReleaseTrack"])}</dd>` : ""}
          ${attributes["node:tsVersion"] ? `<dt>TS 版本</dt><dd>${esc(attributes["node:tsVersion"])}</dd>` : ""}
          ${attributes["node:tsAutoUpdate"] != null ? `<dt>自动更新</dt><dd>${attributes["node:tsAutoUpdate"] ? "开" : "关"}</dd>` : ""}
          ${attributes["node:tsStateEncrypted"] != null ? `<dt>状态加密</dt><dd>${attributes["node:tsStateEncrypted"] ? "是" : "否"}</dd>` : ""}
          ${d.created ? `<dt>加入时间</dt><dd>${esc(relTime(d.created))}</dd>` : ""}
          ${d.lastSeen ? `<dt>最后在线</dt><dd>${esc(relTime(d.lastSeen))}</dd>` : ""}
          ${d.machineKey ? `<dt>机器密钥</dt><dd class="copyable" data-copy="${esc(d.machineKey)}">${esc(String(d.machineKey).slice(0, 24))}…</dd>` : ""}
        </dl>
      </section>

      <section class="drawer-sec">
        <h3 style="color:var(--bad)">危险操作</h3>
        <div class="small muted" style="margin-bottom:8px">
          删除后这台设备会立刻掉出 tailnet，需要重新登录才能回来。
        </div>
        <button class="btn danger sm" data-act="delete">${icon("trash", 13)} 删除设备</button>
      </section>` : ""}
    </div>

    <div class="drawer-foot">
      <span class="small muted-2" id="dirtyNote"></span>
      <div style="flex:1"></div>
      <button class="btn" data-close>关闭</button>
      ${canManage ? `<button class="btn primary" id="saveDevice" disabled>应用改动</button>` : ""}
    </div>`;
}

function managementSection({ host, tags, keyOff, authorized, expires, advertised, enabled, isExit, pending }) {
  const routes = Array.from(new Set([...advertised, ...enabled]))
    .filter((r) => r !== "0.0.0.0/0" && r !== "::/0");
  return `
    <section class="drawer-sec">
      <h3>管理</h3>

      <div class="field" style="margin-bottom:12px">
        <label>设备名</label>
        <div class="inline-form">
          <input class="input mono" id="dname" value="${esc(host)}" spellcheck="false" autocomplete="off">
          <span class="small muted-2 nowrap">改名不影响 MagicDNS</span>
        </div>
      </div>

      <div class="field" style="margin-bottom:10px">
        <label>标签</label>
        <div class="tag-edit" id="tagBox">${tagsHtml(tags)}</div>
        <div class="hint">必须以 <code>tag:</code> 开头；标签决定 ACL 里谁能访问它。</div>
      </div>

      <div class="rowline">
        <div class="grow">
          <div class="lb">密钥永不过期</div>
          <div class="dsc">${keyOff ? "已关闭过期，这台设备不会因密钥到期掉线"
            : expires ? `当前密钥 ${esc(expires.slice(0, 10))} 到期（${esc(expiryText(expires))}）`
              : "当前没有到期时间"}</div>
        </div>
        ${switchHtml("swKey", keyOff)}
      </div>

      <div class="rowline">
        <div class="grow">
          <div class="lb">设备已授权</div>
          <div class="dsc">关闭后它会留在 tailnet 里但无法通信，常用于设备审批</div>
        </div>
        ${switchHtml("swAuth", authorized)}
      </div>

      <div class="rowline">
        <div class="grow">
          <div class="lb">作为出口节点</div>
          <div class="dsc">批准它承载 <code>0.0.0.0/0</code>，其他设备才能选它做出路</div>
        </div>
        ${switchHtml("swExit", isExit)}
      </div>

      <div style="margin-top:12px">
        <div class="lb" style="font-size:12px;font-weight:600">子网路由</div>
        <div class="small muted-2" style="margin:2px 0 6px">
          设备端用 <code>--advertise-routes</code> 宣告，这里逐条批准才生效。
        </div>
        ${routes.length ? routes.map((route) => {
          const on = enabled.includes(route);
          const isPending = pending.includes(route);
          return `<label class="rt-row ${on ? "approved" : isPending ? "pending" : ""}">
            <input type="checkbox" data-route="${esc(route)}" ${on ? "checked" : ""}>
            <span>${esc(route)}</span>
            <span class="st">${on ? "已批准" : isPending ? "待批准" : "未宣告"}</span>
          </label>`;
        }).join("") : `<div class="rt-note">这台设备没有宣告任何子网路由。
          在设备上运行 <code>tailscale set --advertise-routes=192.168.1.0/24</code> 后这里才会出现。</div>`}
      </div>
    </section>`;
}

function tagsHtml(tags) {
  return (tags || []).map((tag) =>
    `<span class="chip rm" data-tag="${esc(tag)}" title="点击移除">${esc(String(tag).replace(/^tag:/, ""))} ✕</span>`).join("")
    + `<input class="input" id="tagInput" placeholder="tag:lab" autocomplete="off" spellcheck="false">`;
}

function expiryText(iso) {
  const at = new Date(iso).getTime();
  if (Number.isNaN(at)) return "无到期时间";
  const days = Math.ceil((at - Date.now()) / 86400000);
  if (days < 0) return `已过期 ${Math.abs(days)} 天`;
  if (days === 0) return "今天到期";
  return `${days} 天后到期`;
}

function bind(row, detail, onChanged) {
  const root = document.getElementById("drawer");
  const peer = peerOf(row);

  const draft = {
    hostname: (detail && detail.hostname) || row.hostname || row.name,
    tags: [...((detail && detail.tags) || row.tags || [])],
    keyOff: detail && detail.keyExpiryDisabled != null ? detail.keyExpiryDisabled : Boolean(row.keyExpiryDisabled),
    authorized: detail && detail.authorized != null ? detail.authorized : row.authorized !== false,
    exit: detail && detail.isExitNode != null ? detail.isExitNode : Boolean(row.isExitNode),
    enabled: [...((detail && detail.enabledRoutes) || row.enabledRoutes || [])],
  };
  const base = {
    hostname: (detail && detail.hostname) || row.hostname || row.name,
    tags: [...((detail && detail.tags) || row.tags || [])],
    keyOff: detail && detail.keyExpiryDisabled != null ? detail.keyExpiryDisabled : Boolean(row.keyExpiryDisabled),
    authorized: detail && detail.authorized != null ? detail.authorized : row.authorized !== false,
    exit: detail && detail.isExitNode != null ? detail.isExitNode : Boolean(row.isExitNode),
    enabled: [...((detail && detail.enabledRoutes) || row.enabledRoutes || [])],
  };

  const dirty = () => {
    const changes = [];
    if (draft.hostname.trim() !== base.hostname) changes.push("名称");
    if (draft.tags.join("|") !== base.tags.join("|")) changes.push("标签");
    if (draft.keyOff !== base.keyOff) changes.push("密钥");
    if (draft.authorized !== base.authorized) changes.push("授权");
    if (draft.exit !== base.exit) changes.push("出口节点");
    if (draft.enabled.join("|") !== base.enabled.join("|")) changes.push("路由");
    return changes;
  };

  const refreshDirty = () => {
    const changes = dirty();
    const note = root.querySelector("#dirtyNote");
    const save = root.querySelector("#saveDevice");
    if (note) note.textContent = changes.length ? "未保存：" + changes.join("、") : "";
    if (save) save.disabled = changes.length === 0;
  };

  root.querySelectorAll("[data-close]").forEach((btn) => btn.addEventListener("click", closeDrawer));
  root.querySelectorAll("[data-copy]").forEach((el) =>
    el.addEventListener("click", () => copy(el.dataset.copy, "已复制")));

  const pingOut = root.querySelector("#pingOut");
  const ping = async (btn) => {
    const ip = (detail && detail.ipv4) || row.ipv4;
    if (!ip) return;
    btn.disabled = true;
    pingOut.innerHTML = `<div class="pinglog">探测中…（最多 20 秒）</div>`;
    try {
      const res = await fetch("/api/ping?ip=" + encodeURIComponent(ip)).then((r) => r.json());
      const lines = (res.lines || []).join("\n") || (res.error || "没有返回");
      pingOut.innerHTML = `<div class="pinglog ${res.ok ? "ok" : "bad"}">${esc(lines)}</div>`;
      if (!res.ok) toast("探测未成功：" + String(res.error || "").slice(0, 80), "bad");
    } catch (err) {
      pingOut.innerHTML = `<div class="pinglog bad">${esc(err.message)}</div>`;
    } finally {
      btn.disabled = false;
    }
  };
  const pingBtn = root.querySelector('[data-act="ping"]');
  if (pingBtn) pingBtn.addEventListener("click", () => ping(pingBtn));

  const sshBtn = root.querySelector('[data-act="copy-ssh"]');
  if (sshBtn) sshBtn.addEventListener("click", () =>
    copy(`tailscale ssh ${draft.hostname}`, "SSH 命令已复制"));

  const webBtn = root.querySelector('[data-act="open-web"]');
  if (webBtn) webBtn.addEventListener("click", () => {
    const ip = (detail && detail.ipv4) || row.ipv4;
    if (ip) window.open("http://" + ip, "_blank", "noopener");
  });

  // ----- management controls
  const nameInput = root.querySelector("#dname");
  if (nameInput) {
    nameInput.addEventListener("input", () => { draft.hostname = nameInput.value; refreshDirty(); });
  }

  const tagInput = root.querySelector("#tagInput");
  const tagBox = root.querySelector("#tagBox");
  const renderTags = () => {
    tagBox.innerHTML = tagsHtml(draft.tags);
    const input = tagBox.querySelector("#tagInput");
    input.focus();
    input.addEventListener("keydown", (ev) => {
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      const raw = input.value.trim();
      if (!raw) return;
      const tag = raw.startsWith("tag:") ? raw : "tag:" + raw.replace(/^tag:/, "");
      if (!/^tag:[a-zA-Z0-9-]+$/.test(tag)) { toast("标签只能包含字母、数字和连字符", "bad"); return; }
      if (!draft.tags.includes(tag)) draft.tags.push(tag);
      draft.tags = [...new Set(draft.tags)];
      renderTags();
      refreshDirty();
    });
    tagBox.querySelectorAll("[data-tag]").forEach((chip) => {
      chip.addEventListener("click", () => {
        draft.tags = draft.tags.filter((tag) => tag !== chip.dataset.tag);
        renderTags();
        refreshDirty();
      });
    });
  };
  if (tagBox) renderTags();

  const wireSwitch = (id, key) => {
    const sw = root.querySelector("#" + id);
    if (!sw) return;
    sw.addEventListener("click", () => {
      draft[key] = !draft[key];
      sw.setAttribute("aria-checked", draft[key] ? "true" : "false");
      refreshDirty();
    });
  };
  wireSwitch("swKey", "keyOff");
  wireSwitch("swAuth", "authorized");
  wireSwitch("swExit", "exit");

  root.querySelectorAll("[data-route]").forEach((box) => {
    box.addEventListener("change", () => {
      const route = box.dataset.route;
      draft.enabled = box.checked
        ? [...new Set([...draft.enabled, route])]
        : draft.enabled.filter((r) => r !== route);
      const label = box.closest(".rt-row");
      if (label) label.classList.toggle("approved", box.checked);
      const st = label && label.querySelector(".st");
      if (st) st.textContent = box.checked ? "已批准" : "待批准";
      refreshDirty();
    });
  });

  const save = root.querySelector("#saveDevice");
  if (save) save.addEventListener("click", async () => {
    const ops = [];
    if (draft.hostname.trim() !== base.hostname) ops.push(["name", { name: draft.hostname.trim() }]);
    if (draft.tags.join("|") !== base.tags.join("|")) ops.push(["tags", { tags: draft.tags }]);
    if (draft.keyOff !== base.keyOff) ops.push(["key", { keyExpiryDisabled: draft.keyOff }]);
    if (draft.authorized !== base.authorized) ops.push(["authorized", { authorized: draft.authorized }]);
    if (draft.exit !== base.exit || draft.enabled.join("|") !== base.enabled.join("|")) {
      ops.push(["routes", {
        routes: draft.enabled.filter((r) => r !== "0.0.0.0/0" && r !== "::/0"),
        setExitNode: draft.exit,
      }]);
    }
    if (!ops.length) return;

    save.disabled = true;
    save.textContent = "应用中…";
    const failures = [];
    for (const [action, body] of ops) {
      try {
        await post(`/api/cp/device?id=${encodeURIComponent(row.id)}&action=${action}`, body);
      } catch (err) {
        failures.push(`${action}: ${err.message}`);
      }
    }
    save.textContent = "应用改动";
    if (failures.length) {
      toast("部分失败 — " + failures.join("；").slice(0, 160), "bad");
      save.disabled = false;
    } else {
      toast("已保存", "ok");
      closeDrawer();
      if (onChanged) await onChanged();
    }
  });

  const delBtn = root.querySelector('[data-act="delete"]');
  if (delBtn) delBtn.addEventListener("click", async () => {
    const ok = await confirmDialog({
      title: "删除设备",
      body: `确定从 tailnet 删除 <b>${esc(draft.hostname)}</b>？<br><br>
        这台设备会立刻失去连接，必须重新登录才能回来。`,
      confirmText: "删除",
      danger: true,
    });
    if (!ok) return;
    try {
      await del("/api/cp/device?id=" + encodeURIComponent(row.id));
      toast("已删除", "ok");
      closeDrawer();
      await loadDevices({ force: true });
      if (onChanged) await onChanged();
    } catch (err) {
      toast("删除失败：" + err.message, "bad");
    }
  });

  refreshDirty();
}
