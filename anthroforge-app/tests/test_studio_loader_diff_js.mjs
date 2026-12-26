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
import AFStudioPBR from '../library/materials/studio_pbr.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../..');
const STUDIO_LOADER_SRC = fs.readFileSync(
  path.join(REPO_ROOT, 'anthroforge-app/telegram-miniapp/studio-loader.js'),
  'utf8',
);

function createMockBabylon(importController) {
  class Vector3 {
    constructor(x = 0, y = 0, z = 0) { this.x = x; this.y = y; this.z = z; }
    set(x, y, z) { this.x = x; this.y = y; this.z = z; return this; }
    setAll(v) { this.x = v; this.y = v; this.z = v; return this; }
    clone() { return new Vector3(this.x, this.y, this.z); }
    scale(s) { return new Vector3(this.x * s, this.y * s, this.z * s); }
    normalize() { return this; }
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
      this.rotationQuaternion = null;
      this._world = new Matrix();
      this.disposed = false;
    }
    computeWorldMatrix() {
      const local = Matrix.Compose(this.scaling, null, this.position);
      this._world = this.parent ? local.multiply(this.parent.computeWorldMatrix()) : local;
      return this._world;
    }
    getWorldMatrix() { return this._world; }
    getAbsolutePosition() { const w = this.computeWorldMatrix(); return new Vector3(w.tx, w.ty, w.tz); }
    dispose() { this.disposed = true; }
  }
  class MockMesh extends TransformNode {
    constructor(name, positions, indices) {
      super(name);
      const pos = positions || new Float32Array([
        0.0, 0.5, 0.0,   0.01, 0.5, 0.0,   0.0, 0.51, 0.0,   // torso tri (never masked)
        0.10, 0.40, 0.0, 0.12, 0.40, 0.0,  0.11, 0.42, 0.0,  // leg L tri (masked when hideLegL)
       -0.10, 0.40, 0.0,-0.12, 0.40, 0.0, -0.11, 0.42, 0.0,  // leg R tri (masked when hideLegR)
        0.50, 1.00, 0.0, 0.52, 1.00, 0.0,  0.51, 1.02, 0.0,  // hand L tri (masked when hideHandL)
       -0.50, 1.00, 0.0,-0.52, 1.00, 0.0, -0.51, 1.02, 0.0,  // hand R tri (masked when hideHandR)
      ]);
      const idx = indices || [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14];
      this._buffers = {
        position: Float32Array.from(pos),
        normal: new Float32Array(pos.length),
        mi: new Float32Array((pos.length / 3) * 4),
        mw: new Float32Array((pos.length / 3) * 4),
      };
      this._indices = Uint32Array.from(idx);
      this.metadata = null;
      this.disposed = false;
    }
    isDisposed() { return this.disposed; }
    isVerticesDataPresent(kind) { return !!this._buffers[kind]; }
    getVerticesData(kind) { return this._buffers[kind] ? Float32Array.from(this._buffers[kind]) : null; }
    setVerticesData(kind, data) { this._buffers[kind] = Float32Array.from(data); }
    updateVerticesData(kind, data) { this._buffers[kind] = Float32Array.from(data); }
    getIndices() { return this._indices; }
    setIndices(indices) { this._indices = Uint32Array.from(indices); }
    getTotalVertices() { return this._buffers.position.length / 3; }
    bakeTransformIntoVertices() {}
    dispose() {
      if (!this.disposed) {
        this.disposed = true;
        importController.disposedMeshes.push(this);
      }
    }
  }
  MockMesh.CAP_ALL = 3;
  MockMesh.DOUBLESIDE = 2;

  const makeDummyPrim = (name) => new MockMesh(name);

  const blobUrlToPath = new Map();
  let nextBlobId = 1;

  const BABYLON = {
    Vector3, Color3, Color4, Matrix, TransformNode,
    Quaternion: { Identity: () => ({}) },
    Material: { CounterClockWiseSideOrientation: 1 },
    VertexBuffer: {
      PositionKind: 'position',
      NormalKind: 'normal',
      ColorKind: 'color',
      UVKind: 'uv',
      MatricesIndicesKind: 'mi',
      MatricesWeightsKind: 'mw',
    },
    Mesh: MockMesh,
    SceneLoader: {
      IsPluginForExtensionAvailable: () => true,
      ImportMeshAsync: async (_meshNames, _rootUrl, blobUrl) => {
        const relPath = blobUrlToPath.get(blobUrl) || blobUrl;
        importController.imports.push(relPath);
        if (importController.gate) {
          await importController.gate(relPath);
        }
        const meshes = [];
        if (relPath.includes('head')) {
          meshes.push(new MockMesh('TissueHead'));
          meshes.push(new MockMesh('Ear_L_builtin'));
          meshes.push(new MockMesh('Ear_R_builtin'));
        } else {
          meshes.push(new MockMesh('mesh:' + relPath));
        }
        return { meshes, skeletons: [], transformNodes: [] };
      },
    },
    MeshBuilder: {
      CreateCylinder: (n) => makeDummyPrim(n),
      CreateTorus: (n) => makeDummyPrim(n),
      CreateSphere: (n) => makeDummyPrim(n),
      CreateTube: (n) => makeDummyPrim(n),
    },
  };

  const URLMock = {
    createObjectURL: (blob) => {
      const id = 'blob:mock:' + (nextBlobId++);
      blobUrlToPath.set(id, blob._relPath || 'unknown');
      return id;
    },
    revokeObjectURL: (id) => {
      blobUrlToPath.delete(id);
    },
  };

  class MockBlob {
    constructor(parts) {
      this._relPath = parts && parts[0] && parts[0]._relPath ? parts[0]._relPath : 'unknown';
    }
  }

  return { BABYLON, URLMock, MockBlob, MockMesh };
}

