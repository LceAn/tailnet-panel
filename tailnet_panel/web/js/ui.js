/* Small helpers shared by every view: icons, escaping, formatting, overlays. */

const PATHS = {
  grid: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  monitor: "M3 5.5h18v10.5H3zM9 20h6M12 16.5V20",
  server: "M4 4.5h16v6H4zM4 13.5h16v6H4zM7.5 7.5h.01M7.5 16.5h.01",
  globe: "M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18zM3.5 9h17M3.5 15h17M12 3c2.6 2.4 4 5.6 4 9s-1.4 6.6-4 9c-2.6-2.4-4-5.6-4-9s1.4-6.6 4-9z",
  shield: "M12 3l7 2.8v5.6c0 4.4-3 7.7-7 9.6-4-1.9-7-5.2-7-9.6V5.8z",
  users: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20c0-3 2.9-5 6.5-5s6.5 2 6.5 5M17 8.2a3 3 0 0 1 0 5.6M18.5 20c0-2-.8-3.4-2.2-4.3",
  laptop: "M5 5h14v10H5zM2 19h20l-1.6-4H3.6z",
  moon: "M20.5 14.2A8.5 8.5 0 1 1 9.8 3.5a6.8 6.8 0 0 0 10.7 10.7z",
  sun: "M12 8a4 4 0 1 1 0 8 4 4 0 0 1 0-8zM12 2v2M12 20v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M2 12h2M20 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4",
  refresh: "M20 12a8 8 0 1 1-2.4-5.7M20 3.5V9h-5.5",
  search: "M11 4.5a6.5 6.5 0 1 1 0 13 6.5 6.5 0 0 1 0-13zM16 16l4 4",
  copy: "M9 9.5h10V21H9zM5 15.5V3.5h10",
  ext: "M14 4h6v6M20 4l-8.5 8.5M11 5H5v14h14v-6",
  x: "M6.5 6.5l11 11M17.5 6.5l-11 11",
  plus: "M12 5.5v13M5.5 12h13",
  trash: "M4 7.5h16M9.5 7.5V4.5h5v3M6.5 7.5l1 12.5h9l1-12.5M10 11v6M14 11v6",
  key: "M15.5 8.5a3.5 3.5 0 1 1-3.2 4.9L4 21.5v-3.2l1.6-1.6 1.6 1.6 1.6-1.6V15l2-2",
  route: "M6.5 20V8.5A4 4 0 0 1 10.5 4.5H20M16.5 1.5l3.5 3-3.5 3M6.5 13H12",
  check: "M4.5 12.5l5 5 10-11",
  alert: "M12 3.5l9 15.5H3zM12 9.5v4.5M12 17h.01",
  info: "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM12 11v6M12 7.5h.01",
  clock: "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM12 7.5V12l3.5 2",
  play: "M8 4.5l12 7.5-12 7.5z",
  code: "M9 5L3 12l6 7M15 5l6 7-6 7",
  bolt: "M13 2.5L4.5 14.5h5.5l-1 7L19 9.5h-5.5z",
  wifi: "M4 9a12 12 0 0 1 16 0M7 12.5a8 8 0 0 1 10 0M10 16a4 4 0 0 1 4 0M12 19.5h.01",
  chevron: "M9.5 6l6 6-6 6",
  chevronDown: "M6 9.5l6 6 6-6",
  dot: "M12 12h.01",
  lock: "M6.5 10.5h11V20h-11zM8.5 10.5V7.5a3.5 3.5 0 0 1 7 0v3",
  link: "M10 13.5a3.5 3.5 0 0 0 5 0l3-3a3.5 3.5 0 0 0-5-5l-1.2 1.2M14 10.5a3.5 3.5 0 0 0-5 0l-3 3a3.5 3.5 0 0 0 5 5l1.2-1.2",
  gear: "M12 15.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1 1.55V21a2 2 0 1 1-4 0v-.09a1.7 1.7 0 0 0-1.11-1.56 1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.7 1.7 0 0 0 4.6 15a1.7 1.7 0 0 0-1.55-1H3a2 2 0 1 1 0-4h.09A1.7 1.7 0 0 0 4.65 8.9a1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.7 1.7 0 0 0 9 4.54a1.7 1.7 0 0 0 1-1.55V3a2 2 0 1 1 4 0v.09a1.7 1.7 0 0 0 1 1.55 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87V9a1.7 1.7 0 0 0 1.55 1H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.51 1",
  wrap: "M4 5.5h16M4 11h12M4 16.5h7M16 16.5h1.5a2.5 2.5 0 0 0 0-5H15M16.5 14l-2 2.5 2 2.5",
  download: "M12 3.5v11M7.5 10l4.5 4.5L16.5 10M4.5 19.5h15",
  spark: "M12 3.5l2.2 5.1 5.5.5-4.2 3.6 1.3 5.4L12 15.2l-4.8 2.9 1.3-5.4L4.3 9.1l5.5-.5z",
  eye: "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 14.8a2.8 2.8 0 1 0 0-5.6 2.8 2.8 0 0 0 0 5.6z",
};

