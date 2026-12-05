const $ = s => document.querySelector(s);
let DATA = null, timer = null, META = null, TAGS = "";

/* ===== 运行环境信息（版本 / 演示模式 / 只读 / 配置路径） ===== */
async function loadMeta(){
  try{
    const j = await (await fetch("/api/health")).json();
    META = j;
    const ts = j.tailscale || {};
    const cfg = (j.config && j.config.path) || "";
    $("#verinfo").textContent = "v" + j.version + " · 自动刷新 15s";
    $("#verinfo").title = (ts.exe ? "tailscale: " + ts.exe + "\n" : "") + (cfg ? "config: " + cfg : "");
    if($("#cfgPath")) $("#cfgPath").textContent = cfg || "本机配置目录";
    TAGS = [
      j.demo ? '<span class="pill demo">演示数据</span>' : "",
      j.readonly ? '<span class="pill ro">只读</span>' : ""
    ].filter(Boolean).join(" ");
  }catch(e){
    /* 服务不可达时由 load() 统一提示 */
  }
}

function banner(title, hint, code){
  const el = $("#banner");
  el.hidden = false;
  el.innerHTML = `<div><div class="btitle">${esc(title)}</div>` +
    (hint ? `<div class="bhint">${esc(hint)}</div>` : "") +
    (code ? `<div><code>${esc(code)}</code></div>` : "") +
    `</div><button class="bclose" title="关闭" onclick="document.getElementById('banner').hidden=true">×</button>`;
}

function clearBanner(){ $("#banner").hidden = true; }

/* 只读模式下所有写操作统一拦在这里，避免点了没反应 */
function roBlock(){
  if(META && META.readonly){
    toast("只读模式：重启时去掉 --readonly 才能修改");
    return true;
  }
  return false;
}


const OS_ICON = {windows:"🪟", linux:"🐧", macOS:"🍎", iOS:"📱", android:"🤖", linux_2:"🐧"};

function esc(s){return String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}

function toast(msg){
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(t._t); t._t = setTimeout(()=>t.classList.remove("show"), 1600);
}

async function copy(text, label){
  try {
    await navigator.clipboard.writeText(text);
  } catch(e) {
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); ta.remove();
  }
  toast("已复制" + (label ? " " + label : "") + "：" + text);
}

function relTime(iso){
  if(!iso || iso.startsWith("0001")) return "";
  const d = new Date(iso); if(isNaN(d.getTime())) return "";
  const s = Math.floor((Date.now() - d.getTime())/1000);
  if(s < 0) return "刚刚";
  if(s < 60) return s + " 秒前";
  if(s < 3600) return Math.floor(s/60) + " 分钟前";
  if(s < 86400) return Math.floor(s/3600) + " 小时前";
  return Math.floor(s/86400) + " 天前";
}

function bytes(n){
  if(!n) return "—";
  const u = ["B","KB","MB","GB","TB"]; let i = 0, v = n;
  while(v >= 1024 && i < u.length-1){ v /= 1024; i++; }
  return v.toFixed(v >= 100 ? 0 : 1) + " " + u[i];
}

function shortUser(u){
  if(!u) return "";
  if(u.includes("@")) return "@" + u.split("@")[0];
  return "@" + u;
}

/* --- 密钥过期提醒（思路来自 uwu/tailscale-client 的 DeviceCard） --- */
function keyDays(p){
  const t = p.keyExpiry;
  if(!t || t.startsWith("0001")) return null;
  const d = new Date(t);
  if(isNaN(d.getTime())) return null;
  return Math.ceil((d.getTime() - Date.now()) / 86400000);
}
function expiryBadge(p){
  const n = keyDays(p);
  if(n === null) return "";
  if(n < 0) return `<span class="pill bad">密钥已过期，随时可能掉线</span>`;
  if(n <= 7) return `<span class="pill bad">密钥 ${n} 天后过期</span>`;
  if(n <= 30) return `<span class="pill warn">密钥 ${n} 天后过期</span>`;
  if(n <= 60) return `<span class="pill">密钥 ${n} 天后过期</span>`;
  return "";
}

function render(){
  const d = DATA; if(!d) return;
  const peers = d.peers || [];
  const online = peers.filter(p => p.online);
  const direct = online.filter(p => p.direct);
  const relays = new Set(online.filter(p => !p.direct && p.relay).map(p => p.relay));

  const s = d.self || {};
  $("#subline").innerHTML = `tailnet <code>${esc(d.tailnet || "—")}</code> · 客户端 <code>${esc((d.version||"").split("-t")[0])}</code> · 状态 ${esc(d.backendState||"")}` + (TAGS ? " " + TAGS : "");
  $("#selfline").innerHTML = [
    `本机 <b>${esc(s.host)}</b>`,
    s.ipv4 ? `<span class="ip" onclick="copy('${esc(s.ipv4)}','IPv4')" title="点击复制">${esc(s.ipv4)}</span>` : "",
    s.user ? shortUser(s.user) : "",
    s.relay ? `出口中继 <b>${esc(s.relay)}</b>` : ""
  ].filter(Boolean).join('<span class="sep">&nbsp;·&nbsp;</span>');

  const keyAlert = peers.filter(p => { const n = keyDays(p); return n !== null && n <= 30; }).length;

  const cards = [
    ["设备总数", peers.length, ""],
    ["在线", online.length, ""],
    ["直连", direct.length, ""],
    ["走中继", online.length - direct.length, ""]
  ];
  if(keyAlert) cards.push(["密钥告警", keyAlert, "color:var(--bad)"]);
  $("#stats").innerHTML = cards.map(([l,n,st]) => `<div class="stat"><div class="n" style="${st}">${n}</div><div class="l">${l}</div></div>`).join("");

  $("#gen").textContent = "更新于 " + (d.generated || "");
  renderRows();
}

