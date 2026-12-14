/* Shared character record builder, applier, per-layer remix engine,
 * and import-modal controller.
 *
 * Used by both telegram-miniapp/index.html and anthroforge-v2/anthroforge_3d_pro_v2.html
 * as a classic IIFE script (works over file:// and HTTP without ES module CORS issues).
 * Varying UI hooks (source name, species preset metadata, character name accessors,
 * part catalog, clean defaults, toast callback, and post-apply UI sync) are passed
 * explicitly via createRecordHelper.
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
  var SAFE_CHAR_ID = /^[A-Za-z0-9_-]+$/;
  var IMPORT_LAYERS = ['species', 'body', 'head', 'pose', 'parts', 'colors'];
  var BODY_MORPH_KEYS = ['height', 'torso', 'shoulders', 'limbs', 'tail', 'wings'];
  var HEAD_MORPH_KEYS = ['muzzle', 'ears'];
  var BODY_BODYSLIDE_KEYS = ['samson', 'samuel', 'samael', 'glutes', 'traps'];
  var HEAD_BODYSLIDE_KEYS = ['meaner'];
  var COLOR_KEYS = ['primary', 'secondary', 'accent', 'glow', 'claws', 'finish'];

  function cloneJson(value) {
    if (value === null || typeof value !== 'object') return value;
    return JSON.parse(JSON.stringify(value));
  }

  function isFiniteNum(v) {
    return typeof v === 'number' && isFinite(v);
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
        if (isFiniteNum(incoming[k])) target[k] = incoming[k];
      });
    }
  }

  function serializeBoneOffsets(offsets) {
    var out = {};
    if (!offsets || typeof offsets !== 'object') return out;
    Object.keys(offsets).sort().forEach(function (bone) {
      var o = offsets[bone];
      if (!o || typeof o !== 'object') return;
      var rx = isFiniteNum(o.rx) ? Number(o.rx) : 0;
      var ry = isFiniteNum(o.ry) ? Number(o.ry) : 0;
      var rz = isFiniteNum(o.rz) ? Number(o.rz) : 0;
      if (rx !== 0 || ry !== 0 || rz !== 0) {
        out[bone] = { rx: rx, ry: ry, rz: rz };
      }
    });
    return out;
  }

  function resetBoneOffsets(target, incoming) {
    if (!target || typeof target !== 'object') return;
    Object.keys(target).forEach(function (bone) {
      target[bone] = { rx: 0, ry: 0, rz: 0 };
    });
    if (incoming && typeof incoming === 'object' && !Array.isArray(incoming)) {
      Object.keys(incoming).forEach(function (bone) {
        var o = incoming[bone];
        if (!o || typeof o !== 'object') return;
        target[bone] = {
          rx: isFiniteNum(o.rx) ? Number(o.rx) : 0,
          ry: isFiniteNum(o.ry) ? Number(o.ry) : 0,
          rz: isFiniteNum(o.rz) ? Number(o.rz) : 0
        };
      });
    }
  }

  function normalizeLayers(layersInput) {
    if (!layersInput) return IMPORT_LAYERS.slice();
    var out = [];
    if (Array.isArray(layersInput)) {
      layersInput.forEach(function (l) {
        if (IMPORT_LAYERS.indexOf(l) >= 0 && out.indexOf(l) < 0) out.push(l);
      });
    } else if (typeof layersInput === 'object') {
      IMPORT_LAYERS.forEach(function (l) {
        if (layersInput[l]) out.push(l);
      });
    }
    return out;
  }

  function isFullLayerSet(layers) {
    return IMPORT_LAYERS.every(function (l) { return layers.indexOf(l) >= 0; });
  }

  function extractRecordSpecies(record, speciesMap) {
    var sp = record && record.species_preset;
    var identity = (record && record.identity) || {};
    if (sp && typeof sp.preset === 'string' && sp.preset) return sp.preset;
    if (typeof identity.species === 'string' && identity.species) return identity.species;
    if (sp && typeof sp.species === 'string' && sp.species) {
      var low = sp.species.toLowerCase();
      var keys = Object.keys(speciesMap || {});
      for (var i = 0; i < keys.length; i++) {
        if (low.indexOf(keys[i].toLowerCase()) >= 0) return keys[i];
      }
    }
    return null;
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
    if (!state.manualBoneOffsets || typeof state.manualBoneOffsets !== 'object' || Array.isArray(state.manualBoneOffsets)) {
      state.manualBoneOffsets = {};
    }

    // Snapshot clean defaults so full imports never leak prior edits.
    var userDefaults = opts.defaults || {};
    var defaultBodyslide = {};
    Object.keys(state.bodyslide || {}).forEach(function (k) { defaultBodyslide[k] = 0; });
    var defaults = {
      activeSpecies: userDefaults.activeSpecies || state.activeSpecies || 'fennec',
      baseBody: userDefaults.baseBody || state.baseBody || 'max',
      equipped: cloneJson(userDefaults.equipped || state.equipped || {}),
      colors: cloneJson(userDefaults.colors || state.colors || {}),
      morphs: cloneJson(userDefaults.morphs || state.morphs || {}),
      bodyslide: cloneJson(userDefaults.bodyslide || defaultBodyslide),
      sos: cloneJson(userDefaults.sos || state.sos || {}),
      drivers: cloneJson(userDefaults.drivers || state.drivers || {}),
      headShape: cloneJson(userDefaults.headShape || DEFAULT_HEAD_SHAPE)
    };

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
    var storedPoseMeta = null;
    var lastImportWarnings = [];

    function knownPartIds() {
      if (Array.isArray(opts.partCatalog)) {
        var set = {};
        opts.partCatalog.forEach(function (p) {
          if (p && p.id) set[p.id] = true;
        });
        return set;
      }
      if (opts.knownParts && typeof opts.knownParts === 'object') {
        return opts.knownParts;
      }
      return null;
    }

    function inspectImportWarnings(record) {
      var warnings = [];
      if (!record || typeof record !== 'object') return warnings;
      var identity = record.identity || {};
      var vocab = getVocabulary();
      var sliderMap = (vocab && vocab.table && vocab.table.slider_map) || {};
      var carried = (vocab && vocab.table && vocab.table.carried_prefixes) || {};
      var carriedPrefixes = Object.keys(carried);
      var webPrefixes = ['morph.', 'bodyslide.', 'sos.', 'driver.'];

      if (identity.unmapped_sliders && typeof identity.unmapped_sliders === 'object') {
        Object.keys(identity.unmapped_sliders).sort().forEach(function (sid) {
          warnings.push("Unknown slider '" + sid + "' preserved under identity.unmapped_sliders.");
        });
      }

      var sliders = record.sliders || {};
      Object.keys(sliders).sort().forEach(function (sid) {
        if (sliderMap[sid]) return;
        var isWeb = webPrefixes.some(function (p) { return sid.indexOf(p) === 0; });
        if (!isWeb) return;
        var isCarried = carriedPrefixes.some(function (p) { return sid.indexOf(p) === 0; });
        if (!isCarried) {
          warnings.push("Unknown web slider '" + sid + "' has no canonical mapping.");
        }
      });

      var partSet = knownPartIds();
      (record.parts || []).forEach(function (entry) {
        if (!entry || !entry.slot || !entry.part) return;
        if (state.equipped && !(entry.slot in state.equipped)) {
          warnings.push("Missing slot '" + entry.slot + "' for part '" + entry.part + "' in this studio.");
        } else if (partSet && !partSet[entry.part]) {
          warnings.push("Missing part '" + entry.part + "' (slot '" + entry.slot + "') not found in studio catalog.");
        }
      });

      if (record.species_preset && typeof record.species_preset.head_note === 'string' &&
          record.species_preset.head_note.indexOf('empty BY DESIGN') >= 0) {
        warnings.push('Preset has no head vector by design (head_sliders empty).');
      }
      return warnings;
    }

    function buildRecord(sculptOptions) {
      var sliders = {};
      // Canonical sliders imported from a preset/code go in first:
      // a bodyslide key below overwrites its canonical twin, because
      // the UI's own sliders are the current truth.
      Object.keys(state.coreSliders || {}).forEach(function (k) { sliders[k] = state.coreSliders[k]; });
      Object.keys(state.morphs || {}).forEach(function (k) { sliders['morph.' + k] = state.morphs[k]; });
      Object.keys(state.bodyslide || {}).forEach(function (k) { sliders['bodyslide.' + k] = state.bodyslide[k]; });
      Object.keys(state.sos || {}).forEach(function (k) { sliders['sos.' + k] = state.sos[k]; });
      Object.keys(state.drivers || {}).forEach(function (k) { sliders['driver.' + k] = state.drivers[k]; });

      var studioLoader = global.AFStudioLoader || null;
      var parts = (studioLoader && typeof studioLoader.serializeEquippedParts === 'function')
        ? studioLoader.serializeEquippedParts()
        : Object.keys(state.equipped || {}).map(function (slot) {
            return { slot: slot, part: state.equipped[slot] };
          });

      var rawName = typeof opts.getName === 'function' ? opts.getName() : storedName;
      var name = (typeof rawName === 'string' && rawName.trim())
        || (typeof storedName === 'string' && storedName.trim())
        || 'Unnamed';

      var activeSpecies = state.activeSpecies || defaults.activeSpecies || 'fennec';
      var speciesMap = opts.speciesPresets || {};
      var presetMeta = speciesMap[activeSpecies] || {};
      var fallbackLabel = presetMeta.label || activeSpecies;
      var speciesPreset;
      if (storedSpeciesPreset && storedSpeciesKey === activeSpecies) {
        speciesPreset = cloneJson(storedSpeciesPreset);
        if (!speciesPreset.preset && !speciesPreset.preset_id) speciesPreset.preset = activeSpecies;
        if (!speciesPreset.label) speciesPreset.label = speciesPreset.preset_id || fallbackLabel;
      } else {
        speciesPreset = {
          preset: activeSpecies,
          label: fallbackLabel
        };
      }
      if (isFiniteNum(state.exportScale) && state.exportScale > 0) {
        speciesPreset.export_scale = state.exportScale;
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
      var boneOffsets = serializeBoneOffsets(state.manualBoneOffsets);
      var hasPoseMeta = storedPoseMeta && typeof storedPoseMeta === 'object' && Object.keys(storedPoseMeta).length > 0;
      if (Object.keys(boneOffsets).length > 0 || hasPoseMeta) {
        var poseObj = hasPoseMeta ? cloneJson(storedPoseMeta) : {};
        if (Object.keys(boneOffsets).length > 0) {
          poseObj.manualBoneOffsets = boneOffsets;
        } else {
          delete poseObj.manualBoneOffsets;
        }
        if (Object.keys(poseObj).length > 0) {
          identity.pose = poseObj;
        }
      }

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

    function resetObjectFromDefaults(target, defObj, keys) {
      if (!target || typeof target !== 'object') return;
      var list = keys || Object.keys(target);
      list.forEach(function (k) {
        if (defObj && k in defObj) {
          target[k] = cloneJson(defObj[k]);
        }
      });
    }

    function applyRecord(record, applyOptions) {
      if (!record || record.format !== 'anthroforge.character') {
        throw new Error('not an AnthroForge character record');
      }
      var aopts = applyOptions || {};
      var layers = normalizeLayers(aopts.layers);
      if (layers.length === 0) {
        throw new Error('select at least one layer to import');
      }
      var fullImport = isFullLayerSet(layers);
      var hasLayer = function (name) { return layers.indexOf(name) >= 0; };

      lastImportWarnings = inspectImportWarnings(record);

      var sliders = record.sliders || {};
      var identity = record.identity || {};
      var vocab = getVocabulary();
      var speciesMap = opts.speciesPresets || {};

      if (fullImport) {
        if (typeof record.id === 'string' && SAFE_CHAR_ID.test(record.id)) {
          charId = record.id;
        }
        storedName = typeof record.name === 'string' ? record.name : '';
        if (typeof opts.setName === 'function') opts.setName(storedName);
        storedUnmappedSliders = (identity.unmapped_sliders && typeof identity.unmapped_sliders === 'object' && !Array.isArray(identity.unmapped_sliders))
          ? cloneJson(identity.unmapped_sliders)
          : null;
      }

      // 1. Species layer: activeSpecies, species_preset metadata (excl. head_sliders if head unselected), export_scale, fur
      if (hasLayer('species')) {
        var recSpecies = extractRecordSpecies(record, speciesMap);
        state.activeSpecies = recSpecies || defaults.activeSpecies;

        if (record.species_preset && typeof record.species_preset === 'object' && !Array.isArray(record.species_preset)) {
          var nextSp = cloneJson(record.species_preset);
          if (!hasLayer('head') && storedSpeciesPreset && storedSpeciesPreset.head_sliders) {
            nextSp.head_sliders = cloneJson(storedSpeciesPreset.head_sliders);
          } else if (!hasLayer('head')) {
            delete nextSp.head_sliders;
          }
          storedSpeciesPreset = nextSp;
          storedSpeciesKey = state.activeSpecies;
          if (isFiniteNum(nextSp.export_scale)) {
            state.exportScale = nextSp.export_scale;
          } else {
            delete state.exportScale;
          }
        } else {
          storedSpeciesPreset = (!hasLayer('head') && storedSpeciesPreset && storedSpeciesPreset.head_sliders)
            ? { preset: state.activeSpecies, head_sliders: cloneJson(storedSpeciesPreset.head_sliders) }
            : null;
          storedSpeciesKey = storedSpeciesPreset ? state.activeSpecies : null;
          delete state.exportScale;
        }

        storedFur = (record.fur && typeof record.fur === 'object' && !Array.isArray(record.fur))
          ? cloneJson(record.fur)
          : {};
      }

      // 2. Parts layer: equipped slots (applied before headSculpt so unscoped sculpt keys resolve against equipped.head)
      if (hasLayer('parts')) {
        resetObjectFromDefaults(state.equipped, defaults.equipped);
        var studioLoader = global.AFStudioLoader || null;
        if (studioLoader && typeof studioLoader.restoreEquippedParts === 'function') {
          studioLoader.restoreEquippedParts(record);
        } else {
          (record.parts || []).forEach(function (entry) {
            if (entry && entry.slot && entry.part && state.equipped && entry.slot in state.equipped) {
              if (!state.adultContentEnabled && studioLoader && typeof studioLoader.isPartAdultOnly === 'function' && studioLoader.isPartAdultOnly(entry.part)) {
                state.equipped[entry.slot] = 'pelvis_smooth';
              } else {
                state.equipped[entry.slot] = entry.part;
              }
            }
          });
        }
      }

      // 3. Body layer: baseBody, body morphs, body bodyslide, sos, body.* coreSliders
      if (hasLayer('body')) {
        state.baseBody = (identity.base_body && VALID_BASE_BODIES.indexOf(identity.base_body) >= 0)
          ? identity.base_body
          : defaults.baseBody;

        resetObjectFromDefaults(state.morphs, defaults.morphs, BODY_MORPH_KEYS);
        if (identity.morphs && typeof identity.morphs === 'object' && state.morphs) {
          BODY_MORPH_KEYS.forEach(function (k) {
            if (k in identity.morphs && k in state.morphs) state.morphs[k] = identity.morphs[k];
          });
        }

        resetObjectFromDefaults(state.sos, defaults.sos);
        if (identity.sos && typeof identity.sos === 'object' && state.sos) {
          Object.keys(identity.sos).forEach(function (k) {
            if (k in state.sos) state.sos[k] = identity.sos[k];
          });
        }

        if (state.bodyslide && typeof state.bodyslide === 'object') {
          BODY_BODYSLIDE_KEYS.forEach(function (k) {
            if (k in state.bodyslide) state.bodyslide[k] = 0;
          });
        }
      }

      // 4. Head layer: headShape, headSculpt, head morphs, head bodyslide (meaner), head_sliders, head.* coreSliders
      if (hasLayer('head')) {
        if (!state.headShape || typeof state.headShape !== 'object' || Array.isArray(state.headShape)) {
          state.headShape = {};
        }
        resetAndApplyHeadShape(state.headShape, identity.head_shape);

        resetObjectFromDefaults(state.morphs, defaults.morphs, HEAD_MORPH_KEYS);
        if (identity.morphs && typeof identity.morphs === 'object' && state.morphs) {
          HEAD_MORPH_KEYS.forEach(function (k) {
            if (k in identity.morphs && k in state.morphs) state.morphs[k] = identity.morphs[k];
          });
        }

        if (state.bodyslide && typeof state.bodyslide === 'object') {
          HEAD_BODYSLIDE_KEYS.forEach(function (k) {
            if (k in state.bodyslide) state.bodyslide[k] = 0;
          });
        }

        if (!hasLayer('species') && record.species_preset && record.species_preset.head_sliders) {
          if (!storedSpeciesPreset) {
            storedSpeciesPreset = { preset: state.activeSpecies || defaults.activeSpecies };
            storedSpeciesKey = state.activeSpecies || defaults.activeSpecies;
          }
          storedSpeciesPreset.head_sliders = cloneJson(record.species_preset.head_sliders);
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
      }

      // Canonical & vocabulary-mapped sliders for body / head layers
      if (hasLayer('body') || hasLayer('head')) {
        var nextCore = {};
        if (!fullImport && state.coreSliders) {
          Object.keys(state.coreSliders).forEach(function (cid) {
            var isHead = cid.indexOf('head.') === 0;
            if ((isHead && !hasLayer('head')) || (!isHead && !hasLayer('body'))) {
              nextCore[cid] = state.coreSliders[cid];
            }
          });
        }
        Object.keys(sliders).forEach(function (cid) {
          var isHead = cid.indexOf('head.') === 0;
          if (isHead && !hasLayer('head')) return;
          if (!isHead && !hasLayer('body')) return;
          var inv = (vocab && typeof vocab.canonicalToWebSlider === 'function')
            ? vocab.canonicalToWebSlider(cid)
            : null;
          if (inv) {
            var parts = inv[0].split('.');
            if (parts[0] === 'bodyslide' && state.bodyslide && parts[1] in state.bodyslide) {
              state.bodyslide[parts[1]] = sliders[cid] * inv[1];
            } else {
              nextCore[cid] = sliders[cid];
            }
          } else {
            nextCore[cid] = sliders[cid];
          }
        });
        state.coreSliders = nextCore;
      }

      // 5. Pose layer: manualBoneOffsets (under identity.pose) and pose drivers
      if (hasLayer('pose')) {
        resetObjectFromDefaults(state.drivers, defaults.drivers);
        if (identity.drivers && typeof identity.drivers === 'object' && state.drivers) {
          Object.keys(identity.drivers).forEach(function (k) {
            if (k in state.drivers) state.drivers[k] = identity.drivers[k];
          });
        }
        var incomingPose = (identity.pose && typeof identity.pose === 'object' && !Array.isArray(identity.pose))
          ? identity.pose
          : null;
        var incomingOffsets = incomingPose && incomingPose.manualBoneOffsets;
        resetBoneOffsets(state.manualBoneOffsets, incomingOffsets);
        if (incomingPose) {
          var meta = cloneJson(incomingPose);
          delete meta.manualBoneOffsets;
          storedPoseMeta = Object.keys(meta).length ? meta : null;
        } else {
          storedPoseMeta = null;
        }
      }

      // 6. Colors layer: all 6 material colors (primary, secondary, accent, glow, claws, finish)
      if (hasLayer('colors')) {
        resetObjectFromDefaults(state.colors, defaults.colors);
        if (record.materials && record.materials.colors && typeof record.materials.colors === 'object' && state.colors) {
          Object.keys(record.materials.colors).forEach(function (k) {
            if (k in state.colors || COLOR_KEYS.indexOf(k) >= 0) {
              state.colors[k] = record.materials.colors[k];
            }
          });
        }
      }

      if (typeof opts.onAfterApply === 'function') {
        opts.onAfterApply(record, { layers: layers, fullImport: fullImport, warnings: lastImportWarnings.slice() });
      }
      return record;
    }

    function computeImportDiff(record, selectedLayers) {
      var layers = normalizeLayers(selectedLayers);
      var current = buildRecord();
      var warnings = inspectImportWarnings(record);
      var spMap = opts.speciesPresets || {};
      var incomingIdentity = (record && record.identity) || {};
      var currentIdentity = current.identity || {};
      var incomingSliders = (record && record.sliders) || {};
      var currentSliders = current.sliders || {};

      var layerDetails = {};

      // Species diff
      var incSpecies = extractRecordSpecies(record, spMap)
        || (record.species_preset && (record.species_preset.preset_id || record.species_preset.species))
        || defaults.activeSpecies;
      var curSpecies = state.activeSpecies || defaults.activeSpecies;
      var incFur = (record.fur && record.fur.profile) || 'none';
      var curFur = (storedFur && storedFur.profile) || 'none';
      layerDetails.species = {
        changed: incSpecies !== curSpecies || incFur !== curFur ||
          JSON.stringify(record.species_preset && record.species_preset.export_scale) !== JSON.stringify(state.exportScale),
        summary: curSpecies + ' → ' + incSpecies + (incFur !== 'none' ? ' (fur: ' + incFur + ')' : '')
      };

      // Body diff
      var bodyCount = 0;
      Object.keys(incomingSliders).forEach(function (k) {
        if (k.indexOf('head.') !== 0 && currentSliders[k] !== incomingSliders[k]) bodyCount++;
      });
      var incBaseBody = incomingIdentity.base_body || defaults.baseBody;
      if (incBaseBody !== state.baseBody) bodyCount++;
      layerDetails.body = {
        changed: bodyCount > 0,
        summary: bodyCount + ' body slider/base change(s)'
      };

      // Head diff
      var headCount = 0;
      Object.keys(incomingSliders).forEach(function (k) {
        if (k.indexOf('head.') === 0 && currentSliders[k] !== incomingSliders[k]) headCount++;
      });
      if (JSON.stringify(incomingIdentity.head_shape || DEFAULT_HEAD_SHAPE) !== JSON.stringify(state.headShape || DEFAULT_HEAD_SHAPE)) {
        headCount++;
      }
      if (record.species_preset && record.species_preset.head_sliders && Object.keys(record.species_preset.head_sliders).length) {
        headCount += Object.keys(record.species_preset.head_sliders).length;
      }
      if (incomingIdentity.head_sculpt && Object.keys(incomingIdentity.head_sculpt).length) {
        headCount++;
      }
      layerDetails.head = {
        changed: headCount > 0,
        summary: headCount + ' head/sculpt change(s)'
      };

      // Pose diff
      var incBones = (incomingIdentity.pose && incomingIdentity.pose.manualBoneOffsets) || {};
      var curBones = serializeBoneOffsets(state.manualBoneOffsets);
      var poseChanges = 0;
      var allBones = {};
      Object.keys(curBones).forEach(function (b) { allBones[b] = true; });
      Object.keys(incBones).forEach(function (b) { allBones[b] = true; });
      Object.keys(allBones).forEach(function (b) {
        if (JSON.stringify(curBones[b] || null) !== JSON.stringify(incBones[b] || null)) poseChanges++;
      });
      var incDrivers = incomingIdentity.drivers || {};
      var curDrivers = currentIdentity.drivers || {};
      Object.keys(incDrivers).forEach(function (d) {
        if (curDrivers[d] !== incDrivers[d]) poseChanges++;
      });
      layerDetails.pose = {
        changed: poseChanges > 0,
        summary: poseChanges + ' bone/driver pose change(s)'
      };

      // Parts diff
      var curParts = state.equipped || {};
      var incPartsMap = {};
      (record.parts || []).forEach(function (p) { if (p && p.slot && p.part) incPartsMap[p.slot] = p.part; });
      var partChanges = 0;
      Object.keys(curParts).forEach(function (slot) {
        var nextPart = incPartsMap[slot] || (defaults.equipped && defaults.equipped[slot]);
        if (nextPart && curParts[slot] !== nextPart) partChanges++;
      });
      layerDetails.parts = {
        changed: partChanges > 0,
        summary: partChanges + ' part slot change(s)'
      };

      // Colors diff
      var incColors = (record.materials && record.materials.colors) || {};
      var curColors = state.colors || {};
      var colorChanges = 0;
      COLOR_KEYS.forEach(function (k) {
        var nextVal = (k in incColors) ? incColors[k] : (defaults.colors && defaults.colors[k]);
        if (nextVal !== undefined && curColors[k] !== nextVal) colorChanges++;
      });
      layerDetails.colors = {
        changed: colorChanges > 0,
        summary: colorChanges + ' color/finish change(s)'
      };

      var summaryLines = layers.map(function (l) {
        return l + ': ' + layerDetails[l].summary;
      });
      return {
        layers: layerDetails,
        selectedLayers: layers,
        warnings: warnings,
        summaryLines: summaryLines
      };
    }

    async function buildShareCode(maxChars) {
      var limit = isFiniteNum(maxChars) && maxChars > 0 ? maxChars : 4096;
      var sc = getShareCode();
      if (!sc || typeof sc.encodeShareCode !== 'function') {
        throw new Error('share-code codec not loaded');
      }
      var coarseSteps = [2e-4, 5e-4, 1e-3, 2e-3, 5e-3, 1e-2, 2e-2, 5e-2, 1e-1];
      var code = await sc.encodeShareCode(buildRecord());
      for (var i = 0; code.length > limit && i < coarseSteps.length; i++) {
        code = await sc.encodeShareCode(buildRecord({ step: coarseSteps[i] }));
      }
      if (code.length > limit) {
        throw new Error('share code exceeds ' + limit + '-character limit');
      }
      return code;
    }

    function parseCharacterJsonText(text) {
      var parsed;
      try {
        parsed = JSON.parse(text);
      } catch (err) {
        throw new Error('invalid JSON file: ' + (err && err.message ? err.message : String(err)));
      }
      if (!parsed || typeof parsed !== 'object' || parsed.format !== 'anthroforge.character') {
        throw new Error('not an AnthroForge .afchar.json character record');
      }
      return parsed;
    }

    async function importJsonFile(file, applyOptions) {
      if (!file) throw new Error('no file selected');
      var text = typeof file.text === 'function'
        ? await file.text()
        : await new Promise(function (resolve, reject) {
            var reader = new FileReader();
            reader.onload = function () { resolve(String(reader.result || '')); };
            reader.onerror = function () { reject(new Error('failed to read file')); };
            reader.readAsText(file);
          });
      var parsed = parseCharacterJsonText(text);
      applyRecord(parsed, applyOptions);
      var toastFn = opts.toast || null;
      var label = parsed.name || file.name || 'character';
      var warnSuffix = lastImportWarnings.length ? ' (' + lastImportWarnings.length + ' warning(s))' : '';
      if (typeof toastFn === 'function') {
        toastFn('✅ Loaded ' + label + warnSuffix);
      }
      return { record: parsed, warnings: lastImportWarnings.slice() };
    }

    function bindImportModal(modalOptions) {
      var mopts = modalOptions || {};
      var doc = mopts.document || global.document;
      if (!doc || typeof doc.getElementById !== 'function') return null;

      var importBtn = doc.getElementById('btn-import-sharecode');
      var importModal = doc.getElementById('af-import-modal');
      var importPreset = doc.getElementById('af-import-preset');
      var importCode = doc.getElementById('af-import-code');
      var importFile = doc.getElementById('af-import-file');
      var importDiff = doc.getElementById('af-import-diff');
      var importWarnings = doc.getElementById('af-import-warnings');
      var importStatus = doc.getElementById('af-import-status');
      var cancelBtn = doc.getElementById('af-import-cancel');
      var goBtn = doc.getElementById('af-import-go');
      var layerAllBtn = doc.getElementById('af-layer-all');
      var layerNoneBtn = doc.getElementById('af-layer-none');
      var toastFn = mopts.toast || opts.toast || null;

      var layerCheckboxes = {};
      IMPORT_LAYERS.forEach(function (l) {
        var cb = doc.getElementById('af-layer-' + l);
        if (cb) layerCheckboxes[l] = cb;
      });
      var pendingFileRecord = null;

      var presetsMod = getPresets();
      if (importPreset && presetsMod && Array.isArray(presetsMod.presets)) {
        presetsMod.presets.forEach(function (p) {
          var o = doc.createElement('option');
          o.value = p.share_code;
          o.textContent = p.name;
          importPreset.appendChild(o);
        });
      }

      function getSelectedLayers() {
        var keys = Object.keys(layerCheckboxes);
        if (!keys.length) return IMPORT_LAYERS.slice();
        return IMPORT_LAYERS.filter(function (l) {
          return layerCheckboxes[l] && layerCheckboxes[l].checked;
        });
      }

      async function resolvePendingRecord() {
        if (pendingFileRecord) return pendingFileRecord;
        var code = ((importCode && importCode.value) || '').trim();
        if (!code && importPreset && importPreset.value) code = importPreset.value;
        if (!code) return null;
        if (code.charAt(0) === '{') {
          return parseCharacterJsonText(code);
        }
        var sc = getShareCode();
        if (!sc || typeof sc.decodeShareCode !== 'function') {
          throw new Error('share-code codec not loaded');
        }
        return await sc.decodeShareCode(code);
      }

      async function updatePreview() {
        if (!importDiff && !importWarnings) return null;
        try {
          var rec = await resolvePendingRecord();
          if (!rec) {
            if (importDiff) importDiff.textContent = 'Select a preset, paste AF1-, or choose .afchar.json to preview layer diff.';
            if (importWarnings) importWarnings.textContent = '';
            return null;
          }
          var selected = getSelectedLayers();
          var diff = computeImportDiff(rec, selected);
          if (importDiff) {
            var header = (rec.name || 'Character') + ' (' + (isFullLayerSet(selected) ? 'full replace' : 'remix: ' + selected.join(', ')) + ')';
            importDiff.textContent = header + '\n' + (diff.summaryLines.length ? diff.summaryLines.join(' · ') : 'No layers selected');
          }
          if (importWarnings) {
            importWarnings.textContent = diff.warnings.length
              ? '⚠️ ' + diff.warnings.join(' | ')
              : '';
          }
          return diff;
        } catch (err) {
          if (importDiff) importDiff.textContent = '⛔ Preview error: ' + (err && err.message ? err.message : String(err));
          if (importWarnings) importWarnings.textContent = '';
          return null;
        }
      }

      async function runImport() {
        try {
          var rec = await resolvePendingRecord();
          if (!rec) throw new Error('paste a share code, pick a preset, or choose a .afchar.json file');
          var selected = getSelectedLayers();
          if (!selected.length) throw new Error('select at least one layer to import');
          applyRecord(rec, { layers: selected });
          var label = rec.name || 'character';
          var modeLabel = isFullLayerSet(selected)
            ? 'full import'
            : 'layers: ' + selected.join(', ');
          if (importStatus) {
            importStatus.textContent = '✅ Imported ' + label +
              ' (' + modeLabel + ') — ' + Object.keys(rec.sliders || {}).length + ' sliders.';
          }
          if (importWarnings && lastImportWarnings.length) {
            importWarnings.textContent = '⚠️ ' + lastImportWarnings.join(' | ');
          }
          if (typeof toastFn === 'function') toastFn('✅ Imported ' + label);
          pendingFileRecord = null;
          if (importModal && importModal.classList) {
            setTimeout(function () { importModal.classList.add('hidden'); }, 900);
          }
          return rec;
        } catch (err) {
          if (importStatus) {
            importStatus.textContent = '⛔ Import failed: ' + (err && err.message ? err.message : String(err));
          }
          return null;
        }
      }

      if (importPreset) {
        importPreset.addEventListener('change', function () {
          pendingFileRecord = null;
          updatePreview();
        });
      }
      if (importCode) {
        importCode.addEventListener('input', function () {
          pendingFileRecord = null;
          updatePreview();
        });
      }
      if (importFile) {
        importFile.addEventListener('change', async function (e) {
          var f = e && e.target && e.target.files && e.target.files[0];
          if (!f) { pendingFileRecord = null; updatePreview(); return; }
          try {
            var text = typeof f.text === 'function' ? await f.text() : '';
            pendingFileRecord = parseCharacterJsonText(text);
            if (importStatus) importStatus.textContent = '📄 Loaded ' + f.name + ' — ready to import.';
            await updatePreview();
          } catch (err) {
            pendingFileRecord = null;
            if (importStatus) importStatus.textContent = '⛔ File error: ' + (err && err.message ? err.message : String(err));
          }
        });
      }
      IMPORT_LAYERS.forEach(function (l) {
        if (layerCheckboxes[l]) {
          layerCheckboxes[l].addEventListener('change', updatePreview);
        }
      });
      if (layerAllBtn) {
        layerAllBtn.addEventListener('click', function () {
          IMPORT_LAYERS.forEach(function (l) { if (layerCheckboxes[l]) layerCheckboxes[l].checked = true; });
          updatePreview();
        });
      }
      if (layerNoneBtn) {
        layerNoneBtn.addEventListener('click', function () {
          IMPORT_LAYERS.forEach(function (l) { if (layerCheckboxes[l]) layerCheckboxes[l].checked = false; });
          updatePreview();
        });
      }

      if (importBtn && importModal) {
        importBtn.addEventListener('click', function () {
          importModal.classList.remove('hidden');
          updatePreview();
        });
        if (cancelBtn) {
          cancelBtn.addEventListener('click', function () { importModal.classList.add('hidden'); });
        }
        if (goBtn) {
          goBtn.addEventListener('click', runImport);
        }
      }

      return {
        runImport: runImport,
        updatePreview: updatePreview,
        getSelectedLayers: getSelectedLayers
      };
    }

    if (opts.exposeGlobal !== false) {
      global.AFBuildRecord = buildRecord;
    }

    return {
      buildRecord: buildRecord,
      applyRecord: applyRecord,
      buildShareCode: buildShareCode,
      computeImportDiff: computeImportDiff,
      inspectImportWarnings: inspectImportWarnings,
      importJsonFile: importJsonFile,
      parseCharacterJsonText: parseCharacterJsonText,
      bindImportModal: bindImportModal,
      getLastImportWarnings: function () { return lastImportWarnings.slice(); },
      getCharacterId: function () { return charId; }
    };
  }

  var api = {
    DEFAULT_HEAD_SHAPE: DEFAULT_HEAD_SHAPE,
    IMPORT_LAYERS: IMPORT_LAYERS,
    createRecordHelper: createRecordHelper
  };
  global.AFRecord = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