function createStudioLoaderHarness() {
  const importController = {
    imports: [],
    disposedMeshes: [],
    gate: null,
    reset() {
      this.imports.length = 0;
      this.disposedMeshes.length = 0;
    },
  };
  const { BABYLON, URLMock, MockBlob } = createMockBabylon(importController);

  const fetchMock = async (url) => ({
    ok: true,
    status: 200,
    arrayBuffer: async () => {
      const ab = new ArrayBuffer(16);
      ab._relPath = url.replace(/^\.\//, '');
      return ab;
    },
  });

  const bundle = {
    rig: { local_translations: {} },
    sliders: {},
    couplings: {},
    bases: {
      bodies: {
        makehuman_hm08: { id: 'makehuman_hm08', glb: 'packs/bases/makehuman_hm08_body.glb', morph_target_count: 0, morph_targets: {}, instanced_sliders: [] },
        makehuman_hm08_masculine: { id: 'makehuman_hm08_masculine', glb: 'packs/bases/makehuman_hm08_masculine_body.glb', morph_target_count: 0, morph_targets: {}, instanced_sliders: [] },
      },
      body_aliases: { max: 'makehuman_hm08', bara: 'makehuman_hm08_masculine' },
      heads: {
        neutral_base_head_v5: { id: 'neutral_base_head_v5', glb: 'packs/bases/neutral_base_head_v5.glb', instanced_sliders: [] },
      },
    },
    parts: [],
  };

  const context = {
    BABYLON,
    URL: URLMock,
    Blob: MockBlob,
    fetch: fetchMock,
    AFLibraryBundle: bundle,
    console, Math, Date, Number, String, Boolean, Object, Array, Set, Map,
    Float32Array, Uint32Array, ArrayBuffer, Promise,
    document: {
      getElementById: () => null,
      querySelectorAll: () => [],
      createElement: () => ({ setAttribute() {}, appendChild() {}, querySelector: () => null, classList: { add() {}, remove() {}, toggle() {} }, style: {} }),
    },
  };
  context.window = context;
  context.globalThis = context;
  vm.createContext(context);
  vm.runInContext(STUDIO_LOADER_SRC, context);

  let avatarMeshes = [];
  let beginHeadCalls = 0;
  let finalizeHeadCalls = 0;
  let updateMatCalls = 0;

  const boneNames = ['Root', 'Pelvis', 'Head', 'Jaw', 'Chest', 'Ear_L', 'Ear_R', 'Tail_1', 'Tail_2', 'Tail_3', 'Wing_L1', 'Wing_L2', 'Wing_R1', 'Wing_R2', 'GenBase', 'GenScrot', 'Gen01', 'Gen02', 'Gen03', 'Gen04'];
  const rigNodes = {};
  const BONE_HIERARCHY = boneNames.map((name) => {
    rigNodes[name] = new BABYLON.TransformNode(name);
    return { name, pos: [0, 0, 0] };
  });

  const materials = {
    organicSkin: { name: 'organicSkin', albedoColor: new BABYLON.Color3(1, 1, 1) },
    secondary: { name: 'secondary', albedoColor: new BABYLON.Color3(1, 1, 1) },
    accent: { name: 'accent', albedoColor: new BABYLON.Color3(1, 1, 1) },
    glow: { name: 'glow', albedoColor: new BABYLON.Color3(0, 1, 1) },
    claws: { name: 'claws', albedoColor: new BABYLON.Color3(1, 1, 0) },
    visorGlass: { name: 'visorGlass', albedoColor: new BABYLON.Color3(0, 0, 0) },
    wingMembrane: { name: 'wingMembrane', albedoColor: new BABYLON.Color3(1, 1, 1) },
  };

  const state = {
    activeSpecies: 'fennec',
    baseBody: 'max',
    adultContentEnabled: false,
    bellyContactVariant: false,
    showWeightHeatmap: false,
    sculptUndo: ['stroke-1'],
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
      pelvis: 'pelvis_smooth',
    },
    accessories: { cheekTufts: false, chestRuff: true, earTufts: true },
    morphs: { height: 1, torso: 1, shoulders: 1, muzzle: 1, ears: 1, limbs: 1, tail: 1, wings: 1 },
    bodyslide: { samson: 0, samuel: 0, samael: 0, glutes: 25, traps: 15, meaner: 20 },
    headShape: {},
    sos: { length: 1.0, girth: 1.0, knot: 25, lift: 0, curve: 12, scrot: 1.0 },
    colors: { primary: '#e09f5a', secondary: '#fff3e0', accent: '#3b2314', glow: '#06b6d4', claws: '#d4af37', finish: 'fur' },
    coreSliders: {},
  };

  const hostCtx = {
    state,
    scene: {},
    camera: { target: new BABYLON.Vector3(), radius: 2.95 },
    materials,
    rigNodes,
    avatarSkeleton: null,
    BONE_HIERARCHY,
    BASE_BODY_PROFILES: {},
    PART_CATALOG: [],
    onBeginHeadRebuild: () => { beginHeadCalls++; },
    onFinalizeHeadGeometry: () => { finalizeHeadCalls++; },
    getAvatarMeshes: () => avatarMeshes,
    setAvatarMeshes: (next) => { avatarMeshes = next; },
    attachPartMesh: (mesh, boneName, mat) => {
      mesh.material = mat;
      mesh.metadata = mesh.metadata || {};
      mesh.metadata.boneName = boneName;
      avatarMeshes.push(mesh);
    },
    refreshSkeletonBindPose: () => {},
    updateMaterialsFromState: () => { updateMatCalls++; },
    refreshSkinWeightHeatmapView: () => {},
    updateBoneOverlayVisibility: () => {},
    updatePolyCounter: () => {},
    renderSocketDropzones: () => {},
    showToast: () => {},
  };

  return {
    loader: context.AFStudioLoader,
    hostCtx,
    state,
    rigNodes,
    importController,
    getAvatarMeshes: () => avatarMeshes,
    getCounts: () => ({ beginHeadCalls, finalizeHeadCalls, updateMatCalls }),
    resetCounts: () => { beginHeadCalls = 0; finalizeHeadCalls = 0; updateMatCalls = 0; },
  };
}

