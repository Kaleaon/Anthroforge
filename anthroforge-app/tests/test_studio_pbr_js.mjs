// Studio PBR materials, calibrated loft geometry, composite eye, and budgeted
// 36-joint fur tests using Babylon.js NullEngine.
// Run with: node tests/test_studio_pbr_js.mjs
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const require = createRequire(import.meta.url);
const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REPO_ROOT = path.resolve(APP_ROOT, '..');

// Load Babylon.js 7.31.2 into globalThis for NullEngine headless testing
const BABYLON = require(path.join(REPO_ROOT, 'anthroforge-v2', 'lib', 'babylon.js'));
globalThis.BABYLON = BABYLON;

const AFStudioPBR = require(path.join(APP_ROOT, 'library', 'materials', 'studio_pbr.js'));
const AFStudioPBRMini = require(path.join(APP_ROOT, 'telegram-miniapp', 'pbr-studio.js'));
const ShellFur = require(path.join(REPO_ROOT, 'anthroforge-v2', 'fur-craft', 'a10-shellshader', 'shellfur.js'));
const AFPBRStudio = require(path.join(APP_ROOT, 'telegram-miniapp', 'pbr_studio.js'));
globalThis.ShellFur = ShellFur;

function approxEqual(actual, expected, tol = 1e-4, msg = '') {
  assert.ok(
    Math.abs(actual - expected) <= tol,
    `${msg ? msg + ': ' : ''}expected ${actual} ≈ ${expected} (±${tol})`
  );
}

// 1. Canonical manifest & synced Mini App bundle parity
assert.deepEqual(AFStudioPBR.STARTER_AVATAR_SLOTS, [
  'skin_smooth',
  'skin_furred_base',
  'nose_leather',
  'teeth_enamel',
  'claw_keratin',
  'eye',
  'tongue_mouth',
  'scar_tissue',
]);
assert.equal(Object.keys(AFStudioPBR.MATERIALS_MANIFEST.records).length, 9);
assert.deepEqual(AFStudioPBR.MATERIALS_MANIFEST, AFStudioPBRMini.MATERIALS_MANIFEST);
assert.deepEqual(AFStudioPBR.FUR_BUDGETS, AFStudioPBRMini.FUR_BUDGETS);

// 2. IEC 61966-2-1 sRGB -> linear accuracy (0.000 midtone error)
const midSrgb = 128 / 255;
const expectedMidLinear = Math.pow((midSrgb + 0.055) / 1.055, 2.4);
approxEqual(AFStudioPBR.srgbChannelToLinear(midSrgb), expectedMidLinear, 1e-9, 'midtone sRGB->linear');
approxEqual(AFStudioPBR.srgbChannelToLinear(0.0), 0.0, 1e-12);
approxEqual(AFStudioPBR.srgbChannelToLinear(1.0), 1.0, 1e-12);
approxEqual(AFStudioPBR.linearChannelToSrgb(expectedMidLinear), midSrgb, 1e-9, 'linear->sRGB roundtrip');

// 3. Babylon NullEngine Studio lighting, environment IBL, ACES, and PBR materials
const engine = new BABYLON.NullEngine();
const scene = new BABYLON.Scene(engine);
const cam = new BABYLON.ArcRotateCamera('cam', 1.5, 1.3, 3.0, new BABYLON.Vector3(0, 1, 0), scene);
scene.activeCamera = cam;

const studioRig = AFStudioPBR.configureStudioLightingAndPost(BABYLON, scene, { shadowMapSize: 512 });
assert.ok(scene.environmentTexture, 'offline procedural environmentTexture must be assigned');
assert.equal(
  scene.imageProcessingConfiguration.toneMappingEnabled,
  true,
  'tone mapping must be enabled'
);
assert.equal(
  scene.imageProcessingConfiguration.toneMappingType,
  BABYLON.ImageProcessingConfiguration.TONEMAPPING_ACES,
  'ACES Filmic tone mapping must be active'
);
assert.ok(studioRig.shadowGenerator, 'key directional ShadowGenerator must exist');

const mats = AFStudioPBR.createAvatarMaterials(BABYLON, scene, {
  colors: {
    primary: '#c97a40',
    secondary: '#f2dfc4',
    accent: '#4a3222',
    glow: '#38bdf8',
  },
  finish: 'fur',
  species: 'fennec',
});

