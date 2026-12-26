import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_ROOT = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(APP_ROOT, '..');
const MINIAPP_DIR = path.join(APP_ROOT, 'telegram-miniapp');
const STUDIO_ENGINE_PATH = path.join(MINIAPP_DIR, 'studio-engine.js');
const V2_HTML_PATH = path.join(REPO_ROOT, 'anthroforge-v2', 'anthroforge_3d_pro_v2.html');
const MINIAPP_HTML_PATH = path.join(MINIAPP_DIR, 'index.html');

function makeVec3(x = 0, y = 0, z = 0) {
  return {
    x, y, z,
    set(nx, ny, nz) { this.x = nx; this.y = ny; this.z = nz; return this; },
    setAll(v) { this.x = v; this.y = v; this.z = v; return this; }
  };
}

function makeRigNode(name) {
  return {
    name,
    position: makeVec3(0, 0, 0),
    rotation: makeVec3(0, 0, 0),
    rotationQuaternion: null,
    scaling: makeVec3(1, 1, 1)
  };
}

function makeMorphTargetManager(names) {
  const targets = names.map((name) => ({ name, influence: 0 }));
  return {
    get numTargets() { return targets.length; },
    getTarget(i) { return targets[i]; },
    toMap() {
      const out = {};
      for (const t of targets) out[t.name] = t.influence;
      return out;
    }
  };
}

function loadGlbPositionsAndIndices(glbPath) {
  const buf = fs.readFileSync(glbPath);
  const magic = buf.readUInt32LE(0);
  assert.equal(magic, 0x46546c67, `Invalid GLB magic in ${glbPath}`);
  const jsonLen = buf.readUInt32LE(12);
  const gltf = JSON.parse(buf.slice(20, 20 + jsonLen).toString('utf8'));
  const binOff = 20 + jsonLen;
  const binLen = buf.readUInt32LE(binOff);
  const bin = buf.slice(binOff + 8, binOff + 8 + binLen);

  function readAccessor(idx) {
    const acc = gltf.accessors[idx];
    const bv = gltf.bufferViews[acc.bufferView];
    const off = (bv.byteOffset || 0) + (acc.byteOffset || 0);
    const ncomp = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT4: 16 }[acc.type];
    const count = acc.count * ncomp;
    const bpe = acc.componentType === 5126 ? 4 : acc.componentType === 5125 ? 4 : acc.componentType === 5123 ? 2 : 1;
    const ab = bin.buffer.slice(bin.byteOffset + off, bin.byteOffset + off + count * bpe);
    if (acc.componentType === 5126) return new Float32Array(ab);
    if (acc.componentType === 5125) return new Uint32Array(ab);
    if (acc.componentType === 5123) return new Uint16Array(ab);
    return new Uint8Array(ab);
  }

  const prim = gltf.meshes[0].primitives[0];
  return {
    positions: readAccessor(prim.attributes.POSITION),
    indices: readAccessor(prim.indices)
  };
}

function loadStudioLoaderSandbox() {
  const bundleCode = fs.readFileSync(path.join(MINIAPP_DIR, 'packs', 'library_bundle.js'), 'utf8');
  const couplingsCode = fs.readFileSync(path.join(MINIAPP_DIR, 'couplings.js'), 'utf8');
  const loaderCode = fs.readFileSync(path.join(MINIAPP_DIR, 'studio-loader.js'), 'utf8');

  const sandbox = {
    window: {},
    console,
    Math,
    Number,
    Object,
    Array,
    Set,
    Map,
    Float32Array,
    Uint16Array,
    Uint32Array,
    Promise
  };
  sandbox.globalThis = sandbox;
  sandbox.window = sandbox;
  sandbox.BABYLON = { VertexBuffer: { PositionKind: 'position' } };

  vm.createContext(sandbox);
  vm.runInContext(bundleCode, sandbox);
  vm.runInContext(couplingsCode, sandbox);
  vm.runInContext(loaderCode, sandbox);
  return sandbox;
}

function extractPartCatalogFromEngine(enginePath) {
  const src = fs.readFileSync(enginePath, 'utf8');
  const start = src.indexOf('const PART_CATALOG = [');
  assert.ok(start >= 0, `Could not find PART_CATALOG in ${enginePath}`);
  const end = src.indexOf('];', start);
  assert.ok(end > start, `Could not find end of PART_CATALOG in ${enginePath}`);
  const snippet = src.slice(start, end + 2) + '\nPART_CATALOG;';
  return vm.runInNewContext(snippet);
}

