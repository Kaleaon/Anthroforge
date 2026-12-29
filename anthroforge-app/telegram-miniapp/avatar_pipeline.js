/* AnthroForge Unified Social-VR & VRM Avatar Pipeline (AFAvatarPipeline)
 *
 * Shared across Desktop Studio (anthroforge-v2/anthroforge_3d_pro_v2.html)
 * and Telegram Mini App (anthroforge-app/telegram-miniapp/index.html).
 *
 * Implements the single canonical 54-Humanoid rig contract (no 'bone_'
 * prefixes), mesh consolidation (<= 2 skinned meshes on VRChat PC, 1 mesh /
 * 1 material / <= 15,000 tris on VRChat Mobile), 24 FACS + 12 viseme head
 * morph targets (0 morphs on Body for PC/VRM), VRM 0.x packaging (humanoid,
 * firstPerson gaze bounds, blendShapeMaster groups, SpringBone chains), and
 * the automated pre-download export gate with VRChat PC/Mobile rank prediction.
 */
(function (global) {
  'use strict';

  // -------------------------------------------------------------------------
  // 1. Canonical 54-Bone Humanoid Rig + Furry / SoS Extensions (70 joints)
  // -------------------------------------------------------------------------
  var HUMANOID_54_SPEC = [
    ['Hips', 'hips', 'Root', [0, 1.04, 0]],
    ['Spine', 'spine', 'Hips', [0, 0.20, 0]],
    ['Chest', 'chest', 'Spine', [0, 0.28, 0]],
    ['Neck', 'neck', 'Chest', [0, 0.30, 0.01]],
    ['Head', 'head', 'Neck', [0, 0.15, 0.02]],
    ['Jaw', 'jaw', 'Head', [0, -0.03, 0.09]],
    ['LeftEye', 'leftEye', 'Head', [0.055, 0.07, 0.10]],
    ['RightEye', 'rightEye', 'Head', [-0.055, 0.07, 0.10]],

    // Left Arm (includes clavicle LeftShoulder)
    ['LeftShoulder', 'leftShoulder', 'Chest', [0.08, 0.19, 0]],
    ['LeftUpperArm', 'leftUpperArm', 'LeftShoulder', [0.16, 0.0, 0]],
    ['LeftLowerArm', 'leftLowerArm', 'LeftUpperArm', [0.24, -0.23, 0]],
    ['LeftHand', 'leftHand', 'LeftLowerArm', [0.19, -0.23, 0.03]],

    // Right Arm (includes clavicle RightShoulder)
    ['RightShoulder', 'rightShoulder', 'Chest', [-0.08, 0.19, 0]],
    ['RightUpperArm', 'rightUpperArm', 'RightShoulder', [-0.16, 0.0, 0]],
    ['RightLowerArm', 'rightLowerArm', 'RightUpperArm', [-0.24, -0.23, 0]],
    ['RightHand', 'rightHand', 'RightLowerArm', [-0.19, -0.23, 0.03]],

    // Left Leg
    ['LeftUpperLeg', 'leftUpperLeg', 'Hips', [0.14, -0.05, 0]],
    ['LeftLowerLeg', 'leftLowerLeg', 'LeftUpperLeg', [0.02, -0.37, 0.08]],
    ['LeftFoot', 'leftFoot', 'LeftLowerLeg', [0.0, -0.33, -0.14]],
    ['LeftToes', 'leftToes', 'LeftFoot', [0.0, -0.25, 0.14]],

    // Right Leg
    ['RightUpperLeg', 'rightUpperLeg', 'Hips', [-0.14, -0.05, 0]],
    ['RightLowerLeg', 'rightLowerLeg', 'RightUpperLeg', [-0.02, -0.37, 0.08]],
    ['RightFoot', 'rightFoot', 'RightLowerLeg', [0.0, -0.33, -0.14]],
    ['RightToes', 'rightToes', 'RightFoot', [0.0, -0.25, 0.14]],

    // Left Hand Fingers (15)
    ['LeftThumbProximal', 'leftThumbProximal', 'LeftHand', [0.025, -0.02, 0.035]],
    ['LeftThumbIntermediate', 'leftThumbIntermediate', 'LeftThumbProximal', [0.022, -0.015, 0.018]],
    ['LeftThumbDistal', 'leftThumbDistal', 'LeftThumbIntermediate', [0.018, -0.012, 0.012]],
    ['LeftIndexProximal', 'leftIndexProximal', 'LeftHand', [0.055, -0.035, 0.022]],
    ['LeftIndexIntermediate', 'leftIndexIntermediate', 'LeftIndexProximal', [0.026, -0.018, 0.0]],
    ['LeftIndexDistal', 'leftIndexDistal', 'LeftIndexIntermediate', [0.020, -0.014, 0.0]],
    ['LeftMiddleProximal', 'leftMiddleProximal', 'LeftHand', [0.060, -0.038, 0.006]],
    ['LeftMiddleIntermediate', 'leftMiddleIntermediate', 'LeftMiddleProximal', [0.028, -0.020, 0.0]],
    ['LeftMiddleDistal', 'leftMiddleDistal', 'LeftMiddleIntermediate', [0.022, -0.015, 0.0]],
    ['LeftRingProximal', 'leftRingProximal', 'LeftHand', [0.056, -0.036, -0.010]],
    ['LeftRingIntermediate', 'leftRingIntermediate', 'LeftRingProximal', [0.026, -0.018, 0.0]],
    ['LeftRingDistal', 'leftRingDistal', 'LeftRingIntermediate', [0.020, -0.014, 0.0]],
    ['LeftLittleProximal', 'leftLittleProximal', 'LeftHand', [0.050, -0.032, -0.024]],
    ['LeftLittleIntermediate', 'leftLittleIntermediate', 'LeftLittleProximal', [0.022, -0.015, 0.0]],
    ['LeftLittleDistal', 'leftLittleDistal', 'LeftLittleIntermediate', [0.018, -0.012, 0.0]],

    // Right Hand Fingers (15)
    ['RightThumbProximal', 'rightThumbProximal', 'RightHand', [-0.025, -0.02, 0.035]],
    ['RightThumbIntermediate', 'rightThumbIntermediate', 'RightThumbProximal', [-0.022, -0.015, 0.018]],
    ['RightThumbDistal', 'rightThumbDistal', 'RightThumbIntermediate', [-0.018, -0.012, 0.012]],
    ['RightIndexProximal', 'rightIndexProximal', 'RightHand', [-0.055, -0.035, 0.022]],
    ['RightIndexIntermediate', 'rightIndexIntermediate', 'RightIndexProximal', [-0.026, -0.018, 0.0]],
    ['RightIndexDistal', 'rightIndexDistal', 'RightIndexIntermediate', [-0.020, -0.014, 0.0]],
    ['RightMiddleProximal', 'rightMiddleProximal', 'RightHand', [-0.060, -0.038, 0.006]],
    ['RightMiddleIntermediate', 'rightMiddleIntermediate', 'RightMiddleProximal', [-0.028, -0.020, 0.0]],
    ['RightMiddleDistal', 'rightMiddleDistal', 'RightMiddleIntermediate', [-0.022, -0.015, 0.0]],
    ['RightRingProximal', 'rightRingProximal', 'RightHand', [-0.056, -0.036, -0.010]],
    ['RightRingIntermediate', 'rightRingIntermediate', 'RightRingProximal', [-0.026, -0.018, 0.0]],
    ['RightRingDistal', 'rightRingDistal', 'RightRingIntermediate', [-0.020, -0.014, 0.0]],
    ['RightLittleProximal', 'rightLittleProximal', 'RightHand', [-0.050, -0.032, -0.024]],
    ['RightLittleIntermediate', 'rightLittleIntermediate', 'RightLittleProximal', [-0.022, -0.015, 0.0]],
    ['RightLittleDistal', 'rightLittleDistal', 'RightLittleIntermediate', [-0.018, -0.012, 0.0]]
  ];

  var EXTRA_BONES_SPEC = [
    ['Ear_L', 'Head', [0.10, 0.17, -0.02]],
    ['Ear_R', 'Head', [-0.10, 0.17, -0.02]],
    ['Wing_L1', 'Chest', [0.11, 0.16, -0.13]],
    ['Wing_L2', 'Wing_L1', [0.42, 0.20, -0.08]],
    ['Wing_R1', 'Chest', [-0.11, 0.16, -0.13]],
    ['Wing_R2', 'Wing_R1', [-0.42, 0.20, -0.08]],
    ['Tail_1', 'Hips', [0, -0.02, -0.14]],
    ['Tail_2', 'Tail_1', [0, -0.04, -0.30]],
    ['Tail_3', 'Tail_2', [0, 0.03, -0.32]],
    ['GenBase', 'Hips', [0, -0.08, 0.13]],
    ['GenScrot', 'GenBase', [0, -0.04, 0.01]],
    ['Gen01', 'GenBase', [0, 0.01, 0.03]],
    ['Gen02', 'Gen01', [0, -0.01, 0.06]],
    ['Gen03', 'Gen02', [0, 0.00, 0.06]],
    ['Gen04', 'Gen03', [0, 0.01, 0.05]]
  ];

  var GENITAL_BONE_NAMES = ['GenBase', 'GenScrot', 'Gen01', 'Gen02', 'Gen03', 'Gen04'];
  var GENITAL_BONE_SET = new Set(GENITAL_BONE_NAMES);

  var CANONICAL_BONE_HIERARCHY = [{ name: 'Root', parent: null, pos: [0, 0, 0] }]
    .concat(HUMANOID_54_SPEC.map(function (s) { return { name: s[0], parent: s[2], pos: s[3].slice() }; }))
    .concat(EXTRA_BONES_SPEC.map(function (s) { return { name: s[0], parent: s[1], pos: s[2].slice() }; }));

  var HUMANOID_54_BONES = HUMANOID_54_SPEC.map(function (s) { return s[0]; });
  var VRM_HUMANOID_MAP = {};
  HUMANOID_54_SPEC.forEach(function (s) { VRM_HUMANOID_MAP[s[0]] = s[1]; });

  // Backward-compatible aliases so legacy studio animations/part builders resolve cleanly
  var LEGACY_BONE_ALIASES = {
    Pelvis: 'Hips',
    Spine1: 'Spine',
    Shoulder_L: 'LeftUpperArm',
    Elbow_L: 'LeftLowerArm',
    Wrist_L: 'LeftHand',
    Shoulder_R: 'RightUpperArm',
    Elbow_R: 'RightLowerArm',
    Wrist_R: 'RightHand',
    Hip_L: 'LeftUpperLeg',
    Knee_L: 'LeftLowerLeg',
    Ankle_L: 'LeftFoot',
    Foot_L: 'LeftToes',
    Hip_R: 'RightUpperLeg',
    Knee_R: 'RightLowerLeg',
    Ankle_R: 'RightFoot',
    Foot_R: 'RightToes',
    Thumb1_L: 'LeftThumbProximal',
    Thumb2_L: 'LeftThumbIntermediate',
    Thumb3_L: 'LeftThumbDistal',
    Index1_L: 'LeftIndexProximal',
    Index2_L: 'LeftIndexIntermediate',
    Index3_L: 'LeftIndexDistal',
    Middle1_L: 'LeftMiddleProximal',
    Middle2_L: 'LeftMiddleIntermediate',
    Middle3_L: 'LeftMiddleDistal',
    Ring1_L: 'LeftRingProximal',
    Ring2_L: 'LeftRingIntermediate',
    Ring3_L: 'LeftRingDistal',
    Pinky1_L: 'LeftLittleProximal',
    Pinky2_L: 'LeftLittleIntermediate',
    Pinky3_L: 'LeftLittleDistal',
    Thumb1_R: 'RightThumbProximal',
    Thumb2_R: 'RightThumbIntermediate',
    Thumb3_R: 'RightThumbDistal',
    Index1_R: 'RightIndexProximal',
    Index2_R: 'RightIndexIntermediate',
    Index3_R: 'RightIndexDistal',
    Middle1_R: 'RightMiddleProximal',
    Middle2_R: 'RightMiddleIntermediate',
    Middle3_R: 'RightMiddleDistal',
    Ring1_R: 'RightRingProximal',
    Ring2_R: 'RightRingIntermediate',
    Ring3_R: 'RightRingDistal',
    Pinky1_R: 'RightLittleProximal',
    Pinky2_R: 'RightLittleIntermediate',
    Pinky3_R: 'RightLittleDistal'
  };

  function resolveCanonicalBoneName(name) {
    return LEGACY_BONE_ALIASES[name] || name;
  }

  function attachLegacyAliases(mapObj) {
    Object.keys(LEGACY_BONE_ALIASES).forEach(function (legacy) {
      var canon = LEGACY_BONE_ALIASES[legacy];
      if (mapObj[canon] !== undefined && mapObj[legacy] === undefined) {
        mapObj[legacy] = mapObj[canon];
      }
    });
    return mapObj;
  }

  // -------------------------------------------------------------------------
  // 2. 24 FACS Fine Morphs + 12 Visemes + Unilateral Blinks + VRM Groups
  // -------------------------------------------------------------------------
  var FACS_24_TARGETS = [
    'BrowInnerRaise', 'BrowOuterRaise', 'BrowLower',
    'LidRaise', 'LidTighten', 'CheekRaise', 'Blink',
    'NoseWrinkle', 'LipLift', 'WhiskerPad',
    'LipCornerPull', 'LipCornerDepress', 'LipPucker', 'LipTighten', 'LipStretch', 'ChinRaise', 'LowerLipDepress',
    'JawOpen', 'JawShift', 'JawProtrude',
    'EarForward', 'EarBack', 'EarFlatten', 'EarSwivel'
  ];

  var VISEME_12_TARGETS = [
    'vrc.v_pp', 'vrc.v_ff', 'vrc.v_th', 'vrc.v_dd', 'vrc.v_kk', 'vrc.v_ss',
    'vrc.v_ch', 'vrc.v_rr', 'vrc.v_aa', 'vrc.v_ih', 'vrc.v_oh', 'vrc.v_ou'
  ];

  var ALL_HEAD_MORPH_TARGETS = FACS_24_TARGETS.concat(VISEME_12_TARGETS, ['Blink_L', 'Blink_R']);
  var MOBILE_16_MORPH_TARGETS = [
    'Blink', 'Blink_L', 'Blink_R', 'BrowInnerRaise', 'BrowLower', 'LidRaise',
    'LipCornerPull', 'LipCornerDepress', 'JawOpen',
    'vrc.v_aa', 'vrc.v_ih', 'vrc.v_ou', 'vrc.v_oh', 'vrc.v_pp', 'vrc.v_ff', 'vrc.v_ss'
  ];

  var VRM_BLEND_SHAPE_GROUPS = [
    ['Neutral', 'neutral', []],
    ['Blink', 'blink', [['Blink', 100]]],
    ['Blink_L', 'blink_l', [['Blink_L', 100]]],
    ['Blink_R', 'blink_r', [['Blink_R', 100]]],
    ['A', 'a', [['vrc.v_aa', 100]]],
    ['I', 'i', [['vrc.v_ih', 100]]],
    ['U', 'u', [['vrc.v_ou', 100]]],
    ['E', 'e', [['vrc.v_ih', 65], ['vrc.v_aa', 35]]],
    ['O', 'o', [['vrc.v_oh', 100]]],
    ['Joy', 'joy', [['CheekRaise', 80], ['LipCornerPull', 75], ['LidTighten', 25], ['EarForward', 45]]],
    ['Angry', 'angry', [['BrowLower', 90], ['LidTighten', 70], ['LipTighten', 65], ['NoseWrinkle', 35]]],
    ['Sorrow', 'sorrow', [['BrowInnerRaise', 65], ['LipCornerDepress', 60], ['EarBack', 45], ['ChinRaise', 35]]],
    ['Fun', 'fun', [['LipCornerPull', 65], ['CheekRaise', 55], ['JawOpen', 25]]],
    ['Surprised', 'unknown', [['LidRaise', 85], ['BrowOuterRaise', 80], ['BrowInnerRaise', 70], ['JawOpen', 55]]],
    ['LookUp', 'lookup', [['LidRaise', 25], ['BrowOuterRaise', 15]]],
    ['LookDown', 'lookdown', [['LidTighten', 20]]],
    ['LookLeft', 'lookleft', [['EarSwivel', 15]]],
    ['LookRight', 'lookright', [['EarSwivel', 15]]]
  ];

  // -------------------------------------------------------------------------
  // 3. VRChat Performance Rank & Profile Limits (STANDARDS.md)
  // -------------------------------------------------------------------------
  var RANK_ORDER = ['Excellent', 'Good', 'Medium', 'Poor', 'Very Poor'];
  var VRCHAT_PC_THRESHOLDS = {
    triangles: [32000, 70000, 70000, 70000],
    skinned_meshes: [1, 2, 8, 16],
    basic_meshes: [4, 8, 16, 24],
    materials: [4, 8, 16, 32],
    bones: [75, 150, 256, 400]
  };
  var VRCHAT_MOBILE_THRESHOLDS = {
    triangles: [7500, 10000, 15000, 20000],
    skinned_meshes: [1, 1, 2, 2],
    basic_meshes: [1, 1, 2, 2],
    materials: [1, 1, 2, 4],
    bones: [75, 90, 150, 150]
  };
  var PROFILE_LIMITS = {
    'vrchat-pc': {
      max_skinned_meshes: 2, max_materials: 8, max_triangles: 70000, max_bones: 150,
      max_head_morphs: 64, max_body_morphs: 0, max_file_bytes: 25 * 1024 * 1024,
      require_humanoid_54: true, require_vrm: false
    },
    'vrchat-mobile': {
      max_skinned_meshes: 1, max_materials: 1, max_triangles: 15000, max_bones: 90,
      max_head_morphs: 24, max_body_morphs: 24, max_file_bytes: 10 * 1024 * 1024,
      require_humanoid_54: true, require_vrm: false
    },
    'vrm': {
      max_skinned_meshes: 2, max_materials: 8, max_triangles: 70000, max_bones: 150,
      max_head_morphs: 64, max_body_morphs: 0, max_file_bytes: 25 * 1024 * 1024,
      require_humanoid_54: true, require_vrm: true
    }
  };

  function statRank(val, caps) {
    for (var i = 0; i < caps.length; i++) {
      if (val <= caps[i]) return RANK_ORDER[i];
    }
    return 'Very Poor';
  }

  function predictVRChatRank(stats, platform) {
    var table = platform === 'mobile' ? VRCHAT_MOBILE_THRESHOLDS : VRCHAT_PC_THRESHOLDS;
    var perStat = {};
    var worst = 0;
    Object.keys(table).forEach(function (k) {
      var r = statRank(stats[k] || 0, table[k]);
      perStat[k] = r;
      var idx = RANK_ORDER.indexOf(r);
      if (idx > worst) worst = idx;
    });
    return {
      platform: platform,
      overall: RANK_ORDER[worst],
      per_stat: perStat,
      visible_by_default: platform === 'mobile' ? worst <= 2 : true
    };
  }

  // -------------------------------------------------------------------------
  // 4. Head Morph Target Generator (24 FACS + 12 Visemes + Blinks)
  // -------------------------------------------------------------------------
  function generateHeadMorphTargets(positions, mobile) {
    var n = positions.length / 3;
    if (n === 0) return [];
    var minX = Infinity, minY = Infinity, minZ = Infinity;
    var maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
    for (var i = 0; i < n; i++) {
      var x = positions[i * 3], y = positions[i * 3 + 1], z = positions[i * 3 + 2];
      if (x < minX) minX = x; if (x > maxX) maxX = x;
      if (y < minY) minY = y; if (y > maxY) maxY = y;
      if (z < minZ) minZ = z; if (z > maxZ) maxZ = z;
    }
    var cx = 0.5 * (minX + maxX), cy = 0.5 * (minY + maxY), cz = 0.5 * (minZ + maxZ);
    var ex = Math.max(maxX - minX, 1e-3), ey = Math.max(maxY - minY, 1e-3), ez = Math.max(maxZ - minZ, 1e-3);
    var sc = ((ex + ey + ez) / 3) * 0.045;

    function g(nx, ny, nz, x0, y0, z0, sx, sy, sz) {
      var dx = (nx - x0) / sx, dy = (ny - y0) / sy, dz = (nz - z0) / sz;
      return Math.exp(-0.5 * (dx * dx + dy * dy + dz * dz));
    }
    function sg(nx, ny, nz, x0, y0, z0, sx, sy, sz) {
      return Math.max(g(nx, ny, nz, x0, y0, z0, sx, sy, sz), g(nx, ny, nz, -x0, y0, z0, sx, sy, sz));
    }

    var facs = {};
    var baseNames = FACS_24_TARGETS.concat(['Blink_L', 'Blink_R']);
    baseNames.forEach(function (nm) { facs[nm] = new Float32Array(n * 3); });

    for (var v = 0; v < n; v++) {
      var nx = (positions[v * 3] - cx) / (0.5 * ex);
      var ny = (positions[v * 3 + 1] - cy) / (0.5 * ey);
      var nz = (positions[v * 3 + 2] - cz) / (0.5 * ez);
      var sgn = nx >= 0 ? 1 : -1;

      var mBrowIn = sg(nx, ny, nz, 0.18, 0.30, 0.55, 0.18, 0.14, 0.35);
      var mBrowOut = sg(nx, ny, nz, 0.42, 0.28, 0.45, 0.20, 0.14, 0.35);
      var mBrowAll = Math.max(mBrowIn, mBrowOut);
      var mEyeL = g(nx, ny, nz, 0.30, 0.16, 0.55, 0.18, 0.14, 0.30);
      var mEyeR = g(nx, ny, nz, -0.30, 0.16, 0.55, 0.18, 0.14, 0.30);
      var mEye = Math.max(mEyeL, mEyeR);
      var mUpLid = ny > 0.16 ? mEye : 0;
      var mLoLid = ny <= 0.16 ? mEye : 0;
      var mCheek = sg(nx, ny, nz, 0.42, -0.05, 0.45, 0.24, 0.20, 0.35);
      var mNose = g(nx, ny, nz, 0.0, 0.02, 0.72, 0.22, 0.16, 0.30);
      var mWhisk = sg(nx, ny, nz, 0.24, -0.14, 0.72, 0.20, 0.16, 0.28);
      var mUpLip = g(nx, ny, nz, 0.0, -0.18, 0.72, 0.34, 0.12, 0.32);
      var mLoLip = g(nx, ny, nz, 0.0, -0.32, 0.68, 0.32, 0.14, 0.32);
      var mCorner = sg(nx, ny, nz, 0.32, -0.24, 0.62, 0.18, 0.14, 0.30);
      var mMouth = Math.max(mUpLip, mLoLip);
      var mChin = g(nx, ny, nz, 0.0, -0.45, 0.55, 0.28, 0.18, 0.35);
      var mJaw = (ny < -0.18 && nz > -0.1) ? Math.min(1, Math.max(0, (-ny - 0.18) / 0.55)) : 0;
      var mEar = sg(nx, ny, nz, 0.65, 0.55, -0.05, 0.35, 0.35, 0.40);

      var b = v * 3;
      facs.BrowInnerRaise[b + 1] = mBrowIn * 0.85 * sc; facs.BrowInnerRaise[b + 2] = mBrowIn * 0.15 * sc;
      facs.BrowOuterRaise[b + 1] = mBrowOut * 0.70 * sc; facs.BrowOuterRaise[b + 2] = mBrowOut * 0.10 * sc;
      facs.BrowLower[b] = -mBrowAll * sgn * 0.35 * sc; facs.BrowLower[b + 1] = -mBrowAll * 0.75 * sc; facs.BrowLower[b + 2] = mBrowAll * 0.20 * sc;
      facs.LidRaise[b + 1] = mUpLid * 0.75 * sc; facs.LidRaise[b + 2] = -mUpLid * 0.10 * sc;
      facs.LidTighten[b + 1] = mLoLid * 0.55 * sc; facs.LidTighten[b + 2] = mLoLid * 0.10 * sc;
      facs.CheekRaise[b] = mCheek * sgn * 0.25 * sc; facs.CheekRaise[b + 1] = mCheek * 0.65 * sc; facs.CheekRaise[b + 2] = mCheek * 0.35 * sc;
      facs.Blink[b + 1] = (-mUpLid * 0.85 + mLoLid * 0.35) * sc;
      facs.Blink_L[b + 1] = (ny > 0.16 ? -mEyeL * 0.85 : mEyeL * 0.35) * sc;
      facs.Blink_R[b + 1] = (ny > 0.16 ? -mEyeR * 0.85 : mEyeR * 0.35) * sc;
      facs.NoseWrinkle[b + 1] = mNose * 0.55 * sc; facs.NoseWrinkle[b + 2] = -mNose * 0.20 * sc;
      facs.LipLift[b + 1] = mUpLip * 0.70 * sc; facs.LipLift[b + 2] = mUpLip * 0.25 * sc;
      facs.WhiskerPad[b] = mWhisk * sgn * 0.30 * sc; facs.WhiskerPad[b + 1] = mWhisk * 0.10 * sc; facs.WhiskerPad[b + 2] = mWhisk * 0.65 * sc;
      facs.LipCornerPull[b] = mCorner * sgn * 0.55 * sc; facs.LipCornerPull[b + 1] = mCorner * 0.65 * sc; facs.LipCornerPull[b + 2] = -mCorner * 0.30 * sc;
      facs.LipCornerDepress[b] = -mCorner * sgn * 0.15 * sc; facs.LipCornerDepress[b + 1] = -mCorner * 0.65 * sc; facs.LipCornerDepress[b + 2] = -mCorner * 0.10 * sc;
      facs.LipPucker[b] = -mMouth * sgn * 0.55 * sc; facs.LipPucker[b + 2] = mMouth * 0.75 * sc;
      facs.LipTighten[b + 1] = (-mUpLip * 0.35 + mLoLip * 0.35) * sc; facs.LipTighten[b + 2] = -(mUpLip + mLoLip) * 0.20 * sc;
      facs.LipStretch[b] = mCorner * sgn * 0.75 * sc; facs.LipStretch[b + 2] = -mCorner * 0.25 * sc;
      facs.ChinRaise[b + 1] = mChin * 0.60 * sc; facs.ChinRaise[b + 2] = mChin * 0.35 * sc;
      facs.LowerLipDepress[b + 1] = -mLoLip * 0.70 * sc; facs.LowerLipDepress[b + 2] = mLoLip * 0.20 * sc;
      facs.JawOpen[b + 1] = -mJaw * 1.35 * sc; facs.JawOpen[b + 2] = -mJaw * 0.25 * sc;
      facs.JawShift[b] = mJaw * 0.75 * sc;
      facs.JawProtrude[b + 2] = mJaw * 0.70 * sc;
      facs.EarForward[b + 1] = mEar * 0.25 * sc; facs.EarForward[b + 2] = mEar * 0.95 * sc;
      facs.EarBack[b + 1] = -mEar * 0.20 * sc; facs.EarBack[b + 2] = -mEar * 0.95 * sc;
      facs.EarFlatten[b] = mEar * sgn * 0.45 * sc; facs.EarFlatten[b + 1] = -mEar * 0.85 * sc; facs.EarFlatten[b + 2] = -mEar * 0.65 * sc;
      facs.EarSwivel[b] = mEar * sgn * 0.85 * sc; facs.EarSwivel[b + 1] = -mEar * 0.15 * sc; facs.EarSwivel[b + 2] = -mEar * 0.20 * sc;
    }

    var visemeRecipes = {
      'vrc.v_pp': [['LipTighten', 0.65]],
      'vrc.v_ff': [['JawOpen', 0.12], ['ChinRaise', 0.40], ['LowerLipDepress', 0.25]],
      'vrc.v_th': [['JawOpen', 0.18], ['LipCornerPull', 0.12]],
      'vrc.v_dd': [['JawOpen', 0.22]],
      'vrc.v_kk': [['JawOpen', 0.32]],
      'vrc.v_ss': [['JawOpen', 0.15], ['LipStretch', 0.35]],
      'vrc.v_ch': [['JawOpen', 0.25], ['LipPucker', 0.40], ['LipStretch', 0.15]],
      'vrc.v_rr': [['JawOpen', 0.30], ['LipPucker', 0.28]],
      'vrc.v_aa': [['JawOpen', 0.75], ['LowerLipDepress', 0.20]],
      'vrc.v_ih': [['JawOpen', 0.25], ['LipCornerPull', 0.45], ['LipStretch', 0.22]],
      'vrc.v_oh': [['JawOpen', 0.48], ['LipPucker', 0.55]],
      'vrc.v_ou': [['JawOpen', 0.22], ['LipPucker', 0.85]]
    };
    Object.keys(visemeRecipes).forEach(function (vname) {
      var arr = new Float32Array(n * 3);
      var recipe = visemeRecipes[vname];
      for (var r = 0; r < recipe.length; r++) {
        var src = facs[recipe[r][0]];
        var w = recipe[r][1];
        for (var j = 0; j < arr.length; j++) arr[j] += src[j] * w;
      }
      facs[vname] = arr;
    });

    var list = mobile ? MOBILE_16_MORPH_TARGETS : ALL_HEAD_MORPH_TARGETS;
    return list.map(function (name) { return { name: name, deltas: facs[name] }; });
  }

  // -------------------------------------------------------------------------
  // 5. Mesh Extraction, Consolidation & Mobile Vertex-Clustering Decimation
  // -------------------------------------------------------------------------
  function isHeadMeshObj(mesh) {
    var bn = (mesh.metadata && mesh.metadata.boneName) ? resolveCanonicalBoneName(mesh.metadata.boneName) : '';
    if (bn === 'Head' || bn === 'Jaw' || bn === 'LeftEye' || bn === 'RightEye' || bn === 'Ear_L' || bn === 'Ear_R') {
      return true;
    }
    return /(head|jaw|ear|eye|snout|muzzle|rhinarium|beak|visor|cowl|cheek|tooth|fang|mouth|tongue|brow)/i.test(mesh.name || '');
  }

  function extractBabylonMeshData(mesh, boneIndexMap, fallbackBoneIdx, maxBoneCount) {
    var pos = mesh.getVerticesData('position');
    var idx = mesh.getIndices();
    if (!pos || !idx || !pos.length || !idx.length) return null;
    var n = pos.length / 3;
    var cols = mesh.getVerticesData('color');
    var uvs = mesh.getVerticesData('uv');
    var jIdx = mesh.getVerticesData('matricesIndices');
    var jWgt = mesh.getVerticesData('matricesWeights');

    var mat = mesh.material;
    var dc = (mat && mat.diffuseColor) ? mat.diffuseColor : { r: 0.62, g: 0.58, b: 0.55 };
    var outPos = new Float32Array(n * 3);
    var outCol = new Float32Array(n * 4);
    var outUv = new Float32Array(n * 2);
    var outJ = new Uint16Array(n * 4);
    var outW = new Float32Array(n * 4);

    var bn = (mesh.metadata && mesh.metadata.boneName) ? resolveCanonicalBoneName(mesh.metadata.boneName) : 'Hips';
    var defBone = boneIndexMap[bn] !== undefined ? boneIndexMap[bn] : fallbackBoneIdx;

    var hasValidUvs = false;
    if (uvs && uvs.length >= n * 2) {
      var minU = Infinity, maxU = -Infinity, minV = Infinity, maxV = -Infinity;
      var allFinite = true;
      for (var ui = 0; ui < n; ui++) {
        var uu = uvs[ui * 2], vv = uvs[ui * 2 + 1];
        if (!Number.isFinite(uu) || !Number.isFinite(vv)) { allFinite = false; break; }
        if (uu < minU) minU = uu; if (uu > maxU) maxU = uu;
        if (vv < minV) minV = vv; if (vv > maxV) maxV = vv;
      }
      if (allFinite && ((maxU - minU) > 1e-5 || (maxV - minV) > 1e-5)) {
        hasValidUvs = true;
      }
    }

    var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity, minZ = Infinity, maxZ = -Infinity;
    for (var i = 0; i < n; i++) {
      // Left-handed Babylon -> Right-handed glTF (+Y up, +Z forward): negate X
      var px = pos[i * 3], py = pos[i * 3 + 1], pz = pos[i * 3 + 2];
      var gx = -px, gy = py, gz = pz;
      outPos[i * 3] = gx;
      outPos[i * 3 + 1] = gy;
      outPos[i * 3 + 2] = gz;
      if (gx < minX) minX = gx; if (gx > maxX) maxX = gx;
      if (gy < minY) minY = gy; if (gy > maxY) maxY = gy;
      if (gz < minZ) minZ = gz; if (gz > maxZ) maxZ = gz;

      if (cols && cols.length >= (i + 1) * 4) {
        outCol[i * 4] = cols[i * 4];
        outCol[i * 4 + 1] = cols[i * 4 + 1];
        outCol[i * 4 + 2] = cols[i * 4 + 2];
        outCol[i * 4 + 3] = cols[i * 4 + 3];
      } else {
        outCol[i * 4] = dc.r; outCol[i * 4 + 1] = dc.g; outCol[i * 4 + 2] = dc.b; outCol[i * 4 + 3] = 1.0;
      }

      if (hasValidUvs) {
        var cu = uvs[i * 2], cv = uvs[i * 2 + 1];
        outUv[i * 2] = cu < 0 ? 0 : (cu > 1 ? 1 : cu);
        outUv[i * 2 + 1] = cv < 0 ? 0 : (cv > 1 ? 1 : cv);
      }

      var wSum = 0;
      if (jIdx && jWgt && jWgt.length >= (i + 1) * 4) {
        for (var k = 0; k < 4; k++) {
          var w = jWgt[i * 4 + k];
          if (!Number.isFinite(w) || w < 0) w = 0;
          var ji = Math.max(0, Math.round(jIdx[i * 4 + k] || 0));
          if (maxBoneCount && ji >= maxBoneCount) {
            ji = fallbackBoneIdx;
            w = 0;
          }
          outJ[i * 4 + k] = ji;
          outW[i * 4 + k] = w;
          wSum += w;
        }
      }
      if (wSum <= 1e-5 || !Number.isFinite(wSum)) {
        outJ[i * 4] = defBone; outJ[i * 4 + 1] = 0; outJ[i * 4 + 2] = 0; outJ[i * 4 + 3] = 0;
        outW[i * 4] = 1.0; outW[i * 4 + 1] = 0; outW[i * 4 + 2] = 0; outW[i * 4 + 3] = 0;
      } else {
        var inv = 1.0 / wSum;
        outW[i * 4] *= inv; outW[i * 4 + 1] *= inv; outW[i * 4 + 2] *= inv; outW[i * 4 + 3] *= inv;
      }
    }

    if (!hasValidUvs) {
      // Deterministic single-tile [0, 1] spherical projection fallback for unmapped procedural meshes
      var cx = 0.5 * (minX + maxX);
      var cy = 0.5 * (minY + maxY);
      var cz = 0.5 * (minZ + maxZ);
      for (var si = 0; si < n; si++) {
        var dx = outPos[si * 3] - cx;
        var dy = outPos[si * 3 + 1] - cy;
        var dz = outPos[si * 3 + 2] - cz;
        var rad = Math.hypot(dx, dy, dz);
        if (rad > 1e-8) {
          var su = 0.5 + Math.atan2(dx, dz) / (2.0 * Math.PI);
          var sinLat = Math.max(-1.0, Math.min(1.0, dy / rad));
          var sv = 0.5 - Math.asin(sinLat) / Math.PI;
          outUv[si * 2] = 0.02 + 0.96 * Math.max(0.0, Math.min(1.0, su));
          outUv[si * 2 + 1] = 0.02 + 0.96 * Math.max(0.0, Math.min(1.0, sv));
        } else {
          outUv[si * 2] = 0.5;
          outUv[si * 2 + 1] = 0.5;
        }
      }
    }

    // Flip winding to preserve outward right-handed normals after negating X
    var outIdx = new Uint32Array(idx.length);
    for (var t = 0; t < idx.length; t += 3) {
      outIdx[t] = idx[t];
      outIdx[t + 1] = idx[t + 2];
      outIdx[t + 2] = idx[t + 1];
    }
    return { positions: outPos, indices: outIdx, colors: outCol, uvs: outUv, joints: outJ, weights: outW };
  }

  function mergeExtractedParts(parts) {
    var totalV = 0, totalI = 0;
    for (var i = 0; i < parts.length; i++) {
      totalV += parts[i].positions.length / 3;
      totalI += parts[i].indices.length;
    }
    var positions = new Float32Array(totalV * 3);
    var colors = new Float32Array(totalV * 4);
    var uvs = new Float32Array(totalV * 2);
    var joints = new Uint16Array(totalV * 4);
    var weights = new Float32Array(totalV * 4);
    var indices = new Uint32Array(totalI);
    var vOff = 0, iOff = 0;
    for (var p = 0; p < parts.length; p++) {
      var part = parts[p];
      var nv = part.positions.length / 3;
      positions.set(part.positions, vOff * 3);
      colors.set(part.colors, vOff * 4);
      uvs.set(part.uvs, vOff * 2);
      joints.set(part.joints, vOff * 4);
      weights.set(part.weights, vOff * 4);
      for (var k = 0; k < part.indices.length; k++) {
        indices[iOff + k] = part.indices[k] + vOff;
      }
      vOff += nv;
      iOff += part.indices.length;
    }
    return { positions: positions, indices: indices, colors: colors, uvs: uvs, joints: joints, weights: weights };
  }

  function decimateMergedMesh(mesh, morphs, targetTris) {
    var nTris = mesh.indices.length / 3;
    if (nTris <= targetTris) return { mesh: mesh, morphs: morphs };

    var pos = mesh.positions;
    var nV = pos.length / 3;
    var minX = Infinity, minY = Infinity, minZ = Infinity;
    var maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
    for (var i = 0; i < nV; i++) {
      var x = pos[i * 3], y = pos[i * 3 + 1], z = pos[i * 3 + 2];
      if (x < minX) minX = x; if (x > maxX) maxX = x;
      if (y < minY) minY = y; if (y > maxY) maxY = y;
      if (z < minZ) minZ = z; if (z > maxZ) maxZ = z;
    }
    var maxSpan = Math.max(maxX - minX, maxY - minY, maxZ - minZ, 1e-4);

    function clusterAt(divs) {
      var cell = maxSpan / divs;
      var invMap = new Int32Array(nV);
      var keyToId = new Map();
      var seedVerts = [];
      for (var v = 0; v < nV; v++) {
        var gx = Math.floor((pos[v * 3] - minX) / cell);
        var gy = Math.floor((pos[v * 3 + 1] - minY) / cell);
        var gz = Math.floor((pos[v * 3 + 2] - minZ) / cell);
        var key = gx + ',' + gy + ',' + gz;
        var cid = keyToId.get(key);
        if (cid === undefined) {
          cid = seedVerts.length;
          keyToId.set(key, cid);
          seedVerts.push(v);
        }
        invMap[v] = cid;
      }
      var kept = [];
      var seenTri = new Set();
      for (var t = 0; t < mesh.indices.length; t += 3) {
        var a = invMap[mesh.indices[t]];
        var b = invMap[mesh.indices[t + 1]];
        var c = invMap[mesh.indices[t + 2]];
        if (a === b || b === c || c === a) continue;
        var s0 = a < b ? (a < c ? a : c) : (b < c ? b : c);
        var s2 = a > b ? (a > c ? a : c) : (b > c ? b : c);
        var s1 = a + b + c - s0 - s2;
        var tk = s0 + ':' + s1 + ':' + s2;
        if (seenTri.has(tk)) continue;
        seenTri.add(tk);
        kept.push(a, b, c);
      }
      return { invMap: invMap, seedVerts: seedVerts, kept: kept, triCount: kept.length / 3 };
    }

    var lo = 16, hi = 240, best = null;
    for (var iter = 0; iter < 12; iter++) {
      var mid = 0.5 * (lo + hi);
      var res = clusterAt(mid);
      if (res.triCount <= targetTris) {
        best = res;
        lo = mid;
      } else {
        hi = mid;
      }
    }
    if (!best) best = clusterAt(lo);

    var nv = best.seedVerts.length;
    var counts = new Float32Array(nv);
    var newPos = new Float32Array(nv * 3);
    var newCol = new Float32Array(nv * 4);
    var newUv = new Float32Array(nv * 2);
    for (var v2 = 0; v2 < nV; v2++) {
      var cid2 = best.invMap[v2];
      counts[cid2] += 1;
      newPos[cid2 * 3] += pos[v2 * 3]; newPos[cid2 * 3 + 1] += pos[v2 * 3 + 1]; newPos[cid2 * 3 + 2] += pos[v2 * 3 + 2];
      newCol[cid2 * 4] += mesh.colors[v2 * 4]; newCol[cid2 * 4 + 1] += mesh.colors[v2 * 4 + 1];
      newCol[cid2 * 4 + 2] += mesh.colors[v2 * 4 + 2]; newCol[cid2 * 4 + 3] += mesh.colors[v2 * 4 + 3];
      newUv[cid2 * 2] += mesh.uvs[v2 * 2]; newUv[cid2 * 2 + 1] += mesh.uvs[v2 * 2 + 1];
    }
    var newJ = new Uint16Array(nv * 4);
    var newW = new Float32Array(nv * 4);
    for (var c2 = 0; c2 < nv; c2++) {
      var invC = 1.0 / Math.max(counts[c2], 1);
      newPos[c2 * 3] *= invC; newPos[c2 * 3 + 1] *= invC; newPos[c2 * 3 + 2] *= invC;
      newCol[c2 * 4] *= invC; newCol[c2 * 4 + 1] *= invC; newCol[c2 * 4 + 2] *= invC; newCol[c2 * 4 + 3] *= invC;
      newUv[c2 * 2] *= invC; newUv[c2 * 2 + 1] *= invC;
      var sv = best.seedVerts[c2];
      for (var k = 0; k < 4; k++) {
        newJ[c2 * 4 + k] = mesh.joints[sv * 4 + k];
        newW[c2 * 4 + k] = mesh.weights[sv * 4 + k];
      }
    }
    var newMorphs = (morphs || []).map(function (m) {
      var outD = new Float32Array(nv * 3);
      for (var v3 = 0; v3 < nV; v3++) {
        var cid3 = best.invMap[v3];
        outD[cid3 * 3] += m.deltas[v3 * 3];
        outD[cid3 * 3 + 1] += m.deltas[v3 * 3 + 1];
        outD[cid3 * 3 + 2] += m.deltas[v3 * 3 + 2];
      }
      for (var c3 = 0; c3 < nv; c3++) {
        var ic = 1.0 / Math.max(counts[c3], 1);
        outD[c3 * 3] *= ic; outD[c3 * 3 + 1] *= ic; outD[c3 * 3 + 2] *= ic;
      }
      return { name: m.name, deltas: outD };
    });

    return {
      mesh: {
        positions: newPos,
        indices: new Uint32Array(best.kept),
        colors: newCol,
        uvs: newUv,
        joints: newJ,
        weights: newW
      },
      morphs: newMorphs
    };
  }

  function computeNormals(pos, idx) {
    var nV = pos.length / 3;
    var nrm = new Float32Array(nV * 3);
    for (var t = 0; t < idx.length; t += 3) {
      var i0 = idx[t] * 3, i1 = idx[t + 1] * 3, i2 = idx[t + 2] * 3;
      var e1x = pos[i1] - pos[i0], e1y = pos[i1 + 1] - pos[i0 + 1], e1z = pos[i1 + 2] - pos[i0 + 2];
      var e2x = pos[i2] - pos[i0], e2y = pos[i2 + 1] - pos[i0 + 1], e2z = pos[i2 + 2] - pos[i0 + 2];
      var nx = e1y * e2z - e1z * e2y;
      var ny = e1z * e2x - e1x * e2z;
      var nz = e1x * e2y - e1y * e2x;
      nrm[i0] += nx; nrm[i0 + 1] += ny; nrm[i0 + 2] += nz;
      nrm[i1] += nx; nrm[i1 + 1] += ny; nrm[i1 + 2] += nz;
      nrm[i2] += nx; nrm[i2 + 1] += ny; nrm[i2 + 2] += nz;
    }
    for (var v = 0; v < nV; v++) {
      var x = nrm[v * 3], y = nrm[v * 3 + 1], z = nrm[v * 3 + 2];
      var len = Math.sqrt(x * x + y * y + z * z);
      if (len > 1e-12) {
        nrm[v * 3] = x / len; nrm[v * 3 + 1] = y / len; nrm[v * 3 + 2] = z / len;
      } else {
        nrm[v * 3] = 0; nrm[v * 3 + 1] = 1; nrm[v * 3 + 2] = 0;
      }
    }
    return nrm;
  }

  function computeTangents(pos, nrm, uvs, idx) {
    var nV = pos.length / 3;
    var tan1 = new Float64Array(nV * 3);
    var tan2 = new Float64Array(nV * 3);
    for (var t = 0; t < idx.length; t += 3) {
      var v0 = idx[t], v1 = idx[t + 1], v2 = idx[t + 2];
      var p0 = v0 * 3, p1 = v1 * 3, p2 = v2 * 3;
      var e1x = pos[p1] - pos[p0], e1y = pos[p1 + 1] - pos[p0 + 1], e1z = pos[p1 + 2] - pos[p0 + 2];
      var e2x = pos[p2] - pos[p0], e2y = pos[p2 + 1] - pos[p0 + 1], e2z = pos[p2 + 2] - pos[p0 + 2];
      var u0 = uvs[v0 * 2], w0 = uvs[v0 * 2 + 1];
      var du1 = uvs[v1 * 2] - u0, dv1 = uvs[v1 * 2 + 1] - w0;
      var du2 = uvs[v2 * 2] - u0, dv2 = uvs[v2 * 2 + 1] - w0;
      var det = du1 * dv2 - du2 * dv1;
      if (Math.abs(det) <= 1e-12) continue;
      var invDet = 1.0 / det;
      var sx = (dv2 * e1x - dv1 * e2x) * invDet;
      var sy = (dv2 * e1y - dv1 * e2y) * invDet;
      var sz = (dv2 * e1z - dv1 * e2z) * invDet;
      var tx = (du1 * e2x - du2 * e1x) * invDet;
      var ty = (du1 * e2y - du2 * e1y) * invDet;
      var tz = (du1 * e2z - du2 * e1z) * invDet;
      tan1[p0] += sx; tan1[p0 + 1] += sy; tan1[p0 + 2] += sz;
      tan1[p1] += sx; tan1[p1 + 1] += sy; tan1[p1 + 2] += sz;
      tan1[p2] += sx; tan1[p2 + 1] += sy; tan1[p2 + 2] += sz;
      tan2[p0] += tx; tan2[p0 + 1] += ty; tan2[p0 + 2] += tz;
      tan2[p1] += tx; tan2[p1 + 1] += ty; tan2[p1 + 2] += tz;
      tan2[p2] += tx; tan2[p2 + 1] += ty; tan2[p2 + 2] += tz;
    }
    var out = new Float32Array(nV * 4);
    for (var v = 0; v < nV; v++) {
      var o3 = v * 3;
      var nx = nrm[o3], ny = nrm[o3 + 1], nz = nrm[o3 + 2];
      var nLen = Math.hypot(nx, ny, nz);
      if (nLen > 1e-12) {
        nx /= nLen; ny /= nLen; nz /= nLen;
      } else {
        nx = 0; ny = 1; nz = 0;
      }
      var t1x = tan1[o3], t1y = tan1[o3 + 1], t1z = tan1[o3 + 2];
      var dotNT = nx * t1x + ny * t1y + nz * t1z;
      var ox = t1x - nx * dotNT;
      var oy = t1y - ny * dotNT;
      var oz = t1z - nz * dotNT;
      var tLen = Math.hypot(ox, oy, oz);
      var ux, uy, uz, handed;
      if (tLen > 1e-8) {
        ux = ox / tLen; uy = oy / tLen; uz = oz / tLen;
        var cx = ny * uz - nz * uy;
        var cy = nz * ux - nx * uz;
        var cz = nx * uy - ny * ux;
        var dotCT = cx * tan2[o3] + cy * tan2[o3 + 1] + cz * tan2[o3 + 2];
        handed = dotCT < 0.0 ? -1.0 : 1.0;
      } else {
        var rx = Math.abs(nx) < 0.9 ? 1.0 : 0.0;
        var ry = 0.0;
        var rz = Math.abs(nx) < 0.9 ? 0.0 : 1.0;
        var fx = ny * rz - nz * ry;
        var fy = nz * rx - nx * rz;
        var fz = nx * ry - ny * rx;
        var fLen = Math.max(Math.hypot(fx, fy, fz), 1e-12);
        ux = fx / fLen; uy = fy / fLen; uz = fz / fLen;
        handed = 1.0;
      }
      var o4 = v * 4;
      out[o4] = ux; out[o4 + 1] = uy; out[o4 + 2] = uz; out[o4 + 3] = handed;
    }
    return out;
  }

  // -------------------------------------------------------------------------
  // 6. GLB / VRM 0.x Binary Compiler
  // -------------------------------------------------------------------------
  function computeMinMaxVec3(arr) {
    var min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
    for (var i = 0; i < arr.length; i += 3) {
      for (var c = 0; c < 3; c++) {
        var v = arr[i + c];
        if (v < min[c]) min[c] = v;
        if (v > max[c]) max[c] = v;
      }
    }
    return { min: min, max: max };
  }

  function compileAvatarBinary(meshes, rigNodes, boneHierarchy, options) {
    options = options || {};
    var profile = options.profile || 'vrchat-pc';
    var title = options.title || 'AnthroForge Avatar';
    var includeAdultRig = Boolean(options.includeAdultRig);
    var baseHierarchy = boneHierarchy || CANONICAL_BONE_HIERARCHY;
    var hierarchy = includeAdultRig
      ? baseHierarchy
      : baseHierarchy.filter(function (b) { return !GENITAL_BONE_SET.has(b.name); });
    var boneIndexMap = {};
    hierarchy.forEach(function (b, idx) { boneIndexMap[b.name] = idx; });

    // 1. Compute canonical right-handed joint world & local positions + IBMs
    var worldPos = {};
    hierarchy.forEach(function (b) {
      var node = rigNodes && rigNodes[b.name];
      if (node && typeof node.computeWorldMatrix === 'function') {
        node.computeWorldMatrix(true);
        var wp = node.getAbsolutePosition();
        worldPos[b.name] = [-wp.x, wp.y, wp.z];
      } else {
        var p = b.parent && worldPos[b.parent] ? worldPos[b.parent] : [0, 0, 0];
        worldPos[b.name] = [p[0] - b.pos[0], p[1] + b.pos[1], p[2] + b.pos[2]];
      }
    });

    var nodes = [];
    var jointNodeIdx = {};
    var ibms = new Float32Array(hierarchy.length * 16);
    hierarchy.forEach(function (b, idx) {
      var wp = worldPos[b.name];
      var pp = b.parent && worldPos[b.parent] ? worldPos[b.parent] : [0, 0, 0];
      var lp = b.parent ? [wp[0] - pp[0], wp[1] - pp[1], wp[2] - pp[2]] : wp.slice();
      var nIdx = nodes.length;
      jointNodeIdx[b.name] = nIdx;
      nodes.push({ name: b.name, translation: lp });
      // Column-major 4x4 IBM (translation -wp)
      var o = idx * 16;
      ibms[o] = 1; ibms[o + 5] = 1; ibms[o + 10] = 1; ibms[o + 15] = 1;
      ibms[o + 12] = -wp[0]; ibms[o + 13] = -wp[1]; ibms[o + 14] = -wp[2];
    });
    hierarchy.forEach(function (b) {
      if (b.parent && jointNodeIdx[b.parent] !== undefined) {
        var pn = nodes[jointNodeIdx[b.parent]];
        pn.children = pn.children || [];
        pn.children.push(jointNodeIdx[b.name]);
      }
    });

    // 2. Partition & consolidate live Babylon meshes
    var headParts = [], bodyParts = [];
    var fallbackIdx = boneIndexMap.Hips !== undefined ? boneIndexMap.Hips : 0;
    for (var m = 0; m < meshes.length; m++) {
      var ex = extractBabylonMeshData(meshes[m], boneIndexMap, fallbackIdx, hierarchy.length);
      if (!ex) continue;
      if (isHeadMeshObj(meshes[m])) headParts.push(ex);
      else bodyParts.push(ex);
    }

    var entries = [];
    var materials = [];
    if (profile === 'vrchat-mobile') {
      var allParts = bodyParts.concat(headParts);
      var bodyVertCount = bodyParts.reduce(function (acc, p) { return acc + p.positions.length / 3; }, 0);
      var single = mergeExtractedParts(allParts);
      var headMergedTmp = headParts.length ? mergeExtractedParts(headParts) : null;
      var rawMorphs = headMergedTmp
        ? generateHeadMorphTargets(headMergedTmp.positions, true).map(function (mt) {
          var full = new Float32Array(single.positions.length);
          full.set(mt.deltas, bodyVertCount * 3);
          return { name: mt.name, deltas: full };
        })
        : generateHeadMorphTargets(single.positions, true);
      var dec = decimateMergedMesh(single, rawMorphs, 13500);
      entries.push({ name: 'Avatar_Mobile', mesh: dec.mesh, morphs: dec.morphs, materialIndex: 0, isHead: true });
      materials.push({
        name: 'Avatar_Mobile_Atlas',
        pbrMetallicRoughness: { baseColorFactor: [1, 1, 1, 1], metallicFactor: 0.0, roughnessFactor: 0.85 },
        doubleSided: false
      });
    } else {
      if (bodyParts.length) {
        entries.push({
          name: 'Body',
          mesh: mergeExtractedParts(bodyParts),
          morphs: [],
          materialIndex: 0,
          isHead: false
        });
        materials.push({
          name: 'Avatar_Body_Mat',
          pbrMetallicRoughness: { baseColorFactor: [1, 1, 1, 1], metallicFactor: 0.0, roughnessFactor: 0.85 },
          doubleSided: false
        });
      }
      if (headParts.length) {
        var hm = mergeExtractedParts(headParts);
        entries.push({
          name: 'Head',
          mesh: hm,
          morphs: generateHeadMorphTargets(hm.positions, false),
          materialIndex: materials.length,
          isHead: true
        });
        materials.push({
          name: 'Avatar_Head_Mat',
          pbrMetallicRoughness: { baseColorFactor: [1, 1, 1, 1], metallicFactor: 0.0, roughnessFactor: 0.82 },
          doubleSided: false
        });
      }
    }

    // 3. Pack binary buffer views & accessors
    var binChunks = [];
    var bufferViews = [];
    var accessors = [];
    var byteOffset = 0;

    function pushTyped(typedArr, target) {
      var bytes = new Uint8Array(typedArr.buffer, typedArr.byteOffset, typedArr.byteLength);
      var pad = (4 - (bytes.byteLength % 4)) % 4;
      var padded = new Uint8Array(bytes.byteLength + pad);
      padded.set(bytes);
      var bvIdx = bufferViews.length;
      var bv = { buffer: 0, byteOffset: byteOffset, byteLength: bytes.byteLength };
      if (target) bv.target = target;
      bufferViews.push(bv);
      binChunks.push(padded);
      byteOffset += padded.byteLength;
      return bvIdx;
    }

    var bvIbm = pushTyped(ibms, 0);
    var accIbm = accessors.length;
    accessors.push({ bufferView: bvIbm, componentType: 5126, count: hierarchy.length, type: 'MAT4' });

    var skins = [{
      name: 'AnthroForgeHumanoidRig',
      inverseBindMatrices: accIbm,
      skeleton: jointNodeIdx.Root,
      joints: hierarchy.map(function (b) { return jointNodeIdx[b.name]; })
    }];

    var gltfMeshes = [];
    var sceneRoots = [jointNodeIdx.Root];
    var headMeshIdx = null;
    var headMorphIndexMap = {};

    entries.forEach(function (ent) {
      var md = ent.mesh;
      var nrm = computeNormals(md.positions, md.indices);
      var tan = computeTangents(md.positions, nrm, md.uvs, md.indices);
      var nV = md.positions.length / 3;
      var mm = computeMinMaxVec3(md.positions);

      var bvPos = pushTyped(md.positions, 34962);
      var bvNrm = pushTyped(nrm, 34962);
      var bvUv = pushTyped(md.uvs, 34962);
      var bvTan = pushTyped(tan, 34962);
      var bvCol = pushTyped(md.colors, 34962);
      var bvJ = pushTyped(md.joints, 34962);
      var bvW = pushTyped(md.weights, 34962);
      var bvIdx = pushTyped(md.indices, 34963);

      var accPos = accessors.length;
      accessors.push({ bufferView: bvPos, componentType: 5126, count: nV, type: 'VEC3', min: mm.min, max: mm.max });
      var accNrm = accessors.length;
      accessors.push({ bufferView: bvNrm, componentType: 5126, count: nV, type: 'VEC3' });
      var accUv = accessors.length;
      accessors.push({ bufferView: bvUv, componentType: 5126, count: nV, type: 'VEC2' });
      var accTan = accessors.length;
      accessors.push({ bufferView: bvTan, componentType: 5126, count: nV, type: 'VEC4' });
      var accCol = accessors.length;
      accessors.push({ bufferView: bvCol, componentType: 5126, count: nV, type: 'VEC4' });
      var accJ = accessors.length;
      accessors.push({ bufferView: bvJ, componentType: 5123, count: nV, type: 'VEC4' });
      var accW = accessors.length;
      accessors.push({ bufferView: bvW, componentType: 5126, count: nV, type: 'VEC4' });
      var accIdx = accessors.length;
      accessors.push({ bufferView: bvIdx, componentType: 5125, count: md.indices.length, type: 'SCALAR' });

      var prim = {
        attributes: {
          POSITION: accPos, NORMAL: accNrm, TEXCOORD_0: accUv, TANGENT: accTan,
          COLOR_0: accCol, JOINTS_0: accJ, WEIGHTS_0: accW
        },
        indices: accIdx,
        mode: 4,
        material: ent.materialIndex
      };

      var meshObj = { name: ent.name, primitives: [prim] };
      if (ent.morphs && ent.morphs.length) {
        var targets = [], tNames = [];
        for (var ti = 0; ti < ent.morphs.length; ti++) {
          var mt = ent.morphs[ti];
          var tmm = computeMinMaxVec3(mt.deltas);
          var bvT = pushTyped(mt.deltas, 34962);
          var accT = accessors.length;
          accessors.push({ bufferView: bvT, componentType: 5126, count: nV, type: 'VEC3', min: tmm.min, max: tmm.max });
          targets.push({ POSITION: accT });
          tNames.push(mt.name);
          if (ent.isHead) headMorphIndexMap[mt.name] = ti;
        }
        prim.targets = targets;
        meshObj.weights = ent.morphs.map(function () { return 0; });
        meshObj.extras = { targetNames: tNames };
      }

      var mIdx = gltfMeshes.length;
      gltfMeshes.push(meshObj);
      if (ent.isHead) headMeshIdx = mIdx;

      var meshNodeIdx = nodes.length;
      nodes.push({ name: ent.name, mesh: mIdx, skin: 0 });
      sceneRoots.push(meshNodeIdx);
    });

    var gltf = {
      asset: { version: '2.0', generator: 'AnthroForge Unified Avatar Pipeline (' + profile + ')' },
      scene: 0,
      scenes: [{ nodes: sceneRoots }],
      nodes: nodes,
      meshes: gltfMeshes,
      skins: skins,
      materials: materials,
      buffers: [{ byteLength: byteOffset }],
      bufferViews: bufferViews,
      accessors: accessors
    };

    if (profile === 'vrm') {
      var humanBones = HUMANOID_54_SPEC.map(function (s) {
        return { bone: s[1], node: jointNodeIdx[s[0]], useDefaultValues: true };
      });
      var blendGroups = VRM_BLEND_SHAPE_GROUPS.map(function (g) {
        var binds = [];
        if (headMeshIdx !== null) {
          g[2].forEach(function (pair) {
            if (headMorphIndexMap[pair[0]] !== undefined) {
              binds.push({ mesh: headMeshIdx, index: headMorphIndexMap[pair[0]], weight: pair[1] });
            }
          });
        }
        return { name: g[0], presetName: g[1], binds: binds, materialValues: [], isBinary: false };
      });
      var springGroups = [];
      if (jointNodeIdx.Ear_L !== undefined) {
        springGroups.push({
          comment: 'Left Ear SpringBone', stiffiness: 1.2, gravityPower: 0.15,
          gravityDir: { x: 0, y: -1, z: 0 }, dragForce: 0.45, center: -1, hitRadius: 0.03,
          bones: [jointNodeIdx.Ear_L], colliderGroups: [0]
        });
      }
      if (jointNodeIdx.Ear_R !== undefined) {
        springGroups.push({
          comment: 'Right Ear SpringBone', stiffiness: 1.2, gravityPower: 0.15,
          gravityDir: { x: 0, y: -1, z: 0 }, dragForce: 0.45, center: -1, hitRadius: 0.03,
          bones: [jointNodeIdx.Ear_R], colliderGroups: [0]
        });
      }
      if (jointNodeIdx.Tail_1 !== undefined) {
        var tBones = ['Tail_1', 'Tail_2', 'Tail_3'].filter(function (k) { return jointNodeIdx[k] !== undefined; }).map(function (k) { return jointNodeIdx[k]; });
        springGroups.push({
          comment: 'Tail SpringBone Chain', stiffiness: 0.85, gravityPower: 0.25,
          gravityDir: { x: 0, y: -1, z: 0 }, dragForce: 0.40, center: -1, hitRadius: 0.04,
          bones: tBones, colliderGroups: [1]
        });
      }
      gltf.extensionsUsed = ['VRM'];
      gltf.extensions = {
        VRM: {
          exporterVersion: 'AnthroForge-Unified-1.0',
          specVersion: '0.0',
          meta: {
            title: title, version: '1.0', author: 'AnthroForge Creator',
            contactInformation: '', reference: '', allowedUserName: 'Everyone',
            violentUssageName: 'Disallow', sexualUssageName: 'Disallow',
            commercialUssageName: 'Allow', licenseName: 'Other'
          },
          humanoid: {
            humanBones: humanBones, armStretch: 0.05, legStretch: 0.05,
            upperArmTwist: 0.5, lowerArmTwist: 0.5, upperLegTwist: 0.5, lowerLegTwist: 0.5,
            feetSpacing: 0.0, hasTranslationDoF: false
          },
          firstPerson: {
            firstPersonBone: jointNodeIdx.Head,
            firstPersonBoneOffset: { x: 0, y: 0.06, z: 0 },
            meshAnnotations: [],
            lookAtTypeName: 'Bone',
            lookAtHorizontalInner: { curve: [0, 0, 0, 1, 1, 1, 1, 0], xRange: 90, yRange: 10 },
            lookAtHorizontalOuter: { curve: [0, 0, 0, 1, 1, 1, 1, 0], xRange: 90, yRange: 12 },
            lookAtVerticalDown: { curve: [0, 0, 0, 1, 1, 1, 1, 0], xRange: 90, yRange: 8 },
            lookAtVerticalUp: { curve: [0, 0, 0, 1, 1, 1, 1, 0], xRange: 90, yRange: 10 }
          },
          blendShapeMaster: { blendShapeGroups: blendGroups },
          secondaryAnimation: {
            boneGroups: springGroups,
            colliderGroups: [
              { node: jointNodeIdx.Head, colliders: [{ offset: { x: 0, y: 0.03, z: 0 }, radius: 0.11 }] },
              { node: jointNodeIdx.Chest, colliders: [{ offset: { x: 0, y: 0.05, z: 0 }, radius: 0.15 }] }
            ]
          },
          materialProperties: materials.map(function (mat) {
            return {
              name: mat.name, shader: 'VRM/MToon', renderQueue: 2000,
              floatProperties: { _Cutoff: 0.5, _BumpScale: 1.0, _ShadeShift: 0.0, _ShadeToony: 0.65 },
              vectorProperties: { _Color: [1, 1, 1, 1] },
              textureProperties: {}, keywordMap: {}, tagMap: { RenderType: 'Opaque' }
            };
          })
        }
      };
    }

    // 4. Assemble GLB/VRM container
    var enc = new TextEncoder();
    var jsonRaw = enc.encode(JSON.stringify(gltf));
    var jsonPad = (4 - (jsonRaw.byteLength % 4)) % 4;
    var jsonLen = jsonRaw.byteLength + jsonPad;
    var totalLen = 12 + 8 + jsonLen + 8 + byteOffset;
    var out = new ArrayBuffer(totalLen);
    var dv = new DataView(out);
    var u8 = new Uint8Array(out);
    dv.setUint32(0, 0x46546C67, true); // 'glTF'
    dv.setUint32(4, 2, true);
    dv.setUint32(8, totalLen, true);
    dv.setUint32(12, jsonLen, true);
    dv.setUint32(16, 0x4E4F534A, true); // 'JSON'
    u8.set(jsonRaw, 20);
    for (var jp = 0; jp < jsonPad; jp++) u8[20 + jsonRaw.byteLength + jp] = 0x20;
    var binHdr = 20 + jsonLen;
    dv.setUint32(binHdr, byteOffset, true);
    dv.setUint32(binHdr + 4, 0x004E4942, true); // 'BIN\0'
    var cursor = binHdr + 8;
    for (var ci = 0; ci < binChunks.length; ci++) {
      u8.set(binChunks[ci], cursor);
      cursor += binChunks[ci].byteLength;
    }

    var report = validateExportBinary(out, profile, { includeAdultRig: includeAdultRig });
    var ext = profile === 'vrm' ? '.vrm' : '.glb';
    return {
      buffer: out,
      filename: 'anthroforge_' + profile.replace('-', '_') + ext,
      mimeType: 'model/gltf-binary',
      report: report
    };
  }

  // -------------------------------------------------------------------------
  // 7. Automated Export Gate & Binary Validator
  // -------------------------------------------------------------------------
  function validateExportBinary(arrayBuffer, profile, options) {
    profile = profile || 'vrchat-pc';
    options = options || {};
    var includeAdultRig = Boolean(options.includeAdultRig);
    var blocking = [];
    if (!arrayBuffer || arrayBuffer.byteLength < 28) {
      return { profile: profile, passed: false, blocked: true, blocking_errors: ['Invalid binary length'], stats: {} };
    }
    var dv = new DataView(arrayBuffer);
    if (dv.getUint32(0, true) !== 0x46546C67 || dv.getUint32(4, true) !== 2) {
      return { profile: profile, passed: false, blocked: true, blocking_errors: ['Bad GLB/VRM header magic or version'], stats: {} };
    }
    var jsonLen = dv.getUint32(12, true);
    var gltf = JSON.parse(new TextDecoder().decode(new Uint8Array(arrayBuffer, 20, jsonLen)));
    var binStart = 20 + jsonLen + 8;

    var nodes = gltf.nodes || [];
    var meshes = gltf.meshes || [];
    var skins = gltf.skins || [];
    var materials = gltf.materials || [];
    var accessors = gltf.accessors || [];
    var views = gltf.bufferViews || [];

    var skinnedMeshes = 0, basicMeshes = 0, totalTris = 0;
    var nonfiniteVerts = 0, droppedSkin = 0, unnormSkin = 0;
    var missingUvs = 0, nonfiniteUvs = 0, outOfRangeUvs = 0, degenerateUvPrims = 0;
    var missingTangents = 0, invalidTangents = 0;
    var headMorphs = 0, bodyMorphs = 0, totalMorphs = 0;

    function readFloat32(accIdx) {
      var acc = accessors[accIdx], bv = views[acc.bufferView];
      var dim = acc.type === 'VEC4' ? 4 : (acc.type === 'VEC3' ? 3 : (acc.type === 'VEC2' ? 2 : 1));
      var off = binStart + (bv.byteOffset || 0) + (acc.byteOffset || 0);
      return new Float32Array(arrayBuffer, off, acc.count * dim);
    }

    nodes.forEach(function (node) {
      if (node.mesh === undefined) return;
      var m = meshes[node.mesh];
      var mName = String(m.name || node.name || '').toLowerCase();
      var isSkinned = node.skin !== undefined;
      if (isSkinned) skinnedMeshes++; else basicMeshes++;
      (m.primitives || []).forEach(function (pr) {
        var attrs = pr.attributes || {};
        if (pr.indices !== undefined) totalTris += Math.floor(accessors[pr.indices].count / 3);
        else if (attrs.POSITION !== undefined) totalTris += Math.floor(accessors[attrs.POSITION].count / 3);
        if (attrs.POSITION !== undefined) {
          var pArr = readFloat32(attrs.POSITION);
          for (var i = 0; i < pArr.length; i += 3) {
            if (!Number.isFinite(pArr[i]) || !Number.isFinite(pArr[i + 1]) || !Number.isFinite(pArr[i + 2])) nonfiniteVerts++;
          }
        }
        if (attrs.TEXCOORD_0 === undefined) {
          missingUvs++;
        } else {
          var uvArr = readFloat32(attrs.TEXCOORD_0);
          var minU = Infinity, maxU = -Infinity, minV = Infinity, maxV = -Infinity;
          var uvAllFinite = true;
          for (var ui = 0; ui < uvArr.length; ui += 2) {
            var uu = uvArr[ui], vv = uvArr[ui + 1];
            if (!Number.isFinite(uu) || !Number.isFinite(vv)) {
              nonfiniteUvs++;
              uvAllFinite = false;
            } else {
              if (uu < -1e-4 || uu > 1.0001 || vv < -1e-4 || vv > 1.0001) outOfRangeUvs++;
              if (uu < minU) minU = uu; if (uu > maxU) maxU = uu;
              if (vv < minV) minV = vv; if (vv > maxV) maxV = vv;
            }
          }
          if (uvAllFinite && uvArr.length >= 6 && (maxU - minU) <= 1e-5 && (maxV - minV) <= 1e-5) {
            degenerateUvPrims++;
          }
        }
        if (attrs.TANGENT === undefined) {
          missingTangents++;
        } else {
          var tArr = readFloat32(attrs.TANGENT);
          for (var ti = 0; ti < tArr.length; ti += 4) {
            var tx = tArr[ti], ty = tArr[ti + 1], tz = tArr[ti + 2], tw = tArr[ti + 3];
            if (!Number.isFinite(tx) || !Number.isFinite(ty) || !Number.isFinite(tz) || !Number.isFinite(tw)) {
              invalidTangents++;
            } else {
              var tLen = Math.hypot(tx, ty, tz);
              if (Math.abs(tLen - 1.0) > 0.02 || Math.abs(Math.abs(tw) - 1.0) > 0.02) {
                invalidTangents++;
              }
            }
          }
        }
        if (isSkinned) {
          if (attrs.JOINTS_0 === undefined || attrs.WEIGHTS_0 === undefined) {
            droppedSkin += (attrs.POSITION !== undefined ? accessors[attrs.POSITION].count : 1);
          } else {
            var wArr = readFloat32(attrs.WEIGHTS_0);
            for (var j = 0; j < wArr.length; j += 4) {
              var s = wArr[j] + wArr[j + 1] + wArr[j + 2] + wArr[j + 3];
              if (!Number.isFinite(s) || s <= 1e-4) droppedSkin++;
              else if (Math.abs(s - 1.0) > 1e-2) unnormSkin++;
            }
          }
        }
        var nt = (pr.targets || []).length;
        totalMorphs += nt;
        if (mName.indexOf('body') !== -1 && mName.indexOf('head') === -1 && mName.indexOf('mobile') === -1) bodyMorphs += nt;
        else headMorphs += nt;
      });
    });

    var jointNames = skins.length ? (skins[0].joints || []).map(function (ji) { return String((nodes[ji] && nodes[ji].name) || ''); }) : [];
    var jointSet = new Set(jointNames);
    var prefixed = jointNames.filter(function (n) { return n.indexOf('bone_') === 0; });
    var leakedGenital = nodes
      .map(function (n) { return String((n && n.name) || ''); })
      .filter(function (n) { return GENITAL_BONE_SET.has(n) || GENITAL_BONE_SET.has(n.replace(/^bone_/, '')); });
    var missingHumanoid = HUMANOID_54_BONES.filter(function (b) { return !jointSet.has(b); });

    var vrmExt = gltf.extensions && gltf.extensions.VRM;
    var vrmValid = false, vrmHumanoidCount = 0, vrmGroups = 0, vrmSpringGroups = 0;
    if (vrmExt) {
      vrmHumanoidCount = (vrmExt.humanoid && vrmExt.humanoid.humanBones) ? vrmExt.humanoid.humanBones.length : 0;
      var bg = (vrmExt.blendShapeMaster && vrmExt.blendShapeMaster.blendShapeGroups) || [];
      vrmGroups = bg.length;
      var gNames = new Set(bg.map(function (g) { return String(g.presetName || g.name || '').toLowerCase(); }));
      vrmSpringGroups = (vrmExt.secondaryAnimation && vrmExt.secondaryAnimation.boneGroups) ? vrmExt.secondaryAnimation.boneGroups.length : 0;
      var hasGaze = Boolean(vrmExt.firstPerson && vrmExt.firstPerson.lookAtTypeName && vrmExt.firstPerson.lookAtHorizontalOuter);
      var req = ['neutral', 'blink', 'a', 'i', 'u', 'e', 'o', 'joy', 'angry', 'sorrow', 'lookup', 'lookdown'];
      vrmValid = vrmHumanoidCount >= 54 && vrmSpringGroups >= 1 && hasGaze && req.every(function (k) { return gNames.has(k); });
    }

    var stats = {
      file_bytes: arrayBuffer.byteLength,
      skinned_meshes: skinnedMeshes,
      basic_meshes: basicMeshes,
      triangles: totalTris,
      materials: materials.length,
      bones: jointNames.length,
      humanoid_54_mapped: 54 - missingHumanoid.length,
      missing_humanoid_bones: missingHumanoid,
      prefixed_joints: prefixed,
      adult_rig_included: includeAdultRig,
      leaked_genital_bones: leakedGenital,
      head_morphs: headMorphs,
      body_morphs: bodyMorphs,
      total_morphs: totalMorphs,
      nonfinite_vertices: nonfiniteVerts,
      dropped_skin_weights: droppedSkin,
      unnormalized_skin_weights: unnormSkin,
      missing_uv_primitives: missingUvs,
      nonfinite_uvs: nonfiniteUvs,
      out_of_range_uvs: outOfRangeUvs,
      degenerate_uv_primitives: degenerateUvPrims,
      missing_tangent_primitives: missingTangents,
      invalid_tangents: invalidTangents,
      vrm_valid: vrmValid,
      vrm_humanoid_bones: vrmHumanoidCount,
      vrm_expression_groups: vrmGroups,
      vrm_spring_bone_groups: vrmSpringGroups
    };

    if (nonfiniteVerts > 0) blocking.push('Contains ' + nonfiniteVerts + ' non-finite vertices');
    if (droppedSkin > 0) blocking.push('Dropped skin weights on ' + droppedSkin + ' vertices');
    if (unnormSkin > 0) blocking.push('Unnormalized skin weights on ' + unnormSkin + ' vertices');
    if (missingUvs > 0) blocking.push('Missing TEXCOORD_0 on ' + missingUvs + ' primitive(s)');
    if (nonfiniteUvs > 0) blocking.push('Contains ' + nonfiniteUvs + ' non-finite UV coordinates');
    if (outOfRangeUvs > 0) blocking.push('Contains ' + outOfRangeUvs + ' out-of-range UV coordinates outside [0, 1]');
    if (degenerateUvPrims > 0) blocking.push('Degenerate constant UVs on ' + degenerateUvPrims + ' primitive(s)');
    if (missingTangents > 0) blocking.push('Missing TANGENT on ' + missingTangents + ' primitive(s)');
    if (invalidTangents > 0) blocking.push('Invalid TANGENT vectors on ' + invalidTangents + ' vertices');
    if (prefixed.length) blocking.push('Joints carry forbidden bone_ prefix: ' + prefixed.slice(0, 4).join(', '));
    if (!includeAdultRig && leakedGenital.length) {
      blocking.push('SFW export contains genital bones: ' + leakedGenital.join(', '));
    }

    var lim = PROFILE_LIMITS[profile];
    if (lim) {
      if (skinnedMeshes === 0) blocking.push('Export has 0 skinned meshes');
      if (skinnedMeshes > lim.max_skinned_meshes) blocking.push('Skinned meshes (' + skinnedMeshes + ') exceed ' + profile + ' cap (' + lim.max_skinned_meshes + ')');
      if (materials.length > lim.max_materials) blocking.push('Materials (' + materials.length + ') exceed ' + profile + ' cap (' + lim.max_materials + ')');
      if (totalTris > lim.max_triangles) blocking.push('Triangles (' + totalTris + ') exceed ' + profile + ' cap (' + lim.max_triangles + ')');
      if (jointNames.length > lim.max_bones) blocking.push('Bones (' + jointNames.length + ') exceed ' + profile + ' cap (' + lim.max_bones + ')');
      if (headMorphs > lim.max_head_morphs) blocking.push('Head morphs (' + headMorphs + ') exceed ' + profile + ' cap (' + lim.max_head_morphs + ')');
      if (bodyMorphs > lim.max_body_morphs) blocking.push('Body morphs (' + bodyMorphs + ') exceed ' + profile + ' cap (' + lim.max_body_morphs + ')');
      if (arrayBuffer.byteLength > lim.max_file_bytes) blocking.push('File size exceeds ' + profile + ' cap');
      if (lim.require_humanoid_54 && missingHumanoid.length) blocking.push('Missing ' + missingHumanoid.length + ' Humanoid bones');
      if (lim.require_vrm && !vrmValid) blocking.push('VRM 0.x extension incomplete or invalid');
    }

    return {
      profile: profile,
      passed: blocking.length === 0,
      blocked: blocking.length > 0,
      blocking_errors: blocking,
      adultRigIncluded: includeAdultRig,
      leakedGenitalNodes: leakedGenital,
      stats: stats,
      predicted_rank_pc: predictVRChatRank(stats, 'pc'),
      predicted_rank_mobile: predictVRChatRank(stats, 'mobile')
    };
  }

  var api = {
    CANONICAL_BONE_HIERARCHY: CANONICAL_BONE_HIERARCHY,
    GENITAL_BONE_NAMES: GENITAL_BONE_NAMES,
    HUMANOID_54_BONES: HUMANOID_54_BONES,
    VRM_HUMANOID_MAP: VRM_HUMANOID_MAP,
    LEGACY_BONE_ALIASES: LEGACY_BONE_ALIASES,
    FACS_24_TARGETS: FACS_24_TARGETS,
    VISEME_12_TARGETS: VISEME_12_TARGETS,
    ALL_HEAD_MORPH_TARGETS: ALL_HEAD_MORPH_TARGETS,
    MOBILE_16_MORPH_TARGETS: MOBILE_16_MORPH_TARGETS,
    VRM_BLEND_SHAPE_GROUPS: VRM_BLEND_SHAPE_GROUPS,
    PROFILE_LIMITS: PROFILE_LIMITS,
    resolveCanonicalBoneName: resolveCanonicalBoneName,
    attachLegacyAliases: attachLegacyAliases,
    generateHeadMorphTargets: generateHeadMorphTargets,
    computeTangents: computeTangents,
    predictVRChatRank: predictVRChatRank,
    compileAvatarBinary: compileAvatarBinary,
    validateExportBinary: validateExportBinary
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  } else {
    global.AFAvatarPipeline = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this);
