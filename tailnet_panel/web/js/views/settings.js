/* Settings: how this panel itself runs.
 *
 * Everything here lives in panel.json next to the API token, not in the tailnet
 * control plane. Bind address and port need a restart; read-only and the theme
 * take effect as soon as the card is saved.
 */

import { S, emit } from "../state.js";
import { get, post } from "../api.js";
import { esc, icon, toast, copy, switchHtml, confirmDialog, prettyPath } from "../ui.js";
import { setTheme } from "../app.js";

export const meta = {
  id: "settings",
  title: "设置",
  subtitle: () => {
    const panel = S.panel;
    if (!panel) return "面板自身的运行配置";
    const where = panel.allowLan ? "局域网可访问（需口令）" : "仅本机";
    return `${where} · ${panel.running.host}:${panel.running.port} · v${panel.version}`;
  },
};

/* restartRequired carries field names; the page should not say "port". */
const FIELD_LABELS = { host: "监听地址", port: "端口", readonly: "只读模式", theme: "默认主题" };
const labels = (fields) => fields.map((name) => FIELD_LABELS[name] || name).join("、");

const HOSTS = [
  ["127.0.0.1", "仅本机", "只有这台机器能打开，不需要口令"],
  ["0.0.0.0", "局域网", "同网段的设备也能访问，进入前必须输入口令"],
];

export async function render(root) {
  root.innerHTML = `<div class="stack">
    <div class="toolbar">
      <span class="small muted-2" id="setState">读取配置…</span>
      <span class="spacer"></span>
      <button class="btn sm" id="setReload">${icon("refresh", 12)} 重新读取</button>
      <button class="btn sm primary" id="setSave" disabled>${icon("check", 12)} 保存</button>
    </div>
    <div id="restartStatus"></div>
    <div id="setBody"><div class="card"><div class="card-body"><div class="sk" style="height:120px"></div></div></div></div>
  </div>`;

  root.querySelector("#setReload").addEventListener("click", () => load(root, true));
  await load(root);
}

async function load(root, announce = false) {
  const state = root.querySelector("#setState");
  try {
    S.panel = await get("/api/app/settings");
  } catch (err) {
    root.querySelector("#setBody").innerHTML = `<div class="card"><div class="card-body">
      <div class="result-line bad">${icon("alert", 14)}
        <span class="grow">读取设置失败：${esc(err.hint || err.message)}</span></div>
    </div></div>`;
    if (state) state.textContent = "读取失败";
    return;
  }
  paint(root);
  if (announce) toast("已重新读取", "ok");
}

