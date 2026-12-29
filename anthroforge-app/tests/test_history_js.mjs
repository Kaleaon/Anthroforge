// Automated Node.js tests for AFHistory (50-entry snapshot ring, debounced localStorage
// autosave, quota handling, keyboard shortcut filtering) and per-tier SubD sculpt retention.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const require = createRequire(import.meta.url);
const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REPO_ROOT = path.resolve(APP_ROOT, '..');

const BABYLON = require(path.join(REPO_ROOT, 'anthroforge-v2', 'lib', 'babylon.js'));
const AFHistory = require(path.join(APP_ROOT, 'telegram-miniapp', 'history.js'));
const AFSculpt = require(path.join(APP_ROOT, 'telegram-miniapp', 'sculpt.js'));
const AFRecord = require(path.join(APP_ROOT, 'telegram-miniapp', 'record.js'));
const AFShareCode = require(path.join(APP_ROOT, 'telegram-miniapp', 'sharecode.js'));
const AFVocabulary = require(path.join(APP_ROOT, 'telegram-miniapp', 'vocabulary.js'));

function makeMockStorage({ quotaError = false } = {}) {
  const map = new Map();
  return {
    getItem(k) { return map.has(k) ? map.get(k) : null; },
    setItem(k, v) {
      if (quotaError) {
        const err = new Error('QuotaExceededError');
        err.name = 'QuotaExceededError';
        throw err;
      }
      map.set(k, String(v));
    },
    removeItem(k) { map.delete(k); },
    _map: map,
  };
}

function makeState() {
  return {
    activeSpecies: 'fennec',
    baseBody: 'max',
    highSubD: true,
    characterName: 'Initial Fox',
    equipped: { head: 'head_fennec', torso: 'torso_lithe', ears: 'ears_fennec' },
    colors: { primary: '#e09f5a', secondary: '#fff3e0', accent: '#2b2d42', glow: '#f59e0b', claws: '#d9d9d9', finish: 'fur' },
    morphs: { height: 1.0, torso: 1.0, shoulders: 1.0, muzzle: 1.0, ears: 1.0, limbs: 1.0, tail: 1.0, wings: 1.0 },
    headShape: { width: 1.0, height: 1.0, muzzleWidth: 1.0, muzzleHeight: 1.0, jawWidth: 1.0, cheek: 1.0, brow: 1.0 },
    headSculpt: {},
    headSculptTiers: { high: {}, base: {} },
    bodyslide: { samson: 0, samuel: 0, samael: 0, glutes: 25, traps: 15, meaner: 20 },
    sos: { length: 1.0, girth: 1.0, knot: 25, lift: 0, curve: 12, scrot: 1.0 },
    drivers: { jawOpen: 12, earPerk: 65, wingSpread: 70, tailCurl: 50 },
    coreSliders: {},
    manualBoneOffsets: { Head: { rx: 0, ry: 0, rz: 0 } },
  };
}