// ---------------------------------------------------------------------------
// 1. Setup loader context with mock head/body meshes and rigNodes
// ---------------------------------------------------------------------------
const sandbox = loadStudioLoaderSandbox();
const loader = sandbox.AFStudioLoader;
const bundle = sandbox.AFLibraryBundle;

const hm08Spec = bundle.bases.bodies.makehuman_hm08;
const bodyTargetNames = [];
for (const spec of Object.values(hm08Spec.morph_targets)) {
  if (spec.lin_target) bodyTargetNames.push(spec.lin_target);
  if (spec.sag_target) bodyTargetNames.push(spec.sag_target);
  if (spec.variants && spec.variants.contact) bodyTargetNames.push(spec.variants.contact);
}
const headTargetNames = bundle.bases.heads.neutral_base_head_v5.instanced_sliders.slice();

const bodyMeshMock = {
  name: 'makehuman_hm08_body',
  metadata: { packCategory: 'body', authoredPack: true },
  morphTargetManager: makeMorphTargetManager(bodyTargetNames)
};
const headMeshMock = {
  name: 'TissueHead',
  metadata: { packCategory: 'head', authoredPack: true },
  morphTargetManager: makeMorphTargetManager(headTargetNames)
};

const rigNodes = {
  Root: makeRigNode('Root'),
  Ear_L: makeRigNode('Ear_L'),
  Ear_R: makeRigNode('Ear_R'),
  Tail_1: makeRigNode('Tail_1'),
  Wing_L1: makeRigNode('Wing_L1'),
  Wing_R1: makeRigNode('Wing_R1')
};

const catalog = extractPartCatalogFromEngine(STUDIO_ENGINE_PATH);
const state = {
  activeSpecies: 'fennec',
  baseBody: 'max',
  adultContentEnabled: false,
  bellyContactVariant: false,
  equipped: {
    head: 'head_fennec',
    ears: 'ears_fennec',
    torso: 'torso_lithe',
    armL: 'arm_paw',
    armR: 'arm_paw',
    legL: 'leg_digitigrade',
    legR: 'leg_digitigrade',
    wings: 'wing_none',
    tail: 'tail_fennec',
    pelvis: 'pelvis_smooth'
  },
  accessories: { cheekTufts: false, chestRuff: true, earTufts: true },
  coreSliders: {},
  bodyslide: { samson: 0, samuel: 0, samael: 0, glutes: 0, traps: 0, meaner: 20 },
  morphs: { height: 1.0, torso: 1.0, shoulders: 1.0, muzzle: 1.0, ears: 1.0, limbs: 1.0, tail: 1.0, wings: 1.0 },
  headShape: { width: 1.0, height: 1.0, muzzleWidth: 1.0, muzzleHeight: 1.0, jawWidth: 1.0, cheek: 1.0, brow: 1.0 }
};

let avatarMeshes = [bodyMeshMock, headMeshMock];
// Bind ctx by calling init with a stubbed fetch/buildAvatar-safe context:
// init() runs alignCanonicalRig, enrichCatalogAndTabs, injectStudioEnhancementPanels (skipped when no DOM),
// syncCanonicalControlsFromState, and returns buildAvatar() which fails gracefully or we catch.
// Instead of fetching GLBs in init(), stub fetch to return a never-resolving or immediate reject caught below.
sandbox.fetch = () => Promise.reject(new Error('offline unit test'));
const initPromise = loader.init({
  state,
  PART_CATALOG: catalog,
  BONE_HIERARCHY: [],
  rigNodes,
  materials: {},
  getAvatarMeshes: () => avatarMeshes,
  setAvatarMeshes: (m) => { avatarMeshes = m; }
});
initPromise.catch(() => {});

// ---------------------------------------------------------------------------
// 2. Test Requirement 1: Head morph species derived from state.equipped.head
// ---------------------------------------------------------------------------
const organicHeads = ['head_fennec', 'head_wolf', 'head_dragon', 'head_gryphon', 'head_leopard'];
const headSignatures = new Map();
// Keep state.activeSpecies intentionally pinned to 'fennec' to prove equipped.head drives morphs
state.activeSpecies = 'fennec';
for (const headId of organicHeads) {
  state.equipped.head = headId;
  loader.applyLiveSliders();
  const influences = headMeshMock.morphTargetManager.toMap();
  const sig = JSON.stringify(Object.entries(influences).map(([k, v]) => [k, Number(v.toFixed(4))]));
  assert.ok(!headSignatures.has(sig), `Duplicate head morph influences for ${headId} and ${headSignatures.get(sig)}`);
  headSignatures.set(sig, headId);
  // All head morph values stay within [-1.0, 1.25]
  for (const [k, v] of Object.entries(influences)) {
    assert.ok(v >= -1.0 && v <= 1.25, `Head morph ${k}=${v} out of [-1.0, 1.25] for ${headId}`);
  }
}
// Verify user headShape adjustments are additive and clamped to [-1.0, 1.25]
state.equipped.head = 'head_dragon';
state.morphs.muzzle = 1.9;
loader.applyLiveSliders();
assert.ok(headMeshMock.morphTargetManager.toMap()['head.muzzle.length'] <= 1.25);
state.morphs.muzzle = 1.0;

