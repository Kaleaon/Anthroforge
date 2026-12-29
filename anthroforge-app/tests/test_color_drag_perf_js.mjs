// Regression tests and 60-step 55,000-vertex Babylon.js NullEngine benchmark
// for coalesced color drags and in-place vertex color buffer updates.
// Run with: node tests/test_color_drag_perf_js.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { createRequire } from 'node:module';
import { performance } from 'node:perf_hooks';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_ROOT = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(APP_ROOT, '..');

const BABYLON = require(path.join(REPO_ROOT, 'anthroforge-v2', 'lib', 'babylon.js'));
const AFSculpt = require(path.join(APP_ROOT, 'telegram-miniapp', 'sculpt.js'));

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

// Reference implementation matching the pre-optimization Color3.Lerp algorithm
function referenceComputeMeshCoatColors(positions, colorRole, colors, activeSpecies, meshName = '') {
  const cPrimary = BABYLON.Color3.FromHexString(colors.primary || '#e09f5a');
  const cSecondary = BABYLON.Color3.FromHexString(colors.secondary || '#fff3e0');
  const cAccent = BABYLON.Color3.FromHexString(colors.accent || '#3b2314');
  const cGlow = BABYLON.Color3.FromHexString(colors.glow || '#06b6d4');
  const cClaws = BABYLON.Color3.FromHexString(colors.claws || '#d4af37');

  const count = positions.length / 3;
  const cols = new Float32Array(count * 4);

  if (colorRole === 'underlayer') {
    const isMuscle = String(meshName || '').toLowerCase().indexOf('muscle') >= 0;
    const ulR = isMuscle ? 0.76 : 0.91;
    const ulG = isMuscle ? 0.24 : 0.87;
    const ulB = isMuscle ? 0.26 : 0.78;
    for (let u = 0; u < count; u++) {
      cols[u * 4] = ulR; cols[u * 4 + 1] = ulG; cols[u * 4 + 2] = ulB; cols[u * 4 + 3] = 1;
    }
    return cols;
  }
  if (colorRole === 'teeth' || colorRole === 'nose' || colorRole === 'pads' || colorRole === 'eyelid') {
    for (let d = 0; d < count; d++) {
      cols[d * 4] = 1; cols[d * 4 + 1] = 1; cols[d * 4 + 2] = 1; cols[d * 4 + 3] = 1;
    }
    return cols;
  }
  if (colorRole === 'sclera') {
    const ivory = new BABYLON.Color3(0.95, 0.96, 0.98);
    for (let i = 0; i < count; i++) {
      cols[i * 4] = ivory.r; cols[i * 4 + 1] = ivory.g; cols[i * 4 + 2] = ivory.b; cols[i * 4 + 3] = 1;
    }
    return cols;
  }
  if (colorRole === 'tongue') {
    for (let t = 0; t < count; t++) {
      cols[t * 4] = 0.78; cols[t * 4 + 1] = 0.34; cols[t * 4 + 2] = 0.38; cols[t * 4 + 3] = 1;
    }
    return cols;
  }
  if (colorRole === 'pupil') {
    for (let p = 0; p < count; p++) {
      cols[p * 4] = 0.05; cols[p * 4 + 1] = 0.05; cols[p * 4 + 2] = 0.07; cols[p * 4 + 3] = 1;
    }
    return cols;
  }
  if (colorRole === 'iris') {
    for (let ir = 0; ir < count; ir++) {
      cols[ir * 4] = cGlow.r; cols[ir * 4 + 1] = cGlow.g; cols[ir * 4 + 2] = cGlow.b; cols[ir * 4 + 3] = 1;
    }
    return cols;
  }
  if (colorRole === 'claws') {
    for (let cl = 0; cl < count; cl++) {
      cols[cl * 4] = cClaws.r; cols[cl * 4 + 1] = cClaws.g; cols[cl * 4 + 2] = cClaws.b; cols[cl * 4 + 3] = 1;
    }
    return cols;
  }
  if (colorRole === 'tuft_secondary') {
    for (let ts = 0; ts < count; ts++) {
      const mix = BABYLON.Color3.Lerp(cPrimary, cSecondary, 0.72);
      cols[ts * 4] = mix.r; cols[ts * 4 + 1] = mix.g; cols[ts * 4 + 2] = mix.b; cols[ts * 4 + 3] = 1;
    }
    return cols;
  }

  for (let v = 0; v < count; v++) {
    const px = positions[v * 3];
    const py = positions[v * 3 + 1];
    const pz = positions[v * 3 + 2];
    let col = cPrimary.clone();

    if (colorRole === 'body') {
      const ventral = clamp((pz - 0.03) * 6.5, 0, 1) * clamp(1 - Math.abs(px) / 0.145, 0, 1) * clamp((py - 0.78) * 3.0, 0, 1);
      col = BABYLON.Color3.Lerp(col, cSecondary, ventral * 0.78);
      const wristSock = clamp((Math.abs(px) - 0.34) / 0.16, 0, 1);
      const ankleSock = clamp((0.28 - py) / 0.24, 0, 1);
      col = BABYLON.Color3.Lerp(col, cAccent, Math.max(wristSock, ankleSock) * 0.65);
    } else if (colorRole === 'head') {
      const muzzleShade = clamp((pz - 0.055) * 7.5, 0, 1) * clamp((1.505 - py) * 10.0, 0, 1);
      const throatShade = clamp((pz - 0.015) * 6.0, 0, 1) * clamp((1.455 - py) * 12.0, 0, 1);
      col = BABYLON.Color3.Lerp(col, cSecondary, Math.max(muzzleShade * 0.75, throatShade * 0.78));
    } else if (colorRole === 'ear_inner') {
      col = BABYLON.Color3.Lerp(cPrimary, cSecondary, 0.80);
    } else if (colorRole === 'ear_outer') {
      const earTip = clamp((py - 1.59) / 0.07, 0, 1);
      col = BABYLON.Color3.Lerp(cPrimary, cAccent, earTip * 0.82);
    } else if (colorRole === 'tail') {
      const distBack = clamp((-pz - 0.12) / 0.38, 0, 1);
      const under = clamp((0.88 - py) * 4.0, 0, 1) * 0.55;
      col = BABYLON.Color3.Lerp(col, cSecondary, under);
      const tipCol = activeSpecies === 'fennec' || activeSpecies === 'wolf' ? cSecondary : cAccent;
      const tailTip = clamp((distBack - 0.62) / 0.38, 0, 1);
      col = BABYLON.Color3.Lerp(col, tipCol, tailTip * 0.88);
    } else if (colorRole === 'limb_lower') {
      const pawSock = clamp((0.35 - py) / 0.30, 0, 1);
      col = BABYLON.Color3.Lerp(col, cAccent, pawSock * 0.68);
    }

    cols[v * 4] = col.r;
    cols[v * 4 + 1] = col.g;
    cols[v * 4 + 2] = col.b;
    cols[v * 4 + 3] = 1.0;
  }
  return cols;
}

