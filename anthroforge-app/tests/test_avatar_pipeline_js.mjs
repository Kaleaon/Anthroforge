// Node + Babylon.js NullEngine test suite for AFAvatarPipeline (avatar_pipeline.js).
// Run with: node tests/test_avatar_pipeline_js.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const require = createRequire(import.meta.url);
const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REPO_ROOT = path.resolve(APP_ROOT, '..');

const BABYLON = require(path.join(REPO_ROOT, 'anthroforge-v2', 'lib', 'babylon.js'));
const Pipeline = require(path.join(APP_ROOT, 'telegram-miniapp', 'avatar_pipeline.js'));

// 1. Canonical 54-Humanoid rig contract (no bone_ prefixes)
assert.equal(Pipeline.HUMANOID_54_BONES.length, 54);
assert.equal(new Set(Pipeline.HUMANOID_54_BONES).size, 54);
assert.ok(Pipeline.CANONICAL_BONE_HIERARCHY.length >= 60);
for (const b of Pipeline.CANONICAL_BONE_HIERARCHY) {
  assert.ok(!b.name.startsWith('bone_'), `Forbidden bone_ prefix on ${b.name}`);
}
assert.equal(Pipeline.FACS_24_TARGETS.length, 24);
assert.equal(Pipeline.VISEME_12_TARGETS.length, 12);

// 2. Build a multi-part Babylon.js NullEngine avatar (simulating 24+ modular studio parts)
const engine = new BABYLON.NullEngine();
const scene = new BABYLON.Scene(engine);
const rigNodes = {};
const boneIndexMap = {};
Pipeline.CANONICAL_BONE_HIERARCHY.forEach((def, idx) => {
  boneIndexMap[def.name] = idx;
  const node = new BABYLON.TransformNode(def.name, scene);
  if (def.parent && rigNodes[def.parent]) node.parent = rigNodes[def.parent];
  node.position = new BABYLON.Vector3(def.pos[0], def.pos[1], def.pos[2]);
  rigNodes[def.name] = node;
});
Pipeline.attachLegacyAliases(rigNodes);
Pipeline.attachLegacyAliases(boneIndexMap);

const matBody = new BABYLON.StandardMaterial('matBody', scene);
matBody.diffuseColor = new BABYLON.Color3(0.75, 0.55, 0.42);
const matHead = new BABYLON.StandardMaterial('matHead', scene);
matHead.diffuseColor = new BABYLON.Color3(0.85, 0.65, 0.50);

const meshes = [];
function addPart(name, boneName, diameter, yPos, segments, mat) {
  const m = BABYLON.MeshBuilder.CreateSphere(name, { diameter, segments }, scene);
  m.position.y = yPos;
  m.bakeCurrentTransformIntoVertices();
  m.material = mat;
  m.metadata = { boneName };
  const n = m.getTotalVertices();
  const ji = new Float32Array(n * 4);
  const jw = new Float32Array(n * 4);
  const bIdx = boneIndexMap[Pipeline.resolveCanonicalBoneName(boneName)] ?? 1;
  for (let i = 0; i < n; i++) {
    ji[i * 4] = bIdx;
    jw[i * 4] = 1.0;
  }
  m.setVerticesData('matricesIndices', ji, false, 4);
  m.setVerticesData('matricesWeights', jw, false, 4);
  meshes.push(m);
}

// Create 18 body parts + 8 head parts (> 20 modular parts, ~20k+ tris before mobile decimation)
const bodyParts = [
  ['pelvisLoft', 'Pelvis', 0.35, 1.04],
  ['abdomenLoft', 'Spine1', 0.32, 1.24],
  ['chestLoft', 'Chest', 0.42, 1.50],
  ['armL_upper', 'LeftUpperArm', 0.16, 1.55],
  ['armL_lower', 'LeftLowerArm', 0.14, 1.32],
  ['handL', 'LeftHand', 0.12, 1.08],
  ['armR_upper', 'RightUpperArm', 0.16, 1.55],
  ['armR_lower', 'RightLowerArm', 0.14, 1.32],
  ['handR', 'RightHand', 0.12, 1.08],
  ['legL_upper', 'LeftUpperLeg', 0.20, 0.85],
  ['legL_lower', 'LeftLowerLeg', 0.16, 0.50],
  ['footL', 'LeftFoot', 0.14, 0.15],
  ['legR_upper', 'RightUpperLeg', 0.20, 0.85],
  ['legR_lower', 'RightLowerLeg', 0.16, 0.50],
  ['footR', 'RightFoot', 0.14, 0.15],
  ['tail1', 'Tail_1', 0.14, 0.98],
  ['tail2', 'Tail_2', 0.12, 0.95],
  ['tail3', 'Tail_3', 0.10, 0.96],
];
bodyParts.forEach(([nm, bn, d, y]) => addPart(nm, bn, d, y, 16, matBody));

