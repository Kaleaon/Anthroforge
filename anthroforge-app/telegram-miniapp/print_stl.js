/* AnthroForge Offline Manifold WASM Print STL Exporter (AFPrintSTL)
 *
 * Shared across Desktop Studio (anthroforge-v2/anthroforge_3d_pro_v2.html)
 * and Telegram Mini App (anthroforge-app/telegram-miniapp/index.html).
 *
 * Capabilities:
 * - Offline Manifold CSG boolean fusion via vendored lib/manifold.js + lib/manifold.wasm
 * - Strips non-printable helper meshes (joints, drop rings, pedestal helpers)
 * - Caps all open boundary loops on all procedural loft/ribbon meshes into watertight volumes
 * - Solidifies flat wing membrane ribbons (patagium) into closed printable slabs
 * - Scales accurately in millimetres (30 mm, 34 mm, or life-size wearable height)
 * - Supports fused 25.4 mm pedestal, separate watertight pedestal .stl, or no base
 * - Explicit, user-toggleable strength pass (never silent per HF7) with region logging
 * - Pre-export print QA (manifold edges, closed boundaries, positive volume, 100k tri cap,
 *   scale accuracy, and thin-wall warnings)
 * - Binary STL serialization via BABYLON.STLExport.CreateSTL
 */