// 1. 50-entry snapshot ring: 55 discrete edits retain the latest 50 undo steps and redo all 50.
{
  const state = makeState();
  const storage = makeMockStorage();
  const toasts = [];
  let pendingTimer = null;
  let restoredCount = 0;

  const recHelper = AFRecord.createRecordHelper({
    state,
    shareCode: AFShareCode,
    vocabulary: AFVocabulary,
    sculpt: AFSculpt,
    source: 'web',
    getName: () => state.characterName,
    setName: (n) => { state.characterName = n; },
  });

  const hist = AFHistory.createHistoryManager({
    state,
    storage,
    storageKey: 'test.draft.ring',
    debounceMs: 400,
    toast: (m) => toasts.push(m),
    buildRecord: () => recHelper.buildRecord(),
    applyRecord: (r) => recHelper.applyRecord(r),
    onAfterRestore: () => { restoredCount++; },
    setTimeout: (fn) => { pendingTimer = fn; return 1; },
    clearTimeout: () => { pendingTimer = null; },
  });

  hist.seed('initial');
  assert.equal(hist.canUndo(), false);
  assert.equal(hist.canRedo(), false);

  // Deduplication: committing unchanged state is a no-op.
  assert.equal(hist.commit('noop'), false);
  assert.equal(hist.getCounts().length, 1);

  // Push 55 discrete edits (morphs.height = 1.01 .. 1.55).
  for (let i = 1; i <= 55; i++) {
    state.morphs.height = Number((1.0 + i * 0.01).toFixed(2));
    assert.equal(hist.commit('edit_' + i), true);
  }
  assert.equal(hist.getCounts().length, 51, 'ring must cap at 50 undo steps (51 stored states)');
  assert.equal(hist.getCounts().cursor, 50);

  // Undo 50 times -> reaches edit #5 (height = 1.05).
  for (let u = 0; u < 50; u++) {
    assert.equal(hist.undo(), true);
  }
  assert.equal(hist.canUndo(), false);
  assert.equal(state.morphs.height, 1.05);

  // Redo 50 times -> returns to edit #55 (height = 1.55).
  for (let r = 0; r < 50; r++) {
    assert.equal(hist.redo(), true);
  }
  assert.equal(hist.canRedo(), false);
  assert.equal(state.morphs.height, 1.55);
  assert.equal(restoredCount, 100);

  // Debounced autosave hasn't written yet until timer fires or flushAutosave() is called.
  assert.equal(storage.getItem('test.draft.ring'), null);
  assert.ok(typeof pendingTimer === 'function');
  pendingTimer();
  assert.ok(storage.getItem('test.draft.ring') !== null);

  // Reload into a fresh state and verify zero lost parameters.
  const freshState = makeState();
  freshState.morphs.height = 0.77;
  freshState.activeSpecies = 'dragon';
  const freshRecHelper = AFRecord.createRecordHelper({
    state: freshState,
    shareCode: AFShareCode,
    vocabulary: AFVocabulary,
    sculpt: AFSculpt,
    source: 'web',
    getName: () => freshState.characterName,
    setName: (n) => { freshState.characterName = n; },
  });
  const freshHist = AFHistory.createHistoryManager({
    state: freshState,
    storage,
    storageKey: 'test.draft.ring',
    buildRecord: () => freshRecHelper.buildRecord(),
    applyRecord: (r) => freshRecHelper.applyRecord(r),
  });
  assert.equal(freshHist.restoreDraft(), true);
  assert.equal(freshState.morphs.height, 1.55);
  assert.equal(freshState.activeSpecies, 'fennec');
  assert.equal(freshState.characterName, 'Initial Fox');

  // clearDraft removes localStorage item and runs onResetDefault.
  freshHist.clearDraft({ resetState: false, silent: true });
  assert.equal(storage.getItem('test.draft.ring'), null);
}

// 2. QuotaExceededError is caught cleanly and fires a toast without throwing.
{
  const state = makeState();
  const quotaStorage = makeMockStorage({ quotaError: true });
  const toasts = [];
  const hist = AFHistory.createHistoryManager({
    state,
    storage: quotaStorage,
    storageKey: 'test.draft.quota',
    debounceMs: 0,
    toast: (m) => toasts.push(m),
    buildRecord: () => null,
  });
  hist.seed('initial');
  state.baseBody = 'bara';
  assert.equal(hist.commit('base_body'), true);
  assert.ok(toasts.some((t) => /quota/i.test(t)), 'expected quota toast notification');
}

// 3. Keyboard shortcuts handle Ctrl/Cmd+Z, Ctrl+Y, Ctrl+Shift+Z and ignore text inputs.
{
  const state = makeState();
  const hist = AFHistory.createHistoryManager({
    state,
    storage: makeMockStorage(),
    debounceMs: 0,
    buildRecord: () => null,
  });
  hist.seed('initial');
  state.baseBody = 'maxwell';
  hist.commit('base_body');

  // Focused text input must be ignored so native text editing works.
  let prevented = false;
  const textRes = hist.handleKeyDown({
    key: 'z', ctrlKey: true, shiftKey: false, altKey: false,
    target: { tagName: 'INPUT', type: 'text' },
    preventDefault() { prevented = true; },
  });
  assert.equal(textRes, false);
  assert.equal(prevented, false);
  assert.equal(state.baseBody, 'maxwell');

  // Focused textarea must also be ignored.
  assert.equal(hist.handleKeyDown({
    key: 'z', metaKey: true, shiftKey: false, altKey: false,
    target: { tagName: 'TEXTAREA' },
    preventDefault() {},
  }), false);

  // Range slider / body focus triggers Undo via Ctrl+Z and Redo via Ctrl+Shift+Z / Ctrl+Y.
  assert.equal(hist.handleKeyDown({
    key: 'z', ctrlKey: true, shiftKey: false, altKey: false,
    target: { tagName: 'INPUT', type: 'range' },
    preventDefault() { prevented = true; },
  }), true);
  assert.equal(prevented, true);
  assert.equal(state.baseBody, 'max');

  assert.equal(hist.handleKeyDown({
    key: 'z', ctrlKey: true, shiftKey: true, altKey: false,
    target: { tagName: 'BODY' },
    preventDefault() {},
  }), true);
  assert.equal(state.baseBody, 'maxwell');

  assert.equal(hist.handleKeyDown({
    key: 'z', metaKey: true, shiftKey: false, altKey: false,
    target: { tagName: 'BODY' },
    preventDefault() {},
  }), true);
  assert.equal(state.baseBody, 'max');

  assert.equal(hist.handleKeyDown({
    key: 'y', ctrlKey: true, shiftKey: false, altKey: false,
    target: { tagName: 'BODY' },
    preventDefault() {},
  }), true);
  assert.equal(state.baseBody, 'maxwell');
}