const headParts = [
  ['headSnoutLoft', 'Head', 0.26, 1.98],
  ['mandibleLoft', 'Jaw', 0.14, 1.90],
  ['earL', 'Ear_L', 0.12, 2.15],
  ['earR', 'Ear_R', 0.12, 2.15],
  ['eyeIris_L', 'LeftEye', 0.04, 2.02],
  ['eyeIris_R', 'RightEye', 0.04, 2.02],
  ['rhinarium', 'Head', 0.05, 1.97],
  ['teethUpper', 'Head', 0.08, 1.93],
];
headParts.forEach(([nm, bn, d, y]) => addPart(nm, bn, d, y, 14, matHead));

// 3. VRChat PC profile: <= 2 skinned meshes, 0 body morphs, 38 head morphs, 54 Humanoid, Good/Excellent
const pc = Pipeline.compileAvatarBinary(meshes, rigNodes, Pipeline.CANONICAL_BONE_HIERARCHY, {
  profile: 'vrchat-pc',
  title: 'Test Fox PC',
});
assert.equal(pc.report.passed, true, `VRChat PC failed: ${pc.report.blocking_errors.join('; ')}`);
assert.equal(pc.report.stats.skinned_meshes, 2);
assert.equal(pc.report.stats.materials, 2);
assert.equal(pc.report.stats.body_morphs, 0);
assert.equal(pc.report.stats.head_morphs, 38);
assert.equal(pc.report.stats.humanoid_54_mapped, 54);
assert.deepEqual(pc.report.stats.prefixed_joints, []);
assert.ok(['Excellent', 'Good'].includes(pc.report.predicted_rank_pc.overall));

// 4. VRChat Mobile profile: 1 skinned mesh, 1 material, <= 15,000 tris, visible on Quest
const mob = Pipeline.compileAvatarBinary(meshes, rigNodes, Pipeline.CANONICAL_BONE_HIERARCHY, {
  profile: 'vrchat-mobile',
  title: 'Test Fox Mobile',
});
assert.equal(mob.report.passed, true, `VRChat Mobile failed: ${mob.report.blocking_errors.join('; ')}`);
assert.equal(mob.report.stats.skinned_meshes, 1);
assert.equal(mob.report.stats.materials, 1);
assert.ok(mob.report.stats.triangles > 500 && mob.report.stats.triangles <= 15000, `Unexpected mobile tris: ${mob.report.stats.triangles}`);
assert.equal(mob.report.stats.humanoid_54_mapped, 54);
assert.equal(mob.report.predicted_rank_mobile.visible_by_default, true);

// 5. VRM profile: valid VRM 0.x with 54 Humanoid, gaze, 5 vowels, emotions, SpringBones
const vrm = Pipeline.compileAvatarBinary(meshes, rigNodes, Pipeline.CANONICAL_BONE_HIERARCHY, {
  profile: 'vrm',
  title: 'Test Fox VTuber',
});
assert.equal(vrm.report.passed, true, `VRM failed: ${vrm.report.blocking_errors.join('; ')}`);
assert.equal(vrm.report.stats.vrm_valid, true);
assert.equal(vrm.report.stats.vrm_humanoid_bones, 54);
assert.ok(vrm.report.stats.vrm_spring_bone_groups >= 3);
assert.equal(vrm.filename.endsWith('.vrm'), true);

// 6. Export gate blocks corrupted / non-finite / cap-breaching binaries
const dv = new DataView(pc.buffer);
const jsonLen = dv.getUint32(12, true);
const gltf = JSON.parse(new TextDecoder().decode(new Uint8Array(pc.buffer, 20, jsonLen)));
// Verify valid non-degenerate UVs and unit TANGENT vectors on PC, Mobile, and VRM
for (const [label, res] of [['vrchat-pc', pc], ['vrchat-mobile', mob], ['vrm', vrm]]) {
  assert.equal(res.report.stats.missing_uv_primitives, 0, `${label}: missing UVs`);
  assert.equal(res.report.stats.degenerate_uv_primitives, 0, `${label}: degenerate UVs`);
  assert.equal(res.report.stats.nonfinite_uvs, 0, `${label}: non-finite UVs`);
  assert.equal(res.report.stats.out_of_range_uvs, 0, `${label}: out-of-range UVs`);
  assert.equal(res.report.stats.missing_tangent_primitives, 0, `${label}: missing TANGENT`);
  assert.equal(res.report.stats.invalid_tangents, 0, `${label}: invalid TANGENT`);
}
// Verify spherical UV fallback on a UV-less procedural mesh
const uvlessMesh = BABYLON.MeshBuilder.CreateSphere('uvlessTail', { diameter: 0.2, segments: 8 }, scene);
uvlessMesh.setVerticesData('uv', null);
uvlessMesh.metadata = { boneName: 'Tail_1' };
const uvlessCompile = Pipeline.compileAvatarBinary([uvlessMesh], rigNodes, Pipeline.CANONICAL_BONE_HIERARCHY, {
  profile: 'vrchat-pc',
  title: 'UV-less Test',
});
assert.equal(uvlessCompile.report.passed, true, `UV-less fallback failed: ${uvlessCompile.report.blocking_errors.join('; ')}`);
assert.equal(uvlessCompile.report.stats.degenerate_uv_primitives, 0);
assert.equal(uvlessCompile.report.stats.missing_tangent_primitives, 0);
assert.equal(uvlessCompile.report.stats.invalid_tangents, 0);

