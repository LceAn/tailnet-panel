/* Policy editor. The whole point is that a change can be *checked* before it is
   saved: the server validates the draft, and the preview endpoint names the
   exact rule lines that would let a given user or IP through. */

import { S, hasToken } from "../state.js";
import { loadAcl, loadUsers, loadDevices } from "../data.js";
import { post } from "../api.js";
import { esc, icon, toast, confirmDialog } from "../ui.js";

export const meta = {
  id: "policy",
  title: "访问策略",
  subtitle: () => {
    if (!hasToken()) return "需要 API 令牌";
    const etag = S.acl.etag ? S.acl.etag.replace(/"/g, "").slice(0, 10) : "—";
    return `HuJSON 策略文件 · ETag ${etag} · ${S.acl.dirty ? "有未保存的改动" : "已同步"}`;
  },
};

let state = null;

const WRAP_KEY = "tp.aclWrap";

function wrapPref() {
  const stored = localStorage.getItem(WRAP_KEY);
  return stored === null ? true : stored === "1";
}

export async function render(root) {
  if (!hasToken()) {
    root.innerHTML = needTokenCard();
    return;
  }
  if (state && state.ro) state.ro.disconnect();
  root.innerHTML = shell();
  try {
    await loadAcl();
  } catch (err) {
    root.innerHTML = `<div class="card"><div class="card-body">
      <div class="result-line bad">${icon("alert", 14)}<span class="grow">读取策略失败：${esc(err.message)}</span></div>
      ${err.hint ? `<div class="small muted" style="margin-top:8px">${esc(err.hint)}</div>` : ""}
    </div></div>`;
    return;
  }

  state = {
    root,
    ta: root.querySelector("#ta"),
    hl: root.querySelector("#hl"),
    gutter: root.querySelector("#gutter"),
    hits: new Set(),
    warnLine: 0,
    wrap: wrapPref(),
    ro: null,
  };
  state.ta.value = S.acl.raw;
  applyWrap();
  paintEditor();
  bindEditor();
  bindTabs();
  bindActions();
  renderSummary();
  updateBar();
  state.ta.focus();
  state.ta.setSelectionRange(0, 0);

  // A wrapped line takes more than one visual row, so the gutter has to be
  // rebuilt whenever the editor's width changes.
  const codearea = root.querySelector(".codearea");
  if (codearea && typeof ResizeObserver === "function") {
    let pending = 0;
    state.ro = new ResizeObserver(() => {
      if (pending) return;
      pending = requestAnimationFrame(() => { pending = 0; paintGutter(); });
    });
    state.ro.observe(codearea);
  }
}

function needTokenCard() {
  return `<div class="card"><div class="card-body" style="text-align:center;padding:34px 20px">
    <div style="color:var(--muted-2);margin-bottom:8px">${icon("lock", 26)}</div>
    <h2>访问策略需要 API 令牌</h2>
    <p class="small muted" style="margin:6px 0 14px">
      策略文件、校验和规则模拟都通过控制面完成，到「账户」页粘贴一次令牌即可。
    </p>
    <button class="btn primary" onclick="location.hash='#/account'">去配置令牌</button>
  </div></div>`;
}

function shell() {
  return `
  <div class="policy">
    <div class="card acl-card">
      <div class="acl-bar">
        <span class="state" id="aclState"></span>
        <span class="acl-etag" id="aclEtag"></span>
        <span class="spacer"></span>
        <button class="btn sm" id="aclWrap" aria-pressed="false" title="长行自动换行（不影响保存内容）">
          ${icon("wrap", 12)} 换行</button>
        <button class="btn sm" id="aclValidate">${icon("check", 12)} 校验</button>
        <button class="btn sm" id="aclReload">${icon("refresh", 12)} 重新载入</button>
        <button class="btn sm primary" id="aclSave">保存策略</button>
      </div>
      <div class="editor" id="editor">
        <div class="gutter" id="gutter"></div>
        <div class="codearea">
          <pre class="hl" id="hl" aria-hidden="true"></pre>
          <textarea id="ta" spellcheck="false" wrap="off" autocomplete="off"
            aria-label="访问策略原文"></textarea>
        </div>
      </div>
      <div class="card-foot">
        <span class="small muted-2">HuJSON · Tab 缩进 · Ctrl/⌘ + S 保存</span>
        <span style="flex:1"></span>
        <span class="small muted-2" id="aclMeta"></span>
      </div>
    </div>

    <div class="acl-side">
      <div class="card">
        <div class="card-head" style="padding-bottom:10px">
          <div class="grow">
            <h2>${icon("shield", 14)} 检查与模拟</h2>
            <p>全部基于编辑器里的草稿，不会写入 tailnet</p>
          </div>
        </div>
        <div class="card-body">
          <div class="seg" role="tablist">
            <button data-tab="sim" aria-selected="true">模拟</button>
            <button data-tab="check" aria-selected="false">校验</button>
          </div>

          <div class="tabpane" data-pane="sim">
            <div class="field" style="margin-top:12px">
              <label>谁要访问</label>
              <div class="inline-form">
                <select class="select" id="simType" style="width:104px">
                  <option value="user">用户</option>
                  <option value="ipport">IP:端口</option>
                </select>
                <input class="input mono" id="simTarget" list="simList"
                  placeholder="owner@example.com" autocomplete="off" spellcheck="false">
              </div>
              <div class="hint" id="simHint">按登录邮箱判断；换成 IP:端口 可测某台机器。</div>
              <datalist id="simList"></datalist>
            </div>
            <button class="btn primary wide" id="runSim" style="margin-top:10px">
              ${icon("play", 12)} 模拟这次访问
            </button>
            <div id="simOut" style="margin-top:10px"></div>
          </div>

          <div class="tabpane" data-pane="check" hidden>
            <div class="hint" style="margin:12px 0 8px">
              upstream 会解析整份策略；通过之后才允许保存。
            </div>
            <button class="btn wide" id="runCheck">${icon("check", 12)} 校验草稿</button>
            <div id="checkOut" style="margin-top:10px"></div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head" style="padding-bottom:6px">
          <div class="grow">
            <h2>${icon("code", 14)} 策略结构</h2>
            <p>边改边解析；点行号跳到对应规则</p>
          </div>
          <button class="btn sm ghost" id="structToggle" title="折叠">收起</button>
        </div>
        <div class="card-body" style="padding-top:8px">
          <div id="structOut" class="struct-scroll"></div>
        </div>
      </div>

      <div class="card">
        <div class="card-head" style="padding-bottom:6px">
          <div class="grow">
            <h2>${icon("bolt", 14)} 常用片段</h2>
            <p>插入到光标处，自己确认逗号与缩进</p>
          </div>
        </div>
        <div class="card-body" style="padding-top:8px">
          <div class="snip" id="snipBox"></div>
        </div>
      </div>

      <div class="card">
        <div class="card-body" style="display:flex;flex-direction:column;gap:8px">
          <div class="small muted-2">保存前会先跑一次校验；带 ETag 提交，别处改过会拒绝覆盖。</div>
          <button class="btn sm wide" id="openAdmin">在官方后台打开策略</button>
        </div>
      </div>
    </div>
  </div>`;
}

/* --------------------------------------------------------------- highlighting */
function escHtml(value) {
  return String(value).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/** Tokenise HuJSON just far enough to colour it, keeping newlines in place. */
export function highlightLines(text) {
  const lines = [""];
  let index = 0;

  const push = (cls, chunk) => {
    const parts = String(chunk).split("\n");
    parts.forEach((part, offset) => {
      if (offset > 0) lines.push("");
      if (!part) return;
      lines[lines.length - 1] += cls ? `<span class="${cls}">${escHtml(part)}</span>` : escHtml(part);
    });
  };

  const isKeyAhead = (at) => {
    let cursor = at;
    while (cursor < text.length && /\s/.test(text[cursor])) cursor += 1;
    return text[cursor] === ":";
  };

  while (index < text.length) {
    const ch = text[index];
    if (ch === "\n") { lines.push(""); index += 1; continue; }

    if (ch === "/" && text[index + 1] === "/") {
      const end = text.indexOf("\n", index);
      const stop = end === -1 ? text.length : end;
      push("t-com", text.slice(index, stop));
      index = stop;
      continue;
    }
    if (ch === "/" && text[index + 1] === "*") {
      const end = text.indexOf("*/", index + 2);
      const stop = end === -1 ? text.length : end + 2;
      push("t-com", text.slice(index, stop));
      index = stop;
      continue;
    }
    if (ch === '"') {
      let cursor = index + 1;
      let out = '"';
      while (cursor < text.length) {
        const cur = text[cursor];
        if (cur === "\\") { out += text.slice(cursor, cursor + 2); cursor += 2; continue; }
        out += cur;
        if (cur === '"') { cursor += 1; break; }
        cursor += 1;
      }
      push(isKeyAhead(cursor) ? "t-key" : "t-str", out);
      index = cursor;
      continue;
    }
    if (/[-0-9]/.test(ch) && /[0-9]/.test(text[index + (ch === "-" ? 1 : 0)] || "")) {
      let cursor = index + (ch === "-" ? 1 : 0);
      while (cursor < text.length && /[0-9.eE+-]/.test(text[cursor])) cursor += 1;
      push("t-num", text.slice(index, cursor));
      index = cursor;
      continue;
    }
    if (/[A-Za-z_]/.test(ch)) {
      let cursor = index;
      while (cursor < text.length && /[A-Za-z0-9_]/.test(text[cursor])) cursor += 1;
      const word = text.slice(index, cursor);
      push(["true", "false", "null"].includes(word) ? "t-num" : "", word);
      index = cursor;
      continue;
    }
    if ("{}[],:".includes(ch)) { push("t-pun", ch); index += 1; continue; }
    push("", ch);
    index += 1;
  }
  return lines;
}

function paintEditor() {
  if (!state) return;
  const text = state.ta.value;
  const painted = highlightLines(text);
  state.hl.innerHTML = painted.map((line, index) => {
    const lineNo = index + 1;
    const cls = state.hits.has(lineNo) ? "ln hit" : "ln";
    return `<span class="${cls}">${line || " "}</span>`;
  }).join("");
  paintGutter();
}

function lineHeightPx() {
  const value = parseFloat(getComputedStyle(state.ta).lineHeight);
  return Number.isFinite(value) && value > 0 ? value : 21;
}

/** Line numbers must stay glued to their line even when the line wraps, so the
    row height is read back from the rendered highlight instead of assumed. */
function paintGutter() {
  if (!state || !state.hl.isConnected) return;
  const lh = lineHeightPx();
  const rows = state.hl.children;
  const out = [];
  for (let index = 0; index < rows.length; index += 1) {
    const span = Math.max(1, Math.round(rows[index].offsetHeight / lh));
    const hit = state.hits.has(index + 1) ? " hit" : "";
    out.push(`<div class="gl${hit}" style="height:${span * lh}px">${index + 1}</div>`);
  }
  state.gutter.innerHTML = out.join("");
}

function applyWrap() {
  if (!state) return;
  const on = Boolean(state.wrap);
  state.root.querySelector("#editor").classList.toggle("wrap", on);
  state.ta.setAttribute("wrap", on ? "soft" : "off");
  const button = state.root.querySelector("#aclWrap");
  if (button) button.setAttribute("aria-pressed", String(on));
  localStorage.setItem(WRAP_KEY, on ? "1" : "0");
}

function toggleWrap() {
  state.wrap = !state.wrap;
  applyWrap();
  paintGutter();
  syncScroll();
}

function syncScroll() {
  state.hl.scrollTop = state.ta.scrollTop;
  state.hl.scrollLeft = state.ta.scrollLeft;
  state.gutter.scrollTop = state.ta.scrollTop;
}

function setHits(lines) {
  state.hits = new Set(lines.filter(Boolean));
  paintEditor();
}

function jumpToLine(lineNo) {
  const text = state.ta.value;
  const parts = text.split("\n");
  let offset = 0;
  for (let i = 0; i < lineNo - 1 && i < parts.length; i += 1) offset += parts[i].length + 1;
  const row = state.hl.children[lineNo - 1];
  const top = row ? row.offsetTop : (lineNo - 1) * lineHeightPx();
  state.ta.focus();
  state.ta.setSelectionRange(offset, offset + (parts[lineNo - 1] || "").length);
  state.ta.scrollTop = Math.max(0, top - state.ta.clientHeight / 3);
  setHits([lineNo]);
  syncScroll();
}

/* ------------------------------------------------------------------- editing */
function bindEditor() {
  const { ta } = state;
  ta.addEventListener("input", () => {
    S.acl.raw = ta.value;
    const before = S.acl.dirty;
    S.acl.dirty = true;
    paintEditor();
    if (!before) updateBar();
    // The summary re-parses the whole file; keep typing smooth on big policies.
    clearTimeout(state.summaryTimer);
    state.summaryTimer = setTimeout(renderSummary, 180);
  });
  ta.addEventListener("scroll", syncScroll, { passive: true });

  ta.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s") {
      ev.preventDefault();
      savePolicy();
      return;
    }
    if (ev.key === "Tab") {
      ev.preventDefault();
      const { selectionStart: start, selectionEnd: end, value } = ta;
      if (start !== end && value.slice(start, end).includes("\n")) {
        // indent / outdent every line in the selection
        const from = value.lastIndexOf("\n", start - 1) + 1;
        const block = value.slice(from, end);
        const shift = ev.shiftKey ? -1 : 1;
        const changed = block.split("\n").map((line) => {
          if (shift > 0) return "  " + line;
          return line.replace(/^ {1,2}/, "");
        }).join("\n");
        ta.setRangeText(changed, from, end, "select");
      } else {
        ta.setRangeText("  ", start, end, "end");
      }
      ta.dispatchEvent(new Event("input"));
      return;
    }
    if (ev.key === "Enter") {
      // Keep the cursor inside a freshly opened block or array.
      const before = ta.value.slice(0, ta.selectionStart);
      const lineStart = before.lastIndexOf("\n") + 1;
      const indentMatch = before.slice(lineStart).match(/^[\t ]*/);
      const indent = indentMatch ? indentMatch[0] : "";
      const prevChar = before.trimEnd().slice(-1);
      if (prevChar === "{" || prevChar === "[") {
        ev.preventDefault();
        const inner = indent + "  ";
        const closer = prevChar === "{" ? "}" : "]";
        const caret = ta.selectionStart;
        ta.setRangeText("\n" + inner + "\n" + indent + closer, caret, ta.selectionEnd, "end");
        // Land inside the new block, one indent in.
        const at = caret + 1 + inner.length;
        ta.setSelectionRange(at, at);
        ta.dispatchEvent(new Event("input"));
      }
    }
  });
}

