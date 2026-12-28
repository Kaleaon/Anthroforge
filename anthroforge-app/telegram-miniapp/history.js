/* AnthroForge Shared Studio History (50-entry Snapshot Ring) & Autosave Module (AFHistory)
 *
 * Shared across Desktop Studio (anthroforge-v2/anthroforge_3d_pro_v2.html)
 * and Telegram Mini App (anthroforge-app/telegram-miniapp/index.html) as a
 * classic IIFE script (works over file:// and HTTP without ES module CORS issues).
 *
 * Capabilities:
 * 1. Bounded 50-edit snapshot ring (up to 51 stored states = initial + 50 edits)
 *    with fingerprint deduplication and redo-branch truncation.
 * 2. Toolbar Undo / Redo / Reset Draft button bindings + global keyboard shortcuts
 *    (Ctrl/Cmd+Z, Ctrl/Cmd+Y, Ctrl/Cmd+Shift+Z) that ignore focused text inputs.
 * 3. Debounced localStorage draft autosave (plus immediate flush before tg.sendData
 *    and on pagehide), automatic draft restore on load, and clean QuotaExceededError
 *    handling with toast notifications.
 */
(function (global) {
  'use strict';

  var DEFAULT_MAX_STEPS = 50;
  var DEFAULT_DEBOUNCE_MS = 400;
  var TEXT_INPUT_TYPES = {
    text: true,
    search: true,
    url: true,
    tel: true,
    email: true,
    password: true,
    number: true
  };

  function clonePlain(value) {
    if (value === null || value === undefined || typeof value !== 'object') return value;
    if (ArrayBuffer.isView(value)) {
      return Array.prototype.slice.call(value);
    }
    if (Array.isArray(value)) {
      var outArr = new Array(value.length);
      for (var i = 0; i < value.length; i++) outArr[i] = clonePlain(value[i]);
      return outArr;
    }
    var outObj = {};
    var keys = Object.keys(value);
    for (var k = 0; k < keys.length; k++) {
      var key = keys[k];
      outObj[key] = clonePlain(value[key]);
    }
    return outObj;
  }

  var sculptHashCache = typeof WeakMap === 'function' ? new WeakMap() : null;

  function normalizeFloat32Bits(u) {
    if (u === 0x80000000 || (u & 0x7f800000) === 0x7f800000) return 0;
    return u >>> 0;
  }

  function hashFloat32Array(f32) {
    if (sculptHashCache) {
      var cached = sculptHashCache.get(f32);
      if (cached !== undefined) return cached;
    }
    var u32 = new Uint32Array(f32.buffer, f32.byteOffset, f32.length);
    var h1 = 0x811c9dc5;
    var h2 = 0x9e3779b9;
    for (var i = 0; i < u32.length; i++) {
      var u = normalizeFloat32Bits(u32[i]);
      h1 = Math.imul(h1 ^ u, 0x01000193);
      h2 = Math.imul(h2 ^ (u + i), 0x85ebca6b);
      h2 = (h2 << 13) | (h2 >>> 19);
    }
    h1 ^= u32.length;
    h1 = Math.imul(h1 ^ (h1 >>> 16), 0x85ebca6b);
    h2 ^= u32.length;
    h2 = Math.imul(h2 ^ (h2 >>> 13), 0xc2b2ae35);
    var digest = (h1 >>> 0).toString(16) + ':' + (h2 >>> 0).toString(16);
    if (sculptHashCache) sculptHashCache.set(f32, digest);
    return digest;
  }

  function float32ArraysEqualNormalized(live, prev) {
    if (live.length !== prev.length) return false;
    var liveU32 = new Uint32Array(live.buffer, live.byteOffset, live.length);
    var prevU32 = new Uint32Array(prev.buffer, prev.byteOffset, prev.length);
    for (var i = 0; i < liveU32.length; i++) {
      if (normalizeFloat32Bits(liveU32[i]) !== prevU32[i]) return false;
    }
    return true;
  }

  function copyNormalizedFloat32Array(entry) {
    var copy = entry instanceof Float32Array ? new Float32Array(entry) : Float32Array.from(entry);
    var u32 = new Uint32Array(copy.buffer, copy.byteOffset, copy.length);
    var h1 = 0x811c9dc5;
    var h2 = 0x9e3779b9;
    for (var i = 0; i < u32.length; i++) {
      var u = normalizeFloat32Bits(u32[i]);
      if (u !== u32[i]) u32[i] = u;
      h1 = Math.imul(h1 ^ u, 0x01000193);
      h2 = Math.imul(h2 ^ (u + i), 0x85ebca6b);
      h2 = (h2 << 13) | (h2 >>> 19);
    }
    h1 ^= u32.length;
    h1 = Math.imul(h1 ^ (h1 >>> 16), 0x85ebca6b);
    h2 ^= u32.length;
    h2 = Math.imul(h2 ^ (h2 >>> 13), 0xc2b2ae35);
    if (sculptHashCache) {
      sculptHashCache.set(copy, (h1 >>> 0).toString(16) + ':' + (h2 >>> 0).toString(16));
    }
    return copy;
  }

  function cloneSculptMap(map, prevMap) {
    var out = {};
    if (!map || typeof map !== 'object') return out;
    var prev = (prevMap && typeof prevMap === 'object') ? prevMap : null;
    var keys = Object.keys(map);
    for (var i = 0; i < keys.length; i++) {
      var key = keys[i];
      var entry = map[key];
      if (!entry) continue;
      var prevEntry = prev ? prev[key] : null;
      if (entry instanceof Float32Array) {
        if (prevEntry instanceof Float32Array && entry !== prevEntry && float32ArraysEqualNormalized(entry, prevEntry)) {
          out[key] = prevEntry;
        } else {
          out[key] = copyNormalizedFloat32Array(entry);
        }
      } else if (ArrayBuffer.isView(entry) || Array.isArray(entry)) {
        var copy = copyNormalizedFloat32Array(entry);
        if (prevEntry instanceof Float32Array && float32ArraysEqualNormalized(copy, prevEntry)) {
          out[key] = prevEntry;
        } else {
          out[key] = copy;
        }
      } else if (typeof entry === 'object') {
        out[key] = clonePlain(entry);
      }
    }
    return out;
  }

  function digestSculptMap(map) {
    var out = {};
    if (!map || typeof map !== 'object') return out;
    var keys = Object.keys(map).sort();
    for (var i = 0; i < keys.length; i++) {
      var key = keys[i];
      var entry = map[key];
      if (!entry) continue;
      if (entry instanceof Float32Array) {
        out[key] = entry.length + ':' + hashFloat32Array(entry);
      } else {
        out[key] = entry;
      }
    }
    return out;
  }

  function hasNonZeroFloat(arr) {
    for (var i = 0; i < arr.length; i++) {
      var v = arr[i];
      if (typeof v === 'number' && isFinite(v) && v !== 0) return true;
    }
    return false;
  }

  function packSparseSculptEntry(entry) {
    var len = entry.length;
    if (!len) return null;
    if (len % 3 === 0) {
      var nVerts = len / 3;
      var scale = 10000;
      var indices = [];
      var deltas = [];
      for (var v = 0; v < nVerts; v++) {
        var b = v * 3;
        var x = entry[b], y = entry[b + 1], z = entry[b + 2];
        var qx = (typeof x === 'number' && isFinite(x)) ? Math.round(x * scale) : 0;
        var qy = (typeof y === 'number' && isFinite(y)) ? Math.round(y * scale) : 0;
        var qz = (typeof z === 'number' && isFinite(z)) ? Math.round(z * scale) : 0;
        if (qx !== 0 || qy !== 0 || qz !== 0) {
          indices.push(v);
          deltas.push(qx, qy, qz);
        }
      }
      if (!indices.length) return null;
      return {
        format: 'sparse_v1',
        vertexCount: nVerts,
        scale: scale,
        indices: indices,
        deltas: deltas
      };
    }
    var idx = [];
    var vals = [];
    for (var i = 0; i < len; i++) {
      var val = entry[i];
      if (typeof val === 'number' && isFinite(val) && val !== 0) {
        idx.push(i);
        vals.push(val);
      }
    }
    if (!idx.length) return null;
    return {
      format: 'sparse_f32',
      length: len,
      indices: idx,
      values: vals
    };
  }

  function unpackSparseSculptEntry(entry) {
    if (!entry || typeof entry !== 'object') return null;
    if (entry.format === 'sparse_v1' && Array.isArray(entry.indices) && Array.isArray(entry.deltas)) {
      var vc = entry.vertexCount;
      var sc = (typeof entry.scale === 'number' && isFinite(entry.scale) && entry.scale > 0) ? entry.scale : 1;
      if (typeof vc !== 'number' || !isFinite(vc) || vc <= 0 || Math.floor(vc) !== vc) return null;
      var out = new Float32Array(vc * 3);
      for (var si = 0; si < entry.indices.length; si++) {
        var vi = entry.indices[si];
        if (typeof vi !== 'number' || !isFinite(vi) || Math.floor(vi) !== vi || vi < 0 || vi >= vc) continue;
        for (var c = 0; c < 3; c++) {
          var rawD = entry.deltas[si * 3 + c];
          if (typeof rawD === 'number' && isFinite(rawD) && rawD !== 0) {
            out[vi * 3 + c] = rawD / sc;
          }
        }
      }
      return out;
    }
    if (entry.format === 'sparse_f32' && Array.isArray(entry.indices) && Array.isArray(entry.values)) {
      var len = entry.length;
      if (typeof len !== 'number' || !isFinite(len) || len <= 0 || Math.floor(len) !== len) return null;
      var outF32 = new Float32Array(len);
      for (var fi = 0; fi < entry.indices.length; fi++) {
        var idx = entry.indices[fi];
        var v = entry.values[fi];
        if (typeof idx === 'number' && idx >= 0 && idx < len && Math.floor(idx) === idx && typeof v === 'number' && isFinite(v)) {
          outF32[idx] = v;
        }
      }
      return outF32;
    }
    return null;
  }

  function packSculptMapForDraft(map, shareCode) {
    var out = {};
    if (!map || typeof map !== 'object') return out;
    var keys = Object.keys(map);
    if (!keys.length) return out;
    var sc = shareCode !== undefined
      ? shareCode
      : (typeof global.AFShareCode !== 'undefined' ? global.AFShareCode : null);
    var packedByShareCode = null;
    if (sc && typeof sc.packHeadSculpt === 'function') {
      try {
        packedByShareCode = sc.packHeadSculpt(map, { step: 1e-4, maxChars: 512000 });
      } catch (_err) {
        packedByShareCode = null;
      }
    }
    for (var i = 0; i < keys.length; i++) {
      var key = keys[i];
      var entry = map[key];
      if (!entry) continue;
      if (packedByShareCode && Object.prototype.hasOwnProperty.call(packedByShareCode, key)) {
        out[key] = packedByShareCode[key];
      } else if (ArrayBuffer.isView(entry) || Array.isArray(entry)) {
        if (!hasNonZeroFloat(entry)) continue;
        var sparse = packSparseSculptEntry(entry);
        if (sparse) out[key] = sparse;
      } else if (typeof entry === 'object') {
        out[key] = clonePlain(entry);
      }
    }
    return out;
  }

  function restoreSculptMap(map, shareCode) {
    var out = {};
    if (!map || typeof map !== 'object') return out;
    var sc = shareCode !== undefined
      ? shareCode
      : (typeof global.AFShareCode !== 'undefined' ? global.AFShareCode : null);
    var keys = Object.keys(map);
    for (var i = 0; i < keys.length; i++) {
      var key = keys[i];
      var entry = map[key];
      if (!entry) continue;
      if (Array.isArray(entry)) {
        out[key] = Float32Array.from(entry);
      } else if (ArrayBuffer.isView(entry)) {
        out[key] = new Float32Array(entry);
      } else if (typeof entry === 'object') {
        var sparseDecoded = unpackSparseSculptEntry(entry);
        if (sparseDecoded) {
          out[key] = sparseDecoded;
        } else if (typeof entry.b === 'string' && typeof entry.n === 'number' && sc && typeof sc.unpackHeadSculpt === 'function') {
          var single = {};
          single[key] = entry;
          var unpacked = sc.unpackHeadSculpt(single);
          if (unpacked && unpacked[key]) {
            out[key] = Float32Array.from(unpacked[key]);
          }
        } else {
          out[key] = clonePlain(entry);
        }
      }
    }
    return out;
  }

  function isEditableTarget(target) {
    if (!target) return false;
    var tag = (target.tagName || '').toUpperCase();
    if (tag === 'TEXTAREA') return true;
    if (target.isContentEditable) return true;
    if (tag === 'INPUT') {
      var t = String(target.type || 'text').toLowerCase();
      return !!TEXT_INPUT_TYPES[t];
    }
    return false;
  }

  function createHistoryManager(options) {
    var opts = options || {};
    var state = opts.state;
    if (!state || typeof state !== 'object') {
      throw new Error('AFHistory.createHistoryManager requires a state object');
    }

    var maxSteps = (typeof opts.maxSteps === 'number' && opts.maxSteps >= 1)
      ? Math.floor(opts.maxSteps)
      : DEFAULT_MAX_STEPS;
    var debounceMs = (typeof opts.debounceMs === 'number' && opts.debounceMs >= 0)
      ? opts.debounceMs
      : DEFAULT_DEBOUNCE_MS;
    var storageKey = opts.storageKey || 'anthroforge.draft.v2';
    var storage = opts.storage !== undefined
      ? opts.storage
      : (typeof global.localStorage !== 'undefined' ? global.localStorage : null);
    var toastFn = typeof opts.toast === 'function' ? opts.toast : function () {};
    var getName = typeof opts.getName === 'function'
      ? opts.getName
      : function () { return state.characterName || ''; };
    var setName = typeof opts.setName === 'function'
      ? opts.setName
      : function (n) { state.characterName = typeof n === 'string' ? n : ''; };
    var buildRecord = typeof opts.buildRecord === 'function'
      ? opts.buildRecord
      : function () { return typeof global.AFBuildRecord === 'function' ? global.AFBuildRecord() : null; };
    var applyRecord = typeof opts.applyRecord === 'function'
      ? opts.applyRecord
      : function (rec) { return typeof global.AFApplyRecord === 'function' ? global.AFApplyRecord(rec) : null; };
    var onAfterRestore = typeof opts.onAfterRestore === 'function' ? opts.onAfterRestore : function () {};
    var onResetDefault = typeof opts.onResetDefault === 'function' ? opts.onResetDefault : null;
    var onButtonsSync = typeof opts.onButtonsSync === 'function' ? opts.onButtonsSync : function () {};
    var setTimer = typeof opts.setTimeout === 'function' ? opts.setTimeout : global.setTimeout.bind(global);
    var clearTimer = typeof opts.clearTimeout === 'function' ? opts.clearTimeout : global.clearTimeout.bind(global);
    var shareCode = opts.shareCode !== undefined
      ? opts.shareCode
      : (typeof global.AFShareCode !== 'undefined' ? global.AFShareCode : null);

    var stack = [];
    var cursor = -1;
    var autosaveTimer = null;
    var isRestoring = false;
    var quotaWarned = false;
    var lastSavedFingerprint = null;

    function captureSnapshot(label) {
      var tiers = state.headSculptTiers && typeof state.headSculptTiers === 'object'
        ? state.headSculptTiers
        : { high: {}, base: {} };
      var prevData = (cursor >= 0 && stack[cursor] && stack[cursor].data) ? stack[cursor].data : null;
      var prevTiers = (prevData && prevData.headSculptTiers) ? prevData.headSculptTiers : null;
      var clonedHeadSculpt = cloneSculptMap(state.headSculpt || {}, prevData ? prevData.headSculpt : null);
      var clonedHighTier = cloneSculptMap(tiers.high || {}, prevTiers ? prevTiers.high : null);
      var clonedBaseTier = cloneSculptMap(tiers.base || {}, prevTiers ? prevTiers.base : null);
      var snap = {
        label: label || 'edit',
        activeSpecies: state.activeSpecies || 'fennec',
        baseBody: state.baseBody || 'max',
        highSubD: !!state.highSubD,
        characterName: String(getName() || ''),
        equipped: clonePlain(state.equipped || {}),
        colors: clonePlain(state.colors || {}),
        morphs: clonePlain(state.morphs || {}),
        headShape: clonePlain(state.headShape || {}),
        bodyslide: clonePlain(state.bodyslide || {}),
        sos: clonePlain(state.sos || {}),
        drivers: clonePlain(state.drivers || {}),
        coreSliders: clonePlain(state.coreSliders || {}),
        manualBoneOffsets: clonePlain(state.manualBoneOffsets || {}),
        headSculpt: clonedHeadSculpt,
        headSculptTiers: {
          high: clonedHighTier,
          base: clonedBaseTier
        }
      };
      var fp = JSON.stringify({
        activeSpecies: snap.activeSpecies,
        baseBody: snap.baseBody,
        highSubD: snap.highSubD,
        characterName: snap.characterName,
        equipped: snap.equipped,
        colors: snap.colors,
        morphs: snap.morphs,
        headShape: snap.headShape,
        bodyslide: snap.bodyslide,
        sos: snap.sos,
        drivers: snap.drivers,
        coreSliders: snap.coreSliders,
        manualBoneOffsets: snap.manualBoneOffsets,
        headSculpt: digestSculptMap(clonedHeadSculpt),
        headSculptTiers: {
          high: digestSculptMap(clonedHighTier),
          base: digestSculptMap(clonedBaseTier)
        }
      });
      return { data: snap, fingerprint: fp };
    }

    function applySnapshotData(snap) {
      if (!snap || typeof snap !== 'object') return;
      isRestoring = true;
      try {
        state.activeSpecies = snap.activeSpecies || 'fennec';
        state.baseBody = snap.baseBody || 'max';
        state.highSubD = !!snap.highSubD;
        setName(snap.characterName || '');
        state.equipped = clonePlain(snap.equipped || {});
        state.colors = clonePlain(snap.colors || {});
        state.morphs = clonePlain(snap.morphs || {});
        state.headShape = clonePlain(snap.headShape || {});
        state.bodyslide = clonePlain(snap.bodyslide || {});
        state.sos = clonePlain(snap.sos || {});
        state.drivers = clonePlain(snap.drivers || {});
        state.coreSliders = clonePlain(snap.coreSliders || {});
        state.manualBoneOffsets = clonePlain(snap.manualBoneOffsets || {});
        state.headSculpt = restoreSculptMap(snap.headSculpt || {}, shareCode);
        var t = snap.headSculptTiers || { high: {}, base: {} };
        state.headSculptTiers = {
          high: restoreSculptMap(t.high || {}, shareCode),
          base: restoreSculptMap(t.base || {}, shareCode)
        };
        onAfterRestore(snap);
      } finally {
        isRestoring = false;
      }
    }

    function canUndo() {
      return cursor > 0;
    }

    function canRedo() {
      return cursor >= 0 && cursor < stack.length - 1;
    }

    function syncButtons(doc) {
      var d = doc || (typeof global.document !== 'undefined' ? global.document : null);
      if (d && typeof d.getElementById === 'function') {
        var undoBtn = d.getElementById('btn-undo');
        var redoBtn = d.getElementById('btn-redo');
        if (undoBtn) {
          undoBtn.disabled = !canUndo();
          if (undoBtn.classList) {
            undoBtn.classList.toggle('opacity-40', !canUndo());
            undoBtn.classList.toggle('cursor-not-allowed', !canUndo());
          }
        }
        if (redoBtn) {
          redoBtn.disabled = !canRedo();
          if (redoBtn.classList) {
            redoBtn.classList.toggle('opacity-40', !canRedo());
            redoBtn.classList.toggle('cursor-not-allowed', !canRedo());
          }
        }
      }
      onButtonsSync({ canUndo: canUndo(), canRedo: canRedo(), cursor: cursor, length: stack.length });
    }

    function resolveCurrentSnapshotEntry() {
      var captured = captureSnapshot('autosave');
      if (cursor >= 0 && stack[cursor] && stack[cursor].fingerprint === captured.fingerprint) {
        return stack[cursor];
      }
      return captured;
    }

    function packStudioStateForDraft(snapData) {
      var tiers = (snapData && snapData.headSculptTiers && typeof snapData.headSculptTiers === 'object')
        ? snapData.headSculptTiers
        : { high: {}, base: {} };
      return {
        label: snapData.label,
        activeSpecies: snapData.activeSpecies,
        baseBody: snapData.baseBody,
        highSubD: snapData.highSubD,
        characterName: snapData.characterName,
        equipped: snapData.equipped,
        colors: snapData.colors,
        morphs: snapData.morphs,
        headShape: snapData.headShape,
        bodyslide: snapData.bodyslide,
        sos: snapData.sos,
        drivers: snapData.drivers,
        coreSliders: snapData.coreSliders,
        manualBoneOffsets: snapData.manualBoneOffsets,
        headSculpt: packSculptMapForDraft(snapData.headSculpt || {}, shareCode),
        headSculptTiers: {
          high: packSculptMapForDraft(tiers.high || {}, shareCode),
          base: packSculptMapForDraft(tiers.base || {}, shareCode)
        }
      };
    }

    function buildDraftPayload(snapEntry) {
      var snap = snapEntry || resolveCurrentSnapshotEntry();
      var rec = null;
      try {
        rec = buildRecord();
      } catch (_err) {
        rec = null;
      }
      return {
        version: 1,
        savedAt: new Date().toISOString(),
        record: rec,
        studioState: packStudioStateForDraft(snap.data),
        fingerprint: snap.fingerprint
      };
    }

    function flushAutosave() {
      if (autosaveTimer !== null) {
        clearTimer(autosaveTimer);
        autosaveTimer = null;
      }
      if (!storage || typeof storage.setItem !== 'function') return false;
      var currentEntry = resolveCurrentSnapshotEntry();
      if (currentEntry.fingerprint === lastSavedFingerprint) return true;
      var payload = buildDraftPayload(currentEntry);
      try {
        storage.setItem(storageKey, JSON.stringify({
          version: payload.version,
          savedAt: payload.savedAt,
          record: payload.record,
          studioState: payload.studioState
        }));
        lastSavedFingerprint = payload.fingerprint;
        quotaWarned = false;
        return true;
      } catch (err) {
        var isQuota = !!(err && (
          err.name === 'QuotaExceededError' ||
          err.name === 'NS_ERROR_DOM_QUOTA_REACHED' ||
          err.code === 22 ||
          err.code === 1014 ||
          /quota/i.test(String(err.message || ''))
        ));
        if (!quotaWarned) {
          quotaWarned = true;
          toastFn(isQuota
            ? '⚠️ Local draft autosave skipped: browser storage quota exceeded'
            : '⚠️ Local draft autosave unavailable in this browser');
        }
        return false;
      }
    }

    function scheduleAutosave() {
      if (!storage || typeof storage.setItem !== 'function') return;
      if (autosaveTimer !== null) {
        clearTimer(autosaveTimer);
      }
      if (debounceMs === 0) {
        flushAutosave();
        return;
      }
      autosaveTimer = setTimer(function () {
        autosaveTimer = null;
        flushAutosave();
      }, debounceMs);
    }

    function seed(label) {
      var entry = captureSnapshot(label || 'initial');
      stack = [entry];
      cursor = 0;
      syncButtons();
      return entry;
    }

    function commit(label) {
      if (isRestoring) return false;
      if (stack.length === 0) {
        seed('initial');
      }
      var entry = captureSnapshot(label || 'edit');
      if (cursor >= 0 && stack[cursor] && stack[cursor].fingerprint === entry.fingerprint) {
        return false;
      }
      if (cursor < stack.length - 1) {
        stack.splice(cursor + 1);
      }
      stack.push(entry);
      while (stack.length > maxSteps + 1) {
        stack.shift();
      }
      cursor = stack.length - 1;
      syncButtons();
      scheduleAutosave();
      return true;
    }

    function undo() {
      if (!canUndo()) return false;
      cursor -= 1;
      applySnapshotData(stack[cursor].data);
      syncButtons();
      scheduleAutosave();
      toastFn('↩️ Undid change (' + cursor + '/' + (stack.length - 1) + ')');
      return true;
    }

    function redo() {
      if (!canRedo()) return false;
      cursor += 1;
      applySnapshotData(stack[cursor].data);
      syncButtons();
      scheduleAutosave();
      toastFn('↪️ Redid change (' + cursor + '/' + (stack.length - 1) + ')');
      return true;
    }

    function restoreDraft() {
      if (!storage || typeof storage.getItem !== 'function') return false;
      var raw = null;
      try {
        raw = storage.getItem(storageKey);
      } catch (_err) {
        return false;
      }
      if (!raw) return false;
      try {
        var parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== 'object') return false;
        isRestoring = true;
        try {
          if (parsed.record && parsed.record.format === 'anthroforge.character') {
            applyRecord(parsed.record);
          }
          if (parsed.studioState && typeof parsed.studioState === 'object') {
            applySnapshotData(parsed.studioState);
          }
        } finally {
          isRestoring = false;
        }
        var current = seed('restored_draft');
        lastSavedFingerprint = current.fingerprint;
        toastFn('💾 Restored unsaved local draft');
        return true;
      } catch (_err) {
        return false;
      }
    }

    function clearDraft(options) {
      var clearOpts = options || {};
      if (autosaveTimer !== null) {
        clearTimer(autosaveTimer);
        autosaveTimer = null;
      }
      lastSavedFingerprint = null;
      if (storage && typeof storage.removeItem === 'function') {
        try {
          storage.removeItem(storageKey);
        } catch (_err) {
          // ignore storage errors on clear
        }
      }
      if (clearOpts.resetState !== false && onResetDefault) {
        isRestoring = true;
        try {
          onResetDefault();
        } finally {
          isRestoring = false;
        }
        seed('reset_default');
      }
      if (!clearOpts.silent) {
        toastFn('🧹 Cleared local draft & reset to default');
      }
      return true;
    }

    function handleKeyDown(e) {
      if (!e || e.altKey) return false;
      if (!(e.ctrlKey || e.metaKey)) return false;
      if (isEditableTarget(e.target)) return false;
      var key = String(e.key || '').toLowerCase();
      if (key === 'z' && !e.shiftKey) {
        if (typeof e.preventDefault === 'function') e.preventDefault();
        return undo();
      }
      if ((key === 'z' && e.shiftKey) || (key === 'y' && !e.shiftKey)) {
        if (typeof e.preventDefault === 'function') e.preventDefault();
        return redo();
      }
      return false;
    }

    function bindToolbarAndShortcuts(doc, win) {
      var d = doc || (typeof global.document !== 'undefined' ? global.document : null);
      var w = win || global;
      if (d && typeof d.getElementById === 'function') {
        var undoBtn = d.getElementById('btn-undo');
        var redoBtn = d.getElementById('btn-redo');
        var clearBtn = d.getElementById('btn-clear-draft');
        if (undoBtn) {
          undoBtn.addEventListener('click', function () {
            if (!undo()) toastFn('Nothing to undo');
          });
        }
        if (redoBtn) {
          redoBtn.addEventListener('click', function () {
            if (!redo()) toastFn('Nothing to redo');
          });
        }
        if (clearBtn) {
          clearBtn.addEventListener('click', function () {
            clearDraft({ resetState: true });
          });
        }
      }
      if (w && typeof w.addEventListener === 'function') {
        w.addEventListener('keydown', handleKeyDown);
        w.addEventListener('pagehide', function () {
          if (autosaveTimer !== null) flushAutosave();
        });
      }
      syncButtons(d);
    }

    return {
      seed: seed,
      commit: commit,
      undo: undo,
      redo: redo,
      canUndo: canUndo,
      canRedo: canRedo,
      restoreDraft: restoreDraft,
      clearDraft: clearDraft,
      flushAutosave: flushAutosave,
      scheduleAutosave: scheduleAutosave,
      handleKeyDown: handleKeyDown,
      bindToolbarAndShortcuts: bindToolbarAndShortcuts,
      syncButtons: syncButtons,
      getCounts: function () {
        return { cursor: cursor, length: stack.length, maxSteps: maxSteps };
      },
      isRestoring: function () { return isRestoring; }
    };
  }

  var api = {
    DEFAULT_MAX_STEPS: DEFAULT_MAX_STEPS,
    DEFAULT_DEBOUNCE_MS: DEFAULT_DEBOUNCE_MS,
    isEditableTarget: isEditableTarget,
    createHistoryManager: createHistoryManager
  };

  global.AFHistory = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
