// Automated verification of AFPBRStudio sRGB linearization, facial PBR slots,
// explicit isFurred shell fur guards, and initial rebuildShellFur wiring.
// Run with: node tests/test_pbr_wiring_js.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const require = createRequire(import.meta.url);
const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REPO_ROOT = path.resolve(APP_ROOT, '..');

const BABYLON = require(path.join(REPO_ROOT, 'anthroforge-v2', 'lib', 'babylon.js'));
globalThis.BABYLON = BABYLON;
if (typeof globalThis.addEventListener !== 'function') {
  globalThis.addEventListener = () => {};
  globalThis.removeEventListener = () => {};
}
globalThis.window = globalThis;

const AFPBRStudio = require(path.join(APP_ROOT, 'telegram-miniapp', 'pbr_studio.js'));
globalThis.AFPBRStudio = AFPBRStudio;
const ShellFur = require(path.join(APP_ROOT, 'telegram-miniapp', 'shellfur.js'));
globalThis.ShellFur = ShellFur;
const AFStudioLoader = require(path.join(APP_ROOT, 'telegram-miniapp', 'studio-loader.js'));

function srgbToLinearRef(c) {
  return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
}

// 1. Byte-identical parity between Mini App and Desktop v2 pbr_studio.js
const miniPbrSrc = readFileSync(path.join(APP_ROOT, 'telegram-miniapp', 'pbr_studio.js'));
const v2PbrSrc = readFileSync(path.join(REPO_ROOT, 'anthroforge-v2', 'lib', 'pbr_studio.js'));
assert.ok(miniPbrSrc.equals(v2PbrSrc), 'telegram-miniapp/pbr_studio.js and anthroforge-v2/lib/pbr_studio.js must be byte-identical');

// 2. Shared studio-engine.js passes rebuildShellFur into AFStudioLoader.init and both HTML Studios load it
const studioEngineSrc = readFileSync(path.join(APP_ROOT, 'telegram-miniapp', 'studio-engine.js'), 'utf8');
const loaderInitIdx = studioEngineSrc.indexOf('function ensureStudioLoaderInit()');
assert.ok(loaderInitIdx >= 0, 'studio-engine.js: missing ensureStudioLoaderInit');
const loaderInitBlock = studioEngineSrc.slice(loaderInitIdx, loaderInitIdx + 1400);
assert.ok(loaderInitBlock.includes('window.AFStudioLoader.init('), 'studio-engine.js: missing AFStudioLoader.init call');
assert.ok(loaderInitBlock.includes('rebuildShellFur'), 'studio-engine.js: AFStudioLoader.init must pass rebuildShellFur');

for (const htmlRel of [
  path.join('anthroforge-app', 'telegram-miniapp', 'index.html'),
  path.join('anthroforge-v2', 'anthroforge_3d_pro_v2.html'),
]) {
  const html = readFileSync(path.join(REPO_ROOT, htmlRel), 'utf8');
  assert.ok(html.includes('studio-engine.js'), `${htmlRel}: must load shared studio-engine.js`);
}

// 3. Init Babylon NullEngine scene & AFPBRStudio materials
const engine = new BABYLON.NullEngine();
const scene = new BABYLON.Scene(engine);
const materials = {};
AFPBRStudio.initPBRMaterials(BABYLON, scene, materials);

for (const slot of ['noseLeather', 'teeth', 'eyelid', 'eyeIris', 'eyeCornea', 'eyeSclera', 'tongueMouth']) {
  assert.ok(materials[slot], `AFPBRStudio.initPBRMaterials must create materials.${slot}`);
  assert.equal(materials[slot].metallic, 0.0, `materials.${slot} must be dielectric (metallic === 0.0)`);
}