const FILLED = new Set(["play", "bolt"]);

export function icon(name, size = 16) {
  const d = PATHS[name] || PATHS.dot;
  const filled = FILLED.has(name);
  return `<svg class="ic" width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true"
    fill="${filled ? "currentColor" : "none"}" stroke="${filled ? "none" : "currentColor"}"
    stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${d}"/></svg>`;
}

export function esc(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

/* Paths are long and the home directory says who you are; both are noise in a
   list. "C:\Users\me\AppData\…" becomes "~\AppData\…". */
export function prettyPath(value) {
  if (!value) return "—";
  return String(value)
    .replace(/^[A-Za-z]:\\Users\\[^\\]+/, "~")
    .replace(/^\/Users\/[^/]+/, "~")
    .replace(/^\/home\/[^/]+/, "~");
}

/* ------------------------------------------------------------------ numbers */
export function bytes(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + " B";
  const units = ["KB", "MB", "GB", "TB", "PB"];
  let value = n / 1024;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
  return (value >= 100 ? value.toFixed(0) : value.toFixed(1)) + " " + units[index];
}

export function num(n) {
  return (Number(n) || 0).toLocaleString("en-US");
}

export function relTime(iso) {
  if (!iso || String(iso).startsWith("0001")) return "";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const diff = Math.floor((Date.now() - then) / 1000);
  if (diff < 0) return "刚刚";
  if (diff < 60) return diff + " 秒前";
  if (diff < 3600) return Math.floor(diff / 60) + " 分钟前";
  if (diff < 86400) return Math.floor(diff / 3600) + " 小时前";
  if (diff < 86400 * 30) return Math.floor(diff / 86400) + " 天前";
  if (diff < 86400 * 365) return Math.floor(diff / 86400 / 30) + " 个月前";
  return Math.floor(diff / 86400 / 365) + " 年前";
}

export function daysUntil(iso) {
  if (!iso || String(iso).startsWith("0001")) return null;
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return null;
  return Math.ceil((then - Date.now()) / 86400000);
}

/** Key-expiry badge: red inside a week, amber inside a month, quiet after. */
export function expiryPill(iso, disabled) {
  if (disabled) return `<span class="pill outl">永不过期</span>`;
  const days = daysUntil(iso);
  if (days == null) return `<span class="pill outl">无到期</span>`;
  if (days < 0) return `<span class="pill bad">已过期 ${Math.abs(days)} 天</span>`;
  if (days === 0) return `<span class="pill bad">今天到期</span>`;
  if (days <= 7) return `<span class="pill bad">${days} 天后到期</span>`;
  if (days <= 30) return `<span class="pill warn">${days} 天后到期</span>`;
  return `<span class="pill outl">${days} 天后到期</span>`;
}

export function osLabel(os) {
  const map = {
    windows: "WIN", macos: "MAC", linux: "LNX", android: "AND",
    ios: "IOS", freebsd: "BSD", openbsd: "BSD", synology: "NAS",
  };
  return map[String(os || "").toLowerCase()] || String(os || "?").slice(0, 3).toUpperCase();
}

export function osName(os) {
  const map = {
    windows: "Windows", macos: "macOS", linux: "Linux", android: "Android",
    ios: "iOS", freebsd: "FreeBSD", openbsd: "OpenBSD", synology: "Synology",
  };
  return map[String(os || "").toLowerCase()] || (os || "未知");
}

/* ---------------------------------------------------------------- clipboard */
export async function copy(text, label = "已复制") {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    toast(label, "ok");
    return true;
  } catch (err) {
    toast("复制失败：" + err.message, "bad");
    return false;
  }
}

