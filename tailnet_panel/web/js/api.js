/* HTTP layer. One place decides how requests are shaped and how errors read. */

export class ApiError extends Error {
  constructor(message, { status = 0, code = "", payload = null, hint = "" } = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.payload = payload;
    this.hint = hint;
  }
}

async function request(path, { method = "GET", body } = {}) {
  const headers = {};
  const options = { method, headers };
  if (body !== undefined) {
    options.body = JSON.stringify(body);
    headers["Content-Type"] = "application/json";
  }
  // Every mutating call carries this header; the server rejects writes without
  // it, which is what stops a random tab from driving this local port.
  if (method !== "GET") headers["X-Panel"] = "1";

  let response;
  try {
    response = await fetch(path, options);
  } catch (err) {
    throw new ApiError("无法连接本地服务：" + err.message, { code: "network" });
  }

  let data = null;
  const text = await response.text();
  if (text) {
    try { data = JSON.parse(text); } catch { data = { raw: text }; }
  }

  if (!response.ok || (data && data.error)) {
    const message = (data && (data.error || data.message)) || `${response.status} ${response.statusText}`;
    throw new ApiError(String(message), {
      status: response.status,
      code: (data && data.code) || "",
      hint: (data && data.hint) || "",
      payload: data,
    });
  }
  return data;
}

export const api = request;
export const get = (path) => request(path);
export const post = (path, body = {}) => request(path, { method: "POST", body });
export const patch = (path, body = {}) => request(path, { method: "PATCH", body });
export const del = (path) => request(path, { method: "DELETE" });
