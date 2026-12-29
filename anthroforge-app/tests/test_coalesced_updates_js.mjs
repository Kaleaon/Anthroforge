import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

import AFSculpt from '../telegram-miniapp/sculpt.js';
import AFShareCode from '../telegram-miniapp/sharecode.js';
import AFVocabulary from '../telegram-miniapp/vocabulary.js';
import AFPresets from '../telegram-miniapp/presets.js';
import AFRecord from '../telegram-miniapp/record.js';
import AFPBRStudio from '../telegram-miniapp/pbr_studio.js';
import AFAvatarPipeline from '../telegram-miniapp/avatar_pipeline.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../..');

function createHarness(htmlRelPath) {
  const html = fs.readFileSync(path.join(REPO_ROOT, htmlRelPath), 'utf8');
  const scriptMatches = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
  assert.ok(scriptMatches.length >= 1, `expected inline script in ${htmlRelPath}`);

  const stats = { disposed: 0, disposedSlots: {}, setColor: 0, updateColor: 0 };
  const resetStats = () => {
    stats.disposed = 0;
    stats.disposedSlots = {};
    stats.setColor = 0;
    stats.updateColor = 0;
  };

  class Vector3 {
    constructor(x = 0, y = 0, z = 0) { this.x = x; this.y = y; this.z = z; }
    set(x, y, z) { this.x = x; this.y = y; this.z = z; return this; }
    setAll(v) { this.x = v; this.y = v; this.z = v; return this; }
    clone() { return new Vector3(this.x, this.y, this.z); }
    static Distance(a, b) { return Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z); }
    static DistanceSquared(a, b) { const dx = a.x - b.x, dy = a.y - b.y, dz = a.z - b.z; return dx * dx + dy * dy + dz * dz; }
    static TransformCoordinates(v, m) { return new Vector3(v.x * m.sx + m.tx, v.y * m.sy + m.ty, v.z * m.sz + m.tz); }
    static Minimize(a, b) { return new Vector3(Math.min(a.x, b.x), Math.min(a.y, b.y), Math.min(a.z, b.z)); }
    static Maximize(a, b) { return new Vector3(Math.max(a.x, b.x), Math.max(a.y, b.y), Math.max(a.z, b.z)); }
  }
  class Color3 {
    constructor(r = 0, g = 0, b = 0) { this.r = r; this.g = g; this.b = b; }
    clone() { return new Color3(this.r, this.g, this.b); }
    scale(s) { return new Color3(this.r * s, this.g * s, this.b * s); }
    toLinearSpace() { return new Color3(this.r, this.g, this.b); }
    static Black() { return new Color3(0, 0, 0); }
    static Lerp(a, b, t) { return new Color3(a.r + (b.r - a.r) * t, a.g + (b.g - a.g) * t, a.b + (b.b - a.b) * t); }
    static FromHexString(hex) {
      const h = (hex || '#ffffff').replace('#', '');
      return new Color3(
        parseInt(h.slice(0, 2), 16) / 255,
        parseInt(h.slice(2, 4), 16) / 255,
        parseInt(h.slice(4, 6), 16) / 255,
      );
    }
  }
  class Color4 { constructor(r = 0, g = 0, b = 0, a = 1) { this.r = r; this.g = g; this.b = b; this.a = a; } }
  class Matrix {
    constructor(sx = 1, sy = 1, sz = 1, tx = 0, ty = 0, tz = 0) {
      this.sx = sx; this.sy = sy; this.sz = sz; this.tx = tx; this.ty = ty; this.tz = tz;
    }
    get m() {
      return new Float32Array([
        this.sx, 0, 0, 0, 0, this.sy, 0, 0,
        0, 0, this.sz, 0, this.tx, this.ty, this.tz, 1,
      ]);
    }
    getTranslation() { return new Vector3(this.tx, this.ty, this.tz); }
    clone() { return new Matrix(this.sx, this.sy, this.sz, this.tx, this.ty, this.tz); }
    multiply(parent) {
      return new Matrix(
        this.sx * parent.sx, this.sy * parent.sy, this.sz * parent.sz,
        this.tx * parent.sx + parent.tx, this.ty * parent.sy + parent.ty, this.tz * parent.sz + parent.tz,
      );
    }
    static Compose(s, _q, p) { return new Matrix(s.x, s.y, s.z, p.x, p.y, p.z); }
  }
  class TransformNode {
    constructor(name) {
      this.name = name; this.parent = null;
      this.position = new Vector3(); this.rotation = new Vector3(); this.scaling = new Vector3(1, 1, 1);
      this._world = new Matrix();
    }
    computeWorldMatrix() {
      const local = Matrix.Compose(this.scaling, null, this.position);
      this._world = this.parent ? local.multiply(this.parent.computeWorldMatrix()) : local;
      return this._world;
    }
    getWorldMatrix() { return this._world; }
    getAbsolutePosition() { const w = this.computeWorldMatrix(); return new Vector3(w.tx, w.ty, w.tz); }
  }
  class MockMesh extends TransformNode {
    constructor(name, positions = [], indices = []) {
      super(name);
      this._buffers = { position: Float32Array.from(positions), normal: new Float32Array(positions.length) };
      this._indices = Uint32Array.from(indices);
      this.metadata = null;
      this.disposed = false;
    }
    isDisposed() { return this.disposed; }
    isVerticesDataPresent(kind) { return !!this._buffers[kind]; }
    getVerticesData(kind) { return this._buffers[kind] ? Float32Array.from(this._buffers[kind]) : null; }
    setVerticesData(kind, data) {
      if (kind === 'color') stats.setColor++;
      this._buffers[kind] = Float32Array.from(data);
    }
    updateVerticesData(kind, data) {
      if (kind === 'color') stats.updateColor++;
      this._buffers[kind] = Float32Array.from(data);
    }
    getIndices() { return this._indices; }
    setIndices(indices) { this._indices = Uint32Array.from(indices); }
    getTotalVertices() { return this._buffers.position.length / 3; }
    bakeTransformIntoVertices(m) {
      const p = this._buffers.position;
      for (let i = 0; i < p.length; i += 3) {
        p[i] = p[i] * m.sx + m.tx;
        p[i + 1] = p[i + 1] * m.sy + m.ty;
        p[i + 2] = p[i + 2] * m.sz + m.tz;
      }
    }
    dispose() {
      this.disposed = true;
      if (this.metadata && this.metadata.slot) {
        stats.disposed++;
        stats.disposedSlots[this.metadata.slot] = (stats.disposedSlots[this.metadata.slot] || 0) + 1;
      }
    }
  }
  MockMesh.DOUBLESIDE = 2;
  class VertexData {
    applyToMesh(mesh) {
      if (this.positions) mesh.setVerticesData('position', this.positions);
      if (this.normals) mesh.setVerticesData('normal', this.normals);
      if (this.uvs) mesh.setVerticesData('uv', this.uvs);
      if (this.colors) mesh.setVerticesData('color', this.colors);
      if (this.indices) mesh.setIndices(this.indices);
    }
  }
  const makeDummyPrim = (name, verts = 12) => {
    const pos = new Float32Array(verts * 3);
    const idx = [];
    for (let i = 0; i + 2 < verts; i++) idx.push(0, i + 1, i + 2);
    return new MockMesh(name, pos, idx);
  };
  const BABYLON = {
    Vector3, Color3, Color4, Matrix, TransformNode,
    Quaternion: { Identity: () => ({}) },
    PointerEventTypes: { POINTERDOWN: 1, POINTERMOVE: 2, POINTERUP: 4 },
    VertexBuffer: { PositionKind: 'position', NormalKind: 'normal', ColorKind: 'color', UVKind: 'uv', MatricesIndicesKind: 'mi', MatricesWeightsKind: 'mw' },
    Mesh: MockMesh,
    VertexData,
    Engine: Object.assign(
      class { runRenderLoop() {} resize() {} setHardwareScalingLevel() {} },
      { TEXTUREFORMAT_RGBA: 5, TEXTURETYPE_UNSIGNED_INT: 0 },
    ),
    Scene: class {
      constructor() { this.onPointerObservable = { add() {} }; }
      registerBeforeRender() {}
      render() {}
    },
    ArcRotateCamera: class { constructor() { this.target = new Vector3(); } attachControl() {} detachControl() {} },
    HemisphericLight: class {}, DirectionalLight: class {}, PointLight: class {}, GlowLayer: class {},
    Texture: Object.assign(
      class { constructor() {} },
      { TRILINEAR_SAMPLINGMODE: 3, WRAP_ADDRESSMODE: 1 },
    ),
    RawTexture: class { constructor() {} },
    RawCubeTexture: class { constructor() {} },
    StandardMaterial: class { constructor() { this.diffuseColor = new Color3(1, 1, 1); } },
    PBRMaterial: Object.assign(
      class {
        constructor(name) {
          this.name = name || '';
          this.albedoColor = new Color3(1, 1, 1);
          this.emissiveColor = new Color3(0, 0, 0);
          this.sheen = { isEnabled: false, albedoScaling: false, intensity: 0, roughness: 0, color: new Color3(1, 1, 1) };
          this.clearCoat = { isEnabled: false, intensity: 0, roughness: 0, indexOfRefraction: 1.5 };
          this.anisotropy = { isEnabled: false, intensity: 0 };
          this.subSurface = { isRefractionEnabled: false, indexOfRefraction: 1.5, refractionIntensity: 0 };
        }
      },
      { PBRMATERIAL_ALPHABLEND: 2 },
    ),
    FresnelParameters: class {}, Skeleton: class {},
    Bone: class { linkTransformNode() {} updateMatrix() {} setRestMatrix() {} },
    MeshBuilder: {
      CreateCylinder: (n) => makeDummyPrim(n, 16),
      CreateTorus: (n) => makeDummyPrim(n, 16),
      CreatePolyhedron: (n) => makeDummyPrim(n, 8),
      CreateSphere: (n) => makeDummyPrim(n, 16),
      CreateTube: (n) => makeDummyPrim(n, 16),
      CreateRibbon: (n) => makeDummyPrim(n, 16),
    },
  };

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
  const requestAnimationFrame = (fn) => {
    const id = nextRafId++;
    rafQueue.set(id, fn);
    return id;
  };
  const cancelAnimationFrame = (id) => { rafQueue.delete(id); };
  const flushRaf = () => {
    const entries = [...rafQueue.entries()];
    rafQueue.clear();
    for (const [, fn] of entries) fn(16);
  };

  const createMockStudioLoader = () => {
    let hostCtx = null;
    let lastCoatColors = null;
    let coatColorsQueued = false;

    const SLOT_MESH_SPECS = [
      { slot: 'head', bone: 'Head', count: 6, names: ['headSnoutLoft'] },
      { slot: 'torso', bone: 'Chest', count: 10, names: ['chestLoft', 'pelvisLoft', 'abdomenLoft'] },
      { slot: 'ears', bone: 'Ear_L', count: 4 },
      { slot: 'armL', bone: 'Shoulder_L', count: 8 },
      { slot: 'armR', bone: 'Shoulder_R', count: 8 },
      { slot: 'legL', bone: 'Hip_L', count: 10 },
      { slot: 'legR', bone: 'Hip_R', count: 10 },
      { slot: 'tail', bone: 'Tail_1', count: 8 },
    ];

    const computeCoatColors = (vertCount, colors) => {
      const p = Color3.FromHexString(colors.primary);
      const s = Color3.FromHexString(colors.secondary);
      const a = Color3.FromHexString(colors.accent);
      const out = new Float32Array(vertCount * 4);
      for (let i = 0; i < vertCount; i++) {
        const t = vertCount > 1 ? i / (vertCount - 1) : 0;
        const c = i % 3 === 0 ? p : (i % 3 === 1 ? Color3.Lerp(p, s, t) : Color3.Lerp(p, a, t));
        out[i * 4] = c.r;
        out[i * 4 + 1] = c.g;
        out[i * 4 + 2] = c.b;
        out[i * 4 + 3] = 1.0;
      }
      return out;
    };

    const buildSlotMeshes = (spec) => {
      const built = [];
      for (let i = 0; i < spec.count; i++) {
        const name = (spec.names && spec.names[i]) || `${spec.slot}_part_${i}`;
        const mesh = makeDummyPrim(name, 16);
        const coatCols = computeCoatColors(mesh.getTotalVertices(), hostCtx.state.colors);
        mesh.setVerticesData('color', coatCols);
        mesh.metadata = { slot: spec.slot, coatColors: Float32Array.from(coatCols) };
        hostCtx.attachPartMesh(mesh, spec.bone, hostCtx.materials.organicSkin, spec.slot);
        built.push(mesh);
      }
      return built;
    };

    const snapshotCoatColors = () => ({
      primary: hostCtx.state.colors.primary,
      secondary: hostCtx.state.colors.secondary,
      accent: hostCtx.state.colors.accent,
    });

    const buildAvatar = (slotNames) => {
      if (!hostCtx) return;
      const slotsToBuild = Array.isArray(slotNames) && slotNames.length > 0 ? new Set(slotNames) : null;
      const existing = hostCtx.getAvatarMeshes();
      if (slotsToBuild) {
        const kept = [];
        for (const m of existing) {
          if (slotsToBuild.has(m.metadata?.slot)) m.dispose();
          else kept.push(m);
        }
        hostCtx.setAvatarMeshes(kept);
        for (const spec of SLOT_MESH_SPECS) {
          if (slotsToBuild.has(spec.slot)) buildSlotMeshes(spec);
        }
      } else {
        existing.forEach((m) => m.dispose());
        hostCtx.setAvatarMeshes([]);
        for (const spec of SLOT_MESH_SPECS) buildSlotMeshes(spec);
      }
      lastCoatColors = snapshotCoatColors();
      hostCtx.updateMaterialsFromState();
      hostCtx.refreshSkinWeightHeatmapView();
      hostCtx.updatePolyCounter();
    };

    return {
      init(ctx) {
        hostCtx = ctx;
        buildAvatar();
      },
      buildAvatar,
      applyLiveColors(dirtyColors, options) {
        if (!hostCtx) return;
        const curr = snapshotCoatColors();
        const coatChanged = !lastCoatColors ||
          curr.primary !== lastCoatColors.primary ||
          curr.secondary !== lastCoatColors.secondary ||
          curr.accent !== lastCoatColors.accent;
        const hasCoatDirty = !Array.isArray(dirtyColors) ||
          dirtyColors.some((c) => c === 'primary' || c === 'secondary' || c === 'accent');
        if (coatColorsQueued || (options && options.skipMaterials)) {
          coatColorsQueued = false;
          if (hasCoatDirty && coatChanged) {
            for (const m of hostCtx.getAvatarMeshes()) {
              const cols = computeCoatColors(m.getTotalVertices(), hostCtx.state.colors);
              m.metadata.coatColors = Float32Array.from(cols);
              if (!m.metadata.heatmapActive) {
                m.updateVerticesData('color', cols);
              }
            }
            lastCoatColors = curr;
          }
          return;
        }
        if (coatChanged) {
          coatColorsQueued = true;
          context.__TEST_AF.scheduleAvatarUpdate({ materials: true, coatColors: true });
        } else {
          context.__TEST_AF.scheduleAvatarUpdate({ materials: true });
        }
      },
      applyLiveSliders() {
        if (!hostCtx) return;
        context.__TEST_AF.scheduleAvatarUpdate({ slots: ['head'] });
      },
      handleEquipPart(partId, targetSlotKey, origEquipFn) {
        if (typeof origEquipFn === 'function') origEquipFn(partId, targetSlotKey);
      },
      decoratePartCardsDom() {},
      applySpeciesAccessories() {},
      syncCanonicalControlsFromState() {},
      syncAdultGateUI() {},
    };
  };

  const context = {
    BABYLON, AFShareCode, AFVocabulary, AFPresets, AFRecord, AFSculpt, AFPBRStudio,
    AFStudioLoader: createMockStudioLoader(),
    console, Math, Date, Number, String, Boolean, Object, Array, Set, Map,
    Float32Array, Uint8Array, Uint16Array, Uint32Array, Int8Array, Int32Array, DataView, ArrayBuffer,
    TextEncoder, TextDecoder, Blob, Response, CompressionStream, DecompressionStream,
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
  context.AFAvatarPipeline = AFAvatarPipeline;
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(REPO_ROOT, 'anthroforge-app/telegram-miniapp/record.js'), 'utf8'), context);
  vm.runInContext(fs.readFileSync(path.join(REPO_ROOT, 'anthroforge-app/telegram-miniapp/plan_rigs.js'), 'utf8'), context);
  vm.runInContext(fs.readFileSync(path.join(REPO_ROOT, 'anthroforge-app/telegram-miniapp/studio-engine.js'), 'utf8'), context);

  for (let i = 0; i < scriptMatches.length; i++) {
    vm.runInContext(scriptMatches[i][1], context);
  }
  domListeners.forEach((fn) => fn());
  flushRaf();
  assert.ok(context.__afStudio, `expected window.__afStudio in ${htmlRelPath}`);
  context.__TEST_AF = context.__afStudio;

  return { context, __AF: context.__TEST_AF, getEl, stats, resetStats, flushRaf, rafQueue };
}

