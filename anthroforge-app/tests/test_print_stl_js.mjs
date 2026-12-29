/**
 * Offline Manifold WASM + Babylon.STLExport print STL test suite.
 * Verifies:
 * 1. createWeldedLoftMesh with capEnds: true closes both start and end boundaries (0 open edges).
 * 2. AFPrintSTL caps uncapped loft/ribbon meshes, strips helpers, unions via Manifold WASM,
 *    scales to 30 mm / 34 mm / wearable mm, supports separate pedestal STL, logs strength pass,
 *    and produces valid binary STL bytes via BABYLON.STLExport.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { pathToFileURL } from 'node:url';
import test from 'node:test';

const REPO_ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..', '..');
const V2_LIB = path.join(REPO_ROOT, 'anthroforge-v2', 'lib');
const MINIAPP_DIR = path.join(REPO_ROOT, 'anthroforge-app', 'telegram-miniapp');

function loadBabylonAndLibs() {
  const ctx = {
    console,
    Math,
    Float32Array,
    Float64Array,
    Int32Array,
    Uint32Array,
    Uint16Array,
    Uint8Array,
    Int8Array,
    ArrayBuffer,
    DataView,
    Map,
    Set,
    Blob: globalThis.Blob,
    URL: globalThis.URL,
    setTimeout,
    clearTimeout,
    performance: globalThis.performance,
    navigator: { userAgent: 'node' },
    addEventListener: () => {},
    removeEventListener: () => {},
    document: {
      createElement: () => ({ getContext: () => null, style: {} }),
      addEventListener: () => {},
      removeEventListener: () => {},
    },
  };
  ctx.window = ctx;
  ctx.self = ctx;
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(V2_LIB, 'babylon.js'), 'utf8'), ctx);
  vm.runInContext(fs.readFileSync(path.join(V2_LIB, 'babylonjs.serializers.min.js'), 'utf8'), ctx);
  vm.runInContext(fs.readFileSync(path.join(MINIAPP_DIR, 'sculpt.js'), 'utf8'), ctx);
  vm.runInContext(fs.readFileSync(path.join(V2_LIB, 'print_stl.js'), 'utf8'), ctx);
  return ctx;
}

function makeRing(BABYLON, y, r, steps = 16) {
  const ring = [];
  for (let i = 0; i < steps; i++) {
    const t = (i / steps) * Math.PI * 2;
    ring.push(new BABYLON.Vector3(Math.cos(t) * r, y, Math.sin(t) * r));
  }
  return ring;
}

test('AFPrintSTL offline Manifold WASM union, capping, scaling, separate base, and binary STL', async () => {
  const ctx = loadBabylonAndLibs();
  const { BABYLON, AFSculpt, AFPrintSTL } = ctx;
  assert.ok(BABYLON.STLExport, 'BABYLON.STLExport must be loaded from babylonjs.serializers.min.js');

  const manifoldUrl = pathToFileURL(path.join(V2_LIB, 'manifold.js')).href;
  const { default: Module } = await import(manifoldUrl);
  const wasm = await Module();
  wasm.setup();

  const engine = new BABYLON.NullEngine();
  const scene = new BABYLON.Scene(engine);

  // 1. Verify capEnds: true closes limb/tail tubes into watertight volumes
  const limbRings = [
    makeRing(BABYLON, 0.0, 0.08),
    makeRing(BABYLON, 0.25, 0.09),
    makeRing(BABYLON, 0.5, 0.07),
  ];
  const cappedLimb = AFSculpt.createWeldedLoftMesh(BABYLON, scene, 'upperArmLoft_L', limbRings, null, {
    smoothPasses: 0,
    capEnds: true,
  });
  const limbAudit = AFPrintSTL.auditTopology(
    new Float64Array(cappedLimb.getVerticesData(BABYLON.VertexBuffer.PositionKind)),
    new Uint32Array(cappedLimb.getIndices()),
  );
  assert.equal(limbAudit.openBoundaryEdges, 0, 'capEnds: true tube must have 0 open boundary edges');
  assert.equal(limbAudit.nonManifoldEdges, 0, 'capEnds: true tube must have 0 non-manifold edges');
  assert.equal(limbAudit.components, 1, 'capEnds: true tube must be 1 closed component');

  // 2. Build a multi-part avatar with uncapped lofts + capped limb + overlapping head + helper meshes
  const torsoRings = [
    makeRing(BABYLON, 0.0, 0.20),
    makeRing(BABYLON, 0.45, 0.22),
    makeRing(BABYLON, 0.90, 0.19),
  ];
  const torso = AFSculpt.createWeldedLoftMesh(BABYLON, scene, 'torsoLoft', torsoRings, null, {
    smoothPasses: 0,
    capEnds: false, // intentionally uncapped — AFPrintSTL must cap it!
  });
  const head = BABYLON.MeshBuilder.CreateSphere('headSphere', { diameter: 0.36, segments: 12 }, scene);
  head.position.set(0, 1.02, 0);
  const helper = BABYLON.MeshBuilder.CreateSphere('joint_Head', { diameter: 0.05 }, scene);
  helper.position.set(0, 2.5, 0); // far away — would ruin height if not stripped!

  // 3. Export 30 mm miniature with fused 25.4 mm base
  const res30 = await AFPrintSTL.buildAvatarSTL(BABYLON, scene, [torso, cappedLimb, head, helper], {
    profile: 'miniature_30mm',
    baseMode: 'fused',
    strengthPass: false,
    wasm,
    fileName: 'test_mini_30mm',
  });
  assert.equal(res30.qa.manifold, true, '30mm fused STL must be manifold');
  assert.equal(res30.qa.components, 1, '30mm fused STL must be 1 solid component');
  assert.equal(res30.qa.openBoundaryEdges, 0, '0 open boundary edges');
  assert.equal(res30.qa.nonManifoldEdges, 0, '0 non-manifold edges');
  assert.ok(res30.qa.volumeMm3 > 0, 'positive volume');
  assert.ok(Math.abs(res30.qa.characterHeightMm - 30.0) <= 0.1, 'character height within 0.1 mm of 30 mm');
  assert.ok(Math.abs(res30.qa.dimensionsMm[0] - 25.4) <= 0.1, 'fused 25.4 mm base width');
  assert.equal(res30.qa.fusedPartCount, 3, 'helper joint_Head must be stripped');
  assert.equal(res30.qa.strengthPassApplied, false, 'no silent strength pass');
  // Validate binary STL byte length: 84 + 50 * triangleCount
  const dv = new DataView(res30.stlBytes.buffer, res30.stlBytes.byteOffset, res30.stlBytes.byteLength);
  const triCountHeader = dv.getUint32(80, true);
  assert.equal(triCountHeader, res30.qa.triangleCount, 'binary STL header tri count matches QA');
  assert.equal(res30.stlBytes.byteLength, 84 + triCountHeader * 50, 'binary STL byte length exact');

  // 4. Export 34 mm miniature with separate pedestal STL
  const resSep = await AFPrintSTL.buildAvatarSTL(BABYLON, scene, [torso, cappedLimb, head, helper], {
    profile: 'miniature_34mm',
    baseMode: 'separate',
    wasm,
    fileName: 'test_mini_34mm',
  });
  assert.equal(resSep.qa.manifold, true);
  assert.equal(resSep.qa.components, 1);
  assert.ok(Math.abs(resSep.qa.dimensionsMm[2] - 34.0) <= 0.1, 'separate-base 34 mm character height');
  assert.ok(resSep.baseStlBytes && resSep.baseStlBytes.byteLength > 84, 'separate base STL bytes generated');
  assert.equal(resSep.qa.baseQa.manifold, true, 'separate base STL is manifold');
  assert.ok(Math.abs(resSep.qa.baseQa.dimensionsMm[0] - 25.4) <= 0.1, 'separate base is 25.4 mm');

  scene.dispose();
  engine.dispose();
});
