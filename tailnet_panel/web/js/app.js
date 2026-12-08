/* App shell: routing, navigation, theme, command palette, global banner. */

import { S, emit, on, hasToken } from "./state.js";
import { loadHealth, loadAccount, loadSnapshot, loadDevices, loadUpdate, invalidate } from "./data.js";
import { esc, icon, toast, closeDrawer, closeModal, relTime } from "./ui.js";
import { get } from "./api.js";

import * as overview from "./views/overview.js";
import * as devices from "./views/devices.js";
import * as network from "./views/network.js";
import * as policy from "./views/policy.js";
import * as account from "./views/account.js";
import * as local from "./views/local.js";
import * as settings from "./views/settings.js";
import * as mcpView from "./views/mcp.js";
import * as reposView from "./views/repos.js";
import * as guardView from "./views/guard.js";
import * as logs from "./views/logs.js";
import * as about from "./views/about.js";

const VIEWS = { overview, devices, network, policy, account, local, settings,
  repos: reposView, mcp: mcpView, guard: guardView, logs, about };

/* Ten pages in one flat list read as a pile. They are four kinds of thing:
   what the tailnet looks like, how other software gets in, and how this
   machine runs the panel. The first item stays label-less so the sidebar still
   starts with a page rather than a heading. */
const NAV_GROUPS = [
  { id: "start", label: "", items: [
    { id: "overview", label: "概览", icon: "grid" },
  ] },
  { id: "tailnet", label: "tailnet", items: [
    { id: "devices", label: "设备", icon: "monitor", badge: "devices" },
    { id: "network", label: "网络", icon: "globe" },
    { id: "policy", label: "访问策略", icon: "shield", needToken: true },
    { id: "account", label: "账户", icon: "users" },
  ] },
  { id: "access", label: "接入", items: [
    { id: "repos", label: "代码托管", icon: "route" },
    { id: "mcp", label: "MCP", icon: "code" },
  ] },
  { id: "safety", label: "安全", items: [
    { id: "guard", label: "审计", icon: "eye", badge: "pending" },
    { id: "logs", label: "日志", icon: "wrap" },
  ] },
  { id: "machine", label: "本机", items: [
    { id: "local", label: "本机设置", icon: "laptop" },
    { id: "settings", label: "面板设置", icon: "gear", desktopOnly: true },
    { id: "about", label: "关于", icon: "info" },
  ] },
];

const NAV = NAV_GROUPS.flatMap((group) => group.items);

const viewEl = () => document.getElementById("view");

/* ------------------------------------------------------------------- routing */
export function parseRoute() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [name] = raw.split(/[/?]/);
  const legacy = { health: "network", acl: "policy", dev: "devices" };
  const id = VIEWS[raw] ? raw : VIEWS[name] ? name : legacy[name] || legacy[raw] || "overview";
  // Device ids are opaque tokens, but the deep link also accepts an IP address.
  const dev = raw.match(/dev=([A-Za-z0-9_.:-]+)/);
  return { id, deviceId: dev ? dev[1] : "" };
}

function hashFor(id, deviceId = "") {
  return "#/" + id + (deviceId ? "/dev=" + encodeURIComponent(deviceId) : "");
}

async function go(id, { filter = null, deviceId = "" } = {}) {
  if (!VIEWS[id]) id = "overview";
  S.view = id;
  if (filter) S.filter = filter;
  // Keep a deeper address ("#/settings/access", "#/devices/dev=…") instead of
  // flattening it to the view id: the view may use the tail itself, and rewriting
  // here would destroy the deep link before the view ever sees it.
  if (!location.hash.startsWith("#/" + id)) history.replaceState(null, "", "#/" + id);

  const mod = VIEWS[id];
  const root = viewEl();
  root.className = "content view";
  document.getElementById("ptitle").textContent = mod.meta.title;
  paintSub(mod);
  paintNav();

  try {
    await mod.render(root);
  } catch (err) {
    root.innerHTML = `<div class="card"><div class="card-body">
      <div class="result-line bad">${icon("alert", 14)}<span class="grow">${esc(err.message)}</span></div>
      <div class="small muted" style="margin-top:8px">${esc(err.hint || "")}</div>
    </div></div>`;
    toast("页面加载失败：" + err.message, "bad");
  }
  paintSub(mod);
  paintNav();

  if (deviceId && id === "devices") {
    const { openDeviceDrawer } = await import("./device-drawer.js");
    const row = devices.deviceRows().find((item) => item.id === deviceId || item.ipv4 === deviceId);
    if (row) {
      // Keep the deep link in the address bar so a reload lands on the same
      // device; closing the drawer trims it back to the plain list.
      history.replaceState(null, "", hashFor(id, deviceId));
      openDeviceDrawer(row, {
        onChanged: () => devices.render(viewEl()),
        onClose: () => history.replaceState(null, "", hashFor("devices")),
      });
    }
  }
}

