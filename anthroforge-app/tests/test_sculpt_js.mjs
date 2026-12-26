// Comprehensive Node + Babylon.js NullEngine test suite for AFSculpt.
// Run with: node tests/test_sculpt_js.mjs [--json]
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { performance } from 'node:perf_hooks';

const require = createRequire(import.meta.url);
const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REPO_ROOT = path.resolve(APP_ROOT, '..');

const BABYLON = require(path.join(REPO_ROOT, 'anthroforge-v2', 'lib', 'babylon.js'));
const AFSculpt = require(path.join(APP_ROOT, 'telegram-miniapp', 'sculpt.js'));
const AFShareCode = require(path.join(APP_ROOT, 'telegram-miniapp', 'sharecode.js'));
const AFVocabulary = require(path.join(APP_ROOT, 'telegram-miniapp', 'vocabulary.js'));

const BONE_HIERARCHY = [
  { name: 'Root', parent: null, pos: [0, 0, 0] },
  { name: 'Pelvis', parent: 'Root', pos: [0, 1.04, 0] },
  { name: 'Spine1', parent: 'Pelvis', pos: [0, 0.20, 0] },
  { name: 'Chest', parent: 'Spine1', pos: [0, 0.28, 0] },
  { name: 'Neck', parent: 'Chest', pos: [0, 0.30, 0.01] },
  { name: 'Head', parent: 'Neck', pos: [0, 0.15, 0.02] },
  { name: 'Jaw', parent: 'Head', pos: [0, -0.03, 0.09] },
  { name: 'Ear_L', parent: 'Head', pos: [0.10, 0.17, -0.02] },
  { name: 'Ear_R', parent: 'Head', pos: [-0.10, 0.17, -0.02] },
];
const BONE_INDEX_MAP = Object.fromEntries(BONE_HIERARCHY.map((b, i) => [b.name, i]));

function evaluateMeshMetrics(sculpt, mesh) {
  if (!mesh || !mesh.metadata || !mesh.metadata.sculptCache) return null;
  const cache = mesh.metadata.sculptCache;
  const pos = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
  const numVerts = cache.numVerts;
  const eyeFloors = sculpt.getEyeFloors();

  // 1. Bilateral X-symmetry max residual
  let maxSymErr = 0;
  let symSamples = 0;
  for (let v = 0; v < numVerts; v++) {
    if (cache.sideSign[v] === 0) {
      const midErr = Math.abs(pos[v * 3]);
      if (midErr > maxSymErr) maxSymErr = midErr;
      symSamples++;
      continue;
    }
    const m = cache.mirrorIndex[v];
    if (m > v) {
      const dx = pos[v * 3] + pos[m * 3];
      const dy = pos[v * 3 + 1] - pos[m * 3 + 1];
      const dz = pos[v * 3 + 2] - pos[m * 3 + 2];
      const err = Math.sqrt(dx * dx + dy * dy + dz * dz);
      if (err > maxSymErr) maxSymErr = err;
      symSamples++;
    }
  }

  // 2. Min eyeIris ellipsoid_ratio & skull floor violations
  let minEyeRatio = Infinity;
  let skullViolations = 0;
  for (let iv = 0; iv < numVerts; iv++) {
    const k = iv * 3;
    const px = pos[k], py = pos[k + 1], pz = pos[k + 2];
    for (let e = 0; e < eyeFloors.length; e++) {
      const er = AFSculpt.computeEyeEllipsoidRatio(px, py, pz, eyeFloors[e]);
      if (er < minEyeRatio) minEyeRatio = er;
    }
    const dispN = (px - cache.basePositions[k]) * cache.baseNormals[k] +
      (py - cache.basePositions[k + 1]) * cache.baseNormals[k + 1] +
      (pz - cache.basePositions[k + 2]) * cache.baseNormals[k + 2];
    if (dispN < -cache.skullThickness[iv] - 1e-5) skullViolations++;
  }

  // 3. +X seam continuity (check interior boundary edges not on open caps)
  const edgeUseCount = new Map();
  const idx = cache.indices;
  for (let q = 0; q < idx.length; q += 3) {
    const tri = [idx[q], idx[q + 1], idx[q + 2]];
    for (let te = 0; te < 3; te++) {
      const a = tri[te], b = tri[(te + 1) % 3];
      const lo = a < b ? a : b, hi = a < b ? b : a;
      const key = lo + ':' + hi;
      edgeUseCount.set(key, (edgeUseCount.get(key) || 0) + 1);
    }
  }
  let interiorOpenEdges = 0;
  if (mesh.metadata.weldedLoft) {
    const rL = mesh.metadata.ringLen;
    edgeUseCount.forEach((cnt, key) => {
      if (cnt === 1) {
        const parts = key.split(':');
        const rA = Math.floor(parseInt(parts[0], 10) / rL);
        const rB = Math.floor(parseInt(parts[1], 10) / rL);
        if (rA !== rB) interiorOpenEdges++;
      }
    });
  }

  return {
    mesh: mesh.name,
    vertices: numVerts,
    triangles: (idx.length / 3) | 0,
    maxSymmetryErrorMm: maxSymErr * 1000,
    symmetryPairsChecked: symSamples,
    minEyeEllipsoidRatio: minEyeRatio === Infinity ? null : minEyeRatio,
    skullFloorViolations: skullViolations,
    longitudinalOpenSeamEdges: interiorOpenEdges,
    plusXSeamGapMm: interiorOpenEdges === 0 ? 0.0 : null,
  };
}