for (const relPath of [
  'anthroforge-v2/anthroforge_3d_pro_v2.html',
  'anthroforge-app/telegram-miniapp/index.html',
]) {
  const { __AF, getEl, stats, resetStats, flushRaf, rafQueue } = createHarness(relPath);

  const initialMeshes = __AF.getAvatarMeshes();
  const headCount = initialMeshes.filter((m) => m.metadata?.slot === 'head').length;
  const nonHeadBefore = initialMeshes.filter((m) => m.metadata?.slot !== 'head');
  assert.ok(headCount > 0 && nonHeadBefore.length === 58, `${relPath}: expected 58 non-head meshes, got ${nonHeadBefore.length}`);

  // 1. 60-event col-glow and col-claws drag: coalesced to 1 rAF, 0 disposals, 0 ColorKind writes
  resetStats();
  const colGlow = getEl('col-glow');
  const colClaws = getEl('col-claws');
  for (let i = 0; i < 60; i++) {
    colGlow.value = '#11aaee';
    colGlow.dispatch('input');
    colClaws.value = '#223344';
    colClaws.dispatch('input');
  }
  assert.equal(rafQueue.size, 1, `${relPath}: 120 color events must coalesce into 1 rAF`);
  flushRaf();
  assert.equal(stats.disposed, 0);
  assert.equal(stats.setColor, 0);
  assert.equal(stats.updateColor, 0);

  // 2. 60-event col-primary/secondary/accent drag: 0 disposals, updateVerticesData only, exact match
  resetStats();
  const colPrimary = getEl('col-primary');
  const colSecondary = getEl('col-secondary');
  const colAccent = getEl('col-accent');
  for (let i = 0; i < 60; i++) {
    colPrimary.value = '#2b6cb0';
    colPrimary.dispatch('input');
  }
  colSecondary.value = '#f6e05e';
  colSecondary.dispatch('input');
  colAccent.value = '#1a202c';
  colAccent.dispatch('input');
  assert.equal(rafQueue.size, 1);
  flushRaf();
  assert.equal(stats.disposed, 0);
  assert.equal(stats.setColor, 0);
  assert.ok(stats.updateColor > 0);

  const chestLive = __AF.getAvatarMeshes().find((m) => m.name === 'chestLoft').getVerticesData('color');
  __AF.rebuildAvatarGeometry();
  const chestRebuilt = __AF.getAvatarMeshes().find((m) => m.name === 'chestLoft').getVerticesData('color');
  for (let i = 0; i < chestLive.length; i++) {
    assert.ok(Math.abs(chestLive[i] - chestRebuilt[i]) < 1e-6);
  }

  // 3. 60-event rng-sos-girth and rng-sos-knot on pelvis_smooth: 0 disposals, 0 rAF scheduled
  resetStats();
  const rngGirth = getEl('rng-sos-girth');
  const rngKnot = getEl('rng-sos-knot');
  for (let i = 0; i < 60; i++) {
    rngGirth.value = '1.25';
    rngGirth.dispatch('input');
    rngKnot.value = '50';
    rngKnot.dispatch('input');
  }
  assert.equal(rafQueue.size, 0, `${relPath}: pelvis_smooth SoS girth/knot must not schedule rebuild`);
  flushRaf();
  assert.equal(stats.disposed, 0);

  // 4. 60-event rng-head-brow drag: coalesces to 1 head rebuild, non-head intact
  const nonHeadRefs = __AF.getAvatarMeshes().filter((m) => m.metadata?.slot !== 'head');
  resetStats();
  const rngBrow = getEl('rng-head-brow');
  for (let i = 0; i < 60; i++) {
    rngBrow.value = (0.7 + i * 0.01).toFixed(2);
    rngBrow.dispatch('input');
  }
  assert.equal(rafQueue.size, 1);
  flushRaf();
  assert.deepEqual(Object.keys(stats.disposedSlots), ['head']);
  assert.equal(stats.disposed, headCount);
  assert.ok(nonHeadRefs.every((m) => !m.isDisposed()));

  // 5. selectBoneInUI across all 70 canonical bones with heatmap OFF: 0 ColorKind writes
  resetStats();
  assert.equal(__AF.BONE_HIERARCHY.length, 70);
  for (const b of __AF.BONE_HIERARCHY) {
    __AF.selectBoneInUI(b.name);
  }
  assert.equal(stats.setColor, 0);
  assert.equal(stats.updateColor, 0);

  // Toggle heatmap ON -> select bones -> toggle OFF -> restores colors & returns to 0 writes
  getEl('btn-toggle-weights').click();
  resetStats();
  __AF.selectBoneInUI('Head');
  __AF.selectBoneInUI('Chest');
  assert.equal(stats.setColor, 0, `${relPath}: heatmap bone switch must use updateVerticesData`);
  assert.ok(stats.updateColor > 0);

  getEl('btn-toggle-weights').click();
  const chestRestored = __AF.getAvatarMeshes().find((m) => m.name === 'chestLoft').getVerticesData('color');
  for (let i = 0; i < chestRestored.length; i++) {
    assert.ok(Math.abs(chestRestored[i] - chestRebuilt[i]) < 1e-6);
  }
  resetStats();
  for (const b of __AF.BONE_HIERARCHY) {
    __AF.selectBoneInUI(b.name);
  }
  assert.equal(stats.setColor, 0);
  assert.equal(stats.updateColor, 0);

  // 6. Pending update flushed synchronously before btn-export-json
  rngBrow.value = '1.30';
  rngBrow.dispatch('input');
  assert.equal(__AF.hasPendingAvatarUpdates(), true);
  getEl('btn-export-json').click();
  assert.equal(__AF.hasPendingAvatarUpdates(), false);
}

console.log('test_coalesced_updates_js: all checks passed');