/* ---------------------------------------------------------------- navigation */
function paintSub(mod) {
  const sub = document.getElementById("psub");
  sub.innerHTML = mod.meta.subtitle ? mod.meta.subtitle() : "";
  if (S.caps && !S.caps.desktop) {
    sub.insertAdjacentHTML("beforeend",
      ' <span class="pill outline" title="浏览器打开的面板只用于查看">只读视图</span>');
  }
}

function paintNav() {
  const nav = document.getElementById("nav");
  const deviceCount = devices.deviceRows().length;
  const desktop = !S.caps || S.caps.desktop;
  const visible = (item) => (!item.needToken || hasToken())
    && (!item.desktopOnly || desktop);
  const button = (item) => {
    let badge = "";
    if (item.badge === "devices" && deviceCount) {
      badge = `<span class="cnt">${deviceCount}</span>`;
    } else if (item.badge === "pending" && S.guardPending) {
      badge = `<span class="cnt alert">${S.guardPending}</span>`;
    }
    return `<button class="nav-item" data-nav="${item.id}"
      ${S.view === item.id ? 'aria-current="page"' : ""}>
      ${icon(item.icon, 15)}<span>${esc(item.label)}</span>${badge}
    </button>`;
  };

  nav.innerHTML = NAV_GROUPS.map((group) => {
    const items = group.items.filter(visible);
    if (!items.length) return "";
    const head = group.label ? `<div class="nav-label">${esc(group.label)}</div>` : "";
    return `<div class="nav-group" data-group="${group.id}">${head}${items.map(button).join("")}</div>`;
  }).join("");

  nav.querySelectorAll("[data-nav]").forEach((btn) => {
    btn.addEventListener("click", () => { closeDrawer(); go(btn.dataset.nav); });
  });

  const meta = document.getElementById("sideMeta");
  const health = S.health || {};
  const bits = [];
  if (health.demo) bits.push(`<span class="pill acc">演示数据</span>`);
  if (health.readonly) bits.push(`<span class="pill warn">只读</span>`);
  const info = S.update;
  if (info && info.ok && info.newer && skipped() !== info.tag) {
    bits.push(`<span class="pill acc" title="有新版本 ${esc(info.tag)}">可更新</span>`);
  }
  bits.push(`<span class="dot"></span><span>v${esc(health.version || "—")}</span>`);
  meta.innerHTML = bits.join("");

  const pill = document.getElementById("tokenPill");
  if (pill) {
    pill.innerHTML = hasToken()
      ? `<span class="pill ok" title="API 令牌可用"><span class="dt"></span>已连接</span>`
      : `<span class="pill outline" title="配置令牌可管理远端设备">仅本机</span>`;
  }
}

/* --------------------------------------------------------------------- theme */
function applyTheme() {
  const root = document.documentElement;
  if (S.theme === "auto") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", S.theme);
  const btn = document.getElementById("themeBtn");
  if (!btn) return;
  const dark = S.theme === "dark" || (S.theme === "auto"
    && window.matchMedia("(prefers-color-scheme: dark)").matches);
  btn.innerHTML = `${icon(dark ? "sun" : "moon", 15)}<span>${dark ? "浅色模式" : "深色模式"}</span>`;
}

/* The settings page owns the *default* theme; the sidebar button owns this
   browser's override. Both end up here. */
export function setTheme(name, { persist = false } = {}) {
  S.theme = ["light", "dark", "auto"].includes(name) ? name : "auto";
  if (persist || localStorage.getItem("tnp.theme")) {
    localStorage.setItem("tnp.theme", S.theme);
  }
  applyTheme();
}