function updateBar() {
  const stateEl = state.root.querySelector("#aclState");
  const etagEl = state.root.querySelector("#aclEtag");
  const metaEl = state.root.querySelector("#aclMeta");
  const saveBtn = state.root.querySelector("#aclSave");
  const dirty = S.acl.dirty;

  stateEl.innerHTML = dirty
    ? `<span class="pill warn"><span class="dt"></span>未保存</span>`
    : `<span class="pill ok"><span class="dt"></span>已同步</span>`;
  etagEl.textContent = S.acl.etag ? "ETag " + S.acl.etag.replace(/"/g, "").slice(0, 12) : "无 ETag";
  const lines = S.acl.raw.split("\n").length;
  metaEl.textContent = `${lines} 行 · ${S.acl.raw.length} 字符`;
  if (saveBtn) saveBtn.disabled = !dirty;
}

/* ------------------------------------------------------------------ actions */
function bindActions() {
  const structBtn = state.root.querySelector("#structToggle");
  if (structBtn) {
    structBtn.addEventListener("click", () => {
      const body = state.root.querySelector("#structOut").closest(".card-body");
      const collapsed = body.hidden;
      body.hidden = !collapsed;
      structBtn.textContent = collapsed ? "收起" : "展开";
    });
  }
  state.root.querySelector("#aclSave").addEventListener("click", savePolicy);
  state.root.querySelector("#aclReload").addEventListener("click", reloadPolicy);
  state.root.querySelector("#aclValidate").addEventListener("click", validateDraft);
  state.root.querySelector("#aclWrap").addEventListener("click", toggleWrap);
  state.root.querySelector("#runCheck").addEventListener("click", validateDraft);

  const adminBtn = state.root.querySelector("#openAdmin");
  if (adminBtn) adminBtn.addEventListener("click", () => {
    window.open("https://login.tailscale.com/admin/acls", "_blank", "noopener");
  });
}

async function savePolicy() {
  if (!S.acl.dirty) return;
  const btn = state.root.querySelector("#aclSave");
  btn.disabled = true;
  btn.textContent = "保存中…";
  try {
    const res = await post("/api/cp/acl", { acl: state.ta.value, etag: S.acl.etag });
    S.acl.etag = res.etag || S.acl.etag;
    S.acl.dirty = false;
    S.acl.valid = { ok: true };
    toast("策略已保存", "ok");
    updateBar();
  } catch (err) {
    const conflict = err.status === 409 || err.status === 412 || err.code === "etag_mismatch";
    showCheckResult(err.message, false, err.hint, conflict);
    switchTab("check");
    if (conflict) toast("策略在别处被改过，先重新载入", "bad");
    else toast("保存失败：" + err.message.slice(0, 90), "bad");
  } finally {
    btn.textContent = "保存策略";
    btn.disabled = !S.acl.dirty;
  }
}

async function reloadPolicy() {
  if (S.acl.dirty) {
    const ok = await confirmDialog({
      title: "放弃未保存的改动？",
      body: "重新载入会用控制面上的版本覆盖编辑器内容。",
      confirmText: "重新载入",
      danger: true,
    });
    if (!ok) return;
  }
  try {
    S.acl.loaded = false;
    await loadAcl(true);
    state.ta.value = S.acl.raw;
    S.acl.dirty = false;
    setHits([]);
    paintEditor();
    updateBar();
    renderSummary();
    toast("已载入最新策略", "ok");
  } catch (err) {
    toast("载入失败：" + err.message, "bad");
  }
}

async function validateDraft() {
  switchTab("check");
  const out = state.root.querySelector("#checkOut");
  out.innerHTML = `<div class="result-line"><span class="grow">校验中…</span></div>`;
  try {
    await post("/api/cp/acl/validate", { acl: state.ta.value });
    S.acl.valid = { ok: true, at: Date.now() };
    out.innerHTML = `<div class="result-line good">${icon("check", 14)}
      <span class="grow">策略通过校验，可以保存。注意这不检查它是否符合你的本意。</span></div>`;
    setHits([]);
  } catch (err) {
    S.acl.valid = { ok: false, message: err.message };
    showCheckResult(err.message, false, err.hint);
    const match = String(err.message).match(/line\s+(\d+)/i);
    if (match) jumpToLine(Number(match[1]));
  }
}

function showCheckResult(message, ok, hint, conflict) {
  const out = state.root.querySelector("#checkOut");
  if (!out) return;
  out.innerHTML = `<div class="result-line bad">${icon("alert", 14)}
      <span class="grow">${esc(message)}${hint ? `<br><span class="small">${esc(hint)}</span>` : ""}</span></div>`
    + (conflict ? `<button class="btn sm wide" id="fixReload">重新载入最新策略</button>` : "");
  const fix = out.querySelector("#fixReload");
  if (fix) fix.addEventListener("click", reloadPolicy);
}

/* ---------------------------------------------------------------------- tabs */
function bindTabs() {
  state.root.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  state.root.querySelector("#simType").addEventListener("change", (ev) => {
    const ipport = ev.target.value === "ipport";
    const input = state.root.querySelector("#simTarget");
    input.placeholder = ipport ? "100.101.1.13:22" : "owner@example.com";
    state.root.querySelector("#simHint").textContent = ipport
      ? "填 IP:端口 可以测「这台机器能不能被访问」。"
      : "按登录邮箱判断；换成 IP:端口 可测某台机器。";
    fillSimList();
  });
  state.root.querySelector("#runSim").addEventListener("click", runPreview);
  state.root.querySelector("#simTarget").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") runPreview();
  });
  loadUsers().then(fillSimList).catch(() => {});
  hasToken() && loadDevices().then(fillSimList).catch(() => {});
}