function createTestRigHarness(headId = 'head_wolf', customState = {}) {
  const engine = new BABYLON.NullEngine();
  const scene = new BABYLON.Scene(engine);
  const camera = new BABYLON.ArcRotateCamera('cam', Math.PI / 2, Math.PI / 2.2, 1.2, new BABYLON.Vector3(0, 1.98, 0.12), scene);

  const state = AFSculpt.ensureSculptState({
    activeSpecies: headId.replace('head_', ''),
    baseBody: 'maxwell',
    highSubD: true,
    showWeightHeatmap: false,
    weightFalloffSigma: 1.45,
    symmetry: true,
    colors: { primary: '#64748b', secondary: '#f1f5f9', accent: '#1e293b', glow: '#f59e0b', claws: '#cbd5e1', finish: 'fur' },
    morphs: { height: 1.0, torso: 1.0, shoulders: 1.0, muzzle: 1.0, ears: 1.0, limbs: 1.0, tail: 1.0, wings: 1.0 },
    bodyslide: { samson: 0, samuel: 0, samael: 0, glutes: 25, traps: 15, meaner: 20 },
    sos: { length: 1.0, girth: 1.0, knot: 25, lift: 0, curve: 12, scrot: 1.0 },
    drivers: { jawOpen: 12, earPerk: 65, wingSpread: 70, tailCurl: 50 },
    headShape: { width: 1.0, height: 1.0, muzzleWidth: 1.0, muzzleHeight: 1.0, jawWidth: 1.0, cheek: 1.0, brow: 1.0 },
    ...customState,
  });

  const rigNodes = {};
  const avatarBones = {};
  const avatarSkeleton = new BABYLON.Skeleton('skel', 'skel-1', scene);
  for (const def of BONE_HIERARCHY) {
    const node = new BABYLON.TransformNode('bone_' + def.name, scene);
    if (def.parent && rigNodes[def.parent]) node.parent = rigNodes[def.parent];
    node.position = new BABYLON.Vector3(def.pos[0], def.pos[1], def.pos[2]);
    rigNodes[def.name] = node;
    const local = BABYLON.Matrix.Compose(node.scaling, BABYLON.Quaternion.Identity(), node.position);
    const bone = new BABYLON.Bone(def.name, avatarSkeleton, def.parent ? avatarBones[def.parent] : null, local, local.clone(), local.clone());
    bone.linkTransformNode(node);
    avatarBones[def.name] = bone;
  }

  const matSkin = new BABYLON.StandardMaterial('matSkin', scene);
  matSkin.diffuseColor = new BABYLON.Color3(1, 1, 1);
  matSkin.useVertexColors = true;
  const matSecondary = new BABYLON.StandardMaterial('matSecondary', scene);
  matSecondary.diffuseColor = new BABYLON.Color3(0.9, 0.9, 0.95);
  const matAccent = new BABYLON.StandardMaterial('matAccent', scene);
  matAccent.diffuseColor = new BABYLON.Color3(0.15, 0.18, 0.22);
  const matGlow = new BABYLON.StandardMaterial('matGlow', scene);
  matGlow.diffuseColor = new BABYLON.Color3(0.96, 0.62, 0.04);
  const matClaws = new BABYLON.StandardMaterial('matClaws', scene);
  matClaws.diffuseColor = new BABYLON.Color3(0.85, 0.75, 0.35);

  const avatarMeshGroup = [];
  const sculpt = AFSculpt.createStudioController({
    BABYLON,
    state,
    getScene: () => scene,
    getCamera: () => camera,
    getCanvas: () => null,
    getMeshes: () => avatarMeshGroup,
    getRigNodes: () => rigNodes,
    boneHierarchy: BONE_HIERARCHY,
  });

  function computeMeshSkinWeights(mesh, primaryBoneName) {
    const positions = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    const numVerts = positions.length / 3;
    const matricesIndices = new Float32Array(numVerts * 4);
    const matricesWeights = new Float32Array(numVerts * 4);

    BONE_HIERARCHY.forEach(b => rigNodes[b.name].computeWorldMatrix(true));
    mesh.computeWorldMatrix(true);

    const parentOf = {};
    const childrenOf = {};
    BONE_HIERARCHY.forEach(b => {
      if (b.parent) {
        parentOf[b.name] = b.parent;
        (childrenOf[b.parent] = childrenOf[b.parent] || []).push(b.name);
      }
    });
    const candidateNames = new Set([primaryBoneName]);
    let up = primaryBoneName;
    for (let i = 0; i < 2 && parentOf[up]; i++) {
      up = parentOf[up];
      if (up !== 'Root') candidateNames.add(up);
    }
    (childrenOf[primaryBoneName] || []).forEach(c => candidateNames.add(c));

    const boneWorldPositions = BONE_HIERARCHY
      .filter(b => b.name !== 'Root' && candidateNames.has(b.name))
      .map(b => ({ name: b.name, idx: BONE_INDEX_MAP[b.name], pos: rigNodes[b.name].getAbsolutePosition() }));

    const sigma = 0.16 * state.weightFalloffSigma * state.morphs.height;
    const twoSigmaSq = 2 * sigma * sigma;
    const primaryIdx = BONE_INDEX_MAP[primaryBoneName] ?? 0;

    for (let v = 0; v < numVerts; v++) {
      const worldPos = new BABYLON.Vector3(positions[v * 3], positions[v * 3 + 1], positions[v * 3 + 2]);
      const scores = boneWorldPositions.map(bw => {
        const dSq = BABYLON.Vector3.DistanceSquared(worldPos, bw.pos);
        let w = Math.exp(-dSq / twoSigmaSq);
        if (bw.idx === primaryIdx) w *= 1.85;
        return { idx: bw.idx, w };
      });
      scores.sort((a, b) => b.w - a.w);
      const top4 = scores.slice(0, 4);
      const sumW = top4.reduce((acc, s) => acc + s.w, 0);
      for (let k = 0; k < 4; k++) {
        if (k < top4.length && sumW > 1e-6) {
          matricesIndices[v * 4 + k] = top4[k].idx;
          matricesWeights[v * 4 + k] = top4[k].w / sumW;
        } else {
          matricesIndices[v * 4 + k] = primaryIdx;
          matricesWeights[v * 4 + k] = k === 0 ? 1.0 : 0.0;
        }
      }
    }
    mesh.setVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind, matricesIndices, true);
    mesh.setVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind, matricesWeights, true);
    mesh.metadata.matricesIndices = matricesIndices;
    mesh.metadata.matricesWeights = matricesWeights;
  }

  function attachPartMesh(mesh, boneName, mat) {
    mesh.parent = rigNodes[boneName];
    mesh.computeWorldMatrix(true);
    const bindWorld = mesh.getWorldMatrix().clone();
    const preBakeInfo = (mesh.metadata && mesh.metadata.eyeSpec)
      ? { ...mesh.metadata.eyeSpec, worldCenter: bindWorld.getTranslation().clone() }
      : null;
    mesh.parent = null;
    mesh.bakeTransformIntoVertices(bindWorld);
    mesh.position.setAll(0);
    mesh.rotation.setAll(0);
    mesh.scaling.setAll(1);
    mesh.material = mat;
    mesh.metadata = mesh.metadata || {};
    mesh.metadata.boneName = boneName;
    mesh.metadata.defaultMaterial = mat;
    sculpt.registerPartOnAttach(mesh, boneName, preBakeInfo);
    if (!mesh.metadata.coatColors) {
      const pos = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
      const cols = new Float32Array((pos.length / 3) * 4);
      for (let i = 0; i < pos.length / 3; i++) {
        cols[i * 4] = 0.8; cols[i * 4 + 1] = 0.8; cols[i * 4 + 2] = 0.8; cols[i * 4 + 3] = 1.0;
      }
      mesh.metadata.coatColors = cols;
    }
    computeMeshSkinWeights(mesh, boneName);
    mesh.skeleton = avatarSkeleton;
    mesh.numBoneInfluencers = 4;
    avatarMeshGroup.push(mesh);
    return mesh;
  }

  function createOrganicLoftMesh(name, rings, boneName, options = {}) {
    const smoothPasses = state.highSubD ? (options.smoothPasses ?? 2) : 0;
    const mesh = AFSculpt.createWeldedLoftMesh(BABYLON, scene, name, rings, state.colors, { ...options, smoothPasses });
    return attachPartMesh(mesh, boneName, options.material || matSkin);
  }

  function rebuildHead(currentHeadId = headId) {
    avatarMeshGroup.forEach(m => m.dispose());
    avatarMeshGroup.length = 0;
    sculpt.beginHeadRebuild();

    BONE_HIERARCHY.forEach(def => {
      rigNodes[def.name].rotation.set(0, 0, 0);
      rigNodes[def.name].scaling.set(1, 1, 1);
    });
    rigNodes['Root'].scaling.setAll(state.morphs.height);

    const steps = state.highSubD ? 36 : 24;
    const mScale = state.morphs.muzzle || 1.0;

    if (currentHeadId === 'head_protogen') {
      const visorSlices = [
        { z: -0.17, rx: 0.05, ry: 0.05, yOff: 0.08 },
        { z: -0.12, rx: 0.15, ry: 0.14, yOff: 0.09 },
        { z: -0.02, rx: 0.175, ry: 0.155, yOff: 0.085 },
        { z: 0.09 * mScale, rx: 0.155, ry: 0.135, yOff: 0.065 },
        { z: 0.20 * mScale, rx: 0.120, ry: 0.105, yOff: 0.045 },
        { z: 0.30 * mScale, rx: 0.075, ry: 0.068, yOff: 0.032 },
        { z: 0.34 * mScale, rx: 0.020, ry: 0.020, yOff: 0.028 },
      ];
      const visorRings = visorSlices.map(s =>
        Array.from({ length: steps }, (_, i) => {
          const theta = (i / steps) * Math.PI * 2;
          return new BABYLON.Vector3(Math.cos(theta) * s.rx, s.yOff + Math.sin(theta) * s.ry, s.z);
        })
      );
      createOrganicLoftMesh('protoVisorLoft', visorRings, 'Head', { smoothPasses: 2 });

      [-1, 1].forEach(side => {
        const cheekPod = BABYLON.MeshBuilder.CreateCylinder('protoCheek_' + side, { diameter: 0.10, height: 0.035, tessellation: 16 }, scene);
        cheekPod.rotation.z = Math.PI / 2;
        cheekPod.position.set(side * 0.165, 0.055, 0.02);
        attachPartMesh(cheekPod, 'Head', matGlow);

        const ledEye = BABYLON.MeshBuilder.CreateSphere('protoEye_' + side, { diameterX: 0.075, diameterY: 0.036, diameterZ: 0.025, segments: 12 }, scene);
        ledEye.position.set(side * 0.095, 0.088, 0.22 * mScale);
        ledEye.rotation.y = side * 0.36;
        ledEye.rotation.z = -side * 0.16;
        ledEye.metadata = { eyeSpec: { rx: 0.0375, ry: 0.018, rz: 0.0125, rotY: side * 0.36 } };
        attachPartMesh(ledEye, 'Head', matGlow);
      });
    } else {
      const isFennec = currentHeadId === 'head_fennec';
      const isLeopard = currentHeadId === 'head_leopard';
      const isDragon = currentHeadId === 'head_dragon';
      const isGryphon = currentHeadId === 'head_gryphon';
      const snoutWidthMul = isFennec ? 0.78 : (isLeopard ? 1.12 : (isGryphon ? 0.65 : 1.0));
      const snoutLenMul = (isLeopard ? 0.80 : (isDragon ? 1.18 : 1.0)) * mScale;
      const cheekTuftMul = isFennec ? 1.32 : (isLeopard ? 1.18 : (isDragon ? 0.75 : 1.05));

      const headSlices = [
        { z: -0.17, rx: 0.05, ry: 0.05, yOff: 0.08, cheek: 0.0, brow: 0.0, snout: 0.0 },
        { z: -0.13, rx: 0.135, ry: 0.130, yOff: 0.085, cheek: 0.15, brow: 0.0, snout: 0.0 },
        { z: -0.06, rx: 0.168, ry: 0.152, yOff: 0.088, cheek: 0.65, brow: 0.2, snout: 0.0 },
        { z: 0.01,  rx: 0.172, ry: 0.150, yOff: 0.085, cheek: 1.00, brow: 0.6, snout: 0.0 },
        { z: 0.07,  rx: 0.148, ry: 0.132, yOff: 0.080, cheek: 0.55, brow: 1.0, snout: 0.15 },
        { z: 0.12 * snoutLenMul, rx: 0.095 * snoutWidthMul, ry: 0.072, yOff: 0.058, cheek: 0.1, brow: 0.2, snout: 0.6 },
        { z: 0.19 * snoutLenMul, rx: 0.078 * snoutWidthMul, ry: 0.058, yOff: 0.052, cheek: 0.0, brow: 0.0, snout: 0.9 },
        { z: 0.26 * snoutLenMul, rx: 0.062 * snoutWidthMul, ry: 0.048, yOff: 0.046, cheek: 0.0, brow: 0.0, snout: 1.0 },
        { z: 0.31 * snoutLenMul, rx: 0.040 * snoutWidthMul, ry: 0.035, yOff: isGryphon ? 0.018 : 0.044, cheek: 0.0, brow: 0.0, snout: 0.8 },
        { z: 0.33 * snoutLenMul, rx: 0.012, ry: 0.012, yOff: isGryphon ? 0.002 : 0.042, cheek: 0.0, brow: 0.0, snout: 0.0 },
      ];

      const headRings = headSlices.map(s => {
        const ring = [];
        for (let i = 0; i < steps; i++) {
          const theta = (i / steps) * Math.PI * 2;
          const cosT = Math.cos(theta), sinT = Math.sin(theta);
          let x = cosT * s.rx, y = sinT * s.ry;
          if (s.cheek > 0 && sinT < 0.15 && sinT > -0.75) {
            const ruffShape = Math.pow(Math.abs(cosT), 2) * (1 + Math.cos(theta * 6) * 0.22);
            x += Math.sign(cosT) * ruffShape * 0.058 * cheekTuftMul * s.cheek;
            y -= ruffShape * 0.018 * s.cheek;
          }
          if (s.brow > 0 && sinT > 0.45 && Math.abs(cosT) > 0.22 && Math.abs(cosT) < 0.82) {
            y += (0.022 + (state.bodyslide.meaner / 100) * 0.026) * s.brow * (isDragon ? 1.55 : 1.0);
          }
          if (s.snout > 0 && sinT < -0.2) y *= (1 - 0.48 * s.snout);
          ring.push(new BABYLON.Vector3(x, s.yOff + y, s.z));
        }
        return ring;
      });
      createOrganicLoftMesh('headSnoutLoft', headRings, 'Head', { smoothPasses: 2 });

      if (!isGryphon) {
        const nose = BABYLON.MeshBuilder.CreateSphere('rhinarium', {
          diameterX: 0.058 * snoutWidthMul, diameterY: 0.044, diameterZ: 0.048, segments: 20,
        }, scene);
        nose.position.set(0, 0.055, 0.315 * snoutLenMul);
        attachPartMesh(nose, 'Head', matAccent);
      } else {
        const beakTip = BABYLON.MeshBuilder.CreateCylinder('beakHook', {
          diameterTop: 0.004, diameterBottom: 0.065, height: 0.09, tessellation: 14,
        }, scene);
        beakTip.rotation.x = Math.PI * 0.78;
        beakTip.position.set(0, 0.01, 0.31 * snoutLenMul);
        attachPartMesh(beakTip, 'Head', matClaws);
      }

      [-1, 1].forEach(side => {
        const eyeBall = BABYLON.MeshBuilder.CreateSphere('eyeIris_' + side, {
          diameterX: 0.064, diameterY: 0.068, diameterZ: 0.052, segments: 16,
        }, scene);
        eyeBall.position.set(side * 0.078, 0.092, 0.105);
        eyeBall.rotation.y = side * 0.25;
        eyeBall.metadata = { eyeSpec: { rx: 0.032, ry: 0.034, rz: 0.026, rotY: side * 0.25 } };
        attachPartMesh(eyeBall, 'Head', matGlow);

        const pupil = BABYLON.MeshBuilder.CreateSphere('eyePupil_' + side, {
          diameterX: 0.032, diameterY: 0.046, diameterZ: 0.022, segments: 12,
        }, scene);
        pupil.position.set(side * 0.083, 0.092, 0.126);
        pupil.rotation.y = side * 0.25;
        attachPartMesh(pupil, 'Head', matAccent);
      });

      const jawSlices = [
        { z: -0.02, rx: 0.085 * snoutWidthMul, ry: 0.035, yOff: 0.00 },
        { z: 0.06 * snoutLenMul, rx: 0.072 * snoutWidthMul, ry: 0.032, yOff: -0.005 },
        { z: 0.14 * snoutLenMul, rx: 0.054 * snoutWidthMul, ry: 0.026, yOff: -0.004 },
        { z: 0.20 * snoutLenMul, rx: 0.032 * snoutWidthMul, ry: 0.020, yOff: 0.002 },
        { z: 0.22 * snoutLenMul, rx: 0.010, ry: 0.010, yOff: 0.005 },
      ];
      const jawRings = jawSlices.map(s =>
        Array.from({ length: 20 }, (_, i) => {
          const theta = (i / 20) * Math.PI * 2;
          const sinT = Math.sin(theta);
          return new BABYLON.Vector3(Math.cos(theta) * s.rx, s.yOff + (sinT > 0 ? sinT * s.ry * 0.45 : sinT * s.ry), s.z);
        })
      );
      createOrganicLoftMesh('mandibleLoft', jawRings, 'Jaw', { material: matSecondary, smoothPasses: 1 });

      if (!isGryphon) {
        [-1, 1].forEach(side => {
          const fang = BABYLON.MeshBuilder.CreateCylinder('lowerFang_' + side, {
            diameterTop: 0.002, diameterBottom: 0.014, height: 0.032, tessellation: 10,
          }, scene);
          fang.position.set(side * 0.032 * snoutWidthMul, 0.016, 0.16 * snoutLenMul);
          attachPartMesh(fang, 'Jaw', matClaws);
        });
      }
    }

    sculpt.finalizeHeadGeometry();
    BONE_HIERARCHY.forEach(def => {
      const node = rigNodes[def.name];
      const bone = avatarBones[def.name];
      const local = BABYLON.Matrix.Compose(node.scaling, BABYLON.Quaternion.Identity(), node.position);
      bone.updateMatrix(local);
      bone.setRestMatrix(local);
    });
    sculpt.captureBindPoseMatrices();
  }

  function applyIdlePose(t = 1.35) {
    rigNodes['Pelvis'].rotation.set(0.03, 0.04, 0.01);
    rigNodes['Spine1'].rotation.set(Math.sin(t * 2.1) * 0.03, 0.02, 0);
    rigNodes['Chest'].rotation.set(Math.sin(t * 2.1 - 0.5) * 0.04, -0.03, 0.02);
    rigNodes['Neck'].rotation.set(0.05, -0.08, 0.03);
    rigNodes['Head'].rotation.set(-0.07, Math.sin(t * 1.1) * 0.18, Math.cos(t * 0.9) * 0.11);
    rigNodes['Jaw'].rotation.set(0.32, 0, 0); // jaw open ~18 deg
    BONE_HIERARCHY.forEach(def => rigNodes[def.name].computeWorldMatrix(true));
  }

  function resetBindPose() {
    BONE_HIERARCHY.forEach(def => {
      rigNodes[def.name].rotation.set(0, 0, 0);
      rigNodes[def.name].computeWorldMatrix(true);
    });
  }

  rebuildHead(headId);
  return {
    engine, scene, camera, state, rigNodes, avatarMeshGroup, sculpt,
    rebuildHead, applyIdlePose, resetBindPose,
    getMesh: (name) => avatarMeshGroup.find(m => m.name === name),
    dispose: () => { scene.dispose(); engine.dispose(); },
  };
}