function cycleTheme() {
  const order = S.theme === "auto" ? ["light"] : S.theme === "light" ? ["dark"] : ["auto"];
  S.theme = order[0];
  localStorage.setItem("tnp.theme", S.theme);
  applyTheme();
  toast(S.theme === "auto" ? "跟随系统" : S.theme === "dark" ? "深色模式" : "浅色模式", "ok");
}

/* ------------------------------------------------------------------- palette */
const COMMANDS = [
  { id: "overview", label: "跳到概览", icon: "grid", run: () => go("overview") },
  { id: "devices", label: "跳到设备", icon: "monitor", run: () => go("devices") },
  { id: "network", label: "跳到网络（DNS / 体检）", icon: "globe", run: () => go("network") },
  { id: "policy", label: "跳到访问策略", icon: "shield", run: () => go("policy"), needToken: true },
  { id: "account", label: "跳到账户", icon: "users", run: () => go("account") },
  { id: "local", label: "跳到本机设置", icon: "laptop", run: () => go("local") },
  { id: "mcp", label: "MCP 服务与令牌", icon: "code", run: () => go("mcp") },
  { id: "guard", label: "审计与待审批", icon: "eye", run: () => go("guard") },
  { id: "logs", label: "查看操作日志", icon: "wrap", run: () => go("logs") },
  { id: "settings", label: "跳到面板设置", icon: "gear", run: () => go("settings") },
  { id: "about", label: "关于与版本", icon: "info", run: () => go("about") },
  { id: "update", label: "检查更新", icon: "refresh", run: () => { go("about"); syncUpdate({ force: true }); } },
  { id: "netcheck", label: "跑一次网络体检", icon: "wifi", run: () => { S.netcheck = null; go("network"); } },
  { id: "theme", label: "切换深浅色", icon: "moon", run: cycleTheme },
  { id: "refresh", label: "刷新当前页", icon: "refresh", run: () => reload() },
  { id: "token", label: "配置 / 更换 API 令牌", icon: "key", run: () => go("settings") },
];

let paletteIndex = 0;
let paletteItems = [];

function openPalette() {
  const host = document.getElementById("palette");
  const input = document.getElementById("paletteInput");
  host.hidden = false;
  document.getElementById("scrim").hidden = false;
  input.value = "";
  input.focus();
  paintPalette("");
}

function closePalette() {
  const host = document.getElementById("palette");
  if (host.hidden) return;
  host.hidden = true;
  if (document.getElementById("drawer").hidden && document.getElementById("modal").hidden) {
    document.getElementById("scrim").hidden = true;
  }
}

function paintPalette(query) {
  const q = query.trim().toLowerCase();
  const commands = COMMANDS.filter((cmd) => (!cmd.needToken || hasToken()))
    .filter((cmd) => !q || cmd.label.toLowerCase().includes(q));

  const deviceItems = q
    ? devices.deviceRows()
      .filter((row) => [row.name, row.ipv4, row.hostname, row.os, ...(row.tags || [])]
        .filter(Boolean).join(" ").toLowerCase().includes(q))
      .slice(0, 6)
      .map((row) => ({
        label: row.name,
        icon: "monitor",
        sub: row.ipv4 || row.os,
        run: () => {
          if (row.id) {
            const dev = devices.deviceRows().find((item) => item.id === row.id) || row;
            import("./device-drawer.js").then(({ openDeviceDrawer }) =>
              openDeviceDrawer(dev, { onChanged: () => devices.render(viewEl()) }));
          } else {
            go("devices", { filter: "all" });
          }
        },
      }))
    : [];

  paletteItems = [...commands, ...deviceItems];
  paletteIndex = 0;

  const list = document.getElementById("paletteList");
  if (!paletteItems.length) {
    list.innerHTML = `<div class="palette-empty">没有匹配项</div>`;
    return;
  }
  list.innerHTML = paletteItems.map((item, index) => `
    <div class="palette-item" data-index="${index}" ${index === 0 ? 'data-sel="1"' : ""}>
      ${icon(item.icon || "chevron", 14)}
      <span>${esc(item.label)}</span>
      ${item.sub ? `<span class="sub">${esc(item.sub)}</span>` : ""}
    </div>`).join("");
  list.querySelectorAll("[data-index]").forEach((el) => {
    el.addEventListener("mouseenter", () => selectPalette(Number(el.dataset.index)));
    el.addEventListener("click", () => runPalette(Number(el.dataset.index)));
  });
}