// Verify shared studio-engine.js syncs state.activeSpecies when equipping head cards
// and both Studio HTML files load studio-engine.js
const engineSrc = fs.readFileSync(STUDIO_ENGINE_PATH, 'utf8');
assert.ok(
  engineSrc.includes("part.slot === 'head' && part.id.startsWith('head_')") &&
  engineSrc.includes('state.activeSpecies = spKey'),
  'studio-engine.js must sync state.activeSpecies when equipping head cards'
);
for (const htmlPath of [MINIAPP_HTML_PATH, V2_HTML_PATH]) {
  const html = fs.readFileSync(htmlPath, 'utf8');
  assert.ok(
    html.includes('studio-engine.js'),
    `${path.basename(htmlPath)} must load shared studio-engine.js`
  );
}

// ---------------------------------------------------------------------------
// 3. Test Requirement 2: Organic torso morph presets
// ---------------------------------------------------------------------------
const organicTorsos = ['torso_lithe', 'torso_athletic', 'torso_dragon', 'torso_gryphon'];
const torsoSignatures = new Map();
for (const torsoId of organicTorsos) {
  state.equipped.torso = torsoId;
  loader.applyLiveSliders();
  const bodyInfluences = bodyMeshMock.morphTargetManager.toMap();
  const sig = JSON.stringify(Object.entries(bodyInfluences).map(([k, v]) => [k, Number(v.toFixed(4))]));
  assert.ok(!torsoSignatures.has(sig), `Duplicate body morph influences for ${torsoId} and ${torsoSignatures.get(sig)}`);
  torsoSignatures.set(sig, torsoId);
  for (const [k, v] of Object.entries(bodyInfluences)) {
    assert.ok(v >= 0.0 && v <= 1.0 + 1e-6, `Body morph ${k}=${v} out of [0, 1] for ${torsoId}`);
  }
}
// Verify user bodyslide adjustments remain additive and clamped to [0, 1]
state.equipped.torso = 'torso_dragon';
state.bodyslide.samson = 90;
const rawClamped = loader.buildRawCanonicalSliderVector();
assert.equal(rawClamped['body.build.muscle'], 1.0, 'Torso preset + user muscle slider must clamp at 1.0');
state.bodyslide.samson = 0;

// ---------------------------------------------------------------------------
// 4. Test Requirement 3: Non-dragon ear & organic tail scale/pose multipliers
// ---------------------------------------------------------------------------
const organicEars = ['ears_fennec', 'ears_wolf', 'ears_gryphon', 'ears_leopard'];
const earSignatures = new Map();
for (const earId of organicEars) {
  state.equipped.ears = earId;
  loader.applyLiveSliders();
  const sig = JSON.stringify({
    sL: [rigNodes.Ear_L.scaling.x, rigNodes.Ear_L.scaling.y, rigNodes.Ear_L.scaling.z].map((n) => Number(n.toFixed(4))),
    rL: [rigNodes.Ear_L.rotation.x, rigNodes.Ear_L.rotation.y, rigNodes.Ear_L.rotation.z].map((n) => Number(n.toFixed(4))),
    sR: [rigNodes.Ear_R.scaling.x, rigNodes.Ear_R.scaling.y, rigNodes.Ear_R.scaling.z].map((n) => Number(n.toFixed(4))),
    rR: [rigNodes.Ear_R.rotation.x, rigNodes.Ear_R.rotation.y, rigNodes.Ear_R.rotation.z].map((n) => Number(n.toFixed(4)))
  });
  assert.ok(!earSignatures.has(sig), `Duplicate ear transform for ${earId} and ${earSignatures.get(sig)}`);
  earSignatures.set(sig, earId);
}
// Switching to ears_dragon resets Ear_L/Ear_R to neutral scale/rotation
state.equipped.ears = 'ears_dragon';
loader.applyLiveSliders();
assert.deepEqual([rigNodes.Ear_L.scaling.x, rigNodes.Ear_L.scaling.y, rigNodes.Ear_L.scaling.z], [1, 1, 1]);
assert.deepEqual([rigNodes.Ear_L.rotation.x, rigNodes.Ear_L.rotation.y, rigNodes.Ear_L.rotation.z], [0, 0, 0]);

