/* Data loaders. Each one de-duplicates concurrent calls and caches in S, so a
   view can ask for what it needs without knowing who loaded it first. */

import { get } from "./api.js";
import { S, hasToken } from "./state.js";

const inflight = new Map();
const stamp = new Map();
const TTL = { health: 5000, snapshot: 2000, devices: 8000, dns: 15000, acl: 0 };

function once(key, fn) {
  if (inflight.has(key)) return inflight.get(key);
  const promise = fn().finally(() => inflight.delete(key));
  inflight.set(key, promise);
  return promise;
}

function fresh(key, ttl) {
  const at = stamp.get(key) || 0;
  return ttl > 0 && Date.now() - at < ttl;
}

export async function loadHealth(force = false) {
  if (!force && S.health) return S.health;
  return once("health", async () => {
    S.health = await get("/api/health");
    stamp.set("health", Date.now());
    return S.health;
  });
}

export async function loadAccount(force = false) {
  if (!force && S.account) return S.account;
  return once("account", async () => {
    S.account = await get("/api/account");
    return S.account;
  });
}

export async function loadSnapshot(force = false) {
  if (!force && S.snapshot && fresh("snapshot", TTL.snapshot)) return S.snapshot;
  return once("snapshot", async () => {
    S.snapshot = await get("/api/status" + (force ? "?force=1" : ""));
    stamp.set("snapshot", Date.now());
    return S.snapshot;
  });
}

/**
 * Devices from the control plane.
 * `routes: true` also fetches each device's route table, which is the only way
 * to know whether a subnet router's advertisement is actually approved.
 */
export async function loadDevices({ routes = false, force = false } = {}) {
  if (!hasToken()) return { devices: [], count: 0, unconfigured: true };
  const key = routes ? "devices:routes" : "devices";
  if (!force && S.devices && (!routes || S.routesKnown) && fresh(key, TTL.devices)) {
    return S.devices;
  }
  return once(key, async () => {
    const data = await get("/api/cp/devices" + (routes ? "?routes=1" : ""));
    S.devices = data;
    if (routes) S.routesKnown = true;
    stamp.set(key, Date.now());
    return data;
  });
}

export async function loadDns(force = false) {
  if (!hasToken()) return null;
  if (!force && S.dns && fresh("dns", TTL.dns)) return S.dns;
  return once("dns", async () => {
    S.dns = await get("/api/cp/dns");
    stamp.set("dns", Date.now());
    return S.dns;
  });
}

export async function loadAcl(force = false) {
  if (!hasToken()) return null;
  if (!force && S.acl.loaded) return S.acl;
  return once("acl", async () => {
    const data = await get("/api/cp/acl");
    S.acl.raw = data.raw || "";
    S.acl.etag = data.etag || "";
    S.acl.loaded = true;
    S.acl.dirty = false;
    S.acl.valid = null;
    S.acl.preview = null;
    return S.acl;
  });
}

export async function loadUsers(force = false) {
  if (!hasToken()) return null;
  if (!force && S.users) return S.users;
  return once("users", async () => {
    S.users = await get("/api/cp/users");
    return S.users;
  });
}

export async function loadKeys(force = false) {
  if (!hasToken()) return null;
  if (!force && S.keys) return S.keys;
  return once("keys", async () => {
    S.keys = await get("/api/cp/keys");
    return S.keys;
  });
}

export async function loadSettings(force = false) {
  if (!hasToken()) return null;
  if (!force && S.settings) return S.settings;
  return once("settings", async () => {
    S.settings = await get("/api/cp/settings");
    return S.settings;
  });
}

export async function loadWebhooks(force = false) {
  if (!hasToken()) return null;
  if (!force && S.webhooks) return S.webhooks;
  return once("webhooks", async () => {
    S.webhooks = await get("/api/cp/webhooks");
    return S.webhooks;
  });
}

export async function loadDeviceDetail(id) {
  return get("/api/cp/device?id=" + encodeURIComponent(id));
}

export async function loadPrefs(force = false) {
  if (!force && S.prefs) return S.prefs;
  return once("prefs", async () => {
    S.prefs = await get("/api/local/prefs");
    return S.prefs;
  });
}

/* The 关于 page reads one document; the update check is separate because it may
   touch the network (and is cached server-side for hours). */
export async function loadAbout(force = false) {
  if (!force && S.about) return S.about;
  return once("about", async () => {
    S.about = await get("/api/app/about");
    return S.about;
  });
}

export async function loadUpdate(force = false) {
  if (!force && S.update) return S.update;
  return once(force ? "update:force" : "update", async () => {
    S.update = await get("/api/app/update" + (force ? "?force=1" : ""));
    return S.update;
  });
}

export function invalidate(...keys) {
  for (const key of keys) stamp.delete(key);
}
