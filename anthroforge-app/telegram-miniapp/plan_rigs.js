/* AnthroForge Modular Body-Plan Rigs & Ground-Contact Solver
 * Shared classic script loaded by both anthroforge-v2/anthroforge_3d_pro_v2.html
 * and anthroforge-app/telegram-miniapp/index.html.
 * Exposes window.AFPlanRigs (and module.exports in Node.js for unit tests).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.AFPlanRigs = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var BODY_PLANS = [
    { id: 'plan.biped', label: 'Biped', short: 'Biped', icon: '🧍', desc: 'Upright bipedal humanoid / anthro rig' },
    { id: 'plan.quadruped_taur', label: 'Centaur', short: 'Taur', icon: '🐎', desc: 'Upright torso mounted on a quadruped barrel & 4 legs' },
    { id: 'plan.quadruped_feral', label: 'Feral', short: 'Feral', icon: '🐺', desc: 'Horizontal quadruped spine & 4 grounded limbs' },
    { id: 'plan.naga', label: 'Naga', short: 'Naga', icon: '🐍', desc: 'Upright torso transitioning into an 8-bone serpent coil' }
  ];

  var LEG_STYLES = [
    { id: 'plantigrade', label: 'Plantigrade', desc: 'Flat-footed 4-bone leg chain (36 bones)' },
    { id: 'digitigrade', label: 'Digitigrade', desc: 'Elevated hock 5-bone leg chain (+Hock_L/R, 38 bones)' }
  ];

  var PLAN_EXCLUDED_SLOTS = {
    'plan.biped': [],
    'plan.quadruped_taur': [],
    'plan.quadruped_feral': ['armL', 'armR'],
    'plan.naga': ['legL', 'legR', 'tail']
  };

  var PLAN_SLIDER_SUPPORT = {
    'plan.foreleg.length': ['plan.quadruped_taur', 'plan.quadruped_feral'],
    'plan.hindleg.length': ['plan.quadruped_taur', 'plan.quadruped_feral'],
    'serpent.length': ['plan.naga'],
    'serpent.girth': ['plan.naga']
  };

  var DEFAULT_PLAN_PARAMS = {
    'plan.foreleg.length': 1.0,
    'plan.hindleg.length': 1.0,
    'serpent.length': 1.0,
    'serpent.girth': 1.0
  };

  // Canonical 36-bone biped plantigrade hierarchy
  var BIPED_PLANTIGRADE = [
    { name: 'Root', parent: null, pos: [0, 0, 0] },
    { name: 'Pelvis', parent: 'Root', pos: [0, 1.006, 0] },
    { name: 'Spine1', parent: 'Pelvis', pos: [0, 0.20, 0] },
    { name: 'Chest', parent: 'Spine1', pos: [0, 0.28, 0] },
    { name: 'Neck', parent: 'Chest', pos: [0, 0.30, 0.01] },
    { name: 'Head', parent: 'Neck', pos: [0, 0.15, 0.02] },
    { name: 'Jaw', parent: 'Head', pos: [0, -0.03, 0.09] },
    { name: 'Ear_L', parent: 'Head', pos: [0.10, 0.17, -0.02] },
    { name: 'Ear_R', parent: 'Head', pos: [-0.10, 0.17, -0.02] },

    { name: 'Shoulder_L', parent: 'Chest', pos: [0.24, 0.19, 0] },
    { name: 'Elbow_L', parent: 'Shoulder_L', pos: [0.24, -0.23, 0] },
    { name: 'Wrist_L', parent: 'Elbow_L', pos: [0.19, -0.23, 0.03] },

    { name: 'Shoulder_R', parent: 'Chest', pos: [-0.24, 0.19, 0] },
    { name: 'Elbow_R', parent: 'Shoulder_R', pos: [-0.24, -0.23, 0] },
    { name: 'Wrist_R', parent: 'Elbow_R', pos: [-0.19, -0.23, 0.03] },

    { name: 'Hip_L', parent: 'Pelvis', pos: [0.14, -0.05, 0] },
    { name: 'Knee_L', parent: 'Hip_L', pos: [0.01, -0.36, 0.02] },
    { name: 'Ankle_L', parent: 'Knee_L', pos: [0.0, -0.32, -0.02] },
    { name: 'Foot_L', parent: 'Ankle_L', pos: [0.0, -0.27, 0.08] },

    { name: 'Hip_R', parent: 'Pelvis', pos: [-0.14, -0.05, 0] },
    { name: 'Knee_R', parent: 'Hip_R', pos: [-0.01, -0.36, 0.02] },
    { name: 'Ankle_R', parent: 'Knee_R', pos: [0.0, -0.32, -0.02] },
    { name: 'Foot_R', parent: 'Ankle_R', pos: [0.0, -0.27, 0.08] },

    { name: 'Wing_L1', parent: 'Chest', pos: [0.11, 0.16, -0.13] },
    { name: 'Wing_L2', parent: 'Wing_L1', pos: [0.42, 0.20, -0.08] },
    { name: 'Wing_R1', parent: 'Chest', pos: [-0.11, 0.16, -0.13] },
    { name: 'Wing_R2', parent: 'Wing_R1', pos: [-0.42, 0.20, -0.08] },

    { name: 'Tail_1', parent: 'Pelvis', pos: [0, -0.02, -0.14] },
    { name: 'Tail_2', parent: 'Tail_1', pos: [0, -0.04, -0.30] },
    { name: 'Tail_3', parent: 'Tail_2', pos: [0, 0.03, -0.32] },

    { name: 'GenBase', parent: 'Pelvis', pos: [0, -0.08, 0.13] },
    { name: 'GenScrot', parent: 'GenBase', pos: [0, -0.04, 0.01] },
    { name: 'Gen01', parent: 'GenBase', pos: [0, 0.01, 0.03] },
    { name: 'Gen02', parent: 'Gen01', pos: [0, -0.01, 0.06] },
    { name: 'Gen03', parent: 'Gen02', pos: [0, 0.00, 0.06] },
    { name: 'Gen04', parent: 'Gen03', pos: [0, 0.01, 0.05] }
  ];

  // 38-bone biped digitigrade hierarchy (+Hock_L, +Hock_R)
  var BIPED_DIGITIGRADE = [
    { name: 'Root', parent: null, pos: [0, 0, 0] },
    { name: 'Pelvis', parent: 'Root', pos: [0, 1.006, 0] },
    { name: 'Spine1', parent: 'Pelvis', pos: [0, 0.20, 0] },
    { name: 'Chest', parent: 'Spine1', pos: [0, 0.28, 0] },
    { name: 'Neck', parent: 'Chest', pos: [0, 0.30, 0.01] },
    { name: 'Head', parent: 'Neck', pos: [0, 0.15, 0.02] },
    { name: 'Jaw', parent: 'Head', pos: [0, -0.03, 0.09] },
    { name: 'Ear_L', parent: 'Head', pos: [0.10, 0.17, -0.02] },
    { name: 'Ear_R', parent: 'Head', pos: [-0.10, 0.17, -0.02] },

    { name: 'Shoulder_L', parent: 'Chest', pos: [0.24, 0.19, 0] },
    { name: 'Elbow_L', parent: 'Shoulder_L', pos: [0.24, -0.23, 0] },
    { name: 'Wrist_L', parent: 'Elbow_L', pos: [0.19, -0.23, 0.03] },

    { name: 'Shoulder_R', parent: 'Chest', pos: [-0.24, 0.19, 0] },
    { name: 'Elbow_R', parent: 'Shoulder_R', pos: [-0.24, -0.23, 0] },
    { name: 'Wrist_R', parent: 'Elbow_R', pos: [-0.19, -0.23, 0.03] },

    { name: 'Hip_L', parent: 'Pelvis', pos: [0.14, -0.05, 0] },
    { name: 'Knee_L', parent: 'Hip_L', pos: [0.01, -0.36, 0.10] },
    { name: 'Ankle_L', parent: 'Knee_L', pos: [0.0, -0.32, -0.16] },
    { name: 'Hock_L', parent: 'Ankle_L', pos: [0.0, -0.16, 0.09] },
    { name: 'Foot_L', parent: 'Hock_L', pos: [0.0, -0.11, 0.05] },

    { name: 'Hip_R', parent: 'Pelvis', pos: [-0.14, -0.05, 0] },
    { name: 'Knee_R', parent: 'Hip_R', pos: [-0.01, -0.36, 0.10] },
    { name: 'Ankle_R', parent: 'Knee_R', pos: [0.0, -0.32, -0.16] },
    { name: 'Hock_R', parent: 'Ankle_R', pos: [0.0, -0.16, 0.09] },
    { name: 'Foot_R', parent: 'Hock_R', pos: [0.0, -0.11, 0.05] },

    { name: 'Wing_L1', parent: 'Chest', pos: [0.11, 0.16, -0.13] },
    { name: 'Wing_L2', parent: 'Wing_L1', pos: [0.42, 0.20, -0.08] },
    { name: 'Wing_R1', parent: 'Chest', pos: [-0.11, 0.16, -0.13] },
    { name: 'Wing_R2', parent: 'Wing_R1', pos: [-0.42, 0.20, -0.08] },

    { name: 'Tail_1', parent: 'Pelvis', pos: [0, -0.02, -0.14] },
    { name: 'Tail_2', parent: 'Tail_1', pos: [0, -0.04, -0.30] },
    { name: 'Tail_3', parent: 'Tail_2', pos: [0, 0.03, -0.32] },

    { name: 'GenBase', parent: 'Pelvis', pos: [0, -0.08, 0.13] },
    { name: 'GenScrot', parent: 'GenBase', pos: [0, -0.04, 0.01] },
    { name: 'Gen01', parent: 'GenBase', pos: [0, 0.01, 0.03] },
    { name: 'Gen02', parent: 'Gen01', pos: [0, -0.01, 0.06] },
    { name: 'Gen03', parent: 'Gen02', pos: [0, 0.00, 0.06] },
    { name: 'Gen04', parent: 'Gen03', pos: [0, 0.01, 0.05] }
  ];

  // Quadruped taur (centaur) hierarchy: upright torso + barrel + 4 legs
  var QUADRUPED_TAUR = [
    { name: 'Root', parent: null, pos: [0, 0, 0] },
    { name: 'BarrelRoot', parent: 'Root', pos: [0, 0.99, 0.22] },
    { name: 'Barrel1', parent: 'BarrelRoot', pos: [0, 0.0, -0.28] },
    { name: 'Barrel2', parent: 'Barrel1', pos: [0, 0.0, -0.30] },
    { name: 'RearPelvis', parent: 'Barrel2', pos: [0, 0.0, -0.30] },

    // Upright humanoid upper body mounted on the front barrel collar
    { name: 'Pelvis', parent: 'BarrelRoot', pos: [0, 0.14, 0.08] },
    { name: 'Spine1', parent: 'Pelvis', pos: [0, 0.20, 0] },
    { name: 'Chest', parent: 'Spine1', pos: [0, 0.28, 0] },
    { name: 'Neck', parent: 'Chest', pos: [0, 0.30, 0.01] },
    { name: 'Head', parent: 'Neck', pos: [0, 0.15, 0.02] },
    { name: 'Jaw', parent: 'Head', pos: [0, -0.03, 0.09] },
    { name: 'Ear_L', parent: 'Head', pos: [0.10, 0.17, -0.02] },
    { name: 'Ear_R', parent: 'Head', pos: [-0.10, 0.17, -0.02] },

    { name: 'Shoulder_L', parent: 'Chest', pos: [0.24, 0.19, 0] },
    { name: 'Elbow_L', parent: 'Shoulder_L', pos: [0.24, -0.23, 0] },
    { name: 'Wrist_L', parent: 'Elbow_L', pos: [0.19, -0.23, 0.03] },

    { name: 'Shoulder_R', parent: 'Chest', pos: [-0.24, 0.19, 0] },
    { name: 'Elbow_R', parent: 'Shoulder_R', pos: [-0.24, -0.23, 0] },
    { name: 'Wrist_R', parent: 'Elbow_R', pos: [-0.19, -0.23, 0.03] },

    // Forelegs (parented to BarrelRoot)
    { name: 'ForeHip_L', parent: 'BarrelRoot', pos: [0.16, -0.06, 0.02] },
    { name: 'ForeKnee_L', parent: 'ForeHip_L', pos: [0.0, -0.34, 0.04] },
    { name: 'ForeAnkle_L', parent: 'ForeKnee_L', pos: [0.0, -0.32, -0.03] },
    { name: 'ForeFoot_L', parent: 'ForeAnkle_L', pos: [0.0, -0.24, 0.02] },

    { name: 'ForeHip_R', parent: 'BarrelRoot', pos: [-0.16, -0.06, 0.02] },
    { name: 'ForeKnee_R', parent: 'ForeHip_R', pos: [0.0, -0.34, 0.04] },
    { name: 'ForeAnkle_R', parent: 'ForeKnee_R', pos: [0.0, -0.32, -0.03] },
    { name: 'ForeFoot_R', parent: 'ForeAnkle_R', pos: [0.0, -0.24, 0.02] },

    // Hindlegs (parented to RearPelvis)
    { name: 'HindHip_L', parent: 'RearPelvis', pos: [0.16, -0.06, 0.0] },
    { name: 'HindKnee_L', parent: 'HindHip_L', pos: [0.0, -0.34, 0.09] },
    { name: 'HindHock_L', parent: 'HindKnee_L', pos: [0.0, -0.32, -0.14] },
    { name: 'HindFoot_L', parent: 'HindHock_L', pos: [0.0, -0.24, 0.07] },

    { name: 'HindHip_R', parent: 'RearPelvis', pos: [-0.16, -0.06, 0.0] },
    { name: 'HindKnee_R', parent: 'HindHip_R', pos: [0.0, -0.34, 0.09] },
    { name: 'HindHock_R', parent: 'HindKnee_R', pos: [0.0, -0.32, -0.14] },
    { name: 'HindFoot_R', parent: 'HindHock_R', pos: [0.0, -0.24, 0.07] },

    // Dorsal wings on upper chest
    { name: 'Wing_L1', parent: 'Chest', pos: [0.11, 0.16, -0.13] },
    { name: 'Wing_L2', parent: 'Wing_L1', pos: [0.42, 0.20, -0.08] },
    { name: 'Wing_R1', parent: 'Chest', pos: [-0.11, 0.16, -0.13] },
    { name: 'Wing_R2', parent: 'Wing_R1', pos: [-0.42, 0.20, -0.08] },

    // Tail on RearPelvis
    { name: 'Tail_1', parent: 'RearPelvis', pos: [0, 0.02, -0.16] },
    { name: 'Tail_2', parent: 'Tail_1', pos: [0, -0.04, -0.30] },
    { name: 'Tail_3', parent: 'Tail_2', pos: [0, 0.02, -0.32] },

    // Genital chain on RearPelvis
    { name: 'GenBase', parent: 'RearPelvis', pos: [0, -0.14, 0.12] },
    { name: 'GenScrot', parent: 'GenBase', pos: [0, -0.04, 0.01] },
    { name: 'Gen01', parent: 'GenBase', pos: [0, 0.01, 0.03] },
    { name: 'Gen02', parent: 'Gen01', pos: [0, -0.01, 0.06] },
    { name: 'Gen03', parent: 'Gen02', pos: [0, 0.00, 0.06] },
    { name: 'Gen04', parent: 'Gen03', pos: [0, 0.01, 0.05] }
  ];

  // Quadruped feral hierarchy: horizontal spine, NO arms, 4 grounded legs
  var QUADRUPED_FERAL = [
    { name: 'Root', parent: null, pos: [0, 0, 0] },
    { name: 'Pelvis', parent: 'Root', pos: [0, 0.87, -0.42] },
    { name: 'Spine1', parent: 'Pelvis', pos: [0, 0.01, 0.42] },
    { name: 'Chest', parent: 'Spine1', pos: [0, 0.02, 0.42] },
    { name: 'Neck', parent: 'Chest', pos: [0, 0.16, 0.22] },
    { name: 'Head', parent: 'Neck', pos: [0, 0.10, 0.16] },
    { name: 'Jaw', parent: 'Head', pos: [0, -0.03, 0.09] },
    { name: 'Ear_L', parent: 'Head', pos: [0.10, 0.17, -0.02] },
    { name: 'Ear_R', parent: 'Head', pos: [-0.10, 0.17, -0.02] },

    // Forelegs on Chest
    { name: 'ForeHip_L', parent: 'Chest', pos: [0.15, -0.06, 0.02] },
    { name: 'ForeKnee_L', parent: 'ForeHip_L', pos: [0.0, -0.29, 0.04] },
    { name: 'ForeAnkle_L', parent: 'ForeKnee_L', pos: [0.0, -0.28, -0.04] },
    { name: 'ForeFoot_L', parent: 'ForeAnkle_L', pos: [0.0, -0.21, 0.04] },

    { name: 'ForeHip_R', parent: 'Chest', pos: [-0.15, -0.06, 0.02] },
    { name: 'ForeKnee_R', parent: 'ForeHip_R', pos: [0.0, -0.29, 0.04] },
    { name: 'ForeAnkle_R', parent: 'ForeKnee_R', pos: [0.0, -0.28, -0.04] },
    { name: 'ForeFoot_R', parent: 'ForeAnkle_R', pos: [0.0, -0.21, 0.04] },

    // Hindlegs on Pelvis
    { name: 'HindHip_L', parent: 'Pelvis', pos: [0.15, -0.06, 0.0] },
    { name: 'HindKnee_L', parent: 'HindHip_L', pos: [0.0, -0.29, 0.09] },
    { name: 'HindHock_L', parent: 'HindKnee_L', pos: [0.0, -0.28, -0.13] },
    { name: 'HindFoot_L', parent: 'HindHock_L', pos: [0.0, -0.21, 0.06] },

    { name: 'HindHip_R', parent: 'Pelvis', pos: [-0.15, -0.06, 0.0] },
    { name: 'HindKnee_R', parent: 'HindHip_R', pos: [0.0, -0.29, 0.09] },
    { name: 'HindHock_R', parent: 'HindKnee_R', pos: [0.0, -0.28, -0.13] },
    { name: 'HindFoot_R', parent: 'HindHock_R', pos: [0.0, -0.21, 0.06] },

    // Wither wings on Chest
    { name: 'Wing_L1', parent: 'Chest', pos: [0.12, 0.14, -0.06] },
    { name: 'Wing_L2', parent: 'Wing_L1', pos: [0.42, 0.20, -0.08] },
    { name: 'Wing_R1', parent: 'Chest', pos: [-0.12, 0.14, -0.06] },
    { name: 'Wing_R2', parent: 'Wing_R1', pos: [-0.42, 0.20, -0.08] },

    // Tail on Pelvis
    { name: 'Tail_1', parent: 'Pelvis', pos: [0, 0.02, -0.16] },
    { name: 'Tail_2', parent: 'Tail_1', pos: [0, -0.03, -0.30] },
    { name: 'Tail_3', parent: 'Tail_2', pos: [0, 0.03, -0.32] },

    // Genital chain on Pelvis
    { name: 'GenBase', parent: 'Pelvis', pos: [0, -0.12, 0.12] },
    { name: 'GenScrot', parent: 'GenBase', pos: [0, -0.04, 0.01] },
    { name: 'Gen01', parent: 'GenBase', pos: [0, 0.01, 0.03] },
    { name: 'Gen02', parent: 'Gen01', pos: [0, -0.01, 0.06] },
    { name: 'Gen03', parent: 'Gen02', pos: [0, 0.00, 0.06] },
    { name: 'Gen04', parent: 'Gen03', pos: [0, 0.01, 0.05] }
  ];

  // Naga hierarchy: upright torso + arms + wings + 8-bone serpent coil (NO legs, NO appendage tail)
  var NAGA_RIG = [
    { name: 'Root', parent: null, pos: [0, 0, 0] },
    { name: 'Pelvis', parent: 'Root', pos: [0, 0.88, 0] },
    { name: 'Spine1', parent: 'Pelvis', pos: [0, 0.20, 0] },
    { name: 'Chest', parent: 'Spine1', pos: [0, 0.28, 0] },
    { name: 'Neck', parent: 'Chest', pos: [0, 0.30, 0.01] },
    { name: 'Head', parent: 'Neck', pos: [0, 0.15, 0.02] },
    { name: 'Jaw', parent: 'Head', pos: [0, -0.03, 0.09] },
    { name: 'Ear_L', parent: 'Head', pos: [0.10, 0.17, -0.02] },
    { name: 'Ear_R', parent: 'Head', pos: [-0.10, 0.17, -0.02] },

    { name: 'Shoulder_L', parent: 'Chest', pos: [0.24, 0.19, 0] },
    { name: 'Elbow_L', parent: 'Shoulder_L', pos: [0.24, -0.23, 0] },
    { name: 'Wrist_L', parent: 'Elbow_L', pos: [0.19, -0.23, 0.03] },

    { name: 'Shoulder_R', parent: 'Chest', pos: [-0.24, 0.19, 0] },
    { name: 'Elbow_R', parent: 'Shoulder_R', pos: [-0.24, -0.23, 0] },
    { name: 'Wrist_R', parent: 'Elbow_R', pos: [-0.19, -0.23, 0.03] },

    // 8-bone grounded serpent tail chain
    { name: 'Serpent_1', parent: 'Pelvis', pos: [0, -0.26, -0.05] },
    { name: 'Serpent_2', parent: 'Serpent_1', pos: [0, -0.28, -0.14] },
    { name: 'Serpent_3', parent: 'Serpent_2', pos: [0.04, -0.20, -0.22] },
    { name: 'Serpent_4', parent: 'Serpent_3', pos: [0.22, 0.0, -0.24] },
    { name: 'Serpent_5', parent: 'Serpent_4', pos: [0.14, 0.0, -0.28] },
    { name: 'Serpent_6', parent: 'Serpent_5', pos: [-0.18, 0.0, -0.26] },
    { name: 'Serpent_7', parent: 'Serpent_6', pos: [-0.26, 0.0, -0.18] },
    { name: 'Serpent_8', parent: 'Serpent_7', pos: [-0.18, 0.0, -0.16] },

    { name: 'Wing_L1', parent: 'Chest', pos: [0.11, 0.16, -0.13] },
    { name: 'Wing_L2', parent: 'Wing_L1', pos: [0.42, 0.20, -0.08] },
    { name: 'Wing_R1', parent: 'Chest', pos: [-0.11, 0.16, -0.13] },
    { name: 'Wing_R2', parent: 'Wing_R1', pos: [-0.42, 0.20, -0.08] },

    { name: 'GenBase', parent: 'Pelvis', pos: [0, -0.08, 0.13] },
    { name: 'GenScrot', parent: 'GenBase', pos: [0, -0.04, 0.01] },
    { name: 'Gen01', parent: 'GenBase', pos: [0, 0.01, 0.03] },
    { name: 'Gen02', parent: 'Gen01', pos: [0, -0.01, 0.06] },
    { name: 'Gen03', parent: 'Gen02', pos: [0, 0.00, 0.06] },
    { name: 'Gen04', parent: 'Gen03', pos: [0, 0.01, 0.05] }
  ];

  var PLAN_RIGS = {
    'plan.biped:plantigrade': BIPED_PLANTIGRADE,
    'plan.biped:digitigrade': BIPED_DIGITIGRADE,
    'plan.quadruped_taur': QUADRUPED_TAUR,
    'plan.quadruped_feral': QUADRUPED_FERAL,
    'plan.naga': NAGA_RIG
  };

  function getRigKey(bodyPlan, legStyle) {
    var plan = bodyPlan || 'plan.biped';
    if (plan === 'plan.biped') {
      return legStyle === 'digitigrade' ? 'plan.biped:digitigrade' : 'plan.biped:plantigrade';
    }
    return PLAN_RIGS[plan] ? plan : 'plan.biped:plantigrade';
  }

  function getRigHierarchy(bodyPlan, legStyle) {
    var key = getRigKey(bodyPlan, legStyle);
    var src = PLAN_RIGS[key] || BIPED_PLANTIGRADE;
    return src.map(function (b) {
      return { name: b.name, parent: b.parent, pos: [b.pos[0], b.pos[1], b.pos[2]] };
    });
  }

  function getExcludedSlots(bodyPlan) {
    return (PLAN_EXCLUDED_SLOTS[bodyPlan || 'plan.biped'] || []).slice();
  }

  function isSliderSupported(sliderId, bodyPlan) {
    var supported = PLAN_SLIDER_SUPPORT[sliderId];
    if (!supported) return true;
    return supported.indexOf(bodyPlan || 'plan.biped') !== -1;
  }

  /**
   * Computes ground-contact bone positions & barrel pitch for the active plan so
   * feet, hooves, paws, or serpent coils rest cleanly at y = 0.000.
   * Returns a descriptor { barrelPitch, foreLen, hindLen, pelvisY, coilRadii }.
   */
  function solveGroundContact(rigNodes, bodyPlan, legStyle, planParams, base) {
    var plan = bodyPlan || 'plan.biped';
    var params = planParams || DEFAULT_PLAN_PARAMS;
    var foreScale = Number(params['plan.foreleg.length']) || 1.0;
    var hindScale = Number(params['plan.hindleg.length']) || 1.0;
    var serpLen = Number(params['serpent.length']) || 1.0;
    var serpGirth = Number(params['serpent.girth']) || 1.0;

    if (plan === 'plan.biped') {
      var isDigi = legStyle === 'digitigrade';
      var footSoleOffset = 0.006; // footCushion bottom at local y = 0.028 - 0.034 = -0.006
      ['L', 'R'].forEach(function (side) {
        var s = side === 'L' ? 1 : -1;
        if (rigNodes['Knee_' + side]) {
          rigNodes['Knee_' + side].position.set(s * 0.01, -0.36, isDigi ? 0.10 : 0.02);
        }
        if (rigNodes['Ankle_' + side]) {
          rigNodes['Ankle_' + side].position.set(0, -0.32, isDigi ? -0.16 : -0.02);
        }
        if (isDigi && rigNodes['Hock_' + side]) {
          rigNodes['Hock_' + side].position.set(0, -0.16, 0.09);
          if (rigNodes['Foot_' + side]) {
            rigNodes['Foot_' + side].position.set(0, -0.11, 0.05);
          }
        } else if (rigNodes['Foot_' + side]) {
          rigNodes['Foot_' + side].position.set(0, -0.27, 0.08);
        }
      });

      var chainDrop = 0.05 + 0.36 + 0.32 + (isDigi ? (0.16 + 0.11) : 0.27);
      var pelvisY = chainDrop + footSoleOffset;
      if (rigNodes['Pelvis']) {
        rigNodes['Pelvis'].position.set(0, pelvisY, 0);
      }
      return { barrelPitch: 0, foreLen: chainDrop, hindLen: chainDrop, pelvisY: pelvisY };
    }

    if (plan === 'plan.quadruped_taur') {
      var hoofSole = 0.030; // hoof cylinder bottom sits 0.030 below Foot node
      var foreDrop = (0.06 + 0.34 + 0.32 + 0.24) * foreScale;
      var hindDrop = (0.06 + 0.34 + 0.32 + 0.24) * hindScale;
      var barrelSpan = 0.88; // Barrel1(-0.28) + Barrel2(-0.30) + RearPelvis(-0.30)
      var diff = hindDrop - foreDrop;
      var clampedRatio = Math.max(-0.65, Math.min(0.65, diff / barrelSpan));
      var pitch = Math.asin(clampedRatio);

      if (rigNodes['BarrelRoot']) {
        rigNodes['BarrelRoot'].position.set(0, foreDrop + hoofSole, 0.22);
        rigNodes['BarrelRoot'].rotation.set(pitch, 0, 0);
      }
      if (rigNodes['Pelvis']) {
        rigNodes['Pelvis'].position.set(0, 0.14, 0.08);
        rigNodes['Pelvis'].rotation.set(-pitch, 0, 0);
      }
      ['L', 'R'].forEach(function (side) {
        var s = side === 'L' ? 1 : -1;
        if (rigNodes['ForeHip_' + side]) {
          rigNodes['ForeHip_' + side].position.set(s * 0.16, -0.06 * foreScale, 0.02);
          rigNodes['ForeHip_' + side].rotation.set(-pitch, 0, 0);
        }
        if (rigNodes['ForeKnee_' + side]) rigNodes['ForeKnee_' + side].position.set(0, -0.34 * foreScale, 0.04);
        if (rigNodes['ForeAnkle_' + side]) rigNodes['ForeAnkle_' + side].position.set(0, -0.32 * foreScale, -0.03);
        if (rigNodes['ForeFoot_' + side]) rigNodes['ForeFoot_' + side].position.set(0, -0.24 * foreScale, 0.02);

        if (rigNodes['HindHip_' + side]) {
          rigNodes['HindHip_' + side].position.set(s * 0.16, -0.06 * hindScale, 0.0);
          rigNodes['HindHip_' + side].rotation.set(-pitch, 0, 0);
        }
        if (rigNodes['HindKnee_' + side]) rigNodes['HindKnee_' + side].position.set(0, -0.34 * hindScale, 0.09);
        if (rigNodes['HindHock_' + side]) rigNodes['HindHock_' + side].position.set(0, -0.32 * hindScale, -0.14);
        if (rigNodes['HindFoot_' + side]) rigNodes['HindFoot_' + side].position.set(0, -0.24 * hindScale, 0.07);
      });
      return { barrelPitch: pitch, foreLen: foreDrop, hindLen: hindDrop, pelvisY: foreDrop + hoofSole + 0.14 };
    }

    if (plan === 'plan.quadruped_feral') {
      var pawSole = 0.026;
      var fDrop = (0.06 + 0.29 + 0.28 + 0.21) * foreScale;
      var hDrop = (0.06 + 0.29 + 0.28 + 0.21) * hindScale;
      var feralSpan = 0.84; // Spine1(+0.42) + Chest(+0.42)
      // For +Z forward in Babylon LH coordinates: y' = y*cos(rx) - z*sin(rx).
      // To raise Chest (+Z) by (fDrop - hDrop) relative to Pelvis, -z*sin(rx) = fDrop - hDrop => sin(rx) = (hDrop - fDrop) / feralSpan.
      var feralRatio = Math.max(-0.65, Math.min(0.65, (hDrop - fDrop) / feralSpan));
      var feralPitch = Math.asin(feralRatio);

      if (rigNodes['Pelvis']) {
        rigNodes['Pelvis'].position.set(0, hDrop + pawSole, -0.42);
        rigNodes['Pelvis'].rotation.set(feralPitch, 0, 0);
      }
      if (rigNodes['Spine1']) rigNodes['Spine1'].position.set(0, 0.0, 0.42);
      if (rigNodes['Chest']) rigNodes['Chest'].position.set(0, 0.0, 0.42);
      if (rigNodes['Neck']) rigNodes['Neck'].rotation.set(-feralPitch * 0.65, 0, 0);

      ['L', 'R'].forEach(function (side) {
        var s = side === 'L' ? 1 : -1;
        if (rigNodes['ForeHip_' + side]) {
          rigNodes['ForeHip_' + side].position.set(s * 0.15, -0.06 * foreScale, 0.02);
          rigNodes['ForeHip_' + side].rotation.set(-feralPitch, 0, 0);
        }
        if (rigNodes['ForeKnee_' + side]) rigNodes['ForeKnee_' + side].position.set(0, -0.29 * foreScale, 0.04);
        if (rigNodes['ForeAnkle_' + side]) rigNodes['ForeAnkle_' + side].position.set(0, -0.28 * foreScale, -0.04);
        if (rigNodes['ForeFoot_' + side]) rigNodes['ForeFoot_' + side].position.set(0, -0.21 * foreScale, 0.04);

        if (rigNodes['HindHip_' + side]) {
          rigNodes['HindHip_' + side].position.set(s * 0.15, -0.06 * hindScale, 0.0);
          rigNodes['HindHip_' + side].rotation.set(-feralPitch, 0, 0);
        }
        if (rigNodes['HindKnee_' + side]) rigNodes['HindKnee_' + side].position.set(0, -0.29 * hindScale, 0.09);
        if (rigNodes['HindHock_' + side]) rigNodes['HindHock_' + side].position.set(0, -0.28 * hindScale, -0.13);
        if (rigNodes['HindFoot_' + side]) rigNodes['HindFoot_' + side].position.set(0, -0.21 * hindScale, 0.06);
      });
      return { barrelPitch: feralPitch, foreLen: fDrop, hindLen: hDrop, pelvisY: hDrop + pawSole };
    }

    if (plan === 'plan.naga') {
      // 8-bone serpent coil: Serpent_1..2 descend from Pelvis, Serpent_3..8 coil on ground (y = localRadius)
      var baseRadii = [0.145, 0.135, 0.125, 0.112, 0.098, 0.080, 0.058, 0.034].map(function (r) {
        return r * serpGirth;
      });
      var pelvisY = 0.88;
      if (rigNodes['Pelvis']) {
        rigNodes['Pelvis'].position.set(0, pelvisY, 0);
      }
      // World target coordinates for Serpent_1..Serpent_8 so ventral surface touches y = 0.000
      var sLen = serpLen;
      var targets = [
        [0.0, pelvisY - 0.28, -0.06 * sLen],
        [0.02 * sLen, Math.max(baseRadii[1] + 0.16, pelvisY - 0.56), -0.18 * sLen],
        [0.08 * sLen, baseRadii[2], -0.34 * sLen],
        [0.32 * sLen, baseRadii[3], -0.54 * sLen],
        [0.44 * sLen, baseRadii[4], -0.82 * sLen],
        [0.24 * sLen, baseRadii[5], -1.06 * sLen],
        [-0.08 * sLen, baseRadii[6], -1.16 * sLen],
        [-0.32 * sLen, baseRadii[7], -1.04 * sLen]
      ];
      var prev = [0, pelvisY, 0];
      for (var i = 0; i < 8; i++) {
        var node = rigNodes['Serpent_' + (i + 1)];
        var tgt = targets[i];
        if (node) {
          node.position.set(tgt[0] - prev[0], tgt[1] - prev[1], tgt[2] - prev[2]);
        }
        prev = tgt;
      }
      return { barrelPitch: 0, foreLen: 0, hindLen: 0, pelvisY: pelvisY, coilRadii: baseRadii, coilTargets: targets };
    }

    return { barrelPitch: 0, foreLen: 0, hindLen: 0, pelvisY: 1.006 };
  }

  return {
    BODY_PLANS: BODY_PLANS,
    LEG_STYLES: LEG_STYLES,
    PLAN_RIGS: PLAN_RIGS,
    PLAN_EXCLUDED_SLOTS: PLAN_EXCLUDED_SLOTS,
    PLAN_SLIDER_SUPPORT: PLAN_SLIDER_SUPPORT,
    DEFAULT_PLAN_PARAMS: DEFAULT_PLAN_PARAMS,
    getRigKey: getRigKey,
    getRigHierarchy: getRigHierarchy,
    getExcludedSlots: getExcludedSlots,
    isSliderSupported: isSliderSupported,
    solveGroundContact: solveGroundContact
  };
}));
