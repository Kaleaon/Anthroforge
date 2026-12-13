import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_ROOT = path.resolve(__dirname, '..');

const AFCouplings = require(path.join(APP_ROOT, 'telegram-miniapp', 'couplings.js'));
const AFShareCode = require(path.join(APP_ROOT, 'telegram-miniapp', 'sharecode.js'));
const AFPresets = require(path.join(APP_ROOT, 'telegram-miniapp', 'presets.js'));
const bundle = JSON.parse(
  fs.readFileSync(path.join(APP_ROOT, 'telegram-miniapp', 'packs', 'library_bundle.json'), 'utf8')
);

// Ask Python Core to evaluate every preset in library/presets/INDEX.json plus adversarial vectors
const pyJson = execFileSync(
  'python3',
  [
    '-c',
    `
import json, sys
from pathlib import Path
sys.path.insert(0, ${JSON.stringify(APP_ROOT)})
from core.build import Library
from core.character import Character
from core.sliders import evaluate_effective_vector

lib = Library.load(Path(${JSON.stringify(APP_ROOT)}) / "library")
idx = json.loads((Path(${JSON.stringify(APP_ROOT)}) / "library" / "presets" / "INDEX.json").read_text())
out = {"presets": {}, "vectors": {}}
for row in idx["presets"]:
    ch = Character.load(Path(${JSON.stringify(APP_ROOT)}) / "library" / "presets" / row["file"])
    eff = ch.effective_sliders(lib.sliders, lib.couplings)
    out["presets"][row["id"]] = {
        "raw": ch.sliders,
        "effective": eff.sliders,
        "derived": eff.derived,
        "warnings": [w.message for w in eff.warnings],
    }

vectors = {
    "dial_and_power_belly": {
        "body.archetype.muscle_bear": 0.85,
        "body.muscle.definition": 0.9,
        "body.muscle.pec_mass": 0.75,
        "body.distribution. gynoid_android": 0.0,
    },
    "clamp_and_advisory": {
        "body.build.muscle": 0.25,
        "body.belly.protrusion": 1.35,
        "body.chest.breadth": 0.1,
        "body.tissue.overall": 0.8,
        "body.distribution.profile": -0.75,
        "body.muscle.abs_depth": 0.8,
    },
    "negative_sag_and_lean": {
        "body.build.muscle": 0.7,
        "body.belly.protrusion": -0.25,
        "body.himbo.lean": 0.65,
        "body.himbo.arms_traps": 0.5,
        "body.himbo.legs_glutes": 0.8,
    },
}
# Remove unknown test key before evaluating in Python
del vectors["dial_and_power_belly"]["body.distribution. gynoid_android"]
for name, raw in vectors.items():
    eff = evaluate_effective_vector(lib.sliders, lib.couplings, raw)
    out["vectors"][name] = {
        "raw": raw,
        "effective": eff.sliders,
        "derived": eff.derived,
        "warnings": [w.message for w in eff.warnings],
    }
print(json.dumps(out))
`
  ],
  { encoding: 'utf8', env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } }
);

const pyRef = JSON.parse(pyJson);

function assertMapClose(actual, expected, label, tol = 1e-9) {
  const aKeys = Object.keys(actual).sort();
  const eKeys = Object.keys(expected).sort();
  assert.deepEqual(aKeys, eKeys, `${label}: key mismatch`);
  for (const k of eKeys) {
    const diff = Math.abs(actual[k] - expected[k]);
    assert.ok(
      diff <= tol,
      `${label}[${k}]: JS=${actual[k]} vs Python=${expected[k]} (diff=${diff})`
    );
  }
}

// 1. Verify all 15 canonical presets in presets.js decode and match Python Core to 1e-9
assert.equal(AFPresets.presets.length, 15, 'expected 15 canonical presets in presets.js');
for (const p of AFPresets.presets) {
  const decoded = await AFShareCode.decodeShareCode(p.share_code);
  const jsEff = AFCouplings.evaluateEffectiveVector(bundle.sliders, bundle.couplings, decoded.sliders || {});
  const pyEff = pyRef.presets[p.id];
  assert.ok(pyEff, `missing Python reference for preset ${p.id}`);
  assertMapClose(jsEff.sliders, pyEff.effective, `canonical6:${p.id}:sliders`);
  assertMapClose(jsEff.derived, pyEff.derived, `canonical6:${p.id}:derived`);
  assert.deepEqual(
    jsEff.warnings.map((w) => w.message).slice().sort(),
    pyEff.warnings.slice().sort(),
    `canonical6:${p.id}:warnings`
  );
}

// 2. Verify all 15 presets in library_bundle.json match Python Core to 1e-9
assert.equal(bundle.presets.length, 15, 'expected 15 presets in library_bundle');
for (const p of bundle.presets) {
  const jsEff = AFCouplings.evaluateEffectiveVector(bundle.sliders, bundle.couplings, p.sliders);
  const pyEff = pyRef.presets[p.id];
  assertMapClose(jsEff.sliders, pyEff.effective, `bundlePreset:${p.id}:sliders`);
  assertMapClose(jsEff.derived, pyEff.derived, `bundlePreset:${p.id}:derived`);
  assert.deepEqual(
    jsEff.warnings.map((w) => w.message).slice().sort(),
    pyEff.warnings.slice().sort(),
    `bundlePreset:${p.id}:warnings`
  );
}

// 3. Verify synthetic edge vectors (clamping, advisories, negative sag, dial expansion)
for (const [vName, pyEff] of Object.entries(pyRef.vectors)) {
  const jsEff = AFCouplings.evaluateEffectiveVector(bundle.sliders, bundle.couplings, pyEff.raw);
  assertMapClose(jsEff.sliders, pyEff.effective, `vector:${vName}:sliders`);
  assertMapClose(jsEff.derived, pyEff.derived, `vector:${vName}:derived`);
  assert.deepEqual(
    jsEff.warnings.map((w) => w.message).slice().sort(),
    pyEff.warnings.slice().sort(),
    `vector:${vName}:warnings`
  );
}

// 4. Verify LIN + SAG morph influence calculation (including negative w and contact variant)
const hm08Meta = bundle.bases.bodies.makehuman_hm08.morph_targets;
const infPos = AFCouplings.computeMorphTargetInfluences(
  { 'body.belly.protrusion': 0.5, 'body.build.muscle': 0.8 },
  hm08Meta
);
assert.ok(Math.abs(infPos['body.belly.protrusion__LIN'] - 0.5) < 1e-12);
assert.ok(Math.abs(infPos['body.belly.protrusion__SAG'] - 0.25) < 1e-12);
assert.ok(Math.abs(infPos['body.build.muscle'] - 0.8) < 1e-12);

const infNeg = AFCouplings.computeMorphTargetInfluences(
  { 'body.belly.protrusion': -0.5 },
  hm08Meta,
  { bellyVariant: 'contact' }
);
assert.equal(infNeg['body.belly.protrusion__LIN'], 0.0);
assert.ok(Math.abs(infNeg['body.belly.protrusion__contact__LIN'] - (-0.5)) < 1e-12);
assert.ok(Math.abs(infNeg['body.belly.protrusion__SAG'] - (-0.25)) < 1e-12);

console.log('PASS test_couplings_js.mjs: 6 canonical presets + 15 library presets + edge vectors match Python to <= 1e-9');
