/* AF1- share-code codec — JS twin of core/sharecode.py.
 * Both decoders enforce matching input and decompressed-size limits.
 */
(function (global) {
  'use strict';
  var CROCKFORD = '0123456789ABCDEFGHJKMNPQRSTVWXYZ';
  var MAX_CODE_CHARS = 1000000;
  var MAX_DECOMPRESSED_BYTES = 4 * 1024 * 1024;

  function canonicalStringify(value) {
    if (value === null) return 'null';
    var t = typeof value;
    if (t === 'number') {
      if (!isFinite(value)) throw new Error('non-finite number in record');
      return String(value).replace(/e([+-])(\d)$/, 'e$10$2');
    }
    if (t === 'boolean') return value ? 'true' : 'false';
    if (t === 'string') return JSON.stringify(value);
    if (Array.isArray(value)) return '[' + value.map(canonicalStringify).join(',') + ']';
    if (t === 'object') {
      var keys = Object.keys(value).sort(), parts = [];
      for (var i = 0; i < keys.length; i++) parts.push(JSON.stringify(keys[i]) + ':' + canonicalStringify(value[keys[i]]));
      return '{' + parts.join(',') + '}';
    }
    throw new Error('unsupported value in record: ' + t);
  }
  var CRC_TABLE = null;
  function crc32(bytes) {
    if (!CRC_TABLE) {
      CRC_TABLE = new Int32Array(256);
      for (var n = 0; n < 256; n++) {
        var c = n;
        for (var k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
        CRC_TABLE[n] = c;
      }
    }
    var crc = -1;
    for (var i = 0; i < bytes.length; i++) crc = (crc >>> 8) ^ CRC_TABLE[(crc ^ bytes[i]) & 0xFF];
    return (crc ^ -1) >>> 0;
  }
  function base64urlEncode(bytes) {
    var bin = '', CHUNK = 0x8000;
    for (var i = 0; i < bytes.length; i += CHUNK) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
    return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }
  function frameFromCompressed(comp) {
    var crc = crc32(comp), frame = new Uint8Array(comp.length + 4);
    frame.set(comp, 0);
    frame[comp.length] = (crc >>> 24) & 255;
    frame[comp.length + 1] = (crc >>> 16) & 255;
    frame[comp.length + 2] = (crc >>> 8) & 255;
    frame[comp.length + 3] = crc & 255;
    var code = 'AF1-' + base64urlEncode(frame);
    if (code.length > MAX_CODE_CHARS) throw new Error('encoded share code exceeds the size limit');
    return code;
  }
  function encodeShareCodeWith(record, compBytes) { return frameFromCompressed(compBytes); }
  function canonicalBytes(record) {
    var bytes = new TextEncoder().encode(canonicalStringify(record));
    if (bytes.length > MAX_DECOMPRESSED_BYTES) throw new Error('character record exceeds the share-code size limit');
    return bytes;
  }
  async function zlibCompress(bytes) {
    if (typeof CompressionStream === 'undefined') throw new Error('CompressionStream unavailable in this WebView');
    var stream = new Blob([bytes]).stream().pipeThrough(new CompressionStream('deflate'));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }
  async function encodeShareCode(record) { return frameFromCompressed(await zlibCompress(canonicalBytes(record))); }
  function base64urlDecode(text) {
    var s = String(text).replace(/-/g, '+').replace(/_/g, '/');
    while (s.length % 4) s += '=';
    var bin = atob(s), bytes = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return bytes;
  }
  async function zlibDecompress(bytes) {
    if (typeof DecompressionStream === 'undefined') throw new Error('DecompressionStream unavailable in this WebView');
    var reader = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate')).getReader();
    var chunks = [], total = 0;
    try {
      while (true) {
        var item = await reader.read();
        if (item.done) break;
        total += item.value.byteLength;
        if (total > MAX_DECOMPRESSED_BYTES) {
          await reader.cancel();
          throw new Error('share code expands beyond the ' + MAX_DECOMPRESSED_BYTES + '-byte limit');
        }
        chunks.push(item.value);
      }
    } finally { reader.releaseLock(); }
    var out = new Uint8Array(total), offset = 0;
    for (var i = 0; i < chunks.length; i++) { out.set(chunks[i], offset); offset += chunks[i].byteLength; }
    return out;
  }
  async function decodeShareCode(code) {
    if (typeof code !== 'string') throw new Error('share code must be a string');
    code = code.trim();
    if (code.length > MAX_CODE_CHARS) throw new Error('share code exceeds the size limit');
    if (code.indexOf('AF1-') !== 0) throw new Error("share code must start with 'AF1-'");
    var body = code.slice(4);
    if (!body) throw new Error('share code has an empty payload');
    var frame;
    try { frame = base64urlDecode(body); }
    catch (e) { throw new Error('share code is not valid base64url: ' + e.message); }
    if (frame.length <= 4) throw new Error('share code payload is too short to contain a checksum');
    var comp = frame.subarray(0, frame.length - 4);
    var expected = ((frame[frame.length - 4] << 24) | (frame[frame.length - 3] << 16) |
      (frame[frame.length - 2] << 8) | frame[frame.length - 1]) >>> 0;
    if (crc32(comp) !== expected) throw new Error('share code checksum mismatch: the code is corrupted');
    var raw;
    try { raw = await zlibDecompress(comp); }
    catch (e) { throw new Error('share code payload does not decompress: ' + e.message); }
    try { return JSON.parse(new TextDecoder().decode(raw)); }
    catch (e) { throw new Error('share code payload is not valid JSON: ' + e.message); }
  }
  function newCharacterId() {
    var rand = new Uint8Array(10);
    (global.crypto || require('crypto').webcrypto).getRandomValues(rand);
    var r = 0n;
    for (var i = 0; i < rand.length; i++) r = (r << 8n) | BigInt(rand[i]);
    var value = (BigInt(Date.now()) << 80n) | r, chars = [];
    for (var j = 0; j < 26; j++) { chars.push(CROCKFORD[Number(value & 31n)]); value >>= 5n; }
    return 'chr_' + chars.reverse().join('');
  }

  var DEFAULT_SCULPT_STEP = 1e-4; // 0.1 mm in metres
  var MIN_SCULPT_OFFSET_M = -3.2768; // -32768 * 0.1 mm (signed Int16 min)
  var MAX_SCULPT_OFFSET_M = 3.2767;  // +32767 * 0.1 mm (signed Int16 max)
  var SCULPT_STEPS = [1e-4, 2e-4, 5e-4, 1e-3, 2e-3, 5e-3, 1e-2, 2e-2, 5e-2, 1e-1];
  var MAX_SCULPT_FLOATS = 65535 * 3;
  var DEFAULT_MAX_SHARE_CHARS = 4096;

  function finiteCoord(v) {
    return (typeof v === 'number' && isFinite(v) && v !== 0) ? v : 0;
  }

  function clampSculptCoord(v) {
    var f = finiteCoord(v);
    if (f < MIN_SCULPT_OFFSET_M) return MIN_SCULPT_OFFSET_M;
    if (f > MAX_SCULPT_OFFSET_M) return MAX_SCULPT_OFFSET_M;
    return f;
  }

  function resampleLoftOffsets(offsets, rings, targetSteps, sidesOrOpts) {
    if (!offsets || typeof offsets.length !== 'number') return null;
    if (typeof rings !== 'number' || !isFinite(rings) || rings < 1 || Math.floor(rings) !== rings) return null;
    if (typeof targetSteps !== 'number' || !isFinite(targetSteps) || targetSteps < 3 || Math.floor(targetSteps) !== targetSteps) return null;
    var opts = (sidesOrOpts && typeof sidesOrOpts === 'object') ? sidesOrOpts : { sides: sidesOrOpts };
    var hasExplicitSides = typeof opts.sides === 'number' && isFinite(opts.sides) && opts.sides >= 1 && Math.floor(opts.sides) === opts.sides;
    var numSides = hasExplicitSides ? opts.sides : 1;
    var welded = !!opts.welded;
    var sideRingFloats = numSides * rings * 3;
    if (offsets.length % sideRingFloats !== 0) return null;
    var srcOffsets = offsets;
    var srcStride = offsets.length / sideRingFloats;
    if (srcStride < 2) return null;
    // Detect legacy 2-sided DOUBLESIDE Ribbon buffers (e.g. 2 * rings * (36+1) * 3 = 2220 floats,
    // where srcStride = 2 * odd >= 10 -> srcStride % 4 === 2) when importing onto a welded single-shell loft.
    if (welded && !hasExplicitSides && targetSteps % 2 === 0 && srcStride % 4 === 2 && srcStride >= 10) {
      var halfLen = offsets.length / 2;
      var frontNonZero = false;
      for (var fi = 0; fi < halfLen; fi++) {
        if (finiteCoord(offsets[fi]) !== 0) { frontNonZero = true; break; }
      }
      srcOffsets = frontNonZero ? offsets.slice(0, halfLen) : offsets.slice(halfLen);
      srcStride = srcStride / 2;
    }
    var srcSteps = welded
      ? ((srcStride % 2 === 1 && targetSteps % 2 === 0 && srcStride >= 4) ? (srcStride - 1) : srcStride)
      : (srcStride - 1);
    if (srcSteps < 2) return null;
    var dstStride = welded ? targetSteps : (targetSteps + 1);
    var out = new Array(numSides * rings * dstStride * 3);
    if (srcStride === dstStride && srcSteps === targetSteps) {
      for (var k = 0; k < out.length; k++) out[k] = finiteCoord(srcOffsets[k]);
      return out;
    }
    var srcSideFloats = rings * srcStride * 3;
    var dstSideFloats = rings * dstStride * 3;
    for (var side = 0; side < numSides; side++) {
      var srcSideBase = side * srcSideFloats;
      var dstSideBase = side * dstSideFloats;
      for (var r = 0; r < rings; r++) {
        var srcRingBase = srcSideBase + r * srcStride * 3;
        var dstRingBase = dstSideBase + r * dstStride * 3;
        for (var j = 0; j < targetSteps; j++) {
          var u = (j * srcSteps) / targetSteps;
          var s0 = Math.floor(u);
          var alpha = u - s0;
          var s1 = (s0 + 1) % srcSteps;
          var p0 = srcRingBase + s0 * 3;
          var p1 = srcRingBase + s1 * 3;
          var dstPos = dstRingBase + j * 3;
          for (var c = 0; c < 3; c++) {
            var v0 = finiteCoord(srcOffsets[p0 + c]);
            var v1 = finiteCoord(srcOffsets[p1 + c]);
            var interp = v0 * (1 - alpha) + v1 * alpha;
            out[dstPos + c] = interp === 0 ? 0 : interp;
          }
        }
        if (!welded) {
          var seamPos = dstRingBase + targetSteps * 3;
          out[seamPos] = out[dstRingBase];
          out[seamPos + 1] = out[dstRingBase + 1];
          out[seamPos + 2] = out[dstRingBase + 2];
        }
      }
    }
    return out;
  }

  function decodePackedSculptEntry(entry) {
    if (!entry || typeof entry !== 'object') return null;
    if (entry.format === 'sparse_v1' && Array.isArray(entry.indices) && Array.isArray(entry.deltas)) {
      var vc = entry.vertexCount;
      var sc = (typeof entry.scale === 'number' && isFinite(entry.scale) && entry.scale > 0) ? entry.scale : 1;
      if (typeof vc !== 'number' || !isFinite(vc) || vc <= 0 || vc * 3 > MAX_SCULPT_FLOATS || Math.floor(vc) !== vc) return null;
      var sparseOut = new Array(vc * 3).fill(0);
      var anySparse = false;
      for (var si = 0; si < entry.indices.length; si++) {
        var vi = entry.indices[si];
        if (typeof vi !== 'number' || !isFinite(vi) || Math.floor(vi) !== vi || vi < 0 || vi >= vc) continue;
        for (var c0 = 0; c0 < 3; c0++) {
          var rawD = entry.deltas[si * 3 + c0];
          if (typeof rawD === 'number' && isFinite(rawD) && rawD !== 0) {
            var val0 = Number((rawD / sc).toPrecision(12));
            if (val0 !== 0 && isFinite(val0)) {
              sparseOut[vi * 3 + c0] = val0;
              anySparse = true;
            }
          }
        }
      }
      return anySparse ? sparseOut : null;
    }
    var n = entry.n;
    var q = entry.q;
    if (typeof n !== 'number' || !isFinite(n) || n <= 0 || n > MAX_SCULPT_FLOATS || n % 3 !== 0) return null;
    if (typeof q !== 'number' || !isFinite(q) || q <= 0) return null;
    if (typeof entry.b !== 'string' || !entry.b) return null;
    var bytes;
    try { bytes = base64urlDecode(entry.b); }
    catch (e) { return null; }
    if (bytes.length < 1) return null;
    var flags = bytes[0];
    if ((flags & ~7) !== 0) return null;
    var dense = (flags & 1) !== 0;
    var idxBytes = (flags & 2) ? 2 : 1;
    var valBytes = (flags & 4) ? 2 : 1;
    var nVerts = n / 3;
    var count = dense ? nVerts : entry.c;
    if (typeof count !== 'number' || !isFinite(count) || count < 0 || count > nVerts || Math.floor(count) !== count) return null;
    var expectedLen = 1 + (dense ? 0 : count * idxBytes) + count * 3 * valBytes;
    if (bytes.length !== expectedLen) return null;
    var out = new Array(n).fill(0);
    var p = 1;
    var indices = null;
    if (!dense) {
      indices = new Array(count);
      var prev = 0;
      if (idxBytes === 1) {
        for (var i = 0; i < count; i++) {
          prev += bytes[p++];
          if (prev >= nVerts) return null;
          indices[i] = prev;
        }
      } else {
        var hiBase = p, loBase = p + count;
        for (var i2 = 0; i2 < count; i2++) {
          prev += (bytes[hiBase + i2] << 8) | bytes[loBase + i2];
          if (prev >= nVerts) return null;
          indices[i2] = prev;
        }
        p += count * 2;
      }
    }
    var totalVals = count * 3;
    var valHi = p, valLo = p + totalVals;
    var hasNonZero = false;
    for (var m = 0; m < count; m++) {
      var vIdx = dense ? m : indices[m];
      var base = vIdx * 3;
      var m3 = m * 3;
      for (var c = 0; c < 3; c++) {
        var z = valBytes === 1 ? bytes[valHi + m3 + c] : ((bytes[valHi + m3 + c] << 8) | bytes[valLo + m3 + c]);
        if (z !== 0) {
          var qi = (z >>> 1) ^ -(z & 1);
          var val = Number((qi * q).toPrecision(12));
          if (val !== 0 && isFinite(val)) {
            out[base + c] = val;
            hasNonZero = true;
          }
        }
      }
    }
    return hasNonZero ? out : null;
  }

  function encodeSculptFloats(arr, stepM) {
    var nFloats = arr.length - (arr.length % 3);
    var nVerts = nFloats / 3;
    if (nVerts <= 0 || nFloats > MAX_SCULPT_FLOATS) return null;
    var anyNonZero = false;
    for (var i = 0; i < nFloats; i++) {
      if (clampSculptCoord(arr[i]) !== 0) { anyNonZero = true; break; }
    }
    if (!anyNonZero) return null;
    var qStep = (typeof stepM === 'number' && isFinite(stepM) && stepM > 0) ? stepM : DEFAULT_SCULPT_STEP;
    var vs = [], zs = [];
    var prev = 0, maxDv = 0, maxZ = 0;
    for (var v = 0; v < nVerts; v++) {
      var x = clampSculptCoord(arr[v * 3]);
      var y = clampSculptCoord(arr[v * 3 + 1]);
      var z = clampSculptCoord(arr[v * 3 + 2]);
      var qx = Math.max(-32768, Math.min(32767, Math.round(x / qStep)));
      var qy = Math.max(-32768, Math.min(32767, Math.round(y / qStep)));
      var qz = Math.max(-32768, Math.min(32767, Math.round(z / qStep)));
      if (qx !== 0 || qy !== 0 || qz !== 0) {
        var dv = v - prev;
        prev = v;
        if (dv > maxDv) maxDv = dv;
        var zx = ((qx << 1) ^ (qx >> 15)) & 0xFFFF;
        var zy = ((qy << 1) ^ (qy >> 15)) & 0xFFFF;
        var zz = ((qz << 1) ^ (qz >> 15)) & 0xFFFF;
        if (zx > maxZ) maxZ = zx;
        if (zy > maxZ) maxZ = zy;
        if (zz > maxZ) maxZ = zz;
        vs.push(dv);
        zs.push(zx, zy, zz);
      }
    }
    var k = vs.length;
    if (!k) return null;
    var idxBytes = maxDv <= 255 ? 1 : 2;
    var valBytes = maxZ <= 255 ? 1 : 2;
    var sparseBytes = k * idxBytes + k * 3 * valBytes;
    var denseBytes = nVerts * 3 * valBytes;
    var dense = sparseBytes >= denseBytes;
    var flags = (dense ? 1 : 0) | (!dense && idxBytes === 2 ? 2 : 0) | (valBytes === 2 ? 4 : 0);
    var outLen = 1 + (dense ? denseBytes : sparseBytes);
    var out = new Uint8Array(outLen);
    var p = 0;
    out[p++] = flags;
    if (dense) {
      var denseZs = new Uint16Array(nVerts * 3);
      var cur = 0;
      for (var m = 0; m < k; m++) {
        cur += vs[m];
        var dBase = cur * 3, sBase = m * 3;
        denseZs[dBase] = zs[sBase];
        denseZs[dBase + 1] = zs[sBase + 1];
        denseZs[dBase + 2] = zs[sBase + 2];
      }
      if (valBytes === 1) {
        for (var di = 0; di < denseZs.length; di++) out[p++] = denseZs[di];
      } else {
        for (var dh = 0; dh < denseZs.length; dh++) out[p++] = (denseZs[dh] >>> 8) & 255;
        for (var dl = 0; dl < denseZs.length; dl++) out[p++] = denseZs[dl] & 255;
      }
    } else {
      if (idxBytes === 1) {
        for (var si = 0; si < k; si++) out[p++] = vs[si];
      } else {
        for (var sh = 0; sh < k; sh++) out[p++] = (vs[sh] >>> 8) & 255;
        for (var sl = 0; sl < k; sl++) out[p++] = vs[sl] & 255;
      }
      if (valBytes === 1) {
        for (var vi = 0; vi < zs.length; vi++) out[p++] = zs[vi];
      } else {
        for (var vh = 0; vh < zs.length; vh++) out[p++] = (zs[vh] >>> 8) & 255;
        for (var vl = 0; vl < zs.length; vl++) out[p++] = zs[vl] & 255;
      }
    }
    // Estimate post-deflate AF1- char cost from non-run bytes.
    var nonRun = 0, runLen = 1;
    for (var bi = 1; bi < out.length; bi++) {
      if (out[bi] === out[bi - 1]) {
        runLen++;
        if (runLen < 4) nonRun++;
      } else {
        runLen = 1;
        nonRun++;
      }
    }
    var record = { v: 1, n: nFloats, q: qStep, b: base64urlEncode(out) };
    if (!dense) record.c = k;
    return { record: record, estChars: Math.ceil(nonRun * 1.40) + 48 };
  }

  function unpackHeadSculpt(rawSculpt, equippedHeadPart) {
    var out = {};
    if (!rawSculpt || typeof rawSculpt !== 'object' || Array.isArray(rawSculpt)) return out;
    var headPrefix = (typeof equippedHeadPart === 'string' && equippedHeadPart) ? equippedHeadPart : '';
    var keys = Object.keys(rawSculpt);
    // Process unscoped legacy keys first so explicit scoped keys win if both exist.
    keys.sort(function (a, b) {
      var aScoped = a.indexOf(':') >= 0 ? 1 : 0;
      var bScoped = b.indexOf(':') >= 0 ? 1 : 0;
      return aScoped - bScoped || (a < b ? -1 : a > b ? 1 : 0);
    });
    for (var i = 0; i < keys.length; i++) {
      var key = keys[i];
      if (!key) continue;
      var targetKey = key.indexOf(':') >= 0 ? key : (headPrefix ? headPrefix + ':' + key : key);
      var entry = rawSculpt[key];
      if (Array.isArray(entry) || ArrayBuffer.isView(entry)) {
        if (entry.length > MAX_SCULPT_FLOATS) continue;
        var clean = new Array(entry.length);
        var anyNonZero = false;
        for (var j = 0; j < entry.length; j++) {
          var v = finiteCoord(entry[j]);
          clean[j] = v;
          if (v !== 0) anyNonZero = true;
        }
        if (anyNonZero) out[targetKey] = clean;
      } else if (entry && typeof entry === 'object') {
        var decoded = decodePackedSculptEntry(entry);
        if (decoded) out[targetKey] = decoded;
      }
    }
    return out;
  }

  function packHeadSculpt(headSculpt, options) {
    if (!headSculpt || typeof headSculpt !== 'object' || Array.isArray(headSculpt)) return {};
    var opts = typeof options === 'string' ? { headPart: options } : (options || {});
    var headPart = (typeof opts.headPart === 'string' && opts.headPart) ? opts.headPart : '';
    var baseStep = (typeof opts.step === 'number' && isFinite(opts.step) && opts.step > 0) ? opts.step : DEFAULT_SCULPT_STEP;
    var maxChars = (typeof opts.maxChars === 'number' && isFinite(opts.maxChars) && opts.maxChars > 0) ? opts.maxChars : DEFAULT_MAX_SHARE_CHARS;
    var sculptBudget = Math.max(256, maxChars - 920);

    var normalized = unpackHeadSculpt(headSculpt, headPart);
    var candidateKeys = Object.keys(normalized).sort().filter(function (k) {
      if (!headPart) return true;
      return k.indexOf(headPart + ':') === 0;
    });
    if (!candidateKeys.length) return {};

    var steps = [baseStep];
    for (var s = 0; s < SCULPT_STEPS.length; s++) {
      if (SCULPT_STEPS[s] > baseStep) steps.push(SCULPT_STEPS[s]);
    }

    var bestPacked = {};
    for (var si = 0; si < steps.length; si++) {
      var stepM = steps[si];
      var packed = {};
      var totalEst = 0;
      for (var ki = 0; ki < candidateKeys.length; ki++) {
        var key = candidateKeys[ki];
        var res = encodeSculptFloats(normalized[key], stepM);
        if (res) {
          packed[key] = res.record;
          totalEst += res.estChars + key.length;
        }
      }
      bestPacked = packed;
      if (totalEst <= sculptBudget) break;
    }
    return bestPacked;
  }

  var api = { canonicalStringify: canonicalStringify, canonicalBytes: canonicalBytes, crc32: crc32,
    base64urlEncode: base64urlEncode, base64urlDecode: base64urlDecode, frameFromCompressed: frameFromCompressed,
    encodeShareCodeWith: encodeShareCodeWith, encodeShareCode: encodeShareCode,
    decodeShareCode: decodeShareCode, newCharacterId: newCharacterId,
    packHeadSculpt: packHeadSculpt, unpackHeadSculpt: unpackHeadSculpt,
    resampleLoftOffsets: resampleLoftOffsets };
  global.AFShareCode = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
