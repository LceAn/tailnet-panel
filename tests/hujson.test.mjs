/* Run with: node --test tests/
 *
 * The structure outline and the rule-line index both sit on top of a HuJSON
 * parser. Tailscale's own policy file uses trailing commas and `//` comments in
 * every DERP node block, which is exactly what the first version of this parser
 * rejected — so the fixture below is a trimmed copy of the real thing.
 */
import test from "node:test";
import assert from "node:assert/strict";

import {
  stripComments,
  dropTrailingCommas,
  parseHujson,
} from "../tailnet_panel/web/js/hujson.js";

const REAL_WORLD = `// This file is auto-generated. Do not edit by hand.
{
	"groups": {
		"group:admin": ["owner@example.com"],
	},
	"derpMap": {
		"Regions": {
			"910": {
				"RegionID": 910,
				"Nodes": [
					{
						"Name": "910a",
						"RegionID": 910,
						"HostName": "101.32.45.85",
						"DERPPort": 59443,
						"InsecureForTests": true,
					},
				],
			},
		},
	},
	"acls": [
		// Members can reach everything.
		{"action": "accept", "src": ["autogroup:member"], "dst": ["*:*"]},
	],
}
`;

test("comments are dropped but string contents are untouched", () => {
  const text = '{"url": "https://example.com/a//b", "n": 1} // trailing';
  assert.equal(stripComments(text), '{"url": "https://example.com/a//b", "n": 1} ');
});

test("line count survives comment removal", () => {
  const lines = (text) => text.split("\n").length;
  assert.equal(lines(stripComments(REAL_WORLD)), lines(REAL_WORLD));
});

test("a comma before } or ] is dropped, a real one is kept", () => {
  assert.equal(dropTrailingCommas('[1, 2, ]'), "[1, 2 ]");
  assert.equal(dropTrailingCommas('{"a": 1,}'), '{"a": 1}');
  assert.equal(dropTrailingCommas("[1, 2]"), "[1, 2]");
  assert.equal(dropTrailingCommas('["a,]", "b"]'), '["a,]", "b"]');
});

test("the shipped policy shape parses", () => {
  const parsed = parseHujson(REAL_WORLD);
  assert.equal(parsed.acls.length, 1);
  assert.equal(parsed.acls[0].action, "accept");
  assert.deepEqual(parsed.groups["group:admin"], ["owner@example.com"]);
  const node = parsed.derpMap.Regions["910"].Nodes[0];
  assert.equal(node.DERPPort, 59443);
});

test("invalid JSON still throws with a line reference", () => {
  assert.throws(() => parseHujson('{\n  "a": 1\n  "b": 2\n}'), /line 3/);
});