function paint(root) {
  const panel = S.panel;
  const body = root.querySelector("#setBody");
  const lan = panel.host === "0.0.0.0";
  const pending = panel.restartRequired || [];
  const running = panel.running || { host: "?", port: 0 };

  body.innerHTML = `
    <div class="grid-settings">
      <div class="card">
        <div class="card-head">
          <div class="grow"><h2>${icon("globe", 14)} 监听</h2>
            <p>面板在这台机器的哪个地址上提供服务</p></div>
          <span class="inline-form">
            <span class="pill ${pending.length ? "warn" : "outline"}">
              ${pending.length ? "待重启生效" : "已生效"}</span>
            <button class="btn sm ghost" id="restartBtn2" title="重新绑定监听地址"
              ${panel.restartSupported ? "" : "disabled"}>${icon("refresh", 12)} 重启</button>
          </span>
        </div>
        <div class="card-body">
          <div class="field">
            <label for="setHost">监听范围</label>
            <select class="select" id="setHost">
              ${HOSTS.map(([value, label, desc]) =>
                `<option value="${value}" ${value === panel.host ? "selected" : ""}>
                  ${label} — ${value}</option>`).join("")}
            </select>
            <div class="hint" id="setHostHint">${esc(hostHint(panel.host))}</div>
          </div>
          <div class="field" style="margin-top:12px">
            <label for="setPort">端口</label>
            <div class="inline-form">
              <input class="input mono" id="setPort" type="number" min="0" max="65535"
                value="${Number(panel.port || 0)}" style="width:120px">
              <span class="small muted-2">0 = 每次启动自动挑一个空闲端口</span>
            </div>
          </div>
          <div id="lanWarn" ${lan ? "" : "hidden"}>
            <div class="notice warn">
              ${icon("alert", 13)}
              <div>对外监听时，本机之外的访问都要先输入口令。口令在下面「访问控制」里查看或重置。
              端口一旦对局域网开放，请只在可信网络里使用。</div>
            </div>
          </div>
          <div class="small muted-2" style="margin-top:12px">
            当前实际监听 <span class="mono">${esc(running.host)}:${running.port}</span>
          </div>
          ${pending.length ? `<div class="notice warn">
            ${icon("alert", 13)}
            <div class="grow">
              <div>保存的 <b>${esc(labels(pending))}</b> 还没生效，重启面板后才会监听新地址。</div>
              <div class="inline-form" style="margin-top:8px">
                <button class="btn sm primary" id="restartBtn"
                  ${panel.restartSupported ? "" : "disabled"}>
                  ${icon("refresh", 12)} 重启面板</button>
                <span class="small muted-2">只换监听地址，Tailscale 本身不受影响</span>
              </div>
            </div>
          </div>` : `<div class="notice">
            ${icon("check", 13)}
            <div class="grow">监听配置已和保存值一致，改完地址再保存就会出现在这里。</div>
          </div>`}
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <div class="grow"><h2>${icon("lock", 14)} 访问控制</h2>
            <p>保存后立即生效</p></div>
        </div>
        <div class="card-body">
          <div class="settings-grid">
            <div class="rowline">
              <div class="grow"><div class="lb">只读模式</div>
                <div class="dsc">拒绝所有改动，只能看；用来给别人演示或排查</div></div>
              ${switchHtml("setReadonly", Boolean(panel.readonly))}
            </div>
            <div class="rowline">
              <div class="grow"><div class="lb">启动时打开浏览器</div>
                <div class="dsc">命令行启动后自动打开面板（桌面版由窗口自己处理）</div></div>
              ${switchHtml("setOpenBrowser", Boolean(panel.openBrowser))}
            </div>
            <div class="rowline">
              <div class="grow"><div class="lb">检查更新</div>
                <div class="dsc">向 GitHub 问一次最新版本号（唯一一次对外请求，6 小时一次）</div></div>
              ${switchHtml("setCheckUpdates", panel.checkUpdates !== false)}
            </div>
          </div>

          <div class="rowline" style="margin-top:4px">
            <div class="grow">
              <div class="lb">局域网访问口令</div>
              <div class="dsc">${panel.accessKeySet
                ? `本机免口令；其他设备需要这个口令`
                : "尚未生成。把监听范围改成「局域网」保存后会自动生成。"}</div>
            </div>
            <span class="pill ${panel.accessKeySet ? "ok" : "outline"}">
              ${panel.accessKeySet ? "已生成" : "未生成"}</span>
          </div>
          <div class="inline-form" style="margin-top:10px">
            <input class="input mono" id="keyValue" readonly
              value="${esc(panel.accessKey || "—")}" style="flex:1;min-width:0">
            <button class="btn sm" id="copyKey" ${panel.accessKeySet ? "" : "disabled"}>
              ${icon("copy", 12)} 复制</button>
            <button class="btn sm" id="rotateKey">重置</button>
          </div>
          <div id="keyBox"></div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <div class="grow"><h2>${icon("moon", 14)} 外观</h2>
            <p>新浏览器第一次打开时用哪个主题</p></div>
        </div>
        <div class="card-body">
          <div class="field">
            <label for="setTheme">默认主题</label>
            <select class="select" id="setTheme">
              ${[["auto", "跟随系统"], ["light", "浅色"], ["dark", "深色"]]
                .map(([value, label]) => `<option value="${value}"
                  ${value === panel.theme ? "selected" : ""}>${label}</option>`).join("")}
            </select>
            <div class="hint">侧栏的圆钮只管当前这台浏览器；这里定的是默认值。</div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <div class="grow"><h2>${icon("info", 14)} 关于</h2>
            <p>文件都在用户目录里，升级不会覆盖</p></div>
          <a class="btn sm ghost" href="#/about">${icon("chevron", 12)} 版本与更新</a>
        </div>
        <div class="card-body">
          <dl class="kv">
            <dt>版本</dt><dd>v${esc(panel.version)}</dd>
            <dt>访问地址</dt>
            <dd>${esc(panel.url)}
              <button class="btn sm ghost" id="copyUrl">${icon("copy", 11)}</button></dd>
            ${panel.lanUrl ? `<dt>局域网地址</dt><dd>${esc(panel.lanUrl)}
              <button class="btn sm ghost" id="copyLanUrl">${icon("copy", 11)}</button></dd>` : ""}
            <dt>设置文件</dt><dd title="${esc(panel.path)}">${esc(prettyPath(panel.path))}</dd>
            <dt>令牌文件</dt>
            <dd title="${esc((S.health && S.health.config && S.health.config.path) || "")}">${esc(prettyPath((S.health && S.health.config && S.health.config.path) || ""))}</dd>
            <dt>本机访问</dt><dd>${panel.localClient ? "是（免口令）" : "否"}</dd>
          </dl>
          <div class="inline-form" style="margin-top:12px">
            <button class="btn sm" id="copyCmd">${icon("copy", 12)} 复制启动命令</button>
            <button class="btn sm" id="copyKeyPath">${icon("copy", 12)} 复制设置路径</button>
          </div>
          <div class="small muted-2" style="margin-top:10px">
            ${panel.restartSupported
              ? "监听地址或端口改完后，在上方「监听」卡片里点「重启」即可生效；端口变了页面会自动跳到新地址。"
              : "当前运行方式不支持自重启（用 tailnet-panel 或桌面版直接启动才有），请复制启动命令手动重启。"}
          </div>
        </div>
      </div>
    </div>`;

  bind(root);
  setDirty(root, false);
}