// Zero StandardMaterial instances in scene
const stdMats = scene.materials.filter((m) => m instanceof BABYLON.StandardMaterial);
assert.equal(stdMats.length, 0, '0 StandardMaterial instances allowed in Studio scene');

// Every organic & fur PBRMaterial must keep metallic === 0.0
const organicSlots = [
  'organicSkin',
  'furCoat',
  'furCard',
  'noseLeather',
  'teethEnamel',
  'clawKeratin',
  'tongueMouth',
  'scarTissue',
  'eyeIris',
  'eyeCornea',
];
for (const key of organicSlots) {
  const mat = mats[key];
  assert.ok(mat instanceof BABYLON.PBRMaterial, `${key} must be a BABYLON.PBRMaterial`);
  assert.equal(mat.metallic, 0.0, `${key} must enforce metallic === 0.0`);
}

// Calibrated teeth, nose leather, tongue, cornea, fur coat, and fur card checks
const teethLin = AFStudioPBR.srgbHexToLinearRGB('#e9e1cd');
approxEqual(mats.teethEnamel.albedoColor.r, teethLin.r, 1e-4, 'teethEnamel.r');
approxEqual(mats.teethEnamel.albedoColor.g, teethLin.g, 1e-4, 'teethEnamel.g');
approxEqual(mats.teethEnamel.albedoColor.b, teethLin.b, 1e-4, 'teethEnamel.b');
assert.equal(mats.teethEnamel.clearCoat.isEnabled, true);
approxEqual(mats.teethEnamel.clearCoat.intensity, 0.15, 1e-4);

const noseLin = AFStudioPBR.srgbHexToLinearRGB('#3a2a26');
approxEqual(mats.noseLeather.albedoColor.r, noseLin.r, 1e-4, 'noseLeather.r');
approxEqual(mats.noseLeather.albedoColor.g, noseLin.g, 1e-4, 'noseLeather.g');
approxEqual(mats.noseLeather.albedoColor.b, noseLin.b, 1e-4, 'noseLeather.b');
assert.equal(mats.noseLeather.clearCoat.isEnabled, true);
approxEqual(mats.noseLeather.clearCoat.intensity, 0.25, 1e-4);
assert.ok(mats.noseLeather.bumpTexture, 'noseLeather polygonal crackle normal map present');
assert.ok(mats.noseLeather.metallicTexture, 'noseLeather roughness map present');

const tongueLin = AFStudioPBR.srgbHexToLinearRGB('#b85c68');
approxEqual(mats.tongueMouth.albedoColor.r, tongueLin.r, 1e-4, 'tongueMouth.r');
approxEqual(mats.tongueMouth.albedoColor.g, tongueLin.g, 1e-4, 'tongueMouth.g');
approxEqual(mats.tongueMouth.albedoColor.b, tongueLin.b, 1e-4, 'tongueMouth.b');

approxEqual(mats.eyeCornea.indexOfRefraction, 1.376, 1e-6, 'cornea IOR');
assert.equal(mats.eyeCornea.subSurface.isRefractionEnabled, true);
approxEqual(mats.eyeCornea.subSurface.refractionIntensity, 1.0, 1e-6, 'cornea transmission');
approxEqual(mats.eyeCornea.roughness, 0.04, 1e-6, 'cornea roughness');

assert.equal(mats.furCoat.sheen.isEnabled, true, 'Charlie sheen enabled on furCoat');
assert.equal(mats.furCoat.anisotropy.isEnabled, true, 'anisotropy enabled on furCoat');
assert.ok(mats.furCoat.bumpTexture, 'T3 directional pelt normal map bound');
assert.ok(mats.furCoat.metallicTexture, 'T3 directional pelt AO+roughness map bound');
assert.ok(mats.furCoat.anisotropy.texture, 'T3 directional flow tangent map bound');

assert.equal(
  mats.furCard.transparencyMode,
  BABYLON.PBRMaterial.PBRMATERIAL_ALPHATEST,
  'fur_card uses ALPHATEST (MASK)'
);
approxEqual(mats.furCard.alphaCutOff, 0.45, 1e-6, 'fur_card alphaCutOff == 0.45');