// Corrupt first vertex to NaN in a cloned buffer
const nanBuf = pc.buffer.slice(0);
const posAcc = gltf.accessors[gltf.meshes[0].primitives[0].attributes.POSITION];
const posBv = gltf.bufferViews[posAcc.bufferView];
const f32 = new Float32Array(nanBuf, 20 + jsonLen + 8 + (posBv.byteOffset || 0), 3);
f32[0] = Number.NaN;
const nanCheck = Pipeline.validateExportBinary(nanBuf, 'vrchat-pc');
assert.equal(nanCheck.blocked, true);
assert.ok(nanCheck.blocking_errors.some(e => e.includes('non-finite')));

// Corrupt UVs to constant (0.5, 0.5) and verify export gate blocks degenerate UVs
const flatUvBuf = pc.buffer.slice(0);
const uvAcc = gltf.accessors[gltf.meshes[0].primitives[0].attributes.TEXCOORD_0];
const uvBv = gltf.bufferViews[uvAcc.bufferView];
const uvF32 = new Float32Array(flatUvBuf, 20 + jsonLen + 8 + (uvBv.byteOffset || 0), uvAcc.count * 2);
uvF32.fill(0.5);
const flatUvCheck = Pipeline.validateExportBinary(flatUvBuf, 'vrchat-pc');
assert.equal(flatUvCheck.blocked, true);
assert.ok(flatUvCheck.blocking_errors.some(e => e.includes('Degenerate constant UVs')));

// Corrupt first TANGENT vector to zero length and verify export gate blocks invalid tangents
const badTanBuf = pc.buffer.slice(0);
const tanAcc = gltf.accessors[gltf.meshes[0].primitives[0].attributes.TANGENT];
const tanBv = gltf.bufferViews[tanAcc.bufferView];
const tanF32 = new Float32Array(badTanBuf, 20 + jsonLen + 8 + (tanBv.byteOffset || 0), 4);
tanF32[0] = 0; tanF32[1] = 0; tanF32[2] = 0; tanF32[3] = 0;
const badTanCheck = Pipeline.validateExportBinary(badTanBuf, 'vrchat-pc');
assert.equal(badTanCheck.blocked, true);
assert.ok(badTanCheck.blocking_errors.some(e => e.includes('Invalid TANGENT')));

// 7. Verify both HTML files load avatar_pipeline.js and have zero 'bone_' TransformNode prefixes
const v2Html = readFileSync(path.join(REPO_ROOT, 'anthroforge-v2', 'anthroforge_3d_pro_v2.html'), 'utf8');
const miniHtml = readFileSync(path.join(APP_ROOT, 'telegram-miniapp', 'index.html'), 'utf8');
assert.match(v2Html, /<script\s+src=["']\.\.\/anthroforge-app\/telegram-miniapp\/avatar_pipeline\.js["']\s*><\/script>/);
assert.match(miniHtml, /<script\s+src=["']avatar_pipeline\.js["']\s*><\/script>/);
assert.ok(!v2Html.includes("new BABYLON.TransformNode('bone_'"), 'v2 HTML must not emit bone_ TransformNodes');
assert.ok(!miniHtml.includes("new BABYLON.TransformNode('bone_'"), 'Miniapp HTML must not emit bone_ TransformNodes');

// 8. SFW exports strip all 6 genital bones by default; adult opt-in retains them; SFW gate blocks leaked genital bones
assert.equal(pc.report.stats.adult_rig_included, false);
assert.deepEqual(pc.report.stats.leaked_genital_bones, []);
assert.equal(pc.report.stats.bones, Pipeline.CANONICAL_BONE_HIERARCHY.length - Pipeline.GENITAL_BONE_NAMES.length);
const adultPc = Pipeline.compileAvatarBinary(meshes, rigNodes, Pipeline.CANONICAL_BONE_HIERARCHY, {
  profile: 'vrchat-pc',
  title: 'Test Fox Adult PC',
  includeAdultRig: true,
});
assert.equal(adultPc.report.passed, true, `Adult PC failed: ${adultPc.report.blocking_errors.join('; ')}`);
assert.equal(adultPc.report.stats.adult_rig_included, true);
assert.equal(adultPc.report.stats.bones, Pipeline.CANONICAL_BONE_HIERARCHY.length);
const leakedCheck = Pipeline.validateExportBinary(adultPc.buffer, 'vrchat-pc', { includeAdultRig: false });
assert.equal(leakedCheck.blocked, true);
assert.ok(leakedCheck.blocking_errors.some(e => e.includes('SFW export contains genital bones')));

engine.dispose();
console.log('test_avatar_pipeline_js: all checks passed');
