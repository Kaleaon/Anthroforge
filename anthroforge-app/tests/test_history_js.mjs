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

console.log('test_history_js: all checks passed');
