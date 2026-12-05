/* Account: token setup, people, auth keys, tailnet-wide settings, webhooks. */

import { S, hasToken } from "../state.js";
import {
  loadAccount, loadUsers, loadKeys, loadSettings, loadWebhooks, loadHealth,
} from "../data.js";
import { get, post, patch, del } from "../api.js";
import {
  esc, icon, toast, copy, relTime, confirmDialog, formModal, switchHtml, expiryPill,
} from "../ui.js";

export const meta = {
  id: "account",
  title: "账户",
  subtitle: () => {
    if (!S.account) return "读取账户状态…";
    if (!S.account.configured) return "还没有配置 API 令牌 · 目前只能管理本机";
    return `tailnet <code>${esc(S.account.tailnet || "—")}</code> · 令牌尾号 ${esc(S.account.tail || "—")}`;
  },
};

const SCOPES = ["devices:read", "devices:write", "routes:write", "dns", "policy_file"];

export async function render(root) {
  root.innerHTML = `<div class="stack">
    <div class="card" id="tokenCard"></div>
    <div id="rest"></div>
  </div>`;
  await loadAccount(true);
  paintToken(root);
  if (hasToken()) {
    const rest = root.querySelector("#rest");
    rest.innerHTML = `
      <div class="grid-2">
        <div class="card" id="usersCard"></div>
        <div class="card" id="keysCard"></div>
      </div>
      <div class="card" id="settingsCard" style="margin-top:14px"></div>
      <div class="card" id="hooksCard" style="margin-top:14px"></div>`;
    await Promise.all([
      loadUsers().catch(() => {}), loadKeys().catch(() => {}),
      loadSettings().catch(() => {}), loadWebhooks().catch(() => {}),
    ]);
    paintUsers(root);
    paintKeys(root);
    paintSettings(root);
    paintHooks(root);
  }
}

