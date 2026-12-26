// A10 ShellFur attachment, 4-bone skinning, and inlined platform tier detection
// tests using Babylon.js NullEngine.
// Run with: node tests/test_studio_pbr_js.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const require = createRequire(import.meta.url);
const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REPO_ROOT = path.resolve(APP_ROOT, '..');

// Load Babylon.js into globalThis for NullEngine headless testing
const BABYLON = require(path.join(REPO_ROOT, 'anthroforge-v2', 'lib', 'babylon.js'));
globalThis.BABYLON = BABYLON;

const miniShellFurPath = path.join(APP_ROOT, 'telegram-miniapp', 'shellfur.js');
const v2ShellFurPath = path.join(REPO_ROOT, 'anthroforge-v2', 'fur-craft', 'a10-shellshader', 'shellfur.js');
assert.equal(
  fs.readFileSync(miniShellFurPath, 'utf8'),
  fs.readFileSync(v2ShellFurPath, 'utf8'),
  'telegram-miniapp/shellfur.js and anthroforge-v2/fur-craft/a10-shellshader/shellfur.js must stay byte-identical'
);

const ShellFur = require(v2ShellFurPath);
const AFPBRStudio = require(path.join(APP_ROOT, 'telegram-miniapp', 'pbr_studio.js'));
globalThis.ShellFur = ShellFur;

const engine = new BABYLON.NullEngine();
const scene = new BABYLON.Scene(engine);
const cam = new BABYLON.ArcRotateCamera('cam', 1.5, 1.3, 3.0, new BABYLON.Vector3(0, 1, 0), scene);
scene.activeCamera = cam;

// 36-joint skeleton & skinned target mesh without AFStudioPBR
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