// 4. Calibrated closed loft geometry: FRONTSIDE outward winding, linear COLOR_0, UVs + TANGENTs
function buildTestRing(y, rx, rz, steps = 24) {
  const ring = [];
  for (let i = 0; i < steps; i++) {
    const th = (i / steps) * Math.PI * 2;
    ring.push(new BABYLON.Vector3(Math.cos(th) * rx, y, Math.sin(th) * rz));
  }
  return ring;
}

const loftRings = [
  buildTestRing(0.8, 0.14, 0.14, 24),
  buildTestRing(1.0, 0.16, 0.16, 24),
  buildTestRing(1.2, 0.13, 0.13, 24),
];
const midtoneLoft = AFStudioPBR.createStudioLoftMesh(
  BABYLON,
  scene,
  'testLoftMidtone',
  loftRings,
  { primary: '#808080', secondary: '#808080', accent: '#808080' },
  {
    material: mats.furCoat,
    ventralCountershade: true,
    smoothPasses: 1,
  }
);

assert.equal(midtoneLoft.sideOrientation, BABYLON.Mesh.FRONTSIDE, 'closed lofts must be FRONTSIDE');
assert.ok(midtoneLoft.isVerticesDataPresent(BABYLON.VertexBuffer.UVKind), 'UV0 present on loft');
assert.ok(midtoneLoft.isVerticesDataPresent(BABYLON.VertexBuffer.TangentKind), 'TANGENT present on loft');

const loftColors = midtoneLoft.getVerticesData(BABYLON.VertexBuffer.ColorKind);
// Dorsal/all vertices with #808080 primary & secondary must match IEC 61966-2-1 linear midtone to 0.000 error
for (let c = 0; c < loftColors.length; c += 4) {
  approxEqual(loftColors[c], expectedMidLinear, 1e-4, 'COLOR_0 linear R');
  approxEqual(loftColors[c + 1], expectedMidLinear, 1e-4, 'COLOR_0 linear G');
  approxEqual(loftColors[c + 2], expectedMidLinear, 1e-4, 'COLOR_0 linear B');
  approxEqual(loftColors[c + 3], 1.0, 1e-6, 'COLOR_0 alpha');
}

// Verify outward triangle winding (Babylon left-handed FRONTSIDE: (p2 - p0) x (p1 - p0)) and outward NormalKind
const pos = midtoneLoft.getVerticesData(BABYLON.VertexBuffer.PositionKind);
const nrm = midtoneLoft.getVerticesData(BABYLON.VertexBuffer.NormalKind);
const idx = midtoneLoft.getIndices();
let outwardTris = 0;
let sideTris = 0;
for (let t = 0; t < idx.length; t += 3) {
  const i0 = idx[t] * 3;
  const i1 = idx[t + 1] * 3;
  const i2 = idx[t + 2] * 3;
  const p0 = new BABYLON.Vector3(pos[i0], pos[i0 + 1], pos[i0 + 2]);
  const p1 = new BABYLON.Vector3(pos[i1], pos[i1 + 1], pos[i1 + 2]);
  const p2 = new BABYLON.Vector3(pos[i2], pos[i2 + 1], pos[i2 + 2]);
  const fn = BABYLON.Vector3.Cross(p2.subtract(p0), p1.subtract(p0));
  if (fn.lengthSquared() < 1e-12) continue;
  fn.normalize();
  const centroid = p0.add(p1).add(p2).scale(1 / 3);
  const radial = new BABYLON.Vector3(centroid.x, 0, centroid.z);
  if (radial.length() > 0.03) {
    sideTris++;
    if (BABYLON.Vector3.Dot(fn, radial.normalize()) > 0) outwardTris++;
  }
}
assert.ok(sideTris > 20, 'loft has side triangles');
assert.equal(outwardTris, sideTris, '100% of closed-loft side triangles wind outward for FRONTSIDE culling');
for (let v = 0; v < pos.length / 3; v++) {
  const rx = pos[v * 3], rz = pos[v * 3 + 2];
  if (Math.hypot(rx, rz) > 0.03) {
    assert.ok(rx * nrm[v * 3] + rz * nrm[v * 3 + 2] > 0, 'vertex normal points radially outward');
  }
}