function switchTab(id) {
  state.root.querySelectorAll("[data-tab]").forEach((btn) =>
    btn.setAttribute("aria-selected", btn.dataset.tab === id ? "true" : "false"));
  state.root.querySelectorAll("[data-pane]").forEach((pane) => {
    pane.hidden = pane.dataset.pane !== id;
  });
  if (id === "sim") fillSimList();
}

function fillSimList() {
  const list = state.root.querySelector("#simList");
  if (!list) return;
  const kind = state.root.querySelector("#simType").value;
  const options = [];
  if (kind === "user") {
    for (const user of (S.users && S.users.users) || []) {
      options.push(user.loginName);
    }
  } else {
    for (const device of (S.devices && S.devices.devices) || []) {
      if (device.ipv4) options.push(device.ipv4 + ":22");
    }
  }
  list.innerHTML = options.filter(Boolean).map((value) => `<option value="${esc(value)}">`).join("");
}

async function runPreview() {
  const type = state.root.querySelector("#simType").value;
  const target = state.root.querySelector("#simTarget").value.trim();
  const out = state.root.querySelector("#simOut");
  if (!target) {
    toast(type === "ipport" ? "先填一个 IP:端口" : "先填一个登录邮箱", "bad");
    return;
  }
  out.innerHTML = `<div class="result-line"><span class="grow">模拟中…</span></div>`;
  try {
    const res = await post("/api/cp/acl/preview", { acl: state.ta.value, type, previewFor: target });
    S.acl.preview = res;
    const matches = res.matches || [];
    if (!matches.length) {
      setHits([]);
      out.innerHTML = `<div class="result-line bad">${icon("x", 14)}
        <span class="grow">默认拒绝：没有规则命中 <code>${esc(target)}</code>。
        Tailscale 是白名单模型，未匹配即拒绝。</span></div>`;
      return;
    }
    setHits(matches.map((m) => m.lineNumber));
    out.innerHTML = matches.map((m) => `
      <div class="result-line good">
        ${icon("check", 14)}
        <span class="grow">第 <span class="ln">${m.lineNumber}</span> 行命中，
          ${(m.ports || []).map((p) => `<code>${esc(p)}</code>`).join(" ")}</span>
        <button class="linkbtn" data-jump="${m.lineNumber}">定位</button>
      </div>`).join("")
      + `<div class="small muted" style="margin-top:6px">
          命中只代表有规则放行；同时被 <code>deny</code> 规则拦截的情况请以实际连通性为准。</div>`;
    out.querySelectorAll("[data-jump]").forEach((btn) =>
      btn.addEventListener("click", () => jumpToLine(Number(btn.dataset.jump))));
  } catch (err) {
    out.innerHTML = `<div class="result-line bad">${icon("alert", 14)}
      <span class="grow">${esc(err.message)}${err.hint ? `<br><span class="small">${esc(err.hint)}</span>` : ""}</span></div>`;
    const match = String(err.message).match(/line\s+(\d+)/i);
    if (match) jumpToLine(Number(match[1]));
  }
}

