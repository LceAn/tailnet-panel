/* 关于: what this is, which version, whether a newer one exists, and where the
 * files live. The update check is the only part that ever leaves this machine,
 * and the server owns it — see tailnet_panel/update.py. */

import { S, emit } from "../state.js";
import { loadAbout, loadUpdate } from "../data.js";
import { esc, icon, relTime, bytes, copy, prettyPath, toast } from "../ui.js";

export const meta = {
  id: "about",
  title: "关于",
  subtitle: () => {
    const about = S.about;
    if (!about) return "版本、更新与运行环境";
    return `v${esc(about.version)} · MIT 许可 · ${about.frozen ? "桌面版" : "Python 包"}`;
  },
};

const LINKS = {
  repository: "https://github.com/LceAn/tailnet-panel",
  releases: "https://github.com/LceAn/tailnet-panel/releases",
  issues: "https://github.com/LceAn/tailnet-panel/issues",
  license: "https://github.com/LceAn/tailnet-panel/blob/main/LICENSE",
  tailscale: "https://tailscale.com/kb/",
};

const ASSET_LABELS = {
  native: "原生窗口版（自带 Qt，解压即用）",
  app: "轻量版（单文件，借浏览器开窗）",
  wheel: "Python wheel",
  sdist: "源码包",
  other: "附件",
};

export async function render(root) {
  root.innerHTML = `<div class="stack">
    <div class="card" id="aboutTop"></div>
    <div class="grid-2">
      <div class="card" id="updateCard"></div>
      <div class="card" id="envCard"></div>
    </div>
    <div class="grid-2">
      <div class="card" id="linkCard"></div>
      <div class="card" id="techCard"></div>
    </div>
  </div>`;

  try {
    await loadAbout(true);
  } catch (err) {
    root.querySelector("#aboutTop").innerHTML = `<div class="card-body">
      <div class="result-line bad">${icon("alert", 14)}
        <span class="grow">读取版本信息失败：${esc(err.hint || err.message)}</span></div>
    </div>`;
    return;
  }

  paintTop(root);
  paintEnv(root);
  paintLinks(root);
  paintTech(root);

  // The boot check usually answered already; if it has not, ask now and fill the
  // card in when it lands, so the page never waits on GitHub.
  paintUpdate(root);
  if (!S.update) {
    loadUpdate().then(() => paintUpdate(root)).catch(() => paintUpdate(root));
  }
}

function paintTop(root) {
  const about = S.about || {};
  const top = root.querySelector("#aboutTop");
  top.innerHTML = `
    <div class="hero">
      <div class="ring">${icon("bolt", 20)}</div>
      <div class="grow">
        <h2>Tailnet Panel <span class="pill acc mono" style="font-size:10.5px">v${esc(about.version || "—")}</span></h2>
        <div class="sub">${about.frozen ? "打包的桌面程序" : "Python 包"} · ${esc(about.running ? about.running.host + ":" + about.running.port : "")}</div>
      </div>
      <div class="inline-form">
        <button class="btn sm" id="checkNow">${icon("refresh", 12)} 检查更新</button>
        <a class="btn sm" href="${esc(LINKS.repository)}" target="_blank" rel="noopener noreferrer">
          ${icon("ext", 12)} GitHub</a>
      </div>
    </div>
    <div class="card-body" style="padding-top:0">
      <p class="small muted" style="margin:0;line-height:1.65">
        给你的 tailnet 一个能看的界面：设备、路由、DNS、访问策略都在本地渲染，
        数据和令牌不出这台机器。面板自己不开任何对外端口，除非你在「面板设置」里让它监听局域网。
      </p>
      <div class="fact-grid" style="margin-top:12px">
        <div class="fact"><div class="k">版本</div><div class="v">v${esc(about.version || "—")}</div></div>
        <div class="fact"><div class="k">许可</div><div class="v">MIT</div></div>
        <div class="fact"><div class="k">运行方式</div>
          <div class="v" style="font-size:11px">${about.frozen ? "桌面程序" : "Python 包"}</div></div>
        <div class="fact"><div class="k">已运行</div>
          <div class="v" style="font-size:11px">${esc(uptime(about.uptime))}</div></div>
      </div>
    </div>`;

  top.querySelector("#checkNow").addEventListener("click", async (ev) => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    btn.innerHTML = `${icon("refresh", 12)} 检查中…`;
    try {
      await loadUpdate(true);
      paintUpdate(root);
      if (S.update && S.update.ok) {
        toast(S.update.newer ? "有新版本 " + S.update.tag : "已经是最新版", S.update.newer ? "ok" : "ok");
      }
    } catch (err) {
      toast("检查失败：" + err.message, "bad");
      paintUpdate(root);
    } finally {
      btn.disabled = false;
      btn.innerHTML = `${icon("refresh", 12)} 检查更新`;
    }
  });
}