function paintToken(root) {
  const card = root.querySelector("#tokenCard");
  const account = S.account || {};
  if (account.configured) {
    card.innerHTML = `
      <div class="card-head">
        <div class="grow">
          <h2>${icon("key", 14)} API 令牌已配置</h2>
          <p>只保存在本机 <code>${esc(account.configPath || "")}</code>，页面永不回显</p>
        </div>
        <span class="pill ok"><span class="dt"></span>可用</span>
      </div>
      <div class="card-body">
        <div class="fact-grid">
          <div class="fact"><div class="k">tailnet</div><div class="v" style="font-size:11px">${esc(account.tailnet || "—")}</div></div>
          <div class="fact"><div class="k">令牌尾号</div><div class="v">…${esc(account.tail || "")}</div></div>
          <div class="fact"><div class="k">模式</div><div class="v" style="font-size:11px">${account.demo ? "演示数据" : account.readonly ? "只读" : "可写"}</div></div>
          <div class="fact"><div class="k">权限</div><div class="v" style="font-size:11px">读写设备 / DNS / 策略</div></div>
        </div>
        <div style="display:flex;gap:6px;margin-top:12px;flex-wrap:wrap">
          <button class="btn sm" id="rotateToken">${icon("refresh", 12)} 换一个令牌</button>
          <button class="btn sm danger" id="clearToken">清除本机令牌</button>
          <a class="btn sm ghost" href="https://login.tailscale.com/admin/settings/keys"
             target="_blank" rel="noopener">${icon("ext", 12)} 令牌管理页</a>
        </div>
      </div>`;

    card.querySelector("#clearToken").addEventListener("click", async () => {
      const ok = await confirmDialog({
        title: "清除令牌",
        body: "清除后无法管理远端设备、DNS 与策略，只能看本机视角。随时可以重新粘贴。",
        confirmText: "清除",
        danger: true,
      });
      if (!ok) return;
      try {
        await del("/api/account");
        S.account = null; S.devices = null; S.keys = null; S.users = null;
        S.settings = null; S.dns = null; S.acl.loaded = false;
        toast("已清除", "ok");
        render(root);
      } catch (err) {
        toast("清除失败：" + err.message, "bad");
      }
    });
    card.querySelector("#rotateToken").addEventListener("click", () => {
      const host = card.querySelector(".card-body");
      host.insertAdjacentHTML("beforeend", tokenFormHtml());
      bindTokenForm(card, root);
    });
    return;
  }

  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("key", 14)} 配置 API 令牌</h2>
        <p>解锁远端设备管理、tailnet DNS 与访问策略</p></div>
    </div>
    <div class="card-body">${tokenFormHtml()}</div>`;
  bindTokenForm(card, root);
}

function tokenFormHtml() {
  return `
    <div class="token-box">
      <ol class="steps">
        <li>打开 <a href="https://login.tailscale.com/admin/settings/keys" target="_blank" rel="noopener">
          admin/settings/keys</a>，点 <b>Generate access token</b>。</li>
        <li>权限勾选：${SCOPES.map((scope) => `<span class="chip">${esc(scope)}</span>`).join(" ")}</li>
        <li>把 <code>tskey-api-…</code> 粘进来。保存时会立刻调一次设备列表做真实验证。</li>
      </ol>
      <div class="inline-form" style="margin-top:10px">
        <input class="input mono" id="tokenInput" placeholder="tskey-api-xxxxxxxxxxxx" autocomplete="off" spellcheck="false">
        <button class="btn primary" id="saveToken">保存并验证</button>
      </div>
      <div class="hint">令牌只写入本机用户目录，权限 0600，不经过任何第三方。</div>
    </div>`;
}

function bindTokenForm(card, root) {
  const input = card.querySelector("#tokenInput");
  const btn = card.querySelector("#saveToken");
  if (!input || !btn) return;
  const submit = async () => {
    const token = input.value.trim();
    if (!token.startsWith("tskey-")) { toast("令牌应以 tskey- 开头", "bad"); return; }
    btn.disabled = true;
    btn.textContent = "验证中…";
    try {
      const res = await post("/api/account", { apiKey: token });
      S.account = null;
      await loadAccount(true);
      await loadHealth(true);
      toast(`验证通过，共 ${res.count} 台设备`, "ok");
      render(root);
    } catch (err) {
      toast("验证失败：" + (err.hint || err.message), "bad");
      btn.disabled = false;
      btn.textContent = "保存并验证";
    }
  };
  btn.addEventListener("click", submit);
  input.addEventListener("keydown", (ev) => { if (ev.key === "Enter") submit(); });
}

function paintUsers(root) {
  const card = root.querySelector("#usersCard");
  if (!card) return;
  const users = (S.users && S.users.users) || [];
  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("users", 14)} 成员</h2><p>${users.length} 个账号能加入这个 tailnet</p></div>
      <a class="btn sm ghost" href="https://login.tailscale.com/admin/users" target="_blank" rel="noopener">管理</a>
    </div>
    <div class="card-body flush">
      <div class="table-wrap"><table class="table">
        <thead><tr><th>成员</th><th>角色</th><th>状态</th><th>最后活跃</th></tr></thead>
        <tbody>
          ${users.map((user) => `<tr>
            <td><div style="display:flex;align-items:center;gap:8px">
              <div class="avatar">${user.avatar
                ? `<img src="${esc(user.avatar)}" alt="" referrerpolicy="no-referrer">`
                : esc(initials(user.displayName || user.loginName))}</div>
              <div style="min-width:0">
                <div style="font-weight:600">${esc(user.displayName || user.loginName)}</div>
                <div class="small muted-2">${esc(user.loginName)}</div>
              </div></div></td>
            <td><span class="pill ${user.role === "admin" ? "acc" : ""}">${esc(user.role)}</span></td>
            <td><span class="pill ${user.status === "active" ? "ok" : ""}">${esc(user.status || "—")}</span></td>
            <td class="small muted">${esc(relTime(user.lastSeen) || "—")}</td>
          </tr>`).join("") || `<tr><td colspan="4" class="empty">还没有成员</td></tr>`}
        </tbody>
      </table></div>
    </div>`;
}

function initials(name) {
  const text = String(name || "?");
  return text.slice(0, 2).toUpperCase();
}