const organicTails = ['tail_fennec', 'tail_wolf', 'tail_leopard'];
const tailSignatures = new Map();
for (const tailId of organicTails) {
  state.equipped.tail = tailId;
  loader.applyLiveSliders();
  const sig = JSON.stringify({
    s: [rigNodes.Tail_1.scaling.x, rigNodes.Tail_1.scaling.y, rigNodes.Tail_1.scaling.z].map((n) => Number(n.toFixed(4))),
    r: [rigNodes.Tail_1.rotation.x, rigNodes.Tail_1.rotation.y, rigNodes.Tail_1.rotation.z].map((n) => Number(n.toFixed(4)))
  });
  assert.ok(!tailSignatures.has(sig), `Duplicate tail transform for ${tailId} and ${tailSignatures.get(sig)}`);
  tailSignatures.set(sig, tailId);
}
// Switching to tail_none resets Tail_1 transform
state.equipped.tail = 'tail_none';
loader.applyLiveSliders();
assert.deepEqual([rigNodes.Tail_1.scaling.x, rigNodes.Tail_1.scaling.y, rigNodes.Tail_1.scaling.z], [1, 1, 1]);
assert.deepEqual([rigNodes.Tail_1.rotation.x, rigNodes.Tail_1.rotation.y, rigNodes.Tail_1.rotation.z], [0, 0, 0]);

// ---------------------------------------------------------------------------
// 5. Test Requirement 4: Honest Authored GLB Pack vs Morph Preset badges
// ---------------------------------------------------------------------------
const expectedMorphPresets = new Set([
  'head_fennec', 'head_wolf', 'head_dragon', 'head_gryphon', 'head_leopard',
  'torso_lithe', 'torso_athletic', 'torso_dragon', 'torso_gryphon',
  'ears_fennec', 'ears_wolf', 'ears_gryphon', 'ears_leopard',
  'tail_fennec', 'tail_wolf', 'tail_leopard'
]);
const expectedAuthoredBadges = new Set([
  'ears_dragon', 'arm_paw', 'arm_muscular', 'leg_digitigrade', 'leg_plantigrade',
  'fur_cheek_tufts', 'fur_chest_ruff', 'fur_ear_tufts'
]);
const byId = new Map(catalog.map((p) => [p.id, p]));
for (const pid of expectedMorphPresets) {
  const part = byId.get(pid);
  assert.ok(part, `Missing catalog part ${pid}`);
  assert.equal(part.badge, 'Morph Preset', `${pid} should be badged 'Morph Preset', got '${part.badge}'`);
  assert.equal(part.morphPreset, true, `${pid}.morphPreset should be true`);
  assert.equal(part.authoredPack, false, `${pid}.authoredPack should be false`);
  assert.equal(part.previewScaffolding, false, `${pid}.previewScaffolding should be false`);
}
for (const pid of expectedAuthoredBadges) {
  const part = byId.get(pid);
  assert.ok(part, `Missing catalog part ${pid}`);
  assert.equal(part.badge, 'Authored GLB Pack', `${pid} should be badged 'Authored GLB Pack', got '${part.badge}'`);
  assert.equal(part.authoredPack, true, `${pid}.authoredPack should be true`);
  assert.equal(part.morphPreset, false, `${pid}.morphPreset should be false`);
}
assert.equal(byId.get('head_protogen').badge, 'Preview Scaffolding');
assert.equal(byId.get('pelvis_smooth').badge, 'SFW Default');

