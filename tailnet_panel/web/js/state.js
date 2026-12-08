/* Central state plus a tiny event bus. Views read from here, loaders write. */

export const S = {
  health: null,
  account: null,
  snapshot: null,          // local tailscaled view
  devices: null,           // control-plane view (may include routes)
  routesKnown: false,
  dns: null,
  users: null,
  keys: null,
  settings: null,
  webhooks: null,
  panel: null,             // this panel's own config (panel.json)
  about: null,             // version, runtime facts, links (关于 page)
  update: null,            // latest release as the server last saw it
  mcp: null,               // MCP endpoint, scopes, tokens
  guard: null,             // rules, model state, approval queue
  guardPending: 0,         // badge count, refreshed by the shell
  daemon: null,            // paneld: running, pid, autostart
  caps: null,              // desktop window vs. a browser looking in
  log: null,               // audit entries, newest first
  acl: {
    raw: "",
    etag: "",
    dirty: false,
    loaded: false,
    valid: null,      // {ok, message, at}
    preview: null,
  },
  view: "overview",
  filter: "all",
  query: "",
  theme: localStorage.getItem("tnp.theme") || "auto",
  lastError: null,
};

export function hasToken() {
  return Boolean(S.account && S.account.configured);
}

export function emit(name, detail) {
  document.dispatchEvent(new CustomEvent("tnp:" + name, { detail }));
}

export function on(name, fn) {
  document.addEventListener("tnp:" + name, (ev) => fn(ev.detail));
}
