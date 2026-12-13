/* Shared character record builder, applier, and import-modal controller.
 *
 * Used by both telegram-miniapp/index.html and anthroforge-v2/anthroforge_3d_pro_v2.html
 * as a classic IIFE script (works over file:// and HTTP without ES module CORS issues).
 * Varying UI hooks (source name, species preset metadata, character name accessors,
 * toast callback, and post-apply UI sync) are passed explicitly via createRecordHelper.
 */
(function (global) {
  'use strict';

  var DEFAULT_HEAD_SHAPE = {
    width: 1.0,
    height: 1.0,
    muzzleWidth: 1.0,
    muzzleHeight: 1.0,
    jawWidth: 1.0,
    cheek: 1.0,
    brow: 1.0
  };
  var VALID_BASE_BODIES = ['max', 'maxine', 'maxwell', 'bara'];
  var ADULT_PELVIS_PARTS = ['pelvis_canine', 'pelvis_draconic', 'pelvis_equine'];
  var SAFE_CHAR_ID = /^[A-Za-z0-9_-]+$/;

  function isAdultPelvisPart(partId) {
    return typeof partId === 'string' && ADULT_PELVIS_PARTS.indexOf(partId) >= 0;
  }

  function resolveCanonicalSpecies(speciesPreset, furObj, identity) {
    var candidates = [];
    if (speciesPreset && typeof speciesPreset === 'object') {
      if (typeof speciesPreset.preset === 'string' && speciesPreset.preset) candidates.push(speciesPreset.preset);
      if (typeof speciesPreset.preset_id === 'string' && speciesPreset.preset_id) candidates.push(speciesPreset.preset_id);
      if (typeof speciesPreset.species === 'string' && speciesPreset.species) candidates.push(speciesPreset.species);
    }
    if (furObj && typeof furObj === 'object' && typeof furObj.profile === 'string' && furObj.profile) {
      candidates.push(furObj.profile);
    }
    if (identity && typeof identity === 'object' && typeof identity.species === 'string' && identity.species) {
      candidates.push(identity.species);
    }
    var exactKeys = ['fennec', 'wolf', 'protogen', 'dragon', 'gryphon', 'leopard', 'bear', 'orc', 'st_bernard', 'clydesdale', 'owl', 'serval', 'badger'];
    for (var i = 0; i < candidates.length; i++) {
      var low = String(candidates[i]).toLowerCase();
      if (exactKeys.indexOf(low) >= 0) return low;
      if (low.indexOf('bear') >= 0 || low.indexOf('sen') === 0) return 'bear';
      if (low.indexOf('orc') >= 0) return 'orc';
      if (low.indexOf('bernard') >= 0 || low.indexOf('jorge') === 0 || low.indexOf('dog') >= 0) return 'st_bernard';
      if (low.indexOf('clydesdale') >= 0 || low.indexOf('sage') === 0 || low.indexOf('pony') >= 0 || low.indexOf('horse') >= 0) return 'clydesdale';
      if (low.indexOf('owl') >= 0 || low.indexOf('thatch') === 0) return 'owl';
      if (low.indexOf('serval') >= 0 || low.indexOf('hollis') === 0) return 'serval';
      if (low.indexOf('badger') >= 0 || low.indexOf('brand') === 0) return 'badger';
      if (low.indexOf('wolf') >= 0 || low.indexOf('alpha') === 0 || low.indexOf('beta') === 0 || low.indexOf('gamma') === 0 || low.indexOf('delta') === 0) return 'wolf';
      if (low.indexOf('fennec') >= 0 || low.indexOf('pyn') === 0) return 'fennec';
      if (low.indexOf('dragon') >= 0) return 'dragon';
      if (low.indexOf('gryphon') >= 0) return 'gryphon';
      if (low.indexOf('leopard') >= 0) return 'leopard';
      if (low.indexOf('protogen') >= 0) return 'protogen';
    }
    return null;
  }

  function applyCanonicalHeadSliders(target, headSliders) {
    if (!headSliders || typeof headSliders !== 'object') return;
    function n(k) { return typeof headSliders[k] === 'number' && isFinite(headSliders[k]) ? headSliders[k] : 0; }
    var clamp = function (v, lo, hi) { return Math.min(hi, Math.max(lo, v)); };
    var w = n('head.cranium.width') || n('head.face.width');
    var mw = n('head.muzzle.width') || n('head.muzzle.snout_width');
    var mh = n('head.muzzle.height') || n('head.muzzle.length');
    var jw = n('head.jaw.width');
    var ch = n('head.cheek.fullness') || n('head.cheek.prominence');
    var br = n('head.brow.projection');
    if (w) target.width = clamp(1.0 + w / 200, 0.70, 1.45);
    if (mw) target.muzzleWidth = clamp(1.0 + mw / 180, 0.65, 1.55);
    if (mh) target.muzzleHeight = clamp(1.0 + mh / 180, 0.65, 1.55);
    if (jw) target.jawWidth = clamp(1.0 + jw / 180, 0.65, 1.50);
    if (ch) target.cheek = clamp(1.0 + ch / 160, 0.50, 1.70);
    if (br) target.brow = clamp(1.0 + br / 160, 0.50, 1.80);
  }

  function cloneJson(value) {
    if (value === null || typeof value !== 'object') return value;
    return JSON.parse(JSON.stringify(value));
  }

  function resetAndApplyHeadShape(target, incoming) {
    Object.keys(target).forEach(function (k) {
      if (!(k in DEFAULT_HEAD_SHAPE)) delete target[k];
    });
    Object.keys(DEFAULT_HEAD_SHAPE).forEach(function (k) {
      target[k] = DEFAULT_HEAD_SHAPE[k];
    });
    if (incoming && typeof incoming === 'object' && !Array.isArray(incoming)) {
      Object.keys(incoming).forEach(function (k) {
        target[k] = incoming[k];
      });
    }
  }

  function createRecordHelper(options) {
    var opts = options || {};
    var state = opts.state;
    if (!state || typeof state !== 'object') {
      throw new Error('AFRecord.createRecordHelper requires a state object');
    }
    if (!state.headShape || typeof state.headShape !== 'object' || Array.isArray(state.headShape)) {
      state.headShape = cloneJson(DEFAULT_HEAD_SHAPE);
    }
    if (!state.headSculpt || typeof state.headSculpt !== 'object' || Array.isArray(state.headSculpt)) {
      state.headSculpt = {};
    }
    if (!state.coreSliders || typeof state.coreSliders !== 'object' || Array.isArray(state.coreSliders)) {
      state.coreSliders = {};
    }

    function getShareCode() {
      return opts.shareCode || global.AFShareCode || null;
    }
    function getVocabulary() {
      return opts.vocabulary || global.AFVocabulary || null;
    }
    function getPresets() {
      return opts.presets || global.AFPresets || null;
    }
    function getSculpt() {
      return opts.sculpt || global.AFSculpt || null;
    }

    function getLibraryBundle() {
      return opts.libraryBundle || global.AFLibraryBundle || null;
    }

    var shareCodeMod = getShareCode();
    var charId = (typeof opts.characterId === 'string' && SAFE_CHAR_ID.test(opts.characterId))
      ? opts.characterId
      : (shareCodeMod && typeof shareCodeMod.newCharacterId === 'function'
          ? shareCodeMod.newCharacterId()
          : 'chr_web');
    var storedName = '';
    var storedSpeciesPreset = null;
    var storedSpeciesKey = null;
    var storedFur = {};
    var storedUnmappedSliders = null;

    function buildRecord(sculptOptions) {
      var adultBlocked = state.adultContentEnabled === false;
      var sliders = {};
      // Canonical sliders imported from a preset/code go in first:
      // a bodyslide key below overwrites its canonical twin, because
      // the UI's own sliders are the current truth.
      Object.keys(state.coreSliders || {}).forEach(function (k) { sliders[k] = state.coreSliders[k]; });
      Object.keys(state.morphs || {}).forEach(function (k) { sliders['morph.' + k] = state.morphs[k]; });
      Object.keys(state.bodyslide || {}).forEach(function (k) { sliders['bodyslide.' + k] = state.bodyslide[k]; });
      if (!adultBlocked) {
        Object.keys(state.sos || {}).forEach(function (k) { sliders['sos.' + k] = state.sos[k]; });
      }
      Object.keys(state.drivers || {}).forEach(function (k) { sliders['driver.' + k] = state.drivers[k]; });

      var studioLoader = global.AFStudioLoader || null;
      var rawParts = (studioLoader && typeof studioLoader.serializeEquippedParts === 'function')
        ? studioLoader.serializeEquippedParts()
        : Object.keys(state.equipped || {}).map(function (slot) {
            return { slot: slot, part: state.equipped[slot] };
          });
      var parts = rawParts.map(function (entry) {
        var part = entry.part;
        if (adultBlocked && entry.slot === 'pelvis' && isAdultPelvisPart(part)) {
          part = 'pelvis_smooth';
        }
        return { slot: entry.slot, part: part };
      });

      var rawName = typeof opts.getName === 'function' ? opts.getName() : storedName;
      var name = (typeof rawName === 'string' && rawName.trim())
        || (typeof storedName === 'string' && storedName.trim())
        || 'Unnamed';

      var activeSpecies = state.activeSpecies || 'fennec';
      var speciesMap = opts.speciesPresets || {};
      var presetMeta = speciesMap[activeSpecies] || {};
      var fallbackLabel = presetMeta.label || activeSpecies;
      var speciesPreset;
      if (storedSpeciesPreset && storedSpeciesKey === activeSpecies) {
        speciesPreset = cloneJson(storedSpeciesPreset);
        if (!speciesPreset.preset) speciesPreset.preset = activeSpecies;
        if (!speciesPreset.label) speciesPreset.label = fallbackLabel;
      } else {
        speciesPreset = {
          preset: activeSpecies,
          label: fallbackLabel
        };
      }

      var sourceName = typeof opts.source === 'function' ? opts.source() : (opts.source || 'web');
      var sc = getShareCode();
      var sculptMod = getSculpt();
      var headSculptPayload = (sc && typeof sc.packHeadSculpt === 'function')
        ? sc.packHeadSculpt(
            state.headSculpt,
            Object.assign({ headPart: state.equipped && state.equipped.head }, sculptOptions || {})
          )
        : ((sculptMod && typeof sculptMod.serializeHeadSculpt === 'function')
            ? sculptMod.serializeHeadSculpt(state.headSculpt || {})
            : cloneJson(state.headSculpt || {}));
      var identity = {
        source: sourceName,
        species: activeSpecies,
        head_shape: cloneJson(state.headShape || {}),
        head_sculpt: headSculptPayload
      };
      if (typeof state.adultContentEnabled === 'boolean' || studioLoader) {
        identity.adult_content_enabled = !!state.adultContentEnabled;
      }
      if (studioLoader && state.equipped && typeof state.equipped === 'object') {
        identity.web_equipped = cloneJson(state.equipped);
      }
      if (state.accessories && typeof state.accessories === 'object') {
        identity.accessories = cloneJson(state.accessories);
      }
      if (storedUnmappedSliders && Object.keys(storedUnmappedSliders).length) {
        identity.unmapped_sliders = cloneJson(storedUnmappedSliders);
      }

      var raw = {
        format: 'anthroforge.character',
        version: 1,
        id: charId,
        name: name,
        base: { body: state.baseBody || 'max', head: 'web_v2' },
        sliders: sliders,
        species_preset: speciesPreset,
        parts: parts,
        fur: cloneJson(storedFur || {}),
        materials: { colors: cloneJson(state.colors || {}) },
        identity: identity
      };

      var vocab = getVocabulary();
      if (vocab && typeof vocab.translateRecord === 'function') {
        var translated = vocab.translateRecord(raw);
        translated.warnings.forEach(function (w) { console.warn('[vocabulary]', w); });
        return translated.record;
      }
      return raw;
    }

    function applyRecord(record) {
      if (!record || record.format !== 'anthroforge.character') {
        throw new Error('not an AnthroForge character record');
      }
      if (typeof record.id === 'string' && SAFE_CHAR_ID.test(record.id)) {
        charId = record.id;
      }
      if (typeof record.name === 'string') {
        storedName = record.name;
        if (typeof opts.setName === 'function') opts.setName(record.name);
      }

      var sliders = record.sliders || {};
      var identity = record.identity || {};
      var speciesMap = opts.speciesPresets || {};
      var recSpecies = resolveCanonicalSpecies(record.species_preset, record.fur, identity);
      if (recSpecies) {
        state.activeSpecies = recSpecies;
      }
      if (record.species_preset && typeof record.species_preset === 'object' && !Array.isArray(record.species_preset)) {
        storedSpeciesPreset = cloneJson(record.species_preset);
        storedSpeciesKey = state.activeSpecies || 'fennec';
      } else {
        storedSpeciesPreset = null;
        storedSpeciesKey = null;
      }

      storedFur = (record.fur && typeof record.fur === 'object' && !Array.isArray(record.fur))
        ? cloneJson(record.fur)
        : {};
      storedUnmappedSliders = (identity.unmapped_sliders && typeof identity.unmapped_sliders === 'object' && !Array.isArray(identity.unmapped_sliders))
        ? cloneJson(identity.unmapped_sliders)
        : null;

      // Apply baseline visual species template (head/ears/tail/coat/body) before
      // overlaying explicit record parts, fur coat profile, materials, and sliders.
      var matchedPreset = recSpecies && speciesMap[recSpecies] ? speciesMap[recSpecies] : null;
      if (matchedPreset) {
        if (matchedPreset.baseBody && VALID_BASE_BODIES.indexOf(matchedPreset.baseBody) >= 0) {
          state.baseBody = matchedPreset.baseBody;
        }
        if (matchedPreset.equipped && state.equipped) {
          Object.keys(matchedPreset.equipped).forEach(function (slot) {
            if (slot in state.equipped) state.equipped[slot] = matchedPreset.equipped[slot];
          });
        }
        if (matchedPreset.colors && state.colors) {
          Object.keys(matchedPreset.colors).forEach(function (k) {
            if (k in state.colors) state.colors[k] = matchedPreset.colors[k];
          });
        }
        if (matchedPreset.morphs && state.morphs) {
          Object.keys(matchedPreset.morphs).forEach(function (k) {
            if (k in state.morphs) state.morphs[k] = matchedPreset.morphs[k];
          });
        }
      }

      // Overlay canonical fur coat palette from AFLibraryBundle when present.
      var bundle = getLibraryBundle();
      if (storedFur.profile && bundle && bundle.fur_profiles && bundle.fur_profiles[storedFur.profile] && state.colors) {
        var fp = bundle.fur_profiles[storedFur.profile];
        if (fp.primary && 'primary' in state.colors) state.colors.primary = fp.primary;
        if (fp.secondary && 'secondary' in state.colors) state.colors.secondary = fp.secondary;
        if (fp.accent && 'accent' in state.colors) state.colors.accent = fp.accent;
        if ('finish' in state.colors) state.colors.finish = 'fur';
      }

      if (!state.headShape || typeof state.headShape !== 'object' || Array.isArray(state.headShape)) {
        state.headShape = {};
      }
      resetAndApplyHeadShape(state.headShape, identity.head_shape);
      if (!identity.head_shape) {
        if (record.species_preset && record.species_preset.head_sliders) {
          applyCanonicalHeadSliders(state.headShape, record.species_preset.head_sliders);
        }
        applyCanonicalHeadSliders(state.headShape, sliders);
      }

      [['morphs', state.morphs], ['sos', state.sos], ['drivers', state.drivers]].forEach(function (pair) {
        var vals = identity[pair[0]];
        var target = pair[1];
        if (vals && typeof vals === 'object' && target && typeof target === 'object') {
          Object.keys(vals).forEach(function (k) {
            if (k in target) target[k] = vals[k];
          });
        }
      });

      // Apply target physical height scale from canonical species_preset.export_scale
      // when identity.morphs did not explicitly override height.
      if (
        record.species_preset &&
        typeof record.species_preset.export_scale === 'number' &&
        isFinite(record.species_preset.export_scale) &&
        state.morphs &&
        'height' in state.morphs &&
        !(identity.morphs && typeof identity.morphs.height === 'number')
      ) {
        state.morphs.height = Math.min(1.85, Math.max(0.75, record.species_preset.export_scale));
      }

      if (state.bodyslide && typeof state.bodyslide === 'object') {
        Object.keys(state.bodyslide).forEach(function (k) {
          state.bodyslide[k] = 0;
        });
      }
      var vocab = getVocabulary();
      var core = {};
      Object.keys(sliders).forEach(function (cid) {
        var inv = (vocab && typeof vocab.canonicalToWebSlider === 'function')
          ? vocab.canonicalToWebSlider(cid)
          : null;
        if (inv) {
          var parts = inv[0].split('.');
          if (parts[0] === 'bodyslide' && state.bodyslide && parts[1] in state.bodyslide) {
            state.bodyslide[parts[1]] = sliders[cid] * inv[1];
          } else {
            core[cid] = sliders[cid];
          }
        } else {
          core[cid] = sliders[cid];
        }
      });
      state.coreSliders = core;

      if (identity.base_body && VALID_BASE_BODIES.indexOf(identity.base_body) >= 0) {
        state.baseBody = identity.base_body;
      }

      if (record.materials && record.materials.colors && typeof record.materials.colors === 'object' && state.colors) {
        Object.keys(record.materials.colors).forEach(function (k) {
          if (k in state.colors) state.colors[k] = record.materials.colors[k];
        });
      }

      var studioLoader = global.AFStudioLoader || null;
      if (studioLoader && typeof studioLoader.restoreEquippedParts === 'function') {
        studioLoader.restoreEquippedParts(record);
      } else {
        (record.parts || []).forEach(function (entry) {
          if (entry && entry.slot && entry.part && state.equipped && entry.slot in state.equipped) {
            var blockedByLoader = !state.adultContentEnabled && studioLoader && typeof studioLoader.isPartAdultOnly === 'function' && studioLoader.isPartAdultOnly(entry.part);
            var blockedByPelvis = state.adultContentEnabled === false && entry.slot === 'pelvis' && isAdultPelvisPart(entry.part);
            if (blockedByLoader || blockedByPelvis) {
              state.equipped[entry.slot] = 'pelvis_smooth';
            } else {
              state.equipped[entry.slot] = entry.part;
            }
          }
        });
      }
      if (state.adultContentEnabled === false && state.equipped && isAdultPelvisPart(state.equipped.pelvis)) {
        state.equipped.pelvis = 'pelvis_smooth';
      }

      var sc = getShareCode();
      var sculptMod = getSculpt();
      state.headSculpt = (sc && typeof sc.unpackHeadSculpt === 'function')
        ? sc.unpackHeadSculpt(identity.head_sculpt, state.equipped && state.equipped.head)
        : ((sculptMod && typeof sculptMod.deserializeHeadSculpt === 'function')
            ? sculptMod.deserializeHeadSculpt(identity.head_sculpt)
            : ((identity.head_sculpt && typeof identity.head_sculpt === 'object' && !Array.isArray(identity.head_sculpt))
                ? cloneJson(identity.head_sculpt)
                : {}));
      if (Array.isArray(state.sculptUndo)) {
        state.sculptUndo = [];
      }

      if (typeof opts.onAfterApply === 'function') {
        opts.onAfterApply(record);
      }
      return record;
    }

    function bindImportModal(modalOptions) {
      var mopts = modalOptions || {};
      var doc = mopts.document || global.document;
      if (!doc || typeof doc.getElementById !== 'function') return null;

      var importBtn = doc.getElementById('btn-import-sharecode');
      var importModal = doc.getElementById('af-import-modal');
      var importPreset = doc.getElementById('af-import-preset');
      var importCode = doc.getElementById('af-import-code');
      var importStatus = doc.getElementById('af-import-status');
      var cancelBtn = doc.getElementById('af-import-cancel');
      var goBtn = doc.getElementById('af-import-go');
      var toastFn = mopts.toast || opts.toast || null;

      var presetsMod = getPresets();
      if (importPreset && presetsMod && Array.isArray(presetsMod.presets)) {
        presetsMod.presets.forEach(function (p) {
          var o = doc.createElement('option');
          o.value = p.share_code;
          o.textContent = p.name;
          importPreset.appendChild(o);
        });
      }

      async function runImport() {
        try {
          var code = ((importCode && importCode.value) || '').trim();
          if (!code && importPreset && importPreset.value) code = importPreset.value;
          if (!code) throw new Error('paste a share code or pick a preset');
          var sc = getShareCode();
          if (!sc || typeof sc.decodeShareCode !== 'function') {
            throw new Error('share-code codec not loaded');
          }
          var record = await sc.decodeShareCode(code);
          applyRecord(record);
          var label = record.name || 'character';
          if (importStatus) {
            importStatus.textContent = '✅ Imported ' + label +
              ' — ' + Object.keys(record.sliders || {}).length + ' sliders.';
          }
          if (typeof toastFn === 'function') toastFn('✅ Imported ' + label);
          if (importModal && importModal.classList) {
            setTimeout(function () { importModal.classList.add('hidden'); }, 900);
          }
          return record;
        } catch (err) {
          if (importStatus) {
            importStatus.textContent = '⛔ Import failed: ' + (err && err.message ? err.message : String(err));
          }
          return null;
        }
      }

      if (importBtn && importModal) {
        importBtn.addEventListener('click', function () { importModal.classList.remove('hidden'); });
        if (cancelBtn) {
          cancelBtn.addEventListener('click', function () { importModal.classList.add('hidden'); });
        }
        if (goBtn) {
          goBtn.addEventListener('click', runImport);
        }
      }

      return { runImport: runImport };
    }

    function bindCanonicalPresetSelector(selectOptions) {
      var sopts = selectOptions || {};
      var doc = sopts.document || global.document;
      if (!doc || typeof doc.getElementById !== 'function') return null;
      var sel = doc.getElementById(sopts.selectId || 'sel-canonical-preset');
      var presetsMod = getPresets();
      var toastFn = sopts.toast || opts.toast || null;
      if (!sel || !presetsMod || !Array.isArray(presetsMod.presets)) return null;

      presetsMod.presets.forEach(function (p) {
        var opt = doc.createElement('option');
        opt.value = p.id;
        opt.textContent = p.name;
        sel.appendChild(opt);
      });

      async function loadById(presetId) {
        var chosen = presetsMod.presets.find(function (p) { return p.id === presetId; });
        if (!chosen) return null;
        var sc = getShareCode();
        if (!sc || typeof sc.decodeShareCode !== 'function') {
          throw new Error('share-code codec not loaded');
        }
        var rec = await sc.decodeShareCode(chosen.share_code);
        applyRecord(rec);
        if (typeof toastFn === 'function') toastFn('🧬 Loaded canonical preset: ' + chosen.name);
        return rec;
      }

      sel.addEventListener('change', function () {
        loadById(sel.value).catch(function (err) {
          if (typeof toastFn === 'function') {
            toastFn('⛔ Failed to load preset: ' + (err && err.message ? err.message : String(err)));
          }
        });
      });
      return { loadById: loadById };
    }

    if (opts.exposeGlobal !== false) {
      global.AFBuildRecord = buildRecord;
    }

    return {
      buildRecord: buildRecord,
      applyRecord: applyRecord,
      bindImportModal: bindImportModal,
      bindCanonicalPresetSelector: bindCanonicalPresetSelector,
      getCharacterId: function () { return charId; }
    };
  }

  var api = {
    DEFAULT_HEAD_SHAPE: DEFAULT_HEAD_SHAPE,
    ADULT_PELVIS_PARTS: ADULT_PELVIS_PARTS,
    isAdultPelvisPart: isAdultPelvisPart,
    resolveCanonicalSpecies: resolveCanonicalSpecies,
    createRecordHelper: createRecordHelper
  };
  global.AFRecord = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
