/* Pure JavaScript Staged CPU Body Composer & Compact AFSB Substrate Loader.
 *
 * Ports anthroforge-app/core/geometry.py:compose_body_fields() and
 * enforce_circumferential_wrap() to typed-array JavaScript operating directly
 * in glTF 2.0 Y-up coordinates ([+X left, +Y up, +Z forward]).
 *
 * Evaluates all four staged composition fields:
 *   base -> muscle_field -> tissue_field -> gravity_drape
 * using compact binary AFSB v1 substrate packs (<750 KB per base body) and
 * derived coupling outputs from couplings.js, without exceeding WebGL morph
 * target limits or running iterative per-face fold repair in the live drag loop.
 *
 * Classic IIFE + CommonJS module (works over file://, static HTTP, and Node tests).
 */
(function (global) {
  'use strict';

  var SUBSTRATE_MAGIC = 'AFSB';
  var SUBSTRATE_VERSION = 1;
  var HEADER_BYTES = 24;

  var FLAG_MUSCLE = 1 << 0;
  var FLAG_TISSUE_LIN = 1 << 1;
  var FLAG_TISSUE_SAG = 1 << 2;
  var FLAG_POSTURE_TILT = 1 << 3;
  var FLAG_TORSO_H = 1 << 4;
  var FLAG_TORSO_THETA = 1 << 5;
  var FLAG_MACRO_WEIGHTS = 1 << 6;
  var FLAG_REGION_WEIGHTS = 1 << 7;
  var FLAG_TORSO_MASK = 1 << 8;

  var DEFAULT_FIELD_ORDER = ['base', 'muscle_field', 'tissue_field', 'gravity_drape'];

  var DEFAULT_MACRO_NAMES = ['chest', 'waist', 'hips_glutes', 'thighs'];

  var DEFAULT_REGION_NAMES = [
    'abdomen', 'back', 'calf', 'chest', 'flanks', 'foot',
    'forearm', 'glutes', 'hand', 'neck', 'thigh', 'upper_arm'
  ];

  // Reference neutral profile weights matching core/geometry.py DEFAULT_TISSUE_PROFILE
  var DEFAULT_TISSUE_PROFILE = {
    abdomen: 1.00,
    back: 0.55,
    calf: 0.35,
    chest: 0.60,
    flanks: 0.65,
    foot: 0.15,
    forearm: 0.25,
    glutes: 0.70,
    hand: 0.12,
    neck: 0.45,
    thigh: 0.80,
    upper_arm: 0.55
  };

  function sstep(x, a, b) {
    var t = (x - a) / (b - a);
    if (t <= 0.0) return 0.0;
    if (t >= 1.0) return 1.0;
    return t * t * (3.0 - 2.0 * t);
  }

  function classifyBodySliderStage(sliderId, group) {
    if (sliderId === 'body.build.chest_width' || sliderId === 'body.chest.broadness') {
      return 'base';
    }
    if (sliderId === 'body.belly.protrusion' || sliderId === 'body.belly.pot') {
      return 'gravity_drape';
    }
    if (
      sliderId === 'body.build.tissue_strongman' ||
      sliderId === 'body.tissue.level' ||
      sliderId === 'body.chubby' ||
      sliderId === 'body.tissue.mass_smooth' ||
      (typeof group === 'string' && group.indexOf('body/tissue') === 0)
    ) {
      return 'tissue_field';
    }
    return 'muscle_field';
  }

  /**
   * Parse an AFSB v1 binary substrate pack into zero-copy TypedArray views.
   */
  function parseSubstratePack(buffer, meta) {
    var ab;
    var baseOffset = 0;
    var byteLength = 0;
    if (buffer instanceof ArrayBuffer) {
      ab = buffer;
      byteLength = buffer.byteLength;
    } else if (ArrayBuffer.isView(buffer)) {
      ab = buffer.buffer;
      baseOffset = buffer.byteOffset;
      byteLength = buffer.byteLength;
    } else {
      throw new Error('AFBodyComposer.parseSubstratePack: expected ArrayBuffer or TypedArray');
    }

    if (byteLength < HEADER_BYTES) {
      throw new Error('AFBodyComposer: substrate buffer too small (' + byteLength + ' bytes)');
    }

    var dv = new DataView(ab, baseOffset, byteLength);
    var magic = String.fromCharCode(
      dv.getUint8(0), dv.getUint8(1), dv.getUint8(2), dv.getUint8(3)
    );
    if (magic !== SUBSTRATE_MAGIC) {
      throw new Error('AFBodyComposer: invalid substrate magic ' + JSON.stringify(magic));
    }

    var version = dv.getUint32(4, true);
    if (version !== SUBSTRATE_VERSION) {
      throw new Error('AFBodyComposer: unsupported substrate version ' + version);
    }

    var vertexCount = dv.getUint32(8, true);
    var macroCount = dv.getUint32(12, true);
    var regionCount = dv.getUint32(16, true);
    var flags = dv.getUint32(20, true);

    var off = baseOffset + HEADER_BYTES;
    var end = baseOffset + byteLength;

    function readF32(count) {
      var bytes = count * 4;
      if (off + bytes > end) {
        throw new Error('AFBodyComposer: truncated float32 block in substrate pack');
      }
      var view;
      if ((off & 3) === 0) {
        view = new Float32Array(ab, off, count);
      } else {
        view = new Float32Array(ab.slice(off, off + bytes));
      }
      off += bytes;
      return view;
    }

    function readU8(count) {
      if (off + count > end) {
        throw new Error('AFBodyComposer: truncated uint8 block in substrate pack');
      }
      var view = new Uint8Array(ab, off, count);
      off += count;
      return view;
    }

    var muscleSubstrate = (flags & FLAG_MUSCLE) ? readF32(vertexCount * 3) : null;
    var tissueLin = (flags & FLAG_TISSUE_LIN) ? readF32(vertexCount * 3) : null;
    var tissueSag = (flags & FLAG_TISSUE_SAG) ? readF32(vertexCount * 3) : null;
    var postureTilt = (flags & FLAG_POSTURE_TILT) ? readF32(vertexCount * 3) : null;
    var torsoH = (flags & FLAG_TORSO_H) ? readF32(vertexCount) : null;
    var torsoTheta = (flags & FLAG_TORSO_THETA) ? readF32(vertexCount) : null;
    var macroWeights = (flags & FLAG_MACRO_WEIGHTS) ? readU8(vertexCount * macroCount) : null;
    var regionWeights = (flags & FLAG_REGION_WEIGHTS) ? readU8(vertexCount * regionCount) : null;
    var torsoMask = (flags & FLAG_TORSO_MASK) ? readU8(vertexCount) : null;

    // Precompute sin(theta), cos(theta), and abdominal dome mask once per base load
    var erX = null;
    var erZ = null;
    var abDome = null;
    if (torsoTheta && torsoH && torsoMask) {
      erX = new Float32Array(vertexCount);
      erZ = new Float32Array(vertexCount);
      abDome = new Float32Array(vertexCount);
      for (var i = 0; i < vertexCount; i++) {
        var th = torsoTheta[i];
        erX[i] = Math.sin(th);
        erZ[i] = Math.cos(th);
        if (torsoMask[i]) {
          var h = torsoH[i];
          abDome[i] =
            sstep(h, 0.34, 0.52) *
            (1.0 - sstep(h, 0.62, 0.78)) *
            (1.0 - sstep(Math.abs(th), 0.55, 1.35));
        }
      }
    }

    var macroNames = (meta && Array.isArray(meta.macro_names) && meta.macro_names.length === macroCount)
      ? meta.macro_names.slice()
      : DEFAULT_MACRO_NAMES.slice(0, macroCount);
    var regionNames = (meta && Array.isArray(meta.tissue_region_names) && meta.tissue_region_names.length === regionCount)
      ? meta.tissue_region_names.slice()
      : DEFAULT_REGION_NAMES.slice(0, regionCount);

    var abdomenIndex = regionNames.indexOf('abdomen');

    return {
      format: SUBSTRATE_MAGIC,
      version: version,
      vertexCount: vertexCount,
      macroCount: macroCount,
      regionCount: regionCount,
      flags: flags,
      macroNames: macroNames,
      regionNames: regionNames,
      abdomenIndex: abdomenIndex,
      muscleSubstrate: muscleSubstrate,
      tissueLin: tissueLin,
      tissueSag: tissueSag,
      postureTilt: postureTilt,
      torsoH: torsoH,
      torsoTheta: torsoTheta,
      macroWeights: macroWeights,
      regionWeights: regionWeights,
      torsoMask: torsoMask,
      erX: erX,
      erZ: erZ,
      abDome: abDome,
      hasMuscleSubstrate: Boolean(muscleSubstrate),
      hasTissueSubstrate: Boolean(tissueLin && tissueSag),
      hasPostureTilt: Boolean(postureTilt),
      hasMacroWeights: Boolean(macroWeights),
      hasRegionWeights: Boolean(regionWeights),
      hasTorsoCoords: Boolean(torsoH && torsoTheta && torsoMask)
    };
  }

  /**
   * Build unique undirected mesh edges and per-vertex Laplacian inverse degrees
   * from triangle indices once on body load.
   *
   * When restPositions is provided, coincident UV-seam-split vertices are
   * welded into canonical topological vertex IDs so circumferential wrap means
   * and graph Laplacian smoothing match the unsplit mesh with zero seam cracks.
   */
  function buildUniqueEdges(indices, vertexCount, restPositions) {
    if (!indices || !indices.length || !vertexCount) return null;
    var nv = vertexCount;
    var canonOf = null;
    var canonFirst = null;
    var isCanonical = null;
    var cCount = nv;

    if (restPositions && restPositions.length >= nv * 3) {
      var posMap = new Map();
      canonOf = new Int32Array(nv);
      isCanonical = new Uint8Array(nv);
      var firstList = [];
      for (var vi = 0; vi < nv; vi++) {
        var vi3 = vi * 3;
        var pk = restPositions[vi3] + ',' + restPositions[vi3 + 1] + ',' + restPositions[vi3 + 2];
        var cid = posMap.get(pk);
        if (cid === undefined) {
          cid = firstList.length;
          posMap.set(pk, cid);
          firstList.push(vi);
          isCanonical[vi] = 1;
        }
        canonOf[vi] = cid;
      }
      cCount = firstList.length;
      if (cCount < nv) {
        canonFirst = new Int32Array(firstList);
      } else {
        canonOf = null;
        isCanonical = null;
      }
    }

    var seen = new Set();
    var e0List = [];
    var e1List = [];

    function addEdge(a, b) {
      if (a < 0 || b < 0 || a >= nv || b >= nv) return;
      var ca = canonOf ? canonOf[a] : a;
      var cb = canonOf ? canonOf[b] : b;
      if (ca === cb) return;
      var u = ca < cb ? ca : cb;
      var v = ca < cb ? cb : ca;
      var key = u * cCount + v;
      if (!seen.has(key)) {
        seen.add(key);
        e0List.push(u);
        e1List.push(v);
      }
    }

    for (var i = 0; i + 2 < indices.length; i += 3) {
      var a = indices[i];
      var b = indices[i + 1];
      var c = indices[i + 2];
      addEdge(a, b);
      addEdge(b, c);
      addEdge(c, a);
    }

    var eCount = e0List.length;
    var e0 = new Int32Array(eCount);
    var e1 = new Int32Array(eCount);
    var deg = new Float32Array(cCount);
    deg.fill(1.0);
    for (var j = 0; j < eCount; j++) {
      var u = e0List[j];
      var v = e1List[j];
      e0[j] = u;
      e1[j] = v;
      deg[u] += 1.0;
      deg[v] += 1.0;
    }

    var invDeg = new Float32Array(cCount);
    for (var k = 0; k < cCount; k++) {
      invDeg[k] = 1.0 / deg[k];
    }

    return {
      e0: e0,
      e1: e1,
      invDeg: invDeg,
      edgeCount: eCount,
      vertexCount: nv,
      canonCount: cCount,
      canonOf: canonOf,
      canonFirst: canonFirst,
      isCanonical: isCanonical
    };
  }

  function createScratchBuffers(vertexCount) {
    return {
      vertexCount: vertexCount,
      mfac: new Float32Array(vertexCount),
      tfacMacro: new Float32Array(vertexCount),
      rfac: new Float32Array(vertexCount),
      stageInc: new Float32Array(vertexCount * 3),
      boostX: new Float32Array(vertexCount),
      boostZ: new Float32Array(vertexCount),
      lapAccX: new Float32Array(vertexCount),
      lapAccZ: new Float32Array(vertexCount)
    };
  }

  /**
   * Mirror of core/geometry.py:enforce_circumferential_wrap in glTF Y-up space.
   * Mutates tissueInc in place when flank radial gain is below the wrap floor.
   */
  function enforceCircumferentialWrap(substrates, tissueInc, derived, edges, floorRatio, scratch) {
    if (!substrates || !substrates.hasTorsoCoords) return false;
    var n = substrates.vertexCount;
    var h = substrates.torsoH;
    var th = substrates.torsoTheta;
    var mask = substrates.torsoMask;
    var erX = substrates.erX;
    var erZ = substrates.erZ;
    var floor = typeof floorRatio === 'number' ? floorRatio : 0.40;
    var isCanonical = (edges && edges.isCanonical && edges.isCanonical.length === n) ? edges.isCanonical : null;
    var canonOf = (edges && edges.canonOf && edges.canonOf.length === n) ? edges.canonOf : null;
    var canonFirst = (edges && edges.canonFirst) ? edges.canonFirst : null;
    var cCount = (canonOf && canonFirst && edges.canonCount < n) ? edges.canonCount : n;

    var buf = (scratch && scratch.vertexCount === n) ? scratch : createScratchBuffers(n);
    var boostX = buf.boostX;
    var boostZ = buf.boostZ;
    boostX.fill(0.0);
    boostZ.fill(0.0);

    var bands = [
      ['waist', 'abdomen', 0.44, 0.70],
      ['chest', 'chest', 0.70, 0.94]
    ];
    var anyBoost = false;

    for (var bi = 0; bi < bands.length; bi++) {
      var bandName = bands[bi][0];
      var frontReg = bands[bi][1];
      var hLo = bands[bi][2];
      var hHi = bands[bi][3];

      var frontT = derived && typeof derived['tissue.' + frontReg] === 'number'
        ? derived['tissue.' + frontReg]
        : 0.0;
      if (frontT < 0.05) continue;

      var wrapFactor = derived && typeof derived['wrap.factor.' + bandName] === 'number'
        ? derived['wrap.factor.' + bandName]
        : 0.35;

      var frontSum = 0.0;
      var frontCnt = 0;
      var sideSum = 0.0;
      var sideCnt = 0;

      for (var i = 0; i < n; i++) {
        if (isCanonical && !isCanonical[i]) continue;
        if (!mask[i]) continue;
        var hi = h[i];
        if (hi < hLo || hi >= hHi) continue;
        var ath = Math.abs(th[i]);
        if (ath <= 0.65) {
          var drF = tissueInc[i * 3] * erX[i] + tissueInc[i * 3 + 2] * erZ[i];
          if (drF > 0.0) frontSum += drF;
          frontCnt++;
        } else if (ath >= 0.95 && ath <= 2.05) {
          var drS = tissueInc[i * 3] * erX[i] + tissueInc[i * 3 + 2] * erZ[i];
          if (drS > 0.0) sideSum += drS;
          sideCnt++;
        }
      }

      if (frontCnt < 8 || sideCnt < 8) continue;
      var drFront = frontSum / frontCnt;
      if (drFront <= 1e-5) continue;
      var drSide = sideSum / sideCnt;

      var reqRatio = wrapFactor * 0.55;
      if (frontT >= 0.30 && reqRatio < floor) {
        reqRatio = floor;
      }
      var targetSide = drFront * reqRatio;
      if (drSide < targetSide) {
        var deficit = targetSide - drSide;
        for (var v = 0; v < n; v++) {
          if (isCanonical && !isCanonical[v]) continue;
          if (!mask[v]) continue;
          var hv = h[v];
          var hBell = sstep(hv, hLo - 0.08, hLo + 0.05) * (1.0 - sstep(hv, hHi - 0.05, hHi + 0.08));
          if (hBell <= 0.0) continue;
          var athv = Math.abs(th[v]);
          var thBell = sstep(athv, 0.65, 1.15) * (1.0 - sstep(athv, 1.85, 2.35));
          if (thBell <= 0.0) continue;
          var wFlank = deficit * hBell * thBell;
          boostX[v] += wFlank * erX[v];
          boostZ[v] += wFlank * erZ[v];
        }
        anyBoost = true;
      }
    }

    if (!anyBoost) return false;

    if (canonOf && canonFirst && cCount < n) {
      for (var ci = 0; ci < cCount; ci++) {
        var fv = canonFirst[ci];
        boostX[ci] = boostX[fv];
        boostZ[ci] = boostZ[fv];
      }
    }

    if (edges && edges.edgeCount > 0) {
      var e0 = edges.e0;
      var e1 = edges.e1;
      var invDeg = edges.invDeg;
      var eCount = edges.edgeCount;
      var accX = buf.lapAccX;
      var accZ = buf.lapAccZ;

      for (var iter = 0; iter < 4; iter++) {
        for (var ci2 = 0; ci2 < cCount; ci2++) {
          accX[ci2] = boostX[ci2];
          accZ[ci2] = boostZ[ci2];
        }
        for (var e = 0; e < eCount; e++) {
          var u = e0[e];
          var w = e1[e];
          accX[u] += boostX[w];
          accX[w] += boostX[u];
          accZ[u] += boostZ[w];
          accZ[w] += boostZ[u];
        }
        for (var k = 0; k < cCount; k++) {
          var id = invDeg[k];
          boostX[k] = accX[k] * id;
          boostZ[k] = accZ[k] * id;
        }
      }
    }

    if (canonOf && canonFirst && cCount < n) {
      for (var p = 0; p < n; p++) {
        var cp = canonOf[p];
        var p3 = p * 3;
        tissueInc[p3] += boostX[cp];
        tissueInc[p3 + 2] += boostZ[cp];
      }
    } else {
      for (var p2 = 0; p2 < n; p2++) {
        var p23 = p2 * 3;
        tissueInc[p23] += boostX[p2];
        tissueInc[p23 + 2] += boostZ[p2];
      }
    }
    return true;
  }

  function accumulateMorphUniform(out, linDelta, sagDelta, val, gamma, scale) {
    if (Math.abs(scale) < 1e-18 || Math.abs(val) < 1e-18) return false;
    var wBase = sagDelta ? Math.min(val, 1.0) : val;
    var linCoeff = scale * wBase;
    var sagCoeff = (sagDelta && wBase > 0.0) ? (scale * Math.pow(wBase, gamma)) : 0.0;
    var len = out.length;
    if (sagCoeff !== 0.0) {
      for (var i = 0; i < len; i++) {
        out[i] += linCoeff * linDelta[i] + sagCoeff * sagDelta[i];
      }
    } else {
      for (var j = 0; j < len; j++) {
        out[j] += linCoeff * linDelta[j];
      }
    }
    return true;
  }

  function accumulateMorphPerVertex(out, linDelta, sagDelta, val, gamma, pvs) {
    if (Math.abs(val) < 1e-18) return false;
    var wBase = sagDelta ? Math.min(val, 1.0) : val;
    var sagCoeff = (sagDelta && wBase > 0.0) ? Math.pow(wBase, gamma) : 0.0;
    var n = pvs.length;
    if (sagCoeff !== 0.0) {
      for (var i = 0; i < n; i++) {
        var s = pvs[i];
        var i3 = i * 3;
        var scLin = wBase * s;
        var scSag = sagCoeff * s;
        out[i3] += scLin * linDelta[i3] + scSag * sagDelta[i3];
        out[i3 + 1] += scLin * linDelta[i3 + 1] + scSag * sagDelta[i3 + 1];
        out[i3 + 2] += scLin * linDelta[i3 + 2] + scSag * sagDelta[i3 + 2];
      }
    } else {
      for (var j = 0; j < n; j++) {
        var sc = wBase * pvs[j];
        var j3 = j * 3;
        out[j3] += sc * linDelta[j3];
        out[j3 + 1] += sc * linDelta[j3 + 1];
        out[j3 + 2] += sc * linDelta[j3 + 2];
      }
    }
    return true;
  }

  /**
   * Evaluate staged CPU body composition matching Core compose_body_fields()
   * (without iterative fold repair) in glTF 2.0 Y-up coordinates.
   */
  function composeBodyPositions(params) {
    var basePositions = params.basePositions;
    var morphDeltas = params.morphDeltas || {};
    var morphMeta = params.morphMeta || {};
    var sliderGroups = params.sliderGroups || {};
    var substrates = params.substrates || null;
    var effectiveSliders = params.effectiveSliders || {};
    var derived = params.derived || {};
    var bellyVariant = params.bellyVariant || null;
    var wrapFloorRatio = typeof params.wrapFloorRatio === 'number' ? params.wrapFloorRatio : 0.40;
    var tissueProfile = params.tissueProfile || DEFAULT_TISSUE_PROFILE;
    var edges = params.edges || null;

    var n = (basePositions.length / 3) | 0;
    var out = (params.outPositions && params.outPositions.length === basePositions.length)
      ? params.outPositions
      : new Float32Array(basePositions.length);
    var scratch = (params.scratch && params.scratch.vertexCount === n)
      ? params.scratch
      : createScratchBuffers(n);

    var mfac = scratch.mfac;
    var tfacMacro = scratch.tfacMacro;
    var rfac = scratch.rfac;
    var stageInc = scratch.stageInc;
    var inv255 = 1.0 / 255.0;

    // 1. Per-vertex mfac and rfac from derived distribution.* and tissue.*
    if (substrates && substrates.macroWeights && substrates.vertexCount === n) {
      var mw = substrates.macroWeights;
      var mCount = substrates.macroCount;
      var mNames = substrates.macroNames;
      var mVec = new Float64Array(mCount);
      var tMacroVec = new Float64Array(mCount);
      for (var mi = 0; mi < mCount; mi++) {
        var mn = mNames[mi];
        var mv = derived['distribution.muscle.' + mn];
        var tv = derived['distribution.tissue.' + mn];
        mVec[mi] = typeof mv === 'number' ? mv : 1.0;
        tMacroVec[mi] = typeof tv === 'number' ? tv : 1.0;
      }
      if (mCount === 4) {
        var m0 = mVec[0] * inv255, m1 = mVec[1] * inv255, m2 = mVec[2] * inv255, m3 = mVec[3] * inv255;
        var t0 = tMacroVec[0] * inv255, t1 = tMacroVec[1] * inv255, t2 = tMacroVec[2] * inv255, t3 = tMacroVec[3] * inv255;
        for (var vi = 0; vi < n; vi++) {
          var o4 = vi * 4;
          var w0 = mw[o4], w1 = mw[o4 + 1], w2 = mw[o4 + 2], w3 = mw[o4 + 3];
          mfac[vi] = w0 * m0 + w1 * m1 + w2 * m2 + w3 * m3;
          tfacMacro[vi] = w0 * t0 + w1 * t1 + w2 * t2 + w3 * t3;
        }
      } else {
        for (var vi2 = 0; vi2 < n; vi2++) {
          var ms = 0.0, ts = 0.0;
          var baseM = vi2 * mCount;
          for (var mk = 0; mk < mCount; mk++) {
            var wk = mw[baseM + mk] * inv255;
            ms += wk * mVec[mk];
            ts += wk * tMacroVec[mk];
          }
          mfac[vi2] = ms;
          tfacMacro[vi2] = ts;
        }
      }
    } else {
      mfac.fill(1.0);
      tfacMacro.fill(1.0);
    }

    var tLevel = typeof derived['tissue.level'] === 'number' ? derived['tissue.level'] : 0.0;
    if (tLevel > 1e-12 && substrates && substrates.regionWeights && substrates.vertexCount === n) {
      var rw = substrates.regionWeights;
      var rCount = substrates.regionCount;
      var rNames = substrates.regionNames;
      var rVec = new Float64Array(rCount);
      for (var ri = 0; ri < rCount; ri++) {
        var rn = rNames[ri];
        var refW = tissueProfile[rn] !== undefined ? tissueProfile[rn] : 0.5;
        var denom = Math.max(tLevel * refW, 1e-12);
        var actualT = typeof derived['tissue.' + rn] === 'number' ? derived['tissue.' + rn] : (tLevel * refW);
        rVec[ri] = (actualT / denom) * inv255;
      }
      for (var v = 0; v < n; v++) {
        var rs = 0.0;
        var baseR = v * rCount;
        for (var rk = 0; rk < rCount; rk++) {
          var wkr = rw[baseR + rk];
          if (wkr !== 0) rs += wkr * rVec[rk];
        }
        rfac[v] = rs;
      }
    } else {
      rfac.set(tfacMacro);
    }

    // 2. Partition active instanced body sliders by composition stage
    var stageItems = {
      base: [],
      muscle_field: [],
      tissue_field: [],
      gravity_drape: []
    };
    var appliedSet = Object.create(null);

    var sids = Object.keys(effectiveSliders).sort();
    for (var si = 0; si < sids.length; si++) {
      var sid = sids[si];
      if (sid.indexOf('head.') === 0) continue;
      var rawVal = Number(effectiveSliders[sid]);
      if (!Number.isFinite(rawVal) || Math.abs(rawVal) < 1e-12) continue;
      var spec = morphMeta[sid];
      if (!spec) continue;

      var linName = spec.lin_target;
      if (sid === 'body.belly.protrusion' && bellyVariant && spec.variants && spec.variants[bellyVariant]) {
        linName = spec.variants[bellyVariant];
      }
      var linDelta = morphDeltas[linName];
      if (!linDelta) continue;
      var sagDelta = spec.sag_target ? (morphDeltas[spec.sag_target] || null) : null;
      var gamma = typeof spec.gamma === 'number' ? spec.gamma : 2.0;
      var clampedVal = sagDelta ? Math.min(rawVal, 2.0) : Math.min(rawVal, 1.0);

      var st = classifyBodySliderStage(sid, sliderGroups[sid] || '');
      if (!stageItems[st]) st = 'gravity_drape';
      stageItems[st].push({
        sid: sid,
        val: clampedVal,
        linDelta: linDelta,
        sagDelta: sagDelta,
        gamma: gamma
      });
      appliedSet[sid] = true;
    }

    var hasExplicitMuscleCore = Boolean(
      appliedSet['body.build.muscle'] || appliedSet['body.build.bara_strongman']
    );
    var hasExplicitWholeTissue = Boolean(
      appliedSet['body.build.tissue_strongman'] || appliedSet['body.build.bara_strongman']
    );

    out.set(basePositions);
    var bodyMoved = false;

    // 3. Stage 1: base
    var chestMf = typeof derived['distribution.muscle.chest'] === 'number'
      ? derived['distribution.muscle.chest']
      : 1.0;
    for (var bi = 0; bi < stageItems.base.length; bi++) {
      var bItem = stageItems.base[bi];
      if (accumulateMorphUniform(out, bItem.linDelta, bItem.sagDelta, bItem.val, bItem.gamma, chestMf)) {
        bodyMoved = true;
      }
    }

    // 4. Stage 2: muscle_field
    for (var mui = 0; mui < stageItems.muscle_field.length; mui++) {
      var mItem = stageItems.muscle_field[mui];
      if (accumulateMorphPerVertex(out, mItem.linDelta, mItem.sagDelta, mItem.val, mItem.gamma, mfac)) {
        bodyMoved = true;
      }
    }
    var rawM = Number(effectiveSliders['body.muscle'] || 0.0);
    if (
      Number.isFinite(rawM) &&
      Math.abs(rawM) >= 1e-12 &&
      !hasExplicitMuscleCore &&
      substrates &&
      substrates.muscleSubstrate &&
      substrates.vertexCount === n
    ) {
      var mSub = substrates.muscleSubstrate;
      for (var mvIdx = 0; mvIdx < n; mvIdx++) {
        var msScale = rawM * mfac[mvIdx];
        var mv3 = mvIdx * 3;
        out[mv3] += msScale * mSub[mv3];
        out[mv3 + 1] += msScale * mSub[mv3 + 1];
        out[mv3 + 2] += msScale * mSub[mv3 + 2];
      }
      appliedSet['body.muscle'] = true;
      bodyMoved = true;
    }

    // 5. Stage 3: tissue_field + enforce_circumferential_wrap
    var hasTissueInc = false;
    stageInc.fill(0.0);

    for (var ti = 0; ti < stageItems.tissue_field.length; ti++) {
      var tItem = stageItems.tissue_field[ti];
      if (accumulateMorphPerVertex(stageInc, tItem.linDelta, tItem.sagDelta, tItem.val, tItem.gamma, rfac)) {
        hasTissueInc = true;
      }
    }

    if (
      tLevel > 1e-12 &&
      !hasExplicitWholeTissue &&
      substrates &&
      substrates.tissueLin &&
      substrates.tissueSag &&
      substrates.vertexCount === n
    ) {
      var tLin = substrates.tissueLin;
      var tSag = substrates.tissueSag;
      var tSq = tLevel * tLevel;
      var attenBelly = Boolean(appliedSet['body.belly.protrusion'] && substrates.regionWeights && substrates.abdomenIndex >= 0);
      var bellyW = attenBelly ? Math.min(1.0, Math.abs(Number(effectiveSliders['body.belly.protrusion'] || 0.0))) : 0.0;
      var abIdx = substrates.abdomenIndex;
      var rwArr = substrates.regionWeights;
      var rCnt = substrates.regionCount;

      if (attenBelly && bellyW > 1e-12) {
        for (var tvIdx = 0; tvIdx < n; tvIdx++) {
          var abW = rwArr[tvIdx * rCnt + abIdx] * inv255;
          var rScale = rfac[tvIdx] * (1.0 - bellyW * abW);
          var tv3 = tvIdx * 3;
          stageInc[tv3] += (tLevel * tLin[tv3] + tSq * tSag[tv3]) * rScale;
          stageInc[tv3 + 1] += (tLevel * tLin[tv3 + 1] + tSq * tSag[tv3 + 1]) * rScale;
          stageInc[tv3 + 2] += (tLevel * tLin[tv3 + 2] + tSq * tSag[tv3 + 2]) * rScale;
        }
      } else {
        for (var tvIdx2 = 0; tvIdx2 < n; tvIdx2++) {
          var rScale2 = rfac[tvIdx2];
          var tv32 = tvIdx2 * 3;
          stageInc[tv32] += (tLevel * tLin[tv32] + tSq * tSag[tv32]) * rScale2;
          stageInc[tv32 + 1] += (tLevel * tLin[tv32 + 1] + tSq * tSag[tv32 + 1]) * rScale2;
          stageInc[tv32 + 2] += (tLevel * tLin[tv32 + 2] + tSq * tSag[tv32 + 2]) * rScale2;
        }
      }
      hasTissueInc = true;

      var tissueDrivers = ['body.tissue.level', 'body.chubby', 'body.tissue.mass_smooth', 'body.belly.pot'];
      for (var dIdx = 0; dIdx < tissueDrivers.length; dIdx++) {
        var dSid = tissueDrivers[dIdx];
        if (Math.abs(Number(effectiveSliders[dSid] || 0.0)) >= 1e-12) {
          appliedSet[dSid] = true;
        }
      }
    }

    if (hasTissueInc) {
      enforceCircumferentialWrap(substrates, stageInc, derived, edges, wrapFloorRatio, scratch);
      for (var p = 0; p < out.length; p++) {
        out[p] += stageInc[p];
      }
      bodyMoved = true;
    }

    // 6. Stage 4: gravity_drape (power belly core/drape routing + posture_tilt)
    var coreShare = typeof derived['power_belly.core_share'] === 'number'
      ? derived['power_belly.core_share']
      : 0.0;
    var drapeShare = typeof derived['power_belly.drape_share'] === 'number'
      ? derived['power_belly.drape_share']
      : 1.0;
    var tiltDeg = typeof derived['power_belly.tilt_deg'] === 'number'
      ? derived['power_belly.tilt_deg']
      : 0.0;

    for (var gi = 0; gi < stageItems.gravity_drape.length; gi++) {
      var gItem = stageItems.gravity_drape[gi];
      var gVal = gItem.val;
      var gLin = gItem.linDelta;
      var gSag = gItem.sagDelta;
      var gGamma = gItem.gamma;

      if (gItem.sid === 'body.belly.protrusion' && (Math.abs(coreShare) > 1e-12 || Math.abs(tiltDeg) > 1e-12) && gSag) {
        var wBase = Math.min(gVal, 1.0);
        var sagW = wBase > 0.0 ? Math.pow(wBase, gGamma) : 0.0;
        var absVal = Math.abs(gVal);
        // Combined linear & sag weights after blending drapeShare * d_drape + coreShare * d_core:
        //   linWeight = (drapeShare + coreShare) * wBase
        //   sagWeight = (drapeShare + 0.20 * coreShare) * sagW
        var linWeight = (drapeShare + coreShare) * wBase;
        var sagWeight = (drapeShare + 0.20 * coreShare) * sagW;
        var abDome = (substrates && substrates.vertexCount === n) ? substrates.abDome : null;
        var pTilt = (substrates && substrates.vertexCount === n && Math.abs(tiltDeg) > 1e-12)
          ? substrates.postureTilt
          : null;
        var domeY = coreShare * 0.016 * absVal; // Frame-1 Z (+up) -> glTF Y
        var domeZ = coreShare * 0.014 * gVal;   // Frame-1 Y (+fwd) -> glTF Z
        var tiltScale = tiltDeg * absVal;

        for (var gv = 0; gv < n; gv++) {
          var r = rfac[gv];
          var g3 = gv * 3;
          var rx = linWeight * gLin[g3] + sagWeight * gSag[g3];
          var ry = linWeight * gLin[g3 + 1] + sagWeight * gSag[g3 + 1];
          var rz = linWeight * gLin[g3 + 2] + sagWeight * gSag[g3 + 2];
          if (abDome) {
            var dome = abDome[gv];
            if (dome !== 0.0) {
              ry += domeY * dome;
              rz += domeZ * dome;
            }
          }
          if (pTilt) {
            rx += tiltScale * pTilt[g3];
            ry += tiltScale * pTilt[g3 + 1];
            rz += tiltScale * pTilt[g3 + 2];
          }
          out[g3] += rx * r;
          out[g3 + 1] += ry * r;
          out[g3 + 2] += rz * r;
        }
        bodyMoved = true;
      } else {
        if (accumulateMorphPerVertex(out, gLin, gSag, gVal, gGamma, rfac)) {
          bodyMoved = true;
        }
      }
    }

    // Power-belly fallback via body.belly.pot when body.belly.protrusion is absent
    var potW = Number(effectiveSliders['body.belly.pot'] || 0.0);
    if (
      !appliedSet['body.belly.protrusion'] &&
      Number.isFinite(potW) &&
      Math.abs(potW) >= 1e-12 &&
      (Math.abs(coreShare) > 1e-12 || Math.abs(tiltDeg) > 1e-12) &&
      substrates &&
      substrates.postureTilt &&
      substrates.vertexCount === n
    ) {
      var pt = substrates.postureTilt;
      var potTiltScale = tiltDeg * Math.abs(potW);
      for (var pv = 0; pv < out.length; pv++) {
        out[pv] += potTiltScale * pt[pv];
      }
      appliedSet['body.belly.pot'] = true;
      bodyMoved = true;
    }

    // Mark body.distribution as applied whenever it steered active body geometry
    var distVal = Number(effectiveSliders['body.distribution'] || 0.0);
    if (
      Number.isFinite(distVal) &&
      Math.abs(distVal) >= 1e-12 &&
      bodyMoved &&
      substrates &&
      substrates.macroWeights
    ) {
      appliedSet['body.distribution'] = true;
    }

    return {
      positions: out,
      applied: Object.keys(appliedSet).sort(),
      bodyMoved: bodyMoved,
      usedSubstrates: Boolean(substrates && substrates.vertexCount === n)
    };
  }

  /**
   * Determine which coupled driver sliders have actual backing geometry or
   * loaded substrates on the active base body.
   */
  function resolveSupportedCoupledDrivers(instancedSet, substrates, couplings, cpuComposed) {
    var supported = new Set();
    var inst = instancedSet instanceof Set ? instancedSet : new Set(instancedSet || []);
    var hasSub = Boolean(cpuComposed && substrates);
    var hasMuscleSub = Boolean(hasSub && substrates.hasMuscleSubstrate);
    var hasTissueSub = Boolean(hasSub && substrates.hasTissueSubstrate);
    var hasPostureTilt = Boolean(hasSub && substrates.hasPostureTilt);
    var hasMacroW = Boolean(hasSub && substrates.hasMacroWeights);

    if (inst.has('body.muscle') || hasMuscleSub) {
      supported.add('body.muscle');
    }

    var hasWholeTissueTarget = inst.has('body.build.tissue_strongman') || inst.has('body.build.bara_strongman');
    if (hasTissueSub || hasWholeTissueTarget) {
      supported.add('body.tissue.level');
      supported.add('body.chubby');
      supported.add('body.tissue.mass_smooth');
    }

    if (hasMacroW) {
      supported.add('body.distribution');
    }

    if (inst.has('body.belly.pot') || hasTissueSub || hasPostureTilt) {
      supported.add('body.belly.pot');
    }

    // Gate dial_expand drivers (e.g. body.definition.dial) on whether at least one
    // expanded target has instanced geometry OR is backed by loaded tissue substrates.
    var dialTargetsChecked = false;
    if (Array.isArray(couplings)) {
      for (var i = 0; i < couplings.length; i++) {
        var rec = couplings[i];
        if (!rec || rec.kind !== 'dial_expand' || !rec.params || !rec.params.driver) continue;
        var driver = rec.params.driver;
        var targets = Object.keys(rec.params.targets || {});
        if (driver === 'body.definition.dial') dialTargetsChecked = true;
        var anyBacked = targets.some(function (tSid) {
          return inst.has(tSid) || supported.has(tSid);
        });
        if (anyBacked) {
          supported.add(driver);
        }
      }
    }
    if (!dialTargetsChecked) {
      var defTargets = [
        'body.definition.back',
        'body.definition.flat_abs',
        'body.definition.pecs_crease',
        'body.definition.traps_valleys',
        'body.definition.vline'
      ];
      if (hasTissueSub || defTargets.some(function (s) { return inst.has(s); })) {
        supported.add('body.definition.dial');
      }
    }

    return supported;
  }

  var api = {
    SUBSTRATE_MAGIC: SUBSTRATE_MAGIC,
    SUBSTRATE_VERSION: SUBSTRATE_VERSION,
    DEFAULT_FIELD_ORDER: DEFAULT_FIELD_ORDER,
    DEFAULT_TISSUE_PROFILE: DEFAULT_TISSUE_PROFILE,
    classifyBodySliderStage: classifyBodySliderStage,
    parseSubstratePack: parseSubstratePack,
    buildUniqueEdges: buildUniqueEdges,
    createScratchBuffers: createScratchBuffers,
    enforceCircumferentialWrap: enforceCircumferentialWrap,
    composeBodyPositions: composeBodyPositions,
    resolveSupportedCoupledDrivers: resolveSupportedCoupledDrivers
  };

  global.AFBodyComposer = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