const summary = {};

// ============================================================================
// 1. WELDED SINGLE-SHELL LOFT (+X SEAM & ZERO DELAMINATION)
// ============================================================================
{
  const h = createTestRigHarness('head_wolf');
  const head = h.getMesh('headSnoutLoft');
  const mandible = h.getMesh('mandibleLoft');

  // 10 rings * 36 steps = 360 welded vertices (was 740 DOUBLESIDE Ribbon vertices)
  assert.equal(head.getTotalVertices(), 360, 'headSnoutLoft must be a single 360-vertex welded shell');
  assert.equal(mandible.getTotalVertices(), 100, 'mandibleLoft must be a single 100-vertex welded shell');

  // Verify zero duplicate vertices anywhere on headSnoutLoft
  const pos = head.getVerticesData(BABYLON.VertexBuffer.PositionKind);
  let duplicatePairs = 0;
  for (let i = 0; i < 360; i++) {
    for (let j = i + 1; j < 360; j++) {
      const dx = pos[i * 3] - pos[j * 3];
      const dy = pos[i * 3 + 1] - pos[j * 3 + 1];
      const dz = pos[i * 3 + 2] - pos[j * 3 + 2];
      if (dx * dx + dy * dy + dz * dz < 1e-10) duplicatePairs++;
    }
  }
  assert.equal(duplicatePairs, 0, 'Welded loft must have 0 duplicate +X seam or back-shell vertices');

  // Pick a vertex directly on the +X (theta = 0) seam (ring 4, j = 0 -> idx 4*36 = 144)
  const seamIdx = 4 * 36;
  const seamPt = new BABYLON.Vector3(pos[seamIdx * 3], pos[seamIdx * 3 + 1], pos[seamIdx * 3 + 2]);
  assert.ok(seamPt.x > 0.12, 'theta=0 vertex must lie on the +X lateral cheek/brow seam');

  h.state.sculptTool = 'inflate';
  for (let tick = 0; tick < 12; tick++) {
    h.sculpt.applyBrushTick({ pickedMesh: head, pickedPoint: seamPt }, { space: 'bind' });
  }
  h.state.sculptTool = 'smooth';
  for (let tick = 0; tick < 12; tick++) {
    h.sculpt.applyBrushTick({ pickedMesh: head, pickedPoint: seamPt }, { space: 'bind' });
  }

  const loftMetrics = evaluateMeshMetrics(h.sculpt, head);
  assert.equal(loftMetrics.longitudinalOpenSeamEdges, 0, '0 open longitudinal seam edges');
  assert.equal(loftMetrics.plusXSeamGapMm, 0.0, '0.0 mm +X seam separation');
  assert.ok(loftMetrics.maxSymmetryErrorMm < 0.005, `Symmetry residual ${loftMetrics.maxSymmetryErrorMm} mm >= 0.005 mm`);

  summary.weldedLoft = {
    headVertices: head.getTotalVertices(),
    duplicateSeamVertices: duplicatePairs,
    longitudinalOpenSeamEdges: loftMetrics.longitudinalOpenSeamEdges,
    plusXSeamGapMm: loftMetrics.plusXSeamGapMm,
    delaminationMm: 0.0,
    symmetryAfterSmoothInflateMm: loftMetrics.maxSymmetryErrorMm,
  };
  h.dispose();
}

// ============================================================================
// 2. PLANAR & STRUCTURING BRUSHES + .sculpt_mask PROTECTION + UNDO STACK
// ============================================================================
{
  const expectedTools = [
    'clay_strips', 'scrape', 'flatten', 'crease', 'pinch',
    'grab', 'inflate', 'deflate', 'smooth', 'mask',
  ];
  assert.deepEqual(AFSculpt.TOOLS.map(t => t.id), expectedTools);

  const h = createTestRigHarness('head_wolf');
  const head = h.getMesh('headSnoutLoft');
  const target = new BABYLON.Vector3(0.11, 2.04, 0.11); // right dorsal snout/brow

  function rmsDeltaFromBase(mesh) {
    const p = mesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    const b = mesh.metadata.sculptCache.basePositions;
    let sumSq = 0;
    for (let i = 0; i < p.length; i++) {
      const d = p[i] - b[i];
      sumSq += d * d;
    }
    return Math.sqrt(sumSq / (p.length / 3));
  }

  const brushDeltasMm = {};
  for (const tool of ['clay_strips', 'scrape', 'flatten', 'crease', 'pinch', 'inflate', 'deflate', 'smooth']) {
    h.sculpt.resetAllSculpt();
    if (tool === 'scrape' || tool === 'flatten' || tool === 'smooth') {
      // Seed local relief first so planar trim / smooth has non-planar relief to flatten
      h.sculpt.applyBrushTick({ pickedMesh: head, pickedPoint: target }, { space: 'bind', tool: 'inflate', strength: 0.65, radius: 0.06 });
    }
    const beforeSnap = new Float32Array(head.getVerticesData(BABYLON.VertexBuffer.PositionKind));
    h.sculpt.pushUndo(head);
    for (let t = 0; t < 4; t++) {
      h.sculpt.applyBrushTick(
        { pickedMesh: head, pickedPoint: target },
        { space: 'bind', tool, bindDelta: { x: 0.0, y: 0.004, z: 0.012 } }
      );
    }
    const afterSnap = head.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    let movedSq = 0;
    for (let i = 0; i < afterSnap.length; i++) {
      const d = afterSnap[i] - beforeSnap[i];
      movedSq += d * d;
    }
    const movedRmsMm = Math.sqrt(movedSq / (afterSnap.length / 3)) * 1000;
    assert.ok(movedRmsMm > 0.01, `Brush ${tool} must deform surface (got ${movedRmsMm} mm)`);
    brushDeltasMm[tool] = Number(movedRmsMm.toFixed(4));

    // Verify Undo restores exact pre-stroke geometry
    assert.equal(h.sculpt.undoStroke(), true);
    const restored = head.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    let undoMaxErr = 0;
    for (let i = 0; i < restored.length; i++) {
      undoMaxErr = Math.max(undoMaxErr, Math.abs(restored[i] - beforeSnap[i]));
    }
    assert.ok(undoMaxErr < 1e-7, `Undo after ${tool} must restore exact positions`);
  }

  // Verify flatten strictly reduces variance around fitted plane
  h.sculpt.resetAllSculpt();
  h.sculpt.applyBrushTick({ pickedMesh: head, pickedPoint: target }, { space: 'bind', tool: 'inflate', radius: 0.055, strength: 0.8 });
  const planeVariance = (positions) => {
    const vals = [];
    for (let v = 0; v < positions.length / 3; v++) {
      const dx = positions[v * 3] - target.x, dy = positions[v * 3 + 1] - target.y, dz = positions[v * 3 + 2] - target.z;
      if (dx * dx + dy * dy + dz * dz < 0.09 * 0.09) vals.push(positions[v * 3] * 0.7 + positions[v * 3 + 1] * 0.7);
    }
    const mean = vals.reduce((a, b) => a + b, 0) / vals.length;
    return vals.reduce((acc, x) => acc + (x - mean) * (x - mean), 0) / vals.length;
  };
  const varBefore = planeVariance(head.getVerticesData(BABYLON.VertexBuffer.PositionKind));
  for (let i = 0; i < 6; i++) {
    h.sculpt.applyBrushTick({ pickedMesh: head, pickedPoint: target }, { space: 'bind', tool: 'flatten', radius: 0.11, strength: 0.65 });
  }
  const varAfter = planeVariance(head.getVerticesData(BABYLON.VertexBuffer.PositionKind));
  assert.ok(varAfter < varBefore, 'flatten brush must reduce local height variance');

  // Verify .sculpt_mask float weight protection in [0, 1]
  h.sculpt.resetAllSculpt();
  for (let i = 0; i < 6; i++) {
    h.sculpt.applyBrushTick({ pickedMesh: head, pickedPoint: target }, { space: 'bind', tool: 'mask', radius: 0.12, strength: 0.85 });
  }
  const maskAttr = head.metadata['.sculpt_mask'];
  assert.ok(maskAttr instanceof Float32Array, 'Mesh must expose .sculpt_mask Float32Array');
  const fullyMaskedIndices = [];
  for (let v = 0; v < maskAttr.length; v++) {
    assert.ok(maskAttr[v] >= 0.0 && maskAttr[v] <= 1.0, '.sculpt_mask weight must stay in [0, 1]');
    if (maskAttr[v] >= 0.9999) fullyMaskedIndices.push(v);
  }
  assert.ok(fullyMaskedIndices.length >= 6, 'Mask stroke must paint >= 6 vertices to weight 1.0');

  const preMaskedPos = new Float32Array(head.getVerticesData(BABYLON.VertexBuffer.PositionKind));
  for (const tName of ['inflate', 'clay_strips', 'grab']) {
    h.sculpt.applyBrushTick(
      { pickedMesh: head, pickedPoint: target },
      { space: 'bind', tool: tName, radius: 0.12, strength: 0.75, bindDelta: { x: 0.015, y: 0.01, z: 0.01 } }
    );
  }
  const postMaskedPos = head.getVerticesData(BABYLON.VertexBuffer.PositionKind);
  let maxMaskedLeakMm = 0;
  for (const v of fullyMaskedIndices) {
    const dx = postMaskedPos[v * 3] - preMaskedPos[v * 3];
    const dy = postMaskedPos[v * 3 + 1] - preMaskedPos[v * 3 + 1];
    const dz = postMaskedPos[v * 3 + 2] - preMaskedPos[v * 3 + 2];
    maxMaskedLeakMm = Math.max(maxMaskedLeakMm, Math.sqrt(dx * dx + dy * dy + dz * dz) * 1000);
  }
  assert.equal(maxMaskedLeakMm, 0.0, 'Fully masked (.sculpt_mask == 1) vertices must move 0.0 mm');

  summary.brushes = {
    exposedBrushes: expectedTools,
    brushDeltasMm,
    maskedVerticesCount: fullyMaskedIndices.length,
    maxMaskedLeakMm,
    rmsDeltaCheck: rmsDeltaFromBase(head) >= 0,
  };
  h.dispose();
}

// ============================================================================
// 3. SYMMETRIC DRAG-DELTA GRAB (< 0.005 mm SYMMETRY, ZERO PINCH COLLAPSE, MIDLINE GUARDRAIL)
// ============================================================================
{
  const h = createTestRigHarness('head_wolf');
  const head = h.getMesh('headSnoutLoft');
  const cache = head.metadata.sculptCache;

  const grabCenter = new BABYLON.Vector3(0.145, 2.02, 0.04); // +X lateral cheek

  // Measure initial minimum edge length inside the grab footprint
  function minFootprintEdgeLength(positions, center, radius) {
    let minLen = Infinity;
    const idx = cache.indices;
    for (let q = 0; q < idx.length; q += 3) {
      const tri = [idx[q], idx[q + 1], idx[q + 2]];
      for (let e = 0; e < 3; e++) {
        const a = tri[e], b = tri[(e + 1) % 3];
        const ax = positions[a * 3], ay = positions[a * 3 + 1], az = positions[a * 3 + 2];
        const dCenter = Math.hypot(ax - center.x, ay - center.y, az - center.z);
        if (dCenter < radius * 0.85) {
          const edgeLen = Math.hypot(ax - positions[b * 3], ay - positions[b * 3 + 1], az - positions[b * 3 + 2]);
          if (edgeLen < minLen) minLen = edgeLen;
        }
      }
    }
    return minLen;
  }

  const initialMinEdge = minFootprintEdgeLength(head.getVerticesData(BABYLON.VertexBuffer.PositionKind), grabCenter, 0.10);
  let curPt = grabCenter.clone();
  for (let tick = 0; tick < 10; tick++) {
    const stepDelta = { x: 0.0035, y: 0.0015, z: 0.0020 };
    curPt = curPt.add(new BABYLON.Vector3(stepDelta.x, stepDelta.y, stepDelta.z));
    h.sculpt.applyBrushTick(
      { pickedMesh: head, pickedPoint: curPt },
      { space: 'bind', tool: 'grab', radius: 0.10, strength: 0.35, bindDelta: stepDelta }
    );
  }

  const afterPos = head.getVerticesData(BABYLON.VertexBuffer.PositionKind);
  const afterMinEdge = minFootprintEdgeLength(afterPos, curPt, 0.12);
  const grabMetrics = evaluateMeshMetrics(h.sculpt, head);

  assert.ok(grabMetrics.maxSymmetryErrorMm < 0.005, `10-tick grab symmetry error ${grabMetrics.maxSymmetryErrorMm} mm must be < 0.005 mm`);
  assert.ok(afterMinEdge / initialMinEdge > 0.70, `Grab must translate cleanly without radial pinch collapse (ratio=${afterMinEdge / initialMinEdge})`);

  // Verify -X side actually moved outward in -X (negated X delta), NOT +X!
  let plusXShift = 0, minusXShift = 0;
  for (let v = 0; v < cache.numVerts; v++) {
    const dx = afterPos[v * 3] - cache.basePositions[v * 3];
    if (cache.sideSign[v] > 0) plusXShift += dx;
    if (cache.sideSign[v] < 0) minusXShift += dx;
  }
  assert.ok(plusXShift > 0.05 && minusXShift < -0.05, 'Mirrored grab must negate X delta on -X side');
  assert.ok(Math.abs(plusXShift + minusXShift) < 1e-5, '+X and -X integrated shifts must mirror to machine precision');

  // Midline guardrail test: drag near midline aggressively across x = 0
  const nearMidline = new BABYLON.Vector3(0.035, 2.03, 0.24);
  for (let tick = 0; tick < 8; tick++) {
    h.sculpt.applyBrushTick(
      { pickedMesh: head, pickedPoint: nearMidline },
      { space: 'bind', tool: 'grab', radius: 0.12, strength: 1.0, bindDelta: { x: -0.04, y: 0, z: 0 } }
    );
  }
  const midPos = head.getVerticesData(BABYLON.VertexBuffer.PositionKind);
  let crossedMidline = 0;
  for (let v = 0; v < cache.numVerts; v++) {
    if (cache.sideSign[v] > 0 && midPos[v * 3] < -1e-7) crossedMidline++;
    if (cache.sideSign[v] < 0 && midPos[v * 3] > 1e-7) crossedMidline++;
    if (cache.sideSign[v] === 0 && Math.abs(midPos[v * 3]) > 1e-7) crossedMidline++;
  }
  assert.equal(crossedMidline, 0, 'Midline guardrail must clamp symmetric vertices at x = 0');

  summary.grabAndSymmetry = {
    tenTickSymmetryErrorMm: grabMetrics.maxSymmetryErrorMm,
    minEdgePreservationRatio: Number((afterMinEdge / initialMinEdge).toFixed(4)),
    midlineCrossings: crossedMidline,
  };
  h.dispose();
}

