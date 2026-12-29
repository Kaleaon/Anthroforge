/* AnthroForge Shared Studio Sculpt & Welded Loft Module (AFSculpt)
 *
 * Shared across Desktop Studio (anthroforge-v2/anthroforge_3d_pro_v2.html)
 * and Telegram Mini App (anthroforge-app/telegram-miniapp/index.html).
 *
 * Capabilities:
 * 1. Single-manifold welded cross-section lofts (0 duplicate +X seam verts,
 *    0 DOUBLESIDE shell delamination, X-mirrored quad diagonals, outward normals).
 * 2. Planar & structuring brush suite per SCULPT.md:L58-L77:
 *    clay_strips, scrape, flatten, crease, pinch, grab, inflate, deflate,
 *    smooth, and mask (per-vertex .sculpt_mask weights in [0, 1]).
 * 3. Symmetric drag-delta grab with negated -X mirrored delta and view-plane
 *    tracking (zero radial pinch collapse, < 0.005 mm X symmetry residual).
 * 4. Analytic skull thickness floors (ANATOMY.md:L141-L154) and eyeIris
 *    orbital ellipsoid floors (ellipsoid_ratio >= 1.05), plus x = 0 midline
 *    guardrail against sagittal self-intersection.
 * 5. Full facial submesh coverage (headSnoutLoft, mandibleLoft, rhinarium,
 *    beakHook, protoVisorLoft, protoCowlLoft, protoCheek_*) and 4-bone LBS
 *    bind-space pose compensation (0.0 mm drift during idle animation).
 * 6. Compact sparse delta serialization for identity.head_sculpt compatible
 *    with core/character.py and AF1- share codes.
 */