function renderRows(){
  const q = ($("#q").value || "").trim().toLowerCase();
  const peers = (DATA.peers || []).filter(p => !q ||
    (p.host + " " + p.dns + " " + p.ipv4 + " " + p.os + " " + (p.tags||[]).join(" ")).toLowerCase().includes(q));

  if(!peers.length){
    $("#rows").innerHTML = `<tr><td colspan="6" class="empty">没有匹配的设备</td></tr>`;
    return;
  }

  $("#rows").innerHTML = peers.map((p,i) => {
    const idx = (DATA.peers||[]).indexOf(p);
    const conn = p.online
      ? (p.direct
          ? `<span class="pill ok">直连</span> <span class="i" style="font-family:var(--mono);font-size:11px;color:var(--muted-2)">${esc((p.curAddr||"").split(":")[0])}</span>`
          : `<span class="pill warn">中继 · DERP${p.relay ? "("+esc(p.relay)+")" : ""}</span>`)
      : `<span class="pill">离线${p.lastSeen && !p.lastSeen.startsWith("0001") ? " · " + relTime(p.lastSeen) : ""}</span>`;

    const badges = [
      expiryBadge(p),
      p.exitNode ? `<span class="pill acc">出口节点</span>` : "",
      p.exitOption && !p.exitNode ? `<span class="pill">可当出口</span>` : "",
      ...(p.tags||[]).map(t => `<span class="pill">${esc(t.replace(/^tag:/,""))}</span>`)
    ].filter(Boolean).join(" ");

    const dash = "—";
    return `
<tr class="${p.online ? "" : "offline"}" data-i="${idx}">
  <td>
    <div class="devcell">
      <span class="dot ${p.online ? "on pulse" : ""}"></span>
      <div>
        <div class="devname">${esc(p.host)} ${badges}</div>
        <div class="devmeta">${esc(p.dns || "")}</div>
      </div>
    </div>
  </td>
  <td>
    ${p.ipv4 ? `<span class="ip" title="点击复制 IPv4" onclick="copy('${esc(p.ipv4)}','IPv4')">${esc(p.ipv4)}</span>` : dash}
  </td>
  <td class="hide-sm"><span class="os"><span class="g">${OS_ICON[p.os] || "💻"}</span>${esc(p.os)}</span></td>
  <td>${conn}</td>
  <td class="hide-sm"><span style="font-size:11px;color:var(--muted-2);font-family:var(--mono);white-space:nowrap">↓${bytes(p.rx).replace(" ","")} ↑${bytes(p.tx).replace(" ","")}</span></td>
  <td>
    <div class="acts">
      <button class="ib" title="Ping 探测路径与延迟" onclick="ping(${idx}, this)">PING</button>
      <button class="ib" title="复制 SSH 命令" onclick="copy('tailscale ssh ${esc(p.host)}','SSH 命令')">SSH</button>
      ${p.online && p.ipv4 ? `<button class="ib" title="在浏览器打开 http://${esc(p.ipv4)}" onclick="window.open('http://${esc(p.ipv4)}','_blank')">WEB</button>` : ""}
    </div>
  </td>
</tr>
<tr class="pingrow" id="ping-${idx}" style="display:none"><td colspan="6"><div class="pingbox"></div></td></tr>`;
  }).join("");
}

async function ping(idx, btn){
  const p = DATA.peers[idx]; if(!p || !p.ipv4) return;
  const box = $("#ping-" + idx);
  box.style.display = "table-row";
  const pre = box.querySelector(".pingbox");
  pre.textContent = "探测中…";
  btn.disabled = true;
  try{
    const r = await fetch("/api/ping?ip=" + encodeURIComponent(p.ipv4));
    const j = await r.json();
    if(j.error){ pre.innerHTML = `<span class="bad">${esc(j.error)}</span>`; }
    else if(!j.lines || !j.lines.length){
      pre.innerHTML = `<span class="bad">无响应（设备可能已离线或未授权）</span>`;
    } else {
      pre.innerHTML = j.lines.map(ln => {
        if(/pong from/i.test(ln)) return `<b>${esc(ln)}</b>`;
        if(/no reply|timeout|unable|failed|error/i.test(ln)) return `<span class="bad">${esc(ln)}</span>`;
        return esc(ln);
      }).join("\n");
    }
  }catch(e){
    pre.innerHTML = `<span class="bad">请求失败：${esc(e.message)}</span>`;
  }finally{
    btn.disabled = false;
  }
}

/* --- 网络体检 / DERP 延迟（思路来自 trayscale 的 netcheck 视图） --- */
let HEALTH = null;

function fmtAddr(v){ return !v ? "—" : String(v).replace(/^yes,\s*/i, ""); }