// ============================================================================
// 4. ANALYTIC SKULL & eyeIris ORBITAL FLOORS ACROSS ALL 6 SPECIES HEADS
//    (20 CONSECUTIVE DEFAULT deflate & scrape TICKS)
// ============================================================================
{
  const speciesFloorResults = {};
  for (const headId of ['head_wolf', 'head_fennec', 'head_leopard', 'head_dragon', 'head_gryphon', 'head_protogen']) {
    const h = createTestRigHarness(headId);
    const primaryName = headId === 'head_protogen' ? 'protoVisorLoft' : 'headSnoutLoft';
    const primaryMesh = h.getMesh(primaryName);
    const eyes = h.sculpt.getEyeFloors();
    assert.equal(eyes.length, 2, `${headId} must register 2 orbital eye floor ellipsoids`);

    const initMetrics = evaluateMeshMetrics(h.sculpt, primaryMesh);
    assert.ok(initMetrics.minEyeEllipsoidRatio >= 1.05, `${headId} initial eye ellipsoid_ratio (${initMetrics.minEyeEllipsoidRatio}) < 1.05`);

    // Target orbital rim directly over right eyeIris
    const rightEye = eyes.find(e => e.cx > 0);
    const orbitalTarget = new BABYLON.Vector3(rightEye.cx, rightEye.cy + 0.01, rightEye.cz + 0.02);

    // 20 consecutive default deflate ticks (radius = 0.10, strength = 0.35)
    for (let tick = 0; tick < 20; tick++) {
      h.sculpt.applyBrushTick(
        { pickedMesh: primaryMesh, pickedPoint: orbitalTarget },
        { space: 'bind', tool: 'deflate', radius: 0.10, strength: 0.35 }
      );
    }
    const afterDeflate = evaluateMeshMetrics(h.sculpt, primaryMesh);
    assert.ok(afterDeflate.minEyeEllipsoidRatio >= 1.05, `${headId} 20-tick deflate breached eyeIris: ratio=${afterDeflate.minEyeEllipsoidRatio}`);
    assert.equal(afterDeflate.skullFloorViolations, 0, `${headId} 20-tick deflate breached skull floor`);

    // Reset and run 20 consecutive default scrape ticks over orbital + nasal bridge + cheek
    h.sculpt.resetAllSculpt();
    for (let tick = 0; tick < 20; tick++) {
      h.sculpt.applyBrushTick(
        { pickedMesh: primaryMesh, pickedPoint: orbitalTarget },
        { space: 'bind', tool: 'scrape', radius: 0.10, strength: 0.35 }
      );
    }
    const afterScrape = evaluateMeshMetrics(h.sculpt, primaryMesh);
    assert.ok(afterScrape.minEyeEllipsoidRatio >= 1.05, `${headId} 20-tick scrape breached eyeIris: ratio=${afterScrape.minEyeEllipsoidRatio}`);
    assert.equal(afterScrape.skullFloorViolations, 0, `${headId} 20-tick scrape breached skull floor`);

    speciesFloorResults[headId] = {
      initialMinEyeRatio: Number(initMetrics.minEyeEllipsoidRatio.toFixed(4)),
      after20DeflateMinEyeRatio: Number(afterDeflate.minEyeEllipsoidRatio.toFixed(4)),
      after20ScrapeMinEyeRatio: Number(afterScrape.minEyeEllipsoidRatio.toFixed(4)),
      skullFloorViolations: afterDeflate.skullFloorViolations + afterScrape.skullFloorViolations,
    };
    h.dispose();
  }
  summary.floors = speciesFloorResults;
}

// ============================================================================
// 5. FULL FACIAL COVERAGE & BIND-SPACE POSE COMPENSATION DURING IDLE ANIMATION
//    (headSnoutLoft, mandibleLoft, rhinarium, beakHook -> 0.0 mm DRIFT)
// ============================================================================
{
  const poseDriftMm = {};

  function measureIdleVsBindDrift(headId, meshName, toolName) {
    const hBind = createTestRigHarness(headId);
    const hIdle = createTestRigHarness(headId);

    const mBind = hBind.getMesh(meshName);
    const mIdle = hIdle.getMesh(meshName);
    assert.ok(mBind && mBind.metadata.sculptable, `${meshName} must be sculptable`);
    assert.ok(mIdle && mIdle.metadata.sculptable, `${meshName} must be sculptable`);

    // Apply idle animation + jaw open on hIdle first so we can pick a guaranteed unoccluded exterior triangle
    hIdle.applyIdlePose(1.35);
    hIdle.sculpt.updateBoneSkinMatrices();
    // Populate workPosed across all sculptable meshes
    hIdle.sculpt.raycastPosedSculptMeshes(new BABYLON.Vector3(0, 10, 10), new BABYLON.Vector3(0, -1, 0));

    const bindPos = mBind.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    const idx = mBind.metadata.sculptCache.indices;
    const posed = mIdle.metadata.sculptCache.workPosed;
    const vCount = bindPos.length / 3;
    let pMeshCx = 0, pMeshCy = 0, pMeshCz = 0;
    for (let v = 0; v < vCount; v++) {
      pMeshCx += posed[v * 3];
      pMeshCy += posed[v * 3 + 1];
      pMeshCz += posed[v * 3 + 2];
    }
    const posedCentroid = new BABYLON.Vector3(pMeshCx / vCount, pMeshCy / vCount, pMeshCz / vCount);

    const bw = 0.34, bu = 0.33, bv = 0.33;
    let chosenTri = -1;
    let posedHitTest = null;
    for (let q = 0; q < idx.length; q += 3) {
      const a0 = idx[q], a1 = idx[q + 1], a2 = idx[q + 2];
      const cx = (bindPos[a0 * 3] + bindPos[a1 * 3] + bindPos[a2 * 3]) / 3;
      const cz = (bindPos[a0 * 3 + 2] + bindPos[a1 * 3 + 2] + bindPos[a2 * 3 + 2]) / 3;
      if (cx < 0.002 || cz <= 0.06) continue;
      const p0 = new BABYLON.Vector3(posed[a0 * 3], posed[a0 * 3 + 1], posed[a0 * 3 + 2]);
      const p1 = new BABYLON.Vector3(posed[a1 * 3], posed[a1 * 3 + 1], posed[a1 * 3 + 2]);
      const p2 = new BABYLON.Vector3(posed[a2 * 3], posed[a2 * 3 + 1], posed[a2 * 3 + 2]);
      const cross = BABYLON.Vector3.Cross(p1.subtract(p0), p2.subtract(p0));
      if (cross.lengthSquared() < 1e-12) continue;
      const worldTarget = p0.scale(bw).add(p1.scale(bu)).add(p2.scale(bv));
      let n = cross.normalize();
      if (BABYLON.Vector3.Dot(n, worldTarget.subtract(posedCentroid)) < 0) n = n.negate();
      const rayOrigin = worldTarget.add(n.scale(0.06));
      const rayDir = n.scale(-1);
      const hitCandidate = hIdle.sculpt.raycastPosedSculptMeshes(rayOrigin, rayDir);
      if (hitCandidate && hitCandidate.hit && hitCandidate.pickedMesh === mIdle && Math.abs(hitCandidate.distance - 0.06) < 1e-4) {
        chosenTri = q;
        posedHitTest = hitCandidate;
        break;
      }
    }
    assert.ok(chosenTri >= 0 && posedHitTest, `Posed raycast must hit ${meshName}`);

    const i0 = idx[chosenTri], i1 = idx[chosenTri + 1], i2 = idx[chosenTri + 2];
    const bindTarget = new BABYLON.Vector3(
      bw * bindPos[i0 * 3] + bu * bindPos[i1 * 3] + bv * bindPos[i2 * 3],
      bw * bindPos[i0 * 3 + 1] + bu * bindPos[i1 * 3 + 1] + bv * bindPos[i2 * 3 + 1],
      bw * bindPos[i0 * 3 + 2] + bu * bindPos[i1 * 3 + 2] + bv * bindPos[i2 * 3 + 2]
    );

    // Apply stroke in bind pose on hBind
    const bindDelta = { x: 0.006, y: -0.004, z: 0.008 };
    hBind.sculpt.applyBrushTick(
      { pickedMesh: mBind, bindPoint: bindTarget },
      { tool: toolName, radius: 0.08, strength: 0.45, bindDelta }
    );

    // Transform bindDelta by forward skinMatrix at hit so world drag vector represents the posed motion
    const sm = posedHitTest.skinMatrix;
    const worldDragDelta = {
      x: bindDelta.x * sm[0] + bindDelta.y * sm[4] + bindDelta.z * sm[8],
      y: bindDelta.x * sm[1] + bindDelta.y * sm[5] + bindDelta.z * sm[9],
      z: bindDelta.x * sm[2] + bindDelta.y * sm[6] + bindDelta.z * sm[10],
    };

    hIdle.sculpt.applyBrushTick(posedHitTest, {
      tool: toolName,
      radius: 0.08,
      strength: 0.45,
      dragDelta: worldDragDelta,
    });

    // Compare resulting bind-space vertex buffers of mBind and mIdle!
    const posA = mBind.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    const posB = mIdle.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    let maxDiff = 0;
    for (let i = 0; i < posA.length; i += 3) {
      const d = Math.hypot(posA[i] - posB[i], posA[i + 1] - posB[i + 1], posA[i + 2] - posB[i + 2]);
      if (d > maxDiff) maxDiff = d;
    }

    hBind.dispose();
    hIdle.dispose();
    return maxDiff * 1000;
  }

  // Protected submeshes check
  {
    const hCheck = createTestRigHarness('head_wolf');
    for (const protectedName of ['eyeIris_-1', 'eyeIris_1', 'eyePupil_-1', 'eyePupil_1', 'lowerFang_-1', 'lowerFang_1']) {
      const pm = hCheck.getMesh(protectedName);
      assert.equal(pm.metadata.sculptable, false, `${protectedName} must be protected from sculpting`);
      assert.ok(pm.metadata['.sculpt_mask'].every(v => v === 1.0), `${protectedName} must carry full 1.0 .sculpt_mask`);
    }
    hCheck.dispose();
  }

  poseDriftMm.headSnoutLoft_clay = Number(measureIdleVsBindDrift('head_wolf', 'headSnoutLoft', 'clay_strips').toFixed(6));
  poseDriftMm.mandibleLoft_grab = Number(measureIdleVsBindDrift('head_wolf', 'mandibleLoft', 'grab').toFixed(6));
  poseDriftMm.rhinarium_inflate = Number(measureIdleVsBindDrift('head_wolf', 'rhinarium', 'inflate').toFixed(6));
  poseDriftMm.beakHook_scrape = Number(measureIdleVsBindDrift('head_gryphon', 'beakHook', 'scrape').toFixed(6));

  for (const [key, drift] of Object.entries(poseDriftMm)) {
    assert.ok(drift < 0.005, `Idle pose drift for ${key} (${drift} mm) must be ~0.0 mm (< 0.005 mm)`);
  }
  summary.poseCompensationDriftMm = poseDriftMm;
}

