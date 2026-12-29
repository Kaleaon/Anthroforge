// JS share-code codec + vocabulary tests. Run with: node tests/test_sharecode_js.mjs
// (no test runner dependency; exits non-zero on the first failure.)
// Covers: JS encode -> JS decode round-trip, Python-generated preset
// codes (from library/presets/INDEX.json) decoding in JS, corruption
// detection, and the JS vocabulary translation mirroring core/vocabulary.py.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import vm from 'node:vm';
import zlib from 'node:zlib';

const require = createRequire(import.meta.url);
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const AFShareCode = require(path.join(ROOT, 'telegram-miniapp', 'sharecode.js'));
const AFVocabulary = require(path.join(ROOT, 'telegram-miniapp', 'vocabulary.js'));
const AFPresets = require(path.join(ROOT, 'telegram-miniapp', 'presets.js'));
const AFRecord = require(path.join(ROOT, 'telegram-miniapp', 'record.js'));
const AFSculpt = require(path.join(ROOT, 'telegram-miniapp', 'sculpt.js'));
const AFPlanRigs = require(path.join(ROOT, 'telegram-miniapp', 'plan_rigs.js'));
const AFPBRStudio = require(path.join(ROOT, 'telegram-miniapp', 'pbr_studio.js'));
const AFAvatarPipeline = require(path.join(ROOT, 'telegram-miniapp', 'avatar_pipeline.js'));

const record = {
  format: 'anthroforge.character',
  version: 1,
  id: 'chr_testjs000000000000000001',
  name: 'JS Test',
  base: { body: 'af_body_neutral_v1', head: 'af_head_neutral_v2' },
  sliders: { 'body.belly.protrusion': 0.62, 'body.chubby': 0.30000000000000004 },
  species_preset: null,
  parts: [],
  fur: {},
  materials: {},
  identity: {},
};

// 1. JS encode -> JS decode is lossless.
const comp = zlib.deflateSync(AFShareCode.canonicalBytes(record), { level: 9 });
const code = AFShareCode.frameFromCompressed(comp);
assert.ok(code.startsWith('AF1-'));
const back = await AFShareCode.decodeShareCode(code);
assert.deepEqual(back, record);

// 2. Async encode path (CompressionStream) round-trips too.
const code2 = await AFShareCode.encodeShareCode(record);
assert.deepEqual(await AFShareCode.decodeShareCode(code2), record);

// 3. Python-generated preset codes decode in JS (cross-language proof:
//    these codes were produced by the Python build script in INDEX.json).
assert.equal(AFPresets.presets.length, 18);
assert.ok(AFPresets.presets.some((p) => p.id === 'chr_preset_brand'), 'Brand preset must be synced in presets.js');
for (const preset of AFPresets.presets) {
  const decoded = await AFShareCode.decodeShareCode(preset.share_code);
  assert.equal(decoded.format, 'anthroforge.character');
  assert.equal(decoded.id, preset.id);
  assert.ok(Object.keys(decoded.sliders).length > 0);
  // A canonical preset record translates to itself.
  const { record: translated, warnings } = AFVocabulary.translateRecord(decoded);
  assert.deepEqual(translated, decoded);
  assert.deepEqual(warnings, []);
}

// 4. Corruption is caught by the CRC gate.
const mid = Math.floor(code.length / 2);
const bad = code.slice(0, mid) + (code[mid] === 'A' ? 'B' : 'A') + code.slice(mid + 1);
await assert.rejects(() => AFShareCode.decodeShareCode(bad), /checksum/);

// 5. Wrong prefix and empty payload are rejected.
await assert.rejects(() => AFShareCode.decodeShareCode('AF2-xxxx'), /AF1-/);
await assert.rejects(() => AFShareCode.decodeShareCode('AF1-'), /empty payload/);

// 6. JS vocabulary translation mirrors the Python module.
const web = {
  format: 'anthroforge.character',
  version: 1,
  id: 'chr_testjs000000000000000002',
  name: 'Web Fennec',
  base: { body: 'max', head: 'web_v2' },
  sliders: {
    'morph.height': 0.95, 'morph.ears': 1.42,
    'bodyslide.samson': 50, 'bodyslide.glutes': 25, 'bodyslide.meaner': 20,
    'sos.length': 1.0, 'sos.knot': 25, 'driver.jawOpen': 12,
  },
  species_preset: { preset: 'fennec', label: 'Fennec Fox Preset' },
  parts: [{ slot: 'head', part: 'head_fennec' }],
  fur: {},
  materials: { colors: { primary: '#e09f5a' } },
  identity: { source: 'telegram-miniapp', species: 'fennec' },
};
const { record: canonical, warnings } = AFVocabulary.translateRecord(web);
assert.deepEqual(canonical.base, { body: 'af_body_neutral_v1', head: 'af_head_neutral_v2' });
assert.equal(canonical.sliders['body.build.muscle'], 0.5);
assert.equal(canonical.sliders['body.himbo.legs_glutes'], 0.25);
assert.equal(canonical.sliders['head.brow.projection'], 30);
assert.deepEqual(canonical.identity.morphs, { height: 0.95, ears: 1.42 });
assert.equal(canonical.identity.sos, undefined, 'SFW translateRecord must omit identity.sos by default');
assert.deepEqual(canonical.identity.drivers, { jawOpen: 12 });
assert.deepEqual(warnings, []);
assert.equal(canonical.identity.base_body, 'max');

const { record: canonicalAdult, warnings: adultWarnings } = AFVocabulary.translateRecord(web, { adultContentEnabled: true });
assert.deepEqual(canonicalAdult.identity.sos, { length: 1.0, knot: 25 });
assert.deepEqual(adultWarnings, []);

// 7. 370-vertex head sculpt packs to 0.1 mm int16 deltas, stays < 4,096 chars,
//    round-trips in JS, and decodes & validates in Python (core/sharecode.py).
assert.equal(typeof AFShareCode.packHeadSculpt, 'function');
assert.equal(typeof AFShareCode.unpackHeadSculpt, 'function');
assert.equal(typeof AFShareCode.resampleLoftOffsets, 'function');

const full370 = new Array(370 * 3);
for (let v = 0; v < 370; v++) {
  full370[v * 3] = Math.sin(v * 0.19) * 0.028;
  full370[v * 3 + 1] = Math.cos(v * 0.13) * 0.021;
  full370[v * 3 + 2] = Math.sin(v * 0.07 + 0.8) * 0.034;
}
// Inject non-finite entries on a couple of coordinates to prove they are dropped before canonicalStringify.
full370[5 * 3 + 1] = Number.NaN;
full370[19 * 3 + 2] = Number.POSITIVE_INFINITY;

const multiSpeciesState = {
  'head_fennec:headSnoutLoft': full370,
  'head_wolf:headSnoutLoft': new Array(370 * 3).fill(0.015),
};
const packedFennec = AFShareCode.packHeadSculpt(multiSpeciesState, 'head_fennec');
assert.deepEqual(Object.keys(packedFennec), ['head_fennec:headSnoutLoft']);
assert.equal(packedFennec['head_fennec:headSnoutLoft'].q, 1e-4);
assert.equal(packedFennec['head_fennec:headSnoutLoft'].n, 370 * 3);

const sculptedRecord = AFVocabulary.translateRecord({
  ...web,
  identity: { ...web.identity, head_sculpt: packedFennec },
}).record;

const sculptedCode = await AFShareCode.encodeShareCode(sculptedRecord);
assert.ok(
  sculptedCode.length < 4096,
  `expected 370-vertex sculpted share code < 4096 chars, got ${sculptedCode.length}`,
);

const decodedSculptRec = await AFShareCode.decodeShareCode(sculptedCode);
const unpackedFennec = AFShareCode.unpackHeadSculpt(decodedSculptRec.identity.head_sculpt, 'head_fennec');
assert.equal(unpackedFennec['head_fennec:headSnoutLoft'].length, 370 * 3);
assert.equal(unpackedFennec['head_wolf:headSnoutLoft'], undefined);
for (let i = 0; i < full370.length; i++) {
  const actual = unpackedFennec['head_fennec:headSnoutLoft'][i];
  assert.ok(Number.isFinite(actual), `non-finite value at index ${i}`);
  const expected = Number.isFinite(full370[i]) ? full370[i] : 0;
  assert.ok(Math.abs(actual - expected) <= 5.01e-5, `0.1 mm quantization error exceeded at ${i}: ${actual} vs ${expected}`);
}

// Cross-language check: Python core/sharecode.py decodes the 370-vertex sculpted AF1- code.
const pyBin = process.env.PYTHON || 'python3';
const pyOut = execFileSync(
  pyBin,
  [
    '-c',
    [
      'import json, sys',
      'from core.sharecode import decode',
      'from core.sliders import SliderRegistry',
      'ch = decode(sys.argv[1])',
      'reg = SliderRegistry.from_folder("library/sliders")',
      'rep = ch.validate(reg)',
      'print(json.dumps({"id": ch.id, "errors": rep.errors, "keys": list(ch.identity.get("head_sculpt", {}).keys())}))',
    ].join('; '),
    sculptedCode,
  ],
  { cwd: ROOT, encoding: 'utf8' },
);
const pyParsed = JSON.parse(pyOut.trim());
assert.equal(pyParsed.id, sculptedRecord.id);
assert.deepEqual(pyParsed.errors, []);
assert.deepEqual(pyParsed.keys, ['head_fennec:headSnoutLoft']);

// 8. Coarsening near 4,096 chars: multi-mesh high-entropy sculpts coarsen q only when needed.
let rngState = 9876543;
const nextRand = () => {
  rngState = (rngState * 16807) % 2147483647;
  return (rngState / 2147483647) * 2 - 1;
};
const heavyProto = {};
for (const [meshName, verts] of [['protoVisorLoft', 259], ['protoCowlLoft', 148], ['protoCheek_-1', 68], ['protoCheek_1', 68]]) {
  const arr = new Array(verts * 3);
  for (let i = 0; i < arr.length; i++) arr[i] = nextRand() * 0.16;
  heavyProto[`head_protogen:${meshName}`] = arr;
}
const packedHeavy = AFShareCode.packHeadSculpt(heavyProto, 'head_protogen');
assert.ok(packedHeavy['head_protogen:protoVisorLoft'].q > 1e-4, 'expected precision coarsening near 4096 chars');
const heavyCode = await AFShareCode.encodeShareCode({
  ...sculptedRecord,
  parts: [{ slot: 'head', part: 'head_protogen' }],
  identity: { ...sculptedRecord.identity, species: 'protogen', head_sculpt: packedHeavy },
});
assert.ok(heavyCode.length < 4096, `expected coarsened multi-mesh share code < 4096 chars, got ${heavyCode.length}`);