// 4. Per-subdivision-tier headSculpt retention across highSubD toggles (36 vs 24 ring steps).
{
  const engine = new BABYLON.NullEngine();
  const scene = new BABYLON.Scene(engine);
  const state = AFSculpt.ensureSculptState({
    activeSpecies: 'fennec',
    highSubD: true,
    symmetry: true,
    equipped: { head: 'head_fennec' },
    morphs: { height: 1.0 },
    colors: { primary: '#e09f5a', secondary: '#fff3e0', accent: '#2b2d42', glow: '#f59e0b', claws: '#d9d9d9', finish: 'fur' },
    sculptTool: 'inflate',
    sculptRadius: 0.12,
    sculptStrength: 0.5,
  });

  const meshes = [];
  const sculpt = AFSculpt.createStudioController({
    BABYLON,
    state,
    getScene: () => scene,
    getMeshes: () => meshes,
    boneHierarchy: [{ name: 'Head', parent: null, pos: [0, 1.97, 0] }],
  });

  function buildLoft(steps) {
    meshes.forEach((m) => m.dispose());
    meshes.length = 0;
    sculpt.beginHeadRebuild();
    const rings = [];
    for (let r = 0; r < 10; r++) {
      const z = -0.15 + r * 0.05;
      const ring = [];
      for (let s = 0; s < steps; s++) {
        const theta = (s / steps) * Math.PI * 2;
        ring.push(new BABYLON.Vector3(Math.cos(theta) * 0.14, 1.97 + Math.sin(theta) * 0.14, z));
      }
      rings.push(ring);
    }
    const mesh = AFSculpt.createWeldedLoftMesh(BABYLON, scene, 'headSnoutLoft', rings, state.colors, { smoothPasses: 0 });
    mesh.metadata = mesh.metadata || {};
    mesh.metadata.boneName = 'Head';
    sculpt.registerPartOnAttach(mesh, 'Head', null);
    meshes.push(mesh);
    sculpt.finalizeHeadGeometry();
    return mesh;
  }

  // Sculpt in HIGH (36 steps -> 360 verts)
  state.highSubD = true;
  let highMesh = buildLoft(36);
  const highPickPos = highMesh.getVerticesData('position');
  sculpt.pushUndo(highMesh);
  sculpt.applyBrushTick({
    pickedMesh: highMesh,
    pickedPoint: new BABYLON.Vector3(highPickPos[180 * 3], highPickPos[180 * 3 + 1], highPickPos[180 * 3 + 2]),
  }, { space: 'bind' });
  const highVertexAfterSculpt = Float32Array.from(highMesh.getVerticesData('position'));
  assert.equal(state.headSculptTiers.high['head_fennec:headSnoutLoft'].length, 360 * 3);

  // Toggle to BASE (24 steps -> 240 verts) and paint a distinct BASE stroke
  state.highSubD = false;
  let baseMesh = buildLoft(24);
  const basePickPos = baseMesh.getVerticesData('position');
  sculpt.pushUndo(baseMesh);
  sculpt.applyBrushTick({
    pickedMesh: baseMesh,
    pickedPoint: new BABYLON.Vector3(basePickPos[60 * 3], basePickPos[60 * 3 + 1], basePickPos[60 * 3 + 2]),
  }, { space: 'bind' });
  const baseVertexAfterSculpt = Float32Array.from(baseMesh.getVerticesData('position'));
  assert.equal(state.headSculptTiers.base['head_fennec:headSnoutLoft'].length, 240 * 3);

  // Toggle back to HIGH -> exact HIGH tier offsets retained!
  state.highSubD = true;
  highMesh = buildLoft(36);
  const highRestored = highMesh.getVerticesData('position');
  for (let i = 0; i < highRestored.length; i++) {
    assert.ok(Math.abs(highRestored[i] - highVertexAfterSculpt[i]) < 1e-5, `HIGH vertex ${i} drifted after BASE sculpt`);
  }

  // Toggle back to BASE -> exact BASE tier offsets retained!
  state.highSubD = false;
  baseMesh = buildLoft(24);
  const baseRestored = baseMesh.getVerticesData('position');
  for (let i = 0; i < baseRestored.length; i++) {
    assert.ok(Math.abs(baseRestored[i] - baseVertexAfterSculpt[i]) < 1e-5, `BASE vertex ${i} drifted after HIGH toggle`);
  }

  engine.dispose();
}