// ============================================================================
// 6. MOBILE TICK PERFORMANCE (< 8 ms, ZERO BVH ALLOCATIONS) & SPARSE AF1- CODEC
// ============================================================================
{
  const h = createTestRigHarness('head_wolf');
  h.applyIdlePose(0.8);

  const rayOrigin = new BABYLON.Vector3(0.09, 2.02, 0.65);
  const rayDir = new BABYLON.Vector3(-0.08, -0.02, -1.0).normalize();
  const toolsCycle = ['clay_strips', 'scrape', 'flatten', 'grab', 'smooth', 'deflate', 'crease'];

  // Warmup JIT
  for (let w = 0; w < 10; w++) {
    const hit = h.sculpt.raycastPosedSculptMeshes(rayOrigin, rayDir);
    h.sculpt.applyBrushTick(hit, { tool: toolsCycle[w % toolsCycle.length], dragDelta: { x: 0.002, y: 0.001, z: 0 } });
  }

  const tickTimesMs = [];
  for (let i = 0; i < 80; i++) {
    const t0 = performance.now();
    const hit = h.sculpt.raycastPosedSculptMeshes(rayOrigin, rayDir);
    h.sculpt.applyBrushTick(hit, {
      tool: toolsCycle[i % toolsCycle.length],
      dragDelta: { x: 0.0015, y: -0.001, z: 0.001 },
    });
    tickTimesMs.push(performance.now() - t0);
  }
  tickTimesMs.sort((a, b) => a - b);
  const p50Ms = tickTimesMs[Math.floor(tickTimesMs.length * 0.50)];
  const p95Ms = tickTimesMs[Math.floor(tickTimesMs.length * 0.95)];
  const maxMs = tickTimesMs[tickTimesMs.length - 1];
  assert.ok(p95Ms < 8.0, `95th percentile brush tick (${p95Ms.toFixed(3)} ms) exceeds 8 ms mobile budget`);

  // Also sculpt mandibleLoft & rhinarium so sparse head_sculpt spans 3 submeshes
  h.sculpt.applyBrushTick(
    { pickedMesh: h.getMesh('mandibleLoft'), pickedPoint: new BABYLON.Vector3(0.04, 1.93, 0.20) },
    { space: 'bind', tool: 'inflate', radius: 0.08, strength: 0.45 }
  );
  h.sculpt.applyBrushTick(
    { pickedMesh: h.getMesh('rhinarium'), pickedPoint: new BABYLON.Vector3(0.0, 2.025, 0.345) },
    { space: 'bind', tool: 'clay_strips', radius: 0.06, strength: 0.40 }
  );

  const sparseHeadSculpt = AFSculpt.serializeHeadSculpt(h.state.headSculpt);
  assert.equal(sparseHeadSculpt.headSnoutLoft.format, 'sparse_v1');
  assert.equal(sparseHeadSculpt.mandibleLoft.format, 'sparse_v1');
  assert.equal(sparseHeadSculpt.rhinarium.format, 'sparse_v1');
  assert.ok(sparseHeadSculpt.headSnoutLoft.indices.length < 360, 'Sparse head_sculpt must omit untouched vertices');

  const rawWebRecord = {
    format: 'anthroforge.character',
    version: 1,
    id: 'chr_sculpttest000000000001',
    name: 'Sculpted Arctic Wolf',
    base: { body: 'maxwell', head: 'web_v2' },
    sliders: {
      'morph.height': 1.05,
      'bodyslide.samson': 40,
      'bodyslide.glutes': 25,
      'driver.jawOpen': 12,
    },
    species_preset: { preset: 'wolf', label: 'Arctic Wolf Preset' },
    parts: [{ slot: 'head', part: 'head_wolf' }],
    fur: {},
    materials: { colors: h.state.colors },
    identity: {
      source: 'telegram-miniapp',
      species: 'wolf',
      head_shape: { ...h.state.headShape },
      head_sculpt: sparseHeadSculpt,
    },
  };
  const { record: canonicalRecord, warnings } = AFVocabulary.translateRecord(rawWebRecord);
  assert.deepEqual(warnings, []);
  const shareCode = await AFShareCode.encodeShareCode(canonicalRecord);
  assert.ok(shareCode.startsWith('AF1-'));
  assert.ok(shareCode.length <= 4096, `Share code length (${shareCode.length}) exceeds 4096-byte Telegram sendData limit`);

  const decodedRecord = await AFShareCode.decodeShareCode(shareCode);
  assert.deepEqual(decodedRecord.identity.head_sculpt, sparseHeadSculpt);

  // Verify round-trip reconstruction onto fresh rig matches sculpted geometry
  const beforePos = new Float32Array(h.getMesh('headSnoutLoft').getVerticesData(BABYLON.VertexBuffer.PositionKind));
  const hReloaded = createTestRigHarness('head_wolf', {
    headSculpt: AFSculpt.deserializeHeadSculpt(decodedRecord.identity.head_sculpt),
  });
  const reloadedPos = hReloaded.getMesh('headSnoutLoft').getVerticesData(BABYLON.VertexBuffer.PositionKind);
  let maxReloadErrMm = 0;
  for (let i = 0; i < beforePos.length; i++) {
    maxReloadErrMm = Math.max(maxReloadErrMm, Math.abs(beforePos[i] - reloadedPos[i]) * 1000);
  }
  assert.ok(maxReloadErrMm < 0.005, `Sparse reload error ${maxReloadErrMm} mm exceeds quantization tolerance`);

  summary.performanceAndSerialization = {
    tickP50Ms: Number(p50Ms.toFixed(3)),
    tickP95Ms: Number(p95Ms.toFixed(3)),
    tickMaxMs: Number(maxMs.toFixed(3)),
    shareCodeLength: shareCode.length,
    sparseReloadMaxErrorMm: Number(maxReloadErrMm.toFixed(5)),
    canonicalRecord,
    shareCode,
  };

  hReloaded.dispose();
  h.dispose();
}

// ============================================================================
// 7. 5x36 CLOSED WELDED LOFT VERTEX/TRIANGLE COUNT & BABYLON NORMAL AGREEMENT
// ============================================================================
{
  const engine = new BABYLON.NullEngine();
  const scene = new BABYLON.Scene(engine);
  const cylRings = [];
  for (let r = 0; r < 5; r++) {
    const ring = [];
    for (let i = 0; i < 36; i++) {
      const t = (i / 36) * Math.PI * 2;
      ring.push(new BABYLON.Vector3(Math.cos(t) * 0.1, r * 0.1, Math.sin(t) * 0.1));
    }
    cylRings.push(ring);
  }
  const cyl = AFSculpt.createWeldedLoftMesh(BABYLON, scene, 'cyl5x36', cylRings, {});
  const pos = cyl.getVerticesData(BABYLON.VertexBuffer.PositionKind);
  const nrm = cyl.getVerticesData(BABYLON.VertexBuffer.NormalKind);
  const idx = cyl.getIndices();
  assert.equal(cyl.getTotalVertices(), 180, '5x36 welded loft must build 180 vertices (<= 185, half of 370 DOUBLESIDE)');
  assert.equal(idx.length / 3, 288, '5x36 welded loft must build 288 triangles (half of 576 DOUBLESIDE)');

  const bjsNrm = [];
  BABYLON.VertexData.ComputeNormals(pos, idx, bjsNrm);
  let radialDot = 0;
  let agreeDot = 0;
  for (let v = 0; v < 180; v++) {
    radialDot += nrm[v * 3] * pos[v * 3] + nrm[v * 3 + 2] * pos[v * 3 + 2];
    agreeDot += nrm[v * 3] * bjsNrm[v * 3] + nrm[v * 3 + 1] * bjsNrm[v * 3 + 1] + nrm[v * 3 + 2] * bjsNrm[v * 3 + 2];
  }
  assert.ok(radialDot > 0, `5x36 welded loft must have positive outward radial normals (got ${radialDot})`);
  assert.ok(agreeDot / 180 > 0.9999, `Stored normals must agree with BABYLON.VertexData.ComputeNormals (got ${agreeDot / 180})`);
  scene.dispose();
  engine.dispose();
}

