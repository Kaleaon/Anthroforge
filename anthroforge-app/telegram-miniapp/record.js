/* Shared character record builder, applier, import controller, snapshot history,
 * and offline localStorage autosave.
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
  var SAFE_CHAR_ID = /^[A-Za-z0-9_-]+$/;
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
        if (typeof incoming[k] === 'number' && isFinite(incoming[k])) {
          target[k] = incoming[k];
        }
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

  function serializeBonePose(manualBoneOffsets) {
    var pose = {};
    if (!manualBoneOffsets || typeof manualBoneOffsets !== 'object') return pose;
    Object.keys(manualBoneOffsets).sort().forEach(function (bone) {
      var off = manualBoneOffsets[bone];
      if (!off || typeof off !== 'object') return;
      var rx = (typeof off.rx === 'number' && isFinite(off.rx)) ? Number(off.rx.toFixed(3)) : 0;
      var ry = (typeof off.ry === 'number' && isFinite(off.ry)) ? Number(off.ry.toFixed(3)) : 0;
      var rz = (typeof off.rz === 'number' && isFinite(off.rz)) ? Number(off.rz.toFixed(3)) : 0;
      if (rx !== 0 || ry !== 0 || rz !== 0) {
        pose[bone] = { rx: rx, ry: ry, rz: rz };
      }
    });
    return pose;
  }

  function applyBonePose(targetOffsets, incomingPose) {
    if (!targetOffsets || typeof targetOffsets !== 'object') return;
    Object.keys(targetOffsets).forEach(function (bone) {
      targetOffsets[bone] = { rx: 0, ry: 0, rz: 0 };
    });
    if (!incomingPose || typeof incomingPose !== 'object' || Array.isArray(incomingPose)) return;
    Object.keys(incomingPose).forEach(function (bone) {
      var off = incomingPose[bone];
      if (!off || typeof off !== 'object') return;
      var rx = (typeof off.rx === 'number' && isFinite(off.rx)) ? off.rx : 0;
      var ry = (typeof off.ry === 'number' && isFinite(off.ry)) ? off.ry : 0;
      var rz = (typeof off.rz === 'number' && isFinite(off.rz)) ? off.rz : 0;
      targetOffsets[bone] = { rx: rx, ry: ry, rz: rz };
    });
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

    // Capture clean initial defaults from opts.defaults or the initial state shape
    // so importing a new character never leaves stale values from a prior build.
    var initialDefaults = {
      activeSpecies: (opts.defaults && opts.defaults.activeSpecies) || state.activeSpecies || 'fennec',
      baseBody: (opts.defaults && opts.defaults.baseBody) || state.baseBody || 'max',
      equipped: cloneJson((opts.defaults && opts.defaults.equipped) || state.equipped || {}),
      colors: cloneJson((opts.defaults && opts.defaults.colors) || state.colors || {}),
      morphs: cloneJson((opts.defaults && opts.defaults.morphs) || state.morphs || {}),
      bodyslide: cloneJson((opts.defaults && opts.defaults.bodyslide) || state.bodyslide || {}),
      sos: cloneJson((opts.defaults && opts.defaults.sos) || state.sos || {}),
      drivers: cloneJson((opts.defaults && opts.defaults.drivers) || state.drivers || {})
    };
    Object.keys(initialDefaults.bodyslide).forEach(function (k) {
      initialDefaults.bodyslide[k] = 0;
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
    var storedCanonicalParts = [];
    var lastWarnings = [];
    var lastAdultBlockNotice = null;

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
      var sparsePose = serializeBonePose(state.manualBoneOffsets);
      if (Object.keys(sparsePose).length > 0) {
        identity.pose = sparsePose;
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
        var translated = vocab.translateRecord(raw, { adultContentEnabled: hasAdultPelvis });
        translated.warnings.forEach(function (w) { console.warn('[vocabulary]', w); });
        return translated.record;
      }
      return raw;
    }

    function applyRecord(record, applyOpts) {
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

      var aopts = applyOpts || {};
      if (!aopts.skipBeforeHook && typeof opts.onBeforeApply === 'function') {
        opts.onBeforeApply(record);
      }
      if (typeof record.id === 'string' && SAFE_CHAR_ID.test(record.id)) {
        charId = record.id;
      }
      if (typeof record.name === 'string') {
        storedName = record.name;
        if (typeof opts.setName === 'function') opts.setName(record.name);
      } else {
        storedName = '';
        if (typeof opts.setName === 'function') opts.setName('');
      }

      var sliders = record.sliders || {};
      var identity = record.identity || {};
      var recSpecies = (record.species_preset && typeof record.species_preset.preset === 'string' && record.species_preset.preset)
        || (typeof identity.species === 'string' && identity.species)
        || null;

      // 1. Reset active state to clean defaults before restoring incoming fields.
      state.activeSpecies = recSpecies || initialDefaults.activeSpecies;
      state.baseBody = initialDefaults.baseBody;
      resetSection(state.equipped, initialDefaults.equipped);
      resetSection(state.colors, initialDefaults.colors);
      resetSection(state.morphs, initialDefaults.morphs);
      resetSection(state.sos, initialDefaults.sos);
      resetSection(state.drivers, initialDefaults.drivers);
      if (state.bodyslide && typeof state.bodyslide === 'object') {
        Object.keys(state.bodyslide).forEach(function (k) {
          state.bodyslide[k] = 0;
        });
      }
      if (!state.headShape || typeof state.headShape !== 'object' || Array.isArray(state.headShape)) {
        state.headShape = {};
      }
      resetAndApplyHeadShape(state.headShape, identity.head_shape);
      applyBonePose(state.manualBoneOffsets, null);

      // Seed species preset defaults when the record names a known web species preset,
      // then let explicit record fields below override them.
      var speciesMap = opts.speciesPresets || {};
      var presetMeta = recSpecies && speciesMap[recSpecies] ? speciesMap[recSpecies] : null;
      if (presetMeta) {
        if (presetMeta.baseBody && VALID_BASE_BODIES.indexOf(presetMeta.baseBody) >= 0) {
          state.baseBody = presetMeta.baseBody;
        }
        if (presetMeta.equipped) resetSection(state.equipped, presetMeta.equipped);
        if (presetMeta.colors) resetSection(state.colors, presetMeta.colors);
        if (presetMeta.morphs) resetSection(state.morphs, presetMeta.morphs);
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

      // 2. Restore carried web sections (morphs, drivers; sos only when adultContentEnabled).
      var identityPairs = [['morphs', state.morphs], ['drivers', state.drivers]];
      if (adultEnabled) {
        identityPairs.push(['sos', state.sos]);
      }
      identityPairs.forEach(function (pair) {
        var vals = identity[pair[0]];
        var target = pair[1];
        if (vals && typeof vals === 'object' && target && typeof target === 'object') {
          Object.keys(vals).forEach(function (k) {
            if (k in target && typeof vals[k] === 'number' && isFinite(vals[k])) {
              target[k] = vals[k];
            }
          });
        }
      });

      // 3. Restore canonical sliders + bodyslide inverse mappings.
      var vocab = getVocabulary();
      var core = {};
      var unknownImported = [];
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
        } else if (vocab && typeof vocab.isCanonicalSlider === 'function' && !vocab.isCanonicalSlider(cid)) {
          if (!storedUnmappedSliders) storedUnmappedSliders = {};
          storedUnmappedSliders[cid] = sliders[cid];
          unknownImported.push(cid);
        } else {
          core[cid] = sliders[cid];
        }
      });
      state.coreSliders = core;
      if (unknownImported.length) {
        var warnMsg = 'Quarantined ' + unknownImported.length +
          ' unknown slider(s) under identity.unmapped_sliders: ' + unknownImported.join(', ');
        lastWarnings.push(warnMsg);
        if (!(applyOpts && applyOpts.silentToast) && typeof opts.toast === 'function') {
          opts.toast('⚠️ ' + warnMsg);
        }
      }

      // 4. Restore base body, colors/finish, equipped parts, and bone poses.
      if (identity.base_body && VALID_BASE_BODIES.indexOf(identity.base_body) >= 0) {
        state.baseBody = identity.base_body;
      }

      if (record.materials && record.materials.colors && typeof record.materials.colors === 'object' && state.colors) {
        Object.keys(record.materials.colors).forEach(function (k) {
          if (k in state.colors) state.colors[k] = record.materials.colors[k];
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

      var incomingPose = (identity.pose && typeof identity.pose === 'object')
        ? identity.pose
        : ((identity.manual_bone_offsets && typeof identity.manual_bone_offsets === 'object')
            ? identity.manual_bone_offsets
            : null);
      if (incomingPose) {
        applyBonePose(state.manualBoneOffsets, incomingPose);
      }

      // 5. Unpack head sculpts AFTER record.parts so legacy unscoped keys map to the imported head part.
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
      state.headSculptTiers = { high: {}, base: {} };

      if (!aopts.skipAfterHook && typeof opts.onAfterApply === 'function') {
        opts.onAfterApply(record);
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
        var parsed;
        try {
          parsed = JSON.parse(trimmed);
        } catch (err) {
          throw new Error('invalid .afchar.json: ' + (err && err.message ? err.message : String(err)));
        }
        if (!parsed || parsed.format !== 'anthroforge.character') {
          throw new Error('JSON file is not an AnthroForge .afchar.json character record');
        }
        return parsed;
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

    function bindImportModal(modalOptions) {
      var mopts = modalOptions || {};
      var doc = mopts.document || global.document;
      if (!doc || typeof doc.getElementById !== 'function') return null;

      var importBtn = doc.getElementById('btn-import-sharecode');
      var importModal = doc.getElementById('af-import-modal');
      var importPreset = doc.getElementById('af-import-preset');
      var importCode = doc.getElementById('af-import-code');
      var importFileEl = doc.getElementById('af-import-file');
      var importStatus = doc.getElementById('af-import-status');
      var cancelBtn = doc.getElementById('af-import-cancel');
      var goBtn = doc.getElementById('af-import-go');
      var toastFn = mopts.toast || opts.toast || null;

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
          var raw = ((importCode && importCode.value) || '').trim();
          if (!raw && importPreset && importPreset.value) raw = importPreset.value;
          if (!raw) throw new Error('paste a share code or pick a preset');
          var record = await importText(raw, { silentToast: true });
          return finishSuccess(record);
        } catch (err) {
          if (importStatus) {
            importStatus.textContent = '⛔ Import failed: ' + formatImportError(err);
          }
          return null;
        }
      }

      if (importFileEl) {
        importFileEl.addEventListener('change', async function (e) {
          var f = e && e.target && e.target.files && e.target.files[0];
          if (!f) return;
          try {
            var record = await importFile(f);
            finishSuccess(record);
          } catch (err) {
            if (importStatus) {
              importStatus.textContent = '⛔ Import failed: ' + formatImportError(err);
            }
          } finally {
            try { importFileEl.value = ''; } catch (ignore) {}
          }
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

      return { runImport: runImport, importFile: importFile, openModal: openModal, closeModal: closeModal };
    }

    if (opts.exposeGlobal !== false) {
      global.AFBuildRecord = buildRecord;
    }

    return {
      buildRecord: buildRecord,
      applyRecord: applyRecord,
      parseCharacterText: parseCharacterText,
      importText: importText,
      importFile: importFile,
      bindImportModal: bindImportModal,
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
    SFW_PELVIS_PART: SFW_PELVIS_PART,
    MAX_HISTORY_SNAPSHOTS: MAX_HISTORY_SNAPSHOTS,
    isAdultPelvisPart: isAdultPelvisPart,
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