/* Paths are long and the home directory says who you are; both are noise in a
   settings list. prettyPath() keeps "~\AppData\Roaming\…" instead. */

function hostHint(host) {
  return host === "0.0.0.0"
    ? "绑定 0.0.0.0：同网段设备可以打开这个面板，需要口令。"
    : "绑定 127.0.0.1：只有这台机器能打开，最安全。";
}

function bind(root) {
  const hostSel = root.querySelector("#setHost");
  const lanWarn = root.querySelector("#lanWarn");
  const hint = root.querySelector("#setHostHint");
  const mark = () => setDirty(root, true);

  hostSel.addEventListener("change", () => {
    const lan = hostSel.value === "0.0.0.0";
    lanWarn.hidden = !lan;
    hint.textContent = hostHint(hostSel.value);
    mark();
  });
  ["#setPort", "#setTheme"].forEach((sel) => {
    const el = root.querySelector(sel);
    if (el) el.addEventListener("input", mark);
  });
  ["#setReadonly", "#setOpenBrowser", "#setCheckUpdates"].forEach((sel) => {
    const sw = root.querySelector(sel);
    if (!sw) return;
    sw.addEventListener("click", () => {
      sw.setAttribute("aria-checked", sw.getAttribute("aria-checked") === "true" ? "false" : "true");
      mark();
    });
  });

  root.querySelector("#copyKey").addEventListener("click", () => {
    const value = root.querySelector("#keyValue").value;
    if (value && value !== "—") copy(value, "口令已复制");
  });
  root.querySelector("#rotateKey").addEventListener("click", () => rotateKey(root));
  root.querySelector("#copyUrl").addEventListener("click", () => copy(S.panel.url, "地址已复制"));
  const lanCopy = root.querySelector("#copyLanUrl");
  if (lanCopy) lanCopy.addEventListener("click", () => copy(S.panel.lanUrl, "局域网地址已复制"));
  root.querySelector("#copyCmd").addEventListener("click", () => copy(startCommand(), "启动命令已复制"));
  root.querySelector("#copyKeyPath").addEventListener("click", () => copy(S.panel.path, "路径已复制"));
  ["#restartBtn", "#restartBtn2"].forEach((sel) => {
    const button = root.querySelector(sel);
    if (button) button.addEventListener("click", () => restart(root));
  });
  root.querySelector("#setSave").addEventListener("click", () => save(root));
}

function payload(root) {
  return {
    host: root.querySelector("#setHost").value,
    port: Number(root.querySelector("#setPort").value || 0),
    readonly: root.querySelector("#setReadonly").getAttribute("aria-checked") === "true",
    openBrowser: root.querySelector("#setOpenBrowser").getAttribute("aria-checked") === "true",
    checkUpdates: root.querySelector("#setCheckUpdates").getAttribute("aria-checked") === "true",
    theme: root.querySelector("#setTheme").value,
  };
}