// 5. Shared Float32Array snapshots across 50 non-sculpt edits, undo isolation after
//    in-place mutation, and deterministic -0 / non-finite normalization.
{
  const state = makeState();
  const meshA = new Float32Array(3000);
  const meshB = new Float32Array(1500);
  meshA[0] = 0.0125;
  meshA[300] = -0.025;
  meshB[9] = 0.0075;
  state.headSculpt = { 'head_fennec:head': meshA, 'head_fennec:ear': meshB };
  state.headSculptTiers = {
    high: { 'head_fennec:head': new Float32Array(meshA), 'head_fennec:ear': new Float32Array(meshB) },
    base: { 'head_fennec:head': new Float32Array(900) },
  };
  state.headSculptTiers.base['head_fennec:head'][6] = 0.004;

  const observedSnapshots = [];
  const hist = AFHistory.createHistoryManager({
    state,
    storage: makeMockStorage(),
    debounceMs: 99999,
    buildRecord: () => null,
    onAfterRestore: (snap) => { observedSnapshots.push(snap); },
  });

  const initialEntry = hist.seed('initial');
  const initialHeadRef = initialEntry.data.headSculpt['head_fennec:head'];
  const initialEarRef = initialEntry.data.headSculpt['head_fennec:ear'];
  const initialHighRef = initialEntry.data.headSculptTiers.high['head_fennec:head'];
  const initialBaseRef = initialEntry.data.headSculptTiers.base['head_fennec:head'];

  assert.ok(initialHeadRef instanceof Float32Array, 'snapshot must store Float32Array, not boxed Array');
  assert.notEqual(initialHeadRef, meshA, 'snapshot must not alias live state Float32Array');

  // -0, NaN, and Infinity normalize to 0 and deduplicate against unchanged buffer.
  meshA[1] = -0;
  meshA[2] = Number.NaN;
  meshA[3] = Number.POSITIVE_INFINITY;
  meshA[4] = Number.NEGATIVE_INFINITY;
  assert.equal(hist.commit('non_finite_noop'), false, '-0 and non-finite floats must normalize to 0 and deduplicate');
  meshA[1] = 0;
  meshA[2] = 0;
  meshA[3] = 0;
  meshA[4] = 0;

  // Push 50 non-sculpt edits; every snapshot must share the same Float32Array references.
  for (let i = 1; i <= 50; i++) {
    state.morphs.height = Number((1.0 + i * 0.01).toFixed(2));
    assert.equal(hist.commit('morph_' + i), true);
  }
  assert.equal(hist.getCounts().length, 51);

  for (let u = 0; u < 50; u++) {
    assert.equal(hist.undo(), true);
  }
  assert.equal(observedSnapshots.length, 50);
  for (const snap of observedSnapshots) {
    assert.equal(snap.headSculpt['head_fennec:head'], initialHeadRef, 'unchanged headSculpt Float32Array must be shared');
    assert.equal(snap.headSculpt['head_fennec:ear'], initialEarRef, 'unchanged ear Float32Array must be shared');
    assert.equal(snap.headSculptTiers.high['head_fennec:head'], initialHighRef, 'unchanged high tier Float32Array must be shared');
    assert.equal(snap.headSculptTiers.base['head_fennec:head'], initialBaseRef, 'unchanged base tier Float32Array must be shared');
  }

  // Undo isolation: mutating restored live Float32Array in place (like sculpt.js) must NOT
  // mutate the stored history snapshot, and committing creates a new copy only for the edited mesh.
  assert.ok(state.headSculpt['head_fennec:head'] instanceof Float32Array);
  assert.notEqual(state.headSculpt['head_fennec:head'], initialHeadRef, 'restoreSculptMap must return a fresh Float32Array copy');
  state.headSculpt['head_fennec:head'][0] = 0.0999;
  assert.ok(Math.abs(initialHeadRef[0] - 0.0125) < 1e-6, 'in-place mutation must not corrupt history buffer');

  assert.equal(hist.commit('sculpt_stroke'), true);
  observedSnapshots.length = 0;
  assert.equal(hist.undo(), true);
  assert.ok(Math.abs(state.headSculpt['head_fennec:head'][0] - 0.0125) < 1e-6, 'undo must restore pre-stroke offset');
  assert.equal(hist.redo(), true);
  assert.ok(Math.abs(state.headSculpt['head_fennec:head'][0] - 0.0999) < 1e-6, 'redo must restore post-stroke offset');
  const postStrokeSnap = observedSnapshots[observedSnapshots.length - 1];
  assert.notEqual(postStrokeSnap.headSculpt['head_fennec:head'], initialHeadRef, 'modified mesh must get new Float32Array');
  assert.equal(postStrokeSnap.headSculpt['head_fennec:ear'], initialEarRef, 'unmodified sibling mesh must stay shared');
}