(function (global) {
  'use strict';

  var TRIANGLE_CAP = 100000;
  var SCALE_TOLERANCE_MM = 0.1;
  var DEFAULT_BASE_DIAMETER_MM = 25.4;
  var DEFAULT_BASE_HEIGHT_MM = 3.0;
  var BASE_OVERLAP_MM = 0.5;

  var PROFILES = {
    miniature_30mm: {
      id: 'miniature_30mm',
      label: '30 mm Miniature (Tabletop)',
      targetHeightMm: 30.0,
      minWallMm: 0.8,
      defaultBaseMode: 'fused',
      baseDiameterMm: DEFAULT_BASE_DIAMETER_MM,
      baseHeightMm: DEFAULT_BASE_HEIGHT_MM
    },
    miniature_34mm: {
      id: 'miniature_34mm',
      label: '34 mm Miniature (Heroic)',
      targetHeightMm: 34.0,
      minWallMm: 0.8,
      defaultBaseMode: 'fused',
      baseDiameterMm: DEFAULT_BASE_DIAMETER_MM,
      baseHeightMm: DEFAULT_BASE_HEIGHT_MM
    },
    wearable: {
      id: 'wearable',
      label: 'Life-Size / Wearable (mm)',
      targetHeightMm: null,
      minWallMm: 2.0,
      defaultBaseMode: 'none',
      baseDiameterMm: DEFAULT_BASE_DIAMETER_MM,
      baseHeightMm: DEFAULT_BASE_HEIGHT_MM
    }
  };

  var HELPER_EXACT_NAMES = new Set([
    'pedestal', 'pedestalRing', 'innerRing', 'ground', 'skybox', 'grid'
  ]);

  var _manifoldPromise = null;

  function isHelperMesh(mesh) {
    if (!mesh || !mesh.name) return true;
    var n = mesh.name;
    if (HELPER_EXACT_NAMES.has(n)) return true;
    if (n.indexOf('joint_') === 0 || n.indexOf('dropRing_') === 0 || n.indexOf('boneLine_') === 0 || n.indexOf('__stl_tmp_') === 0) {
      return true;
    }
    if (/_shell\d+$/.test(n) || /_fuzz$/.test(n)) {
      return true;
    }
    if (mesh.isVisible === false) return true;
    if (typeof mesh.isEnabled === 'function' && !mesh.isEnabled()) return true;
    return false;
  }

  async function initManifold(moduleUrl) {
    if (_manifoldPromise) return _manifoldPromise;
    var url = moduleUrl || './lib/manifold.js';
    if (typeof window !== 'undefined' && window.location && window.location.href && typeof URL !== 'undefined') {
      try { url = new URL(url, window.location.href).href; } catch (_) {}
    }
    _manifoldPromise = (async function () {
      var mod = await import(url);
      var factory = mod.default || mod;
      var wasm = await factory();
      if (typeof wasm.setup === 'function') wasm.setup();
      return wasm;
    })().catch(function (err) {
      _manifoldPromise = null;
      throw err;
    });
    return _manifoldPromise;
  }

  // --------------------------------------------------------------------------
  // Posed world-space extraction (with 4-bone LBS skinning)
  // --------------------------------------------------------------------------

  function bakeMeshPosedZUp(BABYLON, mesh) {
    var srcPos = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    var srcIdx = mesh.getIndices();
    if (!srcPos || !srcIdx || srcPos.length < 9 || srcIdx.length < 3) return null;

    var numVerts = (srcPos.length / 3) | 0;
    mesh.computeWorldMatrix(true);
    var worldMat = mesh.getWorldMatrix();

    var skinIndices = mesh.getVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind);
    var skinWeights = mesh.getVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind);
    var skel = mesh.skeleton;
    var boneMats = null;
    if (skel && skinIndices && skinWeights) {
      if (typeof skel.prepare === 'function') skel.prepare();
      boneMats = skel.getTransformMatrices(mesh);
    }

    var outPos = new Float64Array(numVerts * 3);
    var m = worldMat.m;
    var m0 = m[0], m1 = m[1], m2 = m[2],
        m4 = m[4], m5 = m[5], m6 = m[6],
        m8 = m[8], m9 = m[9], m10 = m[10],
        m12 = m[12], m13 = m[13], m14 = m[14];

    for (var v = 0; v < numVerts; v++) {
      var lx = srcPos[v * 3];
      var ly = srcPos[v * 3 + 1];
      var lz = srcPos[v * 3 + 2];

      if (boneMats) {
        var sx = 0, sy = 0, sz = 0, wSum = 0;
        var base4 = v * 4;
        for (var k = 0; k < 4; k++) {
          var w = skinWeights[base4 + k];
          if (w <= 1e-6) continue;
          var bIdx = skinIndices[base4 + k] | 0;
          var off = bIdx * 16;
          if (off + 15 >= boneMats.length) continue;
          sx += w * (lx * boneMats[off] + ly * boneMats[off + 4] + lz * boneMats[off + 8] + boneMats[off + 12]);
          sy += w * (lx * boneMats[off + 1] + ly * boneMats[off + 5] + lz * boneMats[off + 9] + boneMats[off + 13]);
          sz += w * (lx * boneMats[off + 2] + ly * boneMats[off + 6] + lz * boneMats[off + 10] + boneMats[off + 14]);
          wSum += w;
        }
        if (wSum > 1e-6) {
          lx = sx / wSum;
          ly = sy / wSum;
          lz = sz / wSum;
        }
      }

      // World space (Babylon left-handed Y-up)
      var wx = lx * m0 + ly * m4 + lz * m8 + m12;
      var wy = lx * m1 + ly * m5 + lz * m9 + m13;
      var wz = lx * m2 + ly * m6 + lz * m10 + m14;

      // Convert Babylon LH Y-up [wx, wy, wz] -> Right-handed slicer Z-up [wx, wz, wy]
      outPos[v * 3] = wx;
      outPos[v * 3 + 1] = wz;
      outPos[v * 3 + 2] = wy;
    }

    var outIdx = new Uint32Array(srcIdx.length);
    for (var i = 0; i < srcIdx.length; i++) outIdx[i] = srcIdx[i];
    return { positions: outPos, indices: outIdx };
  }

  // --------------------------------------------------------------------------
  // Vertex welding, boundary loop capping, & flat-ribbon solidification
  // --------------------------------------------------------------------------

  function weldMeshVertices(positions, indices, quant) {
    var q = quant || 1e-5;
    var invQ = 1.0 / q;
    var numVerts = (positions.length / 3) | 0;
    var map = new Map();
    var remap = new Int32Array(numVerts);
    var uniq = [];

    for (var v = 0; v < numVerts; v++) {
      var x = positions[v * 3];
      var y = positions[v * 3 + 1];
      var z = positions[v * 3 + 2];
      var key = Math.round(x * invQ) + ',' + Math.round(y * invQ) + ',' + Math.round(z * invQ);
      var existing = map.get(key);
      if (existing !== undefined) {
        remap[v] = existing;
      } else {
        var newIdx = uniq.length / 3;
        map.set(key, newIdx);
        remap[v] = newIdx;
        uniq.push(x, y, z);
      }
    }

    var cleanTris = [];
    for (var t = 0; t < indices.length; t += 3) {
      var a = remap[indices[t]];
      var b = remap[indices[t + 1]];
      var c = remap[indices[t + 2]];
      if (a !== b && b !== c && c !== a) {
        cleanTris.push(a, b, c);
      }
    }

    return {
      positions: new Float64Array(uniq),
      indices: new Uint32Array(cleanTris)
    };
  }

  function computeSignedVolume(positions, indices) {
    var numVerts = (positions.length / 3) | 0;
    if (numVerts === 0 || indices.length < 3) return 0;
    var cx = 0, cy = 0, cz = 0;
    for (var v = 0; v < numVerts; v++) {
      cx += positions[v * 3];
      cy += positions[v * 3 + 1];
      cz += positions[v * 3 + 2];
    }
    cx /= numVerts; cy /= numVerts; cz /= numVerts;

    var sum6 = 0;
    for (var t = 0; t < indices.length; t += 3) {
      var i0 = indices[t] * 3, i1 = indices[t + 1] * 3, i2 = indices[t + 2] * 3;
      var ax = positions[i0] - cx, ay = positions[i0 + 1] - cy, az = positions[i0 + 2] - cz;
      var bx = positions[i1] - cx, by = positions[i1 + 1] - cy, bz = positions[i1 + 2] - cz;
      var dx = positions[i2] - cx, dy = positions[i2 + 1] - cy, dz = positions[i2 + 2] - cz;
      sum6 += ax * (by * dz - bz * dy) + ay * (bz * dx - bx * dz) + az * (bx * dy - by * dx);
    }
    return sum6 / 6.0;
  }

  function capOpenBoundaryLoops(positions, indices) {
    var numVerts = (positions.length / 3) | 0;
    var edgeCount = new Map();
    var directed = new Map();

    function addHalfEdge(u, v) {
      var lo = u < v ? u : v;
      var hi = u < v ? v : u;
      var key = lo * 1000003 + hi;
      edgeCount.set(key, (edgeCount.get(key) || 0) + 1);
      directed.set(key, [u, v]);
    }

    for (var t = 0; t < indices.length; t += 3) {
      var a = indices[t], b = indices[t + 1], c = indices[t + 2];
      addHalfEdge(a, b);
      addHalfEdge(b, c);
      addHalfEdge(c, a);
    }

    var nextMap = new Map();
    edgeCount.forEach(function (cnt, key) {
      if (cnt === 1) {
        var pair = directed.get(key);
        var u = pair[0], v = pair[1];
        if (!nextMap.has(v)) nextMap.set(v, []);
        nextMap.get(v).push(u);
      }
    });

    if (nextMap.size === 0) {
      return { positions: positions, indices: indices, loopsCapped: 0 };
    }

    var visited = new Set();
    var extraVerts = [];
    var extraTris = [];
    var loopsCapped = 0;

    nextMap.forEach(function (targets, start) {
      for (var ti = 0; ti < targets.length; ti++) {
        var nxt = targets[ti];
        var eKey = start + ',' + nxt;
        if (visited.has(eKey)) continue;
        var loop = [start];
        var curU = start, curV = nxt;
        var guard = 0;
        while (guard++ < 10000) {
          visited.add(curU + ',' + curV);
          if (curV === start) break;
          loop.push(curV);
          var cands = nextMap.get(curV) || [];
          var found = -1;
          for (var ci = 0; ci < cands.length; ci++) {
            if (!visited.has(curV + ',' + cands[ci])) {
              found = cands[ci];
              break;
            }
          }
          if (found === -1) break;
          curU = curV;
          curV = found;
        }
        if (loop.length >= 3 && curV === start) {
          var cx = 0, cy = 0, cz = 0;
          for (var li = 0; li < loop.length; li++) {
            var vi = loop[li] * 3;
            cx += positions[vi];
            cy += positions[vi + 1];
            cz += positions[vi + 2];
          }
          var cIdx = numVerts + (extraVerts.length / 3);
          extraVerts.push(cx / loop.length, cy / loop.length, cz / loop.length);
          for (var fj = 0; fj < loop.length; fj++) {
            var pa = loop[fj];
            var pb = loop[(fj + 1) % loop.length];
            extraTris.push(pa, pb, cIdx);
          }
          loopsCapped++;
        }
      }
    });

    if (extraTris.length === 0) {
      return { positions: positions, indices: indices, loopsCapped: 0 };
    }

    var newPos = new Float64Array(positions.length + extraVerts.length);
    newPos.set(positions, 0);
    newPos.set(extraVerts, positions.length);

    var newIdx = new Uint32Array(indices.length + extraTris.length);
    newIdx.set(indices, 0);
    newIdx.set(extraTris, indices.length);
    return { positions: newPos, indices: newIdx, loopsCapped: loopsCapped };
  }

  function solidifyOpenSheet(positions, indices, thickness) {
    var numVerts = (positions.length / 3) | 0;
    var halfT = (thickness || 0.008) * 0.5;
    var vn = computeVertexNormals(positions, indices);
    var outPos = new Float64Array(numVerts * 2 * 3);
    for (var v = 0; v < numVerts; v++) {
      var o = v * 3;
      var nx = vn[o], ny = vn[o + 1], nz = vn[o + 2];
      outPos[o] = positions[o] + nx * halfT;
      outPos[o + 1] = positions[o + 1] + ny * halfT;
      outPos[o + 2] = positions[o + 2] + nz * halfT;
      var bo = (numVerts + v) * 3;
      outPos[bo] = positions[o] - nx * halfT;
      outPos[bo + 1] = positions[o + 1] - ny * halfT;
      outPos[bo + 2] = positions[o + 2] - nz * halfT;
    }

    var edgeCount = new Map();
    var directed = new Map();
    var tris = [];
    for (var t = 0; t < indices.length; t += 3) {
      var a = indices[t], b = indices[t + 1], c = indices[t + 2];
      tris.push(a, b, c);
      tris.push(numVerts + a, numVerts + c, numVerts + b);
      var edges = [[a, b], [b, c], [c, a]];
      for (var ei = 0; ei < 3; ei++) {
        var u = edges[ei][0], w = edges[ei][1];
        var lo = u < w ? u : w, hi = u < w ? w : u;
        var key = lo * 1000003 + hi;
        edgeCount.set(key, (edgeCount.get(key) || 0) + 1);
        directed.set(key, [u, w]);
      }
    }
    edgeCount.forEach(function (cnt, key) {
      if (cnt === 1) {
        var pair = directed.get(key);
        var u = pair[0], w = pair[1];
        tris.push(w, u, numVerts + u);
        tris.push(w, numVerts + u, numVerts + w);
      }
    });
    return { positions: outPos, indices: new Uint32Array(tris) };
  }

  function computeVertexNormals(positions, indices) {
    var numVerts = (positions.length / 3) | 0;
    var vn = new Float64Array(numVerts * 3);
    for (var t = 0; t < indices.length; t += 3) {
      var i0 = indices[t] * 3, i1 = indices[t + 1] * 3, i2 = indices[t + 2] * 3;
      var e1x = positions[i1] - positions[i0];
      var e1y = positions[i1 + 1] - positions[i0 + 1];
      var e1z = positions[i1 + 2] - positions[i0 + 2];
      var e2x = positions[i2] - positions[i0];
      var e2y = positions[i2 + 1] - positions[i0 + 1];
      var e2z = positions[i2 + 2] - positions[i0 + 2];
      var nx = e1y * e2z - e1z * e2y;
      var ny = e1z * e2x - e1x * e2z;
      var nz = e1x * e2y - e1y * e2x;
      vn[i0] += nx; vn[i0 + 1] += ny; vn[i0 + 2] += nz;
      vn[i1] += nx; vn[i1 + 1] += ny; vn[i1 + 2] += nz;
      vn[i2] += nx; vn[i2 + 1] += ny; vn[i2 + 2] += nz;
    }
    for (var v = 0; v < numVerts; v++) {
      var o = v * 3;
      var len = Math.sqrt(vn[o] * vn[o] + vn[o + 1] * vn[o + 1] + vn[o + 2] * vn[o + 2]);
      if (len > 1e-12) {
        vn[o] /= len; vn[o + 1] /= len; vn[o + 2] /= len;
      } else {
        vn[o] = 0; vn[o + 1] = 0; vn[o + 2] = 1;
      }
    }
    return vn;
  }

  function buildManifoldFromArrays(wasm, positions, indices, options) {
    var opts = options || {};
    var welded = weldMeshVertices(positions, indices, opts.weldTol || 1e-5);
    var p = welded.positions;
    var idx = welded.indices;
    var loopsCapped = 0;

    if (opts.solidifySheet) {
      var slab = solidifyOpenSheet(p, idx, opts.sheetThickness || 0.008);
      p = slab.positions;
      idx = slab.indices;
    } else if (opts.capBoundaries !== false) {
      var capped = capOpenBoundaryLoops(p, idx);
      p = capped.positions;
      idx = capped.indices;
      loopsCapped = capped.loopsCapped;
    }

    // Ensure positive signed volume (outward winding)
    if (computeSignedVolume(p, idx) < 0) {
      var flipped = new Uint32Array(idx.length);
      for (var t = 0; t < idx.length; t += 3) {
        flipped[t] = idx[t];
        flipped[t + 1] = idx[t + 2];
        flipped[t + 2] = idx[t + 1];
      }
      idx = flipped;
    }

    var meshGL = new wasm.Mesh({
      numProp: 3,
      vertProperties: new Float32Array(p),
      triVerts: new Uint32Array(idx)
    });
    meshGL.merge();
    var mf = new wasm.Manifold(meshGL);
    if (mf.status() !== 'NoError' || mf.isEmpty()) {
      mf.delete();
      return { manifold: null, loopsCapped: loopsCapped };
    }
    return { manifold: mf, loopsCapped: loopsCapped };
  }

  // --------------------------------------------------------------------------
  // Topology audit, wall thickness scan, & explicit strength pass (Rule HF7)
  // --------------------------------------------------------------------------

  function auditTopology(positions, indices) {
    var numVerts = (positions.length / 3) | 0;
    var numTris = (indices.length / 3) | 0;
    if (numVerts === 0 || numTris === 0) {
      return {
        vertexCount: 0,
        triangleCount: 0,
        openBoundaryEdges: 0,
        nonManifoldEdges: 0,
        manifold: false,
        components: 0,
        volumeMm3: 0,
        dimensionsMm: [0, 0, 0]
      };
    }

    var edgeCount = new Map();
    for (var t = 0; t < indices.length; t += 3) {
      var a = indices[t], b = indices[t + 1], c = indices[t + 2];
      var pairs = [[a, b], [b, c], [c, a]];
      for (var ei = 0; ei < 3; ei++) {
        var u = pairs[ei][0], w = pairs[ei][1];
        var lo = u < w ? u : w, hi = u < w ? w : u;
        var key = lo * 1000003 + hi;
        edgeCount.set(key, (edgeCount.get(key) || 0) + 1);
      }
    }
    var openBoundaryEdges = 0;
    var nonManifoldEdges = 0;
    edgeCount.forEach(function (cnt) {
      if (cnt === 1) openBoundaryEdges++;
      else if (cnt > 2) nonManifoldEdges++;
    });

    // Connected components via union-find
    var parent = new Int32Array(numVerts);
    for (var i = 0; i < numVerts; i++) parent[i] = i;
    function find(x) {
      while (parent[x] !== x) {
        parent[x] = parent[parent[x]];
        x = parent[x];
      }
      return x;
    }
    var used = new Uint8Array(numVerts);
    for (var ti = 0; ti < indices.length; ti += 3) {
      var va = indices[ti], vb = indices[ti + 1], vc = indices[ti + 2];
      used[va] = used[vb] = used[vc] = 1;
      var ra = find(va), rb = find(vb), rc = find(vc);
      if (ra !== rb) parent[rb] = ra;
      if (ra !== rc) parent[rc] = ra;
    }
    var roots = new Set();
    for (var v = 0; v < numVerts; v++) {
      if (used[v]) roots.add(find(v));
    }

    var minX = Infinity, minY = Infinity, minZ = Infinity;
    var maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
    for (var bv = 0; bv < numVerts; bv++) {
      var x = positions[bv * 3], y = positions[bv * 3 + 1], z = positions[bv * 3 + 2];
      if (x < minX) minX = x; if (x > maxX) maxX = x;
      if (y < minY) minY = y; if (y > maxY) maxY = y;
      if (z < minZ) minZ = z; if (z > maxZ) maxZ = z;
    }
    var vol = computeSignedVolume(positions, indices);
    return {
      vertexCount: numVerts,
      triangleCount: numTris,
      openBoundaryEdges: openBoundaryEdges,
      nonManifoldEdges: nonManifoldEdges,
      manifold: openBoundaryEdges === 0 && nonManifoldEdges === 0 && vol > 0,
      components: roots.size,
      volumeMm3: Math.round(vol * 1000) / 1000,
      dimensionsMm: [
        Math.round((maxX - minX) * 1000) / 1000,
        Math.round((maxY - minY) * 1000) / 1000,
        Math.round((maxZ - minZ) * 1000) / 1000
      ],
      bboxMinMm: [minX, minY, minZ],
      bboxMaxMm: [maxX, maxY, maxZ]
    };
  }

  function stripInternalVoidsAndPinches(positions, indices, heightMm) {
    var numVerts = (positions.length / 3) | 0;
    if (numVerts === 0 || indices.length === 0) return { positions: positions, indices: indices };

    var parent = new Int32Array(numVerts);
    for (var i = 0; i < numVerts; i++) parent[i] = i;
    function find(x) {
      while (parent[x] !== x) {
        parent[x] = parent[parent[x]];
        x = parent[x];
      }
      return x;
    }
    for (var ti = 0; ti < indices.length; ti += 3) {
      var ra = find(indices[ti]), rb = find(indices[ti + 1]), rc = find(indices[ti + 2]);
      if (ra !== rb) parent[rb] = ra;
      if (ra !== rc) parent[rc] = ra;
    }

    var compTris = new Map();
    for (var t = 0; t < indices.length; t += 3) {
      var r = find(indices[t]);
      if (!compTris.has(r)) compTris.set(r, []);
      compTris.get(r).push(indices[t], indices[t + 1], indices[t + 2]);
    }

    var outPos = positions;
    var outIdx = indices;
    if (compTris.size > 1) {
      var kept = [];
      compTris.forEach(function (triList) {
        var subIdx = new Uint32Array(triList);
        if (computeSignedVolume(positions, subIdx) > 0) {
          for (var k = 0; k < triList.length; k++) kept.push(triList[k]);
        }
      });
      if (kept.length > 0) {
        var remap = new Int32Array(numVerts).fill(-1);
        var compactPos = [];
        var compactIdx = new Uint32Array(kept.length);
        for (var j = 0; j < kept.length; j++) {
          var ov = kept[j];
          if (remap[ov] === -1) {
            remap[ov] = compactPos.length / 3;
            compactPos.push(positions[ov * 3], positions[ov * 3 + 1], positions[ov * 3 + 2]);
          }
          compactIdx[j] = remap[ov];
        }
        outPos = new Float64Array(compactPos);
        outIdx = compactIdx;
      }
    }

    // Quantize to float32 and separate coincident pinch vertices by tiny normal eps
    var f32 = new Float32Array(outPos);
    var nv = (f32.length / 3) | 0;
    var groups = new Map();
    for (var v = 0; v < nv; v++) {
      var key = f32[v * 3] + ',' + f32[v * 3 + 1] + ',' + f32[v * 3 + 2];
      if (!groups.has(key)) groups.set(key, [v]);
      else groups.get(key).push(v);
    }
    var hasDups = false;
    groups.forEach(function (arr) { if (arr.length > 1) hasDups = true; });
    if (hasDups) {
      var vn = computeVertexNormals(outPos, outIdx);
      var eps = Math.max((heightMm || 30) * 1e-5, 5e-4);
      groups.forEach(function (arr) {
        if (arr.length <= 1) return;
        for (var rank = 1; rank < arr.length; rank++) {
          var vi = arr[rank];
          f32[vi * 3] += vn[vi * 3] * eps * rank;
          f32[vi * 3 + 1] += vn[vi * 3 + 1] * eps * rank;
          f32[vi * 3 + 2] += vn[vi * 3 + 2] * eps * rank;
        }
      });
    }
    return { positions: new Float64Array(f32), indices: outIdx };
  }

  function classifyRegion(x, y, z, bmin, dims) {
    var h = Math.max(dims[2], 1e-6);
    var w = Math.max(dims[0], 1e-6);
    var zRel = (z - bmin[2]) / h;
    var xAbs = Math.abs(x - (bmin[0] + w * 0.5)) / (w * 0.5);
    if (zRel >= 0.88) return xAbs > 0.12 ? 'ears_crown' : 'head_crown';
    if (zRel >= 0.78) return 'head_muzzle';
    if (zRel >= 0.45) {
      if (xAbs > 0.48) return 'hands_forearms';
      if (xAbs > 0.28) return 'arms';
      return 'torso';
    }
    if (zRel >= 0.12) return 'legs_tail';
    return 'feet_ankles';
  }

  function rayTriIntersect(ox, oy, oz, dx, dy, dz, ax, ay, az, bx, by, bz, cx, cy, cz) {
    var e1x = bx - ax, e1y = by - ay, e1z = bz - az;
    var e2x = cx - ax, e2y = cy - ay, e2z = cz - az;
    var hx = dy * e2z - dz * e2y;
    var hy = dz * e2x - dx * e2z;
    var hz = dx * e2y - dy * e2x;
    var a = e1x * hx + e1y * hy + e1z * hz;
    if (a > -1e-9 && a < 1e-9) return -1;
    var f = 1.0 / a;
    var sx = ox - ax, sy = oy - ay, sz = oz - az;
    var u = f * (sx * hx + sy * hy + sz * hz);
    if (u < 0.0 || u > 1.0) return -1;
    var qx = sy * e1z - sz * e1y;
    var qy = sz * e1x - sx * e1z;
    var qz = sx * e1y - sy * e1x;
    var v = f * (dx * qx + dy * qy + dz * qz);
    if (v < 0.0 || u + v > 1.0) return -1;
    var t = f * (e2x * qx + e2y * qy + e2z * qz);
    return t > 1e-6 ? t : -1;
  }

  function scanWallThickness(positions, indices, minWallMm, maxSamples) {
    var numVerts = (positions.length / 3) | 0;
    var numTris = (indices.length / 3) | 0;
    if (numVerts === 0 || numTris === 0) {
      return { measuredMinWallMm: 0, thinWallWarnings: [], thinVertexOffsets: null };
    }
    var vn = computeVertexNormals(positions, indices);
    var bmin = [Infinity, Infinity, Infinity];
    var bmax = [-Infinity, -Infinity, -Infinity];
    for (var v = 0; v < numVerts; v++) {
      for (var c = 0; c < 3; c++) {
        var val = positions[v * 3 + c];
        if (val < bmin[c]) bmin[c] = val;
        if (val > bmax[c]) bmax[c] = val;
      }
    }
    var dims = [bmax[0] - bmin[0], bmax[1] - bmin[1], bmax[2] - bmin[2]];

    // Precompute triangle AABBs for fast rejection
    var triMinX = new Float32Array(numTris), triMaxX = new Float32Array(numTris);
    var triMinY = new Float32Array(numTris), triMaxY = new Float32Array(numTris);
    var triMinZ = new Float32Array(numTris), triMaxZ = new Float32Array(numTris);
    for (var t = 0; t < numTris; t++) {
      var i0 = indices[t * 3] * 3, i1 = indices[t * 3 + 1] * 3, i2 = indices[t * 3 + 2] * 3;
      triMinX[t] = Math.min(positions[i0], positions[i1], positions[i2]);
      triMaxX[t] = Math.max(positions[i0], positions[i1], positions[i2]);
      triMinY[t] = Math.min(positions[i0 + 1], positions[i1 + 1], positions[i2 + 1]);
      triMaxY[t] = Math.max(positions[i0 + 1], positions[i1 + 1], positions[i2 + 1]);
      triMinZ[t] = Math.min(positions[i0 + 2], positions[i1 + 2], positions[i2 + 2]);
      triMaxZ[t] = Math.max(positions[i0 + 2], positions[i1 + 2], positions[i2 + 2]);
    }

    var samples = maxSamples || 260;
    var step = Math.max(1, Math.floor(numVerts / samples));
    var eps = Math.max(minWallMm * 0.02, 0.01);
    var searchR = minWallMm * 1.5;
    var measuredMin = Math.min(dims[0], dims[1], dims[2]);
    var regionBins = new Map();
    var offsets = new Float64Array(numVerts);

    for (var vi = 0; vi < numVerts; vi += step) {
      var o = vi * 3;
      var nx = vn[o], ny = vn[o + 1], nz = vn[o + 2];
      var ox = positions[o] - nx * eps;
      var oy = positions[o + 1] - ny * eps;
      var oz = positions[o + 2] - nz * eps;
      var dx = -nx, dy = -ny, dz = -nz;

      var qMinX = Math.min(ox, ox + dx * searchR);
      var qMaxX = Math.max(ox, ox + dx * searchR);
      var qMinY = Math.min(oy, oy + dy * searchR);
      var qMaxY = Math.max(oy, oy + dy * searchR);
      var qMinZ = Math.min(oz, oz + dz * searchR);
      var qMaxZ = Math.max(oz, oz + dz * searchR);

      var bestT = Infinity;
      for (var ti = 0; ti < numTris; ti++) {
        if (triMaxX[ti] < qMinX || triMinX[ti] > qMaxX) continue;
        if (triMaxY[ti] < qMinY || triMinY[ti] > qMaxY) continue;
        if (triMaxZ[ti] < qMinZ || triMinZ[ti] > qMaxZ) continue;
        var a = indices[ti * 3] * 3, b = indices[ti * 3 + 1] * 3, cc = indices[ti * 3 + 2] * 3;
        var hit = rayTriIntersect(
          ox, oy, oz, dx, dy, dz,
          positions[a], positions[a + 1], positions[a + 2],
          positions[b], positions[b + 1], positions[b + 2],
          positions[cc], positions[cc + 1], positions[cc + 2]
        );
        if (hit > 0 && hit < bestT) bestT = hit;
      }

      if (bestT < Infinity) {
        var dist = bestT + eps;
        if (dist < measuredMin) measuredMin = dist;
        if (dist < minWallMm) {
          var reg = classifyRegion(positions[o], positions[o + 1], positions[o + 2], bmin, dims);
          if (!regionBins.has(reg)) regionBins.set(reg, []);
          regionBins.get(reg).push(dist);
          offsets[vi] = Math.min((minWallMm - dist + 0.08) * 0.5, minWallMm * 0.6);
        }
      }
    }

    var thinWallWarnings = [];
    regionBins.forEach(function (vals, reg) {
      var minVal = Math.min.apply(null, vals);
      thinWallWarnings.push({
        region: reg,
        sampledVertices: vals.length,
        minThicknessMm: Math.round(minVal * 1000) / 1000,
        thresholdMm: minWallMm,
        message: 'Thin wall in ' + reg + ': minimum ' + minVal.toFixed(2) + ' mm is below ' + minWallMm.toFixed(2) + ' mm print threshold (' + vals.length + ' sampled verts)'
      });
    });

    return {
      measuredMinWallMm: Math.round(measuredMin * 1000) / 1000,
      thinWallWarnings: thinWallWarnings,
      thinVertexOffsets: offsets,
      vertexNormals: vn,
      bmin: bmin,
      dims: dims
    };
  }

  function applyStrengthPassToManifold(wasm, mf, minWallMm) {
    var meshGL = mf.getMesh();
    var pos = new Float64Array(meshGL.vertProperties);
    var idx = new Uint32Array(meshGL.triVerts);
    var numVerts = (pos.length / 3) | 0;
    var scan = scanWallThickness(pos, idx, minWallMm, 500);
    if (!scan.thinWallWarnings.length) {
      return { manifold: mf, log: [] };
    }

    // Propagate sampled offsets to neighbors via 2 Laplacian passes
    var offsets = new Float64Array(scan.thinVertexOffsets);
    var deg = new Float64Array(numVerts);
    for (var t = 0; t < idx.length; t += 3) {
      deg[idx[t]] += 2; deg[idx[t + 1]] += 2; deg[idx[t + 2]] += 2;
    }
    for (var pass = 0; pass < 3; pass++) {
      var acc = new Float64Array(numVerts);
      for (var ti = 0; ti < idx.length; ti += 3) {
        var a = idx[ti], b = idx[ti + 1], c = idx[ti + 2];
        acc[a] += offsets[b] + offsets[c];
        acc[b] += offsets[a] + offsets[c];
        acc[c] += offsets[a] + offsets[b];
      }
      for (var v = 0; v < numVerts; v++) {
        if (deg[v] > 0) {
          var avg = acc[v] / deg[v];
          offsets[v] = Math.max(scan.thinVertexOffsets[v], 0.5 * offsets[v] + 0.5 * avg);
        }
      }
    }

    var vn = scan.vertexNormals;
    var origVol = mf.volume();
    var scales = [1.0, 0.75, 0.5, 0.25];
    for (var si = 0; si < scales.length; si++) {
      var sc = scales[si];
      var warped = new Float64Array(pos.length);
      for (var wv = 0; wv < numVerts; wv++) {
        var d = offsets[wv] * sc;
        warped[wv * 3] = pos[wv * 3] + vn[wv * 3] * d;
        warped[wv * 3 + 1] = pos[wv * 3 + 1] + vn[wv * 3 + 1] * d;
        warped[wv * 3 + 2] = pos[wv * 3 + 2] + vn[wv * 3 + 2] * d;
      }
      var built = buildManifoldFromArrays(wasm, warped, idx, { capBoundaries: false, weldTol: 1e-6 });
      if (built.manifold && built.manifold.volume() >= origVol * 0.99) {
        var log = scan.thinWallWarnings.map(function (w) {
          return {
            region: w.region,
            verticesModified: w.sampledVertices,
            minThicknessBeforeMm: w.minThicknessMm,
            addedThicknessMm: Math.round(((minWallMm - w.minThicknessMm + 0.08) * sc) * 1000) / 1000
          };
        });
        return { manifold: built.manifold, log: log };
      }
      if (built.manifold) built.manifold.delete();
    }
    return { manifold: mf, log: [] };
  }

  // --------------------------------------------------------------------------
  // Binary STL export via BABYLON.STLExport.CreateSTL
  // --------------------------------------------------------------------------

  function serializeWithBabylonSTL(BABYLON, scene, positionsZUp, indices, fileName) {
    // BABYLON.STLExport.CreateSTL swaps (x, y, z) -> (x, z, y) and preserves
    // triangle vertex order (v0, v1, v2). Swapping (x, z, y) going in cancels
    // STLExport's swap (det = +1) so right-handed outward winding is preserved.
    var numVerts = (positionsZUp.length / 3) | 0;
    var bPos = new Float32Array(numVerts * 3);
    for (var v = 0; v < numVerts; v++) {
      bPos[v * 3] = positionsZUp[v * 3];
      bPos[v * 3 + 1] = positionsZUp[v * 3 + 2];
      bPos[v * 3 + 2] = positionsZUp[v * 3 + 1];
    }
    var bIdx = new Uint32Array(indices);

    var tmpMesh = new BABYLON.Mesh('__stl_tmp_' + fileName, scene);
    var vd = new BABYLON.VertexData();
    vd.positions = bPos;
    vd.indices = bIdx;
    vd.applyToMesh(tmpMesh, false);
    tmpMesh.computeWorldMatrix(true);

    var raw;
    try {
      raw = BABYLON.STLExport.CreateSTL(
        [tmpMesh],
        false,      // download = false (we return bytes/Blob so caller controls download)
        fileName,
        true,       // binary = true
        true,       // isLittleEndian = true
        true        // doNotBakeTransform = true (identity world matrix)
      );
    } finally {
      tmpMesh.dispose();
    }

    var bytes;
    if (raw instanceof Uint8Array) {
      bytes = raw;
    } else if (raw instanceof ArrayBuffer) {
      bytes = new Uint8Array(raw);
    } else if (ArrayBuffer.isView(raw)) {
      bytes = new Uint8Array(raw.buffer, raw.byteOffset, raw.byteLength);
    } else {
      throw new Error('BABYLON.STLExport.CreateSTL did not return binary data');
    }
    var blob = typeof Blob !== 'undefined' ? new Blob([bytes], { type: 'application/octet-stream' }) : null;
    return { bytes: bytes, blob: blob };
  }

  function triggerDownload(blob, filename) {
    if (!blob || typeof document === 'undefined' || typeof URL === 'undefined') return;
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  // --------------------------------------------------------------------------
  // End-to-end Avatar STL Export Pipeline
  // --------------------------------------------------------------------------

  async function buildAvatarSTL(BABYLON, scene, avatarMeshes, options) {
    var opts = options || {};
    var profKey = opts.profile || 'miniature_30mm';
    var profile = PROFILES[profKey];
    if (!profile) {
      throw new Error('Unsupported print profile: ' + profKey + ' (supported: miniature_30mm, miniature_34mm, wearable)');
    }

    var wasm = opts.wasm || await initManifold(opts.manifoldUrl);
    var baseMode = opts.baseMode || profile.defaultBaseMode; // 'fused' | 'separate' | 'none'
    var baseDiameterMm = opts.baseDiameterMm !== undefined ? Number(opts.baseDiameterMm) : profile.baseDiameterMm;
    var baseHeightMm = opts.baseHeightMm !== undefined ? Number(opts.baseHeightMm) : profile.baseHeightMm;
    var minWallMm = opts.minWallMm !== undefined ? Number(opts.minWallMm) : profile.minWallMm;
    var strengthPass = !!opts.strengthPass;
    var strict = !!opts.strict;

    var printableMeshes = (avatarMeshes || []).filter(function (m) { return !isHelperMesh(m); });
    if (printableMeshes.length === 0) {
      throw new Error('No printable avatar meshes found');
    }

    var solids = [];
    var cappedMeshCount = 0;
    var totalLoopsCapped = 0;
    var fusedPartNames = [];
    var warnings = [];
    var errors = [];

    try {
      for (var i = 0; i < printableMeshes.length; i++) {
        var mesh = printableMeshes[i];
        var baked = bakeMeshPosedZUp(BABYLON, mesh);
        if (!baked) continue;
        var isSheet = /^patagium_/i.test(mesh.name);
        var built = buildManifoldFromArrays(wasm, baked.positions, baked.indices, {
          capBoundaries: !isSheet,
          solidifySheet: isSheet,
          sheetThickness: 0.008
        });
        if (built.manifold) {
          solids.push(built.manifold);
          fusedPartNames.push(mesh.name);
          if (built.loopsCapped > 0 || (mesh.metadata && mesh.metadata.weldedLoft)) {
            cappedMeshCount++;
            totalLoopsCapped += built.loopsCapped;
          }
        } else {
          warnings.push('Skipped non-manifold submesh: ' + mesh.name);
        }
      }

      if (solids.length === 0) {
        throw new Error('No valid manifold solids could be constructed from avatar meshes');
      }

      var fused = solids.length === 1 ? solids[0] : wasm.Manifold.union(solids);
      if (solids.length > 1) {
        for (var si = 0; si < solids.length; si++) solids[si].delete();
        solids = [];
      }

      // Scale uniformly to chosen mm height, seated at Z = 0
      var bb = fused.boundingBox();
      var naturalHeightM = bb.max[2] - bb.min[2];
      if (naturalHeightM <= 1e-6) {
        fused.delete();
        throw new Error('Fused avatar has zero height');
      }
      var targetHeightMm = opts.targetHeightMm !== undefined && opts.targetHeightMm !== null
        ? Number(opts.targetHeightMm)
        : (profile.targetHeightMm !== null ? profile.targetHeightMm : naturalHeightM * 1000.0);
      var scaleFactor = targetHeightMm / naturalHeightM;
      var cx = (bb.min[0] + bb.max[0]) * 0.5;
      var cy = (bb.min[1] + bb.max[1]) * 0.5;
      var zMin = bb.min[2];

      var centered = fused.translate(-cx, -cy, -zMin);
      fused.delete();
      fused = centered.scale(scaleFactor);
      centered.delete();

      var charBb = fused.boundingBox();
      var characterHeightMm = charBb.max[2] - charBb.min[2];

      // Optional explicit strength pass (never silent per HF7)
      var strengthPassLog = [];
      if (strengthPass) {
        var sp = applyStrengthPassToManifold(wasm, fused, minWallMm);
        if (sp.manifold !== fused) {
          fused.delete();
          fused = sp.manifold;
        }
        strengthPassLog = sp.log;
      }

      // Optional pedestal base
      var baseStl = null;
      var baseQa = null;
      if (baseMode === 'fused' || baseMode === 'separate') {
        var rad = baseDiameterMm * 0.5;
        var ped = wasm.Manifold.cylinder(baseHeightMm, rad, rad, 64, false);
        if (baseMode === 'separate') {
          var pedMesh = ped.getMesh();
          var pedPos = new Float64Array(pedMesh.vertProperties);
          var pedIdx = new Uint32Array(pedMesh.triVerts);
          baseQa = auditTopology(pedPos, pedIdx);
          baseStl = serializeWithBabylonSTL(BABYLON, scene, pedPos, pedIdx, (opts.fileName || 'anthroforge_avatar') + '_base');
          ped.delete();
        } else {
          var lifted = fused.translate(0, 0, baseHeightMm - BASE_OVERLAP_MM);
          fused.delete();
          fused = wasm.Manifold.union([lifted, ped]);
          lifted.delete();
          ped.delete();
        }
      }

      // Simplify if above 100,000-triangle cap
      if (fused.numTri() > TRIANGLE_CAP && typeof fused.simplify === 'function') {
        var tol = Math.max(targetHeightMm * 0.0005, 0.01);
        for (var simp = 0; simp < 5 && fused.numTri() > TRIANGLE_CAP; simp++) {
          var nextMf = fused.simplify(tol);
          fused.delete();
          fused = nextMf;
          tol *= 2.0;
        }
      }

      var finalMesh = fused.getMesh();
      var rawPos = new Float64Array(finalMesh.vertProperties);
      var rawIdx = new Uint32Array(finalMesh.triVerts);
      fused.delete();

      var cleaned = stripInternalVoidsAndPinches(rawPos, rawIdx, targetHeightMm);
      var topo = auditTopology(cleaned.positions, cleaned.indices);
      var wallScan = scanWallThickness(cleaned.positions, cleaned.indices, minWallMm, 260);

      var scaleErrorMm = Math.abs(characterHeightMm - targetHeightMm);
      var scaleOk = scaleErrorMm <= SCALE_TOLERANCE_MM;
      var triCapOk = topo.triangleCount <= TRIANGLE_CAP;

      if (!topo.manifold) {
        errors.push('Non-manifold STL: ' + topo.openBoundaryEdges + ' open edges, ' + topo.nonManifoldEdges + ' non-manifold edges');
      }
      if (topo.volumeMm3 <= 0) {
        errors.push('Non-positive volume: ' + topo.volumeMm3 + ' mm^3');
      }
      if (!triCapOk) {
        errors.push('Triangle count ' + topo.triangleCount + ' exceeds ' + TRIANGLE_CAP + ' cap');
      }
      if (!scaleOk) {
        errors.push('Height ' + characterHeightMm.toFixed(2) + ' mm differs from target ' + targetHeightMm.toFixed(2) + ' mm');
      }
      if (topo.components !== 1) {
        warnings.push('Mesh contains ' + topo.components + ' shell components (expected 1)');
      }
      wallScan.thinWallWarnings.forEach(function (w) { warnings.push(w.message); });

      var blocked = errors.length > 0;
      if (strict && blocked) {
        throw new Error('Strict print STL QA failed: ' + errors.join('; '));
      }

      var baseName = opts.fileName || 'anthroforge_avatar';
      var stlOut = serializeWithBabylonSTL(BABYLON, scene, cleaned.positions, cleaned.indices, baseName);

      var qa = {
        profile: profile.id,
        manifold: topo.manifold,
        components: topo.components,
        openBoundaryEdges: topo.openBoundaryEdges,
        nonManifoldEdges: topo.nonManifoldEdges,
        triangleCount: topo.triangleCount,
        triangleCap: TRIANGLE_CAP,
        triangleCapOk: triCapOk,
        volumeMm3: topo.volumeMm3,
        dimensionsMm: topo.dimensionsMm,
        characterHeightMm: Math.round(characterHeightMm * 1000) / 1000,
        targetHeightMm: Math.round(targetHeightMm * 1000) / 1000,
        scaleErrorMm: Math.round(scaleErrorMm * 1000) / 1000,
        scaleOk: scaleOk,
        minWallMm: minWallMm,
        measuredMinWallMm: wallScan.measuredMinWallMm,
        thinWallWarnings: wallScan.thinWallWarnings,
        strengthPassApplied: strengthPass,
        strengthPassLog: strengthPassLog,
        baseMode: baseMode,
        baseQa: baseQa,
        cappedMeshCount: cappedMeshCount,
        totalLoopsCapped: totalLoopsCapped,
        fusedPartCount: fusedPartNames.length,
        fusedParts: fusedPartNames,
        warnings: warnings,
        errors: errors,
        blocked: blocked,
        bytes: stlOut.bytes.byteLength
      };

      return {
        fileName: baseName + '.stl',
        baseFileName: baseStl ? (baseName + '_base.stl') : null,
        stlBytes: stlOut.bytes,
        stlBlob: stlOut.blob,
        baseStlBytes: baseStl ? baseStl.bytes : null,
        baseStlBlob: baseStl ? baseStl.blob : null,
        qa: qa,
        download: function () {
          triggerDownload(stlOut.blob, baseName + '.stl');
          if (baseStl && baseStl.blob) {
            setTimeout(function () {
              triggerDownload(baseStl.blob, baseName + '_base.stl');
            }, 150);
          }
        }
      };
    } catch (err) {
      for (var ci = 0; ci < solids.length; ci++) {
        try { solids[ci].delete(); } catch (_) {}
      }
      throw err;
    }
  }

  var api = {
    PROFILES: PROFILES,
    TRIANGLE_CAP: TRIANGLE_CAP,
    initManifold: initManifold,
    isHelperMesh: isHelperMesh,
    capOpenBoundaryLoops: capOpenBoundaryLoops,
    solidifyOpenSheet: solidifyOpenSheet,
    auditTopology: auditTopology,
    buildAvatarSTL: buildAvatarSTL
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
  global.AFPrintSTL = api;
})(typeof window !== 'undefined' ? window : globalThis);