(function (global) {
  'use strict';

  var TOOLS = [
    { id: 'clay_strips', label: 'Clay Strips', shortLabel: 'Clay', group: 'planar' },
    { id: 'scrape', label: 'Scrape (Planar)', shortLabel: 'Scrape', group: 'planar' },
    { id: 'flatten', label: 'Flatten (Planar)', shortLabel: 'Flatten', group: 'planar' },
    { id: 'crease', label: 'Crease', shortLabel: 'Crease', group: 'structure' },
    { id: 'pinch', label: 'Pinch', shortLabel: 'Pinch', group: 'structure' },
    { id: 'grab', label: 'Grab / Drag', shortLabel: 'Grab', group: 'form' },
    { id: 'inflate', label: 'Inflate', shortLabel: 'Inflate', group: 'volume' },
    { id: 'deflate', label: 'Deflate', shortLabel: 'Deflate', group: 'volume' },
    { id: 'smooth', label: 'Smooth', shortLabel: 'Smooth', group: 'relax' },
    { id: 'mask', label: 'Mask (.sculpt_mask)', shortLabel: 'Mask', group: 'protect' }
  ];

  var TOOL_IDS = new Set(TOOLS.map(function (t) { return t.id; }));
  var TOOL_ALIASES = {
    clay: 'clay_strips',
    claystrips: 'clay_strips',
    planar: 'flatten',
    draw: 'clay_strips',
    push: 'grab'
  };

  var EYE_FLOOR_MIN_RATIO = 1.05;
  var EYE_FLOOR_CLAMP_RATIO = 1.056;
  var EYE_SOCKET_SEAT_RATIO = 1.062;
  var MIDLINE_EPS = 1e-5;
  var SPARSE_DELTA_EPS = 2e-6;
  var SPARSE_QUANT_SCALE = 250000;
  var MAX_UNDO_STEPS = 30;

  function resolveTool(tool) {
    if (!tool || typeof tool !== 'string') return 'inflate';
    var key = tool.trim().toLowerCase();
    if (TOOL_IDS.has(key)) return key;
    if (TOOL_ALIASES[key]) return TOOL_ALIASES[key];
    return 'inflate';
  }

  function isEyeFloorMesh(meshName) {
    return typeof meshName === 'string' &&
      (/^(eyeIris_|protoEye_)/i.test(meshName) ||
       /^head_v5__(Eyeball|Iris)_[LR]$/i.test(meshName));
  }

  function isProtectedHeadSubmesh(meshName) {
    return typeof meshName === 'string' &&
      (/(eyeIris|eyeCornea|eyeLid|eyePupil|protoEye|lowerFang|fang|tooth|teeth|mouthTube)/i.test(meshName) ||
       /^head_v5__(Eyeball|Iris|Eyelid|LidMargin|Pupil|TeethLower|TeethUpper)/i.test(meshName));
  }

  function isSculptableFacialMesh(meshName, boneName) {
    if (boneName !== 'Head' && boneName !== 'Jaw') return false;
    if (!meshName || isProtectedHeadSubmesh(meshName)) return false;
    if (/^head_v5__/i.test(meshName)) {
      return /^head_v5__(TissueHead|Jaw|NoseLeather)$/i.test(meshName);
    }
    return /^(headSnoutLoft|mandibleLoft|rhinarium|beakHook|protoVisorLoft|protoCowlLoft|protoCheek_)/i.test(meshName) ||
      /head|snout|muzzle|mandible|jaw|rhinarium|beak|visor|cowl|cheek/i.test(meshName);
  }

  // --------------------------------------------------------------------------
  // Fast zero-allocation normal computation & mesh topology helpers
  // --------------------------------------------------------------------------

  function computeNormalsInto(positions, indices, outNormals, normalSign) {
    var sgn = (normalSign === -1) ? -1 : 1;
    outNormals.fill(0);
    var triCount = indices.length;
    for (var t = 0; t < triCount; t += 3) {
      var i0 = indices[t] * 3;
      var i1 = indices[t + 1] * 3;
      var i2 = indices[t + 2] * 3;
      var e1x = positions[i1] - positions[i0];
      var e1y = positions[i1 + 1] - positions[i0 + 1];
      var e1z = positions[i1 + 2] - positions[i0 + 2];
      var e2x = positions[i2] - positions[i0];
      var e2y = positions[i2 + 1] - positions[i0 + 1];
      var e2z = positions[i2 + 2] - positions[i0 + 2];
      // Left-handed Babylon.js convention matches (p1-p2) x (p3-p2) == -(e1 x e2);
      // right-handed CCW authored GLB meshes pass normalSign = -1 for outward normals.
      var nx = -sgn * (e1y * e2z - e1z * e2y);
      var ny = -sgn * (e1z * e2x - e1x * e2z);
      var nz = -sgn * (e1x * e2y - e1y * e2x);
      outNormals[i0] += nx; outNormals[i0 + 1] += ny; outNormals[i0 + 2] += nz;
      outNormals[i1] += nx; outNormals[i1 + 1] += ny; outNormals[i1 + 2] += nz;
      outNormals[i2] += nx; outNormals[i2 + 1] += ny; outNormals[i2 + 2] += nz;
    }
    var nLen = outNormals.length;
    for (var k = 0; k < nLen; k += 3) {
      var lx = outNormals[k], ly = outNormals[k + 1], lz = outNormals[k + 2];
      var inv = lx * lx + ly * ly + lz * lz;
      if (inv > 1e-20) {
        inv = 1.0 / Math.sqrt(inv);
        outNormals[k] = lx * inv;
        outNormals[k + 1] = ly * inv;
        outNormals[k + 2] = lz * inv;
      } else {
        outNormals[k] = 0;
        outNormals[k + 1] = 1;
        outNormals[k + 2] = 0;
      }
    }
    return outNormals;
  }

  function buildVertexIncidentTrianglesCSR(numVerts, indices) {
    var numTris = (indices.length / 3) | 0;
    var counts = new Int32Array(numVerts);
    for (var t = 0; t < numTris; t++) {
      var b = t * 3;
      counts[indices[b]]++;
      counts[indices[b + 1]]++;
      counts[indices[b + 2]]++;
    }
    var offsets = new Int32Array(numVerts + 1);
    var total = 0;
    for (var v = 0; v < numVerts; v++) {
      offsets[v] = total;
      total += counts[v];
    }
    offsets[numVerts] = total;
    var cursor = new Int32Array(numVerts);
    for (var c = 0; c < numVerts; c++) cursor[c] = offsets[c];
    var triIndices = new Int32Array(total);
    for (var t2 = 0; t2 < numTris; t2++) {
      var b2 = t2 * 3;
      var i0 = indices[b2], i1 = indices[b2 + 1], i2 = indices[b2 + 2];
      triIndices[cursor[i0]++] = t2;
      triIndices[cursor[i1]++] = t2;
      triIndices[cursor[i2]++] = t2;
    }
    return { offsets: offsets, indices: triIndices, numTris: numTris };
  }

  function updateNormalsForTouchedVertices(positions, cache, touchedList, touchedCount, outNormals) {
    if (!touchedList || touchedCount <= 0) return outNormals;
    if (!cache.triOffsets || !cache.triIndices) {
      return computeNormalsInto(positions, cache.indices, outNormals, cache.normalSign);
    }
    var sgn = (cache.normalSign === -1) ? -1 : 1;
    var indices = cache.indices;
    var triOffsets = cache.triOffsets;
    var triIndices = cache.triIndices;
    var affectedVerts = cache.workAffectedVerts;
    var affectedMark = cache.workAffectedMark;
    var triMark = cache.workTriMark;

    var vStamp = ++cache.vertStamp;
    if (vStamp >= 0x7ffffff0) {
      affectedMark.fill(0);
      vStamp = cache.vertStamp = 1;
    }
    var tStamp = ++cache.triStamp;
    if (tStamp >= 0x7ffffff0) {
      triMark.fill(0);
      tStamp = cache.triStamp = 1;
    }

    var affectedCount = 0;
    for (var ti = 0; ti < touchedCount; ti++) {
      var v = touchedList[ti];
      if (affectedMark[v] !== vStamp) {
        affectedMark[v] = vStamp;
        affectedVerts[affectedCount++] = v;
      }
      var tStart = triOffsets[v];
      var tEnd = triOffsets[v + 1];
      for (var k = tStart; k < tEnd; k++) {
        var triBase = triIndices[k] * 3;
        var a0 = indices[triBase];
        var a1 = indices[triBase + 1];
        var a2 = indices[triBase + 2];
        if (affectedMark[a0] !== vStamp) { affectedMark[a0] = vStamp; affectedVerts[affectedCount++] = a0; }
        if (affectedMark[a1] !== vStamp) { affectedMark[a1] = vStamp; affectedVerts[affectedCount++] = a1; }
        if (affectedMark[a2] !== vStamp) { affectedMark[a2] = vStamp; affectedVerts[affectedCount++] = a2; }
      }
    }

    for (var ai = 0; ai < affectedCount; ai++) {
      var uOff = affectedVerts[ai] * 3;
      outNormals[uOff] = 0;
      outNormals[uOff + 1] = 0;
      outNormals[uOff + 2] = 0;
    }

    for (var ai2 = 0; ai2 < affectedCount; ai2++) {
      var av = affectedVerts[ai2];
      var atStart = triOffsets[av];
      var atEnd = triOffsets[av + 1];
      for (var ak = atStart; ak < atEnd; ak++) {
        var triId = triIndices[ak];
        if (triMark[triId] === tStamp) continue;
        triMark[triId] = tStamp;
        var tb = triId * 3;
        var v0 = indices[tb], v1 = indices[tb + 1], v2 = indices[tb + 2];
        var i0 = v0 * 3, i1 = v1 * 3, i2 = v2 * 3;
        var e1x = positions[i1] - positions[i0];
        var e1y = positions[i1 + 1] - positions[i0 + 1];
        var e1z = positions[i1 + 2] - positions[i0 + 2];
        var e2x = positions[i2] - positions[i0];
        var e2y = positions[i2 + 1] - positions[i0 + 1];
        var e2z = positions[i2 + 2] - positions[i0 + 2];
        var nx = -sgn * (e1y * e2z - e1z * e2y);
        var ny = -sgn * (e1z * e2x - e1x * e2z);
        var nz = -sgn * (e1x * e2y - e1y * e2x);
        if (affectedMark[v0] === vStamp) { outNormals[i0] += nx; outNormals[i0 + 1] += ny; outNormals[i0 + 2] += nz; }
        if (affectedMark[v1] === vStamp) { outNormals[i1] += nx; outNormals[i1 + 1] += ny; outNormals[i1 + 2] += nz; }
        if (affectedMark[v2] === vStamp) { outNormals[i2] += nx; outNormals[i2 + 1] += ny; outNormals[i2 + 2] += nz; }
      }
    }

    for (var ai3 = 0; ai3 < affectedCount; ai3++) {
      var nOff = affectedVerts[ai3] * 3;
      var lx = outNormals[nOff], ly = outNormals[nOff + 1], lz = outNormals[nOff + 2];
      var inv = lx * lx + ly * ly + lz * lz;
      if (inv > 1e-20) {
        inv = 1.0 / Math.sqrt(inv);
        outNormals[nOff] = lx * inv;
        outNormals[nOff + 1] = ly * inv;
        outNormals[nOff + 2] = lz * inv;
      } else {
        outNormals[nOff] = 0;
        outNormals[nOff + 1] = 1;
        outNormals[nOff + 2] = 0;
      }
    }
    return outNormals;
  }

  function buildUniqueNeighborsCSR(numVerts, indices) {
    var sets = new Array(numVerts);
    for (var v = 0; v < numVerts; v++) sets[v] = [];
    function addEdge(a, b) {
      if (a === b) return;
      var list = sets[a];
      for (var i = 0; i < list.length; i++) {
        if (list[i] === b) return;
      }
      list.push(b);
    }
    for (var q = 0; q < indices.length; q += 3) {
      var i0 = indices[q], i1 = indices[q + 1], i2 = indices[q + 2];
      addEdge(i0, i1); addEdge(i0, i2);
      addEdge(i1, i0); addEdge(i1, i2);
      addEdge(i2, i0); addEdge(i2, i1);
    }
    var offsets = new Int32Array(numVerts + 1);
    var total = 0;
    for (var u = 0; u < numVerts; u++) {
      offsets[u] = total;
      total += sets[u].length;
    }
    offsets[numVerts] = total;
    var flat = new Int32Array(total);
    var cursor = 0;
    for (var w = 0; w < numVerts; w++) {
      var arr = sets[w];
      for (var m = 0; m < arr.length; m++) flat[cursor++] = arr[m];
    }
    return { offsets: offsets, indices: flat };
  }

  function spatialHashTableSize(count) {
    var target = Math.max(16, count * 2);
    var size = 16;
    while (size < target && size < (1 << 24)) size <<= 1;
    return size;
  }

  function buildBilateralMirrorMap(positions, tolerance) {
    var tol = (typeof tolerance === 'number' && tolerance > 0) ? tolerance : 2.5e-4;
    var tolSq = tol * tol;
    var numVerts = (positions.length / 3) | 0;
    var mirrorIndex = new Int32Array(numVerts);
    var sideSign = new Int8Array(numVerts);
    mirrorIndex.fill(-1);
    if (numVerts === 0) {
      return { mirrorIndex: mirrorIndex, sideSign: sideSign };
    }

    // Slightly expand cell size by 1e-6 relative margin so vertices within exact
    // Euclidean distance <= tol never miss a 27-cell neighborhood due to float ULP.
    var invCell = 1 / (tol * (1 + 1e-6));
    var tableSize = spatialHashTableSize(numVerts);
    var mask = tableSize - 1;
    var head = new Int32Array(tableSize);
    head.fill(-1);
    var next = new Int32Array(numVerts);

    // Insert all vertices in ascending index order; prepend produces descending u chains.
    for (var i = 0; i < numVerts; i++) {
      var icx = Math.floor(positions[i * 3] * invCell) | 0;
      var icy = Math.floor(positions[i * 3 + 1] * invCell) | 0;
      var icz = Math.floor(positions[i * 3 + 2] * invCell) | 0;
      var ih = (Math.imul(icx, 73856093) ^ Math.imul(icy, 19349663) ^ Math.imul(icz, 83492791)) & mask;
      next[i] = head[ih];
      head[ih] = i;
    }

    for (var v = 0; v < numVerts; v++) {
      var vx = positions[v * 3];
      var vy = positions[v * 3 + 1];
      var vz = positions[v * 3 + 2];
      if (Math.abs(vx) <= MIDLINE_EPS) {
        sideSign[v] = 0;
        mirrorIndex[v] = v;
        continue;
      }
      sideSign[v] = vx > 0 ? 1 : -1;
      if (mirrorIndex[v] !== -1) continue;
      var targetX = -vx;
      var qcx = Math.floor(targetX * invCell) | 0;
      var qcy = Math.floor(vy * invCell) | 0;
      var qcz = Math.floor(vz * invCell) | 0;
      var bestIdx = -1;
      var bestDistSq = tolSq;
      for (var ox = -1; ox <= 1; ox++) {
        var hx = Math.imul((qcx + ox) | 0, 73856093);
        for (var oy = -1; oy <= 1; oy++) {
          var hxy = hx ^ Math.imul((qcy + oy) | 0, 19349663);
          for (var oz = -1; oz <= 1; oz++) {
            var h = (hxy ^ Math.imul((qcz + oz) | 0, 83492791)) & mask;
            for (var u = head[h]; u !== -1; u = next[u]) {
              if (u <= v) break;
              var dx = positions[u * 3] - targetX;
              var dy = positions[u * 3 + 1] - vy;
              var dz = positions[u * 3 + 2] - vz;
              var dSq = dx * dx + dy * dy + dz * dz;
              if (dSq < bestDistSq || (dSq === bestDistSq && u > bestIdx)) {
                bestDistSq = dSq;
                bestIdx = u;
              }
            }
          }
        }
      }
      if (bestIdx !== -1) {
        mirrorIndex[v] = bestIdx;
        mirrorIndex[bestIdx] = v;
      }
    }
    return { mirrorIndex: mirrorIndex, sideSign: sideSign };
  }

  // --------------------------------------------------------------------------
  // Welded Single-Shell Loft & Primitive Seam Welding
  // --------------------------------------------------------------------------

  function createWeldedLoftMesh(BABYLON, scene, name, rings, colorsState, options) {
    var opts = options || {};
    var numRings = rings.length;
    var ringLen = rings[0].length;
    var smoothPasses = opts.smoothPasses !== undefined ? opts.smoothPasses : 2;

    var workRings = new Array(numRings);
    for (var r = 0; r < numRings; r++) {
      var srcRing = rings[r];
      var dstRing = new Array(ringLen);
      for (var c = 0; c < ringLen; c++) {
        var pt = srcRing[c];
        dstRing[c] = { x: pt.x, y: pt.y, z: pt.z };
      }
      workRings[r] = dstRing;
    }

    for (var pass = 0; pass < smoothPasses; pass++) {
      var nextRings = new Array(numRings);
      for (var r0 = 0; r0 < numRings; r0++) {
        nextRings[r0] = new Array(ringLen);
        for (var c0 = 0; c0 < ringLen; c0++) {
          var p0 = workRings[r0][c0];
          nextRings[r0][c0] = { x: p0.x, y: p0.y, z: p0.z };
        }
      }
      for (var i = 1; i < numRings - 1; i++) {
        for (var j = 0; j < ringLen; j++) {
          var jPrev = (j - 1 + ringLen) % ringLen;
          var jNext = (j + 1) % ringLen;
          var a = workRings[i - 1][j];
          var b = workRings[i + 1][j];
          var l = workRings[i][jPrev];
          var d = workRings[i][jNext];
          var cur = workRings[i][j];
          var ax = (a.x + b.x + l.x + d.x) * 0.25;
          var ay = (a.y + b.y + l.y + d.y) * 0.25;
          var az = (a.z + b.z + l.z + d.z) * 0.25;
          nextRings[i][j] = {
            x: cur.x + (ax - cur.x) * 0.28,
            y: cur.y + (ay - cur.y) * 0.28,
            z: cur.z + (az - cur.z) * 0.28
          };
        }
      }
      workRings = nextRings;
    }

    var capEnds = !!opts.capEnds;
    var sideVerts = numRings * ringLen;
    var totalVerts = sideVerts + (capEnds ? 2 : 0);
    var positions = new Float32Array(totalVerts * 3);
    var uvs = new Float32Array(totalVerts * 2);
    var ringCentroids = new Float32Array(numRings * 3);

    for (var ri = 0; ri < numRings; ri++) {
      var cx = 0, cy = 0, cz = 0;
      for (var rj = 0; rj < ringLen; rj++) {
        var vObj = workRings[ri][rj];
        var vIdx = ri * ringLen + rj;
        positions[vIdx * 3] = vObj.x;
        positions[vIdx * 3 + 1] = vObj.y;
        positions[vIdx * 3 + 2] = vObj.z;
        uvs[vIdx * 2] = rj / ringLen;
        uvs[vIdx * 2 + 1] = ri / Math.max(1, numRings - 1);
        cx += vObj.x; cy += vObj.y; cz += vObj.z;
      }
      ringCentroids[ri * 3] = cx / ringLen;
      ringCentroids[ri * 3 + 1] = cy / ringLen;
      ringCentroids[ri * 3 + 2] = cz / ringLen;
    }

    var startCapIdx = sideVerts;
    var endCapIdx = sideVerts + 1;
    if (capEnds) {
      positions[startCapIdx * 3] = ringCentroids[0];
      positions[startCapIdx * 3 + 1] = ringCentroids[1];
      positions[startCapIdx * 3 + 2] = ringCentroids[2];
      uvs[startCapIdx * 2] = 0.5;
      uvs[startCapIdx * 2 + 1] = 0.0;

      var lastRingOff = (numRings - 1) * 3;
      positions[endCapIdx * 3] = ringCentroids[lastRingOff];
      positions[endCapIdx * 3 + 1] = ringCentroids[lastRingOff + 1];
      positions[endCapIdx * 3 + 2] = ringCentroids[lastRingOff + 2];
      uvs[endCapIdx * 2] = 0.5;
      uvs[endCapIdx * 2 + 1] = 1.0;
    }

    // Welded single-manifold triangulation with X-mirrored quad diagonals
    var sideIndexCount = (numRings - 1) * ringLen * 6;
    var capIndexCount = capEnds ? ringLen * 6 : 0;
    var indices = new Uint32Array(sideIndexCount + capIndexCount);
    var ptr = 0;
    for (var si = 0; si < numRings - 1; si++) {
      for (var sj = 0; sj < ringLen; sj++) {
        var sjNext = (sj + 1) % ringLen;
        var v00 = si * ringLen + sj;
        var v01 = si * ringLen + sjNext;
        var v10 = (si + 1) * ringLen + sj;
        var v11 = (si + 1) * ringLen + sjNext;
        var quadX = 0.25 * (
          positions[v00 * 3] + positions[v01 * 3] +
          positions[v10 * 3] + positions[v11 * 3]
        );
        if (quadX >= 0) {
          indices[ptr++] = v00; indices[ptr++] = v10; indices[ptr++] = v11;
          indices[ptr++] = v00; indices[ptr++] = v11; indices[ptr++] = v01;
        } else {
          indices[ptr++] = v00; indices[ptr++] = v10; indices[ptr++] = v01;
          indices[ptr++] = v10; indices[ptr++] = v11; indices[ptr++] = v01;
        }
      }
    }

    if (capEnds) {
      // Match the side-strip half-edge winding: ring 0 side uses (v00 -> v01) or (v01 -> v00),
      // so cap ring 0 traverses (v00, v01, startCapIdx) and ring N-1 traverses (v11, v10, endCapIdx).
      // Any global radial flip below reverses both sides and caps consistently.
      var lastRingStart = (numRings - 1) * ringLen;
      for (var cj = 0; cj < ringLen; cj++) {
        var cjNext = (cj + 1) % ringLen;
        indices[ptr++] = cj;
        indices[ptr++] = cjNext;
        indices[ptr++] = startCapIdx;
      }
      for (var ej = 0; ej < ringLen; ej++) {
        var ejNext = (ej + 1) % ringLen;
        indices[ptr++] = lastRingStart + ejNext;
        indices[ptr++] = lastRingStart + ej;
        indices[ptr++] = endCapIdx;
      }
    }

    var normals = new Float32Array(totalVerts * 3);
    computeNormalsInto(positions, indices, normals);

    // Guarantee outward-pointing normals across all vertical/horizontal/inverted lofts
    var radialDot = 0;
    for (var rv = 0; rv < sideVerts; rv++) {
      var rGroup = Math.floor(rv / ringLen);
      var rx = positions[rv * 3] - ringCentroids[rGroup * 3];
      var ry = positions[rv * 3 + 1] - ringCentroids[rGroup * 3 + 1];
      var rz = positions[rv * 3 + 2] - ringCentroids[rGroup * 3 + 2];
      radialDot += normals[rv * 3] * rx + normals[rv * 3 + 1] * ry + normals[rv * 3 + 2] * rz;
    }
    if (radialDot < 0) {
      for (var ti = 0; ti < indices.length; ti += 3) {
        var tmp = indices[ti + 1];
        indices[ti + 1] = indices[ti + 2];
        indices[ti + 2] = tmp;
      }
      computeNormalsInto(positions, indices, normals);
    }

    // Coat countershading vertex colors & cached blend weights (wSecondary, wAccent)
    var coatBlendWeights = new Float32Array(totalVerts * 2);
    for (var vi = 0; vi < totalVerts; vi++) {
      var px = positions[vi * 3];
      var py = positions[vi * 3 + 1];
      var pz = positions[vi * 3 + 2];
      var ringIdx = vi < sideVerts ? Math.floor(vi / ringLen) : (vi === startCapIdx ? 0 : numRings - 1);
      var vNorm = ringIdx / Math.max(1, numRings - 1);

      var wS = 0;
      var wA = 0;

      if (opts.ventralCountershade) {
        var frontFactor = Math.max(0, Math.min(1, (pz / (opts.maxZ || 0.16) - 0.15) * 1.35));
        var centerFactor = Math.max(0, 1 - Math.abs(px) / (opts.ventralWidth || 0.15));
        var bellyBlend = frontFactor * centerFactor * (opts.ventralStrength !== undefined ? opts.ventralStrength : 0.88);
        var keep1 = 1 - bellyBlend;
        wS = wS * keep1 + bellyBlend;
        wA = wA * keep1;
      }

      if (opts.undersideCountershade) {
        var underFactor = Math.max(0, Math.min(1, (-py / 0.10 + 0.2) * 0.85)) * 0.75;
        var keep2 = 1 - underFactor;
        wS = wS * keep2 + underFactor;
        wA = wA * keep2;
      }

      if (opts.tipAccentStart !== undefined) {
        var tipT = Math.max(0, Math.min(1, (vNorm - opts.tipAccentStart) / (1 - opts.tipAccentStart)));
        var tipBlend = tipT * (opts.tipStrength !== undefined ? opts.tipStrength : 0.9);
        var keep3 = 1 - tipBlend;
        if (opts.tipUseSecondary) {
          wS = wS * keep3 + tipBlend;
          wA = wA * keep3;
        } else {
          wS = wS * keep3;
          wA = wA * keep3 + tipBlend;
        }
      }

      coatBlendWeights[vi * 2] = wS;
      coatBlendWeights[vi * 2 + 1] = wA;
    }

    var colors = new Float32Array(totalVerts * 4);
    fillCoatColorsFromWeights(BABYLON, coatBlendWeights, colorsState, colors);

    var mesh = new BABYLON.Mesh(name, scene);
    var vData = new BABYLON.VertexData();
    vData.positions = positions;
    vData.indices = indices;
    vData.normals = normals;
    vData.uvs = uvs;
    vData.colors = colors;
    vData.applyToMesh(mesh, true);

    mesh.metadata = {
      coatColors: colors,
      coatBlendWeights: coatBlendWeights,
      weldedLoft: true,
      numRings: numRings,
      ringLen: ringLen,
      rings: numRings,
      steps: ringLen,
      sides: 1
    };
    return mesh;
  }

  function invalidateAuthoredCoatWeights(mesh) {
    if (mesh && mesh.metadata && mesh.metadata.authoredPack) {
      mesh.metadata.coatBlendWeights = null;
      mesh.metadata.coatBlendWeightsMeta = null;
    }
  }

  function writeMeshColors(BABYLON, mesh, colors) {
    var hasBuf = typeof mesh.isVerticesDataPresent === 'function'
      ? mesh.isVerticesDataPresent(BABYLON.VertexBuffer.ColorKind)
      : !!mesh.getVerticesData(BABYLON.VertexBuffer.ColorKind);
    if (hasBuf && typeof mesh.updateVerticesData === 'function') {
      mesh.updateVerticesData(BABYLON.VertexBuffer.ColorKind, colors, true);
    } else {
      mesh.setVerticesData(BABYLON.VertexBuffer.ColorKind, colors, true);
    }
  }

  function fillCoatColorsFromWeights(BABYLON, weights, colorsState, outColors) {
    var cols = colorsState || { primary: '#e09f5a', secondary: '#fff3e0', accent: '#3b2314' };
    var toLin = function (c) { return (c && typeof c.toLinearSpace === 'function') ? c.toLinearSpace() : c; };
    var cPrimary = toLin(BABYLON.Color3.FromHexString(cols.primary || '#e09f5a'));
    var cSecondary = toLin(BABYLON.Color3.FromHexString(cols.secondary || '#fff3e0'));
    var cAccent = toLin(BABYLON.Color3.FromHexString(cols.accent || '#3b2314'));
    var numVerts = (weights.length / 2) | 0;
    for (var vi = 0; vi < numVerts; vi++) {
      var wS = weights[vi * 2];
      var wA = weights[vi * 2 + 1];
      var wP = 1 - wS - wA;
      var o = vi * 4;
      outColors[o] = cPrimary.r * wP + cSecondary.r * wS + cAccent.r * wA;
      outColors[o + 1] = cPrimary.g * wP + cSecondary.g * wS + cAccent.g * wA;
      outColors[o + 2] = cPrimary.b * wP + cSecondary.b * wS + cAccent.b * wA;
      outColors[o + 3] = 1.0;
    }
    return outColors;
  }

  function updateLoftCoatColors(BABYLON, mesh, colorsState, options) {
    if (!mesh || !mesh.metadata || !mesh.metadata.coatBlendWeights) return false;
    var weights = mesh.metadata.coatBlendWeights;
    var numVerts = (weights.length / 2) | 0;
    var coatColors = mesh.metadata.coatColors;
    if (!coatColors || coatColors.length !== numVerts * 4) {
      coatColors = new Float32Array(numVerts * 4);
      mesh.metadata.coatColors = coatColors;
    }
    fillCoatColorsFromWeights(BABYLON, weights, colorsState, coatColors);
    if (!options || !options.skipVertexUpload) {
      writeMeshColors(BABYLON, mesh, coatColors);
    }
    return true;
  }

  function weldMeshVertices(BABYLON, mesh, epsilon) {
    var eps = (typeof epsilon === 'number' && epsilon > 0) ? epsilon : 1e-5;
    var epsSq = eps * eps;
    var oldPos = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    var oldIdx = mesh.getIndices();
    if (!oldPos || !oldIdx) return mesh;

    var oldColors = mesh.getVerticesData(BABYLON.VertexBuffer.ColorKind);
    var oldUVs = mesh.getVerticesData(BABYLON.VertexBuffer.UVKind);
    var oldMatIdx = mesh.getVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind);
    var oldMatWgt = mesh.getVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind);
    var oldMeta = mesh.metadata || null;
    if (!oldMatIdx && oldMeta && oldMeta.matricesIndices) oldMatIdx = oldMeta.matricesIndices;
    if (!oldMatWgt && oldMeta && oldMeta.matricesWeights) oldMatWgt = oldMeta.matricesWeights;
    var oldCount = (oldPos.length / 3) | 0;
    var hasMatIdx = !!(oldMatIdx && oldMatIdx.length >= oldCount * 4);
    var hasMatWgt = !!(oldMatWgt && oldMatWgt.length >= oldCount * 4);

    var remap = new Int32Array(oldCount);
    var newPosList = [];
    var newColList = [];
    var newUVList = [];
    var newMatIdxList = hasMatIdx ? [] : null;
    var newMatWgtList = hasMatWgt ? [] : null;
    var uniqueSourceIdx = [];
    var uniqueCount = 0;

    var invCell = 1 / (eps * (1 + 1e-6));
    var tableSize = spatialHashTableSize(oldCount);
    var mask = tableSize - 1;
    var head = new Int32Array(tableSize);
    head.fill(-1);
    var next = new Int32Array(oldCount);

    for (var i = 0; i < oldCount; i++) {
      var x = oldPos[i * 3], y = oldPos[i * 3 + 1], z = oldPos[i * 3 + 2];
      if (Math.abs(x) < 1e-6) x = 0;
      var gcx = Math.floor(x * invCell) | 0;
      var gcy = Math.floor(y * invCell) | 0;
      var gcz = Math.floor(z * invCell) | 0;
      var found = -1;
      for (var ox = -1; ox <= 1; ox++) {
        var hx = Math.imul((gcx + ox) | 0, 73856093);
        for (var oy = -1; oy <= 1; oy++) {
          var hxy = hx ^ Math.imul((gcy + oy) | 0, 19349663);
          for (var oz = -1; oz <= 1; oz++) {
            var h = (hxy ^ Math.imul((gcz + oz) | 0, 83492791)) & mask;
            for (var u = head[h]; u !== -1; u = next[u]) {
              if (found !== -1 && u >= found) continue;
              var dx = newPosList[u * 3] - x;
              var dy = newPosList[u * 3 + 1] - y;
              var dz = newPosList[u * 3 + 2] - z;
              if (dx * dx + dy * dy + dz * dz <= epsSq) {
                found = u;
              }
            }
          }
        }
      }
      if (found !== -1) {
        remap[i] = found;
      } else {
        remap[i] = uniqueCount;
        uniqueSourceIdx.push(i);
        newPosList.push(x, y, z);
        if (oldColors && oldColors.length >= (i + 1) * 4) {
          newColList.push(oldColors[i * 4], oldColors[i * 4 + 1], oldColors[i * 4 + 2], oldColors[i * 4 + 3]);
        } else {
          newColList.push(1, 1, 1, 1);
        }
        if (oldUVs && oldUVs.length >= (i + 1) * 2) {
          newUVList.push(oldUVs[i * 2], oldUVs[i * 2 + 1]);
        } else {
          newUVList.push(0, 0);
        }
        if (hasMatIdx) {
          var miBase = i * 4;
          newMatIdxList.push(oldMatIdx[miBase], oldMatIdx[miBase + 1], oldMatIdx[miBase + 2], oldMatIdx[miBase + 3]);
        }
        if (hasMatWgt) {
          var mwBase = i * 4;
          newMatWgtList.push(oldMatWgt[mwBase], oldMatWgt[mwBase + 1], oldMatWgt[mwBase + 2], oldMatWgt[mwBase + 3]);
        }
        var insH = (Math.imul(gcx, 73856093) ^ Math.imul(gcy, 19349663) ^ Math.imul(gcz, 83492791)) & mask;
        next[uniqueCount] = head[insH];
        head[insH] = uniqueCount;
        uniqueCount++;
      }
    }

    var cleanIdxList = [];
    for (var t = 0; t < oldIdx.length; t += 3) {
      var a = remap[oldIdx[t]];
      var b = remap[oldIdx[t + 1]];
      var c = remap[oldIdx[t + 2]];
      if (a === b || b === c || a === c) continue;
      cleanIdxList.push(a, b, c);
    }

    var positions = new Float32Array(newPosList);
    var indices = new Uint32Array(cleanIdxList);
    var normals = new Float32Array(uniqueCount * 3);
    computeNormalsInto(positions, indices, normals);

    // Ensure outward normals relative to mesh centroid
    var cx = 0, cy = 0, cz = 0;
    for (var v = 0; v < uniqueCount; v++) {
      cx += positions[v * 3]; cy += positions[v * 3 + 1]; cz += positions[v * 3 + 2];
    }
    cx /= Math.max(1, uniqueCount);
    cy /= Math.max(1, uniqueCount);
    cz /= Math.max(1, uniqueCount);
    var dotSum = 0;
    for (var rv = 0; rv < uniqueCount; rv++) {
      dotSum += normals[rv * 3] * (positions[rv * 3] - cx) +
        normals[rv * 3 + 1] * (positions[rv * 3 + 1] - cy) +
        normals[rv * 3 + 2] * (positions[rv * 3 + 2] - cz);
    }
    if (dotSum < 0) {
      for (var ti = 0; ti < indices.length; ti += 3) {
        var swap = indices[ti + 1];
        indices[ti + 1] = indices[ti + 2];
        indices[ti + 2] = swap;
      }
      computeNormalsInto(positions, indices, normals);
    }

    var uvs = new Float32Array(newUVList);
    var vData = new BABYLON.VertexData();
    vData.positions = positions;
    vData.indices = indices;
    vData.normals = normals;
    vData.uvs = uvs;
    if (oldColors) {
      var colors = new Float32Array(newColList);
      vData.colors = colors;
      mesh.metadata = mesh.metadata || {};
      mesh.metadata.coatColors = colors;
    }
    vData.applyToMesh(mesh, true);

    mesh.metadata = mesh.metadata || {};
    if (hasMatIdx) {
      var newMatIdx = new Float32Array(newMatIdxList);
      mesh.setVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind, newMatIdx, true);
      mesh.metadata.matricesIndices = newMatIdx;
    }
    if (hasMatWgt) {
      var newMatWgt = new Float32Array(newMatWgtList);
      mesh.setVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind, newMatWgt, true);
      mesh.metadata.matricesWeights = newMatWgt;
    }

    // Remap morph targets if present so GLB blendshapes stay synchronized with welded vertex count
    if (mesh.morphTargetManager && mesh.morphTargetManager.numTargets > 0) {
      var mtm = mesh.morphTargetManager;
      var remappedTargets = false;
      for (var mti = 0; mti < mtm.numTargets; mti++) {
        var mt = mtm.getTarget(mti);
        if (!mt) continue;
        var mtPos = typeof mt.getPositions === 'function' ? mt.getPositions() : null;
        if (mtPos && mtPos.length === oldCount * 3) {
          var newMtPos = new Float32Array(uniqueCount * 3);
          for (var u0 = 0; u0 < uniqueCount; u0++) {
            var src0 = uniqueSourceIdx[u0] * 3;
            newMtPos[u0 * 3] = mtPos[src0];
            newMtPos[u0 * 3 + 1] = mtPos[src0 + 1];
            newMtPos[u0 * 3 + 2] = mtPos[src0 + 2];
          }
          mt.setPositions(newMtPos);
          remappedTargets = true;
        }
        var mtNrm = typeof mt.getNormals === 'function' ? mt.getNormals() : null;
        if (mtNrm && mtNrm.length === oldCount * 3) {
          var newMtNrm = new Float32Array(uniqueCount * 3);
          for (var u1 = 0; u1 < uniqueCount; u1++) {
            var src1 = uniqueSourceIdx[u1] * 3;
            newMtNrm[u1 * 3] = mtNrm[src1];
            newMtNrm[u1 * 3 + 1] = mtNrm[src1 + 1];
            newMtNrm[u1 * 3 + 2] = mtNrm[src1 + 2];
          }
          mt.setNormals(newMtNrm);
          remappedTargets = true;
        }
        var mtTan = typeof mt.getTangents === 'function' ? mt.getTangents() : null;
        if (mtTan && mtTan.length === oldCount * 4) {
          var newMtTan = new Float32Array(uniqueCount * 4);
          for (var u2 = 0; u2 < uniqueCount; u2++) {
            var src2 = uniqueSourceIdx[u2] * 4;
            newMtTan[u2 * 4] = mtTan[src2];
            newMtTan[u2 * 4 + 1] = mtTan[src2 + 1];
            newMtTan[u2 * 4 + 2] = mtTan[src2 + 2];
            newMtTan[u2 * 4 + 3] = mtTan[src2 + 3];
          }
          mt.setTangents(newMtTan);
          remappedTargets = true;
        }
        var mtUV = typeof mt.getUVs === 'function' ? mt.getUVs() : null;
        if (mtUV && mtUV.length === oldCount * 2) {
          var newMtUV = new Float32Array(uniqueCount * 2);
          for (var u3 = 0; u3 < uniqueCount; u3++) {
            var src3 = uniqueSourceIdx[u3] * 2;
            newMtUV[u3 * 2] = mtUV[src3];
            newMtUV[u3 * 2 + 1] = mtUV[src3 + 1];
          }
          mt.setUVs(newMtUV);
          remappedTargets = true;
        }
      }
      if (remappedTargets && typeof mtm.synchronize === 'function') {
        mtm.synchronize();
      }
    }

    mesh.metadata.weldedPrimitive = true;
    return mesh;
  }

  // --------------------------------------------------------------------------
  // Analytic Eye & Skull Floor Math
  // --------------------------------------------------------------------------

  function computeEyeEllipsoidRatio(px, py, pz, eye) {
    var dx = px - eye.cx;
    var dy = py - eye.cy;
    var dz = pz - eye.cz;
    var invRx = 1.0 / eye.rx;
    var invRy = 1.0 / eye.ry;
    var invRz = 1.0 / eye.rz;

    var erAABB = Math.sqrt(
      (dx * invRx) * (dx * invRx) +
      (dy * invRy) * (dy * invRy) +
      (dz * invRz) * (dz * invRz)
    );

    if (!eye.rotY) return erAABB;
    var c = Math.cos(-eye.rotY);
    var s = Math.sin(-eye.rotY);
    var ux = c * dx + s * dz;
    var uz = -s * dx + c * dz;
    var erOBB = Math.sqrt(
      (ux * invRx) * (ux * invRx) +
      (dy * invRy) * (dy * invRy) +
      (uz * invRz) * (uz * invRz)
    );
    return Math.min(erAABB, erOBB);
  }

  function clampPointOutsideEye(pos, k, eye, minRatio, seatMedialBias) {
    var px = pos[k], py = pos[k + 1], pz = pos[k + 2];
    var er = computeEyeEllipsoidRatio(px, py, pz, eye);
    if (er >= minRatio) return false;

    var dx = px - eye.cx;
    var dy = py - eye.cy;
    var dz = pz - eye.cz;

    // During initial socket seating on narrow snouts (e.g. fennec/leopard),
    // bias deeply-embedded tear-duct vertices medially toward the nasal wall
    // so the glowing cornea remains unobstructed from the front.
    if (seatMedialBias && er < 0.98) {
      var sideSign = eye.cx >= 0 ? 1 : -1;
      if (dx * sideSign < eye.rx * 0.20) {
        dx -= sideSign * eye.rx * 0.55;
        dz -= eye.rz * 0.25;
      }
    }

    if (dx * dx + dy * dy + dz * dz < 1e-12) {
      dx = (eye.cx >= 0 ? -1 : 1) * eye.rx;
      dy = 0;
      dz = -eye.rz;
    }

    // Scale outward along ray from eye center until both AABB and OBB ratios >= minRatio
    var curRatio = computeEyeEllipsoidRatio(eye.cx + dx, eye.cy + dy, eye.cz + dz, eye);
    var scale = minRatio / Math.max(1e-6, curRatio);
    pos[k] = eye.cx + dx * scale;
    pos[k + 1] = eye.cy + dy * scale;
    pos[k + 2] = eye.cz + dz * scale;
    return true;
  }

  function computeRegionalSkullThickness(meshName, px, py, pz, headOrigin, heightScale) {
    var h = heightScale > 0 ? heightScale : 1.0;
    if (/rhinarium|NoseLeather/i.test(meshName)) return 0.006 * h;
    if (/beakHook/i.test(meshName)) return 0.005 * h;
    if (/mandibleLoft|^head_v5__Jaw$/i.test(meshName)) return 0.009 * h;
    if (/proto/i.test(meshName)) return 0.007 * h;

    var yRel = (py - headOrigin.y) / h;
    var zRel = (pz - headOrigin.z) / h;
    var xAbs = Math.abs(px - headOrigin.x) / h;

    // Documented regional soft-tissue thicknesses over bone (ANATOMY.md:L141-L154,
    // base-head-v2/v3: 7-9 mm cranial vault/nasal bridge, 10 mm orbital rim/brow,
    // 11-12 mm maxilla/muzzle, 16-18 mm cheek/masseter/zygomatic soft tissue).
    if (zRel < -0.08 || (yRel > 0.06 && xAbs < 0.055)) {
      return 0.008 * h;
    }
    if (zRel >= 0.02 && zRel <= 0.145 && yRel >= 0.015) {
      return 0.010 * h;
    }
    if (zRel >= -0.08 && zRel <= 0.08 && xAbs >= 0.075) {
      return 0.016 * h;
    }
    if (zRel > 0.10) {
      return 0.011 * h;
    }
    return 0.012 * h;
  }

  function prepareSculptableMesh(BABYLON, mesh, eyeFloors, headOrigin, heightScale) {
    var positions = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    var indices = mesh.getIndices();
    if (!positions || !indices) return null;

    if (!(positions instanceof Float32Array)) positions = new Float32Array(positions);
    var numVerts = (positions.length / 3) | 0;
    var eyes = eyeFloors || [];

    // Seat unsculpted headSnoutLoft / head_v5__TissueHead orbital vertices cleanly outside eye ellipsoids
    var seated = false;
    if (/^(headSnoutLoft|head_v5__TissueHead)$/i.test(mesh.name) && eyes.length > 0) {
      for (var v = 0; v < numVerts; v++) {
        var vk = v * 3;
        for (var seatPass = 0; seatPass < 4; seatPass++) {
          var passChanged = false;
          for (var e = 0; e < eyes.length; e++) {
            if (clampPointOutsideEye(positions, vk, eyes[e], EYE_SOCKET_SEAT_RATIO, seatPass === 0)) {
              seated = true;
              passChanged = true;
            }
          }
          if (!passChanged) break;
        }
      }
    }

    // Normalize initial bilateral symmetry across mirror pairs on centered facial meshes
    var isAuthoredPack = !!(mesh.metadata && mesh.metadata.authoredPack);
    var mirrorTol = isAuthoredPack ? 5e-4 : (seated ? 0.02 : 5e-4);
    var preMirror = buildBilateralMirrorMap(positions, mirrorTol);
    var symAdjusted = seated;
    function sanitizeMirrorMap(mirrorMap) {
      for (var bv = 0; bv < numVerts; bv++) {
        var bm = mirrorMap.mirrorIndex[bv];
        if (bm >= 0 && bm !== bv) {
          if (mirrorMap.mirrorIndex[bm] !== bv || mirrorMap.sideSign[bv] * mirrorMap.sideSign[bm] >= 0) {
            mirrorMap.mirrorIndex[bv] = -1;
          }
        }
      }
      return mirrorMap;
    }
    function normalizeSymmetryPairs(mirrorMap) {
      for (var sv = 0; sv < numVerts; sv++) {
        var mv = mirrorMap.mirrorIndex[sv];
        if (mv > sv) {
          var ax = 0.5 * (Math.abs(positions[sv * 3]) + Math.abs(positions[mv * 3]));
          var ay = 0.5 * (positions[sv * 3 + 1] + positions[mv * 3 + 1]);
          var az = 0.5 * (positions[sv * 3 + 2] + positions[mv * 3 + 2]);
          var sxNew = (positions[sv * 3] >= 0 ? 1 : -1) * ax;
          var mxNew = (positions[mv * 3] >= 0 ? 1 : -1) * ax;
          if (positions[sv * 3] !== sxNew || positions[mv * 3] !== mxNew ||
              positions[sv * 3 + 1] !== ay || positions[mv * 3 + 1] !== ay ||
              positions[sv * 3 + 2] !== az || positions[mv * 3 + 2] !== az) {
            positions[sv * 3] = sxNew; positions[mv * 3] = mxNew;
            positions[sv * 3 + 1] = ay; positions[mv * 3 + 1] = ay;
            positions[sv * 3 + 2] = az; positions[mv * 3 + 2] = az;
            symAdjusted = true;
          }
        } else if (mirrorMap.sideSign[sv] === 0 && positions[sv * 3] !== 0) {
          positions[sv * 3] = 0;
          symAdjusted = true;
        }
      }
    }
    sanitizeMirrorMap(preMirror);
    normalizeSymmetryPairs(preMirror);
    var sym = symAdjusted ? sanitizeMirrorMap(buildBilateralMirrorMap(positions, 5e-4)) : preMirror;
    if (sym !== preMirror) {
      normalizeSymmetryPairs(sym);
    }
    if (seated && eyes.length > 0) {
      for (var ev2 = 0; ev2 < numVerts; ev2++) {
        var evk = ev2 * 3;
        for (var sp2 = 0; sp2 < 4; sp2++) {
          var pc2 = false;
          for (var e2 = 0; e2 < eyes.length; e2++) {
            if (clampPointOutsideEye(positions, evk, eyes[e2], EYE_SOCKET_SEAT_RATIO, false)) {
              pc2 = true;
            }
          }
          if (!pc2) break;
        }
      }
      normalizeSymmetryPairs(sym);
    }
    if (symAdjusted) {
      mesh.updateVerticesData(BABYLON.VertexBuffer.PositionKind, positions, true);
      invalidateAuthoredCoatWeights(mesh);
    }

    var normalSign = 1;
    var existingNormals = mesh.getVerticesData(BABYLON.VertexBuffer.NormalKind);
    var baseNormals = new Float32Array(numVerts * 3);
    computeNormalsInto(positions, indices, baseNormals, 1);
    if (existingNormals && existingNormals.length === baseNormals.length) {
      var alignDot = 0;
      for (var ni = 0; ni < baseNormals.length; ni++) {
        alignDot += baseNormals[ni] * existingNormals[ni];
      }
      if (alignDot < 0) {
        normalSign = -1;
        for (var fi = 0; fi < baseNormals.length; fi++) baseNormals[fi] = -baseNormals[fi];
      }
    }
    // Symmetrize baseNormals across mirror pairs so skull-floor clamps preserve exact bilateral symmetry
    for (var nv = 0; nv < numVerts; nv++) {
      var nm = sym.mirrorIndex[nv];
      if (nm > nv) {
        var nk = nv * 3, mk2 = nm * 3;
        var anx = 0.5 * (baseNormals[nk] - baseNormals[mk2]);
        var any = 0.5 * (baseNormals[nk + 1] + baseNormals[mk2 + 1]);
        var anz = 0.5 * (baseNormals[nk + 2] + baseNormals[mk2 + 2]);
        var alen = Math.sqrt(anx * anx + any * any + anz * anz);
        if (alen > 1e-12) {
          anx /= alen; any /= alen; anz /= alen;
          baseNormals[nk] = anx; baseNormals[nk + 1] = any; baseNormals[nk + 2] = anz;
          baseNormals[mk2] = -anx; baseNormals[mk2 + 1] = any; baseNormals[mk2 + 2] = anz;
        }
      } else if (sym.sideSign[nv] === 0) {
        var nk0 = nv * 3;
        var ny0 = baseNormals[nk0 + 1], nz0 = baseNormals[nk0 + 2];
        var len0 = Math.sqrt(ny0 * ny0 + nz0 * nz0);
        if (len0 > 1e-12) {
          baseNormals[nk0] = 0; baseNormals[nk0 + 1] = ny0 / len0; baseNormals[nk0 + 2] = nz0 / len0;
        }
      }
    }
    mesh.updateVerticesData(BABYLON.VertexBuffer.NormalKind, baseNormals, true);

    var basePositions = new Float32Array(positions);
    var indicesU32 = indices instanceof Uint32Array ? indices : new Uint32Array(indices);
    var csr = buildUniqueNeighborsCSR(numVerts, indicesU32);
    var triCSR = buildVertexIncidentTrianglesCSR(numVerts, indicesU32);

    // Compute cross-section axis centers & regional skull thickness per vertex
    var axisCenters = new Float32Array(numVerts * 3);
    var minRadialDist = new Float32Array(numVerts);
    var skullThickness = new Float32Array(numVerts);
    var skullFloorPositions = new Float32Array(numVerts * 3);

    var md = mesh.metadata || (mesh.metadata = {});
    if (md.weldedLoft && md.numRings && md.ringLen) {
      var nR = md.numRings, rL = md.ringLen;
      for (var ri = 0; ri < nR; ri++) {
        var cx = 0, cy = 0, cz = 0;
        for (var rj = 0; rj < rL; rj++) {
          var idx = (ri * rL + rj) * 3;
          cx += basePositions[idx];
          cy += basePositions[idx + 1];
          cz += basePositions[idx + 2];
        }
        cx /= rL; cy /= rL; cz /= rL;
        for (var rj2 = 0; rj2 < rL; rj2++) {
          var idx2 = (ri * rL + rj2) * 3;
          axisCenters[idx2] = 0; // Sagittal plane x=0 centerline
          axisCenters[idx2 + 1] = cy;
          axisCenters[idx2 + 2] = cz;
        }
      }
    } else {
      var mcx = 0, mcy = 0, mcz = 0;
      for (var u = 0; u < numVerts; u++) {
        mcx += basePositions[u * 3];
        mcy += basePositions[u * 3 + 1];
        mcz += basePositions[u * 3 + 2];
      }
      mcx /= Math.max(1, numVerts);
      mcy /= Math.max(1, numVerts);
      mcz /= Math.max(1, numVerts);
      for (var u2 = 0; u2 < numVerts; u2++) {
        axisCenters[u2 * 3] = 0;
        axisCenters[u2 * 3 + 1] = mcy;
        axisCenters[u2 * 3 + 2] = mcz;
      }
    }

    var origin = headOrigin || { x: 0, y: 1.97, z: 0.03 };
    for (var iv = 0; iv < numVerts; iv++) {
      var k = iv * 3;
      var bx = basePositions[k], by = basePositions[k + 1], bz = basePositions[k + 2];
      var rdx = bx - axisCenters[k];
      var rdy = by - axisCenters[k + 1];
      var rdz = bz - axisCenters[k + 2];
      var r0 = Math.sqrt(rdx * rdx + rdy * rdy + rdz * rdz);
      var tauRaw = computeRegionalSkullThickness(mesh.name, bx, by, bz, origin, heightScale);
      var tau = Math.min(tauRaw, Math.max(0.0015, r0 * 0.42));
      skullThickness[iv] = tau;
      minRadialDist[iv] = Math.max(0.001, r0 - tau);
      skullFloorPositions[k] = bx - baseNormals[k] * tau;
      skullFloorPositions[k + 1] = by - baseNormals[k + 1] * tau;
      skullFloorPositions[k + 2] = bz - baseNormals[k + 2] * tau;
    }

    //Symmetrize skullThickness across mirror pairs so floor clamps stay < 0.001 mm symmetric
    for (var mv2 = 0; mv2 < numVerts; mv2++) {
      var pair = sym.mirrorIndex[mv2];
      if (pair > mv2) {
        var avgTau = 0.5 * (skullThickness[mv2] + skullThickness[pair]);
        var avgMinR = 0.5 * (minRadialDist[mv2] + minRadialDist[pair]);
        skullThickness[mv2] = avgTau; skullThickness[pair] = avgTau;
        minRadialDist[mv2] = avgMinR; minRadialDist[pair] = avgMinR;
      }
    }

    var sculptMask = (md.sculptMask && md.sculptMask.length === numVerts)
      ? new Float32Array(md.sculptMask)
      : new Float32Array(numVerts);

    var workNormals = new Float32Array(numVerts * 3);
    workNormals.set(baseNormals);

    var cache = {
      numVerts: numVerts,
      normalSign: normalSign,
      indices: indicesU32,
      basePositions: basePositions,
      baseNormals: baseNormals,
      skullThickness: skullThickness,
      skullFloorPositions: skullFloorPositions,
      axisCenters: axisCenters,
      minRadialDist: minRadialDist,
      neighborOffsets: csr.offsets,
      neighborIndices: csr.indices,
      triOffsets: triCSR.offsets,
      triIndices: triCSR.indices,
      mirrorIndex: sym.mirrorIndex,
      sideSign: sym.sideSign,
      sculptMask: sculptMask,
      workBefore: new Float32Array(numVerts * 3),
      workPosed: new Float32Array(numVerts * 3),
      workNormals: workNormals,
      workTouched: new Uint8Array(numVerts),
      workTouchedList: new Int32Array(numVerts),
      workAffectedVerts: new Int32Array(numVerts),
      workAffectedMark: new Int32Array(numVerts),
      workTriMark: new Int32Array(triCSR.numTris),
      vertStamp: 0,
      triStamp: 0,
      posVersion: 0,
      posedSkinGen: -1,
      posedPosVersion: -1,
      posedMinX: 0,
      posedMinY: 0,
      posedMinZ: 0,
      posedMaxX: 0,
      posedMaxY: 0,
      posedMaxZ: 0,
      workVertexSkinMat: new Float32Array(16)
    };

    md.sculptable = true;
    md.sculptCache = cache;
    md.sculptMask = sculptMask;
    md['.sculpt_mask'] = sculptMask;
    return cache;
  }

  function applyVertexFloorsAndGuardrails(positions, v, cache, eyeFloors, enforceSymmetryMidline) {
    var k = v * 3;
    var bx = cache.basePositions[k], by = cache.basePositions[k + 1], bz = cache.basePositions[k + 2];
    var nx = cache.baseNormals[k], ny = cache.baseNormals[k + 1], nz = cache.baseNormals[k + 2];
    var tau = cache.skullThickness[v];

    // 1. Analytic normal-offset skull floor: (p - basePos) . baseNormal >= -tau
    var dispN = (positions[k] - bx) * nx + (positions[k + 1] - by) * ny + (positions[k + 2] - bz) * nz;
    if (dispN < -tau) {
      var pushOut = -tau - dispN;
      positions[k] += nx * pushOut;
      positions[k + 1] += ny * pushOut;
      positions[k + 2] += nz * pushOut;
    }

    // 2. Solid interior core radius guard around cross-section axis
    var acx = cache.axisCenters[k], acy = cache.axisCenters[k + 1], acz = cache.axisCenters[k + 2];
    var rdx = positions[k] - acx, rdy = positions[k + 1] - acy, rdz = positions[k + 2] - acz;
    var rCur = Math.sqrt(rdx * rdx + rdy * rdy + rdz * rdz);
    var rMin = cache.minRadialDist[v];
    if (rCur < rMin) {
      if (rCur > 1e-7) {
        var rScale = rMin / rCur;
        positions[k] = acx + rdx * rScale;
        positions[k + 1] = acy + rdy * rScale;
        positions[k + 2] = acz + rdz * rScale;
      } else {
        positions[k] = bx - nx * tau;
        positions[k + 1] = by - ny * tau;
        positions[k + 2] = bz - nz * tau;
      }
    }

    // 3. Orbital eyeIris / Eyeball / Iris ellipsoid shell floors (ellipsoid_ratio >= 1.05)
    if (eyeFloors && eyeFloors.length > 0) {
      for (var ePass = 0; ePass < 3; ePass++) {
        var eyeMoved = false;
        for (var e = 0; e < eyeFloors.length; e++) {
          if (clampPointOutsideEye(positions, k, eyeFloors[e], EYE_FLOOR_CLAMP_RATIO, false)) {
            eyeMoved = true;
          }
        }
        if (!eyeMoved) break;
      }
    }

    // 4. Sagittal midline guardrail (prevent crossing x = 0)
    var sgn = cache.sideSign[v];
    if (sgn > 0 && positions[k] < 0) {
      positions[k] = 0;
    } else if (sgn < 0 && positions[k] > 0) {
      positions[k] = 0;
    } else if (sgn === 0 && enforceSymmetryMidline) {
      positions[k] = 0;
    }

    // 5. Re-verify analytic normal-offset skull floor after eye/midline adjustments
    var dispNAfter = (positions[k] - bx) * nx + (positions[k + 1] - by) * ny + (positions[k + 2] - bz) * nz;
    if (dispNAfter < -tau) {
      var pushOut2 = -tau - dispNAfter;
      positions[k] += nx * pushOut2;
      positions[k + 1] += ny * pushOut2;
      positions[k + 2] += nz * pushOut2;
    }
  }

  function reconcileMirrorSymmetry(positions, cache, touchedMask, touchedList, touchedCount) {
    var mirror = cache.mirrorIndex;
    var sideSign = cache.sideSign;
    if (touchedList && touchedCount !== undefined) {
      for (var ti = 0; ti < touchedCount; ti++) {
        var v = touchedList[ti];
        if (sideSign[v] === 0) {
          positions[v * 3] = 0;
          continue;
        }
        var m = mirror[v];
        if (m >= 0 && (m > v || (touchedMask && !touchedMask[m]))) {
          var vk = v * 3, mk = m * 3;
          var absX = 0.5 * (Math.abs(positions[vk]) + Math.abs(positions[mk]));
          var avgY = 0.5 * (positions[vk + 1] + positions[mk + 1]);
          var avgZ = 0.5 * (positions[vk + 2] + positions[mk + 2]);
          positions[vk] = sideSign[v] * absX;
          positions[mk] = sideSign[m] * absX;
          positions[vk + 1] = avgY; positions[mk + 1] = avgY;
          positions[vk + 2] = avgZ; positions[mk + 2] = avgZ;
        }
      }
      return;
    }
    var numVerts = cache.numVerts;
    for (var v2 = 0; v2 < numVerts; v2++) {
      if (touchedMask && !touchedMask[v2]) continue;
      if (sideSign[v2] === 0) {
        positions[v2 * 3] = 0;
        continue;
      }
      var m2 = mirror[v2];
      if (m2 >= 0 && (m2 > v2 || (touchedMask && !touchedMask[m2]))) {
        var vk2 = v2 * 3, mk2 = m2 * 3;
        var absX2 = 0.5 * (Math.abs(positions[vk2]) + Math.abs(positions[mk2]));
        var avgY2 = 0.5 * (positions[vk2 + 1] + positions[mk2 + 1]);
        var avgZ2 = 0.5 * (positions[vk2 + 2] + positions[mk2 + 2]);
        positions[vk2] = sideSign[v2] * absX2;
        positions[mk2] = sideSign[m2] * absX2;
        positions[vk2 + 1] = avgY2; positions[mk2 + 1] = avgY2;
        positions[vk2 + 2] = avgZ2; positions[mk2 + 2] = avgZ2;
      }
    }
  }

  // --------------------------------------------------------------------------
  // Sparse Delta Codec for identity.head_sculpt
  // --------------------------------------------------------------------------

  function serializeMeshOffsets(offsets) {
    if (!offsets) return null;
    if (offsets.format === 'sparse_v1' && Array.isArray(offsets.indices) && Array.isArray(offsets.deltas)) {
      return offsets.indices.length > 0 ? offsets : null;
    }
    var arr = Array.isArray(offsets) || ArrayBuffer.isView(offsets) ? offsets : null;
    if (!arr || arr.length < 3) return null;

    var vertexCount = (arr.length / 3) | 0;
    var indices = [];
    var deltas = [];
    for (var v = 0; v < vertexCount; v++) {
      var dx = arr[v * 3];
      var dy = arr[v * 3 + 1];
      var dz = arr[v * 3 + 2];
      if (Math.abs(dx) > SPARSE_DELTA_EPS || Math.abs(dy) > SPARSE_DELTA_EPS || Math.abs(dz) > SPARSE_DELTA_EPS) {
        var qx = Math.round(dx * SPARSE_QUANT_SCALE);
        var qy = Math.round(dy * SPARSE_QUANT_SCALE);
        var qz = Math.round(dz * SPARSE_QUANT_SCALE);
        if (qx !== 0 || qy !== 0 || qz !== 0) {
          indices.push(v);
          deltas.push(qx === 0 ? 0 : qx, qy === 0 ? 0 : qy, qz === 0 ? 0 : qz);
        }
      }
    }
    if (indices.length === 0) return null;
    return {
      format: 'sparse_v1',
      scale: SPARSE_QUANT_SCALE,
      vertexCount: vertexCount,
      indices: indices,
      deltas: deltas
    };
  }

  function serializeHeadSculpt(headSculpt) {
    var out = {};
    if (!headSculpt || typeof headSculpt !== 'object') return out;
    var keys = Object.keys(headSculpt);
    for (var i = 0; i < keys.length; i++) {
      var meshName = keys[i];
      var encoded = serializeMeshOffsets(headSculpt[meshName]);
      if (encoded) out[meshName] = encoded;
    }
    return out;
  }

  function expandSavedOffsets(savedEntry, expectedFloatLength) {
    var out = new Float32Array(expectedFloatLength);
    if (!savedEntry) return out;

    // Legacy dense array support
    if (Array.isArray(savedEntry) || ArrayBuffer.isView(savedEntry)) {
      if (savedEntry.length === expectedFloatLength) {
        for (var i = 0; i < expectedFloatLength; i++) out[i] = savedEntry[i] || 0;
      }
      return out;
    }

    var expectedVerts = (expectedFloatLength / 3) | 0;
    if (typeof savedEntry === 'object') {
      if (savedEntry.vertexCount !== undefined && savedEntry.vertexCount !== expectedVerts) {
        return out;
      }
      var invScale = (typeof savedEntry.scale === 'number' && savedEntry.scale > 0)
        ? (1.0 / savedEntry.scale)
        : 1.0;
      if (Array.isArray(savedEntry.indices) && Array.isArray(savedEntry.deltas)) {
        var idxs = savedEntry.indices;
        var dlts = savedEntry.deltas;
        for (var j = 0; j < idxs.length; j++) {
          var v = idxs[j];
          if (v >= 0 && v < expectedVerts) {
            out[v * 3] = (dlts[j * 3] || 0) * invScale;
            out[v * 3 + 1] = (dlts[j * 3 + 1] || 0) * invScale;
            out[v * 3 + 2] = (dlts[j * 3 + 2] || 0) * invScale;
          }
        }
        return out;
      }
      if (savedEntry.deltas && typeof savedEntry.deltas === 'object') {
        var vKeys = Object.keys(savedEntry.deltas);
        for (var k = 0; k < vKeys.length; k++) {
          var vi = parseInt(vKeys[k], 10);
          var trip = savedEntry.deltas[vKeys[k]];
          if (vi >= 0 && vi < expectedVerts && Array.isArray(trip) && trip.length >= 3) {
            out[vi * 3] = (trip[0] || 0) * invScale;
            out[vi * 3 + 1] = (trip[1] || 0) * invScale;
            out[vi * 3 + 2] = (trip[2] || 0) * invScale;
          }
        }
      }
    }
    return out;
  }

  function deserializeHeadSculpt(rawSculpt) {
    var out = {};
    if (!rawSculpt || typeof rawSculpt !== 'object') return out;
    var keys = Object.keys(rawSculpt);
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i];
      if (rawSculpt[k]) out[k] = rawSculpt[k];
    }
    return out;
  }

  // --------------------------------------------------------------------------
  // 4x4 Row-Major Matrix Helpers (Babylon.js row-vector convention: v' = v * M)
  // --------------------------------------------------------------------------

  function mat4Identity(out) {
    out.fill(0);
    out[0] = 1; out[5] = 1; out[10] = 1; out[15] = 1;
    return out;
  }

  function mat4Multiply(a, b, out) {
    var a00 = a[0], a01 = a[1], a02 = a[2], a03 = a[3];
    var a10 = a[4], a11 = a[5], a12 = a[6], a13 = a[7];
    var a20 = a[8], a21 = a[9], a22 = a[10], a23 = a[11];
    var a30 = a[12], a31 = a[13], a32 = a[14], a33 = a[15];

    var b00 = b[0], b01 = b[1], b02 = b[2], b03 = b[3];
    var b10 = b[4], b11 = b[5], b12 = b[6], b13 = b[7];
    var b20 = b[8], b21 = b[9], b22 = b[10], b23 = b[11];
    var b30 = b[12], b31 = b[13], b32 = b[14], b33 = b[15];

    out[0] = a00 * b00 + a01 * b10 + a02 * b20 + a03 * b30;
    out[1] = a00 * b01 + a01 * b11 + a02 * b21 + a03 * b31;
    out[2] = a00 * b02 + a01 * b12 + a02 * b22 + a03 * b32;
    out[3] = a00 * b03 + a01 * b13 + a02 * b23 + a03 * b33;

    out[4] = a10 * b00 + a11 * b10 + a12 * b20 + a13 * b30;
    out[5] = a10 * b01 + a11 * b11 + a12 * b21 + a13 * b31;
    out[6] = a10 * b02 + a11 * b12 + a12 * b22 + a13 * b32;
    out[7] = a10 * b03 + a11 * b13 + a12 * b23 + a13 * b33;

    out[8] = a20 * b00 + a21 * b10 + a22 * b20 + a23 * b30;
    out[9] = a20 * b01 + a21 * b11 + a22 * b21 + a23 * b31;
    out[10] = a20 * b02 + a21 * b12 + a22 * b22 + a23 * b32;
    out[11] = a20 * b03 + a21 * b13 + a22 * b23 + a23 * b33;

    out[12] = a30 * b00 + a31 * b10 + a32 * b20 + a33 * b30;
    out[13] = a30 * b01 + a31 * b11 + a32 * b21 + a33 * b31;
    out[14] = a30 * b02 + a31 * b12 + a32 * b22 + a33 * b32;
    out[15] = a30 * b03 + a31 * b13 + a32 * b23 + a33 * b33;
    return out;
  }

  function mat4InvertAffine(m, out) {
    // General 4x4 inverse (handles rotation, non-uniform scale, translation, LBS blends)
    var m00 = m[0], m01 = m[1], m02 = m[2], m03 = m[3];
    var m10 = m[4], m11 = m[5], m12 = m[6], m13 = m[7];
    var m20 = m[8], m21 = m[9], m22 = m[10], m23 = m[11];
    var m30 = m[12], m31 = m[13], m32 = m[14], m33 = m[15];

    var b00 = m00 * m11 - m01 * m10;
    var b01 = m00 * m12 - m02 * m10;
    var b02 = m00 * m13 - m03 * m10;
    var b03 = m01 * m12 - m02 * m11;
    var b04 = m01 * m13 - m03 * m11;
    var b05 = m02 * m13 - m03 * m12;
    var b06 = m20 * m31 - m21 * m30;
    var b07 = m20 * m32 - m22 * m30;
    var b08 = m20 * m33 - m23 * m30;
    var b09 = m21 * m32 - m22 * m31;
    var b10 = m21 * m33 - m23 * m31;
    var b11 = m22 * m33 - m23 * m32;

    var det = b00 * b11 - b01 * b10 + b02 * b09 + b03 * b08 - b04 * b07 + b05 * b06;
    if (Math.abs(det) < 1e-14) {
      return mat4Identity(out);
    }
    var invDet = 1.0 / det;

    out[0] = (m11 * b11 - m12 * b10 + m13 * b09) * invDet;
    out[1] = (m02 * b10 - m01 * b11 - m03 * b09) * invDet;
    out[2] = (m31 * b05 - m32 * b04 + m33 * b03) * invDet;
    out[3] = (m22 * b04 - m21 * b05 - m23 * b03) * invDet;
    out[4] = (m12 * b08 - m10 * b11 - m13 * b07) * invDet;
    out[5] = (m00 * b11 - m02 * b08 + m03 * b07) * invDet;
    out[6] = (m32 * b02 - m30 * b05 - m33 * b01) * invDet;
    out[7] = (m20 * b05 - m22 * b02 + m23 * b01) * invDet;
    out[8] = (m10 * b10 - m11 * b08 + m13 * b06) * invDet;
    out[9] = (m01 * b08 - m00 * b10 - m03 * b06) * invDet;
    out[10] = (m30 * b04 - m31 * b02 + m33 * b00) * invDet;
    out[11] = (m21 * b02 - m20 * b04 - m23 * b00) * invDet;
    out[12] = (m11 * b07 - m10 * b09 - m12 * b06) * invDet;
    out[13] = (m00 * b09 - m01 * b07 + m02 * b06) * invDet;
    out[14] = (m31 * b01 - m30 * b03 - m32 * b00) * invDet;
    out[15] = (m20 * b03 - m21 * b01 + m22 * b00) * invDet;
    return out;
  }

  function transformCoord(x, y, z, m) {
    var rx = x * m[0] + y * m[4] + z * m[8] + m[12];
    var ry = x * m[1] + y * m[5] + z * m[9] + m[13];
    var rz = x * m[2] + y * m[6] + z * m[10] + m[14];
    return { x: rx, y: ry, z: rz };
  }

  function transformVector(vx, vy, vz, m) {
    return {
      x: vx * m[0] + vy * m[4] + vz * m[8],
      y: vx * m[1] + vy * m[5] + vz * m[9],
      z: vx * m[2] + vy * m[6] + vz * m[10]
    };
  }

  // --------------------------------------------------------------------------
  // Studio Sculpt Controller
  // --------------------------------------------------------------------------

  function ensureSculptState(state) {
    if (!state.headShape) {
      state.headShape = {
        width: 1.0, height: 1.0, muzzleWidth: 1.0, muzzleHeight: 1.0,
        jawWidth: 1.0, cheek: 1.0, brow: 1.0
      };
    }
    if (!state.headSculpt || typeof state.headSculpt !== 'object') state.headSculpt = {};
    if (!state.headSculptTiers || typeof state.headSculptTiers !== 'object') {
      state.headSculptTiers = { high: {}, base: {} };
    } else {
      if (!state.headSculptTiers.high || typeof state.headSculptTiers.high !== 'object') state.headSculptTiers.high = {};
      if (!state.headSculptTiers.base || typeof state.headSculptTiers.base !== 'object') state.headSculptTiers.base = {};
    }
    if (typeof state.sculptEnabled !== 'boolean') state.sculptEnabled = false;
    state.sculptTool = resolveTool(state.sculptTool || 'clay_strips');
    if (typeof state.sculptRadius !== 'number') state.sculptRadius = 0.10;
    if (typeof state.sculptStrength !== 'number') state.sculptStrength = 0.35;
    if (typeof state.sculptMaskErase !== 'boolean') state.sculptMaskErase = false;
    if (!Array.isArray(state.sculptUndo)) state.sculptUndo = [];
    return state;
  }

  function createStudioController(config) {
    var BABYLON = config.BABYLON;
    var state = ensureSculptState(config.state);
    var getScene = config.getScene;
    var getCamera = config.getCamera;
    var getCanvas = config.getCanvas;
    var getMeshes = config.getMeshes;
    var getRigNodes = config.getRigNodes;
    var boneHierarchy = config.boneHierarchy || [];
    var onSelectBone = config.onSelectBone || function () {};
    var onToast = config.onToast || function () {};
    var onStrokeCommit = config.onStrokeCommit || function () {};

    function getSubdTier() {
      return state.highSubD ? 'high' : 'base';
    }

    function ensureHeadSculptTiers() {
      if (!state.headSculptTiers || typeof state.headSculptTiers !== 'object') {
        state.headSculptTiers = { high: {}, base: {} };
      }
      if (!state.headSculptTiers.high || typeof state.headSculptTiers.high !== 'object') {
        state.headSculptTiers.high = {};
      }
      if (!state.headSculptTiers.base || typeof state.headSculptTiers.base !== 'object') {
        state.headSculptTiers.base = {};
      }
      return state.headSculptTiers;
    }

    var numBones = Math.max(1, boneHierarchy.length);
    var invBindMatrices = new Float32Array(numBones * 16);
    var boneSkinMatrices = new Float32Array(numBones * 16);
    var boneIndexMap = {};
    for (var bi = 0; bi < boneHierarchy.length; bi++) {
      boneIndexMap[boneHierarchy[bi].name] = bi;
      mat4Identity(invBindMatrices.subarray(bi * 16, (bi + 1) * 16));
      mat4Identity(boneSkinMatrices.subarray(bi * 16, (bi + 1) * 16));
    }

    var eyeFloors = [];
    var pendingFacialMeshes = [];
    var tmpMatA = new Float32Array(16);
    var tmpMatB = new Float32Array(16);
    var tmpInvSkin = new Float32Array(16);
    var boneSkinGeneration = 0;

    // Active stroke tracking
    var strokeState = {
      open: false,
      activeMesh: null,
      touchedUndoGroup: null,
      touchedNames: null,
      prevBindPoint: null,
      prevWorldPoint: null,
      grabPlanePoint: null,
      grabPlaneNormal: null,
      grabInvSkinMat: null,
      lastProgMeshName: null,
      lastProgBindPoint: null,
      pendingMoveRafId: null,
      pendingMoveX: 0,
      pendingMoveY: 0,
      hasPendingMove: false
    };

    function ensureBoneCapacity() {
      var needed = Math.max(1, boneHierarchy.length);
      if (needed > numBones) {
        numBones = needed;
        invBindMatrices = new Float32Array(numBones * 16);
        boneSkinMatrices = new Float32Array(numBones * 16);
      }
      boneIndexMap = {};
      for (var bi = 0; bi < boneHierarchy.length; bi++) {
        boneIndexMap[boneHierarchy[bi].name] = bi;
      }
    }

    function cancelPendingPointerMove() {
      if (strokeState.pendingMoveRafId !== null) {
        var cancelRaf = (typeof global.cancelAnimationFrame === 'function')
          ? global.cancelAnimationFrame
          : (typeof cancelAnimationFrame === 'function' ? cancelAnimationFrame : null);
        if (cancelRaf) cancelRaf(strokeState.pendingMoveRafId);
        strokeState.pendingMoveRafId = null;
      }
      strokeState.hasPendingMove = false;
    }

    function captureBindPoseMatrices() {
      var rigNodes = getRigNodes ? getRigNodes() : null;
      if (!rigNodes) return;
      ensureBoneCapacity();
      for (var i = 0; i < boneHierarchy.length; i++) {
        var node = rigNodes[boneHierarchy[i].name];
        if (!node) continue;
        node.computeWorldMatrix(true);
        var wm = node.getWorldMatrix().m;
        for (var k = 0; k < 16; k++) tmpMatA[k] = wm[k];
        mat4InvertAffine(tmpMatA, invBindMatrices.subarray(i * 16, (i + 1) * 16));
      }
      boneSkinGeneration++;
    }

    function updateBoneSkinMatrices() {
      var rigNodes = getRigNodes ? getRigNodes() : null;
      if (!rigNodes) return boneSkinMatrices;
      ensureBoneCapacity();
      var changed = false;
      for (var i = 0; i < boneHierarchy.length; i++) {
        var node = rigNodes[boneHierarchy[i].name];
        var dst = boneSkinMatrices.subarray(i * 16, (i + 1) * 16);
        if (!node) {
          mat4Identity(tmpMatB);
        } else {
          node.computeWorldMatrix(true);
          var wm = node.getWorldMatrix().m;
          for (var k = 0; k < 16; k++) tmpMatA[k] = wm[k];
          var invB = invBindMatrices.subarray(i * 16, (i + 1) * 16);
          mat4Multiply(invB, tmpMatA, tmpMatB);
        }
        for (var m = 0; m < 16; m++) {
          if (dst[m] !== tmpMatB[m]) {
            dst[m] = tmpMatB[m];
            changed = true;
          }
        }
      }
      if (changed) boneSkinGeneration++;
      return boneSkinMatrices;
    }

    function computeVertexSkinMatrix(mesh, vIdx, outMat) {
      var md = mesh.metadata;
      if (!md || !md.matricesIndices || !md.matricesWeights) {
        var bIdx = md && md.boneName !== undefined ? (boneIndexMap[md.boneName] || 0) : 0;
        var src = boneSkinMatrices.subarray(bIdx * 16, (bIdx + 1) * 16);
        for (var c = 0; c < 16; c++) outMat[c] = src[c];
        return outMat;
      }
      var mi = md.matricesIndices;
      var mw = md.matricesWeights;
      var base = vIdx * 4;
      outMat.fill(0);
      var wSum = 0;
      for (var k = 0; k < 4; k++) {
        var w = mw[base + k];
        if (w <= 0) continue;
        wSum += w;
        var bi2 = mi[base + k] | 0;
        var bOff = bi2 * 16;
        for (var m = 0; m < 16; m++) outMat[m] += boneSkinMatrices[bOff + m] * w;
      }
      if (wSum <= 1e-6) mat4Identity(outMat);
      return outMat;
    }

    function computePosedPositionsInto(mesh, outPosed) {
      var positions = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
      var numVerts = (positions.length / 3) | 0;
      var md = mesh.metadata;
      var mi = md && md.matricesIndices;
      var mw = md && md.matricesWeights;
      if (!mi || !mw) {
        outPosed.set(positions);
        return outPosed;
      }
      for (var v = 0; v < numVerts; v++) {
        var px = positions[v * 3], py = positions[v * 3 + 1], pz = positions[v * 3 + 2];
        var rx = 0, ry = 0, rz = 0;
        var wBase = v * 4;
        for (var k = 0; k < 4; k++) {
          var w = mw[wBase + k];
          if (w <= 0) continue;
          var bOff = (mi[wBase + k] | 0) * 16;
          rx += (px * boneSkinMatrices[bOff] + py * boneSkinMatrices[bOff + 4] + pz * boneSkinMatrices[bOff + 8] + boneSkinMatrices[bOff + 12]) * w;
          ry += (px * boneSkinMatrices[bOff + 1] + py * boneSkinMatrices[bOff + 5] + pz * boneSkinMatrices[bOff + 9] + boneSkinMatrices[bOff + 13]) * w;
          rz += (px * boneSkinMatrices[bOff + 2] + py * boneSkinMatrices[bOff + 6] + pz * boneSkinMatrices[bOff + 10] + boneSkinMatrices[bOff + 14]) * w;
        }
        outPosed[v * 3] = rx;
        outPosed[v * 3 + 1] = ry;
        outPosed[v * 3 + 2] = rz;
      }
      return outPosed;
    }

    function ensurePosedPositions(mesh, cache) {
      if (cache.posedSkinGen === boneSkinGeneration && cache.posedPosVersion === cache.posVersion) {
        return cache.workPosed;
      }
      var posed = computePosedPositionsInto(mesh, cache.workPosed);
      var numVerts = cache.numVerts;
      var minX = Infinity, minY = Infinity, minZ = Infinity;
      var maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
      for (var vi = 0; vi < numVerts; vi++) {
        var vx = posed[vi * 3], vy = posed[vi * 3 + 1], vz = posed[vi * 3 + 2];
        if (vx < minX) minX = vx; if (vx > maxX) maxX = vx;
        if (vy < minY) minY = vy; if (vy > maxY) maxY = vy;
        if (vz < minZ) minZ = vz; if (vz > maxZ) maxZ = vz;
      }
      cache.posedMinX = minX; cache.posedMinY = minY; cache.posedMinZ = minZ;
      cache.posedMaxX = maxX; cache.posedMaxY = maxY; cache.posedMaxZ = maxZ;
      cache.posedSkinGen = boneSkinGeneration;
      cache.posedPosVersion = cache.posVersion;
      return posed;
    }

    function patchPosedPositionsForTouched(mesh, cache, positions, touchedList, touchedCount) {
      var posed = cache.workPosed;
      var md = mesh.metadata;
      var mi = md && md.matricesIndices;
      var mw = md && md.matricesWeights;
      var minX = cache.posedMinX, minY = cache.posedMinY, minZ = cache.posedMinZ;
      var maxX = cache.posedMaxX, maxY = cache.posedMaxY, maxZ = cache.posedMaxZ;
      if (!mi || !mw) {
        for (var ti = 0; ti < touchedCount; ti++) {
          var v = touchedList[ti];
          var o = v * 3;
          var rx0 = positions[o], ry0 = positions[o + 1], rz0 = positions[o + 2];
          posed[o] = rx0; posed[o + 1] = ry0; posed[o + 2] = rz0;
          if (rx0 < minX) minX = rx0; if (rx0 > maxX) maxX = rx0;
          if (ry0 < minY) minY = ry0; if (ry0 > maxY) maxY = ry0;
          if (rz0 < minZ) minZ = rz0; if (rz0 > maxZ) maxZ = rz0;
        }
      } else {
        for (var ti2 = 0; ti2 < touchedCount; ti2++) {
          var v2 = touchedList[ti2];
          var o2 = v2 * 3;
          var px = positions[o2], py = positions[o2 + 1], pz = positions[o2 + 2];
          var rx = 0, ry = 0, rz = 0;
          var wBase = v2 * 4;
          for (var k = 0; k < 4; k++) {
            var w = mw[wBase + k];
            if (w <= 0) continue;
            var bOff = (mi[wBase + k] | 0) * 16;
            rx += (px * boneSkinMatrices[bOff] + py * boneSkinMatrices[bOff + 4] + pz * boneSkinMatrices[bOff + 8] + boneSkinMatrices[bOff + 12]) * w;
            ry += (px * boneSkinMatrices[bOff + 1] + py * boneSkinMatrices[bOff + 5] + pz * boneSkinMatrices[bOff + 9] + boneSkinMatrices[bOff + 13]) * w;
            rz += (px * boneSkinMatrices[bOff + 2] + py * boneSkinMatrices[bOff + 6] + pz * boneSkinMatrices[bOff + 10] + boneSkinMatrices[bOff + 14]) * w;
          }
          posed[o2] = rx; posed[o2 + 1] = ry; posed[o2 + 2] = rz;
          if (rx < minX) minX = rx; if (rx > maxX) maxX = rx;
          if (ry < minY) minY = ry; if (ry > maxY) maxY = ry;
          if (rz < minZ) minZ = rz; if (rz > maxZ) maxZ = rz;
        }
      }
      cache.posedMinX = minX; cache.posedMinY = minY; cache.posedMinZ = minZ;
      cache.posedMaxX = maxX; cache.posedMaxY = maxY; cache.posedMaxZ = maxZ;
    }

    // Fast zero-BVH Möller–Trumbore raycast against posed LBS facial meshes
    function raycastPosedSculptMeshes(rayOrigin, rayDir) {
      updateBoneSkinMatrices();
      var meshes = getMeshes ? getMeshes() : [];
      var ox = rayOrigin.x, oy = rayOrigin.y, oz = rayOrigin.z;
      var dx = rayDir.x, dy = rayDir.y, dz = rayDir.z;

      var bestT = Infinity;
      var bestHit = null;

      for (var m = 0; m < meshes.length; m++) {
        var mesh = meshes[m];
        if (!mesh || !mesh.isVisible || !mesh.metadata || !mesh.metadata.sculptable || !mesh.metadata.sculptCache) continue;
        var cache = mesh.metadata.sculptCache;
        var posed = ensurePosedPositions(mesh, cache);

        // Quick AABB slab test per mesh (unrolled, zero allocations)
        var tMin = 0, tMax = bestT;
        var t1, t2, sw, invD;
        var minX = cache.posedMinX - 0.002, maxX = cache.posedMaxX + 0.002;
        if (Math.abs(dx) < 1e-9) {
          if (ox < minX || ox > maxX) continue;
        } else {
          invD = 1.0 / dx;
          t1 = (minX - ox) * invD;
          t2 = (maxX - ox) * invD;
          if (t1 > t2) { sw = t1; t1 = t2; t2 = sw; }
          if (t1 > tMin) tMin = t1;
          if (t2 < tMax) tMax = t2;
          if (tMin > tMax) continue;
        }
        var minY = cache.posedMinY - 0.002, maxY = cache.posedMaxY + 0.002;
        if (Math.abs(dy) < 1e-9) {
          if (oy < minY || oy > maxY) continue;
        } else {
          invD = 1.0 / dy;
          t1 = (minY - oy) * invD;
          t2 = (maxY - oy) * invD;
          if (t1 > t2) { sw = t1; t1 = t2; t2 = sw; }
          if (t1 > tMin) tMin = t1;
          if (t2 < tMax) tMax = t2;
          if (tMin > tMax) continue;
        }
        var minZ = cache.posedMinZ - 0.002, maxZ = cache.posedMaxZ + 0.002;
        if (Math.abs(dz) < 1e-9) {
          if (oz < minZ || oz > maxZ) continue;
        } else {
          invD = 1.0 / dz;
          t1 = (minZ - oz) * invD;
          t2 = (maxZ - oz) * invD;
          if (t1 > t2) { sw = t1; t1 = t2; t2 = sw; }
          if (t1 > tMin) tMin = t1;
          if (t2 < tMax) tMax = t2;
          if (tMin > tMax) continue;
        }

        var indices = cache.indices;
        var bindPos = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
        for (var q = 0; q < indices.length; q += 3) {
          var i0 = indices[q], i1 = indices[q + 1], i2 = indices[q + 2];
          var p0x = posed[i0 * 3], p0y = posed[i0 * 3 + 1], p0z = posed[i0 * 3 + 2];
          var e1x = posed[i1 * 3] - p0x, e1y = posed[i1 * 3 + 1] - p0y, e1z = posed[i1 * 3 + 2] - p0z;
          var e2x = posed[i2 * 3] - p0x, e2y = posed[i2 * 3 + 1] - p0y, e2z = posed[i2 * 3 + 2] - p0z;

          var hx = dy * e2z - dz * e2y;
          var hy = dz * e2x - dx * e2z;
          var hz = dx * e2y - dy * e2x;
          var det = e1x * hx + e1y * hy + e1z * hz;
          if (Math.abs(det) < 1e-12) continue;
          var invDet = 1.0 / det;

          var sx = ox - p0x, sy = oy - p0y, sz = oz - p0z;
          var bu = (sx * hx + sy * hy + sz * hz) * invDet;
          if (bu < 0.0 || bu > 1.0) continue;

          var qx = sy * e1z - sz * e1y;
          var qy = sz * e1x - sx * e1z;
          var qz = sx * e1y - sy * e1x;
          var bv = (dx * qx + dy * qy + dz * qz) * invDet;
          if (bv < 0.0 || bu + bv > 1.0) continue;

          var tRay = (e2x * qx + e2y * qy + e2z * qz) * invDet;
          if (tRay > 1e-5 && tRay < bestT) {
            bestT = tRay;
            var bw = 1.0 - bu - bv;
            var bpx = bw * bindPos[i0 * 3] + bu * bindPos[i1 * 3] + bv * bindPos[i2 * 3];
            var bpy = bw * bindPos[i0 * 3 + 1] + bu * bindPos[i1 * 3 + 1] + bv * bindPos[i2 * 3 + 1];
            var bpz = bw * bindPos[i0 * 3 + 2] + bu * bindPos[i1 * 3 + 2] + bv * bindPos[i2 * 3 + 2];

            var mat0 = computeVertexSkinMatrix(mesh, i0, tmpMatA);
            var skinMat = new Float32Array(16);
            for (var sm = 0; sm < 16; sm++) skinMat[sm] = mat0[sm] * bw;
            var mat1 = computeVertexSkinMatrix(mesh, i1, tmpMatA);
            for (var sm1 = 0; sm1 < 16; sm1++) skinMat[sm1] += mat1[sm1] * bu;
            var mat2 = computeVertexSkinMatrix(mesh, i2, tmpMatA);
            for (var sm2 = 0; sm2 < 16; sm2++) skinMat[sm2] += mat2[sm2] * bv;

            var invSkin = new Float32Array(16);
            mat4InvertAffine(skinMat, invSkin);

            bestHit = {
              hit: true,
              distance: tRay,
              pickedMesh: mesh,
              pickedPoint: new BABYLON.Vector3(ox + dx * tRay, oy + dy * tRay, oz + dz * tRay),
              bindPoint: new BABYLON.Vector3(bpx, bpy, bpz),
              skinMatrix: skinMat,
              invSkinMatrix: invSkin
            };
          }
        }
      }
      return bestHit;
    }

    function pickAtPointer(pointerX, pointerY) {
      var scene = getScene ? getScene() : null;
      var camera = getCamera ? getCamera() : null;
      if (!scene || !camera) return null;
      var ray = scene.createPickingRay(pointerX, pointerY, BABYLON.Matrix.Identity(), camera);
      return raycastPosedSculptMeshes(ray.origin, ray.direction);
    }

    function resolveWorldToBind(mesh, worldPt) {
      updateBoneSkinMatrices();
      var cache = mesh.metadata && mesh.metadata.sculptCache;
      if (!cache) {
        return { bindPoint: { x: worldPt.x, y: worldPt.y, z: worldPt.z }, invSkinMatrix: mat4Identity(new Float32Array(16)) };
      }
      var posed = ensurePosedPositions(mesh, cache);
      var bestV = 0;
      var bestD = Infinity;
      for (var v = 0; v < cache.numVerts; v++) {
        var dx = posed[v * 3] - worldPt.x;
        var dy = posed[v * 3 + 1] - worldPt.y;
        var dz = posed[v * 3 + 2] - worldPt.z;
        var dSq = dx * dx + dy * dy + dz * dz;
        if (dSq < bestD) { bestD = dSq; bestV = v; }
      }
      computeVertexSkinMatrix(mesh, bestV, tmpMatB);
      var invSkin = new Float32Array(16);
      mat4InvertAffine(tmpMatB, invSkin);
      var bp = transformCoord(worldPt.x, worldPt.y, worldPt.z, invSkin);
      return { bindPoint: bp, invSkinMatrix: invSkin };
    }

    // ------------------------------------------------------------------------
    // Head rebuild lifecycle: eye floors, sculptable registration, mask colors
    // ------------------------------------------------------------------------

    function getSculptKey(meshName) {
      return (state.equipped && state.equipped.head)
        ? (state.equipped.head + ':' + meshName)
        : meshName;
    }

    function resolveSavedOffsetsForMesh(mesh, savedEntry, expectedFloatLength) {
      if (!savedEntry) return { offsets: null, resampled: false };
      var raw = null;
      if (Array.isArray(savedEntry) || ArrayBuffer.isView(savedEntry)) {
        raw = savedEntry;
      } else if (typeof savedEntry === 'object') {
        if (savedEntry.format === 'sparse_v1' && typeof savedEntry.vertexCount === 'number' && savedEntry.vertexCount > 0) {
          raw = expandSavedOffsets(savedEntry, savedEntry.vertexCount * 3);
        } else if (global.AFShareCode && typeof global.AFShareCode.unpackHeadSculpt === 'function') {
          var unpacked = global.AFShareCode.unpackHeadSculpt({ _m: savedEntry });
          if (unpacked && unpacked._m) raw = unpacked._m;
        }
        if (!raw) {
          var expanded = expandSavedOffsets(savedEntry, expectedFloatLength);
          return { offsets: expanded, resampled: false };
        }
      }
      if (!raw || !raw.length) return { offsets: null, resampled: false };
      if (raw.length === expectedFloatLength) {
        var clean = new Float32Array(expectedFloatLength);
        for (var ci = 0; ci < expectedFloatLength; ci++) {
          var cv = raw[ci];
          clean[ci] = (typeof cv === 'number' && isFinite(cv)) ? cv : 0;
        }
        return { offsets: clean, resampled: false };
      }
      var meta = mesh && mesh.metadata;
      if (meta && meta.numRings && meta.ringLen && global.AFShareCode && typeof global.AFShareCode.resampleLoftOffsets === 'function') {
        var resampled = global.AFShareCode.resampleLoftOffsets(raw, meta.numRings, meta.ringLen, { welded: !!meta.weldedLoft });
        if (resampled && resampled.length === expectedFloatLength) {
          return { offsets: Float32Array.from(resampled), resampled: true };
        }
      }
      return { offsets: null, resampled: false };
    }

    function beginHeadRebuild() {
      cancelPendingPointerMove();
      eyeFloors = [];
      pendingFacialMeshes = [];
      strokeState.open = false;
      strokeState.lastProgMeshName = null;
      strokeState.lastProgBindPoint = null;
    }

    function registerPartOnAttach(mesh, boneName, preBakeInfo) {
      mesh.metadata = mesh.metadata || {};
      if (isEyeFloorMesh(mesh.name) && preBakeInfo) {
        var hScale = (state.morphs && state.morphs.height > 0) ? state.morphs.height : 1.0;
        var rScale = mesh.metadata.authoredPack ? 1.0 : hScale;
        var centerWorld = preBakeInfo.worldCenter;
        eyeFloors.push({
          name: mesh.name,
          cx: centerWorld.x,
          cy: centerWorld.y,
          cz: centerWorld.z,
          rx: preBakeInfo.rx * rScale,
          ry: preBakeInfo.ry * rScale,
          rz: preBakeInfo.rz * rScale,
          rotY: preBakeInfo.rotY || 0
        });
        var eyeVerts = (mesh.getTotalVertices && mesh.getTotalVertices()) || 0;
        var eyeMask = new Float32Array(eyeVerts);
        eyeMask.fill(1.0);
        mesh.metadata.sculptable = false;
        mesh.metadata.isEyeFloor = true;
        mesh.metadata.sculptMask = eyeMask;
        mesh.metadata['.sculpt_mask'] = eyeMask;
        return;
      }

      if (isProtectedHeadSubmesh(mesh.name)) {
        var pVerts = (mesh.getTotalVertices && mesh.getTotalVertices()) || 0;
        var pMask = new Float32Array(pVerts);
        pMask.fill(1.0);
        mesh.metadata.sculptable = false;
        mesh.metadata.sculptMask = pMask;
        mesh.metadata['.sculpt_mask'] = pMask;
        return;
      }

      if (isSculptableFacialMesh(mesh.name, boneName)) {
        if (!mesh.metadata.weldedLoft && !mesh.metadata.weldedPrimitive && !mesh.metadata.authoredPack) {
          weldMeshVertices(BABYLON, mesh, 1e-5);
        }
        mesh.metadata.sculptable = true;
        pendingFacialMeshes.push(mesh);
      } else {
        mesh.metadata.sculptable = false;
      }
    }

    function finalizeHeadGeometry() {
      var rigNodes = getRigNodes ? getRigNodes() : null;
      var hScale = (state.morphs && state.morphs.height > 0) ? state.morphs.height : 1.0;
      var headOrigin = { x: 0, y: 1.97 * hScale, z: 0.03 * hScale };
      if (rigNodes && rigNodes['Head']) {
        rigNodes['Head'].computeWorldMatrix(true);
        var hp = rigNodes['Head'].getAbsolutePosition();
        headOrigin = { x: hp.x, y: hp.y, z: hp.z };
      }

      for (var i = 0; i < pendingFacialMeshes.length; i++) {
        var mesh = pendingFacialMeshes[i];
        var isAuthored = !!(mesh.metadata && mesh.metadata.authoredPack);
        var meshScale = isAuthored ? 1.0 : hScale;
        var meshHeadOrigin = (isAuthored && hScale > 0)
          ? { x: headOrigin.x / hScale, y: headOrigin.y / hScale, z: headOrigin.z / hScale }
          : headOrigin;
        var cache = prepareSculptableMesh(BABYLON, mesh, eyeFloors, meshHeadOrigin, meshScale);
        if (!cache) continue;

        var sculptKey = getSculptKey(mesh.name);
        mesh.metadata.sculptKey = sculptKey;
        mesh.metadata.bindPositions = cache.basePositions;

        var tier = getSubdTier();
        var tiers = ensureHeadSculptTiers();
        var tierSaved = tiers[tier] && tiers[tier][sculptKey];
        var saved = tierSaved || (state.headSculpt && state.headSculpt[sculptKey]);
        if (!saved && sculptKey !== mesh.name && state.headSculpt && state.headSculpt[mesh.name]) {
          saved = state.headSculpt[mesh.name];
        }
        if (saved) {
          var positions = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
          if (!(positions instanceof Float32Array)) positions = new Float32Array(positions);
          var resolvedInfo = resolveSavedOffsetsForMesh(mesh, saved, positions.length);
          var denseOffsets = resolvedInfo.offsets;
          var anyMoved = false;
          if (denseOffsets) {
            for (var k = 0; k < positions.length; k++) {
              if (denseOffsets[k] !== 0) {
                positions[k] = cache.basePositions[k] + denseOffsets[k] * meshScale;
                anyMoved = true;
              }
            }
          }
          if (anyMoved) {
            for (var v = 0; v < cache.numVerts; v++) {
              applyVertexFloorsAndGuardrails(positions, v, cache, eyeFloors, state.symmetry);
            }
            if (state.symmetry) reconcileMirrorSymmetry(positions, cache);
            if (!resolvedInfo.resampled) {
              for (var u = 0; u < positions.length; u++) {
                denseOffsets[u] = (positions[u] - cache.basePositions[u]) / meshScale;
              }
              state.headSculpt[sculptKey] = denseOffsets;
              tiers[tier][sculptKey] = new Float32Array(denseOffsets);
            }
            mesh.updateVerticesData(BABYLON.VertexBuffer.PositionKind, positions, true);
            invalidateAuthoredCoatWeights(mesh);
            cache.posVersion++;
            computeNormalsInto(positions, cache.indices, cache.workNormals, cache.normalSign);
            mesh.updateVerticesData(BABYLON.VertexBuffer.NormalKind, cache.workNormals, true);
          }
        }
      }
      pendingFacialMeshes = [];
    }

    function refreshMeshMaskColors(mesh) {
      if (!mesh || !mesh.metadata || !mesh.metadata.coatColors || state.showWeightHeatmap) return;
      var coat = mesh.metadata.coatColors;
      var cache = mesh.metadata.sculptCache;
      if (!cache || !cache.sculptMask) {
        writeMeshColors(BABYLON, mesh, coat);
        return;
      }
      var mask = cache.sculptMask;
      var numVerts = cache.numVerts;
      var hasMask = false;
      for (var check = 0; check < numVerts; check++) {
        if (mask[check] > 1e-4) { hasMask = true; break; }
      }
      if (!hasMask) {
        writeMeshColors(BABYLON, mesh, coat);
        if (mesh.metadata.defaultMaterial) mesh.material = mesh.metadata.defaultMaterial;
        return;
      }
      var tinted = new Float32Array(numVerts * 4);
      for (var v = 0; v < numVerts; v++) {
        var m = Math.max(0, Math.min(1, mask[v]));
        var keep = 1.0 - m * 0.72;
        tinted[v * 4] = coat[v * 4] * keep + 0.08 * m;
        tinted[v * 4 + 1] = coat[v * 4 + 1] * keep + 0.11 * m;
        tinted[v * 4 + 2] = coat[v * 4 + 2] * keep + 0.16 * m;
        tinted[v * 4 + 3] = 1.0;
      }
      writeMeshColors(BABYLON, mesh, tinted);
      var defMat = mesh.metadata.defaultMaterial || mesh.material;
      if (defMat && !defMat.useVertexColors) {
        var sc = getScene ? getScene() : null;
        if (sc) {
          if (!sc.__afMaskPreviewMat) {
            var pm = new BABYLON.StandardMaterial('afMaskPreviewMat', sc);
            pm.diffuseColor = new BABYLON.Color3(1, 1, 1);
            pm.useVertexColors = true;
            pm.backFaceCulling = false;
            sc.__afMaskPreviewMat = pm;
          }
          mesh.material = sc.__afMaskPreviewMat;
        }
      }
    }

    // ------------------------------------------------------------------------
    // Undo Stack (supports single-mesh & multi-mesh strokes + masks)
    // ------------------------------------------------------------------------

    function createMeshSnapshot(mesh) {
      var pos = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
      var cache = mesh.metadata && mesh.metadata.sculptCache;
      var sculptKey = (mesh.metadata && mesh.metadata.sculptKey) || getSculptKey(mesh.name);
      var existingOffsets = state.headSculpt && state.headSculpt[sculptKey];
      var tier = getSubdTier();
      var tiers = ensureHeadSculptTiers();
      var existingTierOffsets = tiers[tier] && tiers[tier][sculptKey];
      var clonedOffsets = null;
      if (existingOffsets) {
        if (ArrayBuffer.isView(existingOffsets)) {
          clonedOffsets = new Float32Array(existingOffsets);
        } else if (Array.isArray(existingOffsets)) {
          clonedOffsets = Float32Array.from(existingOffsets);
        } else {
          clonedOffsets = expandSavedOffsets(existingOffsets, pos.length);
        }
      }
      var clonedTierOffsets = null;
      if (existingTierOffsets) {
        if (ArrayBuffer.isView(existingTierOffsets)) {
          clonedTierOffsets = new Float32Array(existingTierOffsets);
        } else if (Array.isArray(existingTierOffsets)) {
          clonedTierOffsets = Float32Array.from(existingTierOffsets);
        } else {
          clonedTierOffsets = expandSavedOffsets(existingTierOffsets, pos.length);
        }
      }
      return {
        name: mesh.name,
        sculptKey: sculptKey,
        tier: tier,
        mesh: mesh,
        positions: new Float32Array(pos),
        offsets: clonedOffsets,
        tierOffsets: clonedTierOffsets,
        mask: cache && cache.sculptMask ? new Float32Array(cache.sculptMask) : null
      };
    }

    function pushUndo(mesh) {
      if (!mesh) return;
      state.sculptUndo.push({ snapshots: [createMeshSnapshot(mesh)] });
      if (state.sculptUndo.length > MAX_UNDO_STEPS) state.sculptUndo.shift();
    }

    function undoStroke() {
      var entry = state.sculptUndo.pop();
      if (!entry) return false;
      var list = entry.snapshots || [entry];
      var meshes = getMeshes ? getMeshes() : [];
      var hScale = (state.morphs && state.morphs.height > 0) ? state.morphs.height : 1.0;

      for (var i = 0; i < list.length; i++) {
        var item = list[i];
        var sculptKey = item.sculptKey || getSculptKey(item.name);
        var mesh = meshes.find(function (m) {
          if (m.metadata && m.metadata.sculptKey) return m.metadata.sculptKey === sculptKey;
          return m.name === item.name;
        });
        var restoredOffsets = item.offsets ? new Float32Array(item.offsets) : null;
        var hasAny = false;
        if (restoredOffsets) {
          for (var k = 0; k < restoredOffsets.length; k++) {
            if (isFinite(restoredOffsets[k]) && Math.abs(restoredOffsets[k]) > SPARSE_DELTA_EPS) { hasAny = true; break; }
          }
        }
        var tiers = ensureHeadSculptTiers();
        var itemTier = item.tier || getSubdTier();
        if (hasAny) {
          state.headSculpt[sculptKey] = restoredOffsets;
        } else {
          delete state.headSculpt[sculptKey];
        }
        var restoredTierOffsets = item.tierOffsets ? new Float32Array(item.tierOffsets) : null;
        var hasTierAny = false;
        if (restoredTierOffsets) {
          for (var tk = 0; tk < restoredTierOffsets.length; tk++) {
            if (isFinite(restoredTierOffsets[tk]) && Math.abs(restoredTierOffsets[tk]) > SPARSE_DELTA_EPS) { hasTierAny = true; break; }
          }
        }
        if (hasTierAny) {
          tiers[itemTier][sculptKey] = restoredTierOffsets;
        } else if (tiers[itemTier]) {
          delete tiers[itemTier][sculptKey];
        }

        if (mesh) {
          var meshScale = (mesh.metadata && mesh.metadata.authoredPack) ? 1.0 : hScale;
          var cache = mesh.metadata && mesh.metadata.sculptCache;
          var pos = null;
          if (item.mesh === mesh && item.positions && (!cache || item.positions.length === cache.basePositions.length)) {
            pos = new Float32Array(item.positions);
          } else if (cache && cache.basePositions) {
            pos = new Float32Array(cache.basePositions);
            if (hasAny) {
              var resolved = resolveSavedOffsetsForMesh(mesh, restoredOffsets, pos.length).offsets;
              if (resolved) {
                for (var ri = 0; ri < pos.length; ri++) {
                  pos[ri] += resolved[ri] * meshScale;
                }
              }
            }
          } else if (item.positions) {
            pos = new Float32Array(item.positions);
          }
          if (pos) {
            mesh.updateVerticesData(BABYLON.VertexBuffer.PositionKind, pos, true);
            invalidateAuthoredCoatWeights(mesh);
            if (cache) {
              cache.posVersion++;
              computeNormalsInto(pos, cache.indices, cache.workNormals, cache.normalSign);
              mesh.updateVerticesData(BABYLON.VertexBuffer.NormalKind, cache.workNormals, true);
              if (item.mask && cache.sculptMask && item.mask.length === cache.sculptMask.length) {
                cache.sculptMask.set(item.mask);
                refreshMeshMaskColors(mesh);
              }
            } else {
              var normals = [];
              BABYLON.VertexData.ComputeNormals(pos, mesh.getIndices(), normals);
              mesh.updateVerticesData(BABYLON.VertexBuffer.NormalKind, normals, true);
            }
          }
        }
      }
      setStatusText('Last sculpt stroke undone.');
      return true;
    }

    function clearAllMasks() {
      var meshes = getMeshes ? getMeshes() : [];
      var snaps = [];
      meshes.forEach(function (mesh) {
        var cache = mesh.metadata && mesh.metadata.sculptCache;
        if (!cache || !cache.sculptMask) return;
        for (var i = 0; i < cache.sculptMask.length; i++) {
          if (cache.sculptMask[i] > 0) {
            snaps.push(createMeshSnapshot(mesh));
            cache.sculptMask.fill(0);
            refreshMeshMaskColors(mesh);
            break;
          }
        }
      });
      if (snaps.length) {
        state.sculptUndo.push({ snapshots: snaps });
        if (state.sculptUndo.length > MAX_UNDO_STEPS) state.sculptUndo.shift();
        onStrokeCommit('sculpt_clear_mask');
      }
      setStatusText('Cleared .sculpt_mask weights across facial meshes.');
    }

    function resetAllSculpt() {
      var meshes = getMeshes ? getMeshes() : [];
      var snaps = [];
      meshes.forEach(function (mesh) {
        var cache = mesh.metadata && mesh.metadata.sculptCache;
        if (!cache) return;
        snaps.push(createMeshSnapshot(mesh));
        var resetPos = new Float32Array(cache.basePositions);
        cache.sculptMask.fill(0);
        mesh.updateVerticesData(BABYLON.VertexBuffer.PositionKind, resetPos, true);
        invalidateAuthoredCoatWeights(mesh);
        cache.posVersion++;
        computeNormalsInto(resetPos, cache.indices, cache.workNormals, cache.normalSign);
        mesh.updateVerticesData(BABYLON.VertexBuffer.NormalKind, cache.workNormals, true);
        refreshMeshMaskColors(mesh);
      });
      if (snaps.length) {
        state.sculptUndo.push({ snapshots: snaps });
        if (state.sculptUndo.length > MAX_UNDO_STEPS) state.sculptUndo.shift();
      }
      var tiers = ensureHeadSculptTiers();
      if (state.equipped && state.equipped.head) {
        var activePrefix = state.equipped.head + ':';
        Object.keys(state.headSculpt || {}).forEach(function (k) {
          if (k.indexOf(activePrefix) === 0 || k.indexOf(':') < 0) delete state.headSculpt[k];
        });
        ['high', 'base'].forEach(function (t) {
          Object.keys(tiers[t] || {}).forEach(function (k) {
            if (k.indexOf(activePrefix) === 0 || k.indexOf(':') < 0) delete tiers[t][k];
          });
        });
      } else {
        state.headSculpt = {};
        state.headSculptTiers = { high: {}, base: {} };
      }
      onStrokeCommit('sculpt_reset');
      setStatusText('Reset sculpted head offsets to base anatomy.');
    }

    // ------------------------------------------------------------------------
    // Core Brush Deformation Tick (Bind-Space, Symmetric, Floor-Clamped)
    // ------------------------------------------------------------------------

    function fitLocalBrushPlane(positions, normals, numVerts, cx, cy, cz, radius) {
      var invR = 1.0 / radius;
      var rSq = radius * radius;
      var minX = cx - radius, maxX = cx + radius;
      var minY = cy - radius, maxY = cy + radius;
      var minZ = cz - radius, maxZ = cz + radius;
      var wSum = 0;
      var px = 0, py = 0, pz = 0;
      var nx = 0, ny = 0, nz = 0;
      for (var v = 0; v < numVerts; v++) {
        var k = v * 3;
        var vx = positions[k];
        if (vx < minX || vx > maxX) continue;
        var vy = positions[k + 1];
        if (vy < minY || vy > maxY) continue;
        var vz = positions[k + 2];
        if (vz < minZ || vz > maxZ) continue;
        var dx = vx - cx;
        var dy = vy - cy;
        var dz = vz - cz;
        var dSq = dx * dx + dy * dy + dz * dz;
        if (dSq >= rSq) continue;
        var t = 1.0 - Math.sqrt(dSq) * invR;
        var w = t * t * (3.0 - 2.0 * t);
        wSum += w;
        px += vx * w;
        py += vy * w;
        pz += vz * w;
        nx += normals[k] * w;
        ny += normals[k + 1] * w;
        nz += normals[k + 2] * w;
      }
      if (wSum < 1e-8) {
        return { px: cx, py: cy, pz: cz, nx: 0, ny: 1, nz: 0 };
      }
      px /= wSum; py /= wSum; pz /= wSum;
      var nLen = Math.sqrt(nx * nx + ny * ny + nz * nz);
      if (nLen > 1e-8) {
        nx /= nLen; ny /= nLen; nz /= nLen;
      } else {
        nx = 0; ny = 1; nz = 0;
      }
      return { px: px, py: py, pz: pz, nx: nx, ny: ny, nz: nz };
    }

    function computeFieldFalloff(vx, vy, vz, cx, cy, cz, radius, invR, tool, tangent, planeN) {
      var dx = vx - cx, dy = vy - cy, dz = vz - cz;
      if (tool === 'clay_strips' && tangent) {
        // Rectangular/elongated clay strip stamp along stroke tangent
        var along = dx * tangent.x + dy * tangent.y + dz * tangent.z;
        var uAlong = Math.abs(along) * invR * 0.85;
        if (uAlong >= 1.0) return 0;
        var nh = planeN ? (dx * planeN.x + dy * planeN.y + dz * planeN.z) : 0;
        var uNorm = Math.abs(nh) * invR;
        if (uNorm >= 1.0) return 0;
        var latX = dx - along * tangent.x - (planeN ? nh * planeN.x : 0);
        var latY = dy - along * tangent.y - (planeN ? nh * planeN.y : 0);
        var latZ = dz - along * tangent.z - (planeN ? nh * planeN.z : 0);
        var latScale = invR * 1.15;
        var uLatSq = (latX * latX + latY * latY + latZ * latZ) * latScale * latScale;
        if (uLatSq >= 1.0) return 0;
        var uLat = Math.sqrt(uLatSq);
        var boxDist = uAlong > uLat ? (uAlong > uNorm ? uAlong : uNorm) : (uLat > uNorm ? uLat : uNorm);
        var ts = 1.0 - boxDist;
        return ts * ts * (3.0 - 2.0 * ts);
      }
      var dSq = dx * dx + dy * dy + dz * dz;
      if (dSq >= radius * radius) return 0;
      var t = 1.0 - Math.sqrt(dSq) * invR;
      return t * t * (3.0 - 2.0 * t);
    }

    function applyBrushTick(pick, extraOptions) {
      var opts = extraOptions || {};
      var mesh = pick && pick.pickedMesh;
      if (!mesh || !mesh.metadata || !mesh.metadata.sculptable) return false;
      var worldOrBindPt = (pick && (pick.bindPoint || pick.pickedPoint)) || null;
      if (!worldOrBindPt) return false;

      var cache = mesh.metadata.sculptCache;
      if (!cache) {
        var hScale = (state.morphs && state.morphs.height > 0) ? state.morphs.height : 1.0;
        cache = prepareSculptableMesh(BABYLON, mesh, eyeFloors, { x: 0, y: 1.97 * hScale, z: 0.03 * hScale }, hScale);
        if (!cache) return false;
      }

      var positions = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
      var normals = mesh.getVerticesData(BABYLON.VertexBuffer.NormalKind);
      if (!positions || !normals) return false;
      if (!(positions instanceof Float32Array)) positions = new Float32Array(positions);
      if (!(normals instanceof Float32Array)) normals = new Float32Array(normals);

      // Transform raycast hit and drag delta into bind space
      var bindPt;
      var invSkin;
      if (pick.bindPoint) {
        bindPt = { x: pick.bindPoint.x, y: pick.bindPoint.y, z: pick.bindPoint.z };
        invSkin = pick.invSkinMatrix || mat4Identity(tmpInvSkin);
      } else if (opts.space === 'bind' || pick.space === 'bind') {
        bindPt = { x: pick.pickedPoint.x, y: pick.pickedPoint.y, z: pick.pickedPoint.z };
        invSkin = mat4Identity(tmpInvSkin);
      } else {
        var resolved = resolveWorldToBind(mesh, pick.pickedPoint);
        bindPt = resolved.bindPoint;
        invSkin = resolved.invSkinMatrix;
      }

      var tool = resolveTool(opts.tool || state.sculptTool);
      var radius = Math.max(0.005, opts.radius !== undefined ? opts.radius : state.sculptRadius);
      var invR = 1.0 / radius;
      var rawStrength = Math.max(0.01, opts.strength !== undefined ? opts.strength : state.sculptStrength);
      var symmetry = opts.symmetry !== undefined ? opts.symmetry : !!state.symmetry;

      // Determine bind-space stroke delta (for grab, clay_strips, pinch, crease)
      var bindDelta = { x: 0, y: 0, z: 0 };
      if (opts.bindDelta) {
        bindDelta = opts.bindDelta;
      } else if (opts.dragDelta || pick.dragDelta) {
        var wd = opts.dragDelta || pick.dragDelta;
        bindDelta = (opts.space === 'bind' || pick.space === 'bind')
          ? { x: wd.x, y: wd.y, z: wd.z }
          : transformVector(wd.x, wd.y, wd.z, invSkin);
      } else if (strokeState.open && strokeState.prevBindPoint && strokeState.activeMesh === mesh) {
        bindDelta = {
          x: bindPt.x - strokeState.prevBindPoint.x,
          y: bindPt.y - strokeState.prevBindPoint.y,
          z: bindPt.z - strokeState.prevBindPoint.z
        };
      } else if (!strokeState.open) {
        if (strokeState.lastProgMeshName === mesh.name && strokeState.lastProgBindPoint) {
          bindDelta = {
            x: bindPt.x - strokeState.lastProgBindPoint.x,
            y: bindPt.y - strokeState.lastProgBindPoint.y,
            z: bindPt.z - strokeState.lastProgBindPoint.z
          };
        }
        strokeState.lastProgMeshName = mesh.name;
        strokeState.lastProgBindPoint = { x: bindPt.x, y: bindPt.y, z: bindPt.z };
      }

      if (strokeState.open && strokeState.activeMesh === mesh) {
        strokeState.prevBindPoint = { x: bindPt.x, y: bindPt.y, z: bindPt.z };
      }

      var numVerts = cache.numVerts;
      var before = cache.workBefore;
      before.set(positions);
      var mask = cache.sculptMask;

      // Primary (+C) and mirrored (-X) brush centers & planes in bind space
      var cPos = { x: bindPt.x, y: bindPt.y, z: bindPt.z };
      var cNeg = symmetry ? { x: -bindPt.x, y: bindPt.y, z: bindPt.z } : null;

      var planePos = null, planeNeg = null;
      if (tool === 'clay_strips' || tool === 'scrape' || tool === 'flatten' || tool === 'pinch' || tool === 'crease') {
        planePos = fitLocalBrushPlane(before, normals, numVerts, cPos.x, cPos.y, cPos.z, radius);
        if (cNeg) {
          planeNeg = {
            px: -planePos.px, py: planePos.py, pz: planePos.pz,
            nx: -planePos.nx, ny: planePos.ny, nz: planePos.nz
          };
        }
      }

      var tangentPos = null, tangentNeg = null;
      var deltaLen = Math.sqrt(bindDelta.x * bindDelta.x + bindDelta.y * bindDelta.y + bindDelta.z * bindDelta.z);
      if (deltaLen > 1e-5 && planePos) {
        var dotTN = bindDelta.x * planePos.nx + bindDelta.y * planePos.ny + bindDelta.z * planePos.nz;
        var tx = bindDelta.x - dotTN * planePos.nx;
        var ty = bindDelta.y - dotTN * planePos.ny;
        var tz = bindDelta.z - dotTN * planePos.nz;
        var tLen = Math.sqrt(tx * tx + ty * ty + tz * tz);
        if (tLen > 1e-5) {
          tangentPos = { x: tx / tLen, y: ty / tLen, z: tz / tLen };
          if (cNeg) tangentNeg = { x: -tangentPos.x, y: tangentPos.y, z: tangentPos.z };
        }
      }

      var normalStep = rawStrength * 0.012;
      var grabGain = Math.min(1.0, rawStrength / 0.35);
      var smoothRate = Math.min(0.65, rawStrength * 0.63);
      var clayCap = radius * 0.24 * rawStrength;
      var clayStep = rawStrength * 0.014;
      var scrapeOffset = -0.06 * radius * rawStrength;
      var planarRate = Math.min(0.85, rawStrength * 0.60);
      var maskErase = !!(opts.maskErase !== undefined ? opts.maskErase : state.sculptMaskErase);

      var anyMaskEdited = false;
      var anyGeomEdited = false;
      var evalX = 0, evalY = 0, evalZ = 0;

      function evalBrushVectorAtCenter(v, vx, vy, vz, center, plane, tangent, dragVec, falloff) {
        var k = v * 3;
        if (tool === 'inflate' || tool === 'deflate') {
          var dir = tool === 'deflate' ? -1.0 : 1.0;
          var s = normalStep * falloff * dir;
          evalX = normals[k] * s; evalY = normals[k + 1] * s; evalZ = normals[k + 2] * s;
          return;
        }
        if (tool === 'grab') {
          var g = grabGain * falloff;
          evalX = dragVec.x * g; evalY = dragVec.y * g; evalZ = dragVec.z * g;
          return;
        }
        if (tool === 'clay_strips') {
          var hClay = (vx - plane.px) * plane.nx + (vy - plane.py) * plane.ny + (vz - plane.pz) * plane.nz;
          if (hClay >= clayCap) { evalX = 0; evalY = 0; evalZ = 0; return; }
          var lift = Math.min(clayCap - hClay, clayStep * falloff);
          evalX = plane.nx * lift; evalY = plane.ny * lift; evalZ = plane.nz * lift;
          return;
        }
        if (tool === 'scrape') {
          var hScrape = (vx - plane.px) * plane.nx + (vy - plane.py) * plane.ny + (vz - plane.pz) * plane.nz;
          if (hScrape <= scrapeOffset) { evalX = 0; evalY = 0; evalZ = 0; return; }
          var pullScrape = -(hScrape - scrapeOffset) * planarRate * falloff;
          evalX = plane.nx * pullScrape; evalY = plane.ny * pullScrape; evalZ = plane.nz * pullScrape;
          return;
        }
        if (tool === 'flatten') {
          var hFlat = (vx - plane.px) * plane.nx + (vy - plane.py) * plane.ny + (vz - plane.pz) * plane.nz;
          var pullFlat = -hFlat * planarRate * falloff;
          evalX = plane.nx * pullFlat; evalY = plane.ny * pullFlat; evalZ = plane.nz * pullFlat;
          return;
        }
        if (tool === 'pinch' || tool === 'crease') {
          var rx = vx - center.x, ry = vy - center.y, rz = vz - center.z;
          var rDotN = rx * plane.nx + ry * plane.ny + rz * plane.nz;
          var qx = rx - rDotN * plane.nx;
          var qy = ry - rDotN * plane.ny;
          var qz = rz - rDotN * plane.nz;
          if (tangent) {
            var qDotT = qx * tangent.x + qy * tangent.y + qz * tangent.z;
            qx -= qDotT * tangent.x;
            qy -= qDotT * tangent.y;
            qz -= qDotT * tangent.z;
          }
          var pRate = (tool === 'crease' ? 0.30 : 0.36) * rawStrength * falloff;
          var dxP = -qx * pRate;
          var dyP = -qy * pRate;
          var dzP = -qz * pRate;
          if (tool === 'crease') {
            var groove = -rawStrength * 0.014 * falloff * falloff;
            dxP += plane.nx * groove;
            dyP += plane.ny * groove;
            dzP += plane.nz * groove;
          }
          evalX = dxP; evalY = dyP; evalZ = dzP;
          return;
        }
        // smooth: one-ring unique-neighbor Laplacian
        var nStart = cache.neighborOffsets[v];
        var nEnd = cache.neighborOffsets[v + 1];
        var nCount = nEnd - nStart;
        if (nCount <= 0) { evalX = 0; evalY = 0; evalZ = 0; return; }
        var sx = 0, sy = 0, sz = 0;
        for (var ni = nStart; ni < nEnd; ni++) {
          var nb = cache.neighborIndices[ni] * 3;
          sx += before[nb];
          sy += before[nb + 1];
          sz += before[nb + 2];
        }
        var invCnt = 1.0 / nCount;
        var lam = smoothRate * falloff;
        evalX = (sx * invCnt - vx) * lam;
        evalY = (sy * invCnt - vy) * lam;
        evalZ = (sz * invCnt - vz) * lam;
      }

      var dragNeg = { x: -bindDelta.x, y: bindDelta.y, z: bindDelta.z };
      var pNormPos = planePos ? { x: planePos.nx, y: planePos.ny, z: planePos.nz } : null;
      var pNormNeg = planeNeg ? { x: planeNeg.nx, y: planeNeg.ny, z: planeNeg.nz } : null;
      var touched = cache.workTouched;
      var touchedList = cache.workTouchedList;
      var touchedCount = 0;

      // Conservative AABB pre-check around primary (+C) and mirrored (-X) brush centers
      var boxR = (tool === 'clay_strips' && tangentPos) ? (radius * 1.8) : radius;
      var posMinX = cPos.x - boxR, posMaxX = cPos.x + boxR;
      var posMinY = cPos.y - boxR, posMaxY = cPos.y + boxR;
      var posMinZ = cPos.z - boxR, posMaxZ = cPos.z + boxR;
      var negMinX = cNeg ? (cNeg.x - boxR) : 0, negMaxX = cNeg ? (cNeg.x + boxR) : 0;
      var negMinY = cNeg ? (cNeg.y - boxR) : 0, negMaxY = cNeg ? (cNeg.y + boxR) : 0;
      var negMinZ = cNeg ? (cNeg.z - boxR) : 0, negMaxZ = cNeg ? (cNeg.z + boxR) : 0;

      for (var v = 0; v < numVerts; v++) {
        var k = v * 3;
        var vx = before[k], vy = before[k + 1], vz = before[k + 2];

        var inPos = (vx >= posMinX && vx <= posMaxX && vy >= posMinY && vy <= posMaxY && vz >= posMinZ && vz <= posMaxZ);
        var inNeg = cNeg !== null && (vx >= negMinX && vx <= negMaxX && vy >= negMinY && vy <= negMaxY && vz >= negMinZ && vz <= negMaxZ);
        if (!inPos && !inNeg) continue;

        var fPos = inPos ? computeFieldFalloff(vx, vy, vz, cPos.x, cPos.y, cPos.z, radius, invR, tool, tangentPos, pNormPos) : 0;
        var fNeg = inNeg ? computeFieldFalloff(vx, vy, vz, cNeg.x, cNeg.y, cNeg.z, radius, invR, tool, tangentNeg, pNormNeg) : 0;
        if (fPos <= 0 && fNeg <= 0) continue;

        if (tool === 'mask') {
          var fMask = cNeg ? ((fPos + fNeg) / Math.max(1.0, fPos + fNeg)) : fPos;
          var mStep = rawStrength * 0.45 * fMask * (maskErase ? -1.0 : 1.0);
          mask[v] = Math.max(0.0, Math.min(1.0, mask[v] + mStep));
          if (!touched[v]) {
            touched[v] = 1;
            touchedList[touchedCount++] = v;
          }
          if (symmetry) {
            var mirMaskV = cache.mirrorIndex[v];
            if (mirMaskV >= 0 && !touched[mirMaskV]) {
              touched[mirMaskV] = 1;
              touchedList[touchedCount++] = mirMaskV;
            }
          }
          anyMaskEdited = true;
          continue;
        }

        var unmasked = 1.0 - Math.max(0.0, Math.min(1.0, mask[v]));
        if (unmasked <= 1e-5) continue;

        var totX = 0, totY = 0, totZ = 0;
        if (cNeg) {
          var normDenom = 1.0 / Math.max(1.0, fPos + fNeg);
          if (fPos > 0) {
            evalBrushVectorAtCenter(v, vx, vy, vz, cPos, planePos, tangentPos, bindDelta, fPos);
            totX += evalX; totY += evalY; totZ += evalZ;
          }
          if (fNeg > 0) {
            evalBrushVectorAtCenter(v, vx, vy, vz, cNeg, planeNeg, tangentNeg, dragNeg, fNeg);
            totX += evalX; totY += evalY; totZ += evalZ;
          }
          // When both fields overlap near x=0, normalize by max(1, fPos+fNeg) so midline amplitude isn't doubled
          if (fPos > 0 && fNeg > 0 && tool !== 'grab') {
            totX *= normDenom; totY *= normDenom; totZ *= normDenom;
          } else if (tool === 'grab') {
            var gDenom = 1.0 / Math.max(1.0, fPos + fNeg);
            totX *= gDenom; totY *= gDenom; totZ *= gDenom;
          }
        } else {
          evalBrushVectorAtCenter(v, vx, vy, vz, cPos, planePos, tangentPos, bindDelta, fPos);
          totX = evalX; totY = evalY; totZ = evalZ;
        }

        positions[k] = vx + totX * unmasked;
        positions[k + 1] = vy + totY * unmasked;
        positions[k + 2] = vz + totZ * unmasked;

        applyVertexFloorsAndGuardrails(positions, v, cache, eyeFloors, symmetry);
        if (!touched[v]) {
          touched[v] = 1;
          touchedList[touchedCount++] = v;
        }
        if (symmetry) {
          var mirV = cache.mirrorIndex[v];
          if (mirV >= 0 && !touched[mirV]) {
            touched[mirV] = 1;
            touchedList[touchedCount++] = mirV;
          }
        }
        anyGeomEdited = true;
      }

      if (anyMaskEdited) {
        if (symmetry) {
          for (var mti = 0; mti < touchedCount; mti++) {
            var mv = touchedList[mti];
            var mp = cache.mirrorIndex[mv];
            if (mp > mv) {
              var avgM = 0.5 * (mask[mv] + mask[mp]);
              mask[mv] = avgM; mask[mp] = avgM;
            }
          }
        }
        for (var cm = 0; cm < touchedCount; cm++) touched[touchedList[cm]] = 0;
        refreshMeshMaskColors(mesh);
        return true;
      }

      if (!anyGeomEdited) {
        for (var c0 = 0; c0 < touchedCount; c0++) touched[touchedList[c0]] = 0;
        return (tool === 'grab');
      }

      var canPatchPosed = (cache.posedSkinGen === boneSkinGeneration && cache.posedPosVersion === cache.posVersion);

      if (symmetry) {
        // Ensure both sides of every touched mirror pair are marked & in touchedList before reconciling & clamping
        var initialTouched = touchedCount;
        for (var tti0 = 0; tti0 < initialTouched; tti0++) {
          var tv0 = touchedList[tti0];
          var tm0 = cache.mirrorIndex[tv0];
          if (tm0 >= 0 && !touched[tm0]) {
            touched[tm0] = 1;
            touchedList[touchedCount++] = tm0;
          }
        }
        reconcileMirrorSymmetry(positions, cache, touched, touchedList, touchedCount);
        for (var fti = 0; fti < touchedCount; fti++) {
          applyVertexFloorsAndGuardrails(positions, touchedList[fti], cache, eyeFloors, true);
        }
        reconcileMirrorSymmetry(positions, cache, touched, touchedList, touchedCount);
        for (var fti2 = 0; fti2 < touchedCount; fti2++) {
          applyVertexFloorsAndGuardrails(positions, touchedList[fti2], cache, eyeFloors, true);
        }
      }

      // Update accumulated height-normalized offsets relative to unsculpted basePositions
      var sculptKey = (mesh.metadata && mesh.metadata.sculptKey) || getSculptKey(mesh.name);
      var hScale = (state.morphs && state.morphs.height > 0) ? state.morphs.height : 1.0;
      var offsetScale = (mesh.metadata && mesh.metadata.authoredPack) ? 1.0 : hScale;
      var invOffsetScale = 1.0 / offsetScale;
      var offsets = state.headSculpt[sculptKey];
      var freshOffsets = (!offsets || offsets.length !== positions.length || !(offsets instanceof Float32Array));
      if (freshOffsets) {
        offsets = new Float32Array(positions.length);
        state.headSculpt[sculptKey] = offsets;
        for (var oi = 0; oi < positions.length; oi++) {
          var deltaAll = (positions[oi] - cache.basePositions[oi]) * invOffsetScale;
          offsets[oi] = isFinite(deltaAll) ? deltaAll : 0;
        }
      } else {
        for (var oti = 0; oti < touchedCount; oti++) {
          var ov = touchedList[oti] * 3;
          var dxO = (positions[ov] - cache.basePositions[ov]) * invOffsetScale;
          var dyO = (positions[ov + 1] - cache.basePositions[ov + 1]) * invOffsetScale;
          var dzO = (positions[ov + 2] - cache.basePositions[ov + 2]) * invOffsetScale;
          offsets[ov] = isFinite(dxO) ? dxO : 0;
          offsets[ov + 1] = isFinite(dyO) ? dyO : 0;
          offsets[ov + 2] = isFinite(dzO) ? dzO : 0;
        }
      }
      var activeTier = getSubdTier();
      var tiersMap = ensureHeadSculptTiers();
      var tierOffsets = tiersMap[activeTier][sculptKey];
      if (!tierOffsets || tierOffsets === offsets || tierOffsets.length !== positions.length || !(tierOffsets instanceof Float32Array)) {
        tiersMap[activeTier][sculptKey] = new Float32Array(offsets);
      } else if (freshOffsets) {
        tierOffsets.set(offsets);
      } else {
        for (var tti = 0; tti < touchedCount; tti++) {
          var tv = touchedList[tti] * 3;
          tierOffsets[tv] = offsets[tv];
          tierOffsets[tv + 1] = offsets[tv + 1];
          tierOffsets[tv + 2] = offsets[tv + 2];
        }
      }

      mesh.updateVerticesData(BABYLON.VertexBuffer.PositionKind, positions, true);
      invalidateAuthoredCoatWeights(mesh);
      cache.posVersion++;
      if (canPatchPosed) {
        patchPosedPositionsForTouched(mesh, cache, positions, touchedList, touchedCount);
        cache.posedPosVersion = cache.posVersion;
      }
      if (touchedCount > (cache.numVerts >> 1)) {
        computeNormalsInto(positions, cache.indices, cache.workNormals, cache.normalSign);
      } else {
        updateNormalsForTouchedVertices(positions, cache, touchedList, touchedCount, cache.workNormals);
      }
      mesh.updateVerticesData(BABYLON.VertexBuffer.NormalKind, cache.workNormals, false);
      for (var clr = 0; clr < touchedCount; clr++) touched[touchedList[clr]] = 0;
      return true;
    }

    // ------------------------------------------------------------------------
    // Pointer Handlers (Posed Raycast + Grab Camera-Plane Drag)
    // ------------------------------------------------------------------------

    function ensureMeshInStrokeUndo(mesh) {
      if (!strokeState.touchedUndoGroup || !strokeState.touchedNames) return;
      if (strokeState.touchedNames.has(mesh.name)) return;
      strokeState.touchedNames.add(mesh.name);
      strokeState.touchedUndoGroup.snapshots.push(createMeshSnapshot(mesh));
    }

    function intersectRayPlane(rayOrigin, rayDir, planePt, planeNorm) {
      var denom = rayDir.x * planeNorm.x + rayDir.y * planeNorm.y + rayDir.z * planeNorm.z;
      if (Math.abs(denom) < 1e-7) return null;
      var t = ((planePt.x - rayOrigin.x) * planeNorm.x +
               (planePt.y - rayOrigin.y) * planeNorm.y +
               (planePt.z - rayOrigin.z) * planeNorm.z) / denom;
      if (t < 0) return null;
      return {
        x: rayOrigin.x + rayDir.x * t,
        y: rayOrigin.y + rayDir.y * t,
        z: rayOrigin.z + rayDir.z * t
      };
    }

    function bindPointerHandlers() {
      var scene = getScene ? getScene() : null;
      if (!scene) return;
      var initCam = getCamera ? getCamera() : null;
      if (initCam) {
        if (initCam.minZ === undefined || initCam.minZ > 0.05) initCam.minZ = 0.05;
        if (typeof initCam.lowerRadiusLimit === 'number' && initCam.lowerRadiusLimit > 0.45) {
          initCam.lowerRadiusLimit = 0.45;
        }
      }

      function processPointerMove(pointerX, pointerY) {
        if (!strokeState.open) return;
        var tool = resolveTool(state.sculptTool);
        if (tool === 'grab' && strokeState.activeMesh && strokeState.grabPlanePoint && strokeState.grabPlaneNormal) {
          var cam = getCamera ? getCamera() : null;
          if (!cam) return;
          var ray = scene.createPickingRay(pointerX, pointerY, BABYLON.Matrix.Identity(), cam);
          var worldOnPlane = intersectRayPlane(ray.origin, ray.direction, strokeState.grabPlanePoint, strokeState.grabPlaneNormal);
          if (!worldOnPlane) return;

          // Refresh inverse skin matrix at current frame's idle/rig pose so idle motion causes zero drift
          var activeCache = strokeState.activeMesh.metadata && strokeState.activeMesh.metadata.sculptCache;
          var invM = strokeState.grabInvSkinMat;
          if (activeCache) {
            var resolvedNow = resolveWorldToBind(strokeState.activeMesh, worldOnPlane);
            invM = resolvedNow.invSkinMatrix;
          }
          var curBind = transformCoord(worldOnPlane.x, worldOnPlane.y, worldOnPlane.z, invM);
          var prevBind = strokeState.prevBindPoint || curBind;
          var deltaBind = {
            x: curBind.x - prevBind.x,
            y: curBind.y - prevBind.y,
            z: curBind.z - prevBind.z
          };
          strokeState.prevBindPoint = curBind;
          strokeState.prevWorldPoint = worldOnPlane;

          applyBrushTick({
            hit: true,
            pickedMesh: strokeState.activeMesh,
            bindPoint: curBind,
            invSkinMatrix: invM
          }, { bindDelta: deltaBind });
          return;
        }

        var moveHit = pickAtPointer(pointerX, pointerY);
        if (moveHit && moveHit.hit && moveHit.pickedMesh) {
          ensureMeshInStrokeUndo(moveHit.pickedMesh);
          strokeState.activeMesh = moveHit.pickedMesh;
          applyBrushTick(moveHit);
        }
      }

      scene.onPointerObservable.add(function (pointerInfo) {
        var pType = pointerInfo.type;
        if (pType === BABYLON.PointerEventTypes.POINTERDOWN) {
          cancelPendingPointerMove();
          if (state.sculptEnabled) {
            var hit = pickAtPointer(scene.pointerX, scene.pointerY);
            if (hit && hit.hit && hit.pickedMesh) {
              var camera = getCamera ? getCamera() : null;
              if (camera) camera.detachControl();

              strokeState.open = true;
              strokeState.activeMesh = hit.pickedMesh;
              strokeState.touchedNames = new Set();
              strokeState.touchedUndoGroup = { snapshots: [] };
              ensureMeshInStrokeUndo(hit.pickedMesh);
              state.sculptUndo.push(strokeState.touchedUndoGroup);
              if (state.sculptUndo.length > MAX_UNDO_STEPS) state.sculptUndo.shift();

              strokeState.prevBindPoint = { x: hit.bindPoint.x, y: hit.bindPoint.y, z: hit.bindPoint.z };
              strokeState.prevWorldPoint = { x: hit.pickedPoint.x, y: hit.pickedPoint.y, z: hit.pickedPoint.z };
              strokeState.grabInvSkinMat = hit.invSkinMatrix;

              if (camera) {
                var fwd = camera.getForwardRay().direction;
                strokeState.grabPlanePoint = { x: hit.pickedPoint.x, y: hit.pickedPoint.y, z: hit.pickedPoint.z };
                strokeState.grabPlaneNormal = { x: fwd.x, y: fwd.y, z: fwd.z };
              }

              applyBrushTick(hit);
              setStatusText('Sculpting ' + hit.pickedMesh.name + ' [' + resolveTool(state.sculptTool) + ']');
              return;
            }
          }
          // Fallback bone selection when brush disabled or missed sculptable head
          var pick = pointerInfo.pickInfo;
          if (pick && pick.hit && pick.pickedMesh && pick.pickedMesh.metadata && pick.pickedMesh.metadata.boneName) {
            onSelectBone(pick.pickedMesh.metadata.boneName);
          }
        } else if (pType === BABYLON.PointerEventTypes.POINTERMOVE && strokeState.open) {
          strokeState.pendingMoveX = scene.pointerX;
          strokeState.pendingMoveY = scene.pointerY;
          strokeState.hasPendingMove = true;
          var rafFn = (typeof global.requestAnimationFrame === 'function')
            ? global.requestAnimationFrame
            : (typeof requestAnimationFrame === 'function' ? requestAnimationFrame : null);
          if (rafFn) {
            if (strokeState.pendingMoveRafId === null) {
              strokeState.pendingMoveRafId = rafFn(function () {
                strokeState.pendingMoveRafId = null;
                if (!strokeState.hasPendingMove || !strokeState.open) {
                  strokeState.hasPendingMove = false;
                  return;
                }
                strokeState.hasPendingMove = false;
                processPointerMove(strokeState.pendingMoveX, strokeState.pendingMoveY);
              });
            }
          } else {
            strokeState.hasPendingMove = false;
            processPointerMove(strokeState.pendingMoveX, strokeState.pendingMoveY);
          }
        } else if (pType === BABYLON.PointerEventTypes.POINTERUP || pType === BABYLON.PointerEventTypes.POINTERDOUBLETAP) {
          cancelPendingPointerMove();
          var wasOpen = strokeState.open;
          if (wasOpen) {
            var camUp = getCamera ? getCamera() : null;
            var canvas = getCanvas ? getCanvas() : null;
            if (camUp && canvas) camUp.attachControl(canvas, true);
          }
          strokeState.open = false;
          strokeState.activeMesh = null;
          strokeState.prevBindPoint = null;
          strokeState.prevWorldPoint = null;
          if (wasOpen) {
            onStrokeCommit('sculpt_stroke');
          }
        }
      });
    }

    // ------------------------------------------------------------------------
    // Shared Toolbar UI Mounting & Synchronization
    // ------------------------------------------------------------------------

    function injectStylesOnce() {
      if (typeof document === 'undefined') return;
      if (document.getElementById('af-sculpt-shared-styles')) return;
      var style = document.createElement('style');
      style.id = 'af-sculpt-shared-styles';
      style.textContent = [
        '.af-tool-chip {',
        '  font-size: 10px; line-height: 1.2; padding: 5px 6px; border-radius: 5px;',
        '  border: 1px solid rgba(51, 65, 85, 0.9); background: rgba(15, 23, 42, 0.9);',
        '  color: #cbd5e1; cursor: pointer; text-align: center; font-weight: 500;',
        '  transition: all 0.14s ease;',
        '}',
        '.af-tool-chip:hover { border-color: rgba(34, 211, 238, 0.55); color: #f8fafc; }',
        '.af-tool-chip.active {',
        '  background: rgba(6, 182, 212, 0.22); border-color: #22d3ee; color: #a5f3fc; font-weight: 700;',
        '}',
        '.af-sculpt-active-btn {',
        '  background: rgba(6, 182, 212, 0.24) !important; border-color: #22d3ee !important; color: #ecfeff !important;',
        '}'
      ].join('\n');
      document.head.appendChild(style);
    }

    function setStatusText(msg) {
      if (typeof document === 'undefined') return;
      var el = document.getElementById('lbl-sculpt-status');
      if (el) el.textContent = msg;
    }

    function syncToolbarUI() {
      if (typeof document === 'undefined') return;
      var tool = resolveTool(state.sculptTool);
      var toggleBtn = document.getElementById('btn-sculpt-toggle');
      if (toggleBtn) {
        toggleBtn.textContent = state.sculptEnabled ? 'Disable brush' : 'Enable brush';
        toggleBtn.classList.toggle('bg-cyan-500/20', !!state.sculptEnabled);
        toggleBtn.classList.toggle('af-sculpt-active-btn', !!state.sculptEnabled);
      }
      var sel = document.getElementById('sel-sculpt-tool');
      if (sel && sel.value !== tool) sel.value = tool;

      document.querySelectorAll('.af-tool-chip[data-sculpt-tool]').forEach(function (chip) {
        chip.classList.toggle('active', chip.getAttribute('data-sculpt-tool') === tool);
      });

      var rngRad = document.getElementById('rng-sculpt-radius');
      var valRad = document.getElementById('val-sculpt-radius');
      var radText = Number(state.sculptRadius).toFixed(3);
      if (rngRad) {
        rngRad.value = String(state.sculptRadius);
        rngRad.setAttribute('aria-valuetext', radText);
      }
      if (valRad) valRad.textContent = radText;

      var rngStr = document.getElementById('rng-sculpt-strength');
      var valStr = document.getElementById('val-sculpt-strength');
      var strText = Number(state.sculptStrength).toFixed(2);
      if (rngStr) {
        rngStr.value = String(state.sculptStrength);
        rngStr.setAttribute('aria-valuetext', strText);
      }
      if (valStr) valStr.textContent = strText;

      var eraseBtn = document.getElementById('btn-sculpt-mask-mode');
      if (eraseBtn) {
        eraseBtn.textContent = state.sculptMaskErase ? 'Mask: Erase' : 'Mask: Paint';
        eraseBtn.classList.toggle('af-sculpt-active-btn', !!state.sculptMaskErase);
      }
    }

    function mountToolbar(container) {
      if (typeof document === 'undefined' || !container) return;
      injectStylesOnce();

      var optionsHtml = TOOLS.map(function (t) {
        return '<option value="' + t.id + '">' + t.label + '</option>';
      }).join('');

      var chipsHtml = TOOLS.map(function (t) {
        return '<button type="button" class="af-tool-chip" data-sculpt-tool="' + t.id + '">' + t.shortLabel + '</button>';
      }).join('');

      container.innerHTML = [
        '<div class="flex items-center justify-between">',
        '  <h3 class="text-xs font-bold uppercase tracking-wider text-cyan-300">Direct Head Sculpt</h3>',
        '  <div class="flex items-center gap-1">',
        '    <button id="btn-sculpt-undo" type="button" class="text-[11px] px-2 py-0.5 rounded bg-slate-800 text-slate-200 border border-slate-700 hover:border-cyan-400/40">Undo stroke</button>',
        '    <button id="btn-sculpt-reset" type="button" class="text-[11px] px-2 py-0.5 rounded bg-slate-800 text-amber-300 border border-amber-500/30 hover:bg-slate-700">Reset</button>',
        '  </div>',
        '</div>',
        '<div class="grid grid-cols-2 gap-1">',
        '  <button id="btn-sculpt-toggle" type="button" class="text-xs rounded px-2 py-1.5 bg-slate-800 border border-cyan-500/50 text-cyan-200 font-semibold">Enable brush</button>',
        '  <select id="sel-sculpt-tool" aria-label="Sculpt brush" class="text-xs rounded bg-slate-800 border border-slate-700 px-2 py-1 text-slate-100 outline-none">' + optionsHtml + '</select>',
        '</div>',
        '<div class="grid grid-cols-5 gap-1">' + chipsHtml + '</div>',
        '<label class="block text-[11px] text-slate-300">Brush radius <span id="val-sculpt-radius" class="font-mono-code text-cyan-300">0.100</span>',
        '  <input id="rng-sculpt-radius" type="range" min="0.025" max="0.28" step="0.005" value="0.10" aria-valuetext="0.100" class="w-full"/>',
        '</label>',
        '<label class="block text-[11px] text-slate-300">Strength <span id="val-sculpt-strength" class="font-mono-code text-cyan-300">0.35</span>',
        '  <input id="rng-sculpt-strength" type="range" min="0.02" max="1.0" step="0.01" value="0.35" aria-valuetext="0.35" class="w-full"/>',
        '</label>',
        '<div class="grid grid-cols-2 gap-1">',
        '  <button id="btn-sculpt-mask-mode" type="button" class="text-[11px] rounded px-2 py-1 bg-slate-800 border border-slate-700 text-slate-300">Mask: Paint</button>',
        '  <button id="btn-sculpt-clear-mask" type="button" class="text-[11px] rounded px-2 py-1 bg-slate-800 border border-slate-700 text-slate-300 hover:text-white">Clear Mask</button>',
        '</div>',
        '<p id="lbl-sculpt-status" class="text-[10px] text-slate-400">Planar, volume &amp; mask brushes with skull + eyeIris floors and bind-pose compensation.</p>'
      ].join('\n');

      document.getElementById('btn-sculpt-toggle').addEventListener('click', function () {
        state.sculptEnabled = !state.sculptEnabled;
        syncToolbarUI();
        setStatusText(state.sculptEnabled
          ? 'Brush active (' + resolveTool(state.sculptTool) + ') — drag on head, snout, jaw, nose, or beak.'
          : 'Brush disabled — normal viewport selection restored.');
      });

      document.getElementById('sel-sculpt-tool').addEventListener('change', function (e) {
        state.sculptTool = resolveTool(e.target.value);
        syncToolbarUI();
        setStatusText('Selected brush: ' + state.sculptTool);
      });

      container.querySelectorAll('.af-tool-chip[data-sculpt-tool]').forEach(function (chip) {
        chip.addEventListener('click', function () {
          state.sculptTool = resolveTool(chip.getAttribute('data-sculpt-tool'));
          if (!state.sculptEnabled) state.sculptEnabled = true;
          syncToolbarUI();
          setStatusText('Brush active: ' + state.sculptTool);
        });
      });

      document.getElementById('rng-sculpt-radius').addEventListener('input', function (e) {
        state.sculptRadius = parseFloat(e.target.value);
        syncToolbarUI();
      });

      document.getElementById('rng-sculpt-strength').addEventListener('input', function (e) {
        state.sculptStrength = parseFloat(e.target.value);
        syncToolbarUI();
      });

      document.getElementById('btn-sculpt-undo').addEventListener('click', function () {
        if (!undoStroke()) onToast('No sculpt stroke to undo');
      });

      document.getElementById('btn-sculpt-reset').addEventListener('click', function () {
        resetAllSculpt();
        onToast('Reset sculpted head offsets');
      });

      document.getElementById('btn-sculpt-mask-mode').addEventListener('click', function () {
        state.sculptMaskErase = !state.sculptMaskErase;
        state.sculptTool = 'mask';
        if (!state.sculptEnabled) state.sculptEnabled = true;
        syncToolbarUI();
        setStatusText(state.sculptMaskErase ? 'Mask Erase active — paint to unmask.' : 'Mask Paint active — paint .sculpt_mask protection.');
      });

      document.getElementById('btn-sculpt-clear-mask').addEventListener('click', function () {
        clearAllMasks();
      });

      syncToolbarUI();
    }

    return {
      state: state,
      getEyeFloors: function () { return eyeFloors; },
      beginHeadRebuild: beginHeadRebuild,
      registerPartOnAttach: registerPartOnAttach,
      finalizeHeadGeometry: finalizeHeadGeometry,
      captureBindPoseMatrices: captureBindPoseMatrices,
      updateBoneSkinMatrices: updateBoneSkinMatrices,
      pickAtPointer: pickAtPointer,
      raycastPosedSculptMeshes: raycastPosedSculptMeshes,
      resolveWorldToBind: resolveWorldToBind,
      applyBrushTick: applyBrushTick,
      sculptAt: applyBrushTick,
      pushUndo: pushUndo,
      undoStroke: undoStroke,
      clearAllMasks: clearAllMasks,
      resetAllSculpt: resetAllSculpt,
      refreshMeshMaskColors: refreshMeshMaskColors,
      bindPointerHandlers: bindPointerHandlers,
      mountToolbar: mountToolbar,
      syncToolbarUI: syncToolbarUI
    };
  }

  var api = {
    TOOLS: TOOLS,
    EYE_FLOOR_MIN_RATIO: EYE_FLOOR_MIN_RATIO,
    resolveTool: resolveTool,
    isEyeFloorMesh: isEyeFloorMesh,
    isProtectedHeadSubmesh: isProtectedHeadSubmesh,
    isSculptableFacialMesh: isSculptableFacialMesh,
    computeNormalsInto: computeNormalsInto,
    buildUniqueNeighborsCSR: buildUniqueNeighborsCSR,
    buildBilateralMirrorMap: buildBilateralMirrorMap,
    createWeldedLoftMesh: createWeldedLoftMesh,
    updateLoftCoatColors: updateLoftCoatColors,
    weldMeshVertices: weldMeshVertices,
    computeEyeEllipsoidRatio: computeEyeEllipsoidRatio,
    computeRegionalSkullThickness: computeRegionalSkullThickness,
    prepareSculptableMesh: prepareSculptableMesh,
    serializeMeshOffsets: serializeMeshOffsets,
    serializeHeadSculpt: serializeHeadSculpt,
    expandSavedOffsets: expandSavedOffsets,
    deserializeHeadSculpt: deserializeHeadSculpt,
    ensureSculptState: ensureSculptState,
    createStudioController: createStudioController
  };

  global.AFSculpt = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