function loadStudioLoaderInContext(babylonObj) {
  const ctx = {
    window: null,
    globalThis: null,
    BABYLON: babylonObj,
    document: {
      getElementById: () => null,
      querySelectorAll: () => [],
      createElement: () => ({ style: {}, classList: { add() {}, remove() {} }, appendChild() {}, addEventListener() {} }),
    },
    console, Math, Date, Number, String, Boolean, Object, Array, Set, Map,
    Float32Array, Uint8Array, Uint16Array, Uint32Array, Int32Array,
  };
  ctx.window = ctx;
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  const src = fs.readFileSync(path.join(APP_ROOT, 'telegram-miniapp', 'studio-loader.js'), 'utf8');
  vm.runInContext(src, ctx);
  return ctx.AFStudioLoader;
}

function createAuthoredMesh(scene, name, colorRole, vertexCount) {
  const mesh = new BABYLON.Mesh(name, scene);
  const positions = new Float32Array(vertexCount * 3);
  const indices = new Uint32Array(Math.max(3, Math.floor(vertexCount / 3) * 3));
  for (let v = 0; v < vertexCount; v++) {
    // Deterministic spread covering body, head, ear, tail, and limb coordinates
    const t = v / Math.max(1, vertexCount - 1);
    positions[v * 3] = ((v % 97) / 48 - 1) * 0.55;
    positions[v * 3 + 1] = t * 1.72;
    positions[v * 3 + 2] = (((v * 13) % 89) / 44 - 1) * 0.6;
  }
  for (let i = 0; i < indices.length; i++) indices[i] = i % vertexCount;
  mesh.setVerticesData(BABYLON.VertexBuffer.PositionKind, positions, true);
  mesh.setIndices(indices);
  mesh.metadata = {
    authoredPack: true,
    colorRole,
    sculptable: colorRole === 'head',
  };
  return mesh;
}