// 5. Composite 2-mesh eye pair (eyeIris_L/R + 1.045x eyeCornea_L/R)
const avatarGroup = [];
const eyeMeshes = AFStudioPBR.buildCompositeEyePair(BABYLON, scene, {
  headCenter: new BABYLON.Vector3(0, 1.62, 0.02),
  eyeY: 1.64,
  eyeZ: 0.11,
  eyeSpacing: 0.052,
  eyeRadius: 0.02,
  materials: mats,
  avatarMeshGroup: avatarGroup,
});
assert.equal(eyeMeshes.length, 4, 'composite eye pair creates 4 meshes (2 iris + 2 cornea)');
const irisL = scene.getMeshByName('eyeIris_L');
const corneaL = scene.getMeshByName('eyeCornea_L');
assert.ok(irisL && corneaL, 'eyeIris_L and eyeCornea_L exist');
const irisRadius = irisL.getBoundingInfo().boundingSphere.radius;
const corneaRadius = corneaL.getBoundingInfo().boundingSphere.radius;
approxEqual(corneaRadius / irisRadius, 1.045, 0.01, 'cornea shell radius ratio == 1.045x');

// 6. Budgeted 36-joint skinned fur system (Desktop vs Mobile)
const skeleton = new BABYLON.Skeleton('avatar36', 'avatar36', scene);
for (let b = 0; b < 36; b++) {
  const parent = b === 0 ? null : skeleton.bones[Math.max(0, b - 1)];
  // eslint-disable-next-line no-new
  new BABYLON.Bone(
    'Joint_' + b,
    skeleton,
    parent,
    BABYLON.Matrix.Translation(0, b === 0 ? 0 : 0.05, 0)
  );
}

function makeSkinnedZoneLoft(name, y0) {
  const m = AFStudioPBR.createStudioLoftMesh(
    BABYLON,
    scene,
    name,
    [
      buildTestRing(y0, 0.10, 0.10, 16),
      buildTestRing(y0 + 0.1, 0.09, 0.09, 16),
      buildTestRing(y0 + 0.2, 0.08, 0.08, 16),
    ],
    { primary: '#c97a40', secondary: '#f2dfc4', accent: '#4a3222' },
    { material: mats.furCoat, smoothPasses: 1 }
  );
  const vCount = m.getTotalVertices();
  const mIdx = new Float32Array(vCount * 4);
  const mWgt = new Float32Array(vCount * 4);
  for (let v = 0; v < vCount; v++) {
    mIdx[v * 4] = 3;
    mIdx[v * 4 + 1] = 4;
    mWgt[v * 4] = 0.6;
    mWgt[v * 4 + 1] = 0.4;
  }
  m.setVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind, mIdx, false);
  m.setVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind, mWgt, false);
  m.skeleton = skeleton;
  m.numBoneInfluencers = 4;
  return m;
}

const dRuff = makeSkinnedZoneLoft('chestRuffSrc', 1.25);
const dTail = makeSkinnedZoneLoft('tailSrc', 0.9);
const dBody = makeSkinnedZoneLoft('bodySrc', 1.0);
const desktopGroup = [dRuff, dTail, dBody];
const desktopFur = AFStudioPBR.buildBudgetedFurSystem(BABYLON, scene, {
  ruffMeshes: [dRuff],
  tailMeshes: [dTail],
  avatarMeshGroup: desktopGroup,
  materials: mats,
  skeleton,
  finish: 'fur',
  tipHex: '#f2dfc4',
  ruffAmount: 0.55,
  tailSize: 1.1,
  budgetOptions: { platform: 'desktop_glb' },
});

assert.equal(desktopFur.budget.platform, 'desktop_glb');
assert.ok(desktopFur.furDrawCalls <= 3, `desktop furDrawCalls (${desktopFur.furDrawCalls}) <= 3`);
assert.equal(desktopFur.furDrawCalls, 3, 'base coat + ruff shells + tail shells == 3 fur draw calls');
assert.ok(desktopFur.shellLayers > 0 && desktopFur.shellLayers <= 8, 'desktop shell layers in 1..8');
assert.equal(desktopFur.baseMesh.isWorldMatrixFrozen, false, 'base coat world matrix never frozen');
for (const sm of desktopFur.shellMeshes) {
  assert.equal(sm.isWorldMatrixFrozen, false, `${sm.name} world matrix never frozen`);
  assert.equal(sm.skeleton, skeleton, `${sm.name} bound to 36-joint skeleton`);
  assert.ok(sm.isVerticesDataPresent(BABYLON.VertexBuffer.MatricesIndicesKind));
  assert.ok(sm.isVerticesDataPresent(BABYLON.VertexBuffer.MatricesWeightsKind));
}