// 9. Periodic ring resampling across BASE (24 steps) <-> HIGH (36 steps) without NaN values.
const rings = 10, baseSteps = 24, highSteps = 36;
const baseLoft = new Array(rings * (baseSteps + 1) * 3).fill(0);
for (let r = 0; r < rings; r++) {
  for (let s = 0; s <= baseSteps; s++) {
    const theta = ((s % baseSteps) / baseSteps) * Math.PI * 2;
    const idx = (r * (baseSteps + 1) + s) * 3;
    baseLoft[idx] = 0.02 * Math.cos(theta);
    baseLoft[idx + 1] = 0.015 * Math.sin(theta);
    baseLoft[idx + 2] = 0.004 * r;
  }
}
baseLoft[13] = Number.NaN;
baseLoft[47] = Number.NEGATIVE_INFINITY;

const resampledHigh = AFShareCode.resampleLoftOffsets(baseLoft, rings, highSteps);
assert.equal(resampledHigh.length, rings * (highSteps + 1) * 3);
assert.ok(resampledHigh.every((v) => Number.isFinite(v)), 'resampled HIGH offsets must contain no NaN/Infinity');
for (let r = 0; r < rings; r++) {
  const r0 = r * (highSteps + 1) * 3;
  const rSeam = (r * (highSteps + 1) + highSteps) * 3;
  // Seam vertex matches step 0, and periodic wrap at step 35 (350 deg) lies smoothly between step 23 (345 deg) and step 0 (360 deg).
  assert.deepEqual(resampledHigh.slice(rSeam, rSeam + 3), resampledHigh.slice(r0, r0 + 3));
  const step35X = resampledHigh[(r * (highSteps + 1) + 35) * 3];
  const expected35X = 0.02 * Math.cos((23 / 24) * Math.PI * 2) * (2 / 3) + 0.02 * (1 / 3);
  assert.ok(Math.abs(step35X - expected35X) < 1e-9);
}
// Also verify 2-sided (DOUBLESIDE) ribbon resampling (500 <-> 740 vertices).
const doubleBaseLoft = baseLoft.concat(baseLoft.map((v) => (Number.isFinite(v) ? -v : v)));
const doubleHighLoft = AFShareCode.resampleLoftOffsets(doubleBaseLoft, rings, highSteps, 2);
assert.equal(doubleHighLoft.length, 2 * rings * (highSteps + 1) * 3);
assert.ok(doubleHighLoft.every((v) => Number.isFinite(v)));

// 10. Legacy unscoped float arrays map to equipped head part and drop non-finite entries.
const legacyUnpacked = AFShareCode.unpackHeadSculpt(
  { headSnoutLoft: [0.012, Number.NaN, -0.008, Number.POSITIVE_INFINITY, 0, 0.005] },
  'head_wolf',
);
assert.deepEqual(legacyUnpacked, {
  'head_wolf:headSnoutLoft': [0.012, 0, -0.008, 0, 0, 0.005],
});