// 6. Packed autosave drafts (with AFShareCode and sparse fallback), legacy dense-array
//    v1 draft restoration, and UTF-16 draft size well under 5 MB.
{
  const numVerts = 20000;
  const highBuf = new Float32Array(numVerts * 3);
  const baseBuf = new Float32Array(6000 * 3);
  for (let v = 0; v < numVerts; v += 2) {
    highBuf[v * 3] = ((v % 19) - 9) * 0.0012;
    highBuf[v * 3 + 1] = ((v % 13) - 6) * 0.0009;
    highBuf[v * 3 + 2] = ((v % 17) - 8) * 0.0011;
  }
  for (let v = 0; v < 6000; v += 3) {
    baseBuf[v * 3] = ((v % 11) - 5) * 0.001;
  }

  // 6a. Packed draft with AFShareCode stays well below 5 MB UTF-16 and restores cleanly.
  const state = makeState();
  state.headSculpt = { 'head_fennec:head': new Float32Array(highBuf) };
  state.headSculptTiers = {
    high: { 'head_fennec:head': new Float32Array(highBuf) },
    base: { 'head_fennec:head': new Float32Array(baseBuf) },
  };
  const storage = makeMockStorage();
  const hist = AFHistory.createHistoryManager({
    state,
    storage,
    storageKey: 'test.draft.packed',
    debounceMs: 0,
    shareCode: AFShareCode,
    buildRecord: () => null,
  });
  hist.seed('initial');
  assert.equal(hist.flushAutosave(), true);

  const rawPacked = storage.getItem('test.draft.packed');
  assert.ok(typeof rawPacked === 'string' && rawPacked.length > 0);
  const utf16Bytes = rawPacked.length * 2;
  assert.ok(utf16Bytes < 5 * 1024 * 1024, `expected packed draft < 5 MB UTF-16, got ${(utf16Bytes / (1024 * 1024)).toFixed(2)} MB`);
  const parsedPacked = JSON.parse(rawPacked);
  assert.equal(typeof parsedPacked.studioState.headSculpt['head_fennec:head'].b, 'string', 'expected AFShareCode packed entry');

  const restoredState = makeState();
  const restoredHist = AFHistory.createHistoryManager({
    state: restoredState,
    storage,
    storageKey: 'test.draft.packed',
    shareCode: AFShareCode,
    buildRecord: () => null,
  });
  assert.equal(restoredHist.restoreDraft(), true);
  assert.ok(restoredState.headSculpt['head_fennec:head'] instanceof Float32Array);
  assert.equal(restoredState.headSculpt['head_fennec:head'].length, highBuf.length);
  assert.ok(restoredState.headSculptTiers.high['head_fennec:head'] instanceof Float32Array);
  assert.ok(restoredState.headSculptTiers.base['head_fennec:head'] instanceof Float32Array);
  for (let i = 0; i < highBuf.length; i += 97) {
    assert.ok(Math.abs(restoredState.headSculpt['head_fennec:head'][i] - highBuf[i]) <= 2e-4, `packed float ${i} drifted`);
  }
  for (let i = 0; i < baseBuf.length; i += 53) {
    assert.ok(Math.abs(restoredState.headSculptTiers.base['head_fennec:head'][i] - baseBuf[i]) <= 2e-4, `packed base float ${i} drifted`);
  }

  // 6b. Sparse fallback when AFShareCode is absent.
  const sparseStorage = makeMockStorage();
  const sparseState = makeState();
  const sparseBuf = new Float32Array(900);
  sparseBuf[3] = 0.015;
  sparseBuf[4] = -0.02;
  sparseBuf[300] = 0.03;
  sparseState.headSculpt = { 'head_fennec:head': sparseBuf };
  sparseState.headSculptTiers = { high: { 'head_fennec:head': new Float32Array(sparseBuf) }, base: {} };

  const sparseHist = AFHistory.createHistoryManager({
    state: sparseState,
    storage: sparseStorage,
    storageKey: 'test.draft.sparse',
    debounceMs: 0,
    shareCode: null,
    buildRecord: () => null,
  });
  sparseHist.seed('initial');
  assert.equal(sparseHist.flushAutosave(), true);
  const parsedSparse = JSON.parse(sparseStorage.getItem('test.draft.sparse'));
  assert.equal(parsedSparse.studioState.headSculpt['head_fennec:head'].format, 'sparse_v1');

  const sparseRestored = makeState();
  const sparseRestoredHist = AFHistory.createHistoryManager({
    state: sparseRestored,
    storage: sparseStorage,
    storageKey: 'test.draft.sparse',
    shareCode: null,
    buildRecord: () => null,
  });
  assert.equal(sparseRestoredHist.restoreDraft(), true);
  assert.ok(sparseRestored.headSculpt['head_fennec:head'] instanceof Float32Array);
  assert.equal(sparseRestored.headSculpt['head_fennec:head'].length, 900);
  assert.ok(Math.abs(sparseRestored.headSculpt['head_fennec:head'][3] - 0.015) <= 2e-4);
  assert.ok(Math.abs(sparseRestored.headSculpt['head_fennec:head'][4] - (-0.02)) <= 2e-4);
  assert.ok(Math.abs(sparseRestored.headSculpt['head_fennec:head'][300] - 0.03) <= 2e-4);

  // 6c. Legacy dense-array v1 drafts still restore cleanly into Float32Array buffers.
  const legacyStorage = makeMockStorage();
  const legacyDraft = {
    version: 1,
    savedAt: '2026-01-01T00:00:00.000Z',
    record: null,
    studioState: {
      activeSpecies: 'wolf',
      baseBody: 'bara',
      highSubD: false,
      characterName: 'Legacy Wolf',
      equipped: { head: 'head_wolf' },
      colors: { primary: '#556677' },
      morphs: { height: 1.15 },
      headShape: { width: 1.05 },
      bodyslide: {},
      sos: {},
      drivers: {},
      coreSliders: {},
      manualBoneOffsets: {},
      headSculpt: { 'head_wolf:head': [0, 0.012, -0.005, 0, 0, 0] },
      headSculptTiers: {
        high: { 'head_wolf:head': [0.002, 0, 0, 0, 0, 0] },
        base: { 'head_wolf:head': [0, 0.012, -0.005, 0, 0, 0] },
      },
    },
  };
  legacyStorage.setItem('test.draft.legacy', JSON.stringify(legacyDraft));
  const legacyState = makeState();
  const legacyHist = AFHistory.createHistoryManager({
    state: legacyState,
    storage: legacyStorage,
    storageKey: 'test.draft.legacy',
    buildRecord: () => null,
  });
  assert.equal(legacyHist.restoreDraft(), true);
  assert.equal(legacyState.activeSpecies, 'wolf');
  assert.equal(legacyState.characterName, 'Legacy Wolf');
  assert.ok(legacyState.headSculpt['head_wolf:head'] instanceof Float32Array);
  assert.ok(Math.abs(legacyState.headSculpt['head_wolf:head'][1] - 0.012) < 1e-6);
  assert.ok(legacyState.headSculptTiers.high['head_wolf:head'] instanceof Float32Array);
  assert.ok(Math.abs(legacyState.headSculptTiers.high['head_wolf:head'][0] - 0.002) < 1e-6);
}

console.log('test_history_js: all checks passed');
