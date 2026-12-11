/* Shared canonical coupling evaluator, provenance checker, and GLB morph weight
 * calculator for AnthroForge web viewports.
 *
 * Exact JavaScript port of anthroforge-app/core/sliders.py:evaluate_effective_vector().
 * Classic IIFE + CommonJS module (works over file://, static HTTP, and Node tests).
 */
(function (global) {
  'use strict';

  var PIPELINE_STAGES = [
    'authoring',
    'distribution',
    'muscle',
    'tissue'
  ];

  var TISSUE_KIND_ORDER = [
    'regional_tissue',
    'definition_attenuation',
    'show_through',
    'power_belly',
    'tissue_wrap'
  ];

  function interp(points, x) {
    if (!points || !points.length) {
      throw new Error('interpolation curve requires at least one [x, y] point');
    }
    if (x <= points[0][0]) return Number(points[0][1]);
    for (var i = 0; i < points.length - 1; i++) {
      var x0 = Number(points[i][0]);
      var y0 = Number(points[i][1]);
      var x1 = Number(points[i + 1][0]);
      var y1 = Number(points[i + 1][1]);
      if (x <= x1) {
        if (x1 === x0) return y1;
        return y0 + (y1 - y0) * (x - x0) / (x1 - x0);
      }
    }
    return Number(points[points.length - 1][1]);
  }

  function indexSliders(sliderRegistry) {
    var map = Object.create(null);
    if (!sliderRegistry) return map;
    if (Array.isArray(sliderRegistry)) {
      for (var i = 0; i < sliderRegistry.length; i++) {
        var rec = sliderRegistry[i];
        if (rec && rec.id) map[rec.id] = rec;
      }
    } else if (typeof sliderRegistry === 'object') {
      if (Array.isArray(sliderRegistry.sliders)) {
        return indexSliders(sliderRegistry.sliders);
      }
      var keys = Object.keys(sliderRegistry);
      for (var j = 0; j < keys.length; j++) {
        map[keys[j]] = sliderRegistry[keys[j]];
      }
    }
    return map;
  }

  function sliderRange(rec) {
    if (!rec) return null;
    if (rec.range && typeof rec.range === 'object') {
      return {
        min: Number(rec.range.min),
        max: Number(rec.range.max),
        default: Number(rec.range.default || 0),
        safe_min: rec.range.safe_min === null || rec.range.safe_min === undefined ? null : Number(rec.range.safe_min),
        safe_max: rec.range.safe_max === null || rec.range.safe_max === undefined ? null : Number(rec.range.safe_max)
      };
    }
    return {
      min: Number(rec.range_min !== undefined ? rec.range_min : -1),
      max: Number(rec.range_max !== undefined ? rec.range_max : 1),
      default: Number(rec.default || 0),
      safe_min: rec.safe_min === null || rec.safe_min === undefined ? null : Number(rec.safe_min),
      safe_max: rec.safe_max === null || rec.safe_max === undefined ? null : Number(rec.safe_max)
    };
  }

  function clampSlider(rec, value) {
    var v = Number(value);
    var rng = sliderRange(rec);
    if (!rng) return { applied: v, warnings: [] };
    if (v < rng.min) {
      return {
        applied: rng.min,
        warnings: [{
          slider_id: rec.id,
          requested: v,
          applied: rng.min,
          kind: 'range',
          message: rec.id + ': requested ' + v + ' is below range min ' + rng.min + '; clamped to ' + rng.min
        }]
      };
    }
    if (v > rng.max) {
      return {
        applied: rng.max,
        warnings: [{
          slider_id: rec.id,
          requested: v,
          applied: rng.max,
          kind: 'range',
          message: rec.id + ': requested ' + v + ' is above range max ' + rng.max + '; clamped to ' + rng.max
        }]
      };
    }
    var lo = rng.safe_min === null ? rng.min : rng.safe_min;
    var hi = rng.safe_max === null ? rng.max : rng.safe_max;
    if (v < lo || v > hi) {
      return {
        applied: v,
        warnings: [{
          slider_id: rec.id,
          requested: v,
          applied: v,
          kind: 'safe',
          message: rec.id + ': value ' + v + ' is outside safe range [' + lo + ', ' + hi + '] (kept; fold-risk band)'
        }]
      };
    }
    return { applied: v, warnings: [] };
  }

  function createEvalContext(sliderMap, rawSliders) {
    var sliders = Object.create(null);
    if (rawSliders && typeof rawSliders === 'object') {
      var keys = Object.keys(rawSliders);
      for (var i = 0; i < keys.length; i++) {
        sliders[keys[i]] = Number(rawSliders[keys[i]]);
      }
    }
    return {
      sliderMap: sliderMap,
      sliders: sliders,
      derived: Object.create(null),
      warnings: [],
      dist_tissue: Object.create(null),
      dist_muscle: Object.create(null),
      region_to_macro: Object.create(null),
      tissue: Object.create(null),
      value: function (sid) {
        if (sid in this.sliders) return this.sliders[sid];
        var rec = this.sliderMap[sid];
        if (!rec) return 0.0;
        var rng = sliderRange(rec);
        return rng ? rng.default : 0.0;
      },
      tissueAt: function (region) {
        return (region in this.tissue) ? this.tissue[region] : 0.0;
      }
    };
  }

  function applyDialExpand(ctx, rec) {
    var p = rec.params;
    var driver = p.driver;
    if (!(driver in ctx.sliders)) return;
    var d = ctx.sliders[driver];
    var targets = p.targets || {};
    var sids = Object.keys(targets);
    for (var i = 0; i < sids.length; i++) {
      var sid = sids[i];
      if (sid in ctx.sliders) continue;
      var spec = targets[sid];
      ctx.sliders[sid] = Number(spec.at_driver_0) + (Number(spec.at_driver_1) - Number(spec.at_driver_0)) * d;
    }
  }

  function applyMassDistribution(ctx, rec) {
    var p = rec.params;
    var d = ctx.value(p.driver);
    var anchors = p.anchors || [];
    ctx.region_to_macro = Object.assign(Object.create(null), p.region_to_macro || {});
    var stTissue = p.strength_tissue !== undefined ? Number(p.strength_tissue) : 1.0;
    var stMuscle = p.strength_muscle !== undefined ? Number(p.strength_muscle) : 0.6;
    var macros = p.macro_regions || [];
    for (var i = 0; i < macros.length; i++) {
      var macro = macros[i];
      var pts = [];
      for (var j = 0; j < anchors.length; j++) {
        pts.push([anchors[j].at, anchors[j].weights[macro]]);
      }
      var w = interp(pts, d);
      ctx.dist_tissue[macro] = 1.0 + (w - 1.0) * stTissue;
      ctx.dist_muscle[macro] = 1.0 + (w - 1.0) * stMuscle;
      ctx.derived['distribution.weight.' + macro] = w;
      ctx.derived['distribution.tissue.' + macro] = ctx.dist_tissue[macro];
      ctx.derived['distribution.muscle.' + macro] = ctx.dist_muscle[macro];
    }
  }

  function applyRegionalTissue(ctx, rec) {
    var p = rec.params;
    var levelId = p.level_slider;
    var level;
    if (levelId in ctx.sliders) {
      level = ctx.sliders[levelId];
    } else {
      var num = 0.0;
      var den = 0.0;
      var lf = p.level_from || {};
      var lkeys = Object.keys(lf);
      for (var i = 0; i < lkeys.length; i++) {
        var sid = lkeys[i];
        if (sid in ctx.sliders) {
          var w = Number(lf[sid]);
          num += w * ctx.sliders[sid];
          den += w;
        }
      }
      level = den ? (num / den) : 0.0;
    }
    ctx.derived['tissue.level'] = level;
    var profName = p.default_profile || 'lifter';
    var profile = (p.profiles && p.profiles[profName]) || {};
    var regions = Object.keys(profile);
    for (var j = 0; j < regions.length; j++) {
      var region = regions[j];
      var weight = Number(profile[region]);
      var macro = ctx.region_to_macro[region];
      var factor = (macro && (macro in ctx.dist_tissue)) ? ctx.dist_tissue[macro] : 1.0;
      var t = Math.min(1.0, Math.max(0.0, level * weight * factor));
      ctx.tissue[region] = t;
      ctx.derived['tissue.' + region] = t;
    }
  }

  function applyDefinitionAttenuation(ctx, rec) {
    var p = rec.params;
    var gate = p.muscle_gate || { floor: 1.0, full_at: 1.0 };
    var muscle = ctx.value(p.muscle_slider);
    var floor = Number(gate.floor);
    var fullAt = Number(gate.full_at);
    var g = floor + (1.0 - floor) * Math.min(1.0, Math.max(0.0, muscle) / fullAt);
    var classRegion = p.class_region || {};
    var targets = p.targets || {};
    var sids = Object.keys(targets);
    for (var i = 0; i < sids.length; i++) {
      var sid = sids[i];
      if (!(sid in ctx.sliders)) continue;
      var cls = targets[sid];
      var a = interp(p.curves[cls], ctx.tissueAt(classRegion[cls]));
      ctx.derived['attenuation.' + sid] = a * g;
      ctx.sliders[sid] = ctx.sliders[sid] * a * g;
    }
  }

  function applyShowThrough(ctx, rec) {
    var p = rec.params;
    var factor = Number(p.factor);
    var targets = p.targets || {};
    var sids = Object.keys(targets);
    for (var i = 0; i < sids.length; i++) {
      var sid = sids[i];
      if (!(sid in ctx.sliders)) continue;
      var region = targets[sid];
      ctx.sliders[sid] = ctx.sliders[sid] * (1.0 + factor * ctx.tissueAt(region));
    }
  }

  function applyPowerBelly(ctx, rec) {
    var p = rec.params;
    var num = 0.0;
    var den = 0.0;
    var bs = p.belly_sliders || {};
    var sids = Object.keys(bs);
    for (var i = 0; i < sids.length; i++) {
      var sid = sids[i];
      if (sid in ctx.sliders) {
        var w = Number(bs[sid]);
        num += w * ctx.sliders[sid];
        den += w;
      }
    }
    if (!den) return;
    var composite = num / den;
    var muscle = ctx.value(p.muscle_slider);
    var coreShare = Math.min(1.0, Math.max(0.0, muscle * composite));
    ctx.derived['power_belly.composite'] = composite;
    ctx.derived['power_belly.core_share'] = coreShare;
    ctx.derived['power_belly.drape_share'] = 1.0 - coreShare;
    ctx.derived['power_belly.tilt_deg'] = Number(p.tilt_anchor_deg) * coreShare;
    ctx.derived['power_belly.index'] = composite * (0.5 + 0.5 * muscle);
    var chest = ctx.value(p.chest_slider);
    if (muscle >= 0.5 && (composite - chest) > Number(p.chest_gap_advisory)) {
      ctx.warnings.push({
        slider_id: 'power_belly',
        requested: composite,
        applied: composite,
        kind: 'coupling',
        message: 'power belly: belly composite exceeds the chest slider by more than the advisory gap at lifter muscle levels - verify M4 (chest:waist >= 1.28) on the mesh; the chest ring must stay dominant (BARA_LESSONS R17)'
      });
    }
    if (muscle < Number(p.bare_belly_muscle_floor) && composite > Number(p.bare_belly_advisory)) {
      ctx.warnings.push({
        slider_id: 'power_belly',
        requested: composite,
        applied: composite,
        kind: 'coupling',
        message: 'power belly: large belly with little muscle under it reads as tissue-only (the Fat Males failure, BARA_LESSONS R18) - if a carried gut is intended, raise the Muscle vector, not the belly'
      });
    }
  }

  function applyTissueWrap(ctx, rec) {
    var p = rec.params;
    var floorRatio = Number(p.floor_ratio);
    var minFront = p.min_front_tissue !== undefined ? Number(p.min_front_tissue) : 0.3;
    var bands = p.bands || {};
    var bandNames = Object.keys(bands);
    for (var i = 0; i < bandNames.length; i++) {
      var band = bandNames[i];
      var spec = bands[band];
      var front = ctx.tissueAt(spec.front);
      ctx.derived['wrap.factor.' + band] = interp(p.factor_anchors, front);
      var sideRegion = spec.side;
      if (!sideRegion || front <= 1e-9) continue;
      var ratio = ctx.tissueAt(sideRegion) / front;
      ctx.derived['wrap.ratio.' + band] = ratio;
      if (front >= minFront && ratio < floorRatio) {
        ctx.warnings.push({
          slider_id: 'tissue_wrap',
          requested: ratio,
          applied: ratio,
          kind: 'coupling',
          message: 'tissue wrap: stiff sides in the ' + band + ' band - side/front tissue ratio ' +
            ratio.toFixed(2) + ' is below the floor ' + floorRatio + ' while front tissue is ' +
            front.toFixed(2) + '; fat wraps circumferentially, so the flanks must carry their share of the ring (MUSCLE_TISSUE_MODEL.md section 4)'
        });
      }
    }
  }

  var HANDLERS = {
    dial_expand: applyDialExpand,
    mass_distribution: applyMassDistribution,
    regional_tissue: applyRegionalTissue,
    definition_attenuation: applyDefinitionAttenuation,
    show_through: applyShowThrough,
    power_belly: applyPowerBelly,
    tissue_wrap: applyTissueWrap
  };

  function evaluateEffectiveVector(sliderRegistry, couplingRecords, rawSliders) {
    var sliderMap = indexSliders(sliderRegistry);
    var records = Array.isArray(couplingRecords) ? couplingRecords.slice() : [];

    // Verify composition_order evaluation_stages when present
    for (var c = 0; c < records.length; c++) {
      if (records[c] && records[c].kind === 'composition_order') {
        var declared = (records[c].params && records[c].params.evaluation_stages) || [];
        if (declared.length !== PIPELINE_STAGES.length ||
            declared.some(function (s, idx) { return s !== PIPELINE_STAGES[idx]; })) {
          throw new Error(
            records[c].id + ': composition record declares evaluation stages ' +
            JSON.stringify(declared) + ', code pipeline is ' + JSON.stringify(PIPELINE_STAGES)
          );
        }
      }
    }

    var ctx = createEvalContext(sliderMap, rawSliders);
    for (var s = 0; s < PIPELINE_STAGES.length; s++) {
      var stage = PIPELINE_STAGES[s];
      var stageRecs = records.filter(function (r) { return r && r.stage === stage; });
      if (stage === 'tissue') {
        stageRecs.sort(function (a, b) {
          var ia = TISSUE_KIND_ORDER.indexOf(a.kind);
          var ib = TISSUE_KIND_ORDER.indexOf(b.kind);
          if (ia < 0) ia = TISSUE_KIND_ORDER.length;
          if (ib < 0) ib = TISSUE_KIND_ORDER.length;
          return ia - ib;
        });
      }
      for (var r = 0; r < stageRecs.length; r++) {
        var handler = HANDLERS[stageRecs[r].kind];
        if (handler) handler(ctx, stageRecs[r]);
      }
    }

    // Final registry clamp pass
    var sliderIds = Object.keys(ctx.sliders);
    for (var k = 0; k < sliderIds.length; k++) {
      var sid = sliderIds[k];
      var rec = sliderMap[sid];
      if (!rec) continue;
      var clamped = clampSlider(rec, ctx.sliders[sid]);
      ctx.sliders[sid] = clamped.applied;
      for (var w = 0; w < clamped.warnings.length; w++) {
        ctx.warnings.push(clamped.warnings[w]);
      }
    }

    var plainSliders = {};
    Object.keys(ctx.sliders).forEach(function (k2) { plainSliders[k2] = ctx.sliders[k2]; });
    var plainDerived = {};
    Object.keys(ctx.derived).forEach(function (k3) { plainDerived[k3] = ctx.derived[k3]; });

    return {
      sliders: plainSliders,
      derived: plainDerived,
      warnings: ctx.warnings
    };
  }

  function provenanceTier(prov) {
    if (!prov || typeof prov !== 'object') return 'unknown';
    var raw = String(prov.tier || prov.licence_tier || prov.licence || '').toLowerCase();
    if (raw.indexOf('study') >= 0) return 'study-only';
    if (raw.indexOf('reference') >= 0) return 'reference-only';
    if (raw.indexOf('build') >= 0) return 'build';
    return 'unknown';
  }

  function evaluateProvenance(sliderRegistry, activeSliders) {
    var sliderMap = indexSliders(sliderRegistry);
    var studyOnly = [];
    var referenceOnly = [];
    var buildSliders = [];
    var unknownSliders = [];
    var keys = Object.keys(activeSliders || {}).sort();
    for (var i = 0; i < keys.length; i++) {
      var sid = keys[i];
      if (Math.abs(Number(activeSliders[sid])) < 1e-12) continue;
      var rec = sliderMap[sid];
      var tier = provenanceTier(rec ? rec.provenance : null);
      if (tier === 'study-only') studyOnly.push(sid);
      else if (tier === 'reference-only') referenceOnly.push(sid);
      else if (tier === 'build') buildSliders.push(sid);
      else unknownSliders.push(sid);
    }
    return {
      clean_stamp_eligible: studyOnly.length === 0 && referenceOnly.length === 0,
      study_only_sliders: studyOnly,
      reference_only_sliders: referenceOnly,
      build_sliders: buildSliders,
      unknown_sliders: unknownSliders
    };
  }

  function computeMorphTargetInfluences(effectiveSliders, bundleRegistry) {
    var sliderMap = indexSliders(bundleRegistry);
    var influences = {};
    var applied = [];
    var unapplied = [];
    var clampWarnings = [];

    // Initialize all known targets to 0
    var targetNames = (bundleRegistry && Array.isArray(bundleRegistry.target_names))
      ? bundleRegistry.target_names
      : [];
    for (var t = 0; t < targetNames.length; t++) {
      influences[targetNames[t]] = 0.0;
    }

    var sids = Object.keys(effectiveSliders || {}).sort();
    for (var i = 0; i < sids.length; i++) {
      var sid = sids[i];
      var val = Number(effectiveSliders[sid]);
      if (!isFinite(val) || Math.abs(val) < 1e-12) continue;
      var rec = sliderMap[sid];
      var tspec = rec && rec.has_geometry && rec.targets ? rec.targets : null;
      if (!tspec) {
        unapplied.push(sid);
        continue;
      }
      var maxV = Number(tspec.max_value || 1.0);
      var w = val;
      if (w > maxV) {
        w = maxV;
        clampWarnings.push({
          slider_id: sid,
          requested: val,
          applied: maxV,
          kind: 'range',
          message: sid + ': requested ' + val + ' exceeds last authored segment ' + maxV + '; clamped to ' + maxV
        });
      }
      if (tspec.kind === 'gravity_coupled') {
        var wBase = Math.min(w, 1.0);
        var gamma = Number(tspec.gamma || 2.0);
        influences[tspec.linear_target] = wBase;
        influences[tspec.sag_target] = wBase > 0.0 ? Math.pow(wBase, gamma) : 0.0;
      } else {
        var hasSegs = Array.isArray(tspec.segments) && tspec.segments.length > 0;
        influences[tspec.target] = hasSegs ? Math.min(w, 1.0) : w;
      }
      if (Array.isArray(tspec.segments)) {
        for (var j = 0; j < tspec.segments.length; j++) {
          var seg = tspec.segments[j];
          var s0 = Number(seg.from);
          var s1 = Number(seg.to);
          influences[seg.target] = w > s0 ? Math.min(1.0, Math.max(0.0, (w - s0) / (s1 - s0))) : 0.0;
        }
      }
      applied.push(sid);
    }

    return {
      influences: influences,
      applied: applied,
      unapplied: unapplied,
      warnings: clampWarnings,
      provenance: evaluateProvenance(sliderMap, effectiveSliders)
    };
  }

  var api = {
    PIPELINE_STAGES: PIPELINE_STAGES,
    interp: interp,
    clampSlider: clampSlider,
    evaluateEffectiveVector: evaluateEffectiveVector,
    provenanceTier: provenanceTier,
    evaluateProvenance: evaluateProvenance,
    computeMorphTargetInfluences: computeMorphTargetInfluences
  };

  global.AFCouplings = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
