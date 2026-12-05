/* HuJSON → JS object.
 *
 * Tailscale policy files are HuJSON: JSON plus `//` / `/* *\/` comments and
 * trailing commas. We never rewrite the file — it is shown and saved verbatim —
 * but the structure outline and the rule-line index need a parsed view, so this
 * module drops the two extensions JSON.parse rejects and nothing else.
 *
 * Kept free of DOM and app imports so `node --test tests/hujson.test.mjs` can
 * exercise it directly; the real-world file that broke it once is a fixture.
 */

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

/* HuJSON allows a comma before `}` or `]`; JSON.parse does not. The policy file
   Tailscale ships is full of them (every DERP node block ends with one), so
   skipping this step reports a parse error on a perfectly valid file. */
export function dropTrailingCommas(text) {
  let out = "";
  let inString = false;
  for (let index = 0; index < text.length; index += 1) {
    const ch = text[index];
    if (inString) {
      out += ch;
      if (ch === "\\") { out += text[index + 1] || ""; index += 1; continue; }
      if (ch === '"') inString = false;
      continue;
    }
    if (ch === '"') { inString = true; out += ch; continue; }
    if (ch === ",") {
      let probe = index + 1;
      while (probe < text.length && /\s/.test(text[probe])) probe += 1;
      if (text[probe] === "}" || text[probe] === "]") continue;
    }
    out += ch;
  }
  return out;
}

/** Parse a HuJSON document. Throws a SyntaxError whose message keeps the
 *  upstream wording (`... at position N (line L column C)`), because the caller
 *  jumps to that line. */
export function parseHujson(text) {
  return JSON.parse(dropTrailingCommas(stripComments(text)));
}
