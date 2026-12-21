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

  function cloneSculptMap(map) {
    var out = {};
    if (!map || typeof map !== 'object') return out;
    var keys = Object.keys(map);
    for (var i = 0; i < keys.length; i++) {
      var key = keys[i];
      var entry = map[key];
      if (!entry) continue;
      if (ArrayBuffer.isView(entry)) {
        out[key] = Array.prototype.slice.call(entry);
      } else if (Array.isArray(entry)) {
        out[key] = entry.slice();
      } else if (typeof entry === 'object') {
        out[key] = clonePlain(entry);
      }
    }
    return out;
  }

  function restoreSculptMap(map) {
    var out = {};
    if (!map || typeof map !== 'object') return out;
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
        out[key] = clonePlain(entry);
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
        headSculpt: cloneSculptMap(state.headSculpt || {}),
        headSculptTiers: {
          high: cloneSculptMap(tiers.high || {}),
          base: cloneSculptMap(tiers.base || {})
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
        headSculpt: snap.headSculpt,
        headSculptTiers: snap.headSculptTiers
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
        state.headSculpt = restoreSculptMap(snap.headSculpt || {});
        var t = snap.headSculptTiers || { high: {}, base: {} };
        state.headSculptTiers = {
          high: restoreSculptMap(t.high || {}),
          base: restoreSculptMap(t.base || {})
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

    function buildDraftPayload() {
      var snap = captureSnapshot('autosave');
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
        studioState: snap.data,
        fingerprint: snap.fingerprint
      };
    }

    function flushAutosave() {
      if (autosaveTimer !== null) {
        clearTimer(autosaveTimer);
        autosaveTimer = null;
      }
      if (!storage || typeof storage.setItem !== 'function') return false;
      var payload = buildDraftPayload();
      if (payload.fingerprint === lastSavedFingerprint) return true;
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
        var current = captureSnapshot('restored_draft');
        lastSavedFingerprint = current.fingerprint;
        seed('restored_draft');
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
