/* Shared character record builder, applier, per-layer remix engine,
 * import-modal controller, snapshot history, and offline localStorage autosave.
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
  var VALID_BODY_PLANS = ['plan.biped', 'plan.quadruped_taur', 'plan.quadruped_feral', 'plan.naga'];
  var VALID_LEG_STYLES = ['plantigrade', 'digitigrade'];
  var DEFAULT_PLAN_PARAMS = {
    'plan.foreleg.length': 1.0,
    'plan.hindleg.length': 1.0,
    'serpent.length': 1.0,
    'serpent.girth': 1.0
  };
  var ADULT_PELVIS_PARTS = ['pelvis_canine', 'pelvis_draconic', 'pelvis_equine'];
  var SAFE_CHAR_ID = /^[A-Za-z0-9_-]+$/;
  var IMPORT_LAYERS = ['species', 'body', 'head', 'pose', 'parts', 'colors'];
  var BODY_MORPH_KEYS = ['height', 'torso', 'shoulders', 'limbs', 'tail', 'wings'];
  var HEAD_MORPH_KEYS = ['muzzle', 'ears'];
  var BODY_BODYSLIDE_KEYS = ['samson', 'samuel', 'samael', 'glutes', 'traps'];
  var HEAD_BODYSLIDE_KEYS = ['meaner'];
  var COLOR_KEYS = ['primary', 'secondary', 'accent', 'glow', 'claws', 'finish'];
  var SFW_PELVIS_PART = 'pelvis_smooth';
  var MAX_HISTORY_SNAPSHOTS = 50;

  function isAdultPelvisPart(partId) {
    return typeof partId === 'string' && partId.length > 0 && partId !== SFW_PELVIS_PART;
  }

  function isAdultPartEntry(entry) {
    if (!entry || typeof entry !== 'object') return false;
    if (entry.slot === 'pelvis.genital') return true;
    return entry.slot === 'pelvis' && isAdultPelvisPart(entry.part);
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

  function isCharacterFile(file) {
    if (!file || typeof file.name !== 'string') return false;
    var lower = file.name.toLowerCase();
    return lower.endsWith('.afchar.json') || lower.endsWith('.json') || file.type === 'application/json';
  }

  function readFileAsText(file) {
    if (file && typeof file.text === 'function') {
      return file.text();
    }
    return new Promise(function (resolve, reject) {
      if (typeof FileReader === 'undefined') {
        reject(new Error('FileReader unavailable in this environment'));
        return;
      }
      var reader = new FileReader();
      reader.onload = function () { resolve(String(reader.result || '')); };
      reader.onerror = function () { reject(reader.error || new Error('Failed to read file')); };
      reader.readAsText(file);
    });
  }

  function isBoneOffsetEntry(v) {
    return !!v && typeof v === 'object' && !Array.isArray(v) &&
      (isFiniteNum(v.rx) || isFiniteNum(v.ry) || isFiniteNum(v.rz));
  }

  function serializeBonePose(manualBoneOffsets) {
    var pose = {};
    if (!manualBoneOffsets || typeof manualBoneOffsets !== 'object') return pose;
    Object.keys(manualBoneOffsets).sort().forEach(function (bone) {
      var off = manualBoneOffsets[bone];
      if (!off || typeof off !== 'object') return;
      var rx = isFiniteNum(off.rx) ? Number(off.rx.toFixed(3)) : 0;
      var ry = isFiniteNum(off.ry) ? Number(off.ry.toFixed(3)) : 0;
      var rz = isFiniteNum(off.rz) ? Number(off.rz.toFixed(3)) : 0;
      if (rx !== 0 || ry !== 0 || rz !== 0) {
        pose[bone] = { rx: rx, ry: ry, rz: rz };
      }
    });
    return pose;
  }

  function extractPoseBonesAndMeta(incomingPose) {
    var bones = {};
    var meta = {};
    if (!incomingPose || typeof incomingPose !== 'object' || Array.isArray(incomingPose)) {
      return { bones: bones, meta: meta };
    }
    if (incomingPose.manualBoneOffsets && typeof incomingPose.manualBoneOffsets === 'object' && !Array.isArray(incomingPose.manualBoneOffsets)) {
      Object.keys(incomingPose.manualBoneOffsets).forEach(function (bone) {
        var o = incomingPose.manualBoneOffsets[bone];
        if (!o || typeof o !== 'object') return;
        bones[bone] = {
          rx: isFiniteNum(o.rx) ? Number(o.rx) : 0,
          ry: isFiniteNum(o.ry) ? Number(o.ry) : 0,
          rz: isFiniteNum(o.rz) ? Number(o.rz) : 0
        };
      });
    }
    Object.keys(incomingPose).forEach(function (k) {
      if (k === 'manualBoneOffsets') return;
      var v = incomingPose[k];
      if (isBoneOffsetEntry(v)) {
        bones[k] = {
          rx: isFiniteNum(v.rx) ? Number(v.rx) : 0,
          ry: isFiniteNum(v.ry) ? Number(v.ry) : 0,
          rz: isFiniteNum(v.rz) ? Number(v.rz) : 0
        };
      } else {
        meta[k] = cloneJson(v);
      }
    });
    return { bones: bones, meta: meta };
  }

  function applyBonePose(targetOffsets, incomingPose) {
    if (!targetOffsets || typeof targetOffsets !== 'object') return;
    Object.keys(targetOffsets).forEach(function (bone) {
      targetOffsets[bone] = { rx: 0, ry: 0, rz: 0 };
    });
    if (!incomingPose || typeof incomingPose !== 'object' || Array.isArray(incomingPose)) return;
    var extracted = extractPoseBonesAndMeta(incomingPose);
    Object.keys(extracted.bones).forEach(function (bone) {
      targetOffsets[bone] = extracted.bones[bone];
    });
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
    var canonical = resolveCanonicalSpecies(sp, record && record.fur, identity);
    if (canonical) return canonical;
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
    if (typeof state.bodyPlan !== 'string' || VALID_BODY_PLANS.indexOf(state.bodyPlan) < 0) {
      state.bodyPlan = 'plan.biped';
    }
    if (typeof state.legStyle !== 'string' || VALID_LEG_STYLES.indexOf(state.legStyle) < 0) {
      state.legStyle = 'plantigrade';
    }
    if (!state.planParams || typeof state.planParams !== 'object' || Array.isArray(state.planParams)) {
      state.planParams = cloneJson(DEFAULT_PLAN_PARAMS);
    }
    if (!state.planSliders || typeof state.planSliders !== 'object' || Array.isArray(state.planSliders)) {
      state.planSliders = {};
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
    Object.keys(defaults.bodyslide).forEach(function (k) {
      defaults.bodyslide[k] = 0;
    });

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
    var storedPoseMeta = null;
    var lastImportWarnings = [];
    var storedCanonicalParts = [];
    var lastWarnings = [];
    var lastAdultBlockNotice = null;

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

    function resetSection(target, source) {
      if (!target || typeof target !== 'object') return;
      Object.keys(target).forEach(function (k) {
        if (source && k in source) {
          target[k] = source[k];
        }
      });
    }

    function buildRecord(sculptOptions) {
      var adultEnabled = !!(state.adultContentEnabled);
      var equippedPelvis = state.equipped ? state.equipped.pelvis : null;
      var hasAdultPelvis = adultEnabled && isAdultPelvisPart(equippedPelvis);

      var sliders = {};
      // Canonical sliders imported from a preset/code go in first:
      // a bodyslide key below overwrites its canonical twin, because
      // the UI's own sliders are the current truth.
      Object.keys(state.coreSliders || {}).forEach(function (k) { sliders[k] = state.coreSliders[k]; });
      // Active plan-scoped sliders (plan.* / serpent.*) ride as canonical slider keys
      var activePlan = state.bodyPlan || 'plan.biped';
      var planParams = state.planParams || {};
      if (activePlan === 'plan.quadruped_taur' || activePlan === 'plan.quadruped_feral') {
        if (typeof planParams['plan.foreleg.length'] === 'number') sliders['plan.foreleg.length'] = planParams['plan.foreleg.length'];
        if (typeof planParams['plan.hindleg.length'] === 'number') sliders['plan.hindleg.length'] = planParams['plan.hindleg.length'];
      } else if (activePlan === 'plan.naga') {
        if (typeof planParams['serpent.length'] === 'number') sliders['serpent.length'] = planParams['serpent.length'];
        if (typeof planParams['serpent.girth'] === 'number') sliders['serpent.girth'] = planParams['serpent.girth'];
      }
      Object.keys(state.morphs || {}).forEach(function (k) { sliders['morph.' + k] = state.morphs[k]; });
      Object.keys(state.bodyslide || {}).forEach(function (k) { sliders['bodyslide.' + k] = state.bodyslide[k]; });
      if (hasAdultPelvis) {
        Object.keys(state.sos || {}).forEach(function (k) { sliders['sos.' + k] = state.sos[k]; });
      }
      Object.keys(state.drivers || {}).forEach(function (k) { sliders['driver.' + k] = state.drivers[k]; });

      var studioLoader = global.AFStudioLoader || null;
      var parts = (studioLoader && typeof studioLoader.serializeEquippedParts === 'function')
        ? studioLoader.serializeEquippedParts().filter(function (entry) {
            return adultEnabled || !isAdultPartEntry(entry);
          })
        : Object.keys(state.equipped || {}).map(function (slot) {
            var partId = state.equipped[slot];
            if (!adultEnabled && slot === 'pelvis' && isAdultPelvisPart(partId)) {
              partId = SFW_PELVIS_PART;
            }
            return { slot: slot, part: partId };
          });
      if (Array.isArray(storedCanonicalParts) && storedCanonicalParts.length) {
        storedCanonicalParts.forEach(function (entry) {
          var alreadyPresent = parts.some(function (p) {
            return p && entry && p.slot === entry.slot && p.part === entry.part;
          });
          if (!alreadyPresent) {
            parts.push(cloneJson(entry));
          }
        });
      }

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
      var sparsePose = serializeBonePose(state.manualBoneOffsets);
      var hasPoseMeta = storedPoseMeta && typeof storedPoseMeta === 'object' && Object.keys(storedPoseMeta).length > 0;
      if (Object.keys(sparsePose).length > 0 || hasPoseMeta) {
        var poseObj = hasPoseMeta ? cloneJson(storedPoseMeta) : {};
        Object.keys(sparsePose).forEach(function (bone) {
          poseObj[bone] = sparsePose[bone];
        });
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
        body_plan: state.bodyPlan || 'plan.biped',
        leg_style: state.legStyle || 'plantigrade',
        base: { body: state.baseBody || 'max', head: 'web_v2' },
        sliders: sliders,
        species_preset: speciesPreset,
        parts: parts,
        fur: cloneJson(storedFur || {}),
        materials: { colors: cloneJson(state.colors || {}) },
        identity: identity
      };
      if (state.planSliders && Object.keys(state.planSliders).length) {
        raw.plan_sliders = cloneJson(state.planSliders);
      }

      var sparseJoints = {};
      if (state.manualBoneOffsets && typeof state.manualBoneOffsets === 'object') {
        Object.keys(state.manualBoneOffsets).forEach(function (bname) {
          var o = state.manualBoneOffsets[bname];
          if (!o || typeof o !== 'object') return;
          var rx = Math.round((Number(o.rx) || 0) * 100) / 100;
          var ry = Math.round((Number(o.ry) || 0) * 100) / 100;
          var rz = Math.round((Number(o.rz) || 0) * 100) / 100;
          if (Math.abs(rx) > 1e-4 || Math.abs(ry) > 1e-4 || Math.abs(rz) > 1e-4) {
            sparseJoints[bname] = [rx, ry, rz];
          }
        });
      }
      var hasStance = typeof state.animMode === 'string' && state.animMode && state.animMode !== 'idle';
      if (hasStance || Object.keys(sparseJoints).length > 0) {
        raw.pose = {
          stance: (typeof state.animMode === 'string' && state.animMode) ? state.animMode : 'idle',
          joints: sparseJoints
        };
      }

      var vocab = getVocabulary();
      if (vocab && typeof vocab.translateRecord === 'function') {
        var translated = vocab.translateRecord(raw, { adultContentEnabled: hasAdultPelvis });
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
      if (!record || typeof record !== 'object' || record.format !== 'anthroforge.character') {
        throw new Error('not an AnthroForge character record');
      }
      if (record.version !== undefined && record.version !== 1) {
        throw new Error('unsupported character record version: ' + record.version);
      }
      lastWarnings = [];
      var adultEnabled = !!(state.adultContentEnabled);
      var blockedAdultParts = [];
      lastAdultBlockNotice = null;

      var aopts = applyOptions || {};
      var layers = normalizeLayers(aopts.layers);
      if (layers.length === 0) {
        throw new Error('select at least one layer to import');
      }
      if (!aopts.skipBeforeHook && typeof opts.onBeforeApply === 'function') {
        opts.onBeforeApply(record);
      }
      var fullImport = isFullLayerSet(layers);
      var hasLayer = function (name) { return layers.indexOf(name) >= 0; };

      lastImportWarnings = inspectImportWarnings(record);

      if (hasLayer('body')) {
        state.bodyPlan = (typeof record.body_plan === 'string' && VALID_BODY_PLANS.indexOf(record.body_plan) >= 0)
          ? record.body_plan
          : 'plan.biped';
        state.legStyle = (typeof record.leg_style === 'string' && VALID_LEG_STYLES.indexOf(record.leg_style) >= 0)
          ? record.leg_style
          : 'plantigrade';
        state.planSliders = (record.plan_sliders && typeof record.plan_sliders === 'object' && !Array.isArray(record.plan_sliders))
          ? cloneJson(record.plan_sliders)
          : {};
        state.planParams = cloneJson(DEFAULT_PLAN_PARAMS);
      }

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

      var presetMeta = null;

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
        presetMeta = speciesMap[state.activeSpecies] || null;
      }

      // 2. Parts layer: equipped slots (applied before headSculpt so unscoped sculpt keys resolve against equipped.head)
      if (hasLayer('parts')) {
        resetObjectFromDefaults(state.equipped, defaults.equipped);
        if (presetMeta && presetMeta.equipped && state.equipped) {
          Object.keys(presetMeta.equipped).forEach(function (slot) {
            if (slot in state.equipped) state.equipped[slot] = presetMeta.equipped[slot];
          });
        }
        var studioLoader = global.AFStudioLoader || null;
        if (identity.equipped && typeof identity.equipped === 'object' && !Array.isArray(identity.equipped) && state.equipped) {
          Object.keys(identity.equipped).forEach(function (slot) {
            if (slot in state.equipped && typeof identity.equipped[slot] === 'string' && identity.equipped[slot]) {
              var pid = identity.equipped[slot];
              var isAdultSlotPart = (slot === 'pelvis' && isAdultPelvisPart(pid))
                || (studioLoader && typeof studioLoader.isPartAdultOnly === 'function' && studioLoader.isPartAdultOnly(pid));
              if (!adultEnabled && isAdultSlotPart) {
                blockedAdultParts.push(pid);
                state.equipped[slot] = SFW_PELVIS_PART;
              } else {
                state.equipped[slot] = pid;
              }
            }
          });
        }
        storedCanonicalParts = [];
        (record.parts || []).forEach(function (entry) {
          if (!entry || typeof entry !== 'object') return;
          var isWebSlot = vocab && typeof vocab.isWebEquippedSlot === 'function'
            ? vocab.isWebEquippedSlot(entry.slot)
            : (state.equipped && entry.slot in state.equipped);
          if (!isWebSlot) {
            storedCanonicalParts.push(cloneJson(entry));
          }
        });
        if (studioLoader && typeof studioLoader.restoreEquippedParts === 'function') {
          (record.parts || []).forEach(function (entry) {
            if (!entry || !entry.slot || !entry.part) return;
            if (!adultEnabled && (isAdultPartEntry(entry) || (typeof studioLoader.isPartAdultOnly === 'function' && studioLoader.isPartAdultOnly(entry.part)))) {
              blockedAdultParts.push(entry.part);
            }
          });
          studioLoader.restoreEquippedParts(record);
          if (!adultEnabled) {
            state.adultContentEnabled = false;
          }
        } else {
          (record.parts || []).forEach(function (entry) {
            if (!entry || !entry.slot || !entry.part) return;
            if (!adultEnabled && (isAdultPartEntry(entry) || (studioLoader && typeof studioLoader.isPartAdultOnly === 'function' && studioLoader.isPartAdultOnly(entry.part)))) {
              blockedAdultParts.push(entry.part);
              if (state.equipped && 'pelvis' in state.equipped) {
                state.equipped.pelvis = SFW_PELVIS_PART;
              }
              return;
            }
            if (state.equipped && entry.slot in state.equipped) {
              state.equipped[entry.slot] = entry.part;
            }
          });
        }
        if (!adultEnabled && state.equipped && 'pelvis' in state.equipped && isAdultPelvisPart(state.equipped.pelvis)) {
          state.equipped.pelvis = SFW_PELVIS_PART;
        }
        if (blockedAdultParts.length > 0) {
          lastAdultBlockNotice = '🛡️ SFW mode blocked adult anatomy (' + blockedAdultParts.join(', ') +
            '); smooth pelvis equipped. Enable Adult Anatomy preference to view.';
        }
      }

      // 3. Body layer: baseBody, body morphs, body bodyslide, sos, body.* coreSliders
      if (hasLayer('body')) {
        state.baseBody = (identity.base_body && VALID_BASE_BODIES.indexOf(identity.base_body) >= 0)
          ? identity.base_body
          : ((presetMeta && VALID_BASE_BODIES.indexOf(presetMeta.baseBody) >= 0)
              ? presetMeta.baseBody
              : defaults.baseBody);

        resetObjectFromDefaults(state.morphs, defaults.morphs, BODY_MORPH_KEYS);
        if (presetMeta && presetMeta.morphs && state.morphs) {
          BODY_MORPH_KEYS.forEach(function (k) {
            if (typeof presetMeta.morphs[k] === 'number') state.morphs[k] = presetMeta.morphs[k];
          });
        }
        if (identity.morphs && typeof identity.morphs === 'object' && state.morphs) {
          BODY_MORPH_KEYS.forEach(function (k) {
            if (k in identity.morphs && k in state.morphs) state.morphs[k] = identity.morphs[k];
          });
        }

        if (
          hasLayer('species') &&
          record.species_preset &&
          typeof record.species_preset.export_scale === 'number' &&
          isFinite(record.species_preset.export_scale) &&
          state.morphs &&
          'height' in state.morphs &&
          !(identity.morphs && typeof identity.morphs.height === 'number')
        ) {
          state.morphs.height = Math.min(1.85, Math.max(0.75, record.species_preset.export_scale));
        }

        resetObjectFromDefaults(state.sos, defaults.sos);
        if (adultEnabled && identity.sos && typeof identity.sos === 'object' && state.sos) {
          Object.keys(identity.sos).forEach(function (k) {
            if (k in state.sos && isFiniteNum(identity.sos[k])) state.sos[k] = identity.sos[k];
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
        if (!identity.head_shape) {
          if (record.species_preset && record.species_preset.head_sliders) {
            applyCanonicalHeadSliders(state.headShape, record.species_preset.head_sliders);
          }
          applyCanonicalHeadSliders(state.headShape, sliders);
        }

        resetObjectFromDefaults(state.morphs, defaults.morphs, HEAD_MORPH_KEYS);
        if (presetMeta && presetMeta.morphs && state.morphs) {
          HEAD_MORPH_KEYS.forEach(function (k) {
            if (typeof presetMeta.morphs[k] === 'number') state.morphs[k] = presetMeta.morphs[k];
          });
        }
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
        var unknownImported = [];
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
          } else if (cid in DEFAULT_PLAN_PARAMS) {
            if (!state.planParams || typeof state.planParams !== 'object') {
              state.planParams = cloneJson(DEFAULT_PLAN_PARAMS);
            }
            state.planParams[cid] = sliders[cid];
            nextCore[cid] = sliders[cid];
          } else if (vocab && typeof vocab.isCanonicalSlider === 'function' && !vocab.isCanonicalSlider(cid)) {
            if (!storedUnmappedSliders) storedUnmappedSliders = {};
            storedUnmappedSliders[cid] = sliders[cid];
            unknownImported.push(cid);
          } else {
            nextCore[cid] = sliders[cid];
          }
        });
        state.coreSliders = nextCore;
        if (unknownImported.length) {
          var warnMsg = 'Quarantined ' + unknownImported.length +
            ' unknown slider(s) under identity.unmapped_sliders: ' + unknownImported.join(', ');
          lastWarnings.push(warnMsg);
          lastImportWarnings.push(warnMsg);
          if (!(aopts && aopts.silentToast) && typeof opts.toast === 'function') {
            opts.toast('⚠️ ' + warnMsg);
          }
        }
      }
      if (state.adultContentEnabled === false && state.equipped && isAdultPelvisPart(state.equipped.pelvis)) {
        state.equipped.pelvis = 'pelvis_smooth';
      }

      // 5. Pose layer: manualBoneOffsets (under identity.pose or legacy identity.manual_bone_offsets) and pose drivers
      if (hasLayer('pose')) {
        resetObjectFromDefaults(state.drivers, defaults.drivers);
        if (identity.drivers && typeof identity.drivers === 'object' && state.drivers) {
          Object.keys(identity.drivers).forEach(function (k) {
            if (k in state.drivers && isFiniteNum(identity.drivers[k])) state.drivers[k] = identity.drivers[k];
          });
        }
        var incomingPose = (identity.pose && typeof identity.pose === 'object' && !Array.isArray(identity.pose))
          ? identity.pose
          : ((identity.manual_bone_offsets && typeof identity.manual_bone_offsets === 'object' && !Array.isArray(identity.manual_bone_offsets))
              ? identity.manual_bone_offsets
              : null);
        applyBonePose(state.manualBoneOffsets, incomingPose);
        if (incomingPose) {
          var poseExtracted = extractPoseBonesAndMeta(incomingPose);
          storedPoseMeta = Object.keys(poseExtracted.meta).length ? poseExtracted.meta : null;
        } else {
          storedPoseMeta = null;
        }
      }

      // 6. Colors layer: all 6 material colors (primary, secondary, accent, glow, claws, finish)
      if (hasLayer('colors')) {
        resetObjectFromDefaults(state.colors, defaults.colors);
        if (presetMeta && presetMeta.colors && state.colors) {
          Object.keys(presetMeta.colors).forEach(function (k) {
            if (k in state.colors) state.colors[k] = presetMeta.colors[k];
          });
        }
        var bundle = getLibraryBundle();
        if (hasLayer('species') && storedFur.profile && bundle && bundle.fur_profiles && bundle.fur_profiles[storedFur.profile] && state.colors) {
          var fp = bundle.fur_profiles[storedFur.profile];
          if (fp.primary && 'primary' in state.colors) state.colors.primary = fp.primary;
          if (fp.secondary && 'secondary' in state.colors) state.colors.secondary = fp.secondary;
          if (fp.accent && 'accent' in state.colors) state.colors.accent = fp.accent;
          if ('finish' in state.colors) state.colors.finish = 'fur';
        }
        if (record.materials && record.materials.colors && typeof record.materials.colors === 'object' && state.colors) {
          Object.keys(record.materials.colors).forEach(function (k) {
            if (k in state.colors || COLOR_KEYS.indexOf(k) >= 0) {
              state.colors[k] = record.materials.colors[k];
            }
          });
        }
      }
      state.headSculptTiers = { high: {}, base: {} };

      if (record.pose && typeof record.pose === 'object' && !Array.isArray(record.pose)) {
        if (typeof record.pose.stance === 'string' && record.pose.stance) {
          state.animMode = record.pose.stance;
        }
        if (record.pose.joints && typeof record.pose.joints === 'object' && !Array.isArray(record.pose.joints)) {
          if (!state.manualBoneOffsets || typeof state.manualBoneOffsets !== 'object') {
            state.manualBoneOffsets = {};
          }
          Object.keys(record.pose.joints).forEach(function (bname) {
            var vec = record.pose.joints[bname];
            if (Array.isArray(vec) && vec.length === 3) {
              state.manualBoneOffsets[bname] = {
                rx: Number(vec[0]) || 0,
                ry: Number(vec[1]) || 0,
                rz: Number(vec[2]) || 0
              };
            }
          });
        }
      }

      if (!aopts.skipAfterHook && typeof opts.onAfterApply === 'function') {
        opts.onAfterApply(record, { layers: layers, fullImport: fullImport, warnings: lastImportWarnings.slice() });
      }
      if (blockedAdultParts.length > 0) {
        if (typeof opts.onAdultPartBlocked === 'function') {
          opts.onAdultPartBlocked(blockedAdultParts, lastAdultBlockNotice);
        } else if (typeof opts.toast === 'function') {
          opts.toast(lastAdultBlockNotice);
        }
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
      var incBones = extractPoseBonesAndMeta(incomingIdentity.pose || incomingIdentity.manual_bone_offsets).bones;
      var curBones = serializeBonePose(state.manualBoneOffsets);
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

    function formatImportError(err) {
      var raw = (err && err.message ? String(err.message) : String(err || '')).trim();
      var lower = raw.toLowerCase();
      if (!raw || lower.indexOf('paste a share code or pick a preset') >= 0 || lower.indexOf('paste an af1- share code') >= 0) {
        return 'Paste an AF1- share code, .afchar.json text, or choose a preset from the list above.';
      }
      if (lower.indexOf('4194304-byte limit') >= 0 || lower.indexOf('expands beyond') >= 0) {
        return 'This share code expands past the 4 MiB (4194304-byte limit) safety cap and was blocked.';
      }
      if (lower.indexOf('size limit') >= 0) {
        return 'This share code exceeds the 1,000,000-character safety limit and was blocked.';
      }
      if (lower.indexOf("must start with 'af1-'") >= 0) {
        return 'Share codes must start with "AF1-". Check that you copied the full code.';
      }
      if (lower.indexOf('empty payload') >= 0) {
        return 'This share code is incomplete. Copy the full AF1- code and try again.';
      }
      if (lower.indexOf('base64url') >= 0) {
        return 'This share code contains invalid characters. Re-copy it without extra text or line breaks.';
      }
      if (lower.indexOf('checksum') >= 0 || lower.indexOf('too short') >= 0) {
        return 'This share code appears damaged or cut off. Ask the sender to copy it again.';
      }
      if (lower.indexOf('does not decompress') >= 0) {
        return 'Could not unpack this share code. Check that it was copied completely.';
      }
      if (lower.indexOf('not valid json') >= 0 || lower.indexOf('not an anthroforge character record') >= 0 || lower.indexOf('invalid .afchar.json') >= 0 || lower.indexOf('not an anthroforge .afchar.json') >= 0) {
        return 'This code does not contain a valid AnthroForge character. Check the code or pick a preset.';
      }
      return raw;
    }

    async function parseCharacterText(text) {
      if (typeof text !== 'string') throw new Error('character input must be text');
      var trimmed = text.trim();
      if (!trimmed) throw new Error('paste an AF1- share code, .afchar.json text, or pick a preset');
      if (trimmed.charAt(0) === '{') {
        return parseCharacterJsonText(trimmed);
      }
      var sc = getShareCode();
      if (!sc || typeof sc.decodeShareCode !== 'function') {
        throw new Error('share-code codec not loaded');
      }
      return await sc.decodeShareCode(trimmed);
    }

    async function importText(text, applyOpts) {
      var record = await parseCharacterText(text);
      return applyRecord(record, applyOpts);
    }

    async function importFile(file, applyOpts) {
      if (!file) throw new Error('no file provided');
      var text = await readFileAsText(file);
      return await importText(text, applyOpts);
    }

    async function importJsonFile(file, applyOptions) {
      if (!file) throw new Error('no file selected');
      var text = await readFileAsText(file);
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
      var importFileEl = doc.getElementById('af-import-file');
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
      var lastFocusedElement = null;
      var autoCloseTimer = null;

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
        return await parseCharacterText(code);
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

      function isModalOpen() {
        if (!importModal || !importModal.classList) return false;
        if (typeof importModal.classList.contains === 'function') {
          return !importModal.classList.contains('hidden');
        }
        if (importModal.classList.classes && typeof importModal.classList.classes.has === 'function') {
          return !importModal.classList.classes.has('hidden');
        }
        return false;
      }

      function getFocusableElements() {
        if (!importModal || typeof importModal.querySelectorAll !== 'function') return [];
        var nodes = importModal.querySelectorAll(
          'button:not([disabled]), select:not([disabled]), textarea:not([disabled]), input:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])'
        );
        return Array.prototype.slice.call(nodes || []);
      }

      function openModal() {
        if (!importModal) return;
        if (autoCloseTimer) {
          clearTimeout(autoCloseTimer);
          autoCloseTimer = null;
        }
        lastFocusedElement = doc.activeElement || importBtn || null;
        if (importStatus) importStatus.textContent = '';
        if (importModal.classList) importModal.classList.remove('hidden');
        var focusTarget = importPreset || importCode || getFocusableElements()[0];
        if (focusTarget && typeof focusTarget.focus === 'function') {
          focusTarget.focus();
        }
        updatePreview();
      }

      function closeModal() {
        if (!importModal) return;
        if (autoCloseTimer) {
          clearTimeout(autoCloseTimer);
          autoCloseTimer = null;
        }
        if (importModal.classList) importModal.classList.add('hidden');
        if (importStatus) importStatus.textContent = '';
        var restoreTarget = lastFocusedElement || importBtn;
        lastFocusedElement = null;
        if (restoreTarget && typeof restoreTarget.focus === 'function') {
          restoreTarget.focus();
        }
      }

      if (importPreset && typeof importPreset.addEventListener === 'function') {
        importPreset.addEventListener('change', function () {
          if (importPreset.value) {
            if (importCode) importCode.value = '';
            if (importStatus) importStatus.textContent = '';
          }
        });
      }

      if (importCode && typeof importCode.addEventListener === 'function') {
        importCode.addEventListener('input', function () {
          if ((importCode.value || '').trim() && importPreset) {
            importPreset.value = '';
          }
        });
      }

      function finishSuccess(record) {
        var label = record.name || 'character';
        var warnings = lastWarnings.slice();
        if (warnings.length) {
          var suffix = lastAdultBlockNotice ? ' (' + lastAdultBlockNotice + ')' : '';
          if (importStatus) {
            importStatus.textContent = '⚠️ Imported ' + label + ' with warning: ' + warnings.join('; ') + suffix;
          }
          if (typeof toastFn === 'function') toastFn('⚠️ Imported ' + label + ' — ' + warnings[0]);
        } else if (lastAdultBlockNotice) {
          if (importStatus) {
            importStatus.textContent = '✅ Imported ' + label + ' — ' + lastAdultBlockNotice;
          }
          if (typeof toastFn === 'function') toastFn(lastAdultBlockNotice);
        } else {
          if (importStatus) {
            importStatus.textContent = '✅ Imported ' + label +
              ' — ' + Object.keys(record.sliders || {}).length + ' sliders.';
          }
          if (typeof toastFn === 'function') toastFn('✅ Imported ' + label);
        }
        if (importModal && importModal.classList) {
          if (autoCloseTimer) clearTimeout(autoCloseTimer);
          autoCloseTimer = setTimeout(function () {
            autoCloseTimer = null;
            closeModal();
          }, 900);
        }
        return record;
      }


      async function runImport() {
        try {
          var rec = await resolvePendingRecord();
          if (!rec) throw new Error('paste a share code, pick a preset, or choose a .afchar.json file');
          var selected = getSelectedLayers();
          if (!selected.length) throw new Error('select at least one layer to import');
          applyRecord(rec, { layers: selected, silentToast: true });
          var label = rec.name || 'character';
          var modeLabel = isFullLayerSet(selected)
            ? 'full import'
            : 'layers: ' + selected.join(', ');
          var warnings = lastWarnings.slice();
          if (warnings.length) {
            var suffix = lastAdultBlockNotice ? ' (' + lastAdultBlockNotice + ')' : '';
            if (importStatus) {
              importStatus.textContent = '⚠️ Imported ' + label + ' with warning: ' + warnings.join('; ') + suffix;
            }
            if (typeof toastFn === 'function') toastFn('⚠️ Imported ' + label + ' — ' + warnings[0]);
          } else if (lastAdultBlockNotice) {
            if (importStatus) {
              importStatus.textContent = '✅ Imported ' + label + ' (' + modeLabel + ') — ' + lastAdultBlockNotice;
            }
            if (typeof toastFn === 'function') toastFn(lastAdultBlockNotice);
          } else {
            if (importStatus) {
              importStatus.textContent = '✅ Imported ' + label + ' (' + modeLabel + ') — ' + Object.keys(rec.sliders || {}).length + ' sliders.';
            }
            if (typeof toastFn === 'function') toastFn('✅ Imported ' + label);
          }
          if (importWarnings && lastImportWarnings.length) {
            importWarnings.textContent = '⚠️ ' + lastImportWarnings.join(' | ');
          }
          pendingFileRecord = null;
          if (importModal && importModal.classList) {
            if (autoCloseTimer) clearTimeout(autoCloseTimer);
            autoCloseTimer = setTimeout(function () {
              autoCloseTimer = null;
              closeModal();
            }, 900);
          }
          return rec;
        } catch (err) {
          if (importStatus) {
            importStatus.textContent = '⛔ Import failed: ' + formatImportError(err);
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
      if (importFileEl) {
        importFileEl.addEventListener('change', async function (e) {
          var f = e && e.target && e.target.files && e.target.files[0];
          if (!f) { pendingFileRecord = null; updatePreview(); return; }
          try {
            var text = await readFileAsText(f);
            pendingFileRecord = await parseCharacterText(text);
            if (importStatus) importStatus.textContent = '📄 Loaded ' + f.name + ' — ready to import.';
            await updatePreview();
          } catch (err) {
            pendingFileRecord = null;
            if (importStatus) {
              importStatus.textContent = '⛔ Import failed: ' + formatImportError(err);
            }
          } finally {
            try { importFileEl.value = ''; } catch (ignore) {}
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
        importBtn.addEventListener('click', openModal);
        if (cancelBtn) {
          cancelBtn.addEventListener('click', closeModal);
        }
        if (goBtn) {
          goBtn.addEventListener('click', runImport);
        }
        if (typeof importModal.addEventListener === 'function') {
          importModal.addEventListener('click', function (e) {
            if (e && e.target === importModal) closeModal();
          });
        }
        var keydownTarget = (doc && typeof doc.addEventListener === 'function')
          ? doc
          : (typeof importModal.addEventListener === 'function' ? importModal : null);
        if (keydownTarget) {
          keydownTarget.addEventListener('keydown', function (e) {
            if (!e || !isModalOpen()) return;
            if (e.key === 'Escape') {
              if (typeof e.preventDefault === 'function') e.preventDefault();
              closeModal();
              return;
            }
            if (e.key === 'Tab') {
              var focusables = getFocusableElements();
              if (!focusables.length) return;
              var first = focusables[0];
              var last = focusables[focusables.length - 1];
              if (e.shiftKey) {
                if (doc.activeElement === first || focusables.indexOf(doc.activeElement) < 0) {
                  if (typeof e.preventDefault === 'function') e.preventDefault();
                  if (typeof last.focus === 'function') last.focus();
                }
              } else if (doc.activeElement === last || focusables.indexOf(doc.activeElement) < 0) {
                if (typeof e.preventDefault === 'function') e.preventDefault();
                if (typeof first.focus === 'function') first.focus();
              }
            }
          });
        }
      }

      return {
        runImport: runImport,
        importFile: importFile,
        updatePreview: updatePreview,
        getSelectedLayers: getSelectedLayers,
        openModal: openModal,
        closeModal: closeModal
      };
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
      buildShareCode: buildShareCode,
      computeImportDiff: computeImportDiff,
      inspectImportWarnings: inspectImportWarnings,
      importJsonFile: importJsonFile,
      parseCharacterJsonText: parseCharacterJsonText,
      parseCharacterText: parseCharacterText,
      importText: importText,
      importFile: importFile,
      bindImportModal: bindImportModal,
      bindCanonicalPresetSelector: bindCanonicalPresetSelector,
      getLastImportWarnings: function () { return lastImportWarnings.slice(); },
      getCharacterId: function () { return charId; },
      getLastWarnings: function () { return lastWarnings.slice(); },
      getLastAdultBlockNotice: function () { return lastAdultBlockNotice; },
      setCharacterId: function (id) {
        if (typeof id === 'string' && SAFE_CHAR_ID.test(id)) charId = id;
      }
    };
  }

  // ---------------------------------------------------------------------------
  // Bounded Snapshot Undo / Redo History Controller (cap: 50 snapshots)
  // ---------------------------------------------------------------------------
  function createHistoryController(options) {
    var opts = options || {};
    var state = opts.state;
    if (!state || typeof state !== 'object') {
      throw new Error('AFRecord.createHistoryController requires a state object');
    }
    var maxSnapshots = (typeof opts.maxSnapshots === 'number' && opts.maxSnapshots > 0)
      ? Math.floor(opts.maxSnapshots)
      : MAX_HISTORY_SNAPSHOTS;
    var undoStack = [];
    var redoStack = [];
    var pendingGestureSnap = null;
    var pendingGestureLabel = '';
    var gestureTimer = null;
    var isRestoring = false;

    function captureSnapshot() {
      var snap = {
        activeSpecies: state.activeSpecies || 'fennec',
        baseBody: state.baseBody || 'max',
        characterName: typeof opts.getName === 'function' ? opts.getName() : (state.characterName || ''),
        characterId: typeof opts.getCharacterId === 'function' ? opts.getCharacterId() : null,
        equipped: cloneJson(state.equipped || {}),
        colors: cloneJson(state.colors || {}),
        morphs: cloneJson(state.morphs || {}),
        headShape: cloneJson(state.headShape || DEFAULT_HEAD_SHAPE),
        headSculpt: cloneJson(state.headSculpt || {}),
        bodyslide: cloneJson(state.bodyslide || {}),
        sos: cloneJson(state.sos || {}),
        drivers: cloneJson(state.drivers || {}),
        coreSliders: cloneJson(state.coreSliders || {}),
        manualBoneOffsets: cloneJson(state.manualBoneOffsets || {})
      };
      return { data: snap, hash: JSON.stringify(snap) };
    }

    function restoreSnapshot(snap) {
      isRestoring = true;
      try {
        var d = snap.data;
        state.activeSpecies = d.activeSpecies;
        state.baseBody = d.baseBody;
        state.characterName = d.characterName || '';
        if (typeof opts.setName === 'function') opts.setName(state.characterName);
        if (d.characterId && typeof opts.setCharacterId === 'function') opts.setCharacterId(d.characterId);
        state.equipped = cloneJson(d.equipped);
        state.colors = cloneJson(d.colors);
        state.morphs = cloneJson(d.morphs);
        state.headShape = cloneJson(d.headShape);
        state.headSculpt = cloneJson(d.headSculpt);
        state.bodyslide = cloneJson(d.bodyslide);
        state.sos = cloneJson(d.sos);
        state.drivers = cloneJson(d.drivers);
        state.coreSliders = cloneJson(d.coreSliders);
        state.manualBoneOffsets = cloneJson(d.manualBoneOffsets);
        if (typeof opts.onRestore === 'function') opts.onRestore(d);
      } finally {
        isRestoring = false;
      }
    }

    function notifyChange() {
      if (typeof opts.onChange === 'function') {
        opts.onChange({
          canUndo: undoStack.length > 0,
          canRedo: redoStack.length > 0,
          undoCount: undoStack.length,
          redoCount: redoStack.length
        });
      }
    }

    function pushEntry(snap, label) {
      if (undoStack.length > 0 && undoStack[undoStack.length - 1].hash === snap.hash) {
        return false;
      }
      undoStack.push({ data: snap.data, hash: snap.hash, label: label || 'Edit' });
      while (undoStack.length > maxSnapshots) {
        undoStack.shift();
      }
      redoStack.length = 0;
      notifyChange();
      return true;
    }

    function flushGesture() {
      if (gestureTimer !== null) {
        clearTimeout(gestureTimer);
        gestureTimer = null;
      }
      if (pendingGestureSnap) {
        var snap = pendingGestureSnap;
        var label = pendingGestureLabel;
        pendingGestureSnap = null;
        pendingGestureLabel = '';
        var currentHash = captureSnapshot().hash;
        if (currentHash !== snap.hash) {
          pushEntry(snap, label);
        }
      }
    }

    function record(label) {
      if (isRestoring) return false;
      flushGesture();
      return pushEntry(captureSnapshot(), label);
    }

    function scheduleGesture(label, delayMs) {
      if (isRestoring) return;
      if (!pendingGestureSnap) {
        pendingGestureSnap = captureSnapshot();
        pendingGestureLabel = label || 'Slider edit';
      }
      if (gestureTimer !== null) clearTimeout(gestureTimer);
      var wait = (typeof delayMs === 'number' && delayMs >= 0) ? delayMs : 350;
      gestureTimer = setTimeout(function () {
        gestureTimer = null;
        flushGesture();
      }, wait);
    }

    function undo() {
      flushGesture();
      if (!undoStack.length) return false;
      var current = captureSnapshot();
      var prev = undoStack.pop();
      redoStack.push({ data: current.data, hash: current.hash, label: prev.label });
      while (redoStack.length > maxSnapshots) {
        redoStack.shift();
      }
      restoreSnapshot(prev);
      notifyChange();
      if (typeof opts.onUndoToast === 'function') opts.onUndoToast(prev.label);
      return true;
    }

    function redo() {
      flushGesture();
      if (!redoStack.length) return false;
      var current = captureSnapshot();
      var next = redoStack.pop();
      undoStack.push({ data: current.data, hash: current.hash, label: next.label });
      while (undoStack.length > maxSnapshots) {
        undoStack.shift();
      }
      restoreSnapshot(next);
      notifyChange();
      if (typeof opts.onRedoToast === 'function') opts.onRedoToast(next.label);
      return true;
    }

    function bindShortcuts(win) {
      var target = win || global;
      if (!target || typeof target.addEventListener !== 'function') return;
      target.addEventListener('keydown', function (e) {
        if (!e || !(e.ctrlKey || e.metaKey) || e.altKey) return;
        var tag = e.target && e.target.tagName ? String(e.target.tagName).toUpperCase() : '';
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (e.target && e.target.isContentEditable)) {
          return;
        }
        var key = String(e.key || '').toLowerCase();
        if (key === 'z' && !e.shiftKey) {
          if (undoStack.length > 0 || pendingGestureSnap) {
            e.preventDefault();
            undo();
          }
        } else if ((key === 'z' && e.shiftKey) || key === 'y') {
          if (redoStack.length > 0) {
            e.preventDefault();
            redo();
          }
        }
      });
    }

    return {
      record: record,
      scheduleGesture: scheduleGesture,
      flushGesture: flushGesture,
      undo: undo,
      redo: redo,
      bindShortcuts: bindShortcuts,
      canUndo: function () { return undoStack.length > 0 || !!pendingGestureSnap; },
      canRedo: function () { return redoStack.length > 0; },
      getCounts: function () { return { undo: undoStack.length, redo: redoStack.length }; },
      clear: function () {
        if (gestureTimer !== null) { clearTimeout(gestureTimer); gestureTimer = null; }
        pendingGestureSnap = null;
        undoStack.length = 0;
        redoStack.length = 0;
        notifyChange();
      }
    };
  }

  // ---------------------------------------------------------------------------
  // Offline Local Browser Autosave Controller
  // ---------------------------------------------------------------------------
  function createAutosaveController(options) {
    var opts = options || {};
    var storageKey = opts.storageKey || 'anthroforge_autosave_v1';
    var storage = opts.storage || (typeof global.localStorage !== 'undefined' ? global.localStorage : null);
    var delayMs = (typeof opts.delayMs === 'number' && opts.delayMs >= 0) ? opts.delayMs : 450;
    var timer = null;

    function saveNow() {
      if (!storage || typeof opts.buildRecord !== 'function') return false;
      try {
        var rec = opts.buildRecord({ step: 1e-4, maxChars: 1000000 });
        storage.setItem(storageKey, JSON.stringify(rec));
        return true;
      } catch (err) {
        return false;
      }
    }

    function scheduleSave() {
      if (!storage) return;
      if (timer !== null) clearTimeout(timer);
      timer = setTimeout(function () {
        timer = null;
        saveNow();
      }, delayMs);
    }

    function loadDraft() {
      if (!storage) return null;
      try {
        var raw = storage.getItem(storageKey);
        if (!raw) return null;
        var parsed = JSON.parse(raw);
        if (!parsed || parsed.format !== 'anthroforge.character') return null;
        return parsed;
      } catch (err) {
        return null;
      }
    }

    function restoreDraft(applyFn) {
      var draft = loadDraft();
      if (!draft || typeof applyFn !== 'function') return null;
      try {
        return applyFn(draft, { skipBeforeHook: true });
      } catch (err) {
        return null;
      }
    }

    function clearDraft() {
      if (!storage) return;
      try { storage.removeItem(storageKey); } catch (err) {}
    }

    return {
      saveNow: saveNow,
      scheduleSave: scheduleSave,
      loadDraft: loadDraft,
      restoreDraft: restoreDraft,
      clearDraft: clearDraft
    };
  }

  var api = {
    DEFAULT_HEAD_SHAPE: DEFAULT_HEAD_SHAPE,
    ADULT_PELVIS_PARTS: ADULT_PELVIS_PARTS,
    VALID_BODY_PLANS: VALID_BODY_PLANS,
    VALID_LEG_STYLES: VALID_LEG_STYLES,
    DEFAULT_PLAN_PARAMS: DEFAULT_PLAN_PARAMS,
    IMPORT_LAYERS: IMPORT_LAYERS,
    SFW_PELVIS_PART: SFW_PELVIS_PART,
    MAX_HISTORY_SNAPSHOTS: MAX_HISTORY_SNAPSHOTS,
    isAdultPelvisPart: isAdultPelvisPart,
    resolveCanonicalSpecies: resolveCanonicalSpecies,
    isCharacterFile: isCharacterFile,
    serializeBonePose: serializeBonePose,
    applyBonePose: applyBonePose,
    createRecordHelper: createRecordHelper,
    createHistoryController: createHistoryController,
    createAutosaveController: createAutosaveController
  };
  global.AFRecord = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