function renderHealth(){
  const h = HEALTH;
  if(!h || h.error){
    $("#healthFacts").innerHTML = `<div class="fact"><div class="k">体检失败</div><div class="v" style="color:var(--bad)">${esc((h && h.error) || "未知错误")}</div></div>`;
    $("#healthDerp").innerHTML = "";
    return;
  }
  const f = h.fields || {};
  const yes = v => /^true$/i.test(v || "");
  const facts = [
    ["UDP 打洞能力", yes(f.UDP) ? "可用" : "不可用", yes(f.UDP) ? "var(--ok)" : "var(--bad)"],
    ["公网 IPv4", fmtAddr(f.IPv4), ""],
    ["公网 IPv6", fmtAddr(f.IPv6), ""],
    ["端口映射", f.PortMapping || "无", ""],
    ["NAT 类型", yes(f.MappingVariesByDestIP) ? "对称型 · 难打洞" : "锥型 · 易打洞", yes(f.MappingVariesByDestIP) ? "var(--warn)" : "var(--ok)"],
    ["最近 DERP", f["Nearest DERP"] || "—", ""]
  ];
  $("#healthFacts").innerHTML = facts.map(([k, v, c]) =>
    `<div class="fact"><div class="k">${k}</div><div class="v" ${c ? `style="color:${c}"` : ""}>${esc(v)}</div></div>`).join("");

  const max = Math.max(...h.derp.map(d => d.ms), 200);
  $("#healthDerp").innerHTML = h.derp.map(d => {
    const pct = Math.max(3, Math.min(100, (d.ms / max) * 100));
    const col = d.ms <= 50 ? "var(--ok)" : d.ms <= 150 ? "var(--accent)" : "var(--warn)";
    return `<div class="drow">
      <span class="nm" title="${esc(d.region || d.id)}">${esc(d.region || d.id)}</span>
      <span class="ms">${d.ms.toFixed(1)}ms</span>
      <span class="bar"><i style="width:${pct}%;background:${col}"></i></span>
    </div>`;
  }).join("");
}

async function toggleHealth(){
  const panel = $("#healthPanel");
  const btn = $("#health");
  if(panel.style.display !== "none"){
    panel.style.display = "none";
    btn.classList.remove("active");
    return;
  }
  panel.style.display = "block";
  btn.classList.add("active");
  if(HEALTH && !HEALTH.error){ renderHealth(); return; }
  btn.disabled = true;
  $("#healthFacts").innerHTML = `<div class="fact"><div class="k">探测中…</div><div class="v">netcheck 约需 3–8 秒</div></div>`;
  $("#healthDerp").innerHTML = "";
  try{
    const r = await fetch("/api/netcheck");
    HEALTH = await r.json();
  }catch(e){
    HEALTH = { error: e.message };
  }finally{
    btn.disabled = false;
  }
  renderHealth();
}

async function load(force){
  try{
    const r = await fetch("/api/status" + (force ? "?force=1" : ""));
    const j = await r.json();
    if(j.error){
      banner("无法读取 Tailscale 状态", j.hint || "请确认 Tailscale 已安装、已登录并在运行。",
             (j.code ? j.code + " · " : "") + j.error);
      $("#rows").innerHTML = `<tr><td colspan="6" class="empty">读取失败：${esc(j.error)}</td></tr>`;
      $("#refresh").disabled = false;
      return;
    }
    clearBanner();
    DATA = j; render();
    $("#refresh").disabled = false;
  }catch(e){
    banner("连不上本地面板服务", "这个进程可能已经退出，重新运行 tailnet-panel 即可。", e.message);
    $("#rows").innerHTML = `<tr><td colspan="6" class="empty">无法连接本地服务：${esc(e.message)}</td></tr>`;
  }
}

/* ===== 写操作统一入口（带 X-Panel 头，防跨站伪造） ===== */
function X(p, opt){
  opt = opt || {};
  const h = Object.assign({ "X-Panel": "1" }, opt.headers || {});
  if(opt.body) h["Content-Type"] = "application/json";
  return fetch(p, Object.assign({}, opt, { headers: h }));
}

function switchView(v){
  document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b.dataset.v === v));
  document.querySelectorAll(".view").forEach(el => { el.hidden = el.id !== "v-" + v; });
  const tools = document.querySelector(".tools");
  if(tools) tools.style.display = v === "overview" ? "flex" : "none";
  if(v === "account") loadAccount();
  if(v === "local") loadLocal();
}
document.querySelectorAll(".tab").forEach(b => b.addEventListener("click", () => switchView(b.dataset.v)));

function ask(title, val, placeholder){
  return new Promise(res => {
    $("#mTitle").textContent = title;
    const inp = $("#mInput");
    inp.value = val || ""; inp.placeholder = placeholder || "";
    $("#modal").hidden = false;
    setTimeout(() => { inp.focus(); inp.select(); }, 30);
    const done = v => {
      $("#modal").hidden = true;
      $("#mOk").onclick = null; $("#mCancel").onclick = null; inp.onkeydown = null;
      res(v);
    };
    $("#mOk").onclick = () => done(inp.value.trim());
    $("#mCancel").onclick = () => done(null);
    inp.onkeydown = e => {
      if(e.key === "Enter") done(inp.value.trim());
      if(e.key === "Escape") done(null);
    };
  });
}