// 11. End-to-end Mini App sculpt state harness against telegram-miniapp/index.html:
//     verifies species key isolation, height scaling, SubD preview round-trip + stroke resampling,
//     undo persistence across color/slider/height/SubD/species rebuilds, and legacy import after record.parts.
function createMiniAppHarness() {
  class Vector3 {
    constructor(x = 0, y = 0, z = 0) { this.x = x; this.y = y; this.z = z; }
    clone() { return new Vector3(this.x, this.y, this.z); }
    set(x, y, z) { this.x = x; this.y = y; this.z = z; return this; }
    setAll(v) { this.x = v; this.y = v; this.z = v; return this; }
    scaleInPlace(s) { this.x *= s; this.y *= s; this.z *= s; return this; }
    add(o) { return new Vector3(this.x + o.x, this.y + o.y, this.z + o.z); }
    scale(s) { return new Vector3(this.x * s, this.y * s, this.z * s); }
    static Lerp(a, b, t) { return new Vector3(a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t, a.z + (b.z - a.z) * t); }
    static DistanceSquared(a, b) { const dx = a.x - b.x, dy = a.y - b.y, dz = a.z - b.z; return dx * dx + dy * dy + dz * dz; }
    static TransformCoordinates(v, m) {
      return new Vector3(v.x * m.sx + m.tx, v.y * m.sy + m.ty, v.z * m.sz + m.tz);
    }
    static Minimize(a, b) { return new Vector3(Math.min(a.x, b.x), Math.min(a.y, b.y), Math.min(a.z, b.z)); }
    static Maximize(a, b) { return new Vector3(Math.max(a.x, b.x), Math.max(a.y, b.y), Math.max(a.z, b.z)); }
  }
  class Color3 {
    constructor(r = 0, g = 0, b = 0) { this.r = r; this.g = g; this.b = b; }
    clone() { return new Color3(this.r, this.g, this.b); }
    scale(s) { return new Color3(this.r * s, this.g * s, this.b * s); }
    toLinearSpace() { return new Color3(this.r, this.g, this.b); }
    static Black() { return new Color3(0, 0, 0); }
    static FromHexString() { return new Color3(0.8, 0.6, 0.4); }
    static Lerp(a, b, t) { return new Color3(a.r + (b.r - a.r) * t, a.g + (b.g - a.g) * t, a.b + (b.b - a.b) * t); }
  }
  class Color4 { constructor(r = 0, g = 0, b = 0, a = 1) { this.r = r; this.g = g; this.b = b; this.a = a; } }
  class Matrix {
    constructor(sx = 1, sy = 1, sz = 1, tx = 0, ty = 0, tz = 0) {
      this.sx = sx; this.sy = sy; this.sz = sz; this.tx = tx; this.ty = ty; this.tz = tz;
    }
    get m() {
      return new Float32Array([
        this.sx, 0, 0, 0,
        0, this.sy, 0, 0,
        0, 0, this.sz, 0,
        this.tx, this.ty, this.tz, 1,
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
      this.name = name;
      this.parent = null;
      this.position = new Vector3(0, 0, 0);
      this.rotation = new Vector3(0, 0, 0);
      this.scaling = new Vector3(1, 1, 1);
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
    getVerticesData(kind) { return this._buffers[kind] ? Float32Array.from(this._buffers[kind]) : null; }
    setVerticesData(kind, data) { this._buffers[kind] = Float32Array.from(data); }
    updateVerticesData(kind, data) { this._buffers[kind] = Float32Array.from(data); }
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
    isDisposed() { return this.disposed; }
    dispose() { this.disposed = true; }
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
  const computeNormals = (positions, indices, out) => {
    out.length = positions.length;
    out.fill(0);
    for (let i = 0; i < positions.length; i += 3) {
      const len = Math.hypot(positions[i], positions[i + 2]) || 1;
      out[i] = positions[i] / len;
      out[i + 1] = 0;
      out[i + 2] = positions[i + 2] / len;
    }
    void indices;
  };
  VertexData.ComputeNormals = computeNormals;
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
    HemisphericLight: class { constructor() {} },
    DirectionalLight: class { constructor() {} },
    PointLight: class { constructor() {} },
    GlowLayer: class { constructor() {} },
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
    FresnelParameters: class {},
    Skeleton: class {},
    Bone: class { linkTransformNode() {} updateMatrix() {} setRestMatrix() {} },
    MeshBuilder: {
      CreateCylinder: (name) => makeDummyPrim(name, 16),
      CreateTorus: (name) => makeDummyPrim(name, 16),
      CreatePolyhedron: (name) => makeDummyPrim(name, 8),
      CreateSphere: (name) => makeDummyPrim(name, 16),
      CreateTube: (name) => makeDummyPrim(name, 16),
      CreateRibbon: (name, opts) => {
        const ringsArr = opts.pathArray;
        const close = !!opts.closePath;
        const ringLen = ringsArr[0].length;
        const stride = close ? ringLen + 1 : ringLen;
        const positions = [];
        for (let r = 0; r < ringsArr.length; r++) {
          for (let s = 0; s < ringLen; s++) {
            const v = ringsArr[r][s];
            positions.push(v.x, v.y, v.z);
          }
          if (close) {
            const v0 = ringsArr[r][0];
            positions.push(v0.x, v0.y, v0.z);
          }
        }
        const indices = [];
        for (let r = 0; r < ringsArr.length - 1; r++) {
          for (let s = 0; s < stride - 1; s++) {
            const a = r * stride + s, b = a + 1, c = a + stride, d = c + 1;
            indices.push(a, c, b, b, c, d);
          }
        }
        return new MockMesh(name, positions, indices);
      },
    },
  };

  const elements = new Map();
  const domListeners = [];
  const makeEl = (id = '') => {
    const classes = new Set();
    const listeners = {};
    return {
      id, value: '', textContent: '', innerHTML: '', title: '', checked: true, style: {}, dataset: {},
      _listeners: listeners,
      _classes: classes,
      classList: {
        add(c) { classes.add(c); },
        remove(c) { classes.delete(c); },
        toggle(c, force) {
          if (force === undefined) {
            if (classes.has(c)) classes.delete(c);
            else classes.add(c);
          } else if (force) {
            classes.add(c);
          } else {
            classes.delete(c);
          }
        },
        contains(c) { return classes.has(c); },
      },
      addEventListener(type, fn) {
        if (!listeners[type]) listeners[type] = [];
        listeners[type].push(fn);
      },
      dispatch(type, event = {}) {
        const fns = listeners[type] || [];
        const ev = { target: this, currentTarget: this, ...event };
        for (const fn of fns) fn(ev);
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
  getEl('af-char-name').value = 'Harness Fox';

  const createMockStudioLoader = () => {
    let hostCtx = null;

    const buildAvatar = () => {
      if (!hostCtx) return;
      hostCtx.getAvatarMeshes().forEach((m) => m.dispose());
      hostCtx.setAvatarMeshes([]);
      if (typeof hostCtx.onBeginHeadRebuild === 'function') {
        hostCtx.onBeginHeadRebuild();
      }
      hostCtx.BONE_HIERARCHY.forEach((def) => {
        const n = hostCtx.rigNodes[def.name];
        if (!n) return;
        n.rotation.set(0, 0, 0);
        n.rotationQuaternion = null;
        n.scaling.set(1, 1, 1);
      });
      hostCtx.rigNodes['Root'].scaling.setAll(hostCtx.state.morphs.height);

      const steps = hostCtx.state.highSubD ? 36 : 24;
      const rings = [];
      for (let r = 0; r < 10; r++) {
        const t = r / 9;
        const rx = 0.088 - t * 0.042;
        const ry = 0.082 - t * 0.038;
        const cz = -0.02 + t * 0.24 * (hostCtx.state.morphs.muzzle || 1.0);
        const cy = 0.04 - t * 0.015;
        const ring = [];
        for (let s = 0; s < steps; s++) {
          const theta = (s / steps) * Math.PI * 2;
          ring.push(new Vector3(Math.cos(theta) * rx, cy + Math.sin(theta) * ry, cz));
        }
        rings.push(ring);
      }
      const headMesh = AFSculpt.createWeldedLoftMesh(
        BABYLON,
        hostCtx.scene,
        'headSnoutLoft',
        rings,
        hostCtx.state.colors,
        { smoothPasses: hostCtx.state.highSubD ? 2 : 0 },
      );
      hostCtx.attachPartMesh(headMesh, 'Head', hostCtx.materials.organicSkin, 'head');

      const pelvisMesh = makeDummyPrim('pelvisLoft', 16);
      hostCtx.attachPartMesh(pelvisMesh, 'Pelvis', hostCtx.materials.organicSkin, 'torso');

      hostCtx.refreshSkeletonBindPose();
      if (typeof hostCtx.onFinalizeHeadGeometry === 'function') {
        hostCtx.onFinalizeHeadGeometry();
      }
      hostCtx.updateMaterialsFromState();
      hostCtx.updatePolyCounter();
    };

    return {
      init(ctx) {
        hostCtx = ctx;
        buildAvatar();
      },
      buildAvatar,
      applyLiveColors() {},
      applyLiveSliders() {},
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
    BABYLON, AFShareCode, AFVocabulary, AFPresets, AFRecord, AFSculpt, AFPlanRigs, AFPBRStudio, AFAvatarPipeline, AFStudioPBR,
    AFStudioLoader: createMockStudioLoader(),
    console, Math, Date, Number, String, Boolean, Object, Array, Set, Map,
    Float32Array, Uint8Array, Uint16Array, Uint32Array, Int8Array, Int32Array, DataView, ArrayBuffer,
    TextEncoder, TextDecoder, Blob, Response, CompressionStream, DecompressionStream,
    URL: { createObjectURL: () => 'blob:mock', revokeObjectURL: () => {} },
    performance: { now: () => 0 },
    setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
    navigator: {}, devicePixelRatio: 1,
    document: {
      getElementById: getEl,
      querySelectorAll: () => [],
      createElement: () => makeEl(),
      addEventListener: (ev, fn) => { if (ev === 'DOMContentLoaded') domListeners.push(fn); },
      documentElement: { style: { setProperty() {} } },
      head: { appendChild() {} },
      body: { classList: { add() {} }, appendChild() {} },
      execCommand: () => true,
    },
  };
  context.window = context;
  context.globalThis = context;
  context.window.addEventListener = (ev, fn) => { if (ev === 'DOMContentLoaded') domListeners.push(fn); };

  const html = readFileSync(path.join(ROOT, 'telegram-miniapp', 'index.html'), 'utf8');
  const studioEngineCode = readFileSync(path.join(ROOT, 'telegram-miniapp', 'studio-engine.js'), 'utf8');
  const scriptBlocks = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
  assert.equal(scriptBlocks.length, 2);
  vm.createContext(context);
  vm.runInContext(studioEngineCode, context);
  for (const codeBlock of scriptBlocks) vm.runInContext(codeBlock, context);
  for (const fn of domListeners) fn();
  return context;
}

const app = createMiniAppHarness();
const { __AF } = app;
const getHeadMesh = () => __AF.meshes.find((m) => m.name === 'headSnoutLoft');

// 11a. Height scaling normalization & species isolation on 'headSnoutLoft'.
__AF.state.morphs.height = 1.25;
__AF.state.sculptRadius = 0.14;
__AF.state.sculptStrength = 0.50;
__AF.state.sculptTool = 'inflate';
__AF.rebuildAvatarGeometry();

let fennecHead = getHeadMesh();
assert.equal(fennecHead.metadata.sculptKey, 'head_fennec:headSnoutLoft');
assert.equal(fennecHead.metadata.rings, 10);
assert.equal(fennecHead.metadata.steps, 36);
assert.equal(fennecHead.getTotalVertices(), 360);

const pickPos = fennecHead.getVerticesData('position');
// Pick vertex 190 on the snout and run a stroke after recording undo.
const vIdx = 190;
const pickPt = new app.BABYLON.Vector3(pickPos[vIdx * 3], pickPos[vIdx * 3 + 1], pickPos[vIdx * 3 + 2]);
__AF.pushSculptUndo(fennecHead);
assert.equal(__AF.sculptHeadAt({ pickedMesh: fennecHead, pickedPoint: pickPt }, { space: 'bind' }), true);

const savedUnitOffsetX = __AF.state.headSculpt['head_fennec:headSnoutLoft'][vIdx * 3];
assert.ok(savedUnitOffsetX !== 0 && Number.isFinite(savedUnitOffsetX));
const postStrokePos = fennecHead.getVerticesData('position');
const worldDeltaAt125 = postStrokePos[vIdx * 3] - fennecHead.metadata.bindPositions[vIdx * 3];
assert.ok(Math.abs(worldDeltaAt125 - savedUnitOffsetX * 1.25) < 1e-6, 'stroke delta must divide by morphs.height');

// Changing height scales the applied offset proportionally on rebuild.
__AF.state.morphs.height = 0.80;
__AF.rebuildAvatarGeometry();
fennecHead = getHeadMesh();
const posAt080 = fennecHead.getVerticesData('position');
const worldDeltaAt080 = posAt080[vIdx * 3] - fennecHead.metadata.bindPositions[vIdx * 3];
assert.ok(Math.abs(worldDeltaAt080 - savedUnitOffsetX * 0.80) < 1e-6, 'rebuild must multiply saved offset by morphs.height');

// 11b. SubD preview toggle (HIGH -> BASE -> HIGH) interpolates on read and preserves 360-vert HIGH detail.
__AF.state.highSubD = false;
__AF.rebuildAvatarGeometry();
const baseSubdHead = getHeadMesh();
assert.equal(baseSubdHead.getTotalVertices(), 240);
assert.equal(__AF.state.headSculpt['head_fennec:headSnoutLoft'].length, 360 * 3, 'preview toggle must keep HIGH array');
const baseDiff = baseSubdHead.getVerticesData('position').some((v, i) => Math.abs(v - baseSubdHead.metadata.bindPositions[i]) > 1e-5);
assert.ok(baseDiff, 'BASE preview must interpolate sculpted HIGH offsets onto mesh');

__AF.state.highSubD = true;
__AF.rebuildAvatarGeometry();
fennecHead = getHeadMesh();
assert.ok(
  Math.abs(fennecHead.getVerticesData('position')[vIdx * 3] - posAt080[vIdx * 3]) < 1e-6,
  'HIGH detail must survive BASE -> HIGH preview round-trip',
);

// 11c. Painting a new stroke after toggling SubD resamples without NaN values.
__AF.state.highSubD = false;
__AF.rebuildAvatarGeometry();
const baseStrokeMesh = getHeadMesh();
const basePos = baseStrokeMesh.getVerticesData('position');
__AF.pushSculptUndo(baseStrokeMesh);
__AF.sculptHeadAt({
  pickedMesh: baseStrokeMesh,
  pickedPoint: new app.BABYLON.Vector3(basePos[120 * 3], basePos[120 * 3 + 1], basePos[120 * 3 + 2]),
}, { space: 'bind' });
assert.equal(__AF.state.headSculpt['head_fennec:headSnoutLoft'].length, 240 * 3);
assert.ok(__AF.state.headSculpt['head_fennec:headSnoutLoft'].every((v) => Number.isFinite(v)));

// 11d. Switching species isolates 'headSnoutLoft' and preserves undo history across color, slider, SubD, and species changes.
assert.equal(__AF.state.sculptUndo.length, 2);
__AF.applySpeciesPreset('wolf');
const wolfHead = getHeadMesh();
assert.equal(wolfHead.metadata.sculptKey, 'head_wolf:headSnoutLoft');
assert.equal(__AF.state.headSculpt['head_wolf:headSnoutLoft'], undefined);
for (let i = 0; i < wolfHead.metadata.bindPositions.length; i++) {
  assert.equal(wolfHead.getVerticesData('position')[i], wolfHead.metadata.bindPositions[i]);
}
// Color + slider rebuilds do not clear sculptUndo.
__AF.state.colors.primary = '#112233';
__AF.state.morphs.muzzle = 1.18;
__AF.rebuildAvatarGeometry();
assert.equal(__AF.state.sculptUndo.length, 2);

// Switch back to Fennec, undo both strokes (across HIGH/BASE and slider edits), and verify clean bind restoration.
__AF.applySpeciesPreset('fennec');
__AF.state.highSubD = true;
__AF.rebuildAvatarGeometry();
__AF.undoSculptStroke(); // restores 360-vert pre-BASE-stroke offsets
assert.equal(__AF.state.headSculpt['head_fennec:headSnoutLoft'].length, 360 * 3);
__AF.undoSculptStroke(); // restores unsculpted state
assert.equal(__AF.state.headSculpt['head_fennec:headSnoutLoft'], undefined);
fennecHead = getHeadMesh();
for (let i = 0; i < fennecHead.metadata.bindPositions.length; i++) {
  assert.ok(Math.abs(fennecHead.getVerticesData('position')[i] - fennecHead.metadata.bindPositions[i]) < 1e-7);
}

// 11e. AFBuildCode stays < 4,096 chars on 370 sculpted vertices, and AFApplyRecord maps legacy unscoped arrays AFTER record.parts.
__AF.state.headSculpt['head_fennec:headSnoutLoft'] = full370.map((v) => (Number.isFinite(v) ? v : 0));
const builtCode = await app.AFBuildCode();
assert.ok(builtCode.length < 4096);

const legacyWolfRecord = {
  format: 'anthroforge.character',
  version: 1,
  id: 'chr_legacywolf00000000000001',
  name: 'Legacy Wolf',
  base: { body: 'af_body_neutral_v1', head: 'af_head_neutral_v2' },
  sliders: {},
  species_preset: { preset: 'wolf', label: 'Arctic Wolf Preset' },
  parts: [{ slot: 'head', part: 'head_wolf' }],
  fur: {},
  materials: {},
  identity: {
    species: 'wolf',
    morphs: { height: 1.1 },
    head_sculpt: {
      headSnoutLoft: (() => {
        const a = new Array(370 * 3).fill(0);
        a[0] = 0.025;
        a[1] = Number.NaN;
        a[18 * 3] = -0.025;
        return a;
      })(),
    },
  },
};
app.AFApplyRecord(legacyWolfRecord);
assert.equal(__AF.state.equipped.head, 'head_wolf');
assert.ok(Array.isArray(__AF.state.headSculpt['head_wolf:headSnoutLoft']));
assert.equal(__AF.state.headSculpt['head_fennec:headSnoutLoft'], undefined);
assert.equal(__AF.state.headSculpt['head_wolf:headSnoutLoft'][0], 0.025);
assert.equal(__AF.state.headSculpt['head_wolf:headSnoutLoft'][1], 0);
const importedWolfHead = getHeadMesh();
assert.ok(
  Math.abs(importedWolfHead.getVerticesData('position')[0] - (importedWolfHead.metadata.bindPositions[0] + 0.025 * 1.1)) < 1e-6,
);

// 12. Boundary size guards: > 1,000,000 chars and > 4,194,304 decompressed bytes rejected.
const MAX_CODE_CHARS = 1_000_000;
const MAX_DECOMPRESSED_BYTES = 4 * 1024 * 1024;
await assert.rejects(
  () => AFShareCode.decodeShareCode('AF1-' + 'A'.repeat(MAX_CODE_CHARS)),
  /size limit/
);
const bombComp = zlib.deflateSync(Buffer.alloc(MAX_DECOMPRESSED_BYTES + 1, 0x20), { level: 9 });
const bombCode = AFShareCode.frameFromCompressed(bombComp);
assert.ok(bombCode.length < MAX_CODE_CHARS, 'compressed bomb must fit inside character limit');
await assert.rejects(
  () => AFShareCode.decodeShareCode(bombCode),
  /expands beyond the 4194304-byte limit/
);
assert.throws(
  () => AFShareCode.canonicalBytes({ ...record, identity: { pad: 'x'.repeat(MAX_DECOMPRESSED_BYTES + 1) } }),
  /size limit/
);

// 13. Shared record helper (record.js): preserves Crockford ULID, name,
//     species_preset.label, identity.head_shape, and quantized identity.head_sculpt
//     across Mini App -> AF1- -> Desktop v2 round-trips.
const SPECIES_PRESETS = {
  fennec: { label: 'Fennec Fox Preset' },
  wolf: { label: 'Arctic Wolf Preset' },
};
function makeMockState() {
  return {
    adultContentEnabled: false,
    activeSpecies: 'fennec',
    baseBody: 'max',
    characterName: '',
    equipped: { head: 'head_fennec', ears: 'ears_fennec', tail: 'tail_fennec', pelvis: 'pelvis_smooth' },
    colors: { primary: '#e09f5a', secondary: '#fff3e0' },
    morphs: { height: 1.0, ears: 1.0, tail: 1.0 },
    bodyslide: { samson: 0, samuel: 0, samael: 0, glutes: 0, traps: 0, meaner: 0 },
    sos: { length: 1.0, knot: 0 },
    drivers: { jawOpen: 0, earPerk: 50 },
    coreSliders: {},
  };
}

let miniAppNameInput = 'Kael the Sculpted Wolf';
const miniState = makeMockState();
miniState.activeSpecies = 'wolf';
miniState.baseBody = 'maxwell';
miniState.equipped.head = 'head_wolf';
miniState.morphs.height = 1.08;
miniState.bodyslide.samson = 60;
miniState.bodyslide.meaner = 40;
miniState.sos.knot = 30;
miniState.drivers.jawOpen = 18;
miniState.headShape = {
  width: 1.14, height: 0.96, muzzleWidth: 1.28, muzzleHeight: 1.05,
  jawWidth: 1.22, cheek: 0.92, brow: 1.35,
};
miniState.headSculpt = {
  head_wolf: [0.012, -0.008, 0.025, 0.0, -0.014, 0.019],
};

const miniHelper = AFRecord.createRecordHelper({
  state: miniState,
  source: 'telegram-miniapp',
  speciesPresets: SPECIES_PRESETS,
  getName: () => miniAppNameInput,
  setName: (n) => { miniAppNameInput = n; },
});
assert.equal(globalThis.AFBuildRecord, miniHelper.buildRecord);

const miniExport = miniHelper.buildRecord();
const expectedPackedWolfSculpt = AFShareCode.packHeadSculpt(miniState.headSculpt, 'head_wolf');
assert.match(miniExport.id, /^chr_[0-9ABCDEFGHJKMNPQRSTVWXYZ]{26}$/);
assert.equal(miniExport.name, 'Kael the Sculpted Wolf');
assert.deepEqual(miniExport.species_preset, { preset: 'wolf', label: 'Arctic Wolf Preset' });
assert.deepEqual(miniExport.identity.head_shape, miniState.headShape);
assert.deepEqual(miniExport.identity.head_sculpt, expectedPackedWolfSculpt);
assert.equal(miniExport.identity.source, 'telegram-miniapp');

// Encode in Mini App, decode & import into Desktop v2 helper, then export .afchar.json.
const miniCode = await AFShareCode.encodeShareCode(miniExport);
const v2State = makeMockState(); // Starts without headShape/headSculpt customizations, activeSpecies='fennec'
let v2SyncCount = 0;
const v2Helper = AFRecord.createRecordHelper({
  state: v2State,
  source: 'web',
  speciesPresets: SPECIES_PRESETS,
  getName: () => v2State.characterName || v2State.activeSpecies || 'Unnamed',
  setName: (n) => { v2State.characterName = n; },
  onAfterApply: () => { v2SyncCount++; },
});

const decodedForV2 = await AFShareCode.decodeShareCode(miniCode);
v2Helper.applyRecord(decodedForV2);
assert.equal(v2SyncCount, 1);
assert.deepEqual(v2State.headSculpt['head_wolf:head_wolf'], [0.012, -0.008, 0.025, 0, -0.014, 0.019]);

const v2Export = v2Helper.buildRecord();
assert.equal(v2Export.id, miniExport.id);
assert.equal(v2Export.name, 'Kael the Sculpted Wolf');
assert.deepEqual(v2Export.species_preset, { preset: 'wolf', label: 'Arctic Wolf Preset' });
assert.deepEqual(v2Export.identity.head_shape, miniState.headShape);
assert.deepEqual(v2Export.identity.head_sculpt, expectedPackedWolfSculpt);
assert.equal(v2Export.identity.source, 'web');
assert.equal(v2Export.identity.base_body, 'maxwell');
assert.deepEqual(v2Export.sliders, miniExport.sliders);
assert.deepEqual(v2Export.identity.morphs, miniExport.identity.morphs);
assert.equal(miniExport.identity.sos, undefined, 'SFW save must omit identity.sos');
assert.equal(v2Export.identity.sos, undefined, 'SFW re-export must omit identity.sos');
assert.deepEqual(v2Export.identity.drivers, miniExport.identity.drivers);
assert.deepEqual(v2Export.parts, miniExport.parts);

// 13b. Opted-in adult save preserves identity.sos only when an adult pelvis part is active,
//      and importing an adult share code while SFW mode is active equips pelvis_smooth + notifies.
miniState.adultContentEnabled = true;
miniState.equipped.pelvis = 'pelvis_smooth';
const unusedAdultExport = miniHelper.buildRecord();
assert.equal(unusedAdultExport.identity.sos, undefined, 'unused adult preference (smooth pelvis) must omit identity.sos');

miniState.equipped.pelvis = 'pelvis_canine';
miniState.sos.length = 1.35;
miniState.sos.knot = 45;
const adultExport = miniHelper.buildRecord();
assert.deepEqual(adultExport.identity.sos, { length: 1.35, knot: 45 });
assert.equal(adultExport.identity.equipped.pelvis, 'pelvis_canine');
const adultCode = await AFShareCode.encodeShareCode(adultExport);

// Import adult share code into SFW Desktop v2 state -> smooth pelvis fallback + toast notice.
const sfwImportToasts = [];
const sfwImportState = makeMockState();
const sfwImportHelper = AFRecord.createRecordHelper({
  state: sfwImportState,
  source: 'web',
  speciesPresets: SPECIES_PRESETS,
  toast: (msg) => sfwImportToasts.push(msg),
});
const decodedAdult = await AFShareCode.decodeShareCode(adultCode);
sfwImportHelper.applyRecord(decodedAdult);
assert.equal(sfwImportState.equipped.pelvis, 'pelvis_smooth');
assert.equal(sfwImportState.sos.length, 1.0, 'SFW import must not apply identity.sos');
assert.equal(sfwImportState.sos.knot, 0, 'SFW import must not apply identity.sos');
assert.ok(sfwImportToasts.some((t) => /SFW mode blocked adult anatomy/.test(t)), 'SFW import must notify user');

// Import adult share code when adultContentEnabled is true -> equips pelvis_canine + restores sos.
const adultImportState = makeMockState();
adultImportState.adultContentEnabled = true;
const adultImportHelper = AFRecord.createRecordHelper({
  state: adultImportState,
  source: 'web',
  speciesPresets: SPECIES_PRESETS,
});
adultImportHelper.applyRecord(decodedAdult);
assert.equal(adultImportState.equipped.pelvis, 'pelvis_canine');
assert.equal(adultImportState.sos.length, 1.35);
assert.equal(adultImportState.sos.knot, 45);

// Canonical preset round-trip through AFRecord preserves preset id, name, head_sliders & label,
// resets previously set bodyslide sliders to 0, and preserves all preset sliders.
const pynDecoded = await AFShareCode.decodeShareCode(AFPresets.presets[2].share_code);
v2Helper.applyRecord(pynDecoded);
const pynReExported = v2Helper.buildRecord();
assert.equal(pynReExported.id, 'chr_preset_pyn');
assert.equal(pynReExported.name, 'Pyn');
assert.deepEqual(pynReExported.species_preset.head_sliders, pynDecoded.species_preset.head_sliders);
assert.ok(pynReExported.species_preset.label);
assert.equal(pynReExported.sliders['body.build.muscle'], 0);
for (const [sid, val] of Object.entries(pynDecoded.sliders)) {
  assert.ok(sid in pynReExported.sliders, `missing slider ${sid}`);
  assert.ok(Math.abs(pynReExported.sliders[sid] - val) < 1e-12, `slider ${sid} drifted`);
}

// 14. Shared import modal handler populates presets, imports valid codes, and surfaces bomb errors.
function makeElement(id = '') {
  return {
    id,
    value: '',
    textContent: '',
    children: [],
    listeners: {},
    classList: {
      classes: new Set(['hidden']),
      add(c) { this.classes.add(c); },
      remove(c) { this.classes.delete(c); },
    },
    appendChild(child) { this.children.push(child); },
    addEventListener(type, fn) { this.listeners[type] = fn; },
  };
}
const els = {
  'btn-import-sharecode': makeElement('btn-import-sharecode'),
  'af-import-modal': makeElement('af-import-modal'),
  'af-import-preset': makeElement('af-import-preset'),
  'af-import-code': makeElement('af-import-code'),
  'af-import-status': makeElement('af-import-status'),
  'af-import-cancel': makeElement('af-import-cancel'),
  'af-import-go': makeElement('af-import-go'),
};
const toasts = [];
const modalBinding = v2Helper.bindImportModal({
  document: {
    getElementById: (id) => els[id] || null,
    createElement: (tag) => makeElement(tag),
  },
  toast: (msg) => toasts.push(msg),
});
assert.equal(els['af-import-preset'].children.length, AFPresets.presets.length);

// Oversized / decompression-bomb share code displays clear error in modal status.
els['af-import-code'].value = bombCode;
const failedImport = await modalBinding.runImport();
assert.equal(failedImport, null);
assert.match(els['af-import-status'].textContent, /^⛔ Import failed: .*4194304-byte limit/);

// Valid share code imports cleanly and fires toast.
els['af-import-code'].value = miniCode;
const okImport = await modalBinding.runImport();
assert.equal(okImport.name, 'Kael the Sculpted Wolf');
assert.match(els['af-import-status'].textContent, /^✅ Imported Kael the Sculpted Wolf/);
assert.deepEqual(toasts, ['✅ Imported Kael the Sculpted Wolf']);

// 15. Both web apps reference the 6 shared scripts and have zero inline duplicates.
const REPO_ROOT = path.resolve(ROOT, '..');
const v2HtmlPath = path.join(REPO_ROOT, 'anthroforge-v2', 'anthroforge_3d_pro_v2.html');
const miniHtmlPath = path.join(ROOT, 'telegram-miniapp', 'index.html');
const v2Html = readFileSync(v2HtmlPath, 'utf8');
const miniHtml = readFileSync(miniHtmlPath, 'utf8');

for (const scriptName of ['sharecode.js', 'vocabulary.js', 'presets.js', 'record.js', 'sculpt.js', 'studio-engine.js', 'plan_rigs.js']) {
  const canonicalPath = path.join(ROOT, 'telegram-miniapp', scriptName);
  assert.match(
    v2Html,
    new RegExp(`<script\\s+src=["']\\.\\./anthroforge-app/telegram-miniapp/${scriptName}["']\\s*></script>`),
    `v2 HTML must load shared ${scriptName}`
  );
  assert.equal(
    path.resolve(path.dirname(v2HtmlPath), '..', 'anthroforge-app', 'telegram-miniapp', scriptName),
    canonicalPath
  );
  assert.match(
    miniHtml,
    new RegExp(`<script\\s+src=["']${scriptName}["']\\s*></script>`),
    `Mini App HTML must load shared ${scriptName}`
  );
}
for (const forbidden of [
  'AF_VOCABULARY',
  'function decodeShareCode',
  'AF_PRESETS',
  'buildAfcharRecord',
  'applyAfcharRecord',
  'BASE_BODY_PROFILES',
  'function initBabylon(',
  'function rebuildAvatarGeometry(',
  'function createOrganicLoftMesh(',
]) {
  assert.ok(!v2Html.includes(forbidden), `v2 HTML must not contain inline ${forbidden}`);
}
for (const forbidden of [
  'BASE_BODY_PROFILES',
  'function initBabylon(',
  'function rebuildAvatarGeometry(',
  'function createOrganicLoftMesh(',
]) {
  assert.ok(!miniHtml.includes(forbidden), `Mini App HTML must not contain inline ${forbidden}`);
}

// 16. Lossless round-trip (6 colors, manualBoneOffsets, fur, head_sliders, export_scale),
//     zero state leak on full import, per-layer remix, diff warnings, and .afchar.json loader.
const fullStateA = {
  activeSpecies: 'dragon',
  baseBody: 'bara',
  characterName: 'Ember',
  equipped: { head: 'head_dragon', ears: 'ears_dragon', wings: 'wings_dragon', tail: 'tail_dragon', pelvis: 'pelvis_smooth' },
  colors: { primary: '#aa2211', secondary: '#ffdd99', accent: '#33ccff', glow: '#ff6600', claws: '#111111', finish: 'glossy' },
  morphs: { height: 1.22, torso: 1.30, shoulders: 1.25, muzzle: 1.15, ears: 0.90, limbs: 1.10, tail: 1.40, wings: 1.50 },
  bodyslide: { samson: 75, samuel: 30, samael: 10, glutes: 50, traps: 60, meaner: 45 },
  sos: { length: 1.20, girth: 1.15, knot: 60, lift: 15, curve: 20, scrot: 1.10 },
  drivers: { jawOpen: 35, earPerk: 80, wingSpread: 95, tailCurl: 65 },
  headShape: { width: 1.12, height: 0.94, muzzleWidth: 1.20, muzzleHeight: 1.04, jawWidth: 1.18, cheek: 0.95, brow: 1.25 },
  headSculpt: {},
  manualBoneOffsets: {
    Chest: { rx: 12, ry: -8, rz: 4 },
    Head: { rx: -5, ry: 15, rz: 0 },
    Neck: { rx: 0, ry: 0, rz: 0 },
  },
  coreSliders: {},
};
const cleanDefaults = {
  activeSpecies: 'fennec',
  baseBody: 'max',
  equipped: { head: 'head_fennec', ears: 'ears_fennec', wings: 'none', tail: 'tail_fennec', pelvis: 'pelvis_smooth' },
  colors: { primary: '#e09f5a', secondary: '#fff3e0', accent: '#22d3ee', glow: '#38bdf8', claws: '#1e293b', finish: 'matte' },
  morphs: { height: 1.0, torso: 1.0, shoulders: 1.0, muzzle: 1.0, ears: 1.0, limbs: 1.0, tail: 1.0, wings: 1.0 },
  bodyslide: { samson: 0, samuel: 0, samael: 0, glutes: 0, traps: 0, meaner: 0 },
  sos: { length: 1.0, girth: 1.0, knot: 0, lift: 0, curve: 0, scrot: 1.0 },
  drivers: { jawOpen: 0, earPerk: 50, wingSpread: 0, tailCurl: 0 },
};
const remixHelper = AFRecord.createRecordHelper({
  state: fullStateA,
  defaults: cleanDefaults,
  source: 'web',
  speciesPresets: { ...SPECIES_PRESETS, dragon: { label: 'Solar Dragon Preset' } },
  partCatalog: [
    { id: 'head_fennec' }, { id: 'head_dragon' }, { id: 'ears_fennec' },
    { id: 'ears_dragon' }, { id: 'wings_dragon' }, { id: 'tail_dragon' },
    { id: 'tail_fennec' }, { id: 'pelvis_smooth' },
  ],
  getName: () => fullStateA.characterName,
  setName: (n) => { fullStateA.characterName = n; },
  exposeGlobal: false,
});

const dragonRecord = remixHelper.buildRecord();
assert.deepEqual(dragonRecord.materials.colors, fullStateA.colors);
assert.deepEqual(dragonRecord.identity.pose, {
  Chest: { rx: 12, ry: -8, rz: 4 },
  Head: { rx: -5, ry: 15, rz: 0 },
});
const dragonCode = await remixHelper.buildShareCode();
assert.ok(dragonCode.startsWith('AF1-') && dragonCode.length < 4096);

// Cross-language proof: v2 share code decodes identically in Python core.sharecode.decode.
const pyDragonOut = execFileSync(
  pyBin,
  [
    '-c',
    'import json, sys; from core.sharecode import decode; ch = decode(sys.argv[1]); print(json.dumps(ch.to_dict(include_provenance=False)))',
    dragonCode,
  ],
  { cwd: ROOT, encoding: 'utf8' },
);
const pyDragon = JSON.parse(pyDragonOut.trim());
assert.equal(pyDragon.name, 'Ember');
assert.deepEqual(pyDragon.materials.colors, fullStateA.colors);
assert.deepEqual(pyDragon.identity.pose, {
  Chest: { rx: 12, ry: -8, rz: 4 },
  Head: { rx: -5, ry: 15, rz: 0 },
});

// Full import of Sen after editing Dragon must leave ZERO leaked state.
const senPreset = AFPresets.presets.find((p) => p.id === 'chr_preset_sen');
assert.ok(senPreset, 'Sen preset must exist');
const senRec = await AFShareCode.decodeShareCode(senPreset.share_code);
remixHelper.applyRecord(senRec);
assert.equal(fullStateA.characterName, 'Sen');
assert.equal(fullStateA.baseBody, 'max');
assert.equal(fullStateA.equipped.wings, 'none');
assert.deepEqual(fullStateA.colors, cleanDefaults.colors);
assert.deepEqual(fullStateA.manualBoneOffsets.Chest, { rx: 0, ry: 0, rz: 0 });
assert.deepEqual(fullStateA.manualBoneOffsets.Head, { rx: 0, ry: 0, rz: 0 });
assert.equal(fullStateA.morphs.wings, 1.0);
assert.equal(fullStateA.sos.knot, 0);
assert.equal(fullStateA.drivers.jawOpen, 0);

// Round-tripping Sen preserves fur, head_sliders, export_scale, and name.
const senRoundTrip = remixHelper.buildRecord();
assert.equal(senRoundTrip.name, 'Sen');
assert.deepEqual(senRoundTrip.fur, { profile: 'species.bear.coat' });
assert.equal(senRoundTrip.species_preset.export_scale, 1.74);
assert.deepEqual(senRoundTrip.species_preset.head_sliders, senRec.species_preset.head_sliders);

// Per-layer remix: importing ONLY pose + colors from Dragon onto Sen leaves Sen's body/head/species/parts intact!
const diffBeforeRemix = remixHelper.computeImportDiff(dragonRecord, ['pose', 'colors']);
assert.equal(diffBeforeRemix.layers.pose.changed, true);
assert.equal(diffBeforeRemix.layers.colors.changed, true);
remixHelper.applyRecord(dragonRecord, { layers: ['pose', 'colors'] });
assert.equal(fullStateA.characterName, 'Sen'); // name untouched on partial remix
assert.equal(fullStateA.baseBody, 'max'); // body untouched
assert.equal(fullStateA.equipped.wings, 'none'); // parts untouched
assert.deepEqual(fullStateA.colors, dragonRecord.materials.colors); // colors updated
assert.deepEqual(fullStateA.manualBoneOffsets.Chest, { rx: 12, ry: -8, rz: 4 }); // pose updated
assert.equal(fullStateA.drivers.jawOpen, 35); // pose drivers updated
assert.equal(remixHelper.buildRecord().species_preset.export_scale, 1.74); // species untouched

// Legacy nested identity.pose.manualBoneOffsets records also import cleanly.
const legacyNestedPoseRec = {
  ...dragonRecord,
  identity: { ...dragonRecord.identity, pose: { manualBoneOffsets: { Chest: { rx: 7, ry: 3, rz: -2 } } } },
};
remixHelper.applyRecord(legacyNestedPoseRec, { layers: ['pose'] });
assert.deepEqual(fullStateA.manualBoneOffsets.Chest, { rx: 7, ry: 3, rz: -2 });

// Explicit warnings for unknown sliders and missing parts.
const warnRecord = {
  ...dragonRecord,
  parts: [{ slot: 'head', part: 'head_missing_xyz' }],
  identity: { ...dragonRecord.identity, unmapped_sliders: { 'bodyslide.unknown_foo': 42 } },
};
const warnList = remixHelper.inspectImportWarnings(warnRecord);
assert.ok(warnList.some((w) => w.includes('bodyslide.unknown_foo')), 'must warn on unknown slider');
assert.ok(warnList.some((w) => w.includes('head_missing_xyz')), 'must warn on missing part');

// .afchar.json file loader works cleanly.
const loadedFromFile = await remixHelper.importJsonFile({
  name: 'ember.afchar.json',
  text: async () => JSON.stringify(dragonRecord),
});
assert.equal(loadedFromFile.record.name, 'Ember');
assert.equal(fullStateA.characterName, 'Ember');
assert.equal(fullStateA.baseBody, 'bara');

// Both studio HTML files expose JSON loader, layer checkboxes, diff preview, and v2 Copy AF1-.
for (const html of [v2Html, miniHtml]) {
  for (const id of [
    'btn-import-json', 'file-import-json', 'af-import-file',
    'af-layer-species', 'af-layer-body', 'af-layer-head',
    'af-layer-pose', 'af-layer-parts', 'af-layer-colors',
    'af-import-diff', 'af-import-warnings',
  ]) {
    assert.ok(html.includes(`id="${id}"`), `studio HTML must include #${id}`);
  }
}
assert.ok(v2Html.includes('id="btn-copy-sharecode"'), 'v2 HTML must include Copy AF1- button');

// 16b. Web slots carry under identity.equipped while canonical parts stay in parts[].
assert.deepEqual(canonical.parts, []);
assert.deepEqual(canonical.identity.equipped, { head: 'head_fennec' });
assert.deepEqual(miniExport.parts, []);
assert.equal(miniExport.identity.equipped.head, 'head_wolf');
assert.equal(v2State.equipped.head, 'head_wolf');

// 17. Unknown imported sliders are quarantined under identity.unmapped_sliders with an inline warning.
const unknownSliderRec = {
  ...record,
  name: 'Future Slider Fox',
  sliders: {
    'body.belly.protrusion': 0.4,
    'body.future_custom_slider': 0.85,
  },
};
const unknownSliderCode = await AFShareCode.encodeShareCode(unknownSliderRec);
els['af-import-code'].value = unknownSliderCode;
const quarantinedImport = await modalBinding.runImport();
assert.equal(quarantinedImport.name, 'Future Slider Fox');
assert.match(els['af-import-status'].textContent, /⚠️ Imported Future Slider Fox with warning:.*body\.future_custom_slider/);
const afterQuarantine = v2Helper.buildRecord();
assert.equal(afterQuarantine.sliders['body.future_custom_slider'], undefined);
assert.equal(afterQuarantine.identity.unmapped_sliders['body.future_custom_slider'], 0.85);
assert.equal(AFVocabulary.validateRecord(afterQuarantine).ok, true);

// 18. AFBuildCode blocks unknown sliders inline before encode/sendData, and lifts 4096-char cap for clipboard copy.
__AF.state.coreSliders['body.not_registered'] = 0.5;
await assert.rejects(() => app.AFBuildCode(), /unknown slider id: 'body\.not_registered'/);
delete __AF.state.coreSliders['body.not_registered'];

// Large high-entropy multi-mesh sculpt (>4096 chars) succeeds in AFBuildCode() for clipboard copy.
const hugeSculpt = {};
let r2 = 1337;
const nextR2 = () => { r2 = (r2 * 16807) % 2147483647; return (r2 / 2147483647) * 2 - 1; };
for (let m = 0; m < 6; m++) {
  const arr = new Array(500 * 3);
  for (let i = 0; i < arr.length; i++) arr[i] = nextR2() * 0.25;
  hugeSculpt[`head_fennec:mesh_${m}`] = arr;
}
__AF.state.equipped.head = 'head_fennec';
__AF.state.headSculpt = hugeSculpt;
const largeCopyCode = await app.AFBuildCode();
assert.ok(largeCopyCode.length > 4096, `expected sculpted copy code > 4096 chars, got ${largeCopyCode.length}`);
const decodedLarge = await AFShareCode.decodeShareCode(largeCopyCode);
assert.equal(decodedLarge.format, 'anthroforge.character');
__AF.state.headSculpt = {};

// 19. External GLB preview hides studio avatar meshes and Clear .GLB restores them.
assert.equal(__AF.isStudioAvatarVisible(), true);
const mockImportedMesh = new app.BABYLON.Mesh('external_preview_mesh', [0, 0, 0, 1, 1, 0, 0, 2, 0], [0, 1, 2]);
mockImportedMesh.getBoundingInfo = () => ({
  boundingBox: {
    minimumWorld: new app.BABYLON.Vector3(0, 0, 0),
    maximumWorld: new app.BABYLON.Vector3(1, 2, 1),
  },
});
app.BABYLON.SceneLoader = {
  IsPluginForExtensionAvailable: (ext) => ext === '.glb',
  ImportMeshAsync: async () => ({ meshes: [mockImportedMesh] }),
};
__AF.importExternalGlbFile({ name: 'study_preview.glb' });
await new Promise((resolve) => setTimeout(resolve, 10));
assert.equal(__AF.state.importedGlbMeshes.length, 1);
assert.equal(mockImportedMesh.metadata.importedPreview, true);
assert.equal(__AF.isStudioAvatarVisible(), false);
__AF.clearImportedGlbPreview();
assert.equal(__AF.state.importedGlbMeshes.length, 0);
assert.equal(mockImportedMesh.disposed, true);
assert.equal(__AF.isStudioAvatarVisible(), true);

// 20. Modular body-plan contract & sharecode round-trip in JS
for (const plan of ['plan.biped', 'plan.quadruped_taur', 'plan.quadruped_feral', 'plan.naga']) {
  for (const legStyle of ['plantigrade', 'digitigrade']) {
    const planRec = {
      ...record,
      body_plan: plan,
      leg_style: legStyle,
      plan_sliders: {
        'plan.quadruped_taur': { 'plan.foreleg.length': 1.15, 'plan.hindleg.length': 0.9 },
        'plan.naga': { 'serpent.length': 1.3, 'serpent.girth': 1.1 },
      },
    };
    const code = await AFShareCode.encodeShareCode(planRec);
    const decoded = await AFShareCode.decodeShareCode(code);
    assert.equal(decoded.body_plan, plan);
    assert.equal(decoded.leg_style, legStyle);
    assert.deepEqual(decoded.plan_sliders, planRec.plan_sliders);
  }
}
const translatedPlan = AFVocabulary.translateRecord({
  ...record,
  body_plan: 'centaur',
  leg_style: 'digitigrade',
  sliders: { 'plan.foreleg.length': 1.18, 'serpent.length': 1.25 },
});
assert.equal(translatedPlan.record.body_plan, 'plan.quadruped_taur');
assert.equal(translatedPlan.record.leg_style, 'digitigrade');
assert.equal(translatedPlan.record.sliders['plan.foreleg.length'], 1.18);
assert.equal(translatedPlan.record.sliders['serpent.length'], 1.25);

assert.equal(AFPlanRigs.getRigHierarchy('plan.biped', 'plantigrade').length, 36);
assert.equal(AFPlanRigs.getRigHierarchy('plan.biped', 'digitigrade').length, 38);
assert.ok(AFPlanRigs.getRigHierarchy('plan.biped', 'digitigrade').some((b) => b.name === 'Hock_L'));
assert.deepEqual(AFPlanRigs.getExcludedSlots('plan.quadruped_feral'), ['armL', 'armR']);
assert.deepEqual(AFPlanRigs.getExcludedSlots('plan.naga'), ['legL', 'legR', 'tail']);

// 21. Mini App harness adult-gating, groin markers, and SFW pelvis skin weights.
assert.equal(__AF.state.adultContentEnabled, false, 'Mini App must boot with adultContentEnabled=false');
assert.equal(__AF.state.equipped.pelvis, 'pelvis_smooth');
__AF.state.showSkeleton = true;
__AF.setAdultContentEnabled(false, { persist: false, silent: true });
const genVisualsSfw = __AF.boneVisuals.filter((v) => v.metadata && __AF.GENITAL_BONE_NAMES.has(v.metadata.boneName));
assert.equal(genVisualsSfw.length, 6);
assert.ok(genVisualsSfw.every((v) => v.isVisible === false), 'SFW mode must hide all 6 groin rig markers even when skeleton overlay is on');

// Verify pelvisLoft has zero genital bone weights and normalized weights summing to 1.0.
const pelvisMeshSfw = __AF.meshes.find((m) => m.name === 'pelvisLoft');
assert.ok(pelvisMeshSfw, 'pelvisLoft mesh must exist');
const pIndices = pelvisMeshSfw.metadata.matricesIndices;
const pWeights = pelvisMeshSfw.metadata.matricesWeights;
assert.ok(pIndices && pWeights);
const sfwBoneLimit = __AF.BONE_HIERARCHY.length - __AF.GENITAL_BONE_NAMES.size;
for (let v = 0; v < pIndices.length / 4; v++) {
  let sum = 0;
  for (let k = 0; k < 4; k++) {
    const bi = pIndices[v * 4 + k];
    const bw = pWeights[v * 4 + k];
    const bDef = __AF.BONE_HIERARCHY[bi];
    assert.ok(
      bi < sfwBoneLimit && (!bDef || !__AF.GENITAL_BONE_NAMES.has(bDef.name)),
      `SFW pelvisLoft vertex ${v} must not reference genital bone index ${bi}`
    );
    sum += bw;
  }
  assert.ok(Math.abs(sum - 1.0) < 1e-5, `SFW pelvisLoft vertex ${v} weights must be normalized (got ${sum})`);
}

// Attempting to equip adult pelvis in SFW mode is blocked.
__AF.equipPart('pelvis_canine', 'pelvis');
assert.equal(__AF.state.equipped.pelvis, 'pelvis_smooth');

// Enabling adult preference reveals groin markers and allows equipping adult pelvis; disabling restores pelvis_smooth.
__AF.setAdultContentEnabled(true, { persist: false, silent: true });
assert.equal(__AF.state.adultContentEnabled, true);
assert.ok(genVisualsSfw.every((v) => v.isVisible === true), 'Adult mode must reveal groin rig markers when skeleton overlay is on');
__AF.equipPart('pelvis_canine', 'pelvis');
assert.equal(__AF.state.equipped.pelvis, 'pelvis_canine');
assert.equal(__AF.hasActiveAdultPelvis(), true);

__AF.setAdultContentEnabled(false, { persist: false, silent: true });
assert.equal(__AF.state.adultContentEnabled, false);
assert.equal(__AF.state.equipped.pelvis, 'pelvis_smooth');
assert.equal(__AF.hasActiveAdultPelvis(), false);
assert.ok(genVisualsSfw.every((v) => v.isVisible === false), 'Disabling adult mode must re-hide groin rig markers');

// 21. Clean-default reset + full state round-trip (colors, finish, species, parts, sliders, drivers, bone poses)
//     and .afchar.json JSON text / file import without binary parser errors.
const richState = {
  activeSpecies: 'dragon',
  baseBody: 'bara',
  characterName: 'Ignis',
  equipped: { head: 'head_dragon', ears: 'horns_dragon', torso: 'torso_dragon', tail: 'tail_dragon', pelvis: 'pelvis_smooth' },
  colors: { primary: '#aa1122', secondary: '#ffdd44', accent: '#220011', glow: '#ff6600', claws: '#ffffaa', finish: 'scales' },
  morphs: { height: 1.18, ears: 1.25, tail: 1.30 },
  bodyslide: { samson: 75, samuel: 10, samael: 0, glutes: 40, traps: 55, meaner: 65 },
  sos: { length: 1.15, girth: 1.05, knot: 45, lift: 15, curve: 20, scrot: 1.1 },
  drivers: { jawOpen: 42, earPerk: 80, wingSpread: 90, tailCurl: 35 },
  coreSliders: {},
  manualBoneOffsets: {
    Head: { rx: 12, ry: -18, rz: 4 },
    Chest: { rx: 0, ry: 0, rz: 0 },
    Tail_1: { rx: -25, ry: 10, rz: 0 },
  },
  headShape: { width: 1.15, height: 0.94, muzzleWidth: 1.22, muzzleHeight: 1.08, jawWidth: 1.19, cheek: 0.96, brow: 1.28 },
  headSculpt: { 'head_dragon:headSnoutLoft': [0.015, -0.009, 0.022, 0, 0, 0] },
};
const richHelper = AFRecord.createRecordHelper({
  state: richState,
  source: 'web',
  speciesPresets: SPECIES_PRESETS,
  getName: () => richState.characterName,
  setName: (n) => { richState.characterName = n; },
});
const richRecord = richHelper.buildRecord({ step: 1e-4, maxChars: 1000000 });
assert.equal(richRecord.materials.colors.finish, 'scales');
assert.deepEqual(richRecord.identity.pose, {
  Head: { rx: 12, ry: -18, rz: 4 },
  Tail_1: { rx: -25, ry: 10, rz: 0 },
});

// Import richRecord via raw .afchar.json text into a dirty state and verify zero stale values remain.
const dirtyState = {
  activeSpecies: 'wolf',
  baseBody: 'maxine',
  characterName: 'Stale Build',
  equipped: { head: 'head_wolf', ears: 'ears_wolf', torso: 'torso_wolf', tail: 'tail_wolf', pelvis: 'pelvis_smooth' },
  colors: { primary: '#111111', secondary: '#222222', accent: '#333333', glow: '#444444', claws: '#555555', finish: 'cyber' },
  morphs: { height: 0.85, ears: 0.70, tail: 0.60 },
  bodyslide: { samson: 99, samuel: 88, samael: 77, glutes: 66, traps: 55, meaner: 44 },
  sos: { length: 1.5, girth: 1.5, knot: 90, lift: 40, curve: 40, scrot: 1.5 },
  drivers: { jawOpen: 99, earPerk: 10, wingSpread: 5, tailCurl: 95 },
  coreSliders: { 'body.stale.slider': 0.99 },
  manualBoneOffsets: {
    Head: { rx: 0, ry: 0, rz: 0 },
    Chest: { rx: 45, ry: 30, rz: -15 },
    Tail_1: { rx: 0, ry: 0, rz: 0 },
  },
  headShape: { width: 1.4, height: 1.4, muzzleWidth: 1.4, muzzleHeight: 1.4, jawWidth: 1.4, cheek: 1.4, brow: 1.4 },
  headSculpt: { 'head_wolf:headSnoutLoft': [0.05, 0.05, 0.05] },
};
const dirtyHelper = AFRecord.createRecordHelper({
  state: dirtyState,
  source: 'web',
  speciesPresets: SPECIES_PRESETS,
  getName: () => dirtyState.characterName,
  setName: (n) => { dirtyState.characterName = n; },
});
await dirtyHelper.importText(JSON.stringify(richRecord, null, 2));
assert.equal(dirtyState.characterName, 'Ignis');
assert.equal(dirtyState.activeSpecies, 'dragon');
assert.equal(dirtyState.baseBody, 'bara');
assert.equal(dirtyState.colors.finish, 'scales');
assert.equal(dirtyState.colors.primary, '#aa1122');
assert.deepEqual(dirtyState.drivers, richState.drivers);
assert.deepEqual(dirtyState.manualBoneOffsets.Head, { rx: 12, ry: -18, rz: 4 });
assert.deepEqual(dirtyState.manualBoneOffsets.Chest, { rx: 0, ry: 0, rz: 0 }, 'stale Chest bone pose must reset to 0');
assert.deepEqual(dirtyState.manualBoneOffsets.Tail_1, { rx: -25, ry: 10, rz: 0 });
assert.equal(dirtyState.coreSliders['body.stale.slider'], undefined, 'stale canonical sliders must be cleared');
assert.equal(dirtyState.headSculpt['head_wolf:headSnoutLoft'], undefined, 'stale species sculpt must be cleared');

// Verify Python Core validates richRecord (including identity.pose) cleanly under schema v1.
const richCode = await AFShareCode.encodeShareCode(richRecord);
const pyRichOut = execFileSync(
  pyBin,
  [
    '-c',
    [
      'import json, sys',
      'from core.sharecode import decode',
      'from core.sliders import SliderRegistry',
      'ch = decode(sys.argv[1])',
      'rep = ch.validate(SliderRegistry.from_folder("library/sliders"))',
      'print(json.dumps({"name": ch.name, "errors": rep.errors, "pose": ch.identity.get("pose")}))',
    ].join('; '),
    richCode,
  ],
  { cwd: ROOT, encoding: 'utf8' },
);
const pyRichParsed = JSON.parse(pyRichOut.trim());
assert.equal(pyRichParsed.name, 'Ignis');
assert.deepEqual(pyRichParsed.errors, []);
assert.deepEqual(pyRichParsed.pose, richRecord.identity.pose);

// 22. 35% of head vertices sculpted stays < 4,096 chars at 0.1 mm precision,
//     and dense full-head sculpts bypass 4,096-char Telegram limit on clipboard copy.
const partial35 = new Array(360 * 3).fill(0);
for (let v = 0; v < Math.floor(360 * 0.35); v++) {
  partial35[v * 3] = Math.sin(v * 0.21) * 0.018;
  partial35[v * 3 + 1] = Math.cos(v * 0.17) * 0.014;
  partial35[v * 3 + 2] = Math.sin(v * 0.11) * 0.022;
}
const packed35 = AFShareCode.packHeadSculpt({ 'head_fennec:headSnoutLoft': partial35 }, 'head_fennec');
assert.equal(packed35['head_fennec:headSnoutLoft'].q, 1e-4);
const code35 = await AFShareCode.encodeShareCode(AFVocabulary.translateRecord({
  ...web,
  identity: { ...web.identity, head_sculpt: packed35 },
}).record);
assert.ok(code35.length < 4096, `35% sculpted head share code must stay < 4096 chars, got ${code35.length}`);

// Dense sculpt copy via Mini App AFBuildCode({ enforceTelegramLimit: false }) succeeds at 0.1 mm precision even > 4096 chars.
const hugeDense = {};
for (let m = 0; m < 6; m++) {
  const arr = new Array(450 * 3);
  for (let i = 0; i < arr.length; i++) arr[i] = nextRand() * 0.18;
  hugeDense[`head_wolf:denseMesh_${m}`] = arr;
}
__AF.state.equipped.head = 'head_wolf';
__AF.state.headSculpt = hugeDense;
const denseClipboardCode = await app.AFBuildCode({ enforceTelegramLimit: false });
assert.ok(denseClipboardCode.length > 4096, 'dense multi-mesh sculpt should exceed 4096 chars at 0.1 mm');
const decodedDense = await AFShareCode.decodeShareCode(denseClipboardCode);
assert.equal(decodedDense.identity.head_sculpt['head_wolf:denseMesh_0'].q, 1e-4);
__AF.state.headSculpt = {};

// 23. Bounded snapshot undo/redo (50-snapshot cap + gesture debounce + exact restore).
const histState = makeMockState();
histState.manualBoneOffsets = { Chest: { rx: 0, ry: 0, rz: 0 } };
let restoreCalls = 0;
const hist = AFRecord.createHistoryController({
  state: histState,
  maxSnapshots: 50,
  onRestore: () => { restoreCalls++; },
});
for (let step = 1; step <= 60; step++) {
  hist.record(`Step ${step}`);
  histState.bodyslide.samson = step;
}
assert.equal(hist.getCounts().undo, 50, 'history must cap at 50 snapshots');
assert.equal(hist.undo(), true);
assert.equal(histState.bodyslide.samson, 59);
assert.equal(hist.redo(), true);
assert.equal(histState.bodyslide.samson, 60);
assert.equal(restoreCalls, 2);

// Continuous slider drag debounces into a single undo snapshot when flushed.
hist.clear();
histState.morphs.height = 1.0;
hist.scheduleGesture('Drag height', 50);
histState.morphs.height = 1.05;
hist.scheduleGesture('Drag height', 50);
histState.morphs.height = 1.12;
hist.scheduleGesture('Drag height', 50);
histState.morphs.height = 1.20;
hist.flushGesture();
assert.equal(hist.getCounts().undo, 1, 'continuous slider drag must coalesce into 1 snapshot');
hist.undo();
assert.equal(histState.morphs.height, 1.0);
hist.redo();
assert.equal(histState.morphs.height, 1.20);

// 24. Offline localStorage autosave saves & restores draft cleanly.
const mockStore = new Map();
const mockStorage = {
  getItem: (k) => (mockStore.has(k) ? mockStore.get(k) : null),
  setItem: (k, v) => mockStore.set(k, String(v)),
  removeItem: (k) => mockStore.delete(k),
};
const autosave = AFRecord.createAutosaveController({
  storageKey: 'test_draft_v1',
  storage: mockStorage,
  buildRecord: (opts) => richHelper.buildRecord(opts),
});
assert.equal(autosave.saveNow(), true);
const reloadState = makeMockState();
reloadState.manualBoneOffsets = { Head: { rx: 0, ry: 0, rz: 0 }, Tail_1: { rx: 0, ry: 0, rz: 0 } };
const reloadHelper = AFRecord.createRecordHelper({
  state: reloadState,
  source: 'web',
  speciesPresets: SPECIES_PRESETS,
  getName: () => reloadState.characterName,
  setName: (n) => { reloadState.characterName = n; },
});
const restoredDraft = autosave.restoreDraft((rec, opts) => reloadHelper.applyRecord(rec, opts));
assert.equal(restoredDraft.name, 'Ignis');
assert.equal(reloadState.characterName, 'Ignis');
assert.deepEqual(reloadState.manualBoneOffsets.Head, { rx: 12, ry: -18, rz: 4 });

// 25. Both HTML editors expose unified persistence, undo/redo, and external model staging controls.
for (const [label, htmlText] of [['Desktop v2', v2Html], ['Mini App', miniHtml]]) {
  for (const id of ['af-char-name', 'btn-copy-sharecode', 'btn-undo', 'btn-redo', 'external-model-bar', 'btn-toggle-external-overlay', 'btn-clear-external-glb', 'af-import-file']) {
    assert.ok(htmlText.includes(`id="${id}"`), `${label} HTML must contain #${id}`);
  }
  assert.match(htmlText, /id="file-import-glb"[^>]*accept="[^"]*\.afchar\.json/, `${label} file picker must accept .afchar.json`);
}

// 26. Legacy 2-sided DOUBLESIDE loft arrays (740-vert HIGH, 500-vert BASE, 210-vert mandible)
//     resample accurately onto welded single-shell lofts without ring/shell scrambling.
{
  const legacy740 = new Array(2 * 10 * 37 * 3).fill(0);
  // 1 cm +Y bump at ring 2, step 9 on both front and back shells
  legacy740[(2 * 37 + 9) * 3 + 1] = 0.01;
  legacy740[(370 + 2 * 37 + 9) * 3 + 1] = 0.01;
  const welded360 = AFShareCode.resampleLoftOffsets(legacy740, 10, 36, { welded: true });
  assert.equal(welded360.length, 360 * 3);
  assert.equal(welded360[(2 * 36 + 9) * 3 + 1], 0.01);
  // Every other vertex must stay 0 (no ring scrambling)
  for (let v = 0; v < 360; v++) {
    if (v === 2 * 36 + 9) continue;
    assert.equal(welded360[v * 3], 0);
    assert.equal(welded360[v * 3 + 1], 0);
    assert.equal(welded360[v * 3 + 2], 0);
  }

  // Legacy 500-vert BASE DOUBLESIDE -> 240-vert welded BASE
  const legacy500 = new Array(2 * 10 * 25 * 3).fill(0);
  legacy500[(4 * 25 + 6) * 3] = -0.015;
  const welded240 = AFShareCode.resampleLoftOffsets(legacy500, 10, 24, { welded: true });
  assert.equal(welded240.length, 240 * 3);
  assert.equal(welded240[(4 * 24 + 6) * 3], -0.015);

  // Legacy 210-vert mandible DOUBLESIDE -> 100-vert welded mandible (back-shell fallback when front is zero)
  const legacyMandible = new Array(2 * 5 * 21 * 3).fill(0);
  legacyMandible[(105 + 1 * 21 + 5) * 3 + 2] = 0.008;
  const weldedMandible = AFShareCode.resampleLoftOffsets(legacyMandible, 5, 20, { welded: true });
  assert.equal(weldedMandible.length, 100 * 3);
  assert.equal(weldedMandible[(1 * 20 + 5) * 3 + 2], 0.008);
}

// 27. Per-axis sculpt offsets clamp cleanly to signed Int16 [-3.2768 m, +3.2767 m] without throwing
//     and without degrading 0.1 mm quantization precision on normal vertices.
{
  const extreme = new Array(360 * 3).fill(0);
  extreme[0] = 10.0;       // clamps to +3.2767 m
  extreme[1] = -10.0;      // clamps to -3.2768 m
  extreme[2] = 1e308;      // clamps to +3.2767 m (must not overflow qStep to Infinity)
  extreme[3] = -1e308;     // clamps to -3.2768 m
  extreme[4] = 0.01234;    // normal vertex retains 0.1 mm precision -> 0.0123
  extreme[5] = -0.00567;   // normal vertex retains 0.1 mm precision -> -0.0057

  const packedExtreme = AFShareCode.packHeadSculpt({ 'head_wolf:headSnoutLoft': extreme }, 'head_wolf');
  assert.equal(packedExtreme['head_wolf:headSnoutLoft'].q, 1e-4);
  const extremeCode = await AFShareCode.encodeShareCode({
    ...sculptedRecord,
    identity: { ...sculptedRecord.identity, head_sculpt: packedExtreme },
  });
  assert.ok(extremeCode.length < 4096);
  const decodedExtreme = await AFShareCode.decodeShareCode(extremeCode);
  const unpackedExtreme = AFShareCode.unpackHeadSculpt(decodedExtreme.identity.head_sculpt, 'head_wolf')['head_wolf:headSnoutLoft'];
  assert.equal(unpackedExtreme[0], 3.2767);
  assert.equal(unpackedExtreme[1], -3.2768);
  assert.equal(unpackedExtreme[2], 3.2767);
  assert.equal(unpackedExtreme[3], -3.2768);
  assert.ok(Math.abs(unpackedExtreme[4] - 0.01234) <= 5e-5);
  assert.ok(Math.abs(unpackedExtreme[5] - (-0.00567)) <= 5e-5);
}

// 18. Sparse pose round-trip through AFRecord, AFVocabulary, and AFShareCode.
const poseState = {
  activeSpecies: 'fennec',
  baseBody: 'max',
  equipped: { head: 'head_fennec' },
  colors: { primary: '#e09f5a' },
  morphs: { height: 1.0 },
  bodyslide: { samson: 0 },
  sos: { length: 1.0 },
  drivers: { jawOpen: 12 },
  animMode: 'crouch',
  manualBoneOffsets: {
    Shoulder_L: { rx: 18, ry: -12, rz: -20 },
    Shoulder_R: { rx: 18, ry: 12, rz: 20 },
    Index1_L: { rx: 45, ry: 0, rz: 0 },
    Chest: { rx: 0, ry: 0, rz: 0 },
  },
};
const poseHelper = AFRecord.createRecordHelper({ state: poseState, source: 'web', exposeGlobal: false });
const poseRec = poseHelper.buildRecord();
assert.deepEqual(poseRec.pose, {
  stance: 'crouch',
  joints: {
    Shoulder_L: [18, -12, -20],
    Shoulder_R: [18, 12, 20],
    Index1_L: [45, 0, 0],
  },
});
const poseCode = await AFShareCode.encodeShareCode(poseRec);
assert.ok(poseCode.startsWith('AF1-') && poseCode.length <= 4096);
const decodedPoseRec = await AFShareCode.decodeShareCode(poseCode);
assert.deepEqual(decodedPoseRec.pose, poseRec.pose);
const restoredState = {
  activeSpecies: 'wolf',
  baseBody: 'bara',
  equipped: { head: 'head_wolf' },
  colors: { primary: '#ffffff' },
  morphs: { height: 1.2 },
  bodyslide: { samson: 50 },
  sos: { length: 1.0 },
  drivers: { jawOpen: 0 },
  animMode: 'idle',
  manualBoneOffsets: { Shoulder_L: { rx: 0, ry: 0, rz: 0 }, Chest: { rx: 10, ry: 0, rz: 0 } },
};
const restoreHelper = AFRecord.createRecordHelper({ state: restoredState, source: 'web', exposeGlobal: false });
restoreHelper.applyRecord(decodedPoseRec);
assert.equal(restoredState.animMode, 'crouch');
assert.deepEqual(restoredState.manualBoneOffsets.Shoulder_L, { rx: 18, ry: -12, rz: -20 });
assert.deepEqual(restoredState.manualBoneOffsets.Index1_L, { rx: 45, ry: 0, rz: 0 });
assert.deepEqual(restoredState.manualBoneOffsets.Chest, { rx: 0, ry: 0, rz: 0 });
// 19. Vocabulary slider_bounds & safe-band checks + negative/200% AFRecord round-trip.
assert.equal(typeof AFVocabulary.getSliderBounds, 'function');
assert.equal(typeof AFVocabulary.isOutsideSafeBounds, 'function');
assert.deepEqual(AFVocabulary.getSliderBounds('bodyslide.samuel'), {
  min: -100, max: 200, safe_min: 0, safe_max: 200,
  canonical_min: 0, canonical_max: 2, canonical_safe_min: 0, canonical_safe_max: 2,
});
assert.equal(AFVocabulary.isOutsideSafeBounds('bodyslide.samuel', -10), true);
assert.equal(AFVocabulary.isOutsideSafeBounds('bodyslide.samuel', 0), false);
assert.equal(AFVocabulary.isOutsideSafeBounds('bodyslide.samuel', 200), false);
assert.equal(AFVocabulary.isOutsideSafeBounds('bodyslide.meaner', -31), true);
assert.equal(AFVocabulary.isOutsideSafeBounds('bodyslide.meaner', -30), false);
assert.equal(AFVocabulary.isOutsideSafeBounds('bodyslide.samael', -100), false);

const senJson = JSON.parse(readFileSync(path.join(ROOT, 'library', 'presets', 'sen.afchar.json'), 'utf8'));
const negState = makeMockState();
const negHelper = AFRecord.createRecordHelper({ state: negState, source: 'web', speciesPresets: SPECIES_PRESETS });
negHelper.applyRecord(senJson);
assert.equal(negState.bodyslide.samael, -100);
assert.ok(Math.abs(negState.bodyslide.meaner - (-20 / 1.5)) < 1e-9);
negState.bodyslide.samuel = 200;
const negExport = negHelper.buildRecord();
assert.equal(negExport.sliders['body.himbo.lean'], -1);
assert.ok(Math.abs(negExport.sliders['head.brow.projection'] - (-20)) < 1e-9);
assert.equal(negExport.sliders['body.belly.protrusion'], 2);

// 19. Both web studios expose text-selectable inputs, unclamped BodySlide ranges,
//     paired number inputs, scoped resets, and fold-risk badges.
for (const [label, htmlText] of [['v2', v2Html], ['miniapp', miniHtml]]) {
  assert.match(htmlText, /user-select:\s*text/, `${label} must allow text selection on inputs`);
  assert.match(htmlText, /id="rng-bsd-samuel"[^>]*min="-100"[^>]*max="200"/, `${label} samuel must span -100..200`);
  assert.match(htmlText, /id="rng-bsd-samael"[^>]*min="-100"[^>]*max="100"/, `${label} samael must span -100..100`);
  assert.match(htmlText, /id="rng-bsd-meaner"[^>]*min="-33\.34"[^>]*max="100"[^>]*step="0\.01"/, `${label} meaner must span -33.34..100 step 0.01`);
  assert.match(htmlText, /id="num-bsd-samuel"[^>]*type="number"/, `${label} must pair samuel with number input`);
  assert.match(htmlText, /id="num-morph-height"[^>]*type="number"/, `${label} must pair morph height with number input`);
  assert.match(htmlText, /id="num-sos-length"[^>]*type="number"/, `${label} must pair sos length with number input`);
  assert.match(htmlText, /id="warn-bsd-samuel"/, `${label} must render samuel fold-risk badge`);
  assert.match(htmlText, /id="warn-bsd-meaner"/, `${label} must render meaner fold-risk badge`);
  assert.match(htmlText, /id="btn-reset-bodyslide"/, `${label} must include scoped BodySlide reset button`);
  assert.match(htmlText, /id="btn-reset-sos"/, `${label} must include scoped SoS reset button`);
  assert.match(htmlText, /id="reset-bsd-samuel"/, `${label} must include per-slider reset buttons`);
}

// 20. Mini App harness: scoped resets do not clobber sibling cards, number inputs clamp on blur
//     while ignoring transient empty/NaN text, and fold-risk badges toggle outside safe bounds.
__AF.applySpeciesPreset('wolf');
__AF.state.morphs.height = 1.22;
__AF.state.bodyslide.samuel = 175;
__AF.state.sos.length = 1.6;
app.document.getElementById('btn-reset-morphs').click();
assert.equal(__AF.state.morphs.height, 1.05, '#btn-reset-morphs must reset to active species preset');
assert.equal(__AF.state.bodyslide.samuel, 175, '#btn-reset-morphs must not clobber bodyslide');
assert.equal(__AF.state.sos.length, 1.6, '#btn-reset-morphs must not clobber sos');

app.document.getElementById('btn-reset-bodyslide').click();
assert.equal(__AF.state.bodyslide.samuel, 0);
assert.equal(__AF.state.sos.length, 1.6, '#btn-reset-bodyslide must not clobber sos');

app.document.getElementById('btn-reset-sos').click();
assert.equal(__AF.state.sos.length, 1.0);

const numSamuel = app.document.getElementById('num-bsd-samuel');
const warnSamuel = app.document.getElementById('warn-bsd-samuel');
numSamuel.value = '';
numSamuel.dispatch('input');
assert.equal(__AF.state.bodyslide.samuel, 0, 'empty transient text must be ignored');
numSamuel.value = '-25';
numSamuel.dispatch('input');
assert.equal(__AF.state.bodyslide.samuel, -25);
assert.equal(warnSamuel.classList.contains('hidden'), false, 'negative samuel must show fold-risk badge');
numSamuel.value = '250';
numSamuel.dispatch('blur');
assert.equal(__AF.state.bodyslide.samuel, 200, 'out-of-range value must clamp on blur');
assert.equal(warnSamuel.classList.contains('hidden'), true, 'samuel=200 sits inside safe band [0, 200]');

console.log('test_sharecode_js: all checks passed');