// ============================================================================
// Tests 1-7: Direct AFStudioLoader diff engine tests
// ============================================================================
async function runLoaderUnitTests() {
  const h = createStudioLoaderHarness();
  await h.loader.init(h.hostCtx);

  // 1. Initial mount imports all 11 active GLB packs
  assert.equal(h.importController.imports.length, 11, `expected 11 initial imports, got ${h.importController.imports.length}`);
  assert.equal(h.importController.disposedMeshes.length, 2, 'only filtered built-in ears should be disposed on initial mount');
  assert.equal(h.getCounts().beginHeadCalls, 1);
  assert.equal(h.getCounts().finalizeHeadCalls, 1);

  const bodyMeshInitial = h.getAvatarMeshes().find((m) => m.metadata?.packCategory === 'body');
  const headMeshInitial = h.getAvatarMeshes().find((m) => m.metadata?.packCategory === 'head');
  const tailMeshInitial = h.getAvatarMeshes().find((m) => m.metadata?.packCategory === 'tail');
  assert.ok(bodyMeshInitial && headMeshInitial && tailMeshInitial);
  const maskedIndicesCount = bodyMeshInitial.getIndices().length;
  assert.equal(maskedIndicesCount, 3, 'legL, legR, handL, handR triangles should be masked on initial body');

  // 2. Toggle fur_ear_tufts OFF -> 0 ImportMeshAsync calls, disposes ONLY earTufts, preserves sculptUndo
  h.state.sculptUndo = ['stroke-keep-me'];
  h.importController.reset();
  h.resetCounts();
  h.loader.handleEquipPart('fur_ear_tufts', 'earTufts', () => {});
  await Promise.resolve();
  assert.equal(h.state.accessories.earTufts, false);
  assert.deepEqual(h.importController.imports, [], 'toggling fur_ear_tufts off must do 0 ImportMeshAsync calls');
  assert.equal(h.importController.disposedMeshes.length, 1, 'must dispose only earTufts mesh');
  assert.equal(h.importController.disposedMeshes[0].metadata.packPath, 'packs/parts/fur_ear_tufts.glb');
  assert.deepEqual(h.state.sculptUndo, ['stroke-keep-me'], 'sculptUndo must be preserved when head is unchanged');
  assert.equal(h.getCounts().beginHeadCalls, 0);
  assert.equal(h.getCounts().finalizeHeadCalls, 0);
  assert.equal(bodyMeshInitial.isDisposed(), false);
  assert.equal(headMeshInitial.isDisposed(), false);

  // Toggle fur_ear_tufts ON -> 1 ImportMeshAsync call for fur_ear_tufts.glb, 0 disposals
  h.importController.reset();
  h.resetCounts();
  h.loader.handleEquipPart('fur_ear_tufts', 'earTufts', () => {});
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(h.state.accessories.earTufts, true);
  assert.deepEqual(h.importController.imports, ['packs/parts/fur_ear_tufts.glb']);
  assert.equal(h.importController.disposedMeshes.length, 0);
  assert.equal(h.getCounts().beginHeadCalls, 0);
  assert.equal(bodyMeshInitial.isDisposed(), false);

  // 3. Unequip leg_digitigrade & arm_paw -> updates applyBodySlotTriangleMask on live body mesh, 0 body re-parses
  h.importController.reset();
  h.state.equipped.legL = 'leg_plantigrade';
  h.state.equipped.legR = 'leg_plantigrade';
  h.state.equipped.armL = 'arm_muscular';
  h.state.equipped.armR = 'arm_muscular';
  await h.loader.syncAvatarSlots(['legL', 'legR', 'armL', 'armR']);
  assert.deepEqual(h.importController.imports, [], 'unequipping legs/hands must do 0 ImportMeshAsync calls');
  assert.equal(bodyMeshInitial.isDisposed(), false, 'live body mesh must NOT be disposed');
  assert.equal(bodyMeshInitial.getIndices().length, 15, 'all 15 indices restored on live body mesh');
  assert.equal(h.importController.disposedMeshes.length, 4, 'only legL, legR, handL, handR meshes disposed');

  // Re-equip leg_digitigrade -> imports only legs_digitigrade_l/r and re-masks live body mesh
  h.importController.reset();
  h.state.equipped.legL = 'leg_digitigrade';
  h.state.equipped.legR = 'leg_digitigrade';
  await h.loader.syncAvatarSlots(['legL', 'legR']);
  assert.deepEqual(h.importController.imports, [
    'packs/parts/legs_digitigrade_l.glb',
    'packs/parts/legs_digitigrade_r.glb',
  ]);
  assert.equal(bodyMeshInitial.isDisposed(), false);
  assert.equal(bodyMeshInitial.getIndices().length, 9, 'legL & legR triangles masked on live body mesh');

  // 4. Species preset switch (fennec -> wolf): reuses body/head/ears/tail/legs, only swaps tufts & updates coat colors
  h.importController.reset();
  h.resetCounts();
  h.state.activeSpecies = 'wolf';
  h.state.colors.primary = '#334455';
  h.loader.applySpeciesAccessories('wolf');
  await h.loader.buildAvatar();
  assert.deepEqual(h.importController.imports, ['packs/parts/fur_cheek_tufts.glb']);
  assert.equal(h.importController.disposedMeshes.length, 1);
  assert.equal(h.importController.disposedMeshes[0].metadata.packPath, 'packs/parts/fur_ear_tufts.glb');
  assert.equal(bodyMeshInitial.isDisposed(), false);
  assert.equal(headMeshInitial.isDisposed(), false);
  assert.equal(tailMeshInitial.isDisposed(), false);
  assert.equal(h.getCounts().beginHeadCalls, 0);
  const bodyColorsAfterWolf = bodyMeshInitial.getVerticesData('color');
  assert.ok(Math.abs(bodyColorsAfterWolf[0] - (0x33 / 255)) < 0.05, 'reused body mesh coat colors must update on species switch');

  // 5. Switching ears to ears_dragon flips hideBuiltInEars -> invalidates head + ears, keeps body & tail
  h.importController.reset();
  h.resetCounts();
  h.state.equipped.ears = 'ears_dragon';
  await h.loader.syncAvatarSlots(['ears']);
  assert.deepEqual(h.importController.imports, [
    'packs/bases/neutral_base_head_v5.glb',
    'packs/parts/horns_curved_pair.glb',
  ]);
  assert.equal(h.getCounts().beginHeadCalls, 1, 'head rebuild hook must fire when hideBuiltInEars changes');
  assert.equal(h.getCounts().finalizeHeadCalls, 1);
  assert.equal(bodyMeshInitial.isDisposed(), false);
  assert.equal(tailMeshInitial.isDisposed(), false);

  // 6. 5-frame pelvic slider drags in SFW mode -> 0 ImportMeshAsync, 0 disposals
  h.importController.reset();
  for (let frame = 0; frame < 5; frame++) {
    h.state.sos.length = 1.0 + frame * 0.1;
    h.state.sos.girth = 1.0 + frame * 0.05;
    h.state.sos.knot = 25 + frame * 5;
    h.state.sos.scrot = 1.0 + frame * 0.05;
    await h.loader.syncAvatarSlots(['pelvis'], { updateRigPose: true });
  }
  assert.deepEqual(h.importController.imports, [], 'SFW pelvic drag must trigger 0 ImportMeshAsync calls');
  assert.equal(h.importController.disposedMeshes.length, 0, 'SFW pelvic drag must dispose 0 meshes');

  // 5-frame pelvic slider drags in adult-enabled mode -> 0 ImportMeshAsync, updates Gen* rig nodes & scaff:pelvis only
  h.importController.reset();
  h.state.adultContentEnabled = true;
  h.state.equipped.pelvis = 'pelvis_canine';
  await h.loader.syncAvatarSlots(['pelvis'], { updateRigPose: true });
  assert.deepEqual(h.importController.imports, []);
  assert.equal(h.importController.disposedMeshes.length, 0);
  assert.ok(h.getAvatarMeshes().some((m) => m.metadata?.scaffoldingSlot === 'pelvis:pelvis_canine'));

  h.importController.reset();
  for (let frame = 1; frame <= 5; frame++) {
    h.state.sos.length = 1.0 + frame * 0.12;
    h.state.sos.scrot = 1.0 + frame * 0.08;
    await h.loader.syncAvatarSlots(['pelvis'], { updateRigPose: true });
  }
  assert.deepEqual(h.importController.imports, [], 'adult pelvic drag must trigger 0 ImportMeshAsync calls');
  assert.ok(
    h.importController.disposedMeshes.every((m) => m.metadata?.scaffoldingSlot === 'pelvis:pelvis_canine'),
    'adult pelvic drag must dispose ONLY procedural pelvis scaffolding meshes',
  );
  assert.ok(Math.abs(h.rigNodes.Gen01.position.z - 0.03 * h.state.sos.length) < 1e-6, 'Gen01 rig node must reflect sos.length');
  assert.ok(Math.abs(h.rigNodes.GenScrot.position.y - (-0.04 * h.state.sos.scrot)) < 1e-6, 'GenScrot rig node must reflect sos.scrot');

  // 7. Concurrent async slot imports: per-slot generation tokens dispose stale in-flight imports without clobbering unrelated slots
  h.importController.reset();
  h.state.equipped.ears = 'ears_wolf';
  await h.loader.syncAvatarSlots(['ears']);
  h.importController.reset();

  const deferred = new Map();
  let callIndex = 0;
  h.importController.gate = (relPath) => {
    const key = `${relPath}#${++callIndex}`;
    let resolve;
    const p = new Promise((r) => { resolve = r; });
    deferred.set(key, resolve);
    return p;
  };

  // Start earTufts ON (token 1) and tail OFF->ON? Let's toggle earTufts ON, then cheekTufts OFF, then earTufts OFF while earTufts#1 is in flight!
  h.state.accessories.earTufts = true;
  const pEar1 = h.loader.syncAvatarSlots(['earTufts']);
  await new Promise((r) => setTimeout(r, 0));

  // Unrelated slot toggle (handL ON) starts while earTufts is in flight
  h.state.equipped.armL = 'arm_paw';
  const pHandL = h.loader.syncAvatarSlots(['armL']);
  await new Promise((r) => setTimeout(r, 0));

  // Rapidly toggle earTufts OFF while pEar1 is still pending
  h.state.accessories.earTufts = false;
  const pEarOff = h.loader.syncAvatarSlots(['earTufts']);
  await pEarOff;

  // Now resolve both in-flight imports
  for (const resolve of deferred.values()) resolve();
  await Promise.all([pEar1, pHandL]);
  h.importController.gate = null;

  const activePaths = h.getAvatarMeshes().map((m) => m.metadata?.packPath).filter(Boolean);
  assert.ok(!activePaths.includes('packs/parts/fur_ear_tufts.glb'), 'stale in-flight earTufts import must NOT be mounted');
  assert.ok(activePaths.includes('packs/parts/paw_hand_L.glb'), 'unrelated concurrent handL import must NOT be clobbered');
  assert.ok(
    h.importController.disposedMeshes.some((m) => m.name === 'mesh:packs/parts/fur_ear_tufts.glb'),
    'stale in-flight earTufts mesh must be disposed on resolution',
  );
}