/* ===== 账户管理（控制面 API） ===== */
let ACCT_DEV = [];

async function loadAccount(){
  const a = await (await fetch("/api/account")).json();
  if(!a.configured){
    $("#acctSetup").hidden = false;
    $("#acctMain").hidden = true;
    return;
  }
  $("#acctSetup").hidden = true;
  $("#acctMain").hidden = false;
  $("#acctNote").textContent = a.demo
    ? "演示模式 · 令牌不会写入磁盘"
    : "Key 尾号 " + a.tail + " · 仅存 " + (a.configPath || "本机配置文件");
  await refreshAcct();
  // 深链：#account/dev=<deviceId> 直接展开那台设备
  const m = (location.hash || "").match(/dev=([^&]+)/);
  if(m && ACCT_DEV.length){
    const idx = ACCT_DEV.findIndex(d => d.id === decodeURIComponent(m[1]));
    if(idx >= 0) manageDev(idx);
  }
  loadDns();
  loadAcl();
}

/* ===== DNS / ACL ===== */
let DNS = null;

async function loadDns(){
  $("#dnsRows").innerHTML = `<div class="empty">读取中…</div>`;
  try{
    const j = await (await fetch("/api/cp/dns")).json();
    if(j.error){
      $("#dnsRows").innerHTML = `<div class="empty">${esc(String(j.error).slice(0, 220))}</div>`;
      return;
    }
    DNS = j;
    renderDns();
  }catch(e){
    $("#dnsRows").innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

function renderDns(){
  const d = DNS || {};
  const magic = !!(d.preferences && d.preferences.magicDNS);
  $("#dnsRows").innerHTML =
    srow("MagicDNS", "用机器名互相访问（*.ts.net）",
      `<button class="sw ${magic ? "on" : ""}" onclick="setDns('preferences', {magicDNS: ${!magic}})"></button>`) +
    srow("全局域名服务器", "逗号分隔；留空使用默认解析器",
      `<input class="mInput" style="width:220px" id="nsIn" value="${esc((d.nameservers || []).join(','))}" placeholder="8.8.8.8">` +
      ` <button class="btn" onclick="setDns('nameservers', {nameservers: document.getElementById('nsIn').value.split(',').map(s=>s.trim()).filter(Boolean)})">保存</button>`) +
    srow("搜索域", "逗号分隔，用于补全短主机名",
      `<input class="mInput" style="width:220px" id="spIn" value="${esc((d.searchPaths || []).join(','))}" placeholder="corp.example.com">` +
      ` <button class="btn" onclick="setDns('searchpaths', {searchPaths: document.getElementById('spIn').value.split(',').map(s=>s.trim()).filter(Boolean)})">保存</button>`);
}

async function setDns(sub, body){
  if(roBlock()) return;
  const r = await X("/api/cp/dns?sub=" + sub, { method: "POST", body: JSON.stringify(body) });
  const j = await r.json();
  if(j.error){ toast("失败：" + String(j.error).replace(/\s+/g, " ").slice(0, 150)); return; }
  toast("DNS 已更新");
  await loadDns();
}

let ACL_ETAG = "", ACL_AT = 0;

async function loadAcl(){
  const box = $("#aclBox");
  box.value = "";
  box.placeholder = "// 读取中…";
  $("#aclState").textContent = "";
  try{
    const j = await (await fetch("/api/cp/acl")).json();
    if(j.error){
      box.placeholder = "// 读取失败：" + String(j.error).slice(0, 200) +
        (j.hint ? "\n// " + j.hint : "");
      return;
    }
    box.value = j.raw || "";
    ACL_ETAG = j.etag || "";
    ACL_AT = Date.now();
    renderAclState("已载入");
    renderAclSummary(j.raw || "");
  }catch(e){
    box.placeholder = "// " + e.message;
  }
}

function renderAclState(prefix){
  const el = $("#aclState");
  if(!el) return;
  const et = ACL_ETAG ? ACL_ETAG.replace(/^"|"$/g, "").slice(0, 8) : "无";
  const ago = ACL_AT ? Math.round((Date.now() - ACL_AT) / 1000) + "s 前" : "";
  el.textContent = `${prefix} · ETag ${et} · ${ago}`;
}

/* HuJSON → 对象：只用于把当前策略渲染成人类可读的摘要，不参与保存。
   保存走的是原文回传，所以注释和排版不会丢。 */
function hujsonParse(text){
  let out = "", i = 0, inStr = false, esc = false;
  while(i < text.length){
    const c = text[i], n = text[i + 1];
    if(inStr){
      out += c;
      if(esc) esc = false;
      else if(c === "\\") esc = true;
      else if(c === '"') inStr = false;
      i++;
      continue;
    }
    if(c === '"'){ inStr = true; out += c; i++; continue; }
    if(c === "/" && n === "/"){ while(i < text.length && text[i] !== "\n") i++; continue; }
    if(c === "/" && n === "*"){
      i += 2;
      while(i < text.length && !(text[i] === "*" && text[i + 1] === "/")) i++;
      i += 2;
      continue;
    }
    out += c; i++;
  }
  out = out.replace(/,\s*([}\]])/g, "$1");
  return JSON.parse(out);
}