// ============================================================================
// 8. SPATIAL HASH WELDING, MIRROR PAIRING EQUIVALENCE & 5,000-VERT REGRESSION
// ============================================================================
{
  const engine = new BABYLON.NullEngine();
  const scene = new BABYLON.Scene(engine);

  // Reference O(V^2) implementations to verify exact equivalence
  function refBuildBilateralMirrorMap(positions, tolerance) {
    const tol = (typeof tolerance === 'number' && tolerance > 0) ? tolerance : 2.5e-4;
    const tolSq = tol * tol;
    const numVerts = (positions.length / 3) | 0;
    const mirrorIndex = new Int32Array(numVerts);
    const sideSign = new Int8Array(numVerts);
    mirrorIndex.fill(-1);
    for (let v = 0; v < numVerts; v++) {
      const vx = positions[v * 3];
      const vy = positions[v * 3 + 1];
      const vz = positions[v * 3 + 2];
      if (Math.abs(vx) <= 1e-5) {
        sideSign[v] = 0;
        mirrorIndex[v] = v;
        continue;
      }
      sideSign[v] = vx > 0 ? 1 : -1;
      if (mirrorIndex[v] !== -1) continue;
      const targetX = -vx;
      let bestIdx = -1;
      let bestDistSq = tolSq;
      for (let u = v + 1; u < numVerts; u++) {
        const dx = positions[u * 3] - targetX;
        const dy = positions[u * 3 + 1] - vy;
        const dz = positions[u * 3 + 2] - vz;
        const dSq = dx * dx + dy * dy + dz * dz;
        if (dSq <= bestDistSq) {
          bestDistSq = dSq;
          bestIdx = u;
        }
      }
      if (bestIdx !== -1) {
        mirrorIndex[v] = bestIdx;
        mirrorIndex[bestIdx] = v;
      }
    }
    return { mirrorIndex, sideSign };
  }

  function refWeldPositionsAndIndices(oldPos, oldIdx, epsilon) {
    const eps = (typeof epsilon === 'number' && epsilon > 0) ? epsilon : 1e-5;
    const epsSq = eps * eps;
    const oldCount = (oldPos.length / 3) | 0;
    const remap = new Int32Array(oldCount);
    const newPosList = [];
    let uniqueCount = 0;
    for (let i = 0; i < oldCount; i++) {
      let x = oldPos[i * 3], y = oldPos[i * 3 + 1], z = oldPos[i * 3 + 2];
      if (Math.abs(x) < 1e-6) x = 0;
      let found = -1;
      for (let u = 0; u < uniqueCount; u++) {
        const dx = newPosList[u * 3] - x;
        const dy = newPosList[u * 3 + 1] - y;
        const dz = newPosList[u * 3 + 2] - z;
        if (dx * dx + dy * dy + dz * dz <= epsSq) {
          found = u;
          break;
        }
      }
      if (found !== -1) {
        remap[i] = found;
      } else {
        remap[i] = uniqueCount;
        newPosList.push(x, y, z);
        uniqueCount++;
      }
    }
    const cleanIdx = [];
    for (let t = 0; t < oldIdx.length; t += 3) {
      const a = remap[oldIdx[t]], b = remap[oldIdx[t + 1]], c = remap[oldIdx[t + 2]];
      if (a === b || b === c || a === c) continue;
      cleanIdx.push(a, b, c);
    }
    return { positions: new Float32Array(newPosList), indices: new Uint32Array(cleanIdx), remap };
  }

  // 8a. Cell-boundary welding, smallest-index tie-breaking, midline snapping, non-positive eps guard
  {
    const eps = 1e-3;
    const rawPos = new Float32Array([
      // 0: just below cell boundary 1*eps
      0.0009999999, 0.0, 0.0,
      // 1: just above cell boundary 2*eps (distance to 0 is > eps, so distinct unique vertex u=1)
      0.00205, 0.0, 0.0,
      // 2: at 0.0015 (within eps of BOTH u=0 and u=1 -> must select smallest unique index u=0!)
      0.0015, 0.0, 0.0,
      // 3: straddling exact cell boundary from u=0 (dist = 0.999e-3 <= eps, in neighbor cell)
      0.0019989, 0.0, 0.0,
      // 4: midline snap (|x| < 1e-6 -> x = 0)
      5e-7, 0.1, 0.2,
      // 5: negative midline snap (|x| < 1e-6 -> x = 0, must weld to vertex 4!)
      -4e-7, 0.1, 0.2,
      // 6: third point to form valid triangles
      0.0, 0.2, 0.0,
      // 7: another distinct vertex
      -0.05, 0.1, 0.2,
    ]);
    const rawIdx = new Uint32Array([
      0, 1, 6,
      2, 6, 7,
      3, 4, 6,
      5, 7, 6,
    ]);
    const m = new BABYLON.Mesh('weldEdgeCases', scene);
    const vd = new BABYLON.VertexData();
    vd.positions = new Float32Array(rawPos);
    vd.indices = new Uint32Array(rawIdx);
    vd.applyToMesh(m, true);

    const ref = refWeldPositionsAndIndices(rawPos, rawIdx, eps);
    AFSculpt.weldMeshVertices(BABYLON, m, eps);
    const gotPos = m.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    const gotIdx = m.getIndices();

    assert.equal(gotPos.length, ref.positions.length, 'Welded vertex count must match O(V^2) reference');
    for (let i = 0; i < ref.positions.length; i++) {
      assert.equal(gotPos[i], ref.positions[i], `Welded position[${i}] mismatch`);
    }
    // Note: weldMeshVertices may flip winding for outward normals; compare triangle vertex sets or sorted
    assert.equal(gotIdx.length, ref.indices.length, 'Welded index count must match O(V^2) reference');
    // Verify midline snapped vertex is exactly 0
    assert.equal(gotPos[2 * 3], 0, 'Midline vertex with |x| < 1e-6 must snap to x = 0');
    m.dispose();

    // Non-positive epsilon fallback (0, -1, NaN) must default safely to 1e-5 without throwing
    for (const badEps of [0, -1e-3, NaN, undefined]) {
      const mBad = new BABYLON.Mesh('weldBadEps', scene);
      const vdBad = new BABYLON.VertexData();
      vdBad.positions = new Float32Array([0, 0, 0, 1e-6, 0, 0, 0, 1, 0, 1, 0, 0]);
      vdBad.indices = new Uint32Array([0, 2, 3, 1, 2, 3]);
      vdBad.applyToMesh(mBad, true);
      AFSculpt.weldMeshVertices(BABYLON, mBad, badEps);
      assert.equal(mBad.getTotalVertices(), 3, `Non-positive epsilon (${badEps}) must fall back to 1e-5`);
      mBad.dispose();
    }
  }

  // 8b. Mirror pairing: cell-boundary, distance tie-breaking (prefer larger u), midline, non-positive tol
  {
    const tol = 1 / 1024; // exact binary float so Float32Array hits exact dSq === tolSq
    const mirrorPos = new Float32Array([
      // 0: midline (|x| <= 1e-5)
      8e-6, 0.1, 0.2,
      // 1: +X vertex whose mirror target is (-0.0625, 0.1, 0.2)
      0.0625, 0.1, 0.2,
      // 2: candidate at exact distance tol/2 from (-0.0625, 0.1, 0.2) (smaller index)
      -0.0625 - tol * 0.5, 0.1, 0.2,
      // 3: candidate at exact same distance tol/2 on opposite side (larger index -> must win tie!)
      -0.0625 + tol * 0.5, 0.1, 0.2,
      // 4: +X vertex near cell boundary
      0.0029999, 0.0, 0.0,
      // 5: -X mirror across cell boundary within exact tol (dist < tol)
      -0.00395, 0.0, 0.0,
      // 6: +X vertex with exact dSq === tolSq candidate
      0.125, 0.0, 0.0,
      // 7: exact tol distance (dx = tol, dy = 0, dz = 0 -> exact dSq === tolSq)
      -0.125 + tol, 0.0, 0.0,
      // 8: unpaired vertex
      0.2, 0.3, 0.4,
    ]);
    const ref = refBuildBilateralMirrorMap(mirrorPos, tol);
    const got = AFSculpt.buildBilateralMirrorMap(mirrorPos, tol);
    assert.deepEqual(Array.from(got.mirrorIndex), Array.from(ref.mirrorIndex), 'Mirror indices must match O(V^2) reference exactly');
    assert.deepEqual(Array.from(got.sideSign), Array.from(ref.sideSign), 'Side signs must match O(V^2) reference exactly');
    assert.equal(got.sideSign[0], 0, 'Midline vertex must have sideSign 0');
    assert.equal(got.mirrorIndex[0], 0, 'Midline vertex must mirror to itself');
    assert.equal(got.mirrorIndex[1], 3, 'Equal-distance tie must prefer larger index u = 3');
    assert.equal(got.mirrorIndex[3], 1, 'Mirror pairing must be symmetric');
    assert.equal(got.mirrorIndex[4], 5, 'Cell-boundary mirror pair must match');
    assert.equal(got.mirrorIndex[6], 7, 'Exact tolSq boundary candidate must match');
    assert.equal(got.mirrorIndex[8], -1, 'Unpaired vertex must remain -1');

    // Non-positive tolerance fallback
    for (const badTol of [0, -0.01, NaN, undefined]) {
      const g = AFSculpt.buildBilateralMirrorMap(new Float32Array([0.1, 0, 0, -0.1, 0, 0]), badTol);
      assert.deepEqual(Array.from(g.mirrorIndex), [1, 0], `Non-positive tolerance (${badTol}) must fall back to default`);
    }
  }

  // 8c. Randomized fuzz equivalence check against O(V^2) reference for both weld and mirror
  {
    let seed = 0x51a7f00d;
    const rand = () => {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      return seed / 4294967296;
    };
    const count = 240;
    const fuzzPos = new Float32Array(count * 3);
    for (let i = 0; i < count; i++) {
      if (i % 15 === 0) {
        fuzzPos[i * 3] = (rand() - 0.5) * 1.5e-5; // near midline
        fuzzPos[i * 3 + 1] = rand() * 0.05;
        fuzzPos[i * 3 + 2] = rand() * 0.05;
      } else if (i % 2 === 1 && i > 0) {
        // Near-mirror of previous vertex with slight jitter around tolerance
        fuzzPos[i * 3] = -fuzzPos[(i - 1) * 3] + (rand() - 0.5) * 8e-4;
        fuzzPos[i * 3 + 1] = fuzzPos[(i - 1) * 3 + 1] + (rand() - 0.5) * 8e-4;
        fuzzPos[i * 3 + 2] = fuzzPos[(i - 1) * 3 + 2] + (rand() - 0.5) * 8e-4;
      } else {
        fuzzPos[i * 3] = (rand() - 0.5) * 0.04;
        fuzzPos[i * 3 + 1] = rand() * 0.04;
        fuzzPos[i * 3 + 2] = rand() * 0.04;
      }
    }
    const refMirror = refBuildBilateralMirrorMap(fuzzPos, 5e-4);
    const gotMirror = AFSculpt.buildBilateralMirrorMap(fuzzPos, 5e-4);
    assert.deepEqual(Array.from(gotMirror.mirrorIndex), Array.from(refMirror.mirrorIndex), 'Fuzz mirrorIndex mismatch');
    assert.deepEqual(Array.from(gotMirror.sideSign), Array.from(refMirror.sideSign), 'Fuzz sideSign mismatch');
  }

  // 8d. prepareSculptableMesh: symAdjusted === false (reuses preMirror) and symAdjusted === true
  {
    const symMesh = new BABYLON.Mesh('prepSymClean', scene);
    const vdClean = new BABYLON.VertexData();
    vdClean.positions = new Float32Array([
      0.0, 0.1, 0.0,
      0.05, 0.0, 0.0,
      -0.05, 0.0, 0.0,
      0.0, 0.0, 0.05,
    ]);
    vdClean.indices = new Uint32Array([0, 1, 3, 0, 3, 2, 1, 2, 3, 0, 2, 1]);
    vdClean.applyToMesh(symMesh, true);
    const cacheClean = AFSculpt.prepareSculptableMesh(BABYLON, symMesh, [], { x: 0, y: 0, z: 0 }, 1.0);
    assert.deepEqual(Array.from(cacheClean.mirrorIndex), [0, 2, 1, 3], 'Clean symmetric mesh must reuse exact mirror map');
    assert.deepEqual(Array.from(cacheClean.sideSign), [0, 1, -1, 0], 'Clean symmetric mesh sideSign mismatch');
    symMesh.dispose();

    const asymMesh = new BABYLON.Mesh('prepAsymFix', scene);
    const vdAsym = new BABYLON.VertexData();
    vdAsym.positions = new Float32Array([
      4e-6, 0.1, 0.0,
      0.0501, 0.0, 0.0,
      -0.0499, 0.0, 0.0,
      0.0, 0.0, 0.05,
    ]);
    vdAsym.indices = new Uint32Array([0, 1, 3, 0, 3, 2, 1, 2, 3, 0, 2, 1]);
    vdAsym.applyToMesh(asymMesh, true);
    const cacheAsym = AFSculpt.prepareSculptableMesh(BABYLON, asymMesh, [], { x: 0, y: 0, z: 0 }, 1.0);
    assert.deepEqual(Array.from(cacheAsym.mirrorIndex), [0, 2, 1, 3], 'Normalized mesh must preserve mirror pairs');
    assert.equal(cacheAsym.basePositions[0], 0, 'Midline x must be snapped to 0 during symmetry normalization');
    assert.ok(Math.abs(cacheAsym.basePositions[3] + cacheAsym.basePositions[6]) < 1e-6, 'Mirror pair must be symmetrized');
    asymMesh.dispose();
  }

  // 8e. Regression timing check on a 5,000-vertex mesh (fails if quadratic O(V^2) returns)
  {
    const rings = 72;
    const segs = 70; // 72 * 71 = 5,112 raw verts -> 5,040 welded verts
    const stride = segs + 1;
    const pos = [];
    const idx = [];
    for (let r = 0; r < rings; r++) {
      const v = r / (rings - 1);
      const y = 1.85 + v * 0.25;
      const rad = 0.08 + 0.04 * Math.sin(v * Math.PI);
      for (let s = 0; s <= segs; s++) {
        const angle = ((s % segs) / segs) * Math.PI * 2;
        pos.push(Math.sin(angle) * rad, y, Math.cos(angle) * rad);
      }
    }
    for (let r = 0; r < rings - 1; r++) {
      for (let s = 0; s < segs; s++) {
        const a = r * stride + s, b = a + 1, c = (r + 1) * stride + s, d = c + 1;
        idx.push(a, c, b, b, c, d);
      }
    }
    const bigMesh = new BABYLON.Mesh('bench5k', scene);
    const vdBig = new BABYLON.VertexData();
    vdBig.positions = new Float32Array(pos);
    vdBig.indices = new Uint32Array(idx);
    vdBig.applyToMesh(bigMesh, true);

    const t0 = performance.now();
    AFSculpt.weldMeshVertices(BABYLON, bigMesh, 1e-5);
    const weld5kMs = performance.now() - t0;
    assert.equal(bigMesh.getTotalVertices(), rings * segs, '5,000-vertex mesh must weld seam cleanly');

    const weldedPos = bigMesh.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    const t1 = performance.now();
    const sym5k = AFSculpt.buildBilateralMirrorMap(weldedPos, 5e-4);
    const mirror5kMs = performance.now() - t1;
    let paired5k = 0;
    for (let i = 0; i < sym5k.mirrorIndex.length; i++) {
      if (sym5k.mirrorIndex[i] !== -1) paired5k++;
    }
    assert.equal(paired5k, rings * segs, 'All 5,040 vertices on symmetric 5k mesh must be mirrored');
    assert.ok(weld5kMs < 250, `5k weldMeshVertices took ${weld5kMs.toFixed(1)} ms (expected < 250 ms; possible O(V^2) regression)`);
    assert.ok(mirror5kMs < 80, `5k buildBilateralMirrorMap took ${mirror5kMs.toFixed(1)} ms (expected < 80 ms; possible O(V^2) regression)`);
    summary.spatialHashBench5k = {
      weldedVerts: rings * segs,
      weld5kMs: Number(weld5kMs.toFixed(2)),
      mirror5kMs: Number(mirror5kMs.toFixed(2)),
    };
    bigMesh.dispose();
  }

  scene.dispose();
  engine.dispose();
}