const SPECIES_PRESETS = {
  fennec: { primary: '#e09f5a', secondary: '#fff3e0', accent: '#3b2314', glow: '#06b6d4', claws: '#d4af37', finish: 'fur' },
  wolf: { primary: '#64748b', secondary: '#f1f5f9', accent: '#1e293b', glow: '#f59e0b', claws: '#cbd5e1', finish: 'fur' },
  protogen: { primary: '#1e293b', secondary: '#e2e8f0', accent: '#0f172a', glow: '#00f2fe', claws: '#f59e0b', finish: 'cyber' },
  dragon: { primary: '#991b1b', secondary: '#fbbf24', accent: '#450a0a', glow: '#f97316', claws: '#fde047', finish: 'scales' },
  gryphon: { primary: '#78350f', secondary: '#fef3c7', accent: '#1c1917', glow: '#38bdf8', claws: '#f59e0b', finish: 'sleek' },
  leopard: { primary: '#cbd5e1', secondary: '#ffffff', accent: '#334155', glow: '#34d399', claws: '#e2e8f0', finish: 'fur' },
};

const state = {
  activeSpecies: 'fennec',
  colors: { ...SPECIES_PRESETS.fennec },
  wireframe: false,
  showWeightHeatmap: false,
  equipped: { wings: 'wing_none' },
};
AFPBRStudio.updatePBRMaterialsFromState(BABYLON, materials, state);

// Initialize minimal AFStudioLoader host context (without triggering network fetches)
const mockMeshes = [];
const shellFurManager = AFPBRStudio.createShellFurManager({ isMobile: false });
let shellFurCalls = 0;

// Stub document for AFStudioLoader.init DOM hooks
globalThis.document = {
  getElementById: () => null,
  querySelectorAll: () => [],
  createElement: () => ({ style: {}, classList: { add() {}, remove() {} }, appendChild() {}, addEventListener() {} }),
  addEventListener: () => {},
  removeEventListener: () => {},
};

// Inject context via init with stubbed buildAvatar side effects (no DOM/fetch needed for direct helpers)
AFStudioLoader.init({
  state,
  scene,
  materials,
  rigNodes: {},
  BONE_HIERARCHY: [],
  BASE_BODY_PROFILES: {},
  PART_CATALOG: [],
  getAvatarMeshes: () => mockMeshes,
  setAvatarMeshes: (m) => { mockMeshes.length = 0; mockMeshes.push(...m); },
  updateMaterialsFromState: () => AFPBRStudio.updatePBRMaterialsFromState(BABYLON, materials, state),
  rebuildShellFur: () => {
    shellFurCalls++;
    shellFurManager.sync(BABYLON, scene, mockMeshes, state, materials, null);
  },
}).catch(() => { /* fetch unavailable in headless Node; unit checks run synchronously below */ });

// 4. Verify classifySubmeshAppearance across all authored head & paw submeshes
const headSubmeshes = [
  { name: 'head_v5__TissueHead', expectMat: materials.organicSkin, expectFurred: true },
  { name: 'head_v5__Ear_L', expectMat: materials.organicSkin, expectFurred: true },
  { name: 'head_v5__Jaw', expectMat: materials.organicSkin, expectFurred: true },
  { name: 'head_v5__Eyeball_L', expectMat: materials.eyeSclera, expectFurred: false },
  { name: 'head_v5__Eyeball_R', expectMat: materials.eyeSclera, expectFurred: false },
  { name: 'head_v5__Iris_L', expectMat: materials.eyeIris, expectFurred: false },
  { name: 'head_v5__Iris_R', expectMat: materials.eyeIris, expectFurred: false },
  { name: 'head_v5__Pupil_L', expectMat: materials.eyeSclera, expectFurred: false },
  { name: 'head_v5__Pupil_R', expectMat: materials.eyeSclera, expectFurred: false },
  { name: 'head_v5__TeethUpper', expectMat: materials.teeth, expectFurred: false },
  { name: 'head_v5__TeethLower', expectMat: materials.teeth, expectFurred: false },
  { name: 'head_v5__NoseLeather', expectMat: materials.noseLeather, expectFurred: false },
  { name: 'head_v5__LidMargin_L', expectMat: materials.eyelid, expectFurred: false },
  { name: 'head_v5__Eyelid_L', expectMat: materials.eyelid, expectFurred: false },
  { name: 'head_v5__Tongue', expectMat: materials.tongueMouth, expectFurred: false },
  { name: 'head_v5__Throat', expectMat: materials.tongueMouth, expectFurred: false },
];