function renderAclSummary(raw){
  const box = $("#aclSummary");
  if(!raw.trim()){ box.innerHTML = ""; return; }
  let p;
  try{ p = hujsonParse(raw); }
  catch(e){
    box.innerHTML = `<div class="hint">摘要解析失败（不影响原文保存）：${esc(e.message)}</div>`;
    return;
  }
  const kv = obj => Object.entries(obj || {}).map(([k, v]) =>
    `<div class="rtRow"><span style="min-width:160px;color:var(--muted)">${esc(k)}</span>` +
    `<span style="white-space:normal">${esc(Array.isArray(v) ? v.join(", ") : String(v))}</span></div>`).join("");
  const rules = (p.acls || []).map(r =>
    `<div class="rtRow"><span class="pill">${esc(r.action || "accept")}</span>` +
    `<span style="color:var(--muted);white-space:normal">${esc((r.src || []).join(", "))}</span>` +
    `<span>→</span><span style="white-space:normal">${esc((r.dst || []).join(", "))}</span></div>`).join("");
  const sec = (title, inner) => inner
    ? `<div style="margin-bottom:12px"><div style="font-size:12px;font-weight:600;margin-bottom:4px">${esc(title)}</div>` +
      `<div style="max-height:150px;overflow:auto">${inner}</div></div>`
    : "";
  box.innerHTML =
    sec("groups（" + Object.keys(p.groups || {}).length + "）", kv(p.groups)) +
    sec("hosts（" + Object.keys(p.hosts || {}).length + "）", kv(p.hosts)) +
    sec("acls（" + (p.acls || []).length + " 条规则）", rules) +
    (p.ssh ? sec("ssh 规则（" + (p.ssh || []).length + "）", `<div class="hint">已配置 SSH 策略</div>`) : "");
}

$("#validateAcl").addEventListener("click", async () => {
  const text = $("#aclBox").value.trim();
  if(!text){ toast("策略为空"); return; }
  const btn = $("#validateAcl");
  btn.disabled = true;
  try{
    const r = await X("/api/cp/acl/validate", { method: "POST", body: JSON.stringify({ acl: text }) });
    const j = await r.json();
    if(j.error) toast("校验未通过：" + String(j.hint || j.error).replace(/\s+/g, " ").slice(0, 160));
    else toast("校验通过，可以保存");
  }finally{
    btn.disabled = false;
  }
});

$("#saveAcl").addEventListener("click", async () => {
  if(roBlock()) return;
  const text = $("#aclBox").value.trim();
  if(!text){ toast("策略为空"); return; }
  if(!confirm("用编辑框内容覆盖当前访问策略？\n\n规则写错可能让设备之间突然不通。")) return;
  const btn = $("#saveAcl");
  btn.disabled = true;
  try{
    const r = await X("/api/cp/acl", {
      method: "POST",
      body: JSON.stringify({ acl: text, etag: ACL_ETAG })
    });
    const j = await r.json();
    if(j.error){
      toast("保存失败：" + String(j.hint || j.error).replace(/\s+/g, " ").slice(0, 160));
      if(j.code === "etag_mismatch") renderAclState("已被改动，请重新载入");
      return;
    }
    if(j.etag) ACL_ETAG = j.etag;
    ACL_AT = Date.now();
    toast("策略已保存并生效");
    renderAclState("已保存");
    await loadAcl();
  }finally{
    btn.disabled = false;
  }
});
$("#reloadAcl").addEventListener("click", loadAcl);

async function refreshAcct(){
  $("#acctRows").innerHTML = `<tr><td colspan="6" class="empty">正在从 api.tailscale.com 拉取…</td></tr>`;
  try{
    const r = await fetch("/api/cp/devices");
    const j = await r.json();
    if(j.error){
      $("#acctRows").innerHTML = `<tr><td colspan="6" class="empty">拉取失败：${esc(String(j.error).slice(0,300))}<br><br>通常是 Key 权限不足、已吊销或已过期</td></tr>`;
      return;
    }
    ACCT_DEV = j.devices || [];
    renderAcct();
  }catch(e){
    $("#acctRows").innerHTML = `<tr><td colspan="6" class="empty">${esc(e.message)}</td></tr>`;
  }
}