function isDirty(root) {
  const panel = S.panel;
  const draft = payload(root);
  return draft.host !== panel.host
    || draft.port !== Number(panel.port || 0)
    || draft.readonly !== Boolean(panel.readonly)
    || draft.openBrowser !== Boolean(panel.openBrowser)
    || draft.checkUpdates !== (panel.checkUpdates !== false)
    || draft.theme !== panel.theme;
}

function setDirty(root, force) {
  const dirty = force === false ? isDirty(root) : true;
  const button = root.querySelector("#setSave");
  const state = root.querySelector("#setState");
  if (button) button.disabled = !dirty;
  if (state) state.textContent = dirty ? "有未保存的改动" : "已是最新";
  if (state) state.className = dirty ? "small warn-text" : "small muted-2";
}

async function save(root) {
  const button = root.querySelector("#setSave");
  button.disabled = true;
  const draft = payload(root);
  try {
    S.panel = await post("/api/app/settings", draft);
    toast("设置已保存", "ok");
    if (draft.theme) setTheme(draft.theme, { persist: true });
    // The runtime honours readonly immediately; refresh the shell's view of it.
    if (S.health) S.health.readonly = S.panel.activeReadonly;
    emit("health");
    paint(root);
    if ((S.panel.restartRequired || []).length) {
      toast("监听配置要重启面板才生效", "warn");
    }
  } catch (err) {
    button.disabled = false;
    toast("保存失败：" + (err.hint || err.message), "bad");
  }
}

async function rotateKey(root) {
  const box = root.querySelector("#keyBox");
  try {
    const result = await post("/api/app/key", {});
    S.panel.accessKey = result.accessKey;
    S.panel.accessKeySet = true;
    S.panel.needsKey = true;
    root.querySelector("#keyValue").value = result.accessKey;
    root.querySelector("#copyKey").disabled = false;
    box.innerHTML = `<div class="keyreveal">
      <div class="small">新口令只显示这一次，重启面板后仍可在本机「设置」里看到</div>
      <div class="k">${esc(result.accessKey)}</div>
      <div class="warnline">已经登录过的设备需要重新输入；本机不用。</div>
    </div>`;
    copy(result.accessKey, "新口令已复制");
  } catch (err) {
    box.innerHTML = `<div class="result-line bad">${icon("alert", 13)}
      <span class="grow">${esc(err.hint || err.message)}</span></div>`;
  }
}

/* Restarting the panel in place.
 *
 * The server answers first and rebinds ~350 ms later, so this side has to drive
 * the reconnect: same port means "poll until it answers, then repaint"; a new
 * port means the page is about to be on the wrong origin, so it navigates. */
async function restart(root) {
  const panel = S.panel;
  if (!panel || !panel.restartSupported) return;
  const dirty = isDirty(root);
  const target = {
    host: root.querySelector("#setHost").value,
    port: Number(root.querySelector("#setPort").value || 0),
  };
  const movesPort = target.port && target.port !== panel.running.port;

  const ok = await confirmDialog({
    title: "重启面板",
    body: `
      <p>面板会关闭当前监听、按保存的配置重新打开。</p>
      <p>正在运行的 Tailscale 和你的设备连接<b>不受影响</b>，只是这个网页会短暂断一下。</p>
      ${dirty ? "<p>还有没保存的改动，会先保存再重启。</p>" : ""}
      ${movesPort ? `<p class="warn-text">端口会变成 ${target.port}，页面随后自动跳过去。</p>` : ""}
      ${!panel.localClient && target.host === "127.0.0.1"
        ? `<p class="warn-text">改成「仅本机」之后，这台设备上的这个页面会断开，需要到面板所在的电脑上打开。</p>` : ""}`,
    confirmText: "重启",
  });
  if (!ok) return;

  lockButtons(root, true);
  showStatus(root, "重新加载配置…");

  try {
    if (dirty) {
      S.panel = await post("/api/app/settings", payload(root));
      if (payload(root).theme) setTheme(payload(root).theme, { persist: true });
    }
    const info = await post("/api/app/restart", {});
    await follow(root, info);
  } catch (err) {
    lockButtons(root, false);
    showStatus(root, "", `重启失败：${err.hint || err.message}`, "bad");
    toast("重启失败：" + (err.hint || err.message), "bad");
  }
}