/* ------------------------------------------------------------------- toasts */
export function toast(message, kind = "") {
  const host = document.getElementById("toast");
  if (!host) return;
  const el = document.createElement("div");
  el.className = "toast" + (kind ? " " + kind : "");
  const ic = kind === "bad" ? "alert" : kind === "ok" ? "check" : "info";
  el.innerHTML = icon(ic, 14) + `<span>${esc(message)}</span>`;
  host.appendChild(el);
  setTimeout(() => {
    el.style.transition = "opacity .2s ease, transform .2s ease";
    el.style.opacity = "0";
    el.style.transform = "translateY(6px)";
    setTimeout(() => el.remove(), 220);
  }, kind === "bad" ? 4200 : 2400);
}

/* ---------------------------------------------------------------- overlays */
const scrim = () => document.getElementById("scrim");

let drawerOnClose = null;

export function openDrawer(html, onClose) {
  const drawer = document.getElementById("drawer");
  drawer.innerHTML = html;
  drawer.hidden = false;
  scrim().hidden = false;
  document.body.style.overflow = "hidden";
  drawerOnClose = onClose || null;
}

export function closeDrawer() {
  const drawer = document.getElementById("drawer");
  if (drawer.hidden) return;
  drawer.hidden = true;
  drawer.innerHTML = "";
  if (document.getElementById("modal").hidden) {
    scrim().hidden = true;
    document.body.style.overflow = "";
  }
  if (drawerOnClose) { const fn = drawerOnClose; drawerOnClose = null; fn(); }
}

export function closeModal() {
  const modal = document.getElementById("modal");
  modal.hidden = true;
  modal.innerHTML = "";
  if (document.getElementById("drawer").hidden) {
    scrim().hidden = true;
    document.body.style.overflow = "";
  }
}

/** Generic modal. `actions` is a list of {label, value, kind}. */
export function modal({ title, body, actions = [], onMount }) {
  return new Promise((resolve) => {
    const host = document.getElementById("modal");
    host.innerHTML = `
      <div class="modal-head"><h3>${esc(title)}</h3></div>
      <div class="modal-body">${body}</div>
      <div class="modal-foot">
        ${actions.map((a) => `<button class="btn ${a.kind || ""}" data-v="${esc(a.value)}">${esc(a.label)}</button>`).join("")}
      </div>`;
    host.hidden = false;
    scrim().hidden = false;
    document.body.style.overflow = "hidden";

    const done = (value) => {
      closeModal();
      resolve(value);
    };
    host.querySelectorAll("[data-v]").forEach((btn) => {
      btn.addEventListener("click", () => done(btn.dataset.v));
    });
    host.querySelectorAll("[data-close]").forEach((btn) => {
      btn.addEventListener("click", () => done(null));
    });
    if (onMount) onMount(host, done);
    const input = host.querySelector("input, textarea, select");
    if (input) { input.focus(); if (input.select) input.select(); }
    host.onkeydown = (ev) => {
      if (ev.key === "Escape") done(null);
      if (ev.key === "Enter" && (ev.metaKey || ev.ctrlKey)) {
        const primary = host.querySelector(".btn.primary");
        if (primary) primary.click();
      }
    };
  });
}