// ============================================================================
// 1. Exact RGB equivalence across all 15 colorRoles and species tail variants
// ============================================================================
{
  const engine = new BABYLON.NullEngine();
  const scene = new BABYLON.Scene(engine);
  const loader = loadStudioLoaderInContext(BABYLON);

  const state = {
    activeSpecies: 'fennec',
    showWeightHeatmap: false,
    equipped: {},
    colors: {
      primary: '#d48b47',
      secondary: '#f9ecd8',
      accent: '#2c1910',
      glow: '#14d8e6',
      claws: '#c7a43a',
    },
    accessories: { cheekTufts: false, chestRuff: false, earTufts: false },
  };

  const roles = [
    'body', 'head', 'ear_inner', 'ear_outer', 'tail', 'limb_lower',
    'tuft_secondary', 'pads', 'nose', 'eyelid', 'iris', 'claws',
    'sclera', 'teeth', 'tongue', 'pupil',
  ];
  const meshes = roles.map((r) => createAuthoredMesh(scene, `mesh_${r}`, r, 240));
  meshes.push(createAuthoredMesh(scene, 'head_v5__Skull', 'underlayer', 240));
  meshes.push(createAuthoredMesh(scene, 'head_v5__Muscles', 'underlayer', 240));

  // Initialize loader ctx without triggering GLB fetches by stubbing buildAvatar path
  // Call init with minimal hostContext where getAvatarMeshes returns our meshes.
  Promise.resolve(loader.init({
    state,
    scene,
    materials: {},
    rigNodes: {},
    BONE_HIERARCHY: [],
    BASE_BODY_PROFILES: {},
    PART_CATALOG: [],
    getAvatarMeshes: () => meshes,
    setAvatarMeshes: () => {},
    updateMaterialsFromState: () => {},
    refreshSkinWeightHeatmapView: () => {},
  })).catch(() => {});

  // Initial color fill
  for (const m of meshes) {
    const cols = loader.computeMeshCoatColors(m, m.metadata.colorRole);
    m.setVerticesData(BABYLON.VertexBuffer.ColorKind, cols, true);
    m.metadata.coatColors = cols;
  }

  for (const species of ['fennec', 'wolf', 'dragon', 'leopard']) {
    state.activeSpecies = species;
    state.colors = {
      primary: species === 'dragon' ? '#2f7f5f' : '#c86d3b',
      secondary: '#f2e4c9',
      accent: '#1f1624',
      glow: '#ff3399',
      claws: '#8899aa',
    };
    for (const m of meshes) {
      const role = m.metadata.colorRole;
      const actual = loader.computeMeshCoatColors(m, role);
      const pos = m.getVerticesData(BABYLON.VertexBuffer.PositionKind);
      const expected = referenceComputeMeshCoatColors(pos, role, state.colors, species, m.name);
      assert.equal(actual.length, expected.length, `length mismatch for ${role}/${species}`);
      for (let i = 0; i < expected.length; i++) {
        assert.ok(
          Math.abs(actual[i] - expected[i]) < 1e-6,
          `RGB mismatch for ${role}/${species} at idx ${i}: actual=${actual[i]} expected=${expected[i]}`,
        );
      }
    }
  }

  // Verify cache invalidation on vertex count change
  const bodyMesh = meshes.find((m) => m.metadata.colorRole === 'body');
  const weightsBefore = bodyMesh.metadata.coatBlendWeights;
  assert.ok(weightsBefore instanceof Float32Array && weightsBefore.length === 240 * 2);
  const newPos = new Float32Array(120 * 3);
  for (let i = 0; i < newPos.length; i++) newPos[i] = 0.2;
  bodyMesh.setVerticesData(BABYLON.VertexBuffer.PositionKind, newPos, true);
  const resizedCols = loader.computeMeshCoatColors(bodyMesh, 'body');
  assert.equal(resizedCols.length, 120 * 4);
  assert.equal(bodyMesh.metadata.coatBlendWeights.length, 120 * 2);

  // Verify direct head sculpt invalidation via invalidateCoatBlendWeights + AFSculpt
  const headMesh = meshes.find((m) => m.metadata.colorRole === 'head');
  loader.computeMeshCoatColors(headMesh, 'head');
  assert.ok(headMesh.metadata.coatBlendWeights instanceof Float32Array);
  const headPos = headMesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
  headPos[1] = 1.40;
  headPos[2] = 0.25;
  headMesh.updateVerticesData(BABYLON.VertexBuffer.PositionKind, headPos, true);
  loader.invalidateCoatBlendWeights(headMesh);
  assert.equal(headMesh.metadata.coatBlendWeights, null);
  const sculptedCols = loader.computeMeshCoatColors(headMesh, 'head');
  const sculptedExpected = referenceComputeMeshCoatColors(headPos, 'head', state.colors, state.activeSpecies);
  for (let i = 0; i < 4; i++) {
    assert.ok(Math.abs(sculptedCols[i] - sculptedExpected[i]) < 1e-6);
  }

  // Verify heatmap toggle & sculpt mask refresh preserve coatColors
  let maskRefreshCalls = 0;
  let heatmapRefreshCalls = 0;
  headMesh.metadata.sculptCache = {
    numVerts: 240,
    sculptMask: new Float32Array(240),
  };
  headMesh.metadata.sculptCache.sculptMask[0] = 0.8;

  Promise.resolve(loader.init({
    state,
    scene,
    materials: {},
    rigNodes: {},
    BONE_HIERARCHY: [],
    BASE_BODY_PROFILES: {},
    PART_CATALOG: [],
    sculptController: {
      refreshMeshMaskColors: (mesh) => {
        maskRefreshCalls++;
        assert.equal(mesh, headMesh);
      },
    },
    getAvatarMeshes: () => meshes,
    setAvatarMeshes: () => {},
    updateMaterialsFromState: () => {},
    refreshSkinWeightHeatmapView: () => { heatmapRefreshCalls++; },
  })).catch(() => {});

  state.colors.primary = '#aa3344';
  loader.applyLiveColors(['primary']);
  assert.equal(maskRefreshCalls, 1, 'active sculpt mask must refresh tinted colors on head');
  assert.equal(heatmapRefreshCalls, 0);

  state.showWeightHeatmap = true;
  const heatmapColors = new Float32Array(240 * 4);
  for (let i = 0; i < 240; i++) {
    heatmapColors[i * 4] = 0.0;
    heatmapColors[i * 4 + 1] = 0.0;
    heatmapColors[i * 4 + 2] = 1.0;
    heatmapColors[i * 4 + 3] = 1.0;
  }
  headMesh.setVerticesData(BABYLON.VertexBuffer.ColorKind, heatmapColors, true);
  state.colors.primary = '#3344aa';
  loader.applyLiveColors(['primary']);
  assert.equal(heatmapRefreshCalls, 1, 'heatmap view must refresh when active');
  const expectedAfterHeatmap = referenceComputeMeshCoatColors(
    headMesh.getVerticesData(BABYLON.VertexBuffer.PositionKind),
    'head',
    state.colors,
    state.activeSpecies,
  );
  for (let i = 0; i < expectedAfterHeatmap.length; i++) {
    assert.ok(Math.abs(headMesh.metadata.coatColors[i] - expectedAfterHeatmap[i]) < 1e-6);
  }
  const activeColorBuf = headMesh.getVerticesData(BABYLON.VertexBuffer.ColorKind);
  assert.equal(activeColorBuf[2], 1.0, 'ColorKind buffer must remain heatmap blue while showWeightHeatmap is true');

  engine.dispose();
  console.log('1. Exact RGB equivalence, cache invalidation, mask & heatmap checks passed');
}

