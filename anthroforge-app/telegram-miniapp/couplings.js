/* AnthroForge offline coupling engine (pure JS port of core/sliders.py).
 *
 * Evaluates all 8 canonical muscle-to-tissue coupling rules over a raw
 * canonical slider vector using window.AFLibraryBundle, with zero server
 * dependency. Works in browser (<script>) and Node (require).
 */
(function (global) {
  'use strict';

  var PIPELINE_STAGES = ['authoring', 'distribution', 'muscle', 'tissue'];
  var TISSUE_KIND_ORDER = [
    'regional_tissue',
    'definition_attenuation',
    'show_through',
    'power_belly',
    'tissue_wrap',
  ];

  function interp(anchors, x) {
    var pts = anchors.map(function (a) {
      return [Number(a[0]), Number(a[1])];
    });
    pts.sort(function (a, b) {
      return a[0] - b[0];
    });
    if (x <= pts[0][0]) return pts[0][1];
    if (x >= pts[pts.length - 1][0]) return pts[pts.length - 1][1];
    for (var i = 0; i < pts.length - 1; i++) {
      var x0 = pts[i][0], y0 = pts[i][1];
      var x1 = pts[i + 1][0], y1 = pts[i + 1][1];
      if (x0 <= x && x <= x1) {
        if (x1 === x0) return y1;
        return y0 + (y1 - y0) * (x - x0) / (x1 - x0);
      }
    }
    return pts[pts.length - 1][1];
  }

  function clampSlider(rec, value) {
    var v = Number(value);
    if (!isFinite(v)) v = rec.default || 0;
    if (v < rec.min) {
      return {
        value: rec.min,
        warnings: [{
          slider_id: rec.id,
          requested: v,
          applied: rec.min,
          kind: 'range',
          message: rec.id + ': requested ' + v + ' is below range min ' + rec.min + '; clamped to ' + rec.min,
        }],
      };
    }
    if (v > rec.max) {
      return {
        value: rec.max,
        warnings: [{
          slider_id: rec.id,
          requested: v,
          applied: rec.max,
          kind: 'range',
          message: rec.id + ': requested ' + v + ' is above range max ' + rec.max + '; clamped to ' + rec.max,
        }],
      };
    }
    var lo = (rec.safe_min === null || rec.safe_min === undefined) ? rec.min : rec.safe_min;
    var hi = (rec.safe_max === null || rec.safe_max === undefined) ? rec.max : rec.safe_max;
    if (v < lo || v > hi) {
      return {
        value: v,
        warnings: [{
          slider_id: rec.id,
          requested: v,
          applied: v,
          kind: 'safe',
          message: rec.id + ': requested ' + v + ' is outside the safe range [' + lo + ', ' + hi + ']',
        }],
      };
    }
    return { value: v, warnings: [] };
  }

  function createEvalContext(sliderDefs, rawSliders) {
    var working = {};
    if (rawSliders && typeof rawSliders === 'object') {
      Object.keys(rawSliders).forEach(function (k) {
        var v = Number(rawSliders[k]);
        if (isFinite(v)) working[k] = v;
      });
    }
    return {
      sliderDefs: sliderDefs || {},
      sliders: working,
      derived: {},
      warnings: [],
      distTissue: {},
      distMuscle: {},
      regionToMacro: {},
      tissue: {},
      value: function (sid) {
        if (Object.prototype.hasOwnProperty.call(this.sliders, sid)) {
          return this.sliders[sid];
        }
        var rec = this.sliderDefs[sid];
        return rec ? Number(rec.default || 0) : 0.0;
      },
      tissueAt: function (region) {
        return Object.prototype.hasOwnProperty.call(this.tissue, region) ? this.tissue[region] : 0.0;
      },
    };
  }

  function applyDialExpand(ctx, rec) {
    var p = rec.params;
    var driver = p.driver;
    if (!Object.prototype.hasOwnProperty.call(ctx.sliders, driver)) return;
    var d = ctx.sliders[driver];
    var targets = p.targets || {};
    Object.keys(targets).forEach(function (sid) {
      if (Object.prototype.hasOwnProperty.call(ctx.sliders, sid)) return;
      var spec = targets[sid];
      ctx.sliders[sid] = spec.at_driver_0 + (spec.at_driver_1 - spec.at_driver_0) * d;
    });
  }

  function applyMassDistribution(ctx, rec) {
    var p = rec.params;
    var d = ctx.value(p.driver);
    var anchors = p.anchors || [];
    ctx.regionToMacro = Object.assign({}, p.region_to_macro || {});
    var st = p.strength_tissue !== undefined ? Number(p.strength_tissue) : 1.0;
    var sm = p.strength_muscle !== undefined ? Number(p.strength_muscle) : 0.6;
    (p.macro_regions || []).forEach(function (macro) {
      var pts = anchors.map(function (a) {
        return [a.at, a.weights[macro]];
      });
      var w = interp(pts, d);
      ctx.distTissue[macro] = 1.0 + (w - 1.0) * st;
      ctx.distMuscle[macro] = 1.0 + (w - 1.0) * sm;
      ctx.derived['distribution.weight.' + macro] = w;
      ctx.derived['distribution.tissue.' + macro] = ctx.distTissue[macro];
      ctx.derived['distribution.muscle.' + macro] = ctx.distMuscle[macro];
    });
  }

  function applyRegionalTissue(ctx, rec) {
    var p = rec.params;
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
      level = den ? (num / den) : 0.0;
    }
    ctx.derived['tissue.level'] = level;
    var profile = (p.profiles || {})[p.default_profile || 'lifter'] || {};
    Object.keys(profile).forEach(function (region) {
      var weight = Number(profile[region]);
      var macro = ctx.regionToMacro[region];
      var factor = (macro && ctx.distTissue[macro] !== undefined) ? ctx.distTissue[macro] : 1.0;
      var t = Math.min(1.0, Math.max(0.0, level * weight * factor));
      ctx.tissue[region] = t;
      ctx.derived['tissue.' + region] = t;
    });
  }

  function applyDefinitionAttenuation(ctx, rec) {
    var p = rec.params;
    var gate = p.muscle_gate || { floor: 1.0, full_at: 1.0 };
    var muscle = ctx.value(p.muscle_slider);
    var g = Number(gate.floor) + (1.0 - Number(gate.floor)) * Math.min(1.0, Math.max(0.0, muscle) / Number(gate.full_at));
    var classRegion = p.class_region || {};
    var targets = p.targets || {};
    Object.keys(targets).forEach(function (sid) {
      if (!Object.prototype.hasOwnProperty.call(ctx.sliders, sid)) return;
      var cls = targets[sid];
      var a = interp(p.curves[cls], ctx.tissueAt(classRegion[cls]));
      ctx.derived['attenuation.' + sid] = a * g;
      ctx.sliders[sid] = ctx.sliders[sid] * a * g;
    });
  }

  function applyShowThrough(ctx, rec) {
    var factor = Number(rec.params.factor);
    var targets = rec.params.targets || {};
    Object.keys(targets).forEach(function (sid) {
      if (!Object.prototype.hasOwnProperty.call(ctx.sliders, sid)) return;
      ctx.sliders[sid] = ctx.sliders[sid] * (1.0 + factor * ctx.tissueAt(targets[sid]));
    });
  }

  function applyPowerBelly(ctx, rec) {
    var p = rec.params;
    var num = 0.0, den = 0.0;
    var bellySliders = p.belly_sliders || {};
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
        message: 'power belly: belly composite exceeds chest slider advisory gap',
      });
    }
    if (muscle < Number(p.bare_belly_muscle_floor) && composite > Number(p.bare_belly_advisory)) {
      ctx.warnings.push({
        slider_id: 'power_belly',
        requested: composite,
        applied: composite,
        kind: 'coupling',
        message: 'power belly: large belly with low muscle reads as tissue-only',
      });
    }
  }

  function applyTissueWrap(ctx, rec) {
    var p = rec.params;
    var floorRatio = Number(p.floor_ratio);
    var minFront = p.min_front_tissue !== undefined ? Number(p.min_front_tissue) : 0.3;
    var bands = p.bands || {};
    Object.keys(bands).forEach(function (band) {
      var spec = bands[band];
      var front = ctx.tissueAt(spec.front);
      ctx.derived['wrap.factor.' + band] = interp(p.factor_anchors, front);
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
          message: 'tissue wrap: stiff sides in ' + band + ' band',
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
    tissue_wrap: applyTissueWrap,
  };

  function evaluateEffectiveVector(rawSliders, bundle) {
    var b = bundle || global.AFLibraryBundle || { sliders: {}, couplings: [] };
    var sliderDefs = b.sliders || {};
    var couplings = Array.isArray(b.couplings) ? b.couplings : [];
    var ctx = createEvalContext(sliderDefs, rawSliders);

    PIPELINE_STAGES.forEach(function (stage) {
      var recs = couplings.filter(function (r) {
        return r.stage === stage;
      });
      if (stage === 'tissue') {
        recs.sort(function (a, bRec) {
          var ia = TISSUE_KIND_ORDER.indexOf(a.kind);
          var ib = TISSUE_KIND_ORDER.indexOf(bRec.kind);
          if (ia < 0) ia = TISSUE_KIND_ORDER.length;
          if (ib < 0) ib = TISSUE_KIND_ORDER.length;
          return ia - ib;
        });
      }
      recs.forEach(function (rec) {
        var fn = HANDLERS[rec.kind];
        if (fn) fn(ctx, rec);
      });
    });

    Object.keys(ctx.sliders).forEach(function (sid) {
      var def = sliderDefs[sid];
      if (!def) return;
      var res = clampSlider(def, ctx.sliders[sid]);
      ctx.sliders[sid] = res.value;
      if (res.warnings.length) {
        Array.prototype.push.apply(ctx.warnings, res.warnings);
      }
    });

    return {
      sliders: ctx.sliders,
      derived: ctx.derived,
      warnings: ctx.warnings,
    };
  }

  function isNonGeometricSlider(sliderId, baseId, bundle) {
    var b = bundle || global.AFLibraryBundle || { sliders: {} };
    var def = (b.sliders || {})[sliderId];
    if (!def) return false;
    if (def.composite_driver) return false;
    var bases = Array.isArray(def.instanced_bases) ? def.instanced_bases : [];
    if (!bases.length) return true;
    if (baseId && bases.indexOf(baseId) === -1) {
      // Head sliders are instanced on base-head-v5 regardless of body baseId.
      if (sliderId.indexOf('head.') === 0 && bases.indexOf('base-head-v5') !== -1) {
        return false;
      }
      return true;
    }
    return false;
  }

  function classifySliders(rawSliders, baseId, bundle) {
    var b = bundle || global.AFLibraryBundle || { sliders: {} };
    var defs = b.sliders || {};
    var active = [];
    var nonGeometric = [];
    Object.keys(rawSliders || {}).sort().forEach(function (sid) {
      var def = defs[sid];
      var entry = {
        id: sid,
        label: def ? def.label : sid,
        group: def ? def.group : 'custom',
        value: Number(rawSliders[sid]),
        min: def ? def.min : -1,
        max: def ? def.max : 1,
        nonGeometric: isNonGeometricSlider(sid, baseId, b),
      };
      if (entry.nonGeometric) nonGeometric.push(entry);
      else active.push(entry);
    });
    return { active: active, nonGeometric: nonGeometric };
  }

  var api = {
    PIPELINE_STAGES: PIPELINE_STAGES,
    evaluateEffectiveVector: evaluateEffectiveVector,
    isNonGeometricSlider: isNonGeometricSlider,
    classifySliders: classifySliders,
  };

  global.AFCouplings = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