const mRuff = makeSkinnedZoneLoft('mChestRuffSrc', 1.25);
const mTail = makeSkinnedZoneLoft('mTailSrc', 0.9);
const mBody = makeSkinnedZoneLoft('mBodySrc', 1.0);
const mobileGroup = [mRuff, mTail, mBody];
const mobileFur = AFStudioPBR.buildBudgetedFurSystem(BABYLON, scene, {
  ruffMeshes: [mRuff],
  tailMeshes: [mTail],
  avatarMeshGroup: mobileGroup,
  materials: mats,
  skeleton,
  finish: 'fur',
  tipHex: '#f2dfc4',
  budgetOptions: { platform: 'webgl_mobile' },
});
assert.equal(mobileFur.budget.platform, 'webgl_mobile');
assert.equal(mobileFur.shellLayers, 0, 'mobile disables shell layers');
assert.equal(mobileFur.shellMeshes.length, 0, 'mobile emits 0 shell meshes');
assert.equal(mobileFur.furDrawCalls, 1, 'mobile fur stays at 1 draw call');

// 7. A10 ShellFur shader helper: 4-bone skinning, <= 8 desktop cap, 0 mobile shells, no freezeWorldMatrix
const shellTarget = makeSkinnedZoneLoft('a10SkinnedTarget', 1.1);
const a10Desktop = ShellFur.attach(scene, shellTarget, { platform: 'desktop_glb', shells: 24 });
assert.equal(a10Desktop.isSkinned, true);
assert.equal(a10Desktop.params.rim, 0.0, 'A12 rim accent defaults to 0.0');
assert.equal(a10Desktop.params.fuzz, 0.0, 'fuzz defaults to 0.0');
assert.equal(a10Desktop.meshes.length, 8, 'ShellFur clamps desktop shells <= 8');
for (const sm of a10Desktop.meshes) {
  assert.equal(sm.isWorldMatrixFrozen, false, 'ShellFur never calls freezeWorldMatrix');
  assert.equal(sm.skeleton, skeleton, 'ShellFur preserves 36-joint skeleton binding');
}
a10Desktop.dispose();

const a10Mobile = ShellFur.attach(scene, shellTarget, { platform: 'webgl_mobile', shells: 8 });
assert.equal(a10Mobile.meshes.length, 0, 'ShellFur disables shells on mobile');
assert.equal(a10Mobile.drawCalls, 1, 'ShellFur stays at 1 draw call on mobile');
a10Mobile.dispose();