function paintKeys(root) {
  const card = root.querySelector("#keysCard");
  if (!card) return;
  const keys = (S.keys && S.keys.keys) || [];
  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("key", 14)} 访问密钥</h2><p>Auth Key 用来让新设备加入；只在创建时显示一次</p></div>
      <button class="btn sm primary" id="newKey">${icon("plus", 12)} 新建</button>
    </div>
    <div class="card-body">
      <div id="keyReveal"></div>
      <div id="keyList"></div>
    </div>`;

  const list = card.querySelector("#keyList");
  list.innerHTML = keys.length ? keys.map((key) => `
    <div class="list-item">
      <span class="pill ${key.keyType === "auth" ? "acc" : "outline"}">${esc(key.keyType)}</span>
      <div class="grow" style="min-width:0">
        <div style="font-weight:550">${esc(key.description || "未命名")}</div>
        <div class="small muted-2">
          ${key.scopes && key.scopes.length ? esc(key.scopes.join(" · ")) : "设备加入"}
          · 创建于 ${esc(relTime(key.created))}
        </div>
      </div>
      <div class="nowrap">${expiryPill(key.expires, false)}</div>
      <button class="btn ghost sm" data-revoke="${esc(key.id)}" title="撤销">${icon("trash", 13)}</button>
    </div>`).join("")
    : `<div class="small muted">还没有可用的密钥。</div>`;

  list.querySelectorAll("[data-revoke]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const ok = await confirmDialog({
        title: "撤销密钥",
        body: "撤销后，用这把密钥还没加入的设备将无法加入。已加入的设备不受影响。",
        confirmText: "撤销",
        danger: true,
      });
      if (!ok) return;
      try {
        await del("/api/cp/keys?id=" + encodeURIComponent(btn.dataset.revoke));
        toast("已撤销", "ok");
        await loadKeys(true);
        paintKeys(root);
      } catch (err) {
        toast("撤销失败：" + err.message, "bad");
      }
    });
  });

  card.querySelector("#newKey").addEventListener("click", () => createKey(root));
}

async function createKey(root) {
  const body = `
    <div class="field">
      <label>描述</label>
      <input class="input" id="kDesc" placeholder="ci runner enrolment" autocomplete="off" maxlength="50">
      <div class="hint">只能用字母、数字、空格、短横线下划线和点。</div>
    </div>
    <div class="field">
      <label>有效期</label>
      <select class="select" id="kExpiry">
        <option value="3600">1 小时</option>
        <option value="86400">1 天</option>
        <option value="604800">7 天</option>
        <option value="7776000" selected>90 天</option>
      </select>
    </div>
    <div class="field">
      <label>预置标签（可选）</label>
      <input class="input mono" id="kTags" placeholder="tag:ci,tag:lab" autocomplete="off">
      <div class="hint">用这把密钥加入的设备会自动获得这些标签。</div>
    </div>
    <div class="rowline">
      <div class="grow"><div class="lb">可重复使用</div>
        <div class="dsc">同一把密钥可以给多台设备</div></div>
      ${switchHtml("kReusable", false)}
    </div>
    <div class="rowline">
      <div class="grow"><div class="lb">临时节点</div>
        <div class="dsc">设备离线后自动清理，适合 CI</div></div>
      ${switchHtml("kEphemeral", false)}
    </div>
    <div class="rowline">
      <div class="grow"><div class="lb">预授权</div>
        <div class="dsc">跳过设备审批，加进来就能用</div></div>
      ${switchHtml("kPreauth", true)}
    </div>`;

  const data = await formModal({
    title: "新建访问密钥",
    body,
    submitText: "生成",
    collect: (host) => {
      const read = (id) => {
        const el = host.querySelector("#" + id);
        return el ? el.getAttribute("aria-checked") === "true" : false;
      };
      return {
        description: host.querySelector("#kDesc").value.trim(),
        expirySeconds: Number(host.querySelector("#kExpiry").value),
        tags: host.querySelector("#kTags").value.split(",").map((tag) => tag.trim()).filter(Boolean),
        reusable: read("kReusable"),
        ephemeral: read("kEphemeral"),
        preauthorized: read("kPreauth"),
      };
    },
    onMount: (host) => {
      ["kReusable", "kEphemeral", "kPreauth"].forEach((id) => {
        const sw = host.querySelector("#" + id);
        if (!sw) return;
        sw.addEventListener("click", () =>
          sw.setAttribute("aria-checked", sw.getAttribute("aria-checked") === "true" ? "false" : "true"));
      });
    },
  });
  if (!data) return;

  try {
    const res = await post("/api/cp/keys", data);
    await loadKeys(true);
    paintKeys(root);
    const reveal = root.querySelector("#keyReveal");
    reveal.innerHTML = `
      <div class="keyreveal">
        <div style="display:flex;align-items:center;gap:6px;font-weight:600;font-size:12px">
          ${icon("check", 14)} 密钥已生成 —— 只显示这一次
        </div>
        <div class="k">${esc(res.key)}</div>
        <div class="warnline">离开页面后就再也看不到明文了；现在复制走。</div>
        <button class="btn sm primary" id="copyNewKey" style="margin-top:8px">${icon("copy", 12)} 复制密钥</button>
      </div>`;
    reveal.querySelector("#copyNewKey").addEventListener("click", () => copy(res.key, "密钥已复制"));
    toast("已生成，记得立刻复制", "ok");
  } catch (err) {
    toast("生成失败：" + (err.hint || err.message), "bad");
  }
}

function paintSettings(root) {
  const card = root.querySelector("#settingsCard");
  if (!card) return;
  const settings = S.settings || {};
  const toggles = [
    ["devicesApprovalOn", "新设备需要审批", "新设备加入后需管理员批准才能通信"],
    ["devicesAutoUpdatesOn", "客户端自动更新", "允许设备自动升级到最新版本"],
    ["usersApprovalOn", "新成员需要审批", "通过邀请链接加入的人需要批准"],
    ["httpsEnabled", "HTTPS 证书", "为 *.ts.net 域名自动签发证书"],
    ["networkFlowLoggingOn", "网络流日志", "记录连接元数据，需要对应套餐"],
    ["postureIdentityCollectionOn", "设备状态采集", "收集设备姿态信息用于 ACL 条件"],
  ];
  const readonly = [
    ["routeSelection", "路由选择", "多路径时的选路策略"],
    ["regionalRoutingOn", "区域路由", "就近接入 DERP 区域"],
    ["aclsExternallyManagedOn", "ACL 外部管理", "策略由 GitOps 工具接管时不要在这里改"],
  ];

  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("shield", 14)} tailnet 设置</h2>
        <p>影响所有设备；改动立即生效</p></div>
      <a class="btn sm ghost" href="https://login.tailscale.com/admin/settings/general"
         target="_blank" rel="noopener">官方后台</a>
    </div>
    <div class="card-body">
      <div class="settings-grid">
        ${toggles.map(([key, label, desc]) => `
          <div class="rowline">
            <div class="grow"><div class="lb">${esc(label)}</div><div class="dsc">${esc(desc)}</div></div>
            ${switchHtml("set_" + key, Boolean(settings[key]), S.health && S.health.readonly)}
          </div>`).join("")}
        <div class="rowline">
          <div class="grow"><div class="lb">密钥有效期</div>
            <div class="dsc">新设备密钥多少天后过期（1–180）</div></div>
          <div class="inline-form" style="flex:0 0 auto">
            <input class="input" id="keyDays" type="number" min="1" max="180"
              value="${Number(settings.devicesKeyDurationDays || 180)}" style="width:76px">
            <span class="small muted-2">天</span>
          </div>
        </div>
        ${readonly.map(([key, label, desc]) => `
          <div class="rowline">
            <div class="grow"><div class="lb">${esc(label)}</div><div class="dsc">${esc(desc)}</div></div>
            <span class="pill outline mono">${esc(String(settings[key] ?? "—"))}</span>
          </div>`).join("")}
      </div>
    </div>`;

  toggles.forEach(([key]) => {
    const sw = card.querySelector("#set_" + key);
    if (!sw) return;
    sw.addEventListener("click", async () => {
      const next = sw.getAttribute("aria-checked") !== "true";
      sw.setAttribute("aria-checked", next ? "true" : "false");
      try {
        S.settings = await patch("/api/cp/settings", { [key]: next });
        toast("已更新", "ok");
      } catch (err) {
        sw.setAttribute("aria-checked", next ? "false" : "true");
        toast("更新失败：" + (err.hint || err.message), "bad");
      }
    });
  });

  const days = card.querySelector("#keyDays");
  if (days) {
    days.addEventListener("change", async () => {
      const value = Number(days.value);
      if (!Number.isFinite(value) || value < 1 || value > 180) {
        toast("只能是 1–180 天", "bad");
        days.value = String(S.settings.devicesKeyDurationDays || 180);
        return;
      }
      try {
        S.settings = await patch("/api/cp/settings", { devicesKeyDurationDays: value });
        toast("已更新密钥有效期", "ok");
      } catch (err) {
        toast("更新失败：" + (err.hint || err.message), "bad");
        days.value = String(S.settings.devicesKeyDurationDays || 180);
      }
    });
  }
}

function paintHooks(root) {
  const card = root.querySelector("#hooksCard");
  if (!card) return;
  const hooks = (S.webhooks && S.webhooks.webhooks) || [];
  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("bolt", 14)} Webhook</h2>
        <p>设备加入 / 离开等事件推送到外部系统</p></div>
      <a class="btn sm ghost" href="https://login.tailscale.com/admin/webhooks"
         target="_blank" rel="noopener">配置</a>
    </div>
    <div class="card-body">
      ${hooks.length ? hooks.map((hook) => `
        <div class="list-item">
          <span class="pill acc">${esc(hook.provider || "webhook")}</span>
          <div class="grow" style="min-width:0">
            <div class="mono small" style="word-break:break-all">${esc(hook.endpoint || "")}</div>
            <div class="small muted-2">${esc((hook.subscribedProperties || []).join(" · "))}</div>
          </div>
        </div>`).join("") : `<div class="small muted">还没有配置 webhook。</div>`}
    </div>`;
}