/** Form modal: resolves the object returned by `collect(host)`, or null. */
export function formModal({ title, body, submitText = "确定", collect, onMount }) {
  return new Promise((resolve) => {
    const host = document.getElementById("modal");
    host.innerHTML = `
      <div class="modal-head"><h3>${esc(title)}</h3></div>
      <div class="modal-body">${body}</div>
      <div class="modal-foot">
        <button class="btn ghost" data-act="cancel">取消</button>
        <button class="btn primary" data-act="ok">${esc(submitText)}</button>
      </div>`;
    host.hidden = false;
    scrim().hidden = false;
    document.body.style.overflow = "hidden";

    const finish = (ok) => {
      // Collect while the fields still exist — closeModal wipes them.
      const data = ok && collect ? collect(host) : null;
      closeModal();
      resolve(ok ? data : null);
    };
    host.querySelector('[data-act="cancel"]').addEventListener("click", () => finish(false));
    host.querySelector('[data-act="ok"]').addEventListener("click", () => finish(true));
    host.onkeydown = (ev) => {
      if (ev.key === "Escape") { ev.stopPropagation(); finish(false); }
      if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) finish(true);
    };
    const input = host.querySelector("input, select, textarea");
    if (input) input.focus();
    if (onMount) onMount(host);
  });
}

export function confirmDialog({ title, body, confirmText = "确认", danger = false }) {
  return modal({
    title,
    body: `<div style="font-size:12.5px;line-height:1.7;color:var(--text-2)">${body}</div>`,
    actions: [
      { label: "取消", value: "", kind: "ghost" },
      { label: confirmText, value: "yes", kind: danger ? "danger solid" : "primary" },
    ],
  }).then((v) => v === "yes");
}

export function promptDialog({ title, label, value = "", hint = "", placeholder = "", mono = true }) {
  return new Promise((resolve) => {
    const host = document.getElementById("modal");
    host.innerHTML = `
      <div class="modal-head"><h3>${esc(title)}</h3></div>
      <div class="modal-body">
        <div class="field">
          <label>${esc(label)}</label>
          <input class="input${mono ? " mono" : ""}" id="dlgInput" value="${esc(value)}"
                 placeholder="${esc(placeholder)}" autocomplete="off" spellcheck="false">
          ${hint ? `<div class="hint">${hint}</div>` : ""}
        </div>
      </div>
      <div class="modal-foot">
        <button class="btn ghost" data-act="cancel">取消</button>
        <button class="btn primary" data-act="ok">确定</button>
      </div>`;
    host.hidden = false;
    scrim().hidden = false;
    document.body.style.overflow = "hidden";

    const input = host.querySelector("#dlgInput");
    // Read the field *before* closing, otherwise the DOM (and the value) is gone.
    const finish = (ok) => { const out = ok ? input.value : null; closeModal(); resolve(out); };
    host.querySelector('[data-act="cancel"]').addEventListener("click", () => finish(false));
    host.querySelector('[data-act="ok"]').addEventListener("click", () => finish(true));
    host.onkeydown = (ev) => {
      if (ev.key === "Escape") { ev.stopPropagation(); finish(false); }
      if (ev.key === "Enter") { ev.preventDefault(); finish(true); }
    };
    input.focus();
    input.select();
  });
}

/* ------------------------------------------------------------------ misc dom */
export function on(root, event, selector, handler) {
  root.addEventListener(event, (ev) => {
    const target = ev.target.closest(selector);
    if (target && root.contains(target)) handler(target, ev);
  });
}

export function switchHtml(id, checked, disabled = false, title = "") {
  return `<button class="sw" role="switch" id="${esc(id)}" aria-checked="${checked ? "true" : "false"}"
    ${disabled ? "disabled" : ""} title="${esc(title)}"></button>`;
}

export function skeletonRows(cols, rows = 4) {
  return Array.from({ length: rows }, () =>
    `<tr>${Array.from({ length: cols }, () => `<td><div class="sk"></div></td>`).join("")}</tr>`).join("");
}
