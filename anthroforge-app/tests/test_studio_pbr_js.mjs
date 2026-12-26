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

scene.dispose();
engine.dispose();

console.log('test_studio_pbr_js: all checks passed');