// ============================================================================
// 2. Both studio HTML files + shared studio-engine.js: coalescing + dirty colors + single material update
// ============================================================================
const studioEngineSrc = fs.readFileSync(path.join(APP_ROOT, 'telegram-miniapp', 'studio-engine.js'), 'utf8');
{
  // Static guard: color input listener in studio-engine.js must NOT call applyLiveColors synchronously
  const colorListenerMatch = studioEngineSrc.match(/\['primary',\s*'secondary',\s*'accent',\s*'glow',\s*'claws'\]\.forEach\(k => \{\s*document\.getElementById\('col-' \+ k\)\.addEventListener\('input',[\s\S]*?\}\);\s*\}\);/);
  assert.ok(colorListenerMatch, 'studio-engine.js: missing color listener block');
  assert.ok(
    !colorListenerMatch[0].includes('applyLiveColors'),
    'studio-engine.js: color input listener must not call applyLiveColors synchronously',
  );
  assert.ok(
    colorListenerMatch[0].includes('scheduleAvatarUpdate'),
    'studio-engine.js: color input listener must route through scheduleAvatarUpdate',
  );
}

for (const relPath of [
  'anthroforge-app/telegram-miniapp/index.html',
  'anthroforge-v2/anthroforge_3d_pro_v2.html',
]) {
  const html = fs.readFileSync(path.join(REPO_ROOT, relPath), 'utf8');
  assert.ok(html.includes('studio-engine.js'), `${relPath}: expected studio-engine.js script include`);
  const scriptMatches = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
  assert.ok(scriptMatches.length >= 1, `expected inline script in ${relPath}`);

  // Runtime check in VM with a mock AFStudioLoader installed
  const elements = new Map();
  const domListeners = [];
  const makeEl = (id = '') => {
    const listeners = {};
    return {
      id, value: '', textContent: '', innerHTML: '', checked: true, style: {}, dataset: {},
      classList: { add() {}, remove() {}, toggle() {} },
      addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
      dispatch(ev, extra = {}) {
        for (const fn of (listeners[ev] || [])) fn({ target: this, currentTarget: this, preventDefault() {}, ...extra });
      },
      appendChild() {}, setAttribute() {}, getAttribute() { return ''; },
      querySelectorAll() { return []; },
      select() {}, remove() {}, click() { this.dispatch('click'); },
    };
  };
  const getEl = (id) => {
    if (!elements.has(id)) elements.set(id, makeEl(id));
    return elements.get(id);
  };

  let nextRafId = 1;
  const rafQueue = new Map();
  const requestAnimationFrame = (fn) => { const id = nextRafId++; rafQueue.set(id, fn); return id; };
  const cancelAnimationFrame = (id) => { rafQueue.delete(id); };
  const flushRaf = () => {
    const entries = [...rafQueue.entries()];
    rafQueue.clear();
    for (const [, fn] of entries) fn(16);
  };

  const loaderCalls = [];
  let materialUpdateCalls = 0;
  let capturedHostCtx = null;

  const mockStudioLoader = {
    init(hostCtx) {
      capturedHostCtx = hostCtx;
    },
    buildAvatar() {},
    applyLiveSliders() {},
    applyLiveColors(dirtyColors, opts) {
      loaderCalls.push({ dirtyColors: dirtyColors ? [...dirtyColors] : null, opts: opts || {} });
      if (!(opts && opts.skipMaterials) && capturedHostCtx && typeof capturedHostCtx.updateMaterialsFromState === 'function') {
        capturedHostCtx.updateMaterialsFromState();
      }
    },
    handleEquipPart() { return false; },
    applySpeciesAccessories() {},
    decoratePartCardsDom() {},
    syncCanonicalControlsFromState() {},
    syncAdultGateUI() {},
  };

  const AFShareCode = require(path.join(APP_ROOT, 'telegram-miniapp', 'sharecode.js'));
  const AFVocabulary = require(path.join(APP_ROOT, 'telegram-miniapp', 'vocabulary.js'));
  const AFPresets = require(path.join(APP_ROOT, 'telegram-miniapp', 'presets.js'));
  const AFRecord = require(path.join(APP_ROOT, 'telegram-miniapp', 'record.js'));
  const AFPBRStudio = require(path.join(APP_ROOT, 'telegram-miniapp', 'pbr_studio.js'));
  const AFAvatarPipeline = require(path.join(APP_ROOT, 'telegram-miniapp', 'avatar_pipeline.js'));

  const trackedPBRStudio = Object.assign({}, AFPBRStudio, {
    updatePBRMaterialsFromState(...args) {
      materialUpdateCalls++;
      return AFPBRStudio.updatePBRMaterialsFromState(...args);
    },
  });

  const engine = new BABYLON.NullEngine();
  const context = {
    BABYLON: Object.assign({}, BABYLON, {
      Engine: Object.assign(function () { return engine; }, BABYLON.Engine),
      ArcRotateCamera: class { constructor() { this.target = new BABYLON.Vector3(); } attachControl() {} detachControl() {} },
      GlowLayer: class {},
      Texture: Object.assign(class { constructor() {} }, BABYLON.Texture),
      RawTexture: class { constructor() {} },
      RawCubeTexture: class { constructor() {} },
    }),
    AFShareCode, AFVocabulary, AFPresets, AFRecord, AFSculpt,
    AFPBRStudio: trackedPBRStudio,
    AFAvatarPipeline,
    AFStudioLoader: mockStudioLoader,
    console, Math, Date, Number, String, Boolean, Object, Array, Set, Map,
    Float32Array, Uint8Array, Uint16Array, Uint32Array, Int8Array, Int32Array, DataView, ArrayBuffer,
    TextEncoder, TextDecoder, Blob, Response,
    URL: { createObjectURL: () => 'blob:mock', revokeObjectURL: () => {} },
    performance: { now: () => 0 },
    setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
    requestAnimationFrame, cancelAnimationFrame,
    navigator: {}, devicePixelRatio: 1,
    document: {
      getElementById: getEl,
      querySelectorAll: () => [],
      createElement: () => makeEl(),
      addEventListener: (ev, fn) => { if (ev === 'DOMContentLoaded') domListeners.push(fn); },
      documentElement: { style: { setProperty() {} } },
      head: { appendChild() {} },
      body: { classList: { add() {} }, appendChild() {} },
    },
    addEventListener: (ev, fn) => { if (ev === 'DOMContentLoaded') domListeners.push(fn); },
  };
  context.window = context;
  context.globalThis = context;
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(APP_ROOT, 'telegram-miniapp', 'record.js'), 'utf8'), context);
  vm.runInContext(studioEngineSrc, context);

  for (let i = 0; i < scriptMatches.length; i++) {
    vm.runInContext(scriptMatches[i][1], context);
  }
  domListeners.forEach((fn) => fn());
  flushRaf();

  // Drag glow 20 times in one frame -> 0 sync calls, 1 rAF, 1 applyLiveColors(['glow']), 1 material update
  loaderCalls.length = 0;
  materialUpdateCalls = 0;
  const colGlow = getEl('col-glow');
  for (let i = 0; i < 20; i++) {
    colGlow.value = '#00ccff';
    colGlow.dispatch('input');
  }
  assert.equal(loaderCalls.length, 0, `${relPath}: glow input must not invoke applyLiveColors synchronously`);
  assert.equal(rafQueue.size, 1, `${relPath}: 20 glow inputs must coalesce into 1 rAF`);
  flushRaf();
  assert.equal(loaderCalls.length, 1);
  assert.deepEqual(loaderCalls[0].dirtyColors, ['glow']);
  assert.equal(loaderCalls[0].opts.skipMaterials, true);
  assert.equal(materialUpdateCalls, 1, `${relPath}: updateMaterialsFromState must be called once per frame`);

  // Drag primary + claws in the same frame -> 1 rAF, dirtyColors contains both, 1 material update
  loaderCalls.length = 0;
  materialUpdateCalls = 0;
  const colPrimary = getEl('col-primary');
  const colClaws = getEl('col-claws');
  for (let i = 0; i < 15; i++) {
    colPrimary.value = '#aa5522';
    colPrimary.dispatch('input');
    colClaws.value = '#223344';
    colClaws.dispatch('input');
  }
  assert.equal(loaderCalls.length, 0);
  assert.equal(rafQueue.size, 1);
  flushRaf();
  assert.equal(loaderCalls.length, 1);
  assert.deepEqual(loaderCalls[0].dirtyColors.sort(), ['claws', 'primary']);
  assert.equal(materialUpdateCalls, 1);

  engine.dispose();
  console.log(`2. Coalesced color-drag integration passed for ${relPath}`);
}