/* ------------------------------------------------------------------ summary */
export function stripComments(text) {
  let out = "";
  let index = 0;
  let inString = false;
  while (index < text.length) {
    const ch = text[index];
    if (inString) {
      out += ch;
      if (ch === "\\") { out += text[index + 1] || ""; index += 2; continue; }
      if (ch === '"') inString = false;
      index += 1;
      continue;
    }
    if (ch === '"') { inString = true; out += ch; index += 1; continue; }
    if (ch === "/" && text[index + 1] === "/") {
      const end = text.indexOf("\n", index);
      index = end === -1 ? text.length : end;
      continue;
    }
    if (ch === "/" && text[index + 1] === "*") {
      const end = text.indexOf("*/", index + 2);
      index = end === -1 ? text.length : end + 2;
      continue;
    }
    out += ch;
    index += 1;
  }
  return out;
}

function ruleLines(text) {
  return text.split("\n")
    .map((line, index) => (/"action"\s*:/.test(line) ? index + 1 : 0))
    .filter(Boolean);
}

function renderSummary() {
  if (!state) return;
  const out = state.root.querySelector("#structOut");
  if (!out) return;
  let parsed;
  try {
    parsed = JSON.parse(stripComments(state.ta.value));
  } catch (err) {
    out.innerHTML = `<div class="result-line bad">${icon("alert", 14)}
      <span class="grow">解析失败：${esc(err.message)}（注释可以保留，但 JSON 部分必须合法）</span></div>`;
    return;
  }

  const lines = ruleLines(state.ta.value);
  const chunks = [];

  const acls = Array.isArray(parsed.acls) ? parsed.acls : [];
  if (acls.length) {
    chunks.push(`<div class="sum-group">
      <div class="sum-title">${icon("shield", 12)} 规则 <span class="n">${acls.length}</span></div>
      ${acls.map((rule, index) => {
        const line = lines[index] || 0;
        const src = [].concat(rule.src || rule.users || []).join(", ");
        const dst = [].concat(rule.dst || []).join(", ");
        return `<div class="sum-rule">
          <span class="act">${esc(rule.action || "accept")}</span>
          <span><span class="src">${esc(src)}</span><span class="arrow">→</span>
            <span class="dst">${esc(dst)}</span></span>
          ${line ? `<button class="linkbtn jump" data-jump="${line}">第 ${line} 行</button>` : "<span></span>"}
        </div>`;
      }).join("")}
    </div>`);
  }

  const groups = parsed.groups || {};
  const groupNames = Object.keys(groups);
  if (groupNames.length) {
    chunks.push(`<div class="sum-group">
      <div class="sum-title">${icon("users", 12)} 用户组 <span class="n">${groupNames.length}</span></div>
      ${groupNames.map((name) => `<div class="sum-rule">
        <span class="act">${esc(name)}</span>
        <span class="dst">${esc([].concat(groups[name]).join(" · "))}</span><span></span>
      </div>`).join("")}
    </div>`);
  }

  const tagOwners = parsed.tagOwners || {};
  const tags = Object.keys(tagOwners);
  if (tags.length) {
    chunks.push(`<div class="sum-group">
      <div class="sum-title">${icon("key", 12)} 标签所有者 <span class="n">${tags.length}</span></div>
      ${tags.map((tag) => `<div class="sum-rule">
        <span class="act">${esc(tag)}</span>
        <span class="dst">${esc([].concat(tagOwners[tag]).join(" · "))}</span><span></span>
      </div>`).join("")}
    </div>`);
  }

  const hosts = parsed.hosts || {};
  const hostNames = Object.keys(hosts);
  if (hostNames.length) {
    chunks.push(`<div class="sum-group">
      <div class="sum-title">${icon("globe", 12)} 主机别名 <span class="n">${hostNames.length}</span></div>
      ${hostNames.map((name) => `<div class="sum-rule">
        <span class="act">${esc(name)}</span>
        <span class="dst">${esc(String(hosts[name]))}</span><span></span>
      </div>`).join("")}
    </div>`);
  }

  const ssh = Array.isArray(parsed.ssh) ? parsed.ssh : [];
  if (ssh.length) {
    chunks.push(`<div class="sum-group">
      <div class="sum-title">${icon("code", 12)} SSH 规则 <span class="n">${ssh.length}</span>
        <span class="small muted-2">（仅当 ACL 里存在 ssh 段时生效）</span></div>
    </div>`);
  }

  out.innerHTML = chunks.length ? chunks.join("")
    : `<div class="small muted">策略里还没有 acls / groups / hosts，先加一条规则试试。</div>`;

  out.querySelectorAll("[data-jump]").forEach((btn) =>
    btn.addEventListener("click", () => jumpToLine(Number(btn.dataset.jump))));

  renderSnippets();
}