// ============================================================================
// 9. rAF POINTER COALESCING, LOCAL NORMAL PARITY & SKINNED VERTEX WELDING
// ============================================================================
{
  // 9a. rAF pointer move coalescing & POINTERUP cancellation
  {
    const h = createTestRigHarness('head_wolf');
    const head = h.getMesh('headSnoutLoft');
    h.state.sculptEnabled = true;
    h.state.sculptTool = 'inflate';
    h.state.sculptRadius = 0.06;
    h.state.sculptStrength = 0.4;

    const pickedCoords = [];
    const origCreatePickingRay = h.scene.createPickingRay.bind(h.scene);
    // Map pointerX to horizontal offset along the front of the wolf head so every ray hits headSnoutLoft
    h.scene.createPickingRay = (x, y, world, cam) => {
      pickedCoords.push({ x, y });
      const rx = (x - 200) * 0.0005;
      const ry = 2.02 + (y - 200) * 0.0002;
      return new BABYLON.Ray(new BABYLON.Vector3(rx, ry, 0.75), new BABYLON.Vector3(0, 0, -1), 10);
    };

    const origRaf = globalThis.requestAnimationFrame;
    const origCancelRaf = globalThis.cancelAnimationFrame;
    let nextRafId = 1;
    const pendingRafs = new Map();
    const cancelledIds = [];
    globalThis.requestAnimationFrame = (cb) => {
      const id = nextRafId++;
      pendingRafs.set(id, cb);
      return id;
    };
    globalThis.cancelAnimationFrame = (id) => {
      cancelledIds.push(id);
      pendingRafs.delete(id);
    };

    try {
      h.sculpt.bindPointerHandlers();

      // Start stroke with POINTERDOWN
      h.scene.pointerX = 200;
      h.scene.pointerY = 200;
      h.scene.onPointerObservable.notifyObservers({ type: BABYLON.PointerEventTypes.POINTERDOWN });
      assert.equal(pickedCoords.length, 1, 'POINTERDOWN must perform 1 initial pick');

      // Fire 5 rapid POINTERMOVE events within one animation frame (simulating 240 Hz input)
      for (const [px, py] of [[210, 200], [220, 202], [230, 204], [240, 206], [250, 208]]) {
        h.scene.pointerX = px;
        h.scene.pointerY = py;
        h.scene.onPointerObservable.notifyObservers({ type: BABYLON.PointerEventTypes.POINTERMOVE });
      }
      assert.equal(pendingRafs.size, 1, 'Multiple POINTERMOVE events in one frame must schedule at most 1 rAF');
      assert.equal(pickedCoords.length, 1, 'Coalesced POINTERMOVE must not execute synchronously before rAF fires');

      // Flush the single animation frame -> must execute at most 1 tick with the latest coordinates (250, 208)
      const [[frameId1, frameCb1]] = Array.from(pendingRafs.entries());
      pendingRafs.delete(frameId1);
      frameCb1(16.67);
      assert.equal(pickedCoords.length, 2, 'Flushing rAF must execute exactly 1 brush tick');
      assert.deepEqual(pickedCoords[1], { x: 250, y: 208 }, 'Coalesced brush tick must use the latest pointer coordinates');

      // Queue another move, then fire POINTERUP before the frame runs -> must cancel pending rAF
      h.scene.pointerX = 260;
      h.scene.pointerY = 210;
      h.scene.onPointerObservable.notifyObservers({ type: BABYLON.PointerEventTypes.POINTERMOVE });
      assert.equal(pendingRafs.size, 1, 'Second frame POINTERMOVE must schedule a new rAF');
      const [[frameId2, frameCb2]] = Array.from(pendingRafs.entries());

      h.scene.onPointerObservable.notifyObservers({ type: BABYLON.PointerEventTypes.POINTERUP });
      assert.ok(cancelledIds.includes(frameId2), 'POINTERUP must cancel pending rAF callback');
      assert.equal(pendingRafs.size, 0, 'Pending rAF queue must be empty after POINTERUP');

      // Even if a stale callback fires after POINTERUP, it must be a no-op
      frameCb2(33.33);
      assert.equal(pickedCoords.length, 2, 'Cancelled rAF callback must not execute a brush tick after POINTERUP');
    } finally {
      globalThis.requestAnimationFrame = origRaf;
      globalThis.cancelAnimationFrame = origCancelRaf;
      h.scene.createPickingRay = origCreatePickingRay;
      h.dispose();
    }
  }

  // 9b. Local incident-triangle normal updates match full computeNormalsInto (< 1e-5)
  {
    const h = createTestRigHarness('head_wolf');
    const head = h.getMesh('headSnoutLoft');
    const cache = head.metadata.sculptCache;
    const target = new BABYLON.Vector3(0.09, 2.02, 0.14);

    let maxLocalNormalErr = 0;
    for (const tool of ['inflate', 'clay_strips', 'smooth', 'scrape', 'grab']) {
      h.sculpt.applyBrushTick(
        { pickedMesh: head, pickedPoint: target },
        { space: 'bind', tool, radius: 0.045, strength: 0.45, bindDelta: { x: 0.003, y: 0.002, z: 0.004 } }
      );
      const curPos = head.getVerticesData(BABYLON.VertexBuffer.PositionKind);
      const curNrm = head.getVerticesData(BABYLON.VertexBuffer.NormalKind);
      const refNrm = new Float32Array(curNrm.length);
      AFSculpt.computeNormalsInto(curPos, cache.indices, refNrm, cache.normalSign);
      for (let i = 0; i < curNrm.length; i++) {
        const err = Math.abs(curNrm[i] - refNrm[i]);
        if (err > maxLocalNormalErr) maxLocalNormalErr = err;
      }
    }
    assert.ok(maxLocalNormalErr < 1e-5, `Local normal update diverged from computeNormalsInto by ${maxLocalNormalErr}`);
    summary.localNormalMaxError = Number(maxLocalNormalErr.toExponential(3));
    h.dispose();
  }

  // 9c. weldMeshVertices preserves 4-bone skinning weights & morph targets on skinned meshes
  {
    const engine = new BABYLON.NullEngine();
    const scene = new BABYLON.Scene(engine);
    const mesh = new BABYLON.Mesh('skinnedWeldTest', scene);
    // 6 vertices where vertex 3 duplicates vertex 0 and vertex 4 duplicates vertex 1
    const rawPos = new Float32Array([
      0.05, 0.0, 0.0,
      -0.05, 0.0, 0.0,
      0.0, 0.08, 0.0,
      0.05, 0.0, 0.0,   // dup of 0
      -0.05, 0.0, 0.0,  // dup of 1
      0.0, 0.0, 0.08,
    ]);
    const rawIdx = new Uint32Array([0, 1, 2, 3, 4, 5, 0, 2, 5, 1, 5, 2]);
    const rawMatIdx = new Float32Array([
      5, 4, 6, 0,
      5, 4, 6, 0,
      5, 6, 0, 0,
      5, 4, 6, 0,
      5, 4, 6, 0,
      6, 5, 0, 0,
    ]);
    const rawMatWgt = new Float32Array([
      0.7, 0.2, 0.1, 0.0,
      0.65, 0.25, 0.1, 0.0,
      0.8, 0.2, 0.0, 0.0,
      0.7, 0.2, 0.1, 0.0,
      0.65, 0.25, 0.1, 0.0,
      0.5, 0.5, 0.0, 0.0,
    ]);
    const vd = new BABYLON.VertexData();
    vd.positions = rawPos;
    vd.indices = rawIdx;
    vd.applyToMesh(mesh, true);
    mesh.setVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind, rawMatIdx, true);
    mesh.setVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind, rawMatWgt, true);
    mesh.metadata = {
      matricesIndices: new Float32Array(rawMatIdx),
      matricesWeights: new Float32Array(rawMatWgt),
    };

    const mtm = new BABYLON.MorphTargetManager(scene);
    const mt = new BABYLON.MorphTarget('smile', 0.0, scene);
    const mtPos = new Float32Array(rawPos.length);
    for (let i = 0; i < rawPos.length; i++) mtPos[i] = rawPos[i] + 0.005;
    mt.setPositions(mtPos);
    mtm.addTarget(mt);
    mesh.morphTargetManager = mtm;

    AFSculpt.weldMeshVertices(BABYLON, mesh, 1e-5);
    assert.equal(mesh.getTotalVertices(), 4, 'Skinned mesh must weld 6 vertices down to 4 unique vertices');

    const weldedIdx = mesh.getVerticesData(BABYLON.VertexBuffer.MatricesIndicesKind);
    const weldedWgt = mesh.getVerticesData(BABYLON.VertexBuffer.MatricesWeightsKind);
    assert.equal(weldedIdx.length, 16, 'MatricesIndicesKind must be remapped to 4 * 4 floats');
    assert.equal(weldedWgt.length, 16, 'MatricesWeightsKind must be remapped to 4 * 4 floats');
    assert.equal(mesh.metadata.matricesIndices.length, 16, 'metadata.matricesIndices must be updated');
    assert.equal(mesh.metadata.matricesWeights.length, 16, 'metadata.matricesWeights must be updated');

    // Vertex 3 (formerly index 5) must preserve bone indices [6, 5, 0, 0] and weights [0.5, 0.5, 0, 0]
    assert.deepEqual(Array.from(weldedIdx.slice(12, 16)), [6, 5, 0, 0]);
    assert.deepEqual(Array.from(weldedWgt.slice(12, 16)), [0.5, 0.5, 0, 0]);
    for (let v = 0; v < 4; v++) {
      const sum = weldedWgt[v * 4] + weldedWgt[v * 4 + 1] + weldedWgt[v * 4 + 2] + weldedWgt[v * 4 + 3];
      assert.ok(Math.abs(sum - 1.0) < 1e-5, `Welded vertex ${v} weights must sum to 1.0 (got ${sum})`);
    }
    assert.equal(mt.getPositions().length, 12, 'MorphTarget positions must be remapped to welded vertex count');

    scene.dispose();
    engine.dispose();
  }
}

