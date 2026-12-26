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

// 8. ShellFur shares source morphTargetManager on clones and safely detaches on dispose
const morphMgr = new BABYLON.MorphTargetManager(scene);
const morphTgt = BABYLON.MorphTarget.FromMesh(shellTarget, 'testMorph', 0.5);
morphMgr.addTarget(morphTgt);
shellTarget.morphTargetManager = morphMgr;
const a10Morphed = ShellFur.attach(scene, shellTarget, { platform: 'desktop_glb', shells: 4 });
assert.equal(a10Morphed.meshes.length, 4);
for (const sm of a10Morphed.meshes) {
  assert.equal(sm.morphTargetManager, morphMgr, 'ShellFur clone shares source morphTargetManager');
  assert.equal(sm.metadata.isShellFurClone, true, 'ShellFur clone tagged with isShellFurClone');
  assert.equal(sm.receiveShadows, false, 'ShellFur clone does not receive shadows');
}
a10Morphed.dispose();
assert.equal(shellTarget.morphTargetManager, morphMgr, 'Disposing ShellFur preserves source morphTargetManager');
assert.equal(morphMgr.numTargets, 1, 'Shared morphTargetManager targets remain intact after shell dispose');

// 9. AFPBRStudio.createShadowRig and explicit metadata.furEligible filtering
const AFPBRStudioNew = require(path.join(APP_ROOT, 'telegram-miniapp', 'pbr_studio.js'));
const keyLight2 = new BABYLON.DirectionalLight('key2', new BABYLON.Vector3(-0.55, -0.75, -0.45), scene);
keyLight2.position = new BABYLON.Vector3(4, 6, 4);
const shadowRig = AFPBRStudioNew.createShadowRig(BABYLON, keyLight2, { isMobile: false });
assert.ok(shadowRig, 'createShadowRig returns rig handle');

const coatMesh = BABYLON.MeshBuilder.CreateBox('head_v5__TissueHead', {}, scene);
coatMesh.material = mats.organicSkin;
coatMesh.metadata = { packCategory: 'head', defaultMaterial: mats.organicSkin, furEligible: true };

const eyeMesh = BABYLON.MeshBuilder.CreateBox('head_v5__Eyeball_L', {}, scene);
eyeMesh.material = mats.organicSkin;
eyeMesh.metadata = { packCategory: 'head', defaultMaterial: mats.organicSkin, furEligible: false };

const skullMesh = BABYLON.MeshBuilder.CreateBox('head_v5__Skull', {}, scene);
skullMesh.material = mats.organicSkin;
skullMesh.metadata = { packCategory: 'head', defaultMaterial: mats.organicSkin, furEligible: false, underlayer: true };
skullMesh.isVisible = false;

const corneaMesh = BABYLON.MeshBuilder.CreateBox('eyeCornea_L', {}, scene);
corneaMesh.material = mats.eyeCornea;
corneaMesh.metadata = { defaultMaterial: mats.eyeCornea, furEligible: false };

const shellClone = BABYLON.MeshBuilder.CreateBox('coat_shell500', {}, scene);
shellClone.metadata = { isShellFurClone: true };

assert.equal(shadowRig.isEligibleCaster(coatMesh), true, 'opaque coat mesh is eligible shadow caster');
assert.equal(shadowRig.isEligibleCaster(skullMesh), false, 'underlayer mesh excluded from shadow casters');
assert.equal(shadowRig.isEligibleCaster(corneaMesh), false, 'transparent cornea excluded from shadow casters');
assert.equal(shadowRig.isEligibleCaster(shellClone), false, 'shell-fur clone excluded from shadow casters');

const casterCount = shadowRig.syncAvatarMeshes([coatMesh, eyeMesh, skullMesh, corneaMesh, shellClone]);
assert.equal(casterCount, 2, 'only opaque non-underlayer meshes registered as shadow casters');
assert.equal(coatMesh.receiveShadows, true, 'opaque avatar mesh receives shadows');
assert.equal(skullMesh.receiveShadows, false, 'underlayer mesh does not receive shadows');

const furMgr = AFPBRStudioNew.createShellFurManager({ isMobile: false });
assert.equal(furMgr.isFurredMesh(coatMesh, mats, { showAnatomyUnderlayers: false }), true, 'coat mesh with furEligible=true gets fur');
assert.equal(furMgr.isFurredMesh(eyeMesh, mats, { showAnatomyUnderlayers: false }), false, 'non-coat mesh with furEligible=false gets zero fur even with organicSkin');
assert.equal(furMgr.isFurredMesh(skullMesh, mats, { showAnatomyUnderlayers: true }), false, 'underlayer mesh never gets fur');
assert.equal(furMgr.isFurredMesh(coatMesh, mats, { showAnatomyUnderlayers: true }), false, 'head coat fur hidden during X-ray underlayer mode');

const legacyMesh = BABYLON.MeshBuilder.CreateBox('legacyLoft', {}, scene);
legacyMesh.metadata = { defaultMaterial: mats.organicSkin };
assert.equal(furMgr.isFurredMesh(legacyMesh, mats, {}), true, 'fallback to organicSkin when furEligible is undefined');
shadowRig.dispose();

scene.dispose();
engine.dispose();

console.log('test_studio_pbr_js: all checks passed');