function selectPalette(index) {
  paletteIndex = Math.max(0, Math.min(paletteItems.length - 1, index));
  const list = document.getElementById("paletteList");
  list.querySelectorAll("[data-index]").forEach((el) => {
    el.setAttribute("data-sel", Number(el.dataset.index) === paletteIndex ? "1" : "0");
    if (Number(el.dataset.index) === paletteIndex) el.scrollIntoView({ block: "nearest" });
  });
}

function runPalette(index) {
  const item = paletteItems[index];
  closePalette();
  if (item && item.run) item.run();
}

/* -------------------------------------------------------------------- reload */
async function reload(showToast = true) {
  const btn = document.getElementById("refreshBtn");
  btn.classList.add("spin");
  invalidate("snapshot", "devices:routes", "dns", "acl");
  S.snapshot = null;
  S.devices = null;
  S.routesKnown = false;
  S.acl.loaded = false;
  S.netcheck = null;
  hideBanner();
  try {
    await boot();
    await go(S.view, { filter: S.filter });
    if (showToast) toast("已刷新", "ok");
  } catch (err) {
    showBanner(err);
  } finally {
    btn.classList.remove("spin");
  }
}

/* ------------------------------------------------------------------- banner */
function showBanner(err) {
  const banner = document.getElementById("banner");
  banner.hidden = false;
  banner.className = "banner";
  banner.dataset.kind = "error";
  banner.innerHTML = `${icon("alert", 15)}
    <div>
      <div class="bt">${esc(err.message || "出错了")}</div>
      ${err.hint ? `<div class="bh">${esc(err.hint)}</div>` : ""}
    </div>
    <button class="btn ghost sm" id="bannerClose">关闭</button>`;
  banner.querySelector("#bannerClose").addEventListener("click", hideBanner);
}

/* A newer release is not an error, so it gets the same slot with a different
   tone: it can be dismissed for good (the tag is remembered), and it comes back
   when the version changes. */
function showUpdateBanner(info) {
  const banner = document.getElementById("banner");
  banner.hidden = false;
  banner.className = "banner update";
  banner.dataset.kind = "update";
  banner.innerHTML = `${icon("bolt", 15)}
    <div>
      <div class="bt">有新版本 ${esc(info.tag)}</div>
      <div class="bh">当前 v${esc(info.current)}${info.publishedAt
        ? " · " + esc(relTime(info.publishedAt)) + "发布" : ""}</div>
    </div>
    <span class="inline-form">
      <button class="btn sm primary" id="updateSee">看更新说明</button>
      <button class="btn sm ghost" id="updateSkip">忽略</button>
    </span>`;
  banner.querySelector("#updateSee").addEventListener("click", () => {
    hideBanner();
    go("about");
  });
  banner.querySelector("#updateSkip").addEventListener("click", () => {
    localStorage.setItem("tnp.skipUpdate", info.tag);
    hideBanner();
    paintNav();
  });
}

function hideBanner() {
  const banner = document.getElementById("banner");
  banner.hidden = true;
  banner.innerHTML = "";
  banner.className = "banner";
  delete banner.dataset.kind;
}

/* ------------------------------------------------------------- update check */
const skipped = () => localStorage.getItem("tnp.skipUpdate") || "";

async function syncUpdate({ force = false } = {}) {
  try {
    await loadUpdate(force);
  } catch (err) {
    return;  // an offline check is not the panel's problem
  }
  paintNav();
  const info = S.update;
  const banner = document.getElementById("banner");
  if (info && info.ok && info.newer && skipped() !== info.tag) {
    // Never replace a real error with an update hint.
    if (banner.hidden || banner.dataset.kind === "update") showUpdateBanner(info);
  } else if (banner.dataset.kind === "update") {
    hideBanner();
  }
}

