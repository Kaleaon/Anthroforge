/* Shared canonical coupling evaluator, provenance checker, and GLB morph weight
 * calculator for AnthroForge web viewports.
 *
 * Pure JavaScript port of anthroforge-app/core/sliders.py:evaluate_effective_vector().
 * Evaluates raw canonical slider vectors through the 4-stage pipeline
 * (authoring -> distribution -> muscle -> tissue) and all declarative coupling
 * records from library/couplings/*.json without requiring a Python server during
 * interactive Studio sculpting (INTEGRATION.md §3).
 *
 * Classic IIFE + CommonJS module (works over file://, static HTTP, and Node tests).
 * Parity-verified against Python evaluate_effective_vector across all canonical
 * presets in tests/test_couplings_js.mjs.
 */
(function (global) {
  'use strict';

  var PIPELINE_STAGES = ['authoring', 'distribution', 'muscle', 'tissue'];

  var TISSUE_KIND_ORDER = [
    'regional_tissue',
    'definition_attenuation',
    'show_through',
    'power_belly',
    'tissue_wrap'
  ];

  function interp(anchors, x) {
    if (!anchors || !anchors.length) return 0.0;
    var pts = anchors
      .map(function (a) { return [Number(a[0]), Number(a[1])]; })
      .sort(function (a, b) { return a[0] - b[0]; });
    var xv = Number(x);
    if (xv <= pts[0][0]) return pts[0][1];
    if (xv >= pts[pts.length - 1][0]) return pts[pts.length - 1][1];
    for (var i = 0; i < pts.length - 1; i++) {
      var x0 = pts[i][0], y0 = pts[i][1];
      var x1 = pts[i + 1][0], y1 = pts[i + 1][1];
      if (xv >= x0 && xv <= x1) {
        if (x1 === x0) return y1;
        return y0 + ((y1 - y0) * (xv - x0)) / (x1 - x0);
      }
    }
    return pts[pts.length - 1][1];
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

  function normalizeSliderIndex(slidersInput) {
    var map = {};
    if (!slidersInput) return map;
    var raw = slidersInput;
    if (!Array.isArray(raw) && typeof raw === 'object' && Array.isArray(raw.sliders)) {
      raw = raw.sliders;
    }
    var list = Array.isArray(raw)
      ? raw
      : Object.keys(raw).map(function (k) { return raw[k]; });
    for (var i = 0; i < list.length; i++) {
      var s = list[i];
      if (!s || !s.id) continue;
      var rng = s.range || {};
      map[s.id] = {
        id: s.id,
        label: s.label || s.id,
        group: s.group || '',
        min: rng.min !== undefined ? Number(rng.min) : (s.min !== undefined ? Number(s.min) : Number(s.range_min !== undefined ? s.range_min : -1.0)),
        max: rng.max !== undefined ? Number(rng.max) : (s.max !== undefined ? Number(s.max) : Number(s.range_max !== undefined ? s.range_max : 1.0)),
        default: rng.default !== undefined ? Number(rng.default) : Number(s.default !== undefined ? s.default : 0.0),
        safe_min: rng.safe_min !== undefined && rng.safe_min !== null
          ? Number(rng.safe_min)
          : (s.safe_min !== undefined && s.safe_min !== null ? Number(s.safe_min) : null),
        safe_max: rng.safe_max !== undefined && rng.safe_max !== null
          ? Number(rng.safe_max)
          : (s.safe_max !== undefined && s.safe_max !== null ? Number(s.safe_max) : null),
        vocabulary_only: Boolean(s.vocabulary_only),
        provenance: s.provenance || null
      };
    }
    return map;
  }

  function fmtPyFloat(n) {
    return Number.isInteger(n) ? n.toFixed(1) : String(n);
  }

  function clampSlider(rec, value) {
    var v = Number(value);
    if (!rec) return { applied: v, warnings: [] };
    var rng = rec.range && typeof rec.range === 'object' ? rec.range : null;
    var minV = rng && rng.min !== undefined ? Number(rng.min) : Number(rec.min !== undefined ? rec.min : (rec.range_min !== undefined ? rec.range_min : -1.0));
    var maxV = rng && rng.max !== undefined ? Number(rng.max) : Number(rec.max !== undefined ? rec.max : (rec.range_max !== undefined ? rec.range_max : 1.0));
    var safeMin = rng && rng.safe_min !== undefined ? rng.safe_min : (rec.safe_min !== undefined ? rec.safe_min : null);
    var safeMax = rng && rng.safe_max !== undefined ? rng.safe_max : (rec.safe_max !== undefined ? rec.safe_max : null);
    if (v < minV) {
      return {
        applied: minV,
        warnings: [{
          slider_id: rec.id,
          requested: v,
          applied: minV,
          kind: 'range',
          message: rec.id + ': requested ' + fmtPyFloat(v) + ' is below range min ' + fmtPyFloat(minV) + '; clamped to ' + fmtPyFloat(minV)
        }]
      };
    }
    if (v > maxV) {
      return {
        applied: maxV,
        warnings: [{
          slider_id: rec.id,
          requested: v,
          applied: maxV,
          kind: 'range',
          message: rec.id + ': requested ' + fmtPyFloat(v) + ' is above range max ' + fmtPyFloat(maxV) + '; clamped to ' + fmtPyFloat(maxV)
        }]
      };
    }
    var lo = safeMin === null ? minV : Number(safeMin);
    var hi = safeMax === null ? maxV : Number(safeMax);
    if (v < lo || v > hi) {
      return {
        applied: v,
        warnings: [{
          slider_id: rec.id,
          requested: v,
          applied: v,
          kind: 'safe',
          message: rec.id + ': requested ' + fmtPyFloat(v) + ' is outside the safe range [' + fmtPyFloat(lo) + ', ' + fmtPyFloat(hi) + ']; kept as-is (fold risk per record QA)'
        }]
      };
    }
    return { applied: v, warnings: [] };
  }

  function applyDialExpand(ctx, rec) {
    var p = rec.params || {};
    var driver = p.driver;
    if (!Object.prototype.hasOwnProperty.call(ctx.sliders, driver)) return;
    var d = ctx.sliders[driver];
    var targets = p.targets || {};
    Object.keys(targets).forEach(function (sid) {
      if (Object.prototype.hasOwnProperty.call(ctx.sliders, sid)) return;
      var spec = targets[sid];
      ctx.sliders[sid] = Number(spec.at_driver_0) + (Number(spec.at_driver_1) - Number(spec.at_driver_0)) * d;
    });
  }

  function applyMassDistribution(ctx, rec) {
    var p = rec.params || {};
    var d = ctx.value(p.driver);
    var anchors = p.anchors || [];
    ctx.regionToMacro = Object.assign({}, p.region_to_macro || {});
    var strengthTissue = p.strength_tissue !== undefined ? Number(p.strength_tissue) : 1.0;
    var strengthMuscle = p.strength_muscle !== undefined ? Number(p.strength_muscle) : 0.6;
    (p.macro_regions || []).forEach(function (macro) {
      var pairs = anchors.map(function (a) { return [a.at, a.weights[macro]]; });
      var w = interp(pairs, d);
      ctx.distTissue[macro] = 1.0 + (w - 1.0) * strengthTissue;
      ctx.distMuscle[macro] = 1.0 + (w - 1.0) * strengthMuscle;
      ctx.derived['distribution.weight.' + macro] = w;
      ctx.derived['distribution.tissue.' + macro] = ctx.distTissue[macro];
      ctx.derived['distribution.muscle.' + macro] = ctx.distMuscle[macro];
    });
  }

  function applyRegionalTissue(ctx, rec) {
    var p = rec.params || {};
    var levelId = p.level_slider;
    var level = 0.0;
    if (Object.prototype.hasOwnProperty.call(ctx.sliders, levelId)) {
      level = ctx.sliders[levelId];
    } else {
      var num = 0.0, den = 0.0;
      var levelFrom = p.level_from || {};
      Object.keys(levelFrom).forEach(function (sid) {
        if (Object.prototype.hasOwnProperty.call(ctx.sliders, sid)) {
          var w = Number(levelFrom[sid]);
          num += w * ctx.sliders[sid];
          den += w;
        }
      });
      level = den !== 0.0 ? num / den : 0.0;
    }
    ctx.tissueLevel = level;
    ctx.derived['tissue.level'] = level;
    var profileName = p.default_profile || 'lifter';
    var profile = (p.profiles || {})[profileName] || {};
    Object.keys(profile).forEach(function (region) {
      var weight = Number(profile[region]);
      var macro = ctx.regionToMacro[region];
      var factor = macro && ctx.distTissue[macro] !== undefined ? ctx.distTissue[macro] : 1.0;
      var t = Math.min(1.0, Math.max(0.0, level * weight * factor));
      ctx.tissue[region] = t;
      ctx.derived['tissue.' + region] = t;
    });
  }

  function applyDefinitionAttenuation(ctx, rec) {
    var p = rec.params || {};
    var gate = p.muscle_gate || { floor: 1.0, full_at: 1.0 };
    var floor = Number(gate.floor);
    var fullAt = Number(gate.full_at);
    var muscle = ctx.value(p.muscle_slider);
    var g = floor + (1.0 - floor) * Math.min(1.0, Math.max(0.0, muscle) / fullAt);
    var classRegion = p.class_region || {};
    var targets = p.targets || {};
    Object.keys(targets).forEach(function (sid) {
      if (!Object.prototype.hasOwnProperty.call(ctx.sliders, sid)) return;
      var cls = targets[sid];
      var a = interp((p.curves || {})[cls] || [], ctx.tissueAt(classRegion[cls]));
      ctx.derived['attenuation.' + sid] = a * g;
      ctx.sliders[sid] = ctx.sliders[sid] * a * g;
    });
  }

  function applyShowThrough(ctx, rec) {
    var p = rec.params || {};
    var factor = Number(p.factor);
    var targets = p.targets || {};
    Object.keys(targets).forEach(function (sid) {
      if (!Object.prototype.hasOwnProperty.call(ctx.sliders, sid)) return;
      var region = targets[sid];
      ctx.sliders[sid] = ctx.sliders[sid] * (1.0 + factor * ctx.tissueAt(region));
    });
  }

  function applyPowerBelly(ctx, rec) {
    var p = rec.params || {};
    var bellySliders = p.belly_sliders || {};
    var num = 0.0, den = 0.0;
    Object.keys(bellySliders).forEach(function (sid) {
      if (Object.prototype.hasOwnProperty.call(ctx.sliders, sid)) {
        var w = Number(bellySliders[sid]);
        num += w * ctx.sliders[sid];
        den += w;
      }
    });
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
    var p = rec.params || {};
    var floorRatio = Number(p.floor_ratio);
    var minFront = p.min_front_tissue !== undefined ? Number(p.min_front_tissue) : 0.3;
    var bands = p.bands || {};
    Object.keys(bands).forEach(function (band) {
      var spec = bands[band];
      var front = ctx.tissueAt(spec.front);
      ctx.derived['wrap.factor.' + band] = interp(p.factor_anchors || [], front);
      var sideRegion = spec.side;
      if (!sideRegion || front <= 1e-9) return;
      var ratio = ctx.tissueAt(sideRegion) / front;
      ctx.derived['wrap.ratio.' + band] = ratio;
      if (front >= minFront && ratio < floorRatio) {
        ctx.warnings.push({
          slider_id: 'tissue_wrap',
          requested: ratio,
          applied: ratio,
          kind: 'coupling',
          message: 'tissue wrap: stiff sides in the ' + band + ' band - side/front tissue ratio ' + ratio.toFixed(2) + ' is below the floor ' + floorRatio + ' while front tissue is ' + front.toFixed(2) + '; fat wraps circumferentially, so the flanks must carry their share of the ring (MUSCLE_TISSUE_MODEL.md section 4)'
        });
      }
    });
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

  function evaluateEffectiveVector(slidersInput, couplingsList, rawSliders) {
    if (arguments.length <= 2) {
      var bundle = couplingsList || global.AFLibraryBundle || global.AF_LIBRARY_BUNDLE || {};
      rawSliders = slidersInput || {};
      slidersInput = bundle.sliders || {};
      couplingsList = bundle.couplings || [];
    }
    var sliderIndex = normalizeSliderIndex(slidersInput);
    var couplings = Array.isArray(couplingsList) ? couplingsList.slice() : [];

    for (var ci = 0; ci < couplings.length; ci++) {
      if (couplings[ci] && couplings[ci].kind === 'composition_order') {
        var declared = (couplings[ci].params && couplings[ci].params.evaluation_stages) || [];
        if (declared.length !== PIPELINE_STAGES.length ||
            declared.some(function (st, idx) { return st !== PIPELINE_STAGES[idx]; })) {
          throw new Error(
            couplings[ci].id + ': composition record declares evaluation stages ' +
            JSON.stringify(declared) + ', code pipeline is ' + JSON.stringify(PIPELINE_STAGES)
          );
        }
      }
    }

    var working = {};
    Object.keys(rawSliders || {}).forEach(function (k) {
      working[k] = Number(rawSliders[k]);
    });

    var ctx = {
      sliders: working,
      derived: {},
      warnings: [],
      distTissue: {},
      distMuscle: {},
      regionToMacro: {},
      tissue: {},
      tissueLevel: 0.0,
      value: function (sid) {
        if (Object.prototype.hasOwnProperty.call(working, sid)) return working[sid];
        var rec = sliderIndex[sid];
        return rec ? rec.default : 0.0;
      },
      tissueAt: function (region) {
        return Object.prototype.hasOwnProperty.call(ctx.tissue, region) ? ctx.tissue[region] : 0.0;
      }
    };

    PIPELINE_STAGES.forEach(function (stage) {
      var stageRecs = couplings.filter(function (r) { return r && r.stage === stage; });
      if (stage === 'tissue') {
        stageRecs.sort(function (a, b) {
          var ia = TISSUE_KIND_ORDER.indexOf(a.kind);
          var ib = TISSUE_KIND_ORDER.indexOf(b.kind);
          if (ia < 0) ia = TISSUE_KIND_ORDER.length;
          if (ib < 0) ib = TISSUE_KIND_ORDER.length;
          return ia - ib;
        });
      }
      stageRecs.forEach(function (rec) {
        var fn = HANDLERS[rec.kind];
        if (fn) fn(ctx, rec);
      });
    });

    Object.keys(ctx.sliders).forEach(function (sid) {
      var rec = sliderIndex[sid];
      if (!rec) return;
      var clamped = clampSlider(rec, ctx.sliders[sid]);
      ctx.sliders[sid] = clamped.applied;
      Array.prototype.push.apply(ctx.warnings, clamped.warnings);
    });

    return {
      sliders: ctx.sliders,
      derived: ctx.derived,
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

  /**
   * Compute Babylon MorphTarget influences from effective canonical sliders.
   *
   * Supports both calling conventions:
   *  1. Static web-bundle registry ({ target_names: [...], sliders: [...] })
   *     -> returns { influences, applied, unapplied, warnings, provenance }
   *  2. Static web-pack base morph_targets metadata map ({ [sid]: { mode, lin_target, sag_target, ... } })
   *     -> returns flat { [targetName]: weight } map
   */
  function computeMorphTargetInfluences(effectiveSliders, metaOrRegistry, options) {
    if (
      metaOrRegistry &&
      typeof metaOrRegistry === 'object' &&
      (Array.isArray(metaOrRegistry.target_names) || Array.isArray(metaOrRegistry.sliders))
    ) {
      var bundleRegistry = metaOrRegistry;
      var sliderMap = indexSliders(bundleRegistry);
      var influences = {};
      var applied = [];
      var unapplied = [];
      var clampWarnings = [];

      var targetNames = Array.isArray(bundleRegistry.target_names)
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

    var flatInfluences = {};
    var opts = options || {};
    var metaMap = metaOrRegistry || {};
    Object.keys(metaMap).forEach(function (sid) {
      var meta = metaMap[sid];
      var w = Object.prototype.hasOwnProperty.call(effectiveSliders, sid)
        ? Number(effectiveSliders[sid])
        : 0.0;
      if (!Number.isFinite(w)) w = 0.0;

      if (meta.mode === 'lin_sag') {
        var variantKey = sid === 'body.belly.protrusion' && opts.bellyVariant ? opts.bellyVariant : null;
        var activeLin = (variantKey && meta.variants && meta.variants[variantKey])
          ? meta.variants[variantKey]
          : meta.lin_target;
        flatInfluences[meta.lin_target] = 0.0;
        if (meta.variants) {
          Object.keys(meta.variants).forEach(function (vk) {
            flatInfluences[meta.variants[vk]] = 0.0;
          });
        }
        flatInfluences[activeLin] = w;
        var gamma = meta.gamma !== undefined ? Number(meta.gamma) : 2.0;
        flatInfluences[meta.sag_target] = w === 0.0 ? 0.0 : (w < 0 ? -1 : 1) * Math.pow(Math.abs(w), gamma);
      } else {
        flatInfluences[meta.lin_target] = w;
      }
    });
    return flatInfluences;
  }

  function isNonGeometricSlider(sliderId, baseId, bundle) {
    var b = bundle || global.AFLibraryBundle || global.AF_LIBRARY_BUNDLE || { sliders: {} };
    var defs = b.sliders || {};
    var def = Array.isArray(defs)
      ? defs.find(function (s) { return s && s.id === sliderId; })
      : defs[sliderId];
    if (!def) return false;
    if (def.composite_driver) return false;
    if (def.vocabulary_only === true) return true;
    var bases = Array.isArray(def.instanced_bases) ? def.instanced_bases : [];
    if (!bases.length) return true;
    if (baseId && bases.indexOf(baseId) === -1) {
      if (sliderId.indexOf('head.') === 0 && bases.indexOf('base-head-v5') !== -1) {
        return false;
      }
      return true;
    }
    return false;
  }

  function classifySliders(rawSliders, baseId, bundle) {
    var b = bundle || global.AFLibraryBundle || global.AF_LIBRARY_BUNDLE || { sliders: {} };
    var sliderIndex = normalizeSliderIndex(b.sliders || {});
    var active = [];
    var nonGeometric = [];
    Object.keys(rawSliders || {}).sort().forEach(function (sid) {
      var def = sliderIndex[sid];
      var entry = {
        id: sid,
        label: def ? def.label : sid,
        group: def ? def.group : 'custom',
        value: Number(rawSliders[sid]),
        min: def ? def.min : -1,
        max: def ? def.max : 1,
        nonGeometric: isNonGeometricSlider(sid, baseId, b)
      };
      if (entry.nonGeometric) nonGeometric.push(entry);
      else active.push(entry);
    });
    return { active: active, nonGeometric: nonGeometric };
  }

  var api = {
    PIPELINE_STAGES: PIPELINE_STAGES,
    interp: interp,
    normalizeSliderIndex: normalizeSliderIndex,
    clampSlider: clampSlider,
    evaluateEffectiveVector: evaluateEffectiveVector,
    computeMorphTargetInfluences: computeMorphTargetInfluences,
    isNonGeometricSlider: isNonGeometricSlider,
    classifySliders: classifySliders,
    provenanceTier: provenanceTier,
    evaluateProvenance: evaluateProvenance
  };

  global.AFCouplings = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
