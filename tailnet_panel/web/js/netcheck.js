/* Network health panel (netcheck). Used by both the overview and 网络 view. */

import { S } from "./state.js";
import { get } from "./api.js";
import { esc, icon, toast } from "./ui.js";

function shortAddr(value) {
  if (!value) return "—";
  const text = String(value);
  const match = text.match(/([0-9a-fA-F:.]+:\d+)/);
  return match ? match[1] : text;
}

export function netcheckCardHtml() {
  return "";
}

export function mountNetcheck(card, { auto = true } = {}) {
  if (!card) return;
  card.innerHTML = `
    <div class="card-head">
      <div class="grow">
        <h2>${icon("wifi", 14)} 网络体检</h2>
        <p>UDP 打洞能力、NAT 类型与全部 DERP 节点延迟（本机 netcheck，不经过控制面）</p>
      </div>
      <button class="btn sm" id="runNetcheck">${icon("play", 12)} 开始体检</button>
    </div>
    <div class="card-body"><div class="small muted">通常 3–8 秒出结果，结果缓存 2 分钟。</div></div>`;

  const run = async (button) => {
    button.disabled = true;
    button.textContent = "探测中…";
    const body = card.querySelector(".card-body");
    if (body) {
      body.innerHTML = `<div class="sk" style="width:38%;margin-bottom:10px"></div>
        <div class="sk" style="width:68%;margin-bottom:10px"></div>
        <div class="sk" style="width:52%"></div>`;
    }
    try {
      const data = await get("/api/netcheck");
      S.netcheck = data;
      paint(card, data);
      if (!data.ok) toast("体检没有拿到完整结果", "bad");
    } catch (err) {
      if (body) {
        body.innerHTML = `<div class="result-line bad">${icon("alert", 14)}
          <span class="grow">${esc(err.message)}</span></div>`;
      }
      button.disabled = false;
    }
  };

  card.querySelector("#runNetcheck").addEventListener("click", (ev) => run(ev.currentTarget));
  if (S.netcheck) paint(card, S.netcheck);
  else if (auto) run(card.querySelector("#runNetcheck"));
}

function paint(card, data) {
  const fields = data.fields || {};
  const derp = data.derp || [];
  const max = Math.max(1, ...derp.map((node) => node.ms));
  const nat = fields.MappingVariesByDestIP;

  const facts = [
    ["UDP", fields.UDP || "—", fields.UDP === "true" ? "ok" : "warn"],
    ["公网 IPv4", shortAddr(fields.IPv4), ""],
    ["IPv6", shortAddr(fields.IPv6), fields.IPv6 && fields.IPv6 !== "no" ? "" : "warn"],
    ["端口映射", fields.PortMapping || "—", ""],
    ["NAT 行为", nat === "true" ? "对称型（难打洞）" : nat === "false" ? "锥形（易打洞）" : "—",
      nat === "true" ? "warn" : "ok"],
    ["最近 DERP", fields["Nearest DERP"] || "—", ""],
  ];

  card.innerHTML = `
    <div class="card-head">
      <div class="grow">
        <h2>${icon("wifi", 14)} 网络体检</h2>
        <p>结果来自本机 <code>tailscale netcheck</code></p>
      </div>
      <button class="btn sm" id="runNetcheck">${icon("refresh", 12)} 重新探测</button>
    </div>
    <div class="card-body">
      <div class="fact-grid">
        ${facts.map(([key, value, tone]) => `<div class="fact">
          <div class="k">${esc(key)}</div>
          <div class="v ${tone || ""}" style="font-size:11.5px">${esc(value)}</div>
        </div>`).join("")}
      </div>
      <div style="margin-top:14px">
        <div class="sum-title">DERP 延迟 <span class="n">${derp.length} 个节点</span></div>
        <div class="derp">
          ${derp.map((node) => {
            const pct = Math.max(3, Math.round((node.ms / max) * 100));
            const cls = node.ms < 40 ? "near" : node.ms > 150 ? "far" : "";
            return `<div class="derp-row">
              <span class="id">${esc(node.id)}</span>
              <span class="derp-track"><span class="derp-bar ${cls}" style="width:${pct}%"></span></span>
              <span class="ms">${node.ms.toFixed(1)} ms</span>
            </div>`;
          }).join("") || `<div class="small muted">没有返回 DERP 延迟</div>`}
        </div>
      </div>
      ${data.ok === false && data.error ? `<div class="result-line bad" style="margin-top:10px">
        ${icon("alert", 14)}<span class="grow">${esc(String(data.error).slice(0, 240))}</span></div>` : ""}
    </div>`;

  card.querySelector("#runNetcheck").addEventListener("click", async (ev) => {
    const btn = ev.currentTarget;
    btn.disabled = true;
    btn.textContent = "探测中…";
    S.netcheck = null;
    try {
      S.netcheck = await get("/api/netcheck");
      paint(card, S.netcheck);
    } catch (err) {
      toast(err.message, "bad");
      btn.disabled = false;
    }
  });
}