/* --------------------------------------------------------------------- boot */
async function boot() {
  try {
    await loadHealth(true);
  } catch (err) {
    S.health = { version: "—" };
    showBanner(err);
  }
  try {
    await loadAccount(true);
  } catch (err) {
    S.account = { configured: false };
  }
  try {
    await loadSnapshot();
  } catch (err) {
    showBanner(err);
  }
  // A browser with no local override follows the panel's default theme.
  if (!localStorage.getItem("tnp.theme")) {
    try {
      const panel = await get("/api/app/settings");
      if (panel && panel.theme && !localStorage.getItem("tnp.theme")) {
        S.theme = panel.theme;
      }
    } catch (err) {
      /* settings are optional at boot */
    }
  }
  applyTheme();
  paintNav();
  // A pending approval is time-sensitive: the badge has to exist even if the
  // 审计 page was never opened. Failure is silent — the page itself will say why.
  syncGuard(true);
  // Fire and forget: the panel must render whether or not GitHub answers.
  syncUpdate();
}

/* --------------------------------------------------------------- guard badge */
async function syncGuard(quiet = false) {
  try {
    const view = await get("/api/guard");
    S.guardPending = (view.pending || []).length;
    paintNav();
  } catch (err) {
    if (!quiet) throw err;
  }
}

function bindGlobal() {
  document.getElementById("openPalette").addEventListener("click", openPalette);
  document.getElementById("refreshBtn").addEventListener("click", () => reload());
  document.getElementById("themeBtn").addEventListener("click", cycleTheme);
  document.getElementById("helpBtn").addEventListener("click", () => {
    toast("Ctrl/⌘+K 搜索 · / 聚焦搜索框 · Esc 关闭浮层", "ok");
  });

  document.getElementById("paletteInput").addEventListener("input", (ev) => paintPalette(ev.target.value));
  document.getElementById("paletteInput").addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowDown") { ev.preventDefault(); selectPalette(paletteIndex + 1); }
    if (ev.key === "ArrowUp") { ev.preventDefault(); selectPalette(paletteIndex - 1); }
    if (ev.key === "Enter") { ev.preventDefault(); runPalette(paletteIndex); }
    if (ev.key === "Escape") closePalette();
  });

  document.getElementById("scrim").addEventListener("click", () => {
    closePalette();
    if (!document.getElementById("modal").hidden) closeModal();
    else closeDrawer();
  });

  document.addEventListener("keydown", (ev) => {
    const meta = ev.ctrlKey || ev.metaKey;
    if (meta && ev.key.toLowerCase() === "k") {
      ev.preventDefault();
      document.getElementById("palette").hidden ? openPalette() : closePalette();
      return;
    }
    if (ev.key === "Escape") {
      if (!document.getElementById("palette").hidden) return; // its own handler
      if (!document.getElementById("modal").hidden) return;
      closeDrawer();
      return;
    }
    if (ev.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
      const search = document.getElementById("devSearch");
      if (search) { ev.preventDefault(); search.focus(); }
    }
  });

  window.addEventListener("hashchange", () => {
    const route = parseRoute();
    if (route.id !== S.view) go(route.id);
  });

  on("go", (detail) => go(detail.view, { filter: detail.filter || null }));
  // 关于 page can un-skip a version; the shell re-reads it and repaints.
  on("update", () => syncUpdate());
  // The queue can grow while nobody is on the 审计 page; a badge is cheaper
  // than a notification and does not interrupt whatever is on screen.
  setInterval(() => {
    if (document.hidden) return;
    if (S.view !== "guard") syncGuard(true);
  }, 15000);
}

bindGlobal();
boot().then(async () => {
  // Who is asking decides what the sidebar offers. A browser tab attached to the
  // desktop panel is a viewer: no 面板设置, and the server refuses its writes.
  try {
    S.caps = await (await fetch("/api/app/caps")).json();
  } catch {
    S.caps = { desktop: true, readonly: false };
  }
  const route = parseRoute();
  if (!S.caps.desktop && route.id === "settings") {
    document.getElementById("psub").innerHTML = "只读视图 · 修改请回到桌面窗口";
    return go("overview");
  }
  go(route.id, { deviceId: route.deviceId });
});
