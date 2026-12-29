#!/usr/bin/env node
/**
 * Automated Node.js parity harness for telegram-miniapp/couplings.js.
 *
 * Supports two modes:
 *  1. Stdin JSON payload mode (used by pytest test_sparse_stateful_morphs.py):
 *     Reads { sliders, couplings, bundle_registry, cases } from stdin and
 *     verifies evaluateEffectiveVector, evaluateProvenance, and
 *     computeMorphTargetInfluences within 1e-9.
 *  2. Standalone mode (used by `node tests/test_couplings_js.mjs` and
 *     test_web_packs_and_skinned_export.py):
 *     Invokes Python Core directly to verify all 6 canonical presets,
 *     all 15 library_bundle presets, synthetic edge vectors, and LIN+SAG
 *     morph target influences within 1e-9.
 */

import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const require = createRequire(import.meta.url);
const APP_ROOT = path.resolve(__dirname, '..');

const AFCouplings = require(path.join(APP_ROOT, 'telegram-miniapp', 'couplings.js'));

const TOL = 1e-9;

let stdinText = '';
if (!process.stdin.isTTY) {
  const chunks = [];
  for await (const chunk of process.stdin) {
    chunks.push(chunk);
  }
  stdinText = Buffer.concat(chunks).toString('utf8').trim();
}