function paintUpdate(root) {
  const card = root.querySelector("#updateCard");
  if (!card) return;
  const update = S.update;
  const skipped = localStorage.getItem("tnp.skipUpdate") || "";

  if (!update) {
    card.innerHTML = `${cardHead("检查更新")}
      <div class="card-body"><div class="sk" style="height:64px"></div></div>`;
    return;
  }

  if (update.disabled) {
    card.innerHTML = `${cardHead("检查更新", "outline", "已关闭")}
      <div class="card-body">
        <div class="notice">${icon("lock", 13)}
          <div>更新检查已在「面板设置」里关掉，面板不会向 GitHub 发请求。</div></div>
        <div class="inline-form" style="margin-top:10px">
          <a class="btn sm" href="#/settings">去面板设置</a>
        </div>
      </div>`;
    return;
  }

  if (!update.ok) {
    card.innerHTML = `${cardHead("检查更新", "warn", "检查失败")}
      <div class="card-body">
        <div class="result-line bad">${icon("alert", 14)}
          <span class="grow">${esc(update.error || "未知原因")}</span></div>
        <div class="hint" style="margin-top:8px">
          不影响面板使用。${update.checkedAt ? "上次尝试：" + esc(relTime(update.checkedAt)) : ""}
          也可以直接去发布页看。</div>
        <div class="inline-form" style="margin-top:10px">
          <button class="btn sm" id="retryUpdate">${icon("refresh", 12)} 重试</button>
          <a class="btn sm ghost" href="${esc(update.url || LINKS.releases)}"
             target="_blank" rel="noopener noreferrer">${icon("ext", 12)} 发布页</a>
        </div>
      </div>`;
    bindRetry(card, root);
    return;
  }

  if (!update.newer) {
    card.innerHTML = `${cardHead("检查更新", "ok", "最新")}
      <div class="card-body">
        <div class="result-line ok">${icon("check", 14)}
          <span class="grow">已经是最新版 <b>v${esc(update.current)}</b></span></div>
        <div class="small muted-2" style="margin-top:8px">
          最近检查：${esc(relTime(update.checkedAt) || "刚刚")}${update.cached ? "（服务端缓存）" : ""}
        </div>
        <div class="inline-form" style="margin-top:10px">
          <button class="btn sm" id="retryUpdate">${icon("refresh", 12)} 重新检查</button>
          <a class="btn sm ghost" href="${esc(update.url || LINKS.releases)}"
             target="_blank" rel="noopener noreferrer">${icon("ext", 12)} 发布页</a>
        </div>
      </div>`;
    bindRetry(card, root);
    return;
  }

  // A newer release: say which, what changed, and what to download.
  const assets = (update.assets || []).filter((item) => item.kind !== "other");
  card.innerHTML = `${cardHead("检查更新", "acc", "有新版")}
    <div class="card-body">
      <div class="upd-head">
        <div class="grow">
          <div class="upd-tag">${esc(update.tag)} <span class="small muted-2">当前 v${esc(update.current)}</span></div>
          <div class="small muted-2">${esc(update.publishedAt ? relTime(update.publishedAt) + "发布" : "")}</div>
        </div>
      </div>
      ${update.notes ? `<pre class="upd-notes">${esc(plainNotes(update.notes))}</pre>` : ""}
      ${assets.length ? `<div class="upd-assets">
        ${assets.map((asset) => `<a class="upd-asset" href="${esc(asset.url)}"
            target="_blank" rel="noopener noreferrer">
            ${icon("download", 13)}
            <span class="grow"><b>${esc(ASSET_LABELS[asset.kind] || asset.kind)}</b>
              <span class="mono small muted-2">${esc(asset.name)}</span></span>
            <span class="small muted-2">${esc(bytes(asset.size))}</span>
          </a>`).join("")}
      </div>` : ""}
      <div class="inline-form" style="margin-top:12px">
        <a class="btn primary sm" href="${esc(update.url)}" target="_blank"
           rel="noopener noreferrer">${icon("ext", 12)} 打开发布页</a>
        <button class="btn ghost sm" id="skipUpdate">
          ${skipped === update.tag ? "取消忽略" : "忽略这个版本"}</button>
        ${update.notesTruncated ? `<span class="small muted-2">说明有删节，全文在发布页</span>` : ""}
      </div>
      <div class="small muted-2" style="margin-top:10px">
        升级方式：桌面版解压新的 zip 覆盖即可（设置和令牌在用户目录，不会被覆盖）；
        Python 包用 <code>pipx upgrade tailnet-panel</code>。
      </div>
    </div>`;
  bindRetry(card, root);
  card.querySelector("#skipUpdate").addEventListener("click", () => {
    const current = localStorage.getItem("tnp.skipUpdate") || "";
    if (current === update.tag) localStorage.removeItem("tnp.skipUpdate");
    else localStorage.setItem("tnp.skipUpdate", update.tag);
    emit("update");
    paintUpdate(root);
  });
}