/* Either wait for the same origin to come back, or hand the browser the new URL. */
async function follow(root, info) {
  const target = info || {};
  showStatus(root, "正在重启…");

  if (target.portChanged) {
    const url = target.url || "";
    if (!url) return giveUp(root, "面板换了端口，但没拿到新地址，请手动重新打开。");
    if (!target.localClient && target.loopback) {
      return giveUp(root, `面板已改为仅本机监听，请在这台电脑上打开 ${url}。`, url);
    }
    showStatus(root, `端口已改为 ${target.port}，正在跳到新地址…`, "", "ok",
      `${esc(url)} · 没跳过去就点这里`);
    await sleep((target.delayMs || 350) + 900);
    // Keep the hash: a restart should not also reset which page you were on.
    location.replace(url + (location.hash || ""));
    return;
  }

  if (!target.localClient && target.loopback) {
    return giveUp(root, `面板已改为仅本机监听，这台设备连不上了。请到面板所在的电脑上打开 ${target.url || ""}。`);
  }

  const deadline = Date.now() + 12000;
  while (Date.now() < deadline) {
    await sleep(250);
    try {
      await get("/api/health");
      return settled(root);
    } catch {
      /* still down: that is exactly what a restart looks like from here */
    }
  }
  return giveUp(root, "等了一分多钟还没连上，可能新地址绑不上。看看命令行窗口，或点「重新读取」。");
}

async function settled(root) {
  try {
    S.panel = await get("/api/app/settings");
  } catch {
    return; /* the page will be reloaded by the caller's next action */
  }
  lockButtons(root, false);
  const pending = S.panel.restartRequired || [];
  if (pending.length) {
    showStatus(root, "", `重启没有生效：新地址绑不上，仍运行在 ${S.panel.running.host}:${S.panel.running.port}。看命令行输出确认端口是否被占用。`, "bad");
    toast("重启没生效，仍用原地址", "warn");
  } else {
    showStatus(root, "", "");
    toast("面板已重启", "ok");
  }
  if (S.health) {
    S.health.readonly = S.panel.activeReadonly;
    S.health.panel = {
      host: S.panel.running.host,
      port: S.panel.running.port,
      allowLan: S.panel.allowLan,
      needsKey: S.panel.activeNeedsKey,
    };
  }
  emit("health");
  paint(root);
}

function giveUp(root, message, url = "") {
  lockButtons(root, false);
  showStatus(root, "", message, "bad", url ? `${esc(url)}` : "");
  toast("面板没有按时回来", "warn");
}

function lockButtons(root, locked) {
  ["#restartBtn", "#restartBtn2", "#setSave"].forEach((sel) => {
    const button = root.querySelector(sel);
    if (!button) return;
    if (locked) button.disabled = true;
    else if (sel === "#setSave") button.disabled = !isDirty(root);
    else button.disabled = false;
  });
  const reload = root.querySelector("#setReload");
  if (reload) reload.disabled = locked;
}

function showStatus(root, busy, message = "", kind = "", extra = "") {
  const host = root.querySelector("#restartStatus");
  if (!host) return;
  if (!busy && !message) {
    host.innerHTML = "";
    return;
  }
  if (busy && !message) {
    host.innerHTML = `<div class="notice"><span class="ic-spin">${icon("refresh", 13)}</span>
      <div class="grow">${esc(busy)}</div></div>`;
    return;
  }
  host.innerHTML = `<div class="notice ${kind === "bad" ? "warn" : ""}">
    <span class="ic-spin ${busy ? "" : "static"}">${icon(busy ? "refresh" : "alert", 13)}</span>
    <div class="grow">${esc(busy || message)}${extra ? `<div class="small" style="margin-top:4px">${extra}</div>` : ""}</div>
  </div>`;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function startCommand() {
  const panel = S.panel;
  const bits = ["tailnet-panel"];
  if (panel.host !== "127.0.0.1") bits.push("--allow-lan");
  if (Number(panel.port) !== 8724) bits.push("--port", String(panel.port));
  if (panel.readonly) bits.push("--readonly");
  return bits.join(" ");
}