// ============================================================================
// Test 8: #sel-finish in BOTH HTML studios with AFStudioLoader active
// ============================================================================
async function runStudioHtmlFinishTest(htmlRelPath) {
  const html = fs.readFileSync(path.join(REPO_ROOT, htmlRelPath), 'utf8');
  const scriptMatches = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
  assert.ok(scriptMatches.length >= 1);

  const importController = { imports: [], disposedMeshes: [], gate: null, reset() { this.imports.length = 0; this.disposedMeshes.length = 0; } };
  const { BABYLON: baseBabylon, URLMock, MockBlob } = createMockBabylon(importController);

  const BABYLON = {
    ...baseBabylon,
    PointerEventTypes: { POINTERDOWN: 1, POINTERMOVE: 2, POINTERUP: 4 },
    VertexData: class { applyToMesh() {} },
    Engine: Object.assign(
      class { runRenderLoop() {} resize() {} setHardwareScalingLevel() {} },
      { TEXTUREFORMAT_RGBA: 5, TEXTURETYPE_UNSIGNED_INT: 0 },
    ),
    Scene: class {
      constructor() { this.onPointerObservable = { add() {} }; }
      registerBeforeRender() {}
      render() {}
    },
    ArcRotateCamera: class { constructor() { this.target = new baseBabylon.Vector3(); } attachControl() {} detachControl() {} },
    HemisphericLight: class {}, DirectionalLight: class {}, PointLight: class {}, GlowLayer: class {},
    Texture: Object.assign(class {}, { TRILINEAR_SAMPLINGMODE: 3, WRAP_ADDRESSMODE: 1 }),
    RawTexture: class {}, RawCubeTexture: class {},
    StandardMaterial: class { constructor() { this.diffuseColor = new baseBabylon.Color3(1, 1, 1); } },
    PBRMaterial: Object.assign(
      class {
        constructor(name) {
          this.name = name || '';
          this.albedoColor = new baseBabylon.Color3(1, 1, 1);
          this.emissiveColor = new baseBabylon.Color3(0, 0, 0);
          this.metallic = 0;
          this.roughness = 0.5;
          this.sheen = { isEnabled: false, albedoScaling: false, intensity: 0, roughness: 0, color: new baseBabylon.Color3(1, 1, 1) };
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
      ...baseBabylon.MeshBuilder,
      CreatePolyhedron: (n) => new baseBabylon.Mesh(n),
      CreateRibbon: (n) => new baseBabylon.Mesh(n),
    },
  };

  const elements = new Map();
  const domListeners = [];
  const makeEl = (id = '') => {
    const listeners = {};
    return {
      id, value: '', textContent: '', innerHTML: '', checked: false, style: {}, dataset: {}, options: [],
      classList: { add() {}, remove() {}, toggle() {} },
      addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
      dispatch(ev, extra = {}) {
        for (const fn of (listeners[ev] || [])) fn({ target: this, currentTarget: this, preventDefault() {}, ...extra });
      },
      appendChild() {}, insertBefore() {}, setAttribute() {}, getAttribute() { return ''; },
      querySelector: () => null, querySelectorAll: () => [], closest: () => null,
      select() {}, remove() {}, click() { this.dispatch('click'); },
    };
  };
  const getEl = (id) => {
    if (!elements.has(id)) elements.set(id, makeEl(id));
    return elements.get(id);
  };

  let syncAvatarSlotsCalls = 0;
  let buildAvatarCalls = 0;

  const context = {
    BABYLON, AFShareCode, AFVocabulary, AFPresets, AFRecord, AFSculpt, AFPBRStudio, AFStudioPBR, AFAvatarPipeline,
    URL: URLMock, Blob: MockBlob,
    fetch: async (url) => ({
      ok: true, status: 200,
      arrayBuffer: async () => { const ab = new ArrayBuffer(16); ab._relPath = url.replace(/^\.\//, ''); return ab; },
    }),
    AFLibraryBundle: {
      rig: { local_translations: {} },
      sliders: {}, couplings: {}, parts: [],
      bases: {
        bodies: { makehuman_hm08: { id: 'makehuman_hm08', glb: 'packs/bases/makehuman_hm08_body.glb', morph_target_count: 0, morph_targets: {}, instanced_sliders: [] } },
        body_aliases: { max: 'makehuman_hm08' },
        heads: { neutral_base_head_v5: { id: 'neutral_base_head_v5', glb: 'packs/bases/neutral_base_head_v5.glb', instanced_sliders: [] } },
      },
    },
    console, Math, Date, Number, String, Boolean, Object, Array, Set, Map, Promise,
    Float32Array, Uint8Array, Uint16Array, Uint32Array, Int8Array, Int32Array, DataView, ArrayBuffer,
    TextEncoder, TextDecoder, Response, CompressionStream, DecompressionStream,
    performance: { now: () => 0 },
    setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
    requestAnimationFrame: (fn) => { fn(16); return 1; },
    cancelAnimationFrame: () => {},
    navigator: {}, devicePixelRatio: 1,
    document: {
      getElementById: getEl,
      querySelectorAll: () => [],
      createElement: () => makeEl(),
      addEventListener: (ev, fn) => { if (ev === 'DOMContentLoaded') domListeners.push(fn); },
      documentElement: { style: { setProperty() {} } },
      head: { appendChild() {} },
      body: { classList: { add() {}, remove() {} }, appendChild() {} },
    },
    addEventListener: (ev, fn) => { if (ev === 'DOMContentLoaded') domListeners.push(fn); },
  };
  context.window = context;
  context.globalThis = context;
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(REPO_ROOT, 'anthroforge-app/telegram-miniapp/record.js'), 'utf8'), context);
  vm.runInContext(fs.readFileSync(path.join(REPO_ROOT, 'anthroforge-app/telegram-miniapp/studio-engine.js'), 'utf8'), context);
  vm.runInContext(STUDIO_LOADER_SRC, context);

  // Spy on AFStudioLoader.syncAvatarSlots and buildAvatar
  const origSync = context.AFStudioLoader.syncAvatarSlots;
  const origBuild = context.AFStudioLoader.buildAvatar;
  context.AFStudioLoader.syncAvatarSlots = (...args) => { syncAvatarSlotsCalls++; return origSync(...args); };
  context.AFStudioLoader.buildAvatar = (...args) => { buildAvatarCalls++; return origBuild(...args); };

  for (let i = 0; i < scriptMatches.length; i++) {
    vm.runInContext(scriptMatches[i][1], context);
  }
  domListeners.forEach((fn) => fn());
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(context.__afStudio, `expected window.__afStudio in ${htmlRelPath}`);
  context.__TEST_STUDIO = context.__afStudio;

  // Verify #sel-finish updates materials.organicSkin in place with 0 ImportMeshAsync & 0 disposals
  importController.reset();
  const selFinish = getEl('sel-finish');
  selFinish.value = 'cyber';
  selFinish.dispatch('change');
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(importController.imports, [], `${htmlRelPath}: #sel-finish must do 0 ImportMeshAsync calls`);
  assert.equal(importController.disposedMeshes.length, 0, `${htmlRelPath}: #sel-finish must do 0 mesh disposals`);
  assert.equal(context.__TEST_STUDIO.materials.organicSkin.metallic, 0.85, `${htmlRelPath}: #sel-finish cyber must update organicSkin.metallic`);

  selFinish.value = 'scales';
  selFinish.dispatch('change');
  assert.equal(context.__TEST_STUDIO.materials.organicSkin.clearCoat.isEnabled, true, `${htmlRelPath}: #sel-finish scales must enable clearCoat`);
  assert.deepEqual(importController.imports, []);
  assert.equal(importController.disposedMeshes.length, 0);

  // Verify rebuildAvatarSlots forwards to AFStudioLoader.syncAvatarSlots instead of buildAvatar
  syncAvatarSlotsCalls = 0;
  buildAvatarCalls = 0;
  context.__TEST_STUDIO.rebuildAvatarSlots(['pelvis'], { updateRigPose: true });
  assert.equal(syncAvatarSlotsCalls, 1, `${htmlRelPath}: rebuildAvatarSlots must call AFStudioLoader.syncAvatarSlots`);
  assert.equal(buildAvatarCalls, 0, `${htmlRelPath}: rebuildAvatarSlots must NOT call AFStudioLoader.buildAvatar`);
}

await runLoaderUnitTests();
await runStudioHtmlFinishTest('anthroforge-app/telegram-miniapp/index.html');
await runStudioHtmlFinishTest('anthroforge-v2/anthroforge_3d_pro_v2.html');
console.log('test_studio_loader_diff_js: all checks passed');
