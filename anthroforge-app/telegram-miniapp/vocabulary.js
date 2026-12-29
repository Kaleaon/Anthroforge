/* Web <-> Core vocabulary — JS twin of anthroforge-app/core/vocabulary.py.
 *
 * The Babylon web apps speak a rendering vocabulary (morph.* scale
 * factors, bodyslide.* .osd differentials, sos.* rig values,
 * driver.* pose drivers, on web bodies max/maxwell/maxine/bara with
 * head web_v2). The Python Core speaks canonical slider records on
 * af_body_neutral_v1 / af_head_neutral_v2. Only the six bodyslide.*
 * keys have a defensible canonical counterpart (approximate bridges —
 * an .osd differential is not the learned Core field; scale converts
 * the 0-100 web value to the canonical range). The morph, sos and
 * driver prefixes have no canonical counterpart and are carried
 * losslessly under identity (morphs/sos/drivers), where the web UI
 * reads them back on import. Slider ids that are already canonical
 * (body.* / head.*) pass through untouched; only a web-prefixed id
 * the table does not know is preserved under
 * identity.unmapped_sliders, never silently dropped.
 *
 * Single source of truth is core/vocabulary.py; this file must stay
 * in sync with it — tests/test_vocabulary.py parses this table and
 * compares it entry-for-entry with the Python module.
 */