const SNIPPETS = [
  { title: "允许所有成员互通", desc: "autogroup:member → *:*", text: '\t{"action": "accept", "src": ["autogroup:member"], "dst": ["*:*"]},\n' },
  { title: "只允许管理员访问 SSH", desc: "group:admin → *:22", text: '\t{"action": "accept", "src": ["group:admin"], "dst": ["*:22"]},\n' },
  { title: "CI 访问实验机 22/443", desc: "tag:ci → tag:lab:22,443", text: '\t{"action": "accept", "src": ["tag:ci"], "dst": ["tag:lab:22", "tag:lab:443"]},\n' },
  { title: "拒绝某组访问全部", desc: "group:guest / deny", text: '\t{"action": "deny", "src": ["group:guest"], "dst": ["*:*"]},\n' },
  { title: "子网路由放行", desc: "autogroup:member → 192.168.1.0/24:*", text: '\t{"action": "accept", "src": ["autogroup:member"], "dst": ["192.168.1.0/24:*"]},\n' },
  { title: "标签所有者块", desc: "tagOwners 模板", text: '\t"tagOwners": {\n\t\t"tag:lab": ["autogroup:admin"],\n\t\t"tag:prod": ["group:admin"]\n\t},\n' },
];

function renderSnippets() {
  const box = state && state.root.querySelector("#snipBox");
  if (!box) return;
  box.innerHTML = SNIPPETS.map((snip, index) => `
    <button data-snip="${index}">
      <div class="t">${esc(snip.title)}</div>
      <div class="d">${esc(snip.desc)}</div>
    </button>`).join("");
  box.querySelectorAll("[data-snip]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const snip = SNIPPETS[Number(btn.dataset.snip)];
      state.ta.focus();
      state.ta.setRangeText(snip.text, state.ta.selectionStart, state.ta.selectionEnd, "end");
      S.acl.raw = state.ta.value;
      S.acl.dirty = true;
      paintEditor();
      updateBar();
      renderSummary();
      toast("已插入片段，检查逗号与缩进", "ok");
    });
  });
}