function makeSkinnedTarget(name) {
  const m = BABYLON.MeshBuilder.CreateCylinder(name, {
    height: 0.25,
    diameterTop: 0.16,
    diameterBottom: 0.20,
    tessellation: 16,
  }, scene);
  const mat = new BABYLON.PBRMaterial(name + '_coat', scene);
  mat.metallic = 0.0;
  mat.roughness = 0.78;
  mat.albedoColor = new BABYLON.Color3(0.55, 0.32, 0.16);
  m.material = mat;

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

const shellTarget = makeSkinnedTarget('a10SkinnedTarget');

// 1. A10 ShellFur attachment: 4-bone skinning, <= 8 desktop cap, 0 mobile shells, no freezeWorldMatrix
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

// 2. Inlined platform tier detection (options, URL query, Telegram WebApp, viewport & coarse pointer)
function withGlobalEnv(overrides, fn) {
  const keys = ['location', 'Telegram', 'innerWidth', 'matchMedia'];
  const saved = new Map();
  for (const k of keys) {
    saved.set(k, Object.prototype.hasOwnProperty.call(globalThis, k)
      ? Object.getOwnPropertyDescriptor(globalThis, k)
      : null);
    if (Object.prototype.hasOwnProperty.call(overrides, k)) {
      Object.defineProperty(globalThis, k, {
        value: overrides[k],
        configurable: true,
        writable: true,
      });
    } else {
      delete globalThis[k];
    }
  }
  try {
    return fn();
  } finally {
    for (const [k, desc] of saved.entries()) {
      if (desc) Object.defineProperty(globalThis, k, desc);
      else delete globalThis[k];
    }
  }
}

function attachShellCount(options, env = {}) {
  return withGlobalEnv(env, () => {
    const fur = ShellFur.attach(scene, shellTarget, Object.assign({ shells: 6 }, options || {}));
    const count = fur.meshes.length;
    fur.dispose();
    return count;
  });
}

// Explicit option overrides
assert.equal(attachShellCount({ forcePlatform: 'mobile' }, { innerWidth: 1440 }), 0, 'forcePlatform=mobile disables shells');
assert.equal(attachShellCount({ forcePlatform: 'webgl_mobile' }, { innerWidth: 1440 }), 0, 'forcePlatform=webgl_mobile disables shells');
assert.equal(attachShellCount({ forcePlatform: 'low' }, { innerWidth: 1440 }), 0, 'forcePlatform=low disables shells');
assert.equal(attachShellCount({ forcePlatform: 'desktop' }, { innerWidth: 400 }), 6, 'forcePlatform=desktop forces desktop shells');
assert.equal(attachShellCount({ forcePlatform: 'desktop_glb' }, { innerWidth: 400 }), 6, 'forcePlatform=desktop_glb forces desktop shells');
assert.equal(attachShellCount({ platform: 'mobile' }, { innerWidth: 1440 }), 0, 'platform=mobile disables shells');
assert.equal(attachShellCount({ platform: 'desktop' }, { innerWidth: 400 }), 6, 'platform=desktop enables shells');
assert.equal(attachShellCount({ mobile: true }, { innerWidth: 1440 }), 0, 'mobile=true disables shells');
assert.equal(attachShellCount({ mobile: false }, { innerWidth: 400 }), 6, 'mobile=false enables shells');
assert.equal(attachShellCount({ isMobile: true }, { innerWidth: 1440 }), 0, 'isMobile=true disables shells');
assert.equal(attachShellCount({ isMobile: false }, { innerWidth: 400 }), 6, 'isMobile=false enables shells');

// URL query parameter overrides (?furTier=, ?platform=)
assert.equal(
  attachShellCount({}, { location: { search: '?furTier=mobile' }, innerWidth: 1440 }),
  0,
  '?furTier=mobile disables shells'
);
assert.equal(
  attachShellCount({}, { location: { search: '?furTier=low' }, innerWidth: 1440 }),
  0,
  '?furTier=low disables shells'
);
assert.equal(
  attachShellCount({}, { location: { search: '?platform=webgl_mobile' }, innerWidth: 1440 }),
  0,
  '?platform=webgl_mobile disables shells'
);
assert.equal(
  attachShellCount({}, { location: { search: '?furTier=desktop' }, innerWidth: 400 }),
  6,
  '?furTier=desktop enables shells even on narrow viewport'
);
assert.equal(
  attachShellCount({}, { location: { search: '?platform=desktop_glb' }, innerWidth: 400 }),
  6,
  '?platform=desktop_glb enables shells even on narrow viewport'
);

// Telegram WebApp platform detection
assert.equal(
  attachShellCount({}, { Telegram: { WebApp: { platform: 'android' } }, innerWidth: 1440 }),
  0,
  'Telegram Android WebApp selects mobile tier'
);
assert.equal(
  attachShellCount({}, { Telegram: { WebApp: { platform: 'ios' } }, innerWidth: 1440 }),
  0,
  'Telegram iOS WebApp selects mobile tier'
);
assert.equal(
  attachShellCount({}, { Telegram: { WebApp: { platform: 'tdesktop' } }, innerWidth: 1440 }),
  6,
  'Telegram Desktop WebApp selects desktop tier'
);

// Viewport width & coarse pointer detection
assert.equal(attachShellCount({}, { innerWidth: 900 }), 0, 'innerWidth <= 900 selects mobile tier');
assert.equal(
  attachShellCount({}, {
    innerWidth: 1024,
    matchMedia: (q) => ({ matches: q === '(pointer: coarse)' }),
  }),
  0,
  'coarse pointer with innerWidth <= 1024 selects mobile tier'
);
assert.equal(
  attachShellCount({}, {
    innerWidth: 1280,
    matchMedia: (q) => ({ matches: q === '(pointer: coarse)' }),
  }),
  6,
  'coarse pointer with innerWidth > 1024 keeps desktop tier'
);
assert.equal(
  attachShellCount({}, {
    innerWidth: 1280,
    matchMedia: () => ({ matches: false }),
  }),
  6,
  'wide desktop viewport selects desktop tier'
);

// 3. AFPBRStudio.createShellFurManager: budgets, material pooling, single observer,
//    skinned onBeforeRenderObservable without TypeError, and zero-clone incremental sync
{
  const organicSkin = new BABYLON.PBRMaterial('mgrOrganicSkin', scene);
  const secondary = new BABYLON.PBRMaterial('mgrSecondary', scene);
  const mgrMats = { organicSkin, secondary };
  const keyLight = new BABYLON.DirectionalLight('mgrKey', new BABYLON.Vector3(-0.5, -0.7, -0.4), scene);

  const makeMgrMesh = (name, mat, slot) => {
    const m = makeSkinnedTarget(name);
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

  // 3a. Mobile defaults to 0 shells and registers 0 observers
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

  // 3b. global.__AF_SHELL_BUDGET override still works on mobile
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

  // 3c. Desktop silhouette scoping, material pooling, single observer, and skinned render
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

  // 3d. Zero-clone incremental sync (unchanged + color update)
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

  // 3e. Partial disposeMeshes keeps untouched handles intact
  desktopMgr.disposeMeshes([mEarL, mEarR]);
  assert.equal(desktopMgr.handles.length, 4, 'disposeMeshes removes only dirty-slot handles');
  assert.equal(mEarL.material, organicSkin, 'disposed ear mesh restores original material');
  assert.equal(mEarR.material, organicSkin, 'disposed ear mesh restores original material');
  assert.notEqual(mTail0.material, organicSkin, 'untouched tail mesh keeps fur base material');

  // Re-sync re-attaches only the 2 ears without cloning untouched meshes
  desktopMgr.sync(BABYLON, scene, mgrGroup, mgrState, mgrMats, keyLight);
  assert.equal(desktopMgr.handles.length, 6, 'incremental sync re-attaches only missing silhouette meshes');

  // 3f. Switching finish away from 'fur' and enabling showWeightHeatmap cleanly restores source.material & clears pools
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

// 4. ShellFur shares source morphTargetManager on clones and safely detaches on dispose
{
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
}

// 5. AFPBRStudio.createShadowRig and explicit metadata.furEligible filtering
{
  const organicSkin = new BABYLON.PBRMaterial('shadowOrganicSkin', scene);
  const eyeCornea = new BABYLON.PBRMaterial('matEyeCornea', scene);
  eyeCornea.alpha = 0.2;
  eyeCornea.transparencyMode = BABYLON.PBRMaterial.PBRMATERIAL_ALPHABLEND;
  const mats = { organicSkin, eyeCornea };

  const keyLight2 = new BABYLON.DirectionalLight('key2', new BABYLON.Vector3(-0.55, -0.75, -0.45), scene);
  keyLight2.position = new BABYLON.Vector3(4, 6, 4);
  const shadowRig = AFPBRStudio.createShadowRig(BABYLON, keyLight2, { isMobile: false });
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

  const furMgr = AFPBRStudio.createShellFurManager({ isMobile: false });
  assert.equal(furMgr.isFurredMesh(coatMesh, mats, { showAnatomyUnderlayers: false }), true, 'coat mesh with furEligible=true gets fur');
  assert.equal(furMgr.isFurredMesh(eyeMesh, mats, { showAnatomyUnderlayers: false }), false, 'non-coat mesh with furEligible=false gets zero fur even with organicSkin');
  assert.equal(furMgr.isFurredMesh(skullMesh, mats, { showAnatomyUnderlayers: true }), false, 'underlayer mesh never gets fur');
  assert.equal(furMgr.isFurredMesh(coatMesh, mats, { showAnatomyUnderlayers: true }), false, 'head coat fur hidden during X-ray underlayer mode');

  const legacySilhouetteMesh = BABYLON.MeshBuilder.CreateBox('tailSegLoft_legacy', {}, scene);
  legacySilhouetteMesh.metadata = { defaultMaterial: mats.organicSkin };
  assert.equal(furMgr.isFurredMesh(legacySilhouetteMesh, mats, {}), true, 'fallback to budgeted silhouette zone + organicSkin when furEligible is undefined');
  shadowRig.dispose();
}
scene.dispose();
engine.dispose();

console.log('test_studio_pbr_js: all checks passed');