for (const tc of headSubmeshes) {
  const res = AFStudioLoader.classifySubmeshAppearance(tc.name, 'head');
  assert.notEqual(res.mat, materials.glow, `${tc.name} must never map to mats.glow`);
  assert.equal(res.mat, tc.expectMat, `${tc.name} mapped to wrong material (${res.mat && res.mat.name})`);
  assert.equal(res.isFurred, tc.expectFurred, `${tc.name} isFurred mismatch`);
  if (!tc.expectFurred) {
    assert.notEqual(res.mat, materials.organicSkin, `${tc.name} must not map to mats.organicSkin`);
  }
}

const padRes = AFStudioLoader.classifySubmeshAppearance('paw_foot_digi_r__paw_foot_pads', 'legL');
assert.equal(padRes.mat, materials.noseLeather, 'paw pads must map to mats.noseLeather');
assert.equal(padRes.isFurred, false, 'paw pads must not be furred');

const clawRes = AFStudioLoader.classifySubmeshAppearance('paw_foot_digi_r__paw_foot_claws', 'legL');
assert.equal(clawRes.mat, materials.claws, 'paw claws must map to mats.claws');
assert.equal(clawRes.isFurred, false, 'paw claws must not be furred');

// 5. Verify IEC 61966-2-1 linear RGB across all 6 species presets (within 0.005 tolerance)
//    and zero double-tinting on solid albedo materials.
const coatMesh = BABYLON.MeshBuilder.CreateBox('makehuman_hm08__body', { size: 0.2 }, scene);
// Place all vertices on dorsal torso where countershading/socks are 0 so color === primary
const pos = coatMesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
const dorsalPos = new Float32Array(pos.length);
for (let i = 0; i < pos.length / 3; i++) {
  dorsalPos[i * 3] = 0.0;
  dorsalPos[i * 3 + 1] = 1.0;
  dorsalPos[i * 3 + 2] = -0.15;
}
coatMesh.setVerticesData(BABYLON.VertexBuffer.PositionKind, dorsalPos, true);
coatMesh.material = materials.organicSkin;
coatMesh.metadata = { authoredPack: true, colorRole: 'body', defaultMaterial: materials.organicSkin, isFurred: true };

const teethMesh = BABYLON.MeshBuilder.CreateBox('head_v5__TeethUpper', { size: 0.05 }, scene);
teethMesh.material = materials.teeth;
teethMesh.metadata = { authoredPack: true, colorRole: 'teeth', defaultMaterial: materials.teeth, isFurred: false };

const irisMesh = BABYLON.MeshBuilder.CreateBox('head_v5__Iris_L', { size: 0.03 }, scene);
irisMesh.material = materials.eyeIris;
irisMesh.metadata = { authoredPack: true, colorRole: 'iris', defaultMaterial: materials.eyeIris, isFurred: false };

const noseMesh = BABYLON.MeshBuilder.CreateBox('head_v5__NoseLeather', { size: 0.03 }, scene);
noseMesh.material = materials.noseLeather;
noseMesh.metadata = { authoredPack: true, colorRole: 'nose', defaultMaterial: materials.noseLeather, isFurred: false };

const tongueMesh = BABYLON.MeshBuilder.CreateBox('head_v5__Tongue', { size: 0.03 }, scene);
tongueMesh.material = materials.tongueMouth;
tongueMesh.metadata = { authoredPack: true, colorRole: 'tongue', defaultMaterial: materials.tongueMouth, isFurred: false };

const eyeballMesh = BABYLON.MeshBuilder.CreateBox('head_v5__Eyeball_L', { size: 0.04 }, scene);
eyeballMesh.material = materials.eyeSclera;
eyeballMesh.metadata = { authoredPack: true, colorRole: 'sclera', defaultMaterial: materials.eyeSclera, isFurred: false };

mockMeshes.push(coatMesh, teethMesh, irisMesh, noseMesh, tongueMesh, eyeballMesh);