function bindRetry(card, root) {
  const btn = card.querySelector("#retryUpdate");
  if (!btn) return;
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    try {
      await loadUpdate(true);
      paintUpdate(root);
    } catch (err) {
      toast("检查失败：" + err.message, "bad");
      btn.disabled = false;
    }
  });
}

function cardHead(title, tone = "", text = "") {
  return `<div class="card-head">
    <div class="grow"><h2>${icon("refresh", 14)} ${esc(title)}</h2>
      <p>只读 GitHub 的发布信息，不发任何本机数据</p></div>
    ${tone && text ? `<span class="pill ${tone}">${esc(text)}</span>` : ""}
  </div>`;
}

function paintEnv(root) {
  const about = S.about || {};
  const card = root.querySelector("#envCard");
  const paths = about.paths || {};
  const tailscale = about.tailscale || {};
  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("laptop", 14)} 运行环境</h2>
        <p>出问题时把这些贴出来就够了</p></div>
    </div>
    <div class="card-body">
      <dl class="kv">
        <dt>版本</dt><dd>v${esc(about.version || "—")}</dd>
        <dt>运行方式</dt>
        <dd>${about.frozen ? "桌面程序（PyInstaller 打包）" : "Python 包（pip / 源码）"}</dd>
        <dt>Python</dt><dd>${esc(about.python || "—")}</dd>
        <dt>系统</dt><dd>${esc(about.platform || "—")}</dd>
        <dt>监听</dt>
        <dd>${esc(about.running ? about.running.host + ":" + about.running.port : "—")}
          ${about.url ? `<button class="btn sm ghost" id="copyUrl">${icon("copy", 11)}</button>` : ""}</dd>
        ${about.lanUrl ? `<dt>局域网地址</dt><dd>${esc(about.lanUrl)}
          <button class="btn sm ghost" id="copyLanUrl">${icon("copy", 11)}</button></dd>` : ""}
        <dt>已运行</dt><dd>${esc(uptime(about.uptime))}</dd>
        <dt>Tailscale</dt>
        <dd>${esc(String(tailscale.version || "—").split("-t")[0] || "—")}
          <span class="small muted-2">${esc(tailscale.exe || "")}</span></dd>
        <dt>令牌文件</dt><dd title="${esc(paths.config || "")}">${esc(prettyPath(paths.config))}</dd>
        <dt>设置文件</dt><dd title="${esc(paths.settings || "")}">${esc(prettyPath(paths.settings))}</dd>
        <dt>操作日志</dt><dd title="${esc(paths.audit || "")}">${esc(paths.audit ? prettyPath(paths.audit) : "仅本次运行")}</dd>
        <dt>MCP 令牌</dt><dd title="${esc(paths.mcp || "")}">${esc(paths.mcp ? prettyPath(paths.mcp) : "仅本次运行")}</dd>
      </dl>
      <div class="inline-form" style="margin-top:12px">
        <button class="btn sm" id="copyInfo">${icon("copy", 12)} 复制诊断信息</button>
      </div>
    </div>`;

  const local = root.querySelector("#copyUrl");
  if (local) local.addEventListener("click", () => copy(about.url, "地址已复制"));
  const lan = root.querySelector("#copyLanUrl");
  if (lan) lan.addEventListener("click", () => copy(about.lanUrl, "局域网地址已复制"));
  card.querySelector("#copyInfo").addEventListener("click", () => {
    copy(diagnostic(about), "诊断信息已复制");
  });
}

/* One block a person can paste into an issue: version, how it runs, where. */
function diagnostic(about) {
  const tailscale = about.tailscale || {};
  return [
    "Tailnet Panel v" + (about.version || "?"),
    "mode: " + (about.frozen ? "desktop" : "python"),
    "python: " + (about.python || "?"),
    "platform: " + (about.platform || "?"),
    "listen: " + (about.running ? about.running.host + ":" + about.running.port : "?"),
    "tailscale: " + (String(tailscale.version || "").split("-t")[0] || "?"),
    "demo: " + (about.demo ? "yes" : "no") + " readonly: " + (about.readonly ? "yes" : "no"),
  ].join("\n");
}

function paintLinks(root) {
  const card = root.querySelector("#linkCard");
  const rows = [
    ["GitHub 仓库", "代码、提交记录、自己构建", LINKS.repository, "code"],
    ["发布页", "各个版本的 exe 与 zip", LINKS.releases, "download"],
    ["问题反馈", "Bug、想法、用起来别扭的地方", LINKS.issues, "info"],
    ["许可证", "MIT，随便用", LINKS.license, "shield"],
    ["Tailscale 文档", "ACL、路由、密钥这些概念", LINKS.tailscale, "globe"],
  ];
  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("link", 14)} 链接</h2>
        <p>在浏览器里打开</p></div>
    </div>
    <div class="card-body flush">
      <div class="linklist">
        ${rows.map(([title, desc, href, name]) => `
          <a class="linkrow" href="${esc(href)}" target="_blank" rel="noopener noreferrer">
            ${icon(name, 14)}
            <span class="grow"><b>${esc(title)}</b><span class="small muted-2">${esc(desc)}</span></span>
            ${icon("ext", 12)}
          </a>`).join("")}
      </div>
    </div>`;
}