function renderAcct(){
  const list = ACCT_DEV;
  const expiring = list.filter(d => {
    if(d.keyExpiryDisabled || !d.expires) return false;
    const n = keyDays({ keyExpiry: d.expires });
    return n !== null && n <= 30;
  }).length;

  const cards = [
    ["账号设备总数", list.length, ""],
    ["已授权", list.filter(d => d.authorized).length, ""],
    ["密钥告警", expiring, expiring ? "color:var(--bad)" : ""],
    ["带标签", list.filter(d => (d.tags || []).length).length, ""]
  ];
  $("#acctStats").innerHTML = cards.map(([l,n,st]) =>
    `<div class="stat"><div class="n" style="${st}">${n}</div><div class="l">${l}</div></div>`).join("");

  $("#acctRows").innerHTML = list.map((d, i) => {
    let key;
    if(d.keyExpiryDisabled){
      key = `<span class="pill ok">已关闭过期</span>`;
    } else {
      const n = d.expires ? keyDays({ keyExpiry: d.expires }) : null;
      if(n === null) key = `<span class="pill">—</span>`;
      else if(n < 0) key = `<span class="pill bad">已过期</span>`;
      else if(n <= 7) key = `<span class="pill bad">${n} 天后</span>`;
      else if(n <= 30) key = `<span class="pill warn">${n} 天后</span>`;
      else key = `<span class="pill">${n} 天后</span>`;
    }

    const tags = (d.tags || []).length
      ? d.tags.map(t => `<span class="pill">${esc(String(t).replace(/^tag:/, ""))}</span>`).join(" ")
      : `<span style="color:var(--muted-2);font-size:11.5px">无标签</span>`;
    const routes = (d.enabledRoutes || []).map(r => `<span class="pill acc">${esc(r)}</span>`).join(" ");
    const pending = (d.advertisedRoutes || []).filter(r => !(d.enabledRoutes || []).includes(r));
    const pendb = pending.length
      ? `<span class="pill warn" title="设备已宣告但尚未批准">待批准 ${pending.length}</span>` : "";
    const exitb = d.isExitNode ? `<span class="pill acc">出口</span>` : "";

    return `<tr>
      <td>
        <div class="devname">${esc(d.hostname || d.name || "")} ${exitb}</div>
        <div class="devmeta">${esc(d.name || "")}</div>
      </td>
      <td>${d.ipv4 ? `<span class="ip" onclick="copy('${esc(d.ipv4)}','IPv4')">${esc(d.ipv4)}</span>` : "—"}</td>
      <td>${tags} ${routes} ${pendb}</td>
      <td><span onclick="manageDev(${i})" style="cursor:pointer" title="点击管理密钥过期">${key}</span></td>
      <td><span style="font-size:11.5px;color:var(--muted-2)">${esc(d.lastSeen ? relTime(d.lastSeen) : "—")}</span></td>
      <td>
        <div class="acts" style="opacity:1">
          <button class="tb" onclick="manageDev(${i})">管理</button>
          <button class="tb danger" onclick="delDev(${i})">删除</button>
        </div>
      </td>
    </tr>`;
  }).join("") || `<tr><td colspan="6" class="empty">没有设备</td></tr>`;
}

/* ===== 单台设备管理（密钥过期 / 授权 / 出口 / 子网路由 / 标签 / 改名） ===== */
let DM = null;

function closeDev(){
  $("#devModal").hidden = true;
  DM = null;
}

function manageDev(i){
  const d = ACCT_DEV[i];
  if(!d) return;
  DM = {
    i: i, d: d,
    keyOff: !!d.keyExpiryDisabled,
    auth: !!d.authorized,
    exit: !!d.isExitNode,
    routes: new Set(d.enabledRoutes || [])
  };

  const advertised = d.advertisedRoutes || [];
  const enabled = d.enabledRoutes || [];
  const all = Array.from(new Set([].concat(advertised, enabled)));
  const routeHtml = all.length ? all.map(r =>
    `<div class="rtRow"><input type="checkbox" data-route="${esc(r)}" ${enabled.includes(r) ? "checked" : ""}>` +
    `<span>${esc(r)}</span>` +
    `<span class="rtState">${advertised.includes(r) ? "设备已宣告" : "已批准"}</span></div>`).join("")
    : `<div class="rtEmpty">这台设备没有宣告任何网段。需要先在它上面执行<br>` +
      `<code>tailscale up --advertise-routes=192.168.0.0/24</code><br>宣告之后这里才会出现可批准的条目。</div>`;

  $("#dmTitle").innerHTML = `${esc(d.hostname || d.name || "")} ` +
    `<span class="dmMeta">${esc(d.ipv4 || "")} · ${esc(d.os || "")} · ${esc(d.user || "")}</span>`;

  $("#dmBody").innerHTML =
    `<div class="srow"><div><div class="lb">设备名</div>` +
      `<div class="dsc">管理台显示名，不改 MagicDNS 域名</div></div>` +
      `<input class="inp" id="dmName" value="${esc(d.hostname || "")}" autocomplete="off" spellcheck="false"></div>` +
    `<div class="srow"><div><div class="lb">标签</div>` +
      `<div class="dsc">决定它在 ACL 里以 <code>tag:xxx</code> 身份出现，逗号分隔</div></div>` +
      `<input class="inp" id="dmTags" value="${esc((d.tags || []).join(", "))}" placeholder="tag:server, tag:prod" autocomplete="off" spellcheck="false"></div>` +
    `<div class="srow"><div><div class="lb">密钥永不过期</div>` +
      `<div class="dsc">开启后密钥不会到期，设备不会掉线（长期在线的机器常用）；关闭则${d.expires ? "到期（" + esc(d.expires.slice(0, 10)) + "）后需要重新登录" : "到期后需要重新登录"}</div></div>` +
      `<button class="sw ${DM.keyOff ? "on" : ""}" id="dmKey" title="${DM.keyOff ? "已关闭密钥过期" : "密钥会到期"}"></button></div>` +
    `<div class="srow"><div><div class="lb">设备授权</div>` +
      `<div class="dsc">关闭后这台设备无法接入 tailnet</div></div>` +
      `<button class="sw ${DM.auth ? "on" : ""}" id="dmAuth"></button></div>` +
    `<div class="srow"><div><div class="lb">出口节点</div>` +
      `<div class="dsc">允许它作为 exit node 承担公网出口</div></div>` +
      `<button class="sw ${DM.exit ? "on" : ""}" id="dmExit"></button></div>` +
    `<div class="srow" style="align-items:flex-start"><div style="flex:1"><div class="lb">子网路由</div>` +
      `<div class="dsc">勾选即批准该网段，取消勾选等于撤销</div>` +
      `<div class="rtList">${routeHtml}</div></div></div>` +
    `<div class="dmNote">子网路由必须先在设备端宣告（<code>tailscale up --advertise-routes=…</code>），这里只是批准；勾选 <code>0.0.0.0/0</code> 并开启出口节点，它才会真正承担公网出口。</div>`;

  const tog = (sel, key) => {
    const btn = $(sel);
    if(!btn) return;
    btn.onclick = () => { DM[key] = !DM[key]; btn.classList.toggle("on", DM[key]); };
  };
  tog("#dmKey", "keyOff");
  tog("#dmAuth", "auth");
  tog("#dmExit", "exit");

  $("#devModal").hidden = false;
}