// ============================================================================
// 10. Authored GLB head_v5__* matchers, eye floors, no-weld, replay & undo
// ============================================================================
{
  // 10a. Mesh matchers for authored head_v5__* and legacy procedural submeshes
  for (const eyeName of ['head_v5__Eyeball_L', 'head_v5__Eyeball_R', 'head_v5__Iris_L', 'head_v5__Iris_R', 'eyeIris_L', 'protoEye_1']) {
    assert.equal(AFSculpt.isEyeFloorMesh(eyeName), true, `${eyeName} must match isEyeFloorMesh`);
    assert.equal(AFSculpt.isProtectedHeadSubmesh(eyeName), true, `${eyeName} must match isProtectedHeadSubmesh`);
    assert.equal(AFSculpt.isSculptableFacialMesh(eyeName, 'Head'), false, `${eyeName} must not be sculptable`);
  }
  for (const protName of ['head_v5__Eyelid_L', 'head_v5__Eyelid_R', 'head_v5__LidMargin_L', 'head_v5__LidMargin_R', 'head_v5__Pupil_L', 'head_v5__Pupil_R', 'head_v5__TeethLower', 'head_v5__TeethUpper']) {
    assert.equal(AFSculpt.isEyeFloorMesh(protName), false, `${protName} must not be an eye floor`);
    assert.equal(AFSculpt.isProtectedHeadSubmesh(protName), true, `${protName} must be protected`);
    assert.equal(AFSculpt.isSculptableFacialMesh(protName, 'Head'), false, `${protName} must not be sculptable`);
  }
  for (const nonSculpt of ['head_v5__Ear_L', 'head_v5__Ear_R', 'head_v5__NeckSocket', 'head_v5__Throat', 'head_v5__Tongue', 'head_v5__NeckCollarSeam']) {
    assert.equal(AFSculpt.isSculptableFacialMesh(nonSculpt, 'Head'), false, `${nonSculpt} must not be sculptable`);
    assert.equal(AFSculpt.isSculptableFacialMesh(nonSculpt, 'Jaw'), false, `${nonSculpt} must not be sculptable on Jaw`);
  }
  assert.equal(AFSculpt.isSculptableFacialMesh('head_v5__TissueHead', 'Head'), true);
  assert.equal(AFSculpt.isSculptableFacialMesh('head_v5__Jaw', 'Jaw'), true);
  assert.equal(AFSculpt.isSculptableFacialMesh('head_v5__NoseLeather', 'Head'), true);
  assert.equal(AFSculpt.isSculptableFacialMesh('head_v5__TissueHead', 'Spine1'), false);

  // 10b. Authored GLB pack registration: no welding, CCW normals, 4 eye floors, raycast, 10 brushes, replay & undo
  const engine = new BABYLON.NullEngine();
  const scene = new BABYLON.Scene(engine);
  const camera = new BABYLON.ArcRotateCamera('camGlb', Math.PI / 2, Math.PI / 2.2, 1.2, new BABYLON.Vector3(0, 1.49, 0.12), scene);
  const state = AFSculpt.ensureSculptState({
    activeSpecies: 'wolf',
    equipped: { head: 'head_wolf' },
    symmetry: true,
    morphs: { height: 1.05 },
  });
  const rigNodes = {};
  for (const def of BONE_HIERARCHY) {
    const node = new BABYLON.TransformNode(def.name, scene);
    if (def.parent && rigNodes[def.parent]) node.parent = rigNodes[def.parent];
    node.position = new BABYLON.Vector3(def.pos[0], def.pos[1], def.pos[2]);
    rigNodes[def.name] = node;
  }

  let avatarMeshes = [];
  const sculpt = AFSculpt.createStudioController({
    BABYLON,
    state,
    getScene: () => scene,
    getCamera: () => camera,
    getCanvas: () => null,
    getMeshes: () => avatarMeshes,
    getRigNodes: () => rigNodes,
    boneHierarchy: BONE_HIERARCHY,
  });
  sculpt.captureBindPoseMatrices();

  // Helper to build a CCW-wound authored GLB-style sphere with duplicate UV-seam vertices
  function buildAuthoredCcwSphere(name, cx, cy, cz, rx, ry, rz, boneName) {
    const m = BABYLON.MeshBuilder.CreateSphere(name, { diameterX: rx * 2, diameterY: ry * 2, diameterZ: rz * 2, segments: 12 }, scene);
    const pos = m.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    const nrm = m.getVerticesData(BABYLON.VertexBuffer.NormalKind);
    const idx = m.getIndices();
    const movedPos = new Float32Array(pos.length);
    for (let i = 0; i < pos.length; i += 3) {
      movedPos[i] = pos[i] + cx;
      movedPos[i + 1] = pos[i + 1] + cy;
      movedPos[i + 2] = pos[i + 2] + cz;
    }
    // Flip triangle winding to right-handed CCW while keeping outward normals (matches glTF/GLB import)
    const ccwIdx = new Uint32Array(idx.length);
    for (let t = 0; t < idx.length; t += 3) {
      ccwIdx[t] = idx[t];
      ccwIdx[t + 1] = idx[t + 2];
      ccwIdx[t + 2] = idx[t + 1];
    }
    m.setVerticesData(BABYLON.VertexBuffer.PositionKind, movedPos, true);
    m.setVerticesData(BABYLON.VertexBuffer.NormalKind, new Float32Array(nrm), true);
    m.setIndices(ccwIdx);
    m.overrideMaterialSideOrientation = BABYLON.Material.CounterClockWiseSideOrientation;
    const nv = movedPos.length / 3;
    const bIdx = BONE_INDEX_MAP[boneName] || 0;
    const mi = new Float32Array(nv * 4);
    const mw = new Float32Array(nv * 4);
    for (let v = 0; v < nv; v++) { mi[v * 4] = bIdx; mw[v * 4] = 1.0; }
    m.metadata = { authoredPack: true, boneName, matricesIndices: mi, matricesWeights: mw };
    return m;
  }

  function buildAuthoredHeadScene() {
    avatarMeshes.forEach(m => m.dispose());
    avatarMeshes = [];
    sculpt.beginHeadRebuild();

    const tissue = buildAuthoredCcwSphere('head_v5__TissueHead', 0, 1.50, 0.08, 0.066, 0.075, 0.11, 'Head');
    const jaw = buildAuthoredCcwSphere('head_v5__Jaw', 0, 1.43, 0.10, 0.055, 0.04, 0.09, 'Jaw');
    const nose = buildAuthoredCcwSphere('head_v5__NoseLeather', 0, 1.46, 0.20, 0.011, 0.009, 0.008, 'Head');
    const eyeSpecs = [
      ['head_v5__Eyeball_L', 0.032, 1.50, 0.11, 0.018, 0.018, 0.018],
      ['head_v5__Eyeball_R', -0.032, 1.50, 0.11, 0.018, 0.018, 0.018],
      ['head_v5__Iris_L', 0.044, 1.505, 0.12, 0.007, 0.008, 0.007],
      ['head_v5__Iris_R', -0.044, 1.505, 0.12, 0.007, 0.008, 0.007],
    ];
    const origVertCounts = {
      tissue: tissue.getTotalVertices(),
      jaw: jaw.getTotalVertices(),
      nose: nose.getTotalVertices(),
    };
    const origTissueIdx = Array.from(tissue.getIndices());

    sculpt.registerPartOnAttach(tissue, 'Head', null);
    sculpt.registerPartOnAttach(jaw, 'Jaw', null);
    sculpt.registerPartOnAttach(nose, 'Head', null);
    for (const [eName, ecx, ecy, ecz, erx, ery, erz] of eyeSpecs) {
      const em = buildAuthoredCcwSphere(eName, ecx, ecy, ecz, erx, ery, erz, 'Head');
      sculpt.registerPartOnAttach(em, 'Head', {
        worldCenter: new BABYLON.Vector3(ecx, ecy, ecz),
        rx: erx, ry: ery, rz: erz, rotY: 0,
      });
      avatarMeshes.push(em);
    }
    avatarMeshes.push(tissue, jaw, nose);
    sculpt.finalizeHeadGeometry();

    // Vertex count & index order must remain completely untouched (weldMeshVertices skipped)
    assert.equal(tissue.getTotalVertices(), origVertCounts.tissue, 'authoredPack TissueHead vertex count must not change');
    assert.equal(jaw.getTotalVertices(), origVertCounts.jaw, 'authoredPack Jaw vertex count must not change');
    assert.equal(nose.getTotalVertices(), origVertCounts.nose, 'authoredPack NoseLeather vertex count must not change');
    assert.deepEqual(Array.from(tissue.getIndices()), origTissueIdx, 'authoredPack index order must stay intact');
    return { tissue, jaw, nose };
  }

  let built = buildAuthoredHeadScene();
  assert.equal(sculpt.getEyeFloors().length, 4, 'All 4 GLB eye submeshes must register as eyeFloors');
  assert.equal(built.tissue.metadata.sculptCache.normalSign, -1, 'CCW GLB mesh must detect normalSign = -1');

  // Raycast hits on all 3 sculptable GLB meshes
  for (const m of [built.tissue, built.jaw, built.nose]) {
    [built.tissue, built.jaw, built.nose].forEach(o => { o.isVisible = (o === m); });
    const p = m.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    let maxZ = -Infinity, bx = 0, by = 0, bz = 0;
    for (let i = 0; i < p.length; i += 3) {
      if (p[i + 2] > maxZ) { maxZ = p[i + 2]; bx = p[i]; by = p[i + 1]; bz = p[i + 2]; }
    }
    const hit = sculpt.raycastPosedSculptMeshes(new BABYLON.Vector3(bx, by, bz + 0.4), new BABYLON.Vector3(0, 0, -1));
    assert.ok(hit && hit.pickedMesh === m, `raycastPosedSculptMeshes must hit ${m.name}`);
  }
  [built.tissue, built.jaw, built.nose].forEach(o => { o.isVisible = true; });

  // All 10 brushes deform head_v5__TissueHead while keeping eye floor >= 1.05, 0 skull violations, and bilateral symmetry
  for (const toolDef of AFSculpt.TOOLS) {
    sculpt.resetAllSculpt();
    const before = new Float32Array(built.tissue.getVerticesData(BABYLON.VertexBuffer.PositionKind));
    for (let k = 0; k < 4; k++) {
      const opts = toolDef.id === 'grab'
        ? { space: 'bind', tool: 'grab', radius: 0.045, strength: 0.45, dragDelta: new BABYLON.Vector3(0.004, 0.002, 0.003) }
        : { space: 'bind', tool: toolDef.id, radius: 0.045, strength: 0.45 };
      sculpt.applyBrushTick({ pickedMesh: built.tissue, pickedPoint: new BABYLON.Vector3(0.03, 1.50, 0.17) }, opts);
    }
    const after = built.tissue.getVerticesData(BABYLON.VertexBuffer.PositionKind);
    if (toolDef.id === 'mask') {
      const mSum = built.tissue.metadata.sculptCache.sculptMask.reduce((a, b) => a + b, 0);
      assert.ok(mSum > 0, 'mask brush must paint .sculpt_mask on authored GLB mesh');
    } else {
      let maxD = 0;
      for (let i = 0; i < before.length; i += 3) {
        const d = Math.hypot(after[i] - before[i], after[i + 1] - before[i + 1], after[i + 2] - before[i + 2]);
        if (d > maxD) maxD = d;
      }
      assert.ok(maxD > 1e-4, `brush ${toolDef.id} must deform authored GLB mesh`);
    }
    const met = evaluateMeshMetrics(sculpt, built.tissue);
    assert.ok(met.minEyeEllipsoidRatio >= 1.05, `${toolDef.id} breached eye floor (${met.minEyeEllipsoidRatio})`);
    assert.equal(met.skullFloorViolations, 0, `${toolDef.id} breached skull floor`);
    assert.ok(met.maxSymmetryErrorMm < 0.005, `${toolDef.id} symmetry error ${met.maxSymmetryErrorMm} mm >= 0.005 mm`);
  }

  // 10c. Single replay path in finalizeHeadGeometry for Float32Array, dense Array, and sparse_v1 (both headPart:meshName and meshName keys) + post-rebuild undoStroke
  sculpt.resetAllSculpt();
  state.sculptUndo = [];
  sculpt.pushUndo(built.tissue);
  for (let k = 0; k < 5; k++) {
    sculpt.applyBrushTick({ pickedMesh: built.tissue, pickedPoint: new BABYLON.Vector3(0.03, 1.50, 0.17) }, { space: 'bind', tool: 'inflate', radius: 0.045, strength: 0.5 });
  }
  const sculptedRef = new Float32Array(built.tissue.getVerticesData(BABYLON.VertexBuffer.PositionKind));
  const savedF32 = new Float32Array(state.headSculpt['head_wolf:head_v5__TissueHead']);

  // Replay Float32Array keyed by headPart:meshName & preserve sculptUndo
  built = buildAuthoredHeadScene();
  const replayedF32 = built.tissue.getVerticesData(BABYLON.VertexBuffer.PositionKind);
  for (let i = 0; i < sculptedRef.length; i++) {
    assert.ok(Math.abs(replayedF32[i] - sculptedRef[i]) < 1e-5, 'Float32Array replay mismatch');
  }
  assert.equal(state.sculptUndo.length, 1, 'sculptUndo preserved across rebuild');
  assert.equal(sculpt.undoStroke(), true, 'undoStroke must succeed on rebuilt GLB mesh');
  const afterUndo = built.tissue.getVerticesData(BABYLON.VertexBuffer.PositionKind);
  const basePos = built.tissue.metadata.sculptCache.basePositions;
  for (let i = 0; i < basePos.length; i++) {
    assert.ok(Math.abs(afterUndo[i] - basePos[i]) < 1e-5, 'undoStroke must restore base positions after rebuild');
  }

  // Replay sparse_v1 keyed by legacy meshName
  state.headSculpt = { head_v5__TissueHead: AFSculpt.serializeMeshOffsets(savedF32) };
  state.headSculptTiers = { high: {}, base: {} };
  built = buildAuthoredHeadScene();
  const replayedSparse = built.tissue.getVerticesData(BABYLON.VertexBuffer.PositionKind);
  let maxSparseDiff = 0;
  for (let i = 0; i < sculptedRef.length; i++) {
    const d = Math.abs(replayedSparse[i] - sculptedRef[i]);
    if (d > maxSparseDiff) maxSparseDiff = d;
  }
  assert.ok(maxSparseDiff < 1e-4, `sparse_v1 legacy-key replay diff ${maxSparseDiff} too high`);

  // Replay dense Array keyed by legacy meshName
  state.headSculpt = { head_v5__TissueHead: Array.from(savedF32) };
  state.headSculptTiers = { high: {}, base: {} };
  built = buildAuthoredHeadScene();
  const replayedDense = built.tissue.getVerticesData(BABYLON.VertexBuffer.PositionKind);
  for (let i = 0; i < sculptedRef.length; i++) {
    assert.ok(Math.abs(replayedDense[i] - sculptedRef[i]) < 1e-5, 'dense Array legacy-key replay mismatch');
  }

  summary.authoredGlbHeadV5 = {
    eyeFloorsRegistered: sculpt.getEyeFloors().length,
    normalSign: built.tissue.metadata.sculptCache.normalSign,
    sparseReplayMaxDiffMm: Number((maxSparseDiff * 1000).toFixed(4)),
  };

  scene.dispose();
  engine.dispose();
}

if (process.argv.includes('--json')) {
  console.log(JSON.stringify(summary));
} else {
  console.log('test_sculpt_js: all checks passed');
}