function paintTech(root) {
  const card = root.querySelector("#techCard");
  card.innerHTML = `
    <div class="card-head">
      <div class="grow"><h2>${icon("code", 14)} 由什么组成</h2>
        <p>没有框架、没有 CDN、没有构建步骤</p></div>
    </div>
    <div class="card-body">
      <div class="linklist">
        <div class="linkrow static">${icon("bolt", 14)}
          <span class="grow"><b>后端</b><span class="small muted-2">Python 标准库的 http.server，零第三方依赖</span></span></div>
        <div class="linkrow static">${icon("code", 14)}
          <span class="grow"><b>前端</b><span class="small muted-2">原生 ES modules + CSS，直接在浏览器里跑</span></span></div>
        <div class="linkrow static">${icon("monitor", 14)}
          <span class="grow"><b>桌面窗口</b><span class="small muted-2">Qt WebEngine（PySide6），自带 Chromium</span></span></div>
        <div class="linkrow static">${icon("wifi", 14)}
          <span class="grow"><b>数据来源</b><span class="small muted-2">本机 tailscale 客户端 + 控制面 API</span></span></div>
      </div>
      <div class="notice" style="margin-top:12px">
        ${icon("lock", 13)}
        <div>页面内容全部来自本机服务，没有任何外链脚本；更新检查是唯一一次对外的请求。</div>
      </div>
    </div>`;
}

/* Release notes arrive as markdown. The panel has no markdown renderer on
   purpose, so this keeps the words and drops the syntax that reads as noise in
   a <pre>: heading hashes, list dashes, emphasis and link brackets. */
function plainNotes(text) {
  return String(text || "")
    .replace(/^#{1,6}\s*/gm, "")
    .replace(/^\s*[-*]\s+/gm, "• ")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .trim();
}

function uptime(seconds) {
  const total = Math.max(0, Number(seconds) || 0);
  if (total < 60) return total + " 秒";
  const minutes = Math.floor(total / 60);
  if (minutes < 60) return minutes + " 分钟";
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return hours + " 小时 " + (minutes % 60) + " 分";
  return Math.floor(hours / 24) + " 天 " + (hours % 24) + " 小时";
}