$("#dmCancel").addEventListener("click", closeDev);

$("#dmDelete").addEventListener("click", () => {
  if(!DM) return;
  const i = DM.i;
  closeDev();
  delDev(i);
});

$("#dmSave").addEventListener("click", async () => {
  if(roBlock()) return;
  if(!DM) return;
  const d = DM.d;
  const name = ($("#dmName").value || "").trim();
  const tags = ($("#dmTags").value || "").split(",").map(s => s.trim()).filter(Boolean);
  const routes = Array.from(document.querySelectorAll("#dmBody input[data-route]:checked"))
    .map(el => el.dataset.route);

  const jobs = [];
  const same = (a, b) => a.slice().sort().join("\u0000") === b.slice().sort().join("\u0000");
  if(name && name !== (d.hostname || "")) jobs.push(["name", { name: name }]);
  if(!same(tags, d.tags || [])) jobs.push(["tags", { tags: tags }]);
  if(DM.keyOff !== !!d.keyExpiryDisabled) jobs.push(["key", { keyExpiryDisabled: DM.keyOff }]);
  if(DM.auth !== !!d.authorized) jobs.push(["authorized", { authorized: DM.auth }]);
  if(!same(routes, d.enabledRoutes || []) || DM.exit !== !!d.isExitNode){
    jobs.push(["routes", { routes: routes, setExitNode: DM.exit }]);
  }

  if(!jobs.length){ toast("没有改动"); closeDev(); return; }

  const btn = $("#dmSave");
  btn.disabled = true; btn.textContent = "提交中…";
  const bad = [];
  for(const job of jobs){
    const r = await X("/api/cp/device?id=" + encodeURIComponent(d.id) + "&action=" + job[0],
                      { method: "POST", body: JSON.stringify(job[1]) });
    const j = await r.json().catch(() => ({ error: "响应不是 JSON" }));
    if(j.error) bad.push(job[0] + "：" + String(j.hint || j.error).replace(/\s+/g, " ").slice(0, 90));
  }
  btn.disabled = false; btn.textContent = "应用改动";
  closeDev();
  await refreshAcct();
  toast(bad.length ? "部分失败 — " + bad[0] + (bad.length > 1 ? " 等 " + bad.length + " 项" : "")
                   : "已应用 " + jobs.length + " 项改动");
});

async function delDev(i){
  if(roBlock()) return;
  const d = ACCT_DEV[i];
  if(!confirm(`从 tailnet 删除「${d.hostname || d.name}」？\n\n设备会立刻失去网络访问，重装后要重新登录授权。不可撤销。`)) return;
  const r = await X("/api/cp/device?id=" + encodeURIComponent(d.id), { method: "DELETE" });
  const j = await r.json();
  if(j.error){ toast("失败：" + String(j.error).slice(0, 150)); return; }
  toast("已删除");
  await refreshAcct();
}

$("#saveKey").addEventListener("click", async e => {
  if(roBlock()) return;
  const key = $("#apiKey").value.trim();
  if(!key){ toast("先粘贴 Key"); return; }
  const btn = e.currentTarget;
  btn.disabled = true; btn.textContent = "验证中…";
  try{
    const r = await X("/api/account", { method: "POST", body: JSON.stringify({ apiKey: key }) });
    const j = await r.json();
    if(j.error){
      toast("验证失败：" + String(j.error).replace(/\s+/g, " ").slice(0, 150));
      return;
    }
    $("#apiKey").value = "";
    toast("验证通过，读到 " + j.count + " 台设备");
    await loadAccount();
  } finally {
    btn.disabled = false; btn.textContent = "保存并验证";
  }
});

$("#clearKey").addEventListener("click", async () => {
  if(roBlock()) return;
  if(!confirm("清除本机保存的 API Key？账户管理会不可用，设备概览不受影响。")) return;
  await X("/api/account", { method: "DELETE" });
  toast("已清除");
  await loadAccount();
});

/* ===== 本机设置（tailscale set） ===== */
let LOCAL = null;

