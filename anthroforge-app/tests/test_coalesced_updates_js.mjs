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
import AFAvatarPipeline from '../telegram-miniapp/avatar_pipeline.js';
import AFStudioPBR from '../library/materials/studio_pbr.js';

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
    add(v) { return new Vector3(this.x + v.x, this.y + v.y, this.z + v.z); }
    subtract(v) { return new Vector3(this.x - v.x, this.y - v.y, this.z - v.z); }
    normalize() {
      const len = Math.hypot(this.x, this.y, this.z) || 1;
      this.x /= len; this.y /= len; this.z /= len;
      return this;
    }
    static Distance(a, b) { return Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z); }
    static DistanceSquared(a, b) { const dx = a.x - b.x, dy = a.y - b.y, dz = a.z - b.z; return dx * dx + dy * dy + dz * dz; }
    static TransformCoordinates(v, m) { return new Vector3(v.x * m.sx + m.tx, v.y * m.sy + m.ty, v.z * m.sz + m.tz); }
    static Subtract(a, b) { return new Vector3(a.x - b.x, a.y - b.y, a.z - b.z); }
    static Cross(a, b) {
      return new Vector3(
        a.y * b.z - a.z * b.y,
        a.z * b.x - a.x * b.z,
        a.x * b.y - a.y * b.x,
      );
    }
    static Dot(a, b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
    static Minimize(a, b) { return new Vector3(Math.min(a.x, b.x), Math.min(a.y, b.y), Math.min(a.z, b.z)); }
    static Maximize(a, b) { return new Vector3(Math.max(a.x, b.x), Math.max(a.y, b.y), Math.max(a.z, b.z)); }
  }
  class Color3 {
    constructor(r = 0, g = 0, b = 0) { this.r = r; this.g = g; this.b = b; }
    set(r, g, b) { this.r = r; this.g = g; this.b = b; return this; }
    clone() { return new Color3(this.r, this.g, this.b); }
    scale(s) { return new Color3(this.r * s, this.g * s, this.b * s); }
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
    bakeCurrentTransformIntoVertices() {
      this.bakeTransformIntoVertices(this.computeWorldMatrix());
      this.position.setAll(0);
      this.rotation.setAll(0);
      this.scaling.setAll(1);
    }
    getBoundingInfo() {
      return {
        boundingBox: {
          minimum: new Vector3(-1, -1, -1),
          maximum: new Vector3(1, 1, 1),
          minimumWorld: new Vector3(-1, -1, -1),
          maximumWorld: new Vector3(1, 1, 1),
        },
      };
    }
    setBoundingInfo() {}
    refreshBoundingInfo() {}
    dispose() {
      this.disposed = true;
      if (this.metadata && this.metadata.slot) {
        stats.disposed++;
        stats.disposedSlots[this.metadata.slot] = (stats.disposedSlots[this.metadata.slot] || 0) + 1;
      }
    }
  }
  MockMesh.FRONTSIDE = 0;
  MockMesh.BACKSIDE = 1;
  MockMesh.DOUBLESIDE = 2;
  MockMesh.MergeMeshes = (meshes, disposeSource = true) => {
    const pos = [];
    const nrm = [];
    const uv = [];
    const col = [];
    const tan = [];
    const mi = [];
    const mw = [];
    const idx = [];
    let offset = 0;
    for (const m of meshes) {
      const mp = m.getVerticesData('position') || [];
      const mn = m.getVerticesData('normal') || [];
      const mu = m.getVerticesData('uv') || [];
      const mc = m.getVerticesData('color') || [];
      const mt = m.getVerticesData('tangent') || [];
      const mmi = m.getVerticesData('mi') || [];
      const mmw = m.getVerticesData('mw') || [];
      const mind = m.getIndices() || [];
      for (let i = 0; i < mp.length; i++) pos.push(mp[i]);
      for (let i = 0; i < mn.length; i++) nrm.push(mn[i]);
      for (let i = 0; i < mu.length; i++) uv.push(mu[i]);
      for (let i = 0; i < mc.length; i++) col.push(mc[i]);
      for (let i = 0; i < mt.length; i++) tan.push(mt[i]);
      for (let i = 0; i < mmi.length; i++) mi.push(mmi[i]);
      for (let i = 0; i < mmw.length; i++) mw.push(mmw[i]);
      for (let i = 0; i < mind.length; i++) idx.push(mind[i] + offset);
      offset += mp.length / 3;
      if (disposeSource) m.dispose();
    }
    const merged = new MockMesh(meshes[0]?.name || 'merged', pos, idx);
    if (nrm.length) merged.setVerticesData('normal', nrm);
    if (uv.length) merged.setVerticesData('uv', uv);
    if (col.length) merged.setVerticesData('color', col);
    if (tan.length) merged.setVerticesData('tangent', tan);
    if (mi.length) merged.setVerticesData('mi', mi);
    if (mw.length) merged.setVerticesData('mw', mw);
    return merged;
  };
  class VertexData {
    applyToMesh(mesh) {
      if (this.positions) mesh.setVerticesData('position', this.positions);
      if (this.normals) mesh.setVerticesData('normal', this.normals);
      if (this.uvs) mesh.setVerticesData('uv', this.uvs);
      if (this.colors) mesh.setVerticesData('color', this.colors);
      if (this.tangents) mesh.setVerticesData('tangent', this.tangents);
      if (this.indices) mesh.setIndices(this.indices);
    }
  }
  const makeDummyPrim = (name, verts = 12) => {
    const pos = new Float32Array(verts * 3);
    const idx = [];
    for (let i = 0; i + 2 < verts; i++) idx.push(0, i + 1, i + 2);
    return new MockMesh(name, pos, idx);
  };
  class MockTexture {
    constructor() { this.uScale = 1; this.vScale = 1; this.level = 1; this.hasAlpha = false; this.wrapU = 1; this.wrapV = 1; }
    dispose() {}
  }
  class MockPBRMaterial {
    constructor(name) {
      this.name = name;
      this.albedoColor = new Color3(1, 1, 1);
      this.emissiveColor = new Color3(0, 0, 0);
      this.metallic = 0;
      this.roughness = 0.5;
      this.alpha = 1;
      this.alphaCutOff = 0.4;
      this.transparencyMode = 0;
      this.backFaceCulling = true;
      this.needDepthPrePass = false;
      this.separateCullingPass = false;
      this.useRoughnessFromMetallicTextureAlpha = false;
      this.useRoughnessFromMetallicTextureGreen = true;
      this.useMetallnessFromMetallicTextureBlue = true;
      this.useAmbientOcclusionFromMetallicTextureRed = false;
      this.clearCoat = { isEnabled: false, intensity: 0, roughness: 0, indexOfRefraction: 1.5, remapF0OnInterfaceChange: false };
      this.sheen = { isEnabled: false, intensity: 0, roughness: 0.5, color: new Color3(1, 1, 1), albedoScaling: false };
      this.anisotropy = { isEnabled: false, intensity: 0, angle: 0, legacy: false };
      this.subSurface = { isRefractionEnabled: false, refractionIntensity: 0, indexOfRefraction: 1.5, tintColor: new Color3(1, 1, 1), isTranslucencyEnabled: false, translucencyIntensity: 0 };
      this.metadata = {};
    }
    dispose() {}
  }
  MockPBRMaterial.PBRMATERIAL_OPAQUE = 0;
  MockPBRMaterial.PBRMATERIAL_ALPHATEST = 1;
  MockPBRMaterial.PBRMATERIAL_ALPHABLEND = 2;
  const mockEngine = {
    runRenderLoop() {},
    resize() {},
    setHardwareScalingLevel() {},
    getCaps() { return { textureHalfFloatRender: false, textureFloatRender: false, maxAnisotropy: 1 }; },
  };
  const BABYLON = {
    Vector3, Color3, Color4, Matrix, TransformNode,
    Quaternion: { Identity: () => ({}) },
    PointerEventTypes: { POINTERDOWN: 1, POINTERMOVE: 2, POINTERUP: 4 },
    Constants: { TEXTUREFORMAT_RGBA: 5, TEXTURETYPE_UNSIGNED_BYTE: 0, TEXTURETYPE_FLOAT: 1, TEXTURE_TRILINEAR_SAMPLINGMODE: 3, TEXTURE_CLAMP_ADDRESSMODE: 0, TEXTURE_WRAP_ADDRESSMODE: 1 },
    Texture: Object.assign(MockTexture, { TRILINEAR_SAMPLINGMODE: 3, BILINEAR_SAMPLINGMODE: 2, WRAP_ADDRESSMODE: 1, CLAMP_ADDRESSMODE: 0 }),
    RawTexture: Object.assign(class extends MockTexture {}, { CreateRGBATexture: () => new MockTexture() }),
    RawCubeTexture: class extends MockTexture { constructor() { super(); this.sphericalPolynomial = null; } },
    SphericalHarmonics: class { addLight() {} convertIncidentRadianceToIrradiance() {} preScaleForRendering() {} },
    SphericalPolynomial: { FromHarmonics: () => ({}) },
    HDRFiltering: class { isReady() { return false; } prefilter(tex, cb) { if (cb) cb(); return Promise.resolve(tex); } },
    ImageProcessingConfiguration: { TONEMAPPING_ACES: 1 },
    BoundingInfo: class { constructor(min, max) { this.minimum = min; this.maximum = max; } },
    ShadowGenerator: class { constructor() { this.usePercentageCloserFiltering = false; this.filteringQuality = 1; this.bias = 0; this.normalBias = 0; this.darkness = 0; } addShadowCaster() {} removeShadowCaster() {} getShadowMap() { return { renderList: [] }; } },
    VertexBuffer: { PositionKind: 'position', NormalKind: 'normal', ColorKind: 'color', UVKind: 'uv', TangentKind: 'tangent', MatricesIndicesKind: 'mi', MatricesWeightsKind: 'mw' },
    Mesh: MockMesh,
    VertexData,
    Engine: Object.assign(class { runRenderLoop() {} resize() {} setHardwareScalingLevel() {} getCaps() { return mockEngine.getCaps(); } }, { TEXTUREFORMAT_RGBA: 5, TEXTURETYPE_UNSIGNED_BYTE: 0, TEXTURETYPE_FLOAT: 1, TEXTURE_TRILINEAR_SAMPLINGMODE: 3 }),
    Scene: class {
      constructor() {
        this.onPointerObservable = { add() {} };
        this.imageProcessingConfiguration = { toneMappingEnabled: false, toneMappingType: 0, exposure: 1, contrast: 1 };
        this.environmentTexture = null;
        this.environmentIntensity = 1;
        this.meshes = [];
        this.materials = [];
      }
      getEngine() { return mockEngine; }
      registerBeforeRender() {}
      render() {}
    },
    ArcRotateCamera: class { constructor() { this.target = new Vector3(); } attachControl() {} detachControl() {} },
    HemisphericLight: class {},
    DirectionalLight: class { constructor() { this.position = new Vector3(); this.diffuse = new Color3(1, 1, 1); this.specular = new Color3(1, 1, 1); } },
    PointLight: class { constructor() { this.position = new Vector3(); this.diffuse = new Color3(1, 1, 1); this.specular = new Color3(1, 1, 1); } },
    GlowLayer: class { constructor() { this.intensity = 0; this.customEmissiveColorSelector = null; } },
    PBRMaterial: MockPBRMaterial,
    StandardMaterial: class { constructor() { this.diffuseColor = new Color3(1, 1, 1); } },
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

  const context = {
    BABYLON, AFShareCode, AFVocabulary, AFPresets, AFRecord, AFSculpt, AFStudioPBR,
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

  const mainIdx = scriptMatches.findIndex((m) => m[1].includes('function rebuildAvatarGeometry'));
  assert.ok(mainIdx >= 0, `expected main script in ${htmlRelPath}`);
  for (let i = 0; i < scriptMatches.length; i++) {
    let code = scriptMatches[i][1];
    if (i === mainIdx) {
      code += `\n;window.__TEST_AF = {
        state, materials, BONE_HIERARCHY,
        getAvatarMeshes: () => avatarMeshGroup,
        rebuildAvatarGeometry, equipPart, selectBoneInUI,
        hasPendingAvatarUpdates, flushPendingAvatarUpdates
      };`;
    }
    vm.runInContext(code, context);
  }
  domListeners.forEach((fn) => fn());
  flushRaf();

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
  assert.ok(headCount > 0 && nonHeadBefore.length === 57, `${relPath}: expected 57 non-head meshes, got ${nonHeadBefore.length}`);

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