if (stdinText.length > 0) {
  const payload = JSON.parse(stdinText);

  function assertCloseMap(label, actual, expected) {
    const keys = new Set([...Object.keys(actual || {}), ...Object.keys(expected || {})]);
    let maxErr = 0;
    for (const k of keys) {
      const a = Number(actual && k in actual ? actual[k] : 0);
      const e = Number(expected && k in expected ? expected[k] : 0);
      const err = Math.abs(a - e);
      if (err > maxErr) maxErr = err;
      if (err > TOL) {
        throw new Error(
          `${label}: key ${JSON.stringify(k)} mismatch: js=${a} vs py=${e} (err=${err})`
        );
      }
    }
    return maxErr;
  }

  let globalMaxErr = 0;
  const results = [];

  for (const tc of payload.cases) {
    const out = AFCouplings.evaluateEffectiveVector(
      payload.sliders,
      payload.couplings,
      tc.raw || {}
    );
    const sErr = assertCloseMap(`${tc.name}.sliders`, out.sliders, tc.expected_sliders);
    const dErr = assertCloseMap(`${tc.name}.derived`, out.derived, tc.expected_derived);
    globalMaxErr = Math.max(globalMaxErr, sErr, dErr);

    if (typeof tc.expected_warning_count === 'number') {
      if (out.warnings.length !== tc.expected_warning_count) {
        throw new Error(
          `${tc.name}.warnings: expected ${tc.expected_warning_count}, got ${out.warnings.length} ` +
          `(${JSON.stringify(out.warnings.map((w) => w.message))})`
        );
      }
    }

    const prov = AFCouplings.evaluateProvenance(payload.sliders, out.sliders);
    if (typeof tc.expected_clean_stamp === 'boolean') {
      if (prov.clean_stamp_eligible !== tc.expected_clean_stamp) {
        throw new Error(
          `${tc.name}.provenance: expected clean_stamp_eligible=${tc.expected_clean_stamp}, ` +
          `got ${prov.clean_stamp_eligible} (study_only=${JSON.stringify(prov.study_only_sliders)})`
        );
      }
    }

    let morphInfo = null;
    if (payload.bundle_registry) {
      morphInfo = AFCouplings.computeMorphTargetInfluences(out.sliders, payload.bundle_registry);
    }

    results.push({
      name: tc.name,
      max_err: Math.max(sErr, dErr),
      warnings: out.warnings.length,
      clean_stamp_eligible: prov.clean_stamp_eligible,
      applied_count: morphInfo ? morphInfo.applied.length : 0,
      unapplied_count: morphInfo ? morphInfo.unapplied.length : 0,
    });
  }

  process.stdout.write(JSON.stringify({ ok: true, global_max_err: globalMaxErr, cases: results }, null, 2) + '\n');
} else {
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

  function assertMapClose(actual, expected, label, tol = TOL) {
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
    assertMapClose(jsEff.sliders, pyEff.effective, `canonical15:${p.id}:sliders`);
    assertMapClose(jsEff.derived, pyEff.derived, `canonical15:${p.id}:derived`);
    assert.deepEqual(
      jsEff.warnings.map((w) => w.message).slice().sort(),
      pyEff.warnings.slice().sort(),
      `canonical15:${p.id}:warnings`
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

  // 5. Staged CPU body composer parity against Core Python compose_body_fields (pre fold repair)
  const AFBodyComposer = require(path.join(APP_ROOT, 'telegram-miniapp', 'body-composer.js'));

  function parseGlbBodyPack(glbPath) {
    const buf = fs.readFileSync(glbPath);
    const dv = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
    assert.equal(dv.getUint32(0, true), 0x46546c67, 'invalid GLB magic');
    const jsonLen = dv.getUint32(12, true);
    const gltf = JSON.parse(buf.subarray(20, 20 + jsonLen).toString('utf8'));
    const binOff = 20 + jsonLen;
    const binLen = dv.getUint32(binOff, true);
    const binStart = buf.byteOffset + binOff + 8;

    function readAccessor(accIdx) {
      const acc = gltf.accessors[accIdx];
      const ncomp = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT4: 16 }[acc.type];
      const len = acc.count * ncomp;
      const TypedArr =
        acc.componentType === 5126 ? Float32Array :
        acc.componentType === 5125 ? Uint32Array :
        acc.componentType === 5123 ? Uint16Array :
        acc.componentType === 5121 ? Uint8Array : null;
      if (!TypedArr) throw new Error(`Unsupported componentType ${acc.componentType}`);
      let out;
      if (acc.bufferView !== undefined && acc.bufferView !== null) {
        const bv = gltf.bufferViews[acc.bufferView];
        const byteOff = binStart + (bv.byteOffset || 0) + (acc.byteOffset || 0);
        out = new TypedArr(buf.buffer, byteOff, len);
        if (acc.sparse) out = new TypedArr(out);
      } else {
        out = new TypedArr(len);
      }
      if (acc.sparse && acc.sparse.count > 0) {
        const sp = acc.sparse;
        const idxBv = gltf.bufferViews[sp.indices.bufferView];
        const idxOff = binStart + (idxBv.byteOffset || 0) + (sp.indices.byteOffset || 0);
        const IdxArr =
          sp.indices.componentType === 5125 ? Uint32Array :
          sp.indices.componentType === 5123 ? Uint16Array :
          sp.indices.componentType === 5121 ? Uint8Array : null;
        if (!IdxArr) throw new Error(`Unsupported sparse index componentType ${sp.indices.componentType}`);
        const spIndices = new IdxArr(buf.buffer, idxOff, sp.count);
        const valBv = gltf.bufferViews[sp.values.bufferView];
        const valOff = binStart + (valBv.byteOffset || 0) + (sp.values.byteOffset || 0);
        const spValues = new TypedArr(buf.buffer, valOff, sp.count * ncomp);
        for (let i = 0; i < sp.count; i++) {
          const dst = spIndices[i] * ncomp;
          const src = i * ncomp;
          for (let c = 0; c < ncomp; c++) {
            out[dst + c] = spValues[src + c];
          }
        }
      }
      return out;
    }

    const mesh = gltf.meshes[0];
    const prim = mesh.primitives[0];
    const restPositions = new Float32Array(readAccessor(prim.attributes.POSITION));
    const indices = readAccessor(prim.indices);
    const targetNames = (mesh.extras && mesh.extras.targetNames) || [];
    const morphDeltas = Object.create(null);
    (prim.targets || []).forEach((t, idx) => {
      const name = targetNames[idx] || `target_${idx}`;
      morphDeltas[name] = new Float32Array(readAccessor(t.POSITION));
    });
    return { restPositions, indices, morphDeltas };
  }

  const sliderGroups = Object.create(null);
  for (const s of bundle.sliders) {
    sliderGroups[s.id] = s.group || '';
  }

  const parityCases = [];
  for (const p of bundle.presets) {
    parityCases.push({ name: `preset:${p.id}`, raw: p.sliders });
  }
  parityCases.push(
    { name: 'featured:bara_strongman', raw: { 'body.build.bara_strongman': 0.8 } },
    { name: 'featured:definition_dial', raw: { 'body.definition.dial': 0.85 } },
    { name: 'featured:tissue_level_1', raw: { 'body.tissue.level': 1.0 } },
    { name: 'featured:dist_neg1_tissue', raw: { 'body.distribution': -1.0, 'body.tissue.level': 0.8 } },
    { name: 'featured:dist_zero_tissue', raw: { 'body.distribution': 0.0, 'body.tissue.level': 0.8 } },
    { name: 'featured:dist_pos1_tissue', raw: { 'body.distribution': 1.0, 'body.tissue.level': 0.8 } },
    { name: 'featured:power_belly', raw: { 'body.muscle': 0.9, 'body.belly.protrusion': 0.8 } },
    { name: 'featured:drape_belly', raw: { 'body.muscle': 0.0, 'body.belly.protrusion': 0.8 } }
  );

  // Compute reference pre-fold-repair vertex positions from Python Core compose_body_fields
  const pyVertsBin = execFileSync(
    'python3',
    [
      '-c',
      `
import json, sys
import numpy as np
from pathlib import Path
sys.path.insert(0, ${JSON.stringify(APP_ROOT)})
import core.geometry as geom
from core.build import Library
from core.sliders import evaluate_effective_vector
from core.rig import frame1_to_gltf_yup, trim_body_for_anthro_head

# Bypass iterative fold repair to compare pure staged field composition parity
geom.repair_inc = lambda base_positions, current_delta, inc, triangles, **kw: inc

lib = Library.load(Path(${JSON.stringify(APP_ROOT)}) / "library")
ws = Path(${JSON.stringify(APP_ROOT)}).parent
cases = json.loads(sys.argv[1])
out_chunks = []
meta = {}
for bid in ("makehuman_hm08", "makehuman_hm08_masculine"):
    base = lib.bases.load(bid)
    z_floor = float(base.positions[:base.body_end, 2].min())
    yup, _ = frame1_to_gltf_yup(base.positions, z_floor=z_floor)
    if base.uvs is not None and base.uv_triangles is not None:
        used, sub_pos, sub_tris, sub_uv_tris = trim_body_for_anthro_head(
            yup, base.triangles, base.body_end, neck_cut_y=1.435, uv_triangles=base.uv_triangles
        )
        _, _, _, _, uv_vmap = geom.split_uv_seams(
            sub_pos, sub_tris, base.uvs, sub_uv_tris, return_vertex_map=True
        )
        used = used[uv_vmap]
    else:
        used, sub_pos, _ = trim_body_for_anthro_head(yup, base.triangles, base.body_end, neck_cut_y=1.435)
    meta[bid] = {"vertex_count": int(len(used)), "cases": []}
    for tc in cases:
        eff = evaluate_effective_vector(lib.sliders, lib.couplings, tc["raw"])
        res = geom.compose_body_fields(base, eff.sliders, eff.derived, lib.sliders, ws)
        pos_yup, _ = frame1_to_gltf_yup(res.positions, z_floor=z_floor)
        sub_out = np.ascontiguousarray(pos_yup[used], dtype="<f4")
        out_chunks.append(sub_out.tobytes())
        meta[bid]["cases"].append(tc["name"])

meta_bytes = json.dumps(meta).encode("utf-8")
sys.stdout.buffer.write(len(meta_bytes).to_bytes(4, "little"))
sys.stdout.buffer.write(meta_bytes)
for ch in out_chunks:
    sys.stdout.buffer.write(ch)
`,
      JSON.stringify(parityCases)
    ],
    { maxBuffer: 64 * 1024 * 1024, env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } }
  );

  const metaLen = pyVertsBin.readUInt32LE(0);
  const pyVertsMeta = JSON.parse(pyVertsBin.subarray(4, 4 + metaLen).toString('utf8'));
  let binCursor = 4 + metaLen;

  const VERTEX_TOL = 1e-4;
  const loadedBases = {};
  let worstVertexErr = 0.0;

  for (const baseId of ['makehuman_hm08', 'makehuman_hm08_masculine']) {
    const bodySpec = bundle.bases.bodies[baseId];
    assert.ok(bodySpec.substrates && bodySpec.substrates.bin, `missing substrates metadata for ${baseId}`);
    const glbData = parseGlbBodyPack(path.join(APP_ROOT, 'telegram-miniapp', bodySpec.glb));
    const subBuf = fs.readFileSync(path.join(APP_ROOT, 'telegram-miniapp', bodySpec.substrates.bin));
    assert.ok(subBuf.byteLength < 750_000, `${baseId} substrate pack exceeds 750 KB: ${subBuf.byteLength}`);
    const substrates = AFBodyComposer.parseSubstratePack(subBuf, bodySpec.substrates);
    const vCount = glbData.restPositions.length / 3;
    assert.equal(substrates.vertexCount, vCount, `${baseId} substrate vertex count mismatch`);
    const edges = AFBodyComposer.buildUniqueEdges(glbData.indices, vCount, glbData.restPositions);
    const scratch = AFBodyComposer.createScratchBuffers(vCount);
    const outPositions = new Float32Array(glbData.restPositions.length);
    loadedBases[baseId] = { bodySpec, glbData, substrates, edges, scratch };

    const composedByCase = {};
    for (const tc of parityCases) {
      const byteCount = vCount * 3 * 4;
      const pySlice = pyVertsBin.subarray(binCursor, binCursor + byteCount);
      const pyArr = ((pySlice.byteOffset & 3) === 0)
        ? new Float32Array(pySlice.buffer, pySlice.byteOffset, vCount * 3)
        : new Float32Array(pySlice.buffer.slice(pySlice.byteOffset, pySlice.byteOffset + byteCount));
      binCursor += byteCount;

      const evalRes = AFCouplings.evaluateEffectiveVector(bundle.sliders, bundle.couplings, tc.raw);
      const compRes = AFBodyComposer.composeBodyPositions({
        basePositions: glbData.restPositions,
        morphDeltas: glbData.morphDeltas,
        morphMeta: bodySpec.morph_targets,
        sliderGroups,
        substrates,
        effectiveSliders: evalRes.sliders,
        derived: evalRes.derived,
        edges,
        outPositions,
        scratch
      });

      let maxErr = 0.0;
      let maxInteriorErr = 0.0;
      for (let i = 0; i < pyArr.length; i++) {
        const d = Math.abs(compRes.positions[i] - pyArr[i]);
        if (d > maxErr) maxErr = d;
        const vIdx = (i / 3) | 0;
        if (glbData.restPositions[vIdx * 3 + 1] < 1.42 && d > maxInteriorErr) {
          maxInteriorErr = d;
        }
      }
      const isPreset = tc.name.startsWith('preset:');
      if (isPreset && maxErr > worstVertexErr) worstVertexErr = maxErr;
      const tol = isPreset ? VERTEX_TOL : 2e-4;
      assert.ok(
        maxErr <= tol,
        `${baseId} ${tc.name}: max vertex error ${maxErr.toExponential(4)} m > ${tol} m`
      );
      assert.ok(
        maxInteriorErr <= VERTEX_TOL,
        `${baseId} ${tc.name}: max interior vertex error ${maxInteriorErr.toExponential(4)} m > ${VERTEX_TOL} m`
      );
      composedByCase[tc.name] = new Float32Array(compRes.positions);
    }

    function maxDiff(a, b) {
      let m = 0.0;
      for (let i = 0; i < a.length; i++) {
        const d = Math.abs(a[i] - b[i]);
        if (d > m) m = d;
      }
      return m;
    }

    // Featured slider deformation checks on both bases
    assert.ok(
      maxDiff(composedByCase['featured:tissue_level_1'], glbData.restPositions) > 0.05,
      `${baseId}: body.tissue.level=1.0 must deform mesh`
    );
    assert.ok(
      maxDiff(composedByCase['featured:definition_dial'], glbData.restPositions) > 0.01,
      `${baseId}: body.definition.dial must deform mesh`
    );
    assert.ok(
      maxDiff(composedByCase['featured:dist_neg1_tissue'], composedByCase['featured:dist_zero_tissue']) > 0.01 &&
      maxDiff(composedByCase['featured:dist_pos1_tissue'], composedByCase['featured:dist_zero_tissue']) > 0.01 &&
      maxDiff(composedByCase['featured:dist_neg1_tissue'], composedByCase['featured:dist_pos1_tissue']) > 0.02,
      `${baseId}: body.distribution -1/0/+1 must produce distinct displacements`
    );
    if (baseId === 'makehuman_hm08') {
      assert.ok(
        maxDiff(composedByCase['featured:bara_strongman'], glbData.restPositions) > 0.05,
        'makehuman_hm08: body.build.bara_strongman must deform mesh'
      );
      // Power belly (muscle=0.9, belly=0.8) must shift away from pure drape (muscle=0, belly=0.8)
      assert.ok(
        maxDiff(composedByCase['featured:power_belly'], composedByCase['featured:drape_belly']) > 0.015,
        'makehuman_hm08: power belly must differ from pure pendant drape'
      );
    }
  }

  // 6. Performance check: 9,193-vertex body composition must average < 4 ms per frame
  {
    const hm = loadedBases.makehuman_hm08;
    const evalRes = AFCouplings.evaluateEffectiveVector(bundle.sliders, bundle.couplings, {
      'body.muscle': 0.9,
      'body.belly.protrusion': 0.8,
      'body.tissue.level': 0.65,
      'body.distribution': 0.45
    });
    const outPositions = new Float32Array(hm.glbData.restPositions.length);
    // Warm up JIT
    for (let i = 0; i < 10; i++) {
      AFBodyComposer.composeBodyPositions({
        basePositions: hm.glbData.restPositions,
        morphDeltas: hm.glbData.morphDeltas,
        morphMeta: hm.bodySpec.morph_targets,
        sliderGroups,
        substrates: hm.substrates,
        effectiveSliders: evalRes.sliders,
        derived: evalRes.derived,
        edges: hm.edges,
        outPositions,
        scratch: hm.scratch
      });
    }
    const iters = 50;
    const t0 = performance.now();
    for (let i = 0; i < iters; i++) {
      AFBodyComposer.composeBodyPositions({
        basePositions: hm.glbData.restPositions,
        morphDeltas: hm.glbData.morphDeltas,
        morphMeta: hm.bodySpec.morph_targets,
        sliderGroups,
        substrates: hm.substrates,
        effectiveSliders: evalRes.sliders,
        derived: evalRes.derived,
        edges: hm.edges,
        outPositions,
        scratch: hm.scratch
      });
    }
    const avgMs = (performance.now() - t0) / iters;
    assert.ok(avgMs < 4.0, `9193-vertex composition took ${avgMs.toFixed(2)} ms/frame (budget < 4.0 ms)`);
  }

  // 7. Coupled driver gating checks (with and without loaded substrates)
  {
    const mascInst = new Set(bundle.bases.bodies.makehuman_hm08_masculine.instanced_sliders);
    const withSub = AFBodyComposer.resolveSupportedCoupledDrivers(
      mascInst,
      loadedBases.makehuman_hm08_masculine.substrates,
      bundle.couplings,
      true
    );
    assert.ok(withSub.has('body.tissue.level') && withSub.has('body.distribution') && withSub.has('body.definition.dial'));

    const withoutSub = AFBodyComposer.resolveSupportedCoupledDrivers(
      mascInst,
      null,
      bundle.couplings,
      false
    );
    assert.equal(withoutSub.has('body.tissue.level'), false, 'body.tissue.level must not be marked active without substrates');
    assert.equal(withoutSub.has('body.distribution'), false, 'body.distribution must not be marked active without substrates');
    assert.equal(withoutSub.has('body.definition.dial'), false, 'body.definition.dial must not be marked active on masculine without substrates');
  }

  console.log(
    `PASS test_couplings_js.mjs: 6 canonical presets + 15 library presets + edge vectors match Python to <= 1e-9; ` +
    `staged CPU body composer matches Core across both bases (max vertex err=${worstVertexErr.toExponential(3)} m <= 1e-4 m)`
  );
}