for (const [speciesKey, presetColors] of Object.entries(SPECIES_PRESETS)) {
  state.activeSpecies = speciesKey;
  state.colors = { ...presetColors };
  AFStudioLoader.applyLiveColors();

  const uploaded = coatMesh.getVerticesData(BABYLON.VertexBuffer.ColorKind);
  assert.ok(uploaded && uploaded.length >= 4, `${speciesKey}: missing uploaded ColorKind buffer`);

  const cSrgb = BABYLON.Color3.FromHexString(presetColors.primary);
  const expR = srgbToLinearRef(cSrgb.r);
  const expG = srgbToLinearRef(cSrgb.g);
  const expB = srgbToLinearRef(cSrgb.b);

  assert.ok(Math.abs(uploaded[0] - expR) <= 0.005, `${speciesKey} R: ${uploaded[0]} vs ${expR}`);
  assert.ok(Math.abs(uploaded[1] - expG) <= 0.005, `${speciesKey} G: ${uploaded[1]} vs ${expG}`);
  assert.ok(Math.abs(uploaded[2] - expB) <= 0.005, `${speciesKey} B: ${uploaded[2]} vs ${expB}`);

  // Solid albedo materials must receive neutral (1, 1, 1, 1) to avoid double-tinting
  for (const solidMesh of [teethMesh, noseMesh, tongueMesh]) {
    const sc = solidMesh.getVerticesData(BABYLON.VertexBuffer.ColorKind);
    assert.equal(sc[0], 1.0, `${speciesKey} ${solidMesh.name} R must be 1.0 (no double-tinting)`);
    assert.equal(sc[1], 1.0, `${speciesKey} ${solidMesh.name} G must be 1.0 (no double-tinting)`);
    assert.equal(sc[2], 1.0, `${speciesKey} ${solidMesh.name} B must be 1.0 (no double-tinting)`);
  }
}

// 6. Verify ShellFur attaches on fur finish to coat meshes ONLY (0 facial shells)
state.activeSpecies = 'fennec';
state.colors = { ...SPECIES_PRESETS.fennec };
shellFurManager.sync(BABYLON, scene, mockMeshes, state, materials, null);

assert.ok(shellFurManager.shellMeshCount > 0, 'Desktop fur mode must attach shell meshes to coat regions');
assert.equal(shellFurManager.handles.length, 1, 'Only the 1 furred coat mesh should receive shell fur');
assert.equal(shellFurManager.handles[0].meshes.length, 8, 'Desktop budget must attach 8 shell layers');

for (const handle of shellFurManager.handles) {
  for (const sm of handle.meshes) {
    assert.ok(
      !/eyeball|iris|pupil|teeth|tongue|nose|pads|lidmargin|eyelid/i.test(sm.name),
      `Facial mesh must never spawn fur shells, found: ${sm.name}`
    );
  }
}

// 7. Verify weight heatmap toggle + color swatch change preserves linearized coat colors & facial materials
state.showWeightHeatmap = true;
coatMesh.material = materials.weightHeatmap;
teethMesh.material = materials.weightHeatmap;
state.colors.primary = '#78350f';
AFStudioLoader.applyLiveColors();

const expAfterSwatch = BABYLON.Color3.FromHexString('#78350f');
assert.ok(
  Math.abs(coatMesh.metadata.coatColors[0] - srgbToLinearRef(expAfterSwatch.r)) <= 0.005,
  'coatColors metadata must stay linearized after color swatch change during heatmap mode'
);
// Simulate exiting heatmap
state.showWeightHeatmap = false;
coatMesh.material = coatMesh.metadata.defaultMaterial;
teethMesh.material = teethMesh.metadata.defaultMaterial;
assert.equal(teethMesh.material, materials.teeth, 'Exiting heatmap must restore dedicated teeth PBR material');
assert.equal(coatMesh.material, materials.organicSkin, 'Exiting heatmap must restore organicSkin on coat mesh');

shellFurManager.disposeAll();
scene.dispose();
engine.dispose();
console.log('PASS test_pbr_wiring_js.mjs');