(function (global) {
  'use strict';

  var AF_VOCABULARY = {
    "version": 1,
    "base_body_map": {
      "max": "af_body_neutral_v1",
      "maxwell": "af_body_neutral_v1",
      "maxine": "af_body_neutral_v1",
      "bara": "af_body_neutral_v1"
    },
    "head_map": {
      "web_v2": "af_head_neutral_v2"
    },
    "body_plan_map": {
      "biped": "plan.biped",
      "plan.biped": "plan.biped",
      "taur": "plan.quadruped_taur",
      "centaur": "plan.quadruped_taur",
      "quadruped_taur": "plan.quadruped_taur",
      "plan.quadruped_taur": "plan.quadruped_taur",
      "feral": "plan.quadruped_feral",
      "quadruped_feral": "plan.quadruped_feral",
      "plan.quadruped_feral": "plan.quadruped_feral",
      "naga": "plan.naga",
      "serpent": "plan.naga",
      "plan.naga": "plan.naga"
    },
    "leg_style_map": {
      "plantigrade": "plantigrade",
      "digitigrade": "digitigrade"
    },
    "slider_map": {
      "bodyslide.samson": ["body.build.muscle", 0.01],
      "bodyslide.samuel": ["body.belly.protrusion", 0.01],
      "bodyslide.samael": ["body.himbo.lean", 0.01],
      "bodyslide.glutes": ["body.himbo.legs_glutes", 0.01],
      "bodyslide.traps": ["body.himbo.arms_traps", 0.01],
      "bodyslide.meaner": ["head.brow.projection", 1.5]
    },
    "slider_bounds": {
      "bodyslide.samson": {
        "min": 0,
        "max": 100,
        "safe_min": 0,
        "safe_max": 100,
        "canonical_min": 0,
        "canonical_max": 1,
        "canonical_safe_min": 0,
        "canonical_safe_max": 1
      },
      "bodyslide.samuel": {
        "min": -100,
        "max": 200,
        "safe_min": 0,
        "safe_max": 200,
        "canonical_min": 0,
        "canonical_max": 2,
        "canonical_safe_min": 0,
        "canonical_safe_max": 2
      },
      "bodyslide.samael": {
        "min": -100,
        "max": 100,
        "safe_min": -100,
        "safe_max": 100,
        "canonical_min": -1,
        "canonical_max": 1,
        "canonical_safe_min": -1,
        "canonical_safe_max": 1
      },
      "bodyslide.glutes": {
        "min": 0,
        "max": 100,
        "safe_min": 0,
        "safe_max": 100,
        "canonical_min": 0,
        "canonical_max": 1,
        "canonical_safe_min": 0,
        "canonical_safe_max": 1
      },
      "bodyslide.traps": {
        "min": 0,
        "max": 100,
        "safe_min": 0,
        "safe_max": 100,
        "canonical_min": 0,
        "canonical_max": 1,
        "canonical_safe_min": 0,
        "canonical_safe_max": 1
      },
      "bodyslide.meaner": {
        "min": -33.34,
        "max": 100,
        "safe_min": -30,
        "safe_max": 100,
        "canonical_min": -50,
        "canonical_max": 150,
        "canonical_safe_min": -45,
        "canonical_safe_max": 150
      }
    },
    "carried_prefixes": {
      "morph.": "morphs",
      "sos.": "sos",
      "driver.": "drivers"
    },
    "web_equipped_slots": [
      "head",
      "ears",
      "torso",
      "armL",
      "armR",
      "legL",
      "legR",
      "wings",
      "tail",
      "pelvis"
    ],
    "canonical_sliders": [
      "body.arms.delts",
      "body.belly.pot",
      "body.belly.protrusion",
      "body.build.bara_strongman",
      "body.build.chest_width",
      "body.build.muscle",
      "body.build.tissue_strongman",
      "body.chest.broadness",
      "body.chubby",
      "body.definition.back",
      "body.definition.dial",
      "body.definition.flat_abs",
      "body.definition.pecs_crease",
      "body.definition.traps_valleys",
      "body.definition.vline",
      "body.distribution",
      "body.forearm.mass",
      "body.himbo.arms_biceps",
      "body.himbo.arms_biceps_back",
      "body.himbo.arms_brachio",
      "body.himbo.arms_delts_shape",
      "body.himbo.arms_delts_upper",
      "body.himbo.arms_fore",
      "body.himbo.arms_shoulders",
      "body.himbo.arms_side",
      "body.himbo.arms_traps",
      "body.himbo.arms_traps_meat",
      "body.himbo.arms_traps_push",
      "body.himbo.belly_smooth",
      "body.himbo.body_mass",
      "body.himbo.bubble_butt",
      "body.himbo.butt_booty",
      "body.himbo.butt_saggy",
      "body.himbo.butt_tighten",
      "body.himbo.lean",
      "body.himbo.legs_calf_size",
      "body.himbo.legs_calf_width",
      "body.himbo.legs_chubby",
      "body.himbo.legs_glutes",
      "body.himbo.legs_size",
      "body.himbo.legs_thigh",
      "body.himbo.legs_thinner",
      "body.himbo.pecs_clavicle",
      "body.himbo.pecs_lower",
      "body.himbo.pecs_mass",
      "body.himbo.pecs_minor",
      "body.himbo.pecs_saggy",
      "body.himbo.pecs_width",
      "body.himbo.torso_back_center",
      "body.himbo.torso_back_obliques",
      "body.himbo.torso_back_serratus_mid",
      "body.himbo.torso_back_shape",
      "body.himbo.torso_back_size",
      "body.himbo.torso_back_slope",
      "body.himbo.torso_belly",
      "body.himbo.torso_belly_chub",
      "body.himbo.torso_belly_lhandles",
      "body.himbo.torso_hip",
      "body.himbo.torso_ribs_definition",
      "body.himbo.torso_shoulder_inc",
      "body.himbo.torso_ster_depth",
      "body.himbo.torso_ster_height",
      "body.himbo.torso_ster_width",
      "body.himbo.torso_waist_size",
      "body.himbo.torso_width",
      "body.himbo.weight_0_to_1",
      "body.muscle",
      "body.neck.mass",
      "body.pecs.size",
      "body.tissue.level",
      "body.tissue.mass_smooth",
      "body.torso.lower",
      "body.torso.mass",
      "expr.brow.inner_raise",
      "expr.brow.lower",
      "expr.brow.outer_raise",
      "expr.cheek.raise",
      "expr.chin.raise",
      "expr.ear.back",
      "expr.ear.flatten",
      "expr.ear.forward",
      "expr.ear.swivel",
      "expr.jaw.open",
      "expr.jaw.protrude",
      "expr.jaw.shift",
      "expr.lid.blink",
      "expr.lid.raise",
      "expr.lid.tighten",
      "expr.lip.corner_depress",
      "expr.lip.corner_pull",
      "expr.lip.lift",
      "expr.lip.lower_depress",
      "expr.lip.pucker",
      "expr.lip.stretch",
      "expr.lip.tighten",
      "expr.master.angry",
      "expr.master.disgusted",
      "expr.master.fearful",
      "expr.master.happy",
      "expr.master.sad",
      "expr.master.surprised",
      "expr.master.threat",
      "expr.master.threat_defensive",
      "expr.muzzle.whisker_pad",
      "expr.nose.wrinkle",
      "head.brow.continuity",
      "head.brow.padding",
      "head.brow.position",
      "head.brow.projection",
      "head.brow.scowl",
      "head.brow.shelf",
      "head.brow.thickness",
      "head.cheek.width",
      "head.cranium.height",
      "head.cranium.length",
      "head.cranium.rise",
      "head.cranium.width",
      "head.ear.base_height",
      "head.ear.length",
      "head.ear.spread",
      "head.ear.tilt",
      "head.ear.tip_height",
      "head.ear.tip_point",
      "head.ear.width",
      "head.eye.forwardness",
      "head.eye.size",
      "head.eye.spacing",
      "head.forehead.width",
      "head.jaw.depth",
      "head.jaw.depth_profile",
      "head.jaw.length",
      "head.jaw.width",
      "head.muzzle.depth",
      "head.muzzle.length",
      "head.muzzle.taper",
      "head.muzzle.width",
      "head.nose.size",
      "head.orbit.height",
      "head.orbit.rise",
      "head.ruff.volume",
      "head.stop.angle",
      "head.stop.depth",
      "plan.foreleg.length",
      "plan.hindleg.length",
      "serpent.girth",
      "serpent.length"
    ]
  };

  var CANONICAL_SLIDER_SET = {};
  AF_VOCABULARY.canonical_sliders.forEach(function (sid) {
    CANONICAL_SLIDER_SET[sid] = true;
  });

  var WEB_EQUIPPED_SLOT_SET = {};
  AF_VOCABULARY.web_equipped_slots.forEach(function (slot) {
    WEB_EQUIPPED_SLOT_SET[slot] = true;
  });

  function isCanonicalSlider(sliderId) {
    return typeof sliderId === 'string' && Object.prototype.hasOwnProperty.call(CANONICAL_SLIDER_SET, sliderId);
  }

  function isWebEquippedSlot(slot) {
    return typeof slot === 'string' && Object.prototype.hasOwnProperty.call(WEB_EQUIPPED_SLOT_SET, slot);
  }

  function validateRecord(record) {
    var errors = [];
    var unknownSliders = [];
    var sliders = (record && record.sliders && typeof record.sliders === 'object') ? record.sliders : {};
    Object.keys(sliders).forEach(function (sid) {
      if (!isCanonicalSlider(sid)) {
        unknownSliders.push(sid);
        errors.push("unknown slider id: '" + sid + "' (not in the slider registry)");
      }
    });
    return {
      ok: errors.length === 0,
      errors: errors,
      unknownSliders: unknownSliders
    };
  }

  function canonicalToWebSlider(canonicalId) {
    var keys = Object.keys(AF_VOCABULARY.slider_map);
    for (var i = 0; i < keys.length; i++) {
      var entry = AF_VOCABULARY.slider_map[keys[i]];
      if (entry[0] === canonicalId) return [keys[i], 1 / entry[1]];
    }
    return null;
  }

  // Translate a web-vocabulary record to canonical Core form.
  // Returns { record: <canonical record>, warnings: [<strings>] }.
  // The input record is never mutated. Already-canonical records pass
  // through unchanged and un-warned. Adult sos.* sliders and
  // identity.sos entries are omitted unless options.adultContentEnabled
  // is true.
  function translateRecord(record, options) {
    var adultEnabled = !!(options && options.adultContentEnabled);
    var warnings = [];
    var out = {};
    var k;
    for (k in record) out[k] = record[k];
    var slidersIn = record.sliders || {};
    var identityIn = record.identity || {};
    var identityOut = {};
    for (k in identityIn) identityOut[k] = identityIn[k];

    var baseIn = record.base || {};
    var baseOut = {};
    for (k in baseIn) baseOut[k] = baseIn[k];
    if (typeof baseIn.body === 'string' && AF_VOCABULARY.base_body_map[baseIn.body]) {
      baseOut.body = AF_VOCABULARY.base_body_map[baseIn.body];
      if (!identityOut.base_body) identityOut.base_body = baseIn.body;
    }
    if (typeof baseIn.head === 'string' && AF_VOCABULARY.head_map[baseIn.head]) {
      baseOut.head = AF_VOCABULARY.head_map[baseIn.head];
      if (!identityOut.base_head) identityOut.base_head = baseIn.head;
    }
    out.base = baseOut;

    if (typeof record.body_plan === 'string') {
      out.body_plan = AF_VOCABULARY.body_plan_map[record.body_plan] || record.body_plan;
    }
    if (typeof record.leg_style === 'string') {
      out.leg_style = AF_VOCABULARY.leg_style_map[record.leg_style] || record.leg_style;
    }
    if (record.plan_sliders && typeof record.plan_sliders === 'object' && !Array.isArray(record.plan_sliders)) {
      var psOut = {};
      Object.keys(record.plan_sliders).forEach(function (pid) {
        var pmap = record.plan_sliders[pid];
        if (pmap && typeof pmap === 'object' && !Array.isArray(pmap)) {
          var mappedPid = AF_VOCABULARY.body_plan_map[pid] || pid;
          var copy = {};
          Object.keys(pmap).forEach(function (sk) { copy[sk] = pmap[sk]; });
          psOut[mappedPid] = copy;
        }
      });
      out.plan_sliders = psOut;
    }

    var slidersOut = {};
    var carried = {};
    var unmapped = {};
    var prefixes = Object.keys(AF_VOCABULARY.carried_prefixes);
    var WEB_PREFIXES = ['morph.', 'bodyslide.', 'sos.', 'driver.'];
    Object.keys(slidersIn).forEach(function (sid) {
      var value = slidersIn[sid];
      var entry = AF_VOCABULARY.slider_map[sid];
      if (entry) {
        slidersOut[entry[0]] = value * entry[1];
        return;
      }
      if (sid.indexOf('sos.') === 0) {
        if (adultEnabled) {
          if (!carried.sos) carried.sos = {};
          carried.sos[sid.slice(4)] = value;
        }
        return;
      }
      var isWeb = WEB_PREFIXES.some(function (p) { return sid.indexOf(p) === 0; });
      if (!isWeb) {
        // Already canonical (body.* / head.* / plan.* / serpent.* registry ids): pass through.
        slidersOut[sid] = value;
        return;
      }
      for (var i = 0; i < prefixes.length; i++) {
        if (sid.indexOf(prefixes[i]) === 0) {
          var section = AF_VOCABULARY.carried_prefixes[prefixes[i]];
          if (!carried[section]) carried[section] = {};
          carried[section][sid.slice(prefixes[i].length)] = value;
          return;
        }
      }
      unmapped[sid] = value;
      warnings.push("slider '" + sid + "' has no canonical mapping; preserved under identity.unmapped_sliders");
    });
    out.sliders = slidersOut;

    // Move procedural web equipment slots into identity.equipped so canonical
    // parts[] only holds real anatomy part manifests.
    var carriedEquipped = {};
    if (Array.isArray(record.parts)) {
      var partsOut = [];
      record.parts.forEach(function (entry) {
        if (
          entry &&
          typeof entry === 'object' &&
          isWebEquippedSlot(entry.slot) &&
          typeof entry.part === 'string' &&
          entry.part
        ) {
          carriedEquipped[entry.slot] = entry.part;
        } else {
          partsOut.push(entry);
        }
      });
      out.parts = partsOut;
    }

    if (!adultEnabled) {
      delete identityOut.sos;
    }
    Object.keys(carried).forEach(function (section) {
      var merged = identityOut[section] || {};
      var vals = carried[section];
      Object.keys(vals).forEach(function (key) { merged[key] = vals[key]; });
      identityOut[section] = merged;
    });
    if (Object.keys(carriedEquipped).length) {
      var mergedEquipped = {};
      if (identityOut.equipped && typeof identityOut.equipped === 'object' && !Array.isArray(identityOut.equipped)) {
        Object.keys(identityOut.equipped).forEach(function (key) { mergedEquipped[key] = identityOut.equipped[key]; });
      }
      Object.keys(carriedEquipped).forEach(function (key) { mergedEquipped[key] = carriedEquipped[key]; });
      identityOut.equipped = mergedEquipped;
    }
    if (Object.keys(unmapped).length) {
      var mergedUnmapped = identityOut.unmapped_sliders || {};
      Object.keys(unmapped).forEach(function (key) { mergedUnmapped[key] = unmapped[key]; });
      identityOut.unmapped_sliders = mergedUnmapped;
    }
    out.identity = identityOut;

    // Optional sparse pose section (preserved without mutating input).
    var rawPose = record.pose;
    if (rawPose && typeof rawPose === 'object' && !Array.isArray(rawPose)) {
      var poseOut = {};
      if (typeof rawPose.stance === 'string' && rawPose.stance) {
        poseOut.stance = rawPose.stance;
      }
      if (rawPose.joints && typeof rawPose.joints === 'object' && !Array.isArray(rawPose.joints)) {
        var jointsOut = {};
        Object.keys(rawPose.joints).forEach(function (bname) {
          var vec = rawPose.joints[bname];
          if (Array.isArray(vec) && vec.length === 3) {
            var rx = Number(vec[0]), ry = Number(vec[1]), rz = Number(vec[2]);
            if (Math.abs(rx) > 1e-6 || Math.abs(ry) > 1e-6 || Math.abs(rz) > 1e-6) {
              jointsOut[bname] = [rx, ry, rz];
            }
          }
        });
        if (Object.keys(jointsOut).length || poseOut.stance) {
          poseOut.joints = jointsOut;
        }
      }
      if (Object.keys(poseOut).length) {
        out.pose = poseOut;
      } else {
        delete out.pose;
      }
    } else if ('pose' in out && !rawPose) {
      delete out.pose;
    }

    return { record: out, warnings: warnings };
  }

  function getSliderBounds(webId) {
    return AF_VOCABULARY.slider_bounds[webId] || null;
  }

  function isOutsideSafeBounds(webId, webValue) {
    var bounds = getSliderBounds(webId);
    if (!bounds || !Number.isFinite(webValue)) return false;
    return webValue < bounds.safe_min || webValue > bounds.safe_max;
  }

  var api = {
    table: AF_VOCABULARY,
    translateRecord: translateRecord,
    canonicalToWebSlider: canonicalToWebSlider,
    getSliderBounds: getSliderBounds,
    isOutsideSafeBounds: isOutsideSafeBounds,
    isCanonicalSlider: isCanonicalSlider,
    isWebEquippedSlot: isWebEquippedSlot,
    validateRecord: validateRecord
  };
  global.AFVocabulary = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
