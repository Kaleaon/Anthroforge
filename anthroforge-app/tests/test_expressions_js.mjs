import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const HERE = path.dirname(new URL(import.meta.url).pathname);
const WS = path.resolve(HERE, "..", "..");

const headExpr = require(path.join(WS, "anthroforge-v2/lib/head_expressions.js"));
const packV2Path = path.join(WS, "anthroforge-v2/slider-lab/output/base-head-v5.pack.instance.json");
const packMiniPath = path.join(WS, "anthroforge-app/telegram-miniapp/head_v5_pack.instance.json");

// Both studios share identical .instance.json packs
assert.equal(fs.readFileSync(packV2Path, "utf8"), fs.readFileSync(packMiniPath, "utf8"),
  "Pro Studio and Mini App packs must be identical");

const pack = JSON.parse(fs.readFileSync(packV2Path, "utf8"));
assert.equal(pack.base, "base-head-v5");
assert.equal(pack.base_alias, "af_head_neutral_v2");
assert.equal(Object.keys(pack.masters).length, 8);
assert.equal(Object.keys(pack.channels).length, 24);
assert.equal(Object.keys(pack.sliders).filter((k) => k.startsWith("head.")).length, 37);
assert.equal(Object.keys(pack.sliders).filter((k) => k.startsWith("expr.")).length, 24);

// 1. Wolf E1 exception parity
const evWolf = headExpr.evaluateExpressions({ "expr.master.sad": 100 }, {}, {}, "wolf", pack);
assert.ok(Math.abs(evWolf.fineSliders["expr.brow.inner_raise"] - 32.5) < 1e-6);

// 2. Orc brow.scowl + brow.lower baseline clamp + whisker 0.0
const evOrc = headExpr.evaluateExpressions(
  { "expr.master.angry": 100, "expr.master.happy": 50 },
  {},
  { "head.brow.scowl": 35 },
  "orc",
  pack
);
assert.equal(evOrc.fineSliders["expr.muzzle.whisker_pad"], undefined);
assert.ok(Math.abs(evOrc.fineSliders["expr.brow.lower"] - 65) < 1e-6);
assert.ok(evOrc.warnings.length > 0);

// 3. Cat flehmen remap & jaw-lip fade
const evCat = headExpr.evaluateExpressions({}, { "expr.lip.lift": 100 }, {}, "cat", pack);
assert.equal(evCat.flehmenBlend, 1);
assert.ok(Math.abs(evCat.fineSliders["expr.jaw.open"] - 15) < 1e-6);
assert.ok(Math.abs(evCat.fineSliders["expr.lid.tighten"] - 10) < 1e-6);

const evJaw = headExpr.evaluateExpressions({}, { "expr.jaw.open": 100, "expr.lip.tighten": 80 }, {}, "neutral", pack);
assert.equal(evJaw.fineSliders["expr.lip.tighten"], undefined);

// 4. Bind-pose deformation via applySliderVector + rigid poses produces real displacement without mutating pack
const bindBefore = pack.meshes.TissueHead.positions.slice(0, 30);
const res = headExpr.evaluateHeadPack(pack, { "head.brow.projection": 100 }, evOrc.fineSliders);
assert.deepEqual(pack.meshes.TissueHead.positions.slice(0, 30), bindBefore, "bind pose mutated!");

let maxDisp = 0;
for (let i = 0; i < res.meshes.TissueHead.positions.length; i += 3) {
  const dx = res.meshes.TissueHead.positions[i] - pack.meshes.TissueHead.positions[i];
  const dy = res.meshes.TissueHead.positions[i + 1] - pack.meshes.TissueHead.positions[i + 1];
  const dz = res.meshes.TissueHead.positions[i + 2] - pack.meshes.TissueHead.positions[i + 2];
  maxDisp = Math.max(maxDisp, Math.hypot(dx, dy, dz));
}
assert.ok(maxDisp > 0.01, `expected measurable TissueHead deformation, got ${maxDisp}`);

// Also verify rigid jaw pose moves Jaw vertices
const jawRes = headExpr.evaluateHeadPack(pack, {}, { "expr.jaw.open": 100 });
let maxJawDisp = 0;
for (let i = 0; i < jawRes.meshes.Jaw.positions.length; i += 3) {
  const dx = jawRes.meshes.Jaw.positions[i] - pack.meshes.Jaw.positions[i];
  const dy = jawRes.meshes.Jaw.positions[i + 1] - pack.meshes.Jaw.positions[i + 1];
  const dz = jawRes.meshes.Jaw.positions[i + 2] - pack.meshes.Jaw.positions[i + 2];
  maxJawDisp = Math.max(maxJawDisp, Math.hypot(dx, dy, dz));
}
assert.ok(maxJawDisp > 0.05, `expected measurable Jaw open rotation, got ${maxJawDisp}`);

console.log("PASS: test_expressions_js.mjs (maxTissueDisp=%s, maxJawDisp=%s)", maxDisp.toFixed(4), maxJawDisp.toFixed(4));