// ---------------------------------------------------------------------------
// 6. Test Requirement 5: Automated geometry checks for foot & thigh masks
// ---------------------------------------------------------------------------
for (const bodyGlb of ['makehuman_hm08_body.glb', 'makehuman_hm08_masculine_body.glb']) {
  const { positions, indices } = loadGlbPositionsAndIndices(path.join(MINIAPP_DIR, 'packs', bodyGlb));

  function makeBodyMesh() {
    let curIndices = Array.from(indices);
    return {
      metadata: {},
      getIndices: () => curIndices,
      setIndices: (next) => { curIndices = Array.from(next); },
      getVerticesData: () => positions
    };
  }

  function countRegions(idxArr) {
    let footL = 0, footR = 0, thighL = 0, thighR = 0, pelvisOrTorso = 0, centerMidline = 0;
    for (let i = 0; i < idxArr.length; i += 3) {
      const a = idxArr[i], b = idxArr[i + 1], c = idxArr[i + 2];
      const cx = (positions[a * 3] + positions[b * 3] + positions[c * 3]) / 3;
      const cy = (positions[a * 3 + 1] + positions[b * 3 + 1] + positions[c * 3 + 1]) / 3;
      if (cx > 0.035 && cy <= 0.266) footL++;
      if (cx < -0.035 && cy <= 0.266) footR++;
      if (cx > 0.035 && cy >= 0.745 && cy <= 0.898) thighL++;
      if (cx < -0.035 && cy >= 0.745 && cy <= 0.898) thighR++;
      if (cy > 0.898) pelvisOrTorso++;
      if (Math.abs(cx) <= 0.035) centerMidline++;
    }
    return { footL, footR, thighL, thighR, pelvisOrTorso, centerMidline };
  }

  const baseline = countRegions(indices);
  assert.ok(baseline.footL > 2300 && baseline.footR > 2300, `${bodyGlb} should have unmasked foot triangles`);
  assert.ok(baseline.thighL > 200 && baseline.thighR > 200, `${bodyGlb} should have unmasked thigh triangles`);

  // Case A: paw_foot_digi equipped on both sides
  const footMesh = makeBodyMesh();
  loader.applyBodySlotTriangleMask(footMesh, { hideFootL: true, hideFootR: true });
  const afterFoot = countRegions(footMesh.getIndices());
  assert.equal(afterFoot.footL, 0, `${bodyGlb}: hideFootL left ${afterFoot.footL} foot overlap triangles`);
  assert.equal(afterFoot.footR, 0, `${bodyGlb}: hideFootR left ${afterFoot.footR} foot overlap triangles`);
  assert.equal(afterFoot.thighL, baseline.thighL, `${bodyGlb}: hideFoot should not mask thighs`);
  assert.equal(afterFoot.pelvisOrTorso, baseline.pelvisOrTorso, `${bodyGlb}: hideFoot should not mask torso/pelvis`);

  // Case B: leg_digitigrade equipped on both sides
  const legMesh = makeBodyMesh();
  loader.applyBodySlotTriangleMask(legMesh, { hideLegL: true, hideLegR: true });
  const afterLeg = countRegions(legMesh.getIndices());
  assert.equal(afterLeg.footL, 0, `${bodyGlb}: hideLegL left foot triangles`);
  assert.equal(afterLeg.footR, 0, `${bodyGlb}: hideLegR left foot triangles`);
  assert.equal(afterLeg.thighL, 0, `${bodyGlb}: hideLegL left ${afterLeg.thighL} thigh overlap triangles`);
  assert.equal(afterLeg.thighR, 0, `${bodyGlb}: hideLegR left ${afterLeg.thighR} thigh overlap triangles`);
  assert.equal(afterLeg.pelvisOrTorso, baseline.pelvisOrTorso, `${bodyGlb}: hideLeg must not mask triangles above y=0.898`);
  assert.equal(afterLeg.centerMidline, baseline.centerMidline, `${bodyGlb}: hideLeg must not mask |cx| <= 0.035`);
}

// ---------------------------------------------------------------------------
// 7. Test Requirement 6: arm.L (paw_hand_l) serialization & restoration
// ---------------------------------------------------------------------------
state.equipped.armL = 'arm_paw';
state.equipped.armR = 'arm_paw';
const serialized = loader.serializeEquippedParts();
assert.ok(
  serialized.some((e) => e.slot === 'arm.L' && e.part === 'paw_hand_l'),
  `Expected { slot: 'arm.L', part: 'paw_hand_l' } in serialized parts: ${JSON.stringify(serialized)}`
);
assert.ok(
  serialized.some((e) => e.slot === 'arm.R' && e.part === 'paw_hand_r'),
  `Expected { slot: 'arm.R', part: 'paw_hand_r' } in serialized parts: ${JSON.stringify(serialized)}`
);

// Round-trip restore without web_equipped (parts-only record)
state.equipped.armL = 'arm_muscular';
state.equipped.armR = 'arm_muscular';
loader.restoreEquippedParts({ parts: serialized, identity: {} });
assert.equal(state.equipped.armL, 'arm_paw', 'restoreEquippedParts must restore armL = arm_paw from paw_hand_l');
assert.equal(state.equipped.armR, 'arm_paw', 'restoreEquippedParts must restore armR = arm_paw from paw_hand_r');

console.log('PASS test_studio_loader_js.mjs');