// 8. AFPBRStudio.createShellFurManager: budgets, material pooling, single observer,
//    skinned onBeforeRenderObservable without TypeError, and zero-clone incremental sync
{
  const organicSkin = new BABYLON.PBRMaterial('mgrOrganicSkin', scene);
  const secondary = new BABYLON.PBRMaterial('mgrSecondary', scene);
  const mgrMats = { organicSkin, secondary };
  const keyLight = new BABYLON.DirectionalLight('mgrKey', new BABYLON.Vector3(-0.5, -0.7, -0.4), scene);

  const makeMgrMesh = (name, mat, slot) => {
    const m = makeSkinnedZoneLoft(name, 1.0);
    m.material = mat;
    m.metadata = { defaultMaterial: mat, slot };
    return m;
  };

  const mRuff = makeMgrMesh('chestRuffLoft', secondary, 'torso');
  const mTail0 = makeMgrMesh('tailSegLoft_0', organicSkin, 'tail');
  const mTail1 = makeMgrMesh('tailSegLoft_1', organicSkin, 'tail');
  const mTail2 = makeMgrMesh('tailSegLoft_2', organicSkin, 'tail');
  const mEarL = makeMgrMesh('pinnaLoft_L', organicSkin, 'ears');
  const mEarR = makeMgrMesh('pinnaLoft_R', organicSkin, 'ears');
  const mChest = makeMgrMesh('chestLoft', organicSkin, 'torso');
  const mSnout = makeMgrMesh('headSnoutLoft', organicSkin, 'head');
  const mPawL = makeMgrMesh('handPalmLoft_L', organicSkin, 'armL');
  const mgrGroup = [mRuff, mTail0, mTail1, mTail2, mEarL, mEarR, mChest, mSnout, mPawL];
  const mgrState = {
    colors: { primary: '#e09f5a', secondary: '#fff3e0', finish: 'fur' },
    showWeightHeatmap: false,
  };

  // 8a. Mobile defaults to 0 shells and registers 0 observers
  delete globalThis.__AF_SHELL_BUDGET;
  const activeBeforeRenderObservers = () =>
    scene.onBeforeRenderObservable.observers.filter((o) => !o._willBeUnregistered).length;
  const obsBaseline = activeBeforeRenderObservers();
  const mobileMgr = AFPBRStudio.createShellFurManager({ isMobile: true });
  assert.equal(mobileMgr.getShellBudget(), 0, 'mobile default shell budget must be 0');
  mobileMgr.sync(BABYLON, scene, mgrGroup, mgrState, mgrMats, keyLight);
  assert.equal(mobileMgr.handles.length, 0, 'mobile default sync attaches 0 handles');
  assert.equal(mobileMgr.shellMeshCount, 0, 'mobile default sync creates 0 shell meshes');
  assert.equal(activeBeforeRenderObservers(), obsBaseline, 'mobile default adds 0 observers');

  // 8b. global.__AF_SHELL_BUDGET override still works on mobile
  globalThis.__AF_SHELL_BUDGET = 3;
  try {
    assert.equal(mobileMgr.getShellBudget(), 3, '__AF_SHELL_BUDGET overrides mobile budget');
    mobileMgr.sync(BABYLON, scene, mgrGroup, mgrState, mgrMats, keyLight);
    assert.equal(mobileMgr.handles.length, 6, 'override scopes to 6 budgeted silhouette meshes');
    assert.equal(mobileMgr.shellMeshCount, 18, '3 shells x 6 silhouette meshes == 18');
  } finally {
    delete globalThis.__AF_SHELL_BUDGET;
    mobileMgr.disposeAll();
  }
  assert.equal(activeBeforeRenderObservers(), obsBaseline, 'observer removed after mobileMgr disposeAll');
  assert.equal(scene.__shellfurRuntime.observer, null, 'runtime observer cleared after mobileMgr disposeAll');

  // 8c. Desktop silhouette scoping, material pooling, single observer, and skinned render
  const desktopMgr = AFPBRStudio.createShellFurManager({ isMobile: false });
  assert.equal(desktopMgr.getShellBudget(), 8, 'desktop shell cap remains 8');
  desktopMgr.sync(BABYLON, scene, mgrGroup, mgrState, mgrMats, keyLight);

  assert.equal(desktopMgr.handles.length, 6, 'desktop sync attaches only budgeted silhouette zones');
  assert.equal(desktopMgr.shellMeshCount, 48, 'desktop sync creates 6 x 8 = 48 shell meshes');
  assert.equal(mChest.material, organicSkin, 'non-silhouette body mesh retains original material');
  assert.equal(mSnout.material, organicSkin, 'muzzle mesh remains texture-only');
  assert.equal(mPawL.material, organicSkin, 'paw mesh remains texture-only');

  // Pooled materials: 2 _furbase (organicSkin + secondary) and 24 ShaderMaterials (8 ruff + 8 tail + 8 pinna)
  const runtime = scene.__shellfurRuntime;
  assert.ok(runtime, 'scene.__shellfurRuntime pool initialized');
  assert.equal(runtime.basePool.size, 2, 'pooled _furbase materials shared across meshes (2 total)');
  assert.equal(runtime.shaderPool.size, 24, 'pooled ShaderMaterials shared across matching zones (24 vs 48)');
  assert.equal(mTail0.material, mTail1.material, 'tail segments share pooled _furbase material');
  assert.equal(mTail1.material, mTail2.material, 'all tail segments share pooled _furbase material');
  assert.equal(
    activeBeforeRenderObservers(),
    obsBaseline + 1,
    'exactly 1 scene-level onBeforeRenderObservable observer registered across all furred meshes'
  );

  // Skinned onBeforeRenderObservable runs without TypeError and calls skeleton.prepare() once per frame
  const origPrepare = skeleton.prepare.bind(skeleton);
  let prepareCalls = 0;
  skeleton.prepare = (...args) => {
    prepareCalls++;
    return origPrepare(...args);
  };
  try {
    scene.onBeforeRenderObservable.notifyObservers(scene);
    assert.equal(prepareCalls, 1, 'skeleton.prepare() called exactly once per skeleton per frame');
  } finally {
    skeleton.prepare = origPrepare;
  }

  // 8d. Zero-clone incremental sync (unchanged + color update)
  const cloneSpyMeshes = [mRuff, mTail0, mTail1, mTail2, mEarL, mEarR];
  let cloneCount = 0;
  const origClones = cloneSpyMeshes.map((m) => m.clone.bind(m));
  cloneSpyMeshes.forEach((m, i) => {
    m.clone = (...args) => {
      cloneCount++;
      return origClones[i](...args);
    };
  });
  try {
    const handlesBefore = desktopMgr.handles.slice();
    desktopMgr.sync(BABYLON, scene, mgrGroup, mgrState, mgrMats, keyLight);
    assert.equal(cloneCount, 0, 'repeated incremental sync performs 0 mesh clones');
    assert.deepEqual(desktopMgr.handles, handlesBefore, 'existing handles preserved on unchanged sync');

    // Update coat colors incrementally: 0 mesh clones, pooled material counts remain compact
    mgrState.colors.primary = '#8c5230';
    mgrState.colors.secondary = '#f5e6d3';
    desktopMgr.sync(BABYLON, scene, mgrGroup, mgrState, mgrMats, keyLight);
    assert.equal(cloneCount, 0, 'color update incremental sync performs 0 mesh clones');
    assert.equal(runtime.basePool.size, 2, 'old _furbase materials released after color update');
    assert.equal(runtime.shaderPool.size, 24, 'old ShaderMaterials released after color update');
  } finally {
    cloneSpyMeshes.forEach((m, i) => { m.clone = origClones[i]; });
  }

  // 8e. Partial disposeMeshes keeps untouched handles intact
  desktopMgr.disposeMeshes([mEarL, mEarR]);
  assert.equal(desktopMgr.handles.length, 4, 'disposeMeshes removes only dirty-slot handles');
  assert.equal(mEarL.material, organicSkin, 'disposed ear mesh restores original material');
  assert.equal(mEarR.material, organicSkin, 'disposed ear mesh restores original material');
  assert.notEqual(mTail0.material, organicSkin, 'untouched tail mesh keeps fur base material');

  // Re-sync re-attaches only the 2 ears without cloning untouched meshes
  desktopMgr.sync(BABYLON, scene, mgrGroup, mgrState, mgrMats, keyLight);
  assert.equal(desktopMgr.handles.length, 6, 'incremental sync re-attaches only missing silhouette meshes');

  // 8f. Switching finish away from 'fur' and enabling showWeightHeatmap cleanly restores source.material & clears pools
  mgrState.colors.finish = 'smooth';
  desktopMgr.sync(BABYLON, scene, mgrGroup, mgrState, mgrMats, keyLight);
  assert.equal(desktopMgr.handles.length, 0, 'non-fur finish disposes all shell handles');
  assert.equal(mRuff.material, secondary, 'ruff restores secondary material when finish != fur');
  assert.equal(mTail0.material, organicSkin, 'tail restores organicSkin material when finish != fur');
  assert.equal(runtime.basePool.size, 0, 'basePool empty after last handle disposes');
  assert.equal(runtime.shaderPool.size, 0, 'shaderPool empty after last handle disposes');
  assert.equal(activeBeforeRenderObservers(), obsBaseline, 'scene observer removed when last handle disposes');

  mgrState.colors.finish = 'fur';
  desktopMgr.sync(BABYLON, scene, mgrGroup, mgrState, mgrMats, keyLight);
  assert.equal(desktopMgr.handles.length, 6, 'switching back to fur re-attaches shells');
  mgrState.showWeightHeatmap = true;
  desktopMgr.sync(BABYLON, scene, mgrGroup, mgrState, mgrMats, keyLight);
  assert.equal(desktopMgr.handles.length, 0, 'showWeightHeatmap disposes all shell handles');
  assert.equal(mTail0.material, organicSkin, 'showWeightHeatmap restores source.material');
  assert.equal(runtime.basePool.size, 0, 'basePool empty under showWeightHeatmap');
  assert.equal(runtime.shaderPool.size, 0, 'shaderPool empty under showWeightHeatmap');
  assert.equal(activeBeforeRenderObservers(), obsBaseline, 'observer removed under showWeightHeatmap');
}

scene.dispose();
engine.dispose();

console.log('test_studio_pbr_js: all checks passed');