async function loadLocal(){
  $("#localRows").innerHTML = `<div class="empty">读取中…</div>`;
  try{
    const r = await fetch("/api/local/prefs");
    const j = await r.json();
    if(j.error) throw new Error(j.error);
    LOCAL = j;
    renderLocal();
  }catch(e){
    $("#localRows").innerHTML = `<div class="empty">读取失败：${esc(e.message)}<br><br>确认 Tailscale 正在运行</div>`;
  }
}

function srow(label, desc, control){
  return `<div class="srow"><div><div class="lb">${label}</div><div class="dsc">${desc}</div></div><div>${control}</div></div>`;
}

function renderLocal(){
  const p = LOCAL;
  const peers = ((DATA && DATA.peers) || []).filter(x => x.exitOption && x.online);
  const opts = [`<option value="">不使用出口节点</option>`].concat(
    peers.map(x => `<option value="${esc(x.ipv4)}" ${p.exitNode === x.ipv4 ? "selected" : ""}>${esc(x.host)} · ${esc(x.ipv4)}</option>`)
  );
  if(p.exitNode && !peers.some(x => x.ipv4 === p.exitNode)){
    opts.push(`<option value="${esc(p.exitNode)}" selected>${esc(p.exitNode)}（当前）</option>`);
  }

  $("#localRows").innerHTML =
    srow("连接状态", p.running ? "已连接到 tailnet" : "已断开", 
      `<button class="btn" onclick="conn('${p.running ? "down" : "up"}')">${p.running ? "断开" : "连接"}</button>`) +
    srow("出口节点", "把这台机器的公网流量从指定设备出口",
      `<select class="sel" onchange="setLocal({exitNode: this.value})">${opts.join("")}</select>`) +
    srow("接受子网路由", "访问其他设备宣告的网段，如 192.168.0.0/24",
      `<button class="sw ${p.acceptRoutes ? "on" : ""}" onclick="setLocal({acceptRoutes: ${!p.acceptRoutes}})"></button>`) +
    srow("接受 Tailscale DNS", "使用 MagicDNS 与全局 DNS 设置",
      `<button class="sw ${p.acceptDNS ? "on" : ""}" onclick="setLocal({acceptDNS: ${!p.acceptDNS}})"></button>`) +
    srow("屏蔽入站连接 ShieldsUp", "拒绝所有来自 tailnet 的入站流量",
      `<button class="sw ${p.shieldsUp ? "on" : ""}" onclick="setLocal({shieldsUp: ${!p.shieldsUp}})"></button>`) +
    srow("访问出口节点的局域网", "用出口节点时仍可访问它所在 LAN",
      `<button class="sw ${p.exitNodeAllowLAN ? "on" : ""}" onclick="setLocal({exitNodeAllowLAN: ${!p.exitNodeAllowLAN}})"></button>`) +
    srow("本机主机名", "留空表示跟随系统主机名",
      `<input class="mInput" style="width:170px" id="hostnameIn" value="${esc(p.hostname)}" placeholder="系统默认">` +
      ` <button class="btn" onclick="setLocal({hostname: document.getElementById('hostnameIn').value})">保存</button>`);
}

async function setLocal(patch){
  if(roBlock()) return;
  const r = await X("/api/local/prefs", { method: "POST", body: JSON.stringify(patch) });
  const j = await r.json();
  if(j.error){ toast("失败：" + String(j.error).replace(/\s+/g, " ").slice(0, 160)); return; }
  LOCAL = j;
  renderLocal();
  toast("已生效");
  load(true);
}

async function conn(action){
  if(roBlock()) return;
  const r = await X("/api/local/conn?action=" + action, { method: "POST", body: "{}" });
  const j = await r.json();
  if(j.error){ toast("失败：" + String(j.error).slice(0, 160)); return; }
  LOCAL = j;
  renderLocal();
  toast(action === "down" ? "已断开" : "已连接");
  load(true);
}

$("#whoisBtn").addEventListener("click", async () => {
  const ip = $("#whoisIp").value.trim();
  const out = $("#whoisOut");
  if(!ip){ toast("先填一个 100.x 地址"); return; }
  out.style.display = "block";
  out.textContent = "查询中…";
  try{
    const r = await fetch("/api/local/whois?ip=" + encodeURIComponent(ip));
    const j = await r.json();
    out.textContent = j.text || j.error || "无结果";
  }catch(e){
    out.textContent = "查询失败：" + e.message;
  }
});

$("#q").addEventListener("input", renderRows);
$("#health").addEventListener("click", toggleHealth);
$("#healthClose").addEventListener("click", toggleHealth);
$("#refresh").addEventListener("click", e => { e.currentTarget.disabled = true; load(true); });
document.addEventListener("keydown", e => {
  if(e.key === "/" && document.activeElement !== $("#q")){ e.preventDefault(); $("#q").focus(); }
  if(e.key === "Escape"){ $("#q").value = ""; renderRows(); $("#q").blur(); }
});

(async () => { await loadMeta(); await load(true); })();
if(location.hash.startsWith("#health")) toggleHealth();
else if(location.hash.startsWith("#account")) switchView("account");
else if(location.hash.startsWith("#local")) switchView("local");
timer = setInterval(() => { if(!document.hidden) load(false); }, 15000);