// ============================================================================
// 3. 60-step 55,000-vertex Node + Babylon.js NullEngine benchmark
// ============================================================================
{
  const engine = new BABYLON.NullEngine();
  const scene = new BABYLON.Scene(engine);

  // Instrument Color3 allocations and VertexBuffer setVerticesData/updateVerticesData calls
  let color3Allocs = 0;
  const OrigColor3 = BABYLON.Color3;
  const TrackedColor3 = new Proxy(OrigColor3, {
    construct(target, args, newTarget) {
      color3Allocs++;
      return Reflect.construct(target, args, newTarget);
    },
  });
  const origFromHex = OrigColor3.FromHexString.bind(OrigColor3);
  TrackedColor3.FromHexString = (hex) => {
    color3Allocs++;
    return origFromHex(hex);
  };
  const origLerp = OrigColor3.Lerp.bind(OrigColor3);
  TrackedColor3.Lerp = (a, b, t) => {
    color3Allocs++;
    return origLerp(a, b, t);
  };

  const trackedBabylon = Object.assign({}, BABYLON, { Color3: TrackedColor3 });
  const loader = loadStudioLoaderInContext(trackedBabylon);

  const state = {
    activeSpecies: 'fennec',
    showWeightHeatmap: false,
    equipped: {},
    colors: {
      primary: '#e09f5a',
      secondary: '#fff3e0',
      accent: '#3b2314',
      glow: '#06b6d4',
      claws: '#d4af37',
    },
    accessories: { cheekTufts: false, chestRuff: false, earTufts: false },
  };

  const bodyMesh = createAuthoredMesh(scene, 'makehuman_hm08_body', 'body', 55000);
  const irisMesh = createAuthoredMesh(scene, 'eye_iris', 'iris', 512);
  const clawsMesh = createAuthoredMesh(scene, 'hand_claws', 'claws', 512);
  const scleraMesh = createAuthoredMesh(scene, 'eyeball', 'sclera', 512);
  const teethMesh = createAuthoredMesh(scene, 'teeth', 'teeth', 512);
  const tongueMesh = createAuthoredMesh(scene, 'tongue', 'tongue', 256);
  const pupilMesh = createAuthoredMesh(scene, 'pupil', 'pupil', 256);
  const allMeshes = [bodyMesh, irisMesh, clawsMesh, scleraMesh, teethMesh, tongueMesh, pupilMesh];

  const stats = {
    setColorByRole: {},
    updateColorByRole: {},
    getPositionsByRole: {},
  };
  const resetBenchStats = () => {
    stats.setColorByRole = {};
    stats.updateColorByRole = {};
    stats.getPositionsByRole = {};
    color3Allocs = 0;
  };

  for (const m of allMeshes) {
    const role = m.metadata.colorRole;
    const origSet = m.setVerticesData.bind(m);
    const origUpdate = m.updateVerticesData.bind(m);
    const origGet = m.getVerticesData.bind(m);
    m.setVerticesData = (kind, data, updatable, stride) => {
      if (kind === BABYLON.VertexBuffer.ColorKind) {
        stats.setColorByRole[role] = (stats.setColorByRole[role] || 0) + 1;
      }
      return origSet(kind, data, updatable, stride);
    };
    m.updateVerticesData = (kind, data, updateExtends, makeItUnique) => {
      if (kind === BABYLON.VertexBuffer.ColorKind) {
        stats.updateColorByRole[role] = (stats.updateColorByRole[role] || 0) + 1;
      }
      return origUpdate(kind, data, updateExtends, makeItUnique);
    };
    m.getVerticesData = (kind, copyWhenShared, forceCopy) => {
      if (kind === BABYLON.VertexBuffer.PositionKind) {
        stats.getPositionsByRole[role] = (stats.getPositionsByRole[role] || 0) + 1;
      }
      return origGet(kind, copyWhenShared, forceCopy);
    };
  }

  Promise.resolve(loader.init({
    state,
    scene,
    materials: {},
    rigNodes: {},
    BONE_HIERARCHY: [],
    BASE_BODY_PROFILES: {},
    PART_CATALOG: [],
    getAvatarMeshes: () => allMeshes,
    setAvatarMeshes: () => {},
    updateMaterialsFromState: () => {},
    refreshSkinWeightHeatmapView: () => {},
  })).catch(() => {});

  // Initial import color pass
  for (const m of allMeshes) {
    const cols = loader.computeMeshCoatColors(m, m.metadata.colorRole);
    m.setVerticesData(BABYLON.VertexBuffer.ColorKind, cols, true);
    m.metadata.coatColors = cols;
  }

  const initialBodyCoatBuffer = bodyMesh.metadata.coatColors;
  const initialIrisCoatBuffer = irisMesh.metadata.coatColors;

  function percentile(sorted, p) {
    const idx = Math.min(sorted.length - 1, Math.floor((p / 100) * sorted.length));
    return sorted[idx];
  }

  // 3a. 60-step primary drag
  resetBenchStats();
  const primaryTimes = [];
  for (let step = 0; step < 60; step++) {
    const r = (40 + step * 3).toString(16).padStart(2, '0');
    state.colors.primary = `#${r}8844`;
    const t0 = performance.now();
    loader.applyLiveColors(['primary']);
    primaryTimes.push(performance.now() - t0);
    assert.strictEqual(bodyMesh.metadata.coatColors, initialBodyCoatBuffer, 'coatColors Float32Array must be reused in place');
  }
  const primaryColor3PerTick = color3Allocs / 60;
  const primarySorted = [...primaryTimes].sort((a, b) => a - b);
  const primaryAvg = primaryTimes.reduce((a, b) => a + b, 0) / primaryTimes.length;
  const primaryP95 = percentile(primarySorted, 95);

  assert.equal(stats.setColorByRole.body || 0, 0, '0 VertexBuffer recreations via setVerticesData');
  assert.equal(stats.updateColorByRole.body || 0, 60, '60/60 in-place updates via updateVerticesData on primary drag');
  assert.equal(stats.updateColorByRole.iris || 0, 0, 'iris must not update on primary drag');
  assert.equal(stats.updateColorByRole.claws || 0, 0, 'claws must not update on primary drag');
  assert.equal(stats.updateColorByRole.sclera || 0, 0, 'constant sclera must not update');
  assert.equal(stats.updateColorByRole.teeth || 0, 0, 'constant teeth must not update');
  assert.equal(stats.updateColorByRole.tongue || 0, 0, 'constant tongue must not update');
  assert.equal(stats.updateColorByRole.pupil || 0, 0, 'constant pupil must not update');
  assert.equal(stats.getPositionsByRole.body || 0, 0, 'cached coatBlendWeights must avoid re-reading PositionKind');
  assert.ok(primaryColor3PerTick < 10, `expected < 10 Color3 allocations/tick, got ${primaryColor3PerTick}`);
  assert.ok(primaryP95 < 16.67, `expected primary drag p95 < 16.67 ms, got ${primaryP95.toFixed(3)} ms`);

  // 3b. 60-step glow drag
  resetBenchStats();
  const glowTimes = [];
  for (let step = 0; step < 60; step++) {
    const b = (80 + step * 2).toString(16).padStart(2, '0');
    state.colors.glow = `#11aa${b}`;
    const t0 = performance.now();
    loader.applyLiveColors(['glow']);
    glowTimes.push(performance.now() - t0);
    assert.strictEqual(irisMesh.metadata.coatColors, initialIrisCoatBuffer, 'iris coatColors Float32Array must be reused');
  }
  const glowSorted = [...glowTimes].sort((a, b) => a - b);
  const glowAvg = glowTimes.reduce((a, b) => a + b, 0) / glowTimes.length;
  const glowP95 = percentile(glowSorted, 95);

  assert.equal(stats.setColorByRole.body || 0, 0);
  assert.equal(stats.updateColorByRole.body || 0, 0, '0 body recomputations on glow drag');
  assert.equal(stats.setColorByRole.iris || 0, 0, '0 iris setVerticesData calls on glow drag');
  assert.equal(stats.updateColorByRole.iris || 0, 60, '60/60 in-place iris updates on glow drag');
  assert.equal(stats.updateColorByRole.claws || 0, 0);
  assert.ok(glowP95 < 16.67, `expected glow drag p95 < 16.67 ms, got ${glowP95.toFixed(3)} ms`);

  // 3c. 60-step claws drag
  resetBenchStats();
  for (let step = 0; step < 60; step++) {
    const g = (60 + step * 2).toString(16).padStart(2, '0');
    state.colors.claws = `#aa${g}33`;
    loader.applyLiveColors(['claws']);
  }
  assert.equal(stats.updateColorByRole.body || 0, 0, '0 body recomputations on claws drag');
  assert.equal(stats.updateColorByRole.iris || 0, 0);
  assert.equal(stats.setColorByRole.claws || 0, 0);
  assert.equal(stats.updateColorByRole.claws || 0, 60);

  // 3d. Backward compatibility: applyLiveColors() with no arguments updates all non-constant roles, skips constant roles
  resetBenchStats();
  loader.applyLiveColors();
  assert.equal(stats.updateColorByRole.body || 0, 1);
  assert.equal(stats.updateColorByRole.iris || 0, 1);
  assert.equal(stats.updateColorByRole.claws || 0, 1);
  assert.equal(stats.updateColorByRole.sclera || 0, 0);
  assert.equal(stats.updateColorByRole.teeth || 0, 0);
  assert.equal(stats.updateColorByRole.tongue || 0, 0);
  assert.equal(stats.updateColorByRole.pupil || 0, 0);

  engine.dispose();
  console.log(
    `3. 60-step 55k-vert NullEngine benchmark passed: ` +
    `primary avg=${primaryAvg.toFixed(3)}ms p95=${primaryP95.toFixed(3)}ms (${primaryColor3PerTick} Color3/tick), ` +
    `glow avg=${glowAvg.toFixed(3)}ms p95=${glowP95.toFixed(3)}ms`,
  );
}

console.log('test_color_drag_perf_js: all checks passed');
