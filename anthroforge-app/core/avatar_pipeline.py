"""Unified social-VR (VRChat PC / Mobile) and VRM avatar export pipeline.

Implements the shared rig, morph, consolidation, VRM packaging, and automated
export-gate contract across AnthroForge Core, Blender, and Web:

- Canonical 54-bone Unity/VRM Humanoid rig (clavicles, eyes, jaw, 30 fingers)
  plus Root and furry secondary-motion bones (Ear_L, Ear_R, Tail_1..3) with
  zero internal ``bone_`` prefixes.
- 24 FACS fine expression morphs + 12 spoken visemes (+ unilateral blinks)
  restricted to the Head mesh on VRChat PC / VRM (0 morphs on Body).
- Platform consolidation:
  * ``vrchat-pc``: <= 2 skinned meshes (Body + Head), <= 8 materials,
    <= 70,000 tris, <= 64 head morphs.
  * ``vrchat-mobile``: 1 skinned mesh, 1 shared material with <= 1024px atlas,
    <= 15,000 tris, <= 16 core morphs, <= 10 MB compressed.
  * ``vrm``: VRM 0.x binary (.vrm) with 54 Humanoid mappings, firstPerson
    eye-gaze bounds, blendShapeMaster groups (neutral, blink, gaze, 5 vowel
    visemes, emotions), and secondaryAnimation SpringBone chains.
- Automated export gate blocking packages that exceed target caps, contain
  non-finite vertices, drop skin weights, or miss Humanoid/VRM contracts, and
  predicting VRChat PC & Mobile performance ranks before download.
"""

from __future__ import annotations

import json
import math
import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np

from .errors import GeometryError
from .geometry import _cross3, _unit_rows, export_head_positions, export_positions

# ---------------------------------------------------------------------------
# 1. Canonical 54-Bone Humanoid Rig Contract (shared with Web & Blender)
# ---------------------------------------------------------------------------

# (canonical_joint_name, vrm_humanoid_slot, parent_name)
HUMANOID_54_SPEC: tuple[tuple[str, str, str], ...] = (
    # Spine / Torso / Head (8)
    ("Hips", "hips", "Root"),
    ("Spine", "spine", "Hips"),
    ("Chest", "chest", "Spine"),
    ("Neck", "neck", "Chest"),
    ("Head", "head", "Neck"),
    ("Jaw", "jaw", "Head"),
    ("LeftEye", "leftEye", "Head"),
    ("RightEye", "rightEye", "Head"),
    # Left Arm (4 — includes clavicle)
    ("LeftShoulder", "leftShoulder", "Chest"),
    ("LeftUpperArm", "leftUpperArm", "LeftShoulder"),
    ("LeftLowerArm", "leftLowerArm", "LeftUpperArm"),
    ("LeftHand", "leftHand", "LeftLowerArm"),
    # Right Arm (4 — includes clavicle)
    ("RightShoulder", "rightShoulder", "Chest"),
    ("RightUpperArm", "rightUpperArm", "RightShoulder"),
    ("RightLowerArm", "rightLowerArm", "RightUpperArm"),
    ("RightHand", "rightHand", "RightLowerArm"),
    # Left Leg (4)
    ("LeftUpperLeg", "leftUpperLeg", "Hips"),
    ("LeftLowerLeg", "leftLowerLeg", "LeftUpperLeg"),
    ("LeftFoot", "leftFoot", "LeftLowerLeg"),
    ("LeftToes", "leftToes", "LeftFoot"),
    # Right Leg (4)
    ("RightUpperLeg", "rightUpperLeg", "Hips"),
    ("RightLowerLeg", "rightLowerLeg", "RightUpperLeg"),
    ("RightFoot", "rightFoot", "RightLowerLeg"),
    ("RightToes", "rightToes", "RightFoot"),
    # Left Fingers (15)
    ("LeftThumbProximal", "leftThumbProximal", "LeftHand"),
    ("LeftThumbIntermediate", "leftThumbIntermediate", "LeftThumbProximal"),
    ("LeftThumbDistal", "leftThumbDistal", "LeftThumbIntermediate"),
    ("LeftIndexProximal", "leftIndexProximal", "LeftHand"),
    ("LeftIndexIntermediate", "leftIndexIntermediate", "LeftIndexProximal"),
    ("LeftIndexDistal", "leftIndexDistal", "LeftIndexIntermediate"),
    ("LeftMiddleProximal", "leftMiddleProximal", "LeftHand"),
    ("LeftMiddleIntermediate", "leftMiddleIntermediate", "LeftMiddleProximal"),
    ("LeftMiddleDistal", "leftMiddleDistal", "LeftMiddleIntermediate"),
    ("LeftRingProximal", "leftRingProximal", "LeftHand"),
    ("LeftRingIntermediate", "leftRingIntermediate", "LeftRingProximal"),
    ("LeftRingDistal", "leftRingDistal", "LeftRingIntermediate"),
    ("LeftLittleProximal", "leftLittleProximal", "LeftHand"),
    ("LeftLittleIntermediate", "leftLittleIntermediate", "LeftLittleProximal"),
    ("LeftLittleDistal", "leftLittleDistal", "LeftLittleIntermediate"),
    # Right Fingers (15)
    ("RightThumbProximal", "rightThumbProximal", "RightHand"),
    ("RightThumbIntermediate", "rightThumbIntermediate", "RightThumbProximal"),
    ("RightThumbDistal", "rightThumbDistal", "RightThumbIntermediate"),
    ("RightIndexProximal", "rightIndexProximal", "RightHand"),
    ("RightIndexIntermediate", "rightIndexIntermediate", "RightIndexProximal"),
    ("RightIndexDistal", "rightIndexDistal", "RightIndexIntermediate"),
    ("RightMiddleProximal", "rightMiddleProximal", "RightHand"),
    ("RightMiddleIntermediate", "rightMiddleIntermediate", "RightMiddleProximal"),
    ("RightMiddleDistal", "rightMiddleDistal", "RightMiddleIntermediate"),
    ("RightRingProximal", "rightRingProximal", "RightHand"),
    ("RightRingIntermediate", "rightRingIntermediate", "RightRingProximal"),
    ("RightRingDistal", "rightRingDistal", "RightRingIntermediate"),
    ("RightLittleProximal", "rightLittleProximal", "RightHand"),
    ("RightLittleIntermediate", "rightLittleIntermediate", "RightLittleProximal"),
    ("RightLittleDistal", "rightLittleDistal", "RightLittleIntermediate"),
)

EXTRA_FURRY_SPEC: tuple[tuple[str, str], ...] = (
    ("Ear_L", "Head"),
    ("Ear_R", "Head"),
    ("Tail_1", "Hips"),
    ("Tail_2", "Tail_1"),
    ("Tail_3", "Tail_2"),
)

HUMANOID_54_BONES: tuple[str, ...] = tuple(name for name, _, _ in HUMANOID_54_SPEC)
VRM_HUMANOID_SLOTS: tuple[str, ...] = tuple(slot for _, slot, _ in HUMANOID_54_SPEC)
CANONICAL_TO_VRM_SLOT: dict[str, str] = {name: slot for name, slot, _ in HUMANOID_54_SPEC}
VRM_SLOT_TO_CANONICAL: dict[str, str] = {slot: name for name, slot, _ in HUMANOID_54_SPEC}

CANONICAL_RIG_NAMES: tuple[str, ...] = (
    ("Root",) + HUMANOID_54_BONES + tuple(name for name, _ in EXTRA_FURRY_SPEC)
)
CANONICAL_RIG_PARENTS: dict[str, str | None] = {
    "Root": None,
    **{name: parent for name, _, parent in HUMANOID_54_SPEC},
    **{name: parent for name, parent in EXTRA_FURRY_SPEC},
}

# ---------------------------------------------------------------------------
# 2. 24 FACS Fine Morphs + 12 Spoken Visemes + Unilateral Blinks
# ---------------------------------------------------------------------------

FACS_24_TARGETS: tuple[str, ...] = (
    "BrowInnerRaise",
    "BrowOuterRaise",
    "BrowLower",
    "LidRaise",
    "LidTighten",
    "CheekRaise",
    "Blink",
    "NoseWrinkle",
    "LipLift",
    "WhiskerPad",
    "LipCornerPull",
    "LipCornerDepress",
    "LipPucker",
    "LipTighten",
    "LipStretch",
    "ChinRaise",
    "LowerLipDepress",
    "JawOpen",
    "JawShift",
    "JawProtrude",
    "EarForward",
    "EarBack",
    "EarFlatten",
    "EarSwivel",
)

VISEME_12_TARGETS: tuple[str, ...] = (
    "vrc.v_pp",   # MBP
    "vrc.v_ff",   # FV
    "vrc.v_th",   # TH
    "vrc.v_dd",   # LNTD
    "vrc.v_kk",   # KG
    "vrc.v_ss",   # S
    "vrc.v_ch",   # CH
    "vrc.v_rr",   # R
    "vrc.v_aa",   # AA
    "vrc.v_ih",   # EE / I
    "vrc.v_oh",   # OH
    "vrc.v_ou",   # OO / U
)

EXTRA_BLINK_TARGETS: tuple[str, ...] = ("Blink_L", "Blink_R")

ALL_HEAD_MORPH_TARGETS: tuple[str, ...] = (
    FACS_24_TARGETS + VISEME_12_TARGETS + EXTRA_BLINK_TARGETS
)

MOBILE_16_MORPH_TARGETS: tuple[str, ...] = (
    "Blink",
    "Blink_L",
    "Blink_R",
    "BrowInnerRaise",
    "BrowLower",
    "LidRaise",
    "LipCornerPull",
    "LipCornerDepress",
    "JawOpen",
    "vrc.v_aa",
    "vrc.v_ih",
    "vrc.v_ou",
    "vrc.v_oh",
    "vrc.v_pp",
    "vrc.v_ff",
    "vrc.v_ss",
)

# VRM 0.x BlendShapeGroup presets -> list of (morph_name, weight_0_to_100)
VRM_BLEND_SHAPE_GROUPS: tuple[tuple[str, str, tuple[tuple[str, float], ...]], ...] = (
    ("Neutral", "neutral", ()),
    ("Blink", "blink", (("Blink", 100.0),)),
    ("Blink_L", "blink_l", (("Blink_L", 100.0),)),
    ("Blink_R", "blink_r", (("Blink_R", 100.0),)),
    ("A", "a", (("vrc.v_aa", 100.0),)),
    ("I", "i", (("vrc.v_ih", 100.0),)),
    ("U", "u", (("vrc.v_ou", 100.0),)),
    ("E", "e", (("vrc.v_ih", 65.0), ("vrc.v_aa", 35.0))),
    ("O", "o", (("vrc.v_oh", 100.0),)),
    ("Joy", "joy", (("CheekRaise", 80.0), ("LipCornerPull", 75.0), ("LidTighten", 25.0), ("EarForward", 45.0))),
    ("Angry", "angry", (("BrowLower", 90.0), ("LidTighten", 70.0), ("LipTighten", 65.0), ("NoseWrinkle", 35.0))),
    ("Sorrow", "sorrow", (("BrowInnerRaise", 65.0), ("LipCornerDepress", 60.0), ("EarBack", 45.0), ("ChinRaise", 35.0))),
    ("Fun", "fun", (("LipCornerPull", 65.0), ("CheekRaise", 55.0), ("JawOpen", 25.0))),
    ("Surprised", "unknown", (("LidRaise", 85.0), ("BrowOuterRaise", 80.0), ("BrowInnerRaise", 70.0), ("JawOpen", 55.0))),
    ("LookUp", "lookup", (("LidRaise", 25.0), ("BrowOuterRaise", 15.0))),
    ("LookDown", "lookdown", (("LidTighten", 20.0),)),
    ("LookLeft", "lookleft", (("EarSwivel", 15.0),)),
    ("LookRight", "lookright", (("EarSwivel", 15.0),)),
)

# ---------------------------------------------------------------------------
# 3. Platform Budgets & VRChat Performance Ranking (STANDARDS.md)
# ---------------------------------------------------------------------------

VALID_EXPORT_PROFILES: tuple[str, ...] = ("glb", "vrchat-pc", "vrchat-mobile", "vrm")

VRCHAT_PC_THRESHOLDS: dict[str, tuple[int, int, int, int]] = {
    # (Excellent, Good, Medium, Poor)
    "triangles": (32_000, 70_000, 70_000, 70_000),
    "skinned_meshes": (1, 2, 8, 16),
    "basic_meshes": (4, 8, 16, 24),
    "materials": (4, 8, 16, 32),
    "bones": (75, 150, 256, 400),
}

VRCHAT_MOBILE_THRESHOLDS: dict[str, tuple[int, int, int, int]] = {
    "triangles": (7_500, 10_000, 15_000, 20_000),
    "skinned_meshes": (1, 1, 2, 2),
    "basic_meshes": (1, 1, 2, 2),
    "materials": (1, 1, 2, 4),
    "bones": (75, 90, 150, 150),
}

RANK_ORDER: tuple[str, ...] = ("Excellent", "Good", "Medium", "Poor", "Very Poor")

PROFILE_LIMITS: dict[str, dict[str, Any]] = {
    "vrchat-pc": {
        "max_skinned_meshes": 2,
        "max_materials": 8,
        "max_triangles": 70_000,
        "max_bones": 150,
        "max_head_morphs": 64,
        "max_body_morphs": 0,
        "max_influences": 4,
        "max_file_bytes": 25 * 1024 * 1024,
        "require_humanoid_54": True,
        "require_vrm": False,
    },
    "vrchat-mobile": {
        "max_skinned_meshes": 1,
        "max_materials": 1,
        "max_triangles": 15_000,
        "max_bones": 90,
        "max_head_morphs": 24,
        "max_body_morphs": 24,
        "max_influences": 4,
        "max_file_bytes": 10 * 1024 * 1024,
        "max_texture_px": 1024,
        "require_humanoid_54": True,
        "require_vrm": False,
    },
    "vrm": {
        "max_skinned_meshes": 2,
        "max_materials": 8,
        "max_triangles": 70_000,
        "max_bones": 150,
        "max_head_morphs": 64,
        "max_body_morphs": 0,
        "max_influences": 4,
        "max_file_bytes": 25 * 1024 * 1024,
        "require_humanoid_54": True,
        "require_vrm": True,
    },
}


def _stat_rank(value: int, thresholds: tuple[int, int, int, int]) -> str:
    for idx, cap in enumerate(thresholds):
        if value <= cap:
            return RANK_ORDER[idx]
    return "Very Poor"


def predict_vrchat_rank(stats: dict[str, Any], platform: str = "pc") -> dict[str, Any]:
    """Predict VRChat Avatar Performance Rank (Excellent..Very Poor)."""
    table = VRCHAT_MOBILE_THRESHOLDS if platform == "mobile" else VRCHAT_PC_THRESHOLDS
    per_stat: dict[str, str] = {}
    worst_idx = 0
    for key, thresholds in table.items():
        val = int(stats.get(key, 0))
        r = _stat_rank(val, thresholds)
        per_stat[key] = r
        worst_idx = max(worst_idx, RANK_ORDER.index(r))
    return {
        "platform": platform,
        "overall": RANK_ORDER[worst_idx],
        "per_stat": per_stat,
        "visible_by_default": (worst_idx <= 2) if platform == "mobile" else True,
    }


# ---------------------------------------------------------------------------
# 4. Canonical Rig Placement & 4-Bone Normalized LBS Skinning
# ---------------------------------------------------------------------------

def build_canonical_rig(
    body_gltf_pos: np.ndarray,
    head_gltf_pos: np.ndarray | None = None,
) -> tuple[list[str], dict[str, np.ndarray], list[list[float]], np.ndarray]:
    """Fit the 60-bone canonical rig (Root + 54 Humanoid + 5 Furry) to the
    avatar's glTF-space (+Y up, +Z forward) vertex bounds.

    Returns ``(joint_names, world_pos_map, local_translations, inverse_bind_matrices)``.
    """
    bmin = body_gltf_pos.min(axis=0).astype(np.float64)
    bmax = body_gltf_pos.max(axis=0).astype(np.float64)
    y0 = float(bmin[1])
    height = max(float(bmax[1] - bmin[1]), 0.5)
    half_x = max(float(max(abs(bmin[0]), abs(bmax[0]))), 0.25)
    z_mid = float(0.5 * (bmin[2] + bmax[2]))

    if head_gltf_pos is not None and len(head_gltf_pos):
        hmin = head_gltf_pos.min(axis=0).astype(np.float64)
        hmax = head_gltf_pos.max(axis=0).astype(np.float64)
        h_ctr = 0.5 * (hmin + hmax)
        h_ext = np.maximum(hmax - hmin, 0.08)
        head_y = float(hmin[1] + 0.35 * h_ext[1])
        head_z = float(h_ctr[2])
        neck_y = float(hmin[1] + 0.05 * h_ext[1])
        jaw_pos = np.array([0.0, hmin[1] + 0.22 * h_ext[1], h_ctr[2] + 0.22 * h_ext[2]])
        eye_y = float(hmin[1] + 0.58 * h_ext[1])
        eye_z = float(h_ctr[2] + 0.28 * h_ext[2])
        eye_x = float(0.16 * h_ext[0])
        ear_y = float(hmin[1] + 0.78 * h_ext[1])
        ear_z = float(h_ctr[2] - 0.08 * h_ext[2])
        ear_x = float(0.32 * h_ext[0])
    else:
        neck_y = y0 + 0.82 * height
        head_y = y0 + 0.88 * height
        head_z = z_mid + 0.02 * height
        jaw_pos = np.array([0.0, y0 + 0.85 * height, head_z + 0.06 * height])
        eye_y = y0 + 0.92 * height
        eye_z = head_z + 0.07 * height
        eye_x = 0.035 * height
        ear_y = y0 + 0.96 * height
        ear_z = head_z - 0.02 * height
        ear_x = 0.06 * height

    hips_y = y0 + 0.52 * height
    spine_y = y0 + 0.62 * height
    chest_y = y0 + 0.73 * height
    sh_y = y0 + 0.79 * height
    arm_y = y0 + 0.77 * height
    elbow_y = y0 + 0.63 * height
    hand_y = y0 + 0.51 * height

    clv_x = min(0.08 * height, 0.22 * half_x)
    uarm_x = min(0.17 * height, 0.42 * half_x)
    larm_x = min(0.28 * height, 0.68 * half_x)
    hand_x = min(0.38 * height, 0.90 * half_x)

    hip_x = 0.065 * height
    knee_y = y0 + 0.28 * height
    foot_y = y0 + 0.05 * height
    toe_y = y0 + 0.015 * height

    world: dict[str, np.ndarray] = {
        "Root": np.array([0.0, y0, z_mid], dtype=np.float64),
        "Hips": np.array([0.0, hips_y, z_mid], dtype=np.float64),
        "Spine": np.array([0.0, spine_y, z_mid], dtype=np.float64),
        "Chest": np.array([0.0, chest_y, z_mid], dtype=np.float64),
        "Neck": np.array([0.0, neck_y, head_z - 0.01], dtype=np.float64),
        "Head": np.array([0.0, head_y, head_z], dtype=np.float64),
        "Jaw": jaw_pos.astype(np.float64),
        "LeftEye": np.array([eye_x, eye_y, eye_z], dtype=np.float64),
        "RightEye": np.array([-eye_x, eye_y, eye_z], dtype=np.float64),
        "Ear_L": np.array([ear_x, ear_y, ear_z], dtype=np.float64),
        "Ear_R": np.array([-ear_x, ear_y, ear_z], dtype=np.float64),
        "Tail_1": np.array([0.0, hips_y - 0.02 * height, z_mid - 0.09 * height], dtype=np.float64),
        "Tail_2": np.array([0.0, hips_y - 0.05 * height, z_mid - 0.22 * height], dtype=np.float64),
        "Tail_3": np.array([0.0, hips_y - 0.03 * height, z_mid - 0.35 * height], dtype=np.float64),
    }

    for side, sgn in (("Left", 1.0), ("Right", -1.0)):
        world[f"{side}Shoulder"] = np.array([sgn * clv_x, sh_y, z_mid], dtype=np.float64)
        world[f"{side}UpperArm"] = np.array([sgn * uarm_x, arm_y, z_mid], dtype=np.float64)
        world[f"{side}LowerArm"] = np.array([sgn * larm_x, elbow_y, z_mid - 0.01 * height], dtype=np.float64)
        hand_p = np.array([sgn * hand_x, hand_y, z_mid + 0.01 * height], dtype=np.float64)
        world[f"{side}Hand"] = hand_p

        world[f"{side}UpperLeg"] = np.array([sgn * hip_x, hips_y - 0.04 * height, z_mid], dtype=np.float64)
        world[f"{side}LowerLeg"] = np.array([sgn * hip_x, knee_y, z_mid + 0.01 * height], dtype=np.float64)
        world[f"{side}Foot"] = np.array([sgn * hip_x, foot_y, z_mid - 0.01 * height], dtype=np.float64)
        world[f"{side}Toes"] = np.array([sgn * hip_x, toe_y, z_mid + 0.07 * height], dtype=np.float64)

        # 15 articulated finger joints per hand
        finger_offsets = (
            ("Thumb", 0.022, -0.015, 0.028),
            ("Index", 0.045, -0.020, 0.016),
            ("Middle", 0.048, -0.022, 0.004),
            ("Ring", 0.045, -0.020, -0.008),
            ("Little", 0.040, -0.018, -0.019),
        )
        seg_step = 0.018 * (height / 1.7)
        for fname, dx, dy, dz in finger_offsets:
            scale = height / 1.7
            p1 = hand_p + np.array([sgn * dx * scale, dy * scale, dz * scale], dtype=np.float64)
            dir_v = np.array([sgn * 0.85, -0.45, 0.25 if fname == "Thumb" else 0.0], dtype=np.float64)
            dir_v /= np.linalg.norm(dir_v)
            p2 = p1 + dir_v * seg_step
            p3 = p2 + dir_v * (seg_step * 0.85)
            world[f"{side}{fname}Proximal"] = p1
            world[f"{side}{fname}Intermediate"] = p2
            world[f"{side}{fname}Distal"] = p3

    names = list(CANONICAL_RIG_NAMES)
    local_translations: list[list[float]] = []
    ibms = np.zeros((len(names), 16), dtype=np.float32)

    for idx, name in enumerate(names):
        parent = CANONICAL_RIG_PARENTS[name]
        wpos = world[name]
        if parent is None:
            lpos = wpos
        else:
            lpos = wpos - world[parent]
        local_translations.append([float(lpos[0]), float(lpos[1]), float(lpos[2])])
        # Column-major 4x4 inverse bind matrix (pure translation -wpos)
        m = np.eye(4, dtype=np.float32)
        m[0, 3] = -float(wpos[0])
        m[1, 3] = -float(wpos[1])
        m[2, 3] = -float(wpos[2])
        ibms[idx] = m.T.reshape(16)

    return names, world, local_translations, ibms


def compute_skin_weights(
    positions: np.ndarray,
    joint_names: list[str],
    joint_world: dict[str, np.ndarray],
    *,
    is_head_mesh: bool = False,
    max_influences: int = 4,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute finite, normalized 4-bone LBS ``(JOINTS_0, WEIGHTS_0)`` arrays.

    Returns ``(joints_uint16 (N, 4), weights_float32 (N, 4))``.
    """
    n = len(positions)
    if is_head_mesh:
        allowed = [
            i for i, nm in enumerate(joint_names)
            if nm in ("Head", "Neck", "Jaw", "LeftEye", "RightEye", "Ear_L", "Ear_R")
        ]
    else:
        # Exclude Root and Eye/Ear/Jaw bones from body skinning
        excluded = {"Root", "LeftEye", "RightEye", "Ear_L", "Ear_R", "Jaw"}
        allowed = [i for i, nm in enumerate(joint_names) if nm not in excluded]

    j_idx = np.array(allowed, dtype=np.int32)
    j_pos = np.stack([joint_world[joint_names[i]] for i in allowed], axis=0)  # (K, 3)

    # Squared distance (N, K)
    diff = positions[:, None, :].astype(np.float64) - j_pos[None, :, :]
    dist2 = np.einsum("nki,nki->nk", diff, diff)

    k_take = min(max_influences, len(allowed))
    # argpartition for top-k nearest joints per vertex
    part = np.argpartition(dist2, kth=k_take - 1, axis=1)[:, :k_take]
    rows = np.arange(n)[:, None]
    d2_sel = dist2[rows, part]

    # Sort selected k by distance ascending
    order = np.argsort(d2_sel, axis=1)
    part = part[rows, order]
    d2_sel = d2_sel[rows, order]

    sigma = 0.055 if is_head_mesh else 0.14
    w_raw = np.exp(-d2_sel / (2.0 * sigma * sigma))
    # Prune tiny weights < 1e-3 (except nearest bone)
    w_raw[:, 1:] = np.where(w_raw[:, 1:] < 1e-3, 0.0, w_raw[:, 1:])
    w_sum = w_raw.sum(axis=1, keepdims=True)
    # Guarantee no zero-weight vertices
    zero_mask = (w_sum[:, 0] <= 1e-12) | ~np.isfinite(w_sum[:, 0])
    if zero_mask.any():
        w_raw[zero_mask] = 0.0
        w_raw[zero_mask, 0] = 1.0
        w_sum = w_raw.sum(axis=1, keepdims=True)
    w_norm = (w_raw / w_sum).astype(np.float32)

    joints_out = np.zeros((n, 4), dtype=np.uint16)
    weights_out = np.zeros((n, 4), dtype=np.float32)
    joints_out[:, :k_take] = j_idx[part].astype(np.uint16)
    weights_out[:, :k_take] = w_norm
    # Re-normalize in float32 to eliminate rounding drift
    s32 = weights_out.sum(axis=1, keepdims=True)
    weights_out = np.divide(weights_out, s32, out=weights_out, where=s32 > 0)
    return joints_out, weights_out


# ---------------------------------------------------------------------------
# 5. Procedural 24 FACS + 12 Viseme Head Morph Targets
# ---------------------------------------------------------------------------

def generate_head_morph_targets(
    positions: np.ndarray,
    *,
    mobile: bool = False,
) -> list[tuple[str, np.ndarray]]:
    """Generate anatomically localized head morph targets (POSITION deltas)
    for all 24 FACS fine sliders + 12 spoken visemes + Blink_L/Blink_R
    (or the 16-target mobile subset when ``mobile=True``).
    """
    pos = np.asarray(positions, dtype=np.float64)
    pmin = pos.min(axis=0)
    pmax = pos.max(axis=0)
    ctr = 0.5 * (pmin + pmax)
    ext = np.maximum(pmax - pmin, 1e-3)
    # Normalized local head coordinates in [-1, 1]
    nx = (pos[:, 0] - ctr[0]) / (0.5 * ext[0])
    ny = (pos[:, 1] - ctr[1]) / (0.5 * ext[1])
    nz = (pos[:, 2] - ctr[2]) / (0.5 * ext[2])
    scale = float(np.mean(ext)) * 0.045  # ~8-12 mm typical anatomical excursion

    def gauss(x0: float, y0: float, z0: float, sx: float, sy: float, sz: float) -> np.ndarray:
        return np.exp(-0.5 * (((nx - x0) / sx) ** 2 + ((ny - y0) / sy) ** 2 + ((nz - z0) / sz) ** 2))

    def sym_gauss(x0: float, y0: float, z0: float, sx: float, sy: float, sz: float) -> np.ndarray:
        return np.maximum(gauss(x0, y0, z0, sx, sy, sz), gauss(-x0, y0, z0, sx, sy, sz))

    # Region masks
    m_brow_in = sym_gauss(0.18, 0.30, 0.55, 0.18, 0.14, 0.35)
    m_brow_out = sym_gauss(0.42, 0.28, 0.45, 0.20, 0.14, 0.35)
    m_brow_all = np.maximum(m_brow_in, m_brow_out)
    m_eye_l = gauss(0.30, 0.16, 0.55, 0.18, 0.14, 0.30)
    m_eye_r = gauss(-0.30, 0.16, 0.55, 0.18, 0.14, 0.30)
    m_eye_both = np.maximum(m_eye_l, m_eye_r)
    m_upper_lid = np.where(ny > 0.16, m_eye_both, 0.0)
    m_lower_lid = np.where(ny <= 0.16, m_eye_both, 0.0)
    m_cheek = sym_gauss(0.42, -0.05, 0.45, 0.24, 0.20, 0.35)
    m_nose = gauss(0.0, 0.02, 0.72, 0.22, 0.16, 0.30)
    m_whisker = sym_gauss(0.24, -0.14, 0.72, 0.20, 0.16, 0.28)
    m_upper_lip = gauss(0.0, -0.18, 0.72, 0.34, 0.12, 0.32)
    m_lower_lip = gauss(0.0, -0.32, 0.68, 0.32, 0.14, 0.32)
    m_mouth_corners = sym_gauss(0.32, -0.24, 0.62, 0.18, 0.14, 0.30)
    m_mouth_all = np.maximum(m_upper_lip, m_lower_lip)
    m_chin = gauss(0.0, -0.45, 0.55, 0.28, 0.18, 0.35)
    m_jaw = np.where((ny < -0.18) & (nz > -0.1), np.clip((-ny - 0.18) / 0.55, 0.0, 1.0), 0.0)
    m_ear = sym_gauss(0.65, 0.55, -0.05, 0.35, 0.35, 0.40)

    def delta(mx: np.ndarray, dx: float = 0.0, dy: float = 0.0, dz: float = 0.0) -> np.ndarray:
        out = np.zeros_like(pos, dtype=np.float32)
        out[:, 0] = (mx * (dx * scale)).astype(np.float32)
        out[:, 1] = (mx * (dy * scale)).astype(np.float32)
        out[:, 2] = (mx * (dz * scale)).astype(np.float32)
        return out

    def radial_x(mx: np.ndarray, dx: float, dy: float = 0.0, dz: float = 0.0) -> np.ndarray:
        sgn = np.sign(nx)
        out = np.zeros_like(pos, dtype=np.float32)
        out[:, 0] = (mx * sgn * (dx * scale)).astype(np.float32)
        out[:, 1] = (mx * (dy * scale)).astype(np.float32)
        out[:, 2] = (mx * (dz * scale)).astype(np.float32)
        return out

    facs_map: dict[str, np.ndarray] = {
        "BrowInnerRaise": delta(m_brow_in, dy=0.85, dz=0.15),
        "BrowOuterRaise": delta(m_brow_out, dy=0.70, dz=0.10),
        "BrowLower": radial_x(m_brow_all, dx=-0.35, dy=-0.75, dz=0.20),
        "LidRaise": delta(m_upper_lid, dy=0.75, dz=-0.10),
        "LidTighten": delta(m_lower_lid, dy=0.55, dz=0.10),
        "CheekRaise": radial_x(m_cheek, dx=0.25, dy=0.65, dz=0.35),
        "Blink": delta(m_upper_lid, dy=-0.85) + delta(m_lower_lid, dy=0.35),
        "Blink_L": delta(np.where(ny > 0.16, m_eye_l, 0.0), dy=-0.85)
        + delta(np.where(ny <= 0.16, m_eye_l, 0.0), dy=0.35),
        "Blink_R": delta(np.where(ny > 0.16, m_eye_r, 0.0), dy=-0.85)
        + delta(np.where(ny <= 0.16, m_eye_r, 0.0), dy=0.35),
        "NoseWrinkle": delta(m_nose, dy=0.55, dz=-0.20),
        "LipLift": delta(m_upper_lip, dy=0.70, dz=0.25),
        "WhiskerPad": radial_x(m_whisker, dx=0.30, dy=0.10, dz=0.65),
        "LipCornerPull": radial_x(m_mouth_corners, dx=0.55, dy=0.65, dz=-0.30),
        "LipCornerDepress": radial_x(m_mouth_corners, dx=-0.15, dy=-0.65, dz=-0.10),
        "LipPucker": radial_x(m_mouth_all, dx=-0.55, dy=0.0, dz=0.75),
        "LipTighten": delta(m_upper_lip, dy=-0.35, dz=-0.20) + delta(m_lower_lip, dy=0.35, dz=-0.20),
        "LipStretch": radial_x(m_mouth_corners, dx=0.75, dy=0.0, dz=-0.25),
        "ChinRaise": delta(m_chin, dy=0.60, dz=0.35),
        "LowerLipDepress": delta(m_lower_lip, dy=-0.70, dz=0.20),
        "JawOpen": delta(m_jaw, dy=-1.35, dz=-0.25),
        "JawShift": delta(m_jaw, dx=0.75),
        "JawProtrude": delta(m_jaw, dz=0.70),
        "EarForward": delta(m_ear, dy=0.25, dz=0.95),
        "EarBack": delta(m_ear, dy=-0.20, dz=-0.95),
        "EarFlatten": radial_x(m_ear, dx=0.45, dy=-0.85, dz=-0.65),
        "EarSwivel": radial_x(m_ear, dx=0.85, dy=-0.15, dz=-0.20),
    }

    # 12 spoken visemes composed cleanly from the FACS vectors (expression-system.md §5)
    viseme_recipes: dict[str, tuple[tuple[str, float], ...]] = {
        "vrc.v_pp": (("LipTighten", 0.65),),
        "vrc.v_ff": (("JawOpen", 0.12), ("ChinRaise", 0.40), ("LowerLipDepress", 0.25)),
        "vrc.v_th": (("JawOpen", 0.18), ("LipCornerPull", 0.12)),
        "vrc.v_dd": (("JawOpen", 0.22),),
        "vrc.v_kk": (("JawOpen", 0.32),),
        "vrc.v_ss": (("JawOpen", 0.15), ("LipStretch", 0.35)),
        "vrc.v_ch": (("JawOpen", 0.25), ("LipPucker", 0.40), ("LipStretch", 0.15)),
        "vrc.v_rr": (("JawOpen", 0.30), ("LipPucker", 0.28)),
        "vrc.v_aa": (("JawOpen", 0.75), ("LowerLipDepress", 0.20)),
        "vrc.v_ih": (("JawOpen", 0.25), ("LipCornerPull", 0.45), ("LipStretch", 0.22)),
        "vrc.v_oh": (("JawOpen", 0.48), ("LipPucker", 0.55)),
        "vrc.v_ou": (("JawOpen", 0.22), ("LipPucker", 0.85)),
    }
    for vname, recipe in viseme_recipes.items():
        acc = np.zeros_like(pos, dtype=np.float32)
        for fname, w in recipe:
            acc += facs_map[fname] * float(w)
        facs_map[vname] = acc

    ordered = MOBILE_16_MORPH_TARGETS if mobile else ALL_HEAD_MORPH_TARGETS
    return [(name, facs_map[name]) for name in ordered]


# ---------------------------------------------------------------------------
# 6. Mesh Consolidation, Mobile Decimation, & Compact PNG Atlas
# ---------------------------------------------------------------------------

def merge_mesh_parts(
    parts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Concatenate multiple mesh dicts into one single skinned mesh."""
    pos_list, tri_list, col_list, uv_list, j_list, w_list = [], [], [], [], [], []
    v_off = 0
    for p in parts:
        pos = np.asarray(p["positions"], dtype=np.float32)
        tris = np.asarray(p["triangles"], dtype=np.uint32) + v_off
        n = len(pos)
        pos_list.append(pos)
        tri_list.append(tris)
        col_list.append(
            np.asarray(p["colors"], dtype=np.float32)
            if p.get("colors") is not None
            else np.tile(np.array([0.62, 0.58, 0.55, 1.0], dtype=np.float32), (n, 1))
        )
        uv_list.append(
            np.asarray(p["uvs"], dtype=np.float32)
            if p.get("uvs") is not None
            else np.full((n, 2), 0.5, dtype=np.float32)
        )
        if p.get("joints") is not None and p.get("weights") is not None:
            j_list.append(np.asarray(p["joints"], dtype=np.uint16))
            w_list.append(np.asarray(p["weights"], dtype=np.float32))
        v_off += n

    merged: dict[str, Any] = {
        "positions": np.concatenate(pos_list, axis=0),
        "triangles": np.concatenate(tri_list, axis=0),
        "colors": np.concatenate(col_list, axis=0),
        "uvs": np.concatenate(uv_list, axis=0),
    }
    if j_list and len(j_list) == len(parts):
        merged["joints"] = np.concatenate(j_list, axis=0)
        merged["weights"] = np.concatenate(w_list, axis=0)
    return merged


def decimate_mesh_clustering(
    mesh: dict[str, Any],
    target_tris: int = 13_500,
    morphs: list[tuple[str, np.ndarray]] | None = None,
) -> tuple[dict[str, Any], list[tuple[str, np.ndarray]]]:
    """Deterministic spatial-grid vertex-clustering decimation to meet
    mobile triangle budgets (<= 15,000 tris) while preserving skin weights
    (4 normalized influences), vertex colors, UVs, and head morph targets.
    """
    pos = np.asarray(mesh["positions"], dtype=np.float64)
    tris = np.asarray(mesh["triangles"], dtype=np.int64)
    morphs = morphs or []
    if len(tris) <= target_tris:
        return mesh, morphs

    pmin = pos.min(axis=0)
    pmax = pos.max(axis=0)
    span = np.maximum(pmax - pmin, 1e-4)
    max_span = float(span.max())

    # Binary search on grid divisions to land cleanly under target_tris
    lo, hi = 18.0, 260.0
    best_result = None
    for _ in range(14):
        mid = 0.5 * (lo + hi)
        cell = max_span / mid
        ijk = np.floor((pos - pmin) / cell).astype(np.int64)
        # Hash 3D cell keys uniquely
        stride = int(mid) + 4
        keys = (ijk[:, 0] * stride + ijk[:, 1]) * stride + ijk[:, 2]
        _, first_idx, inv = np.unique(keys, return_index=True, return_inverse=True)
        new_tris = inv[tris]
        valid = (
            (new_tris[:, 0] != new_tris[:, 1])
            & (new_tris[:, 1] != new_tris[:, 2])
            & (new_tris[:, 2] != new_tris[:, 0])
        )
        kept = new_tris[valid]
        # Deduplicate identical triangles
        if len(kept) > 0:
            s_kept = np.sort(kept, axis=1)
            nv = len(first_idx)
            tk = (s_kept[:, 0] * nv + s_kept[:, 1]) * nv + s_kept[:, 2]
            _, uniq_t = np.unique(tk, return_index=True)
            kept = kept[uniq_t]
        n_kept = len(kept)
        if n_kept <= target_tris:
            best_result = (first_idx, inv, kept)
            lo = mid  # try finer resolution while staying <= target_tris
        else:
            hi = mid

    if best_result is None:
        # Fallback: coarsest grid
        cell = max_span / lo
        ijk = np.floor((pos - pmin) / cell).astype(np.int64)
        stride = int(lo) + 4
        keys = (ijk[:, 0] * stride + ijk[:, 1]) * stride + ijk[:, 2]
        _, first_idx, inv = np.unique(keys, return_index=True, return_inverse=True)
        new_tris = inv[tris]
        valid = (
            (new_tris[:, 0] != new_tris[:, 1])
            & (new_tris[:, 1] != new_tris[:, 2])
            & (new_tris[:, 2] != new_tris[:, 0])
        )
        kept = new_tris[valid]
    else:
        first_idx, inv, kept = best_result

    nv = len(first_idx)
    counts = np.bincount(inv, minlength=nv).astype(np.float64)[:, None]
    new_pos = np.zeros((nv, 3), dtype=np.float64)
    for c in range(3):
        new_pos[:, c] = np.bincount(inv, weights=pos[:, c], minlength=nv)
    new_pos /= np.maximum(counts, 1.0)

    cols = np.asarray(mesh["colors"], dtype=np.float64)
    new_cols = np.zeros((nv, 4), dtype=np.float64)
    for c in range(4):
        new_cols[:, c] = np.bincount(inv, weights=cols[:, c], minlength=nv)
    new_cols /= np.maximum(counts, 1.0)

    uvs = np.asarray(mesh["uvs"], dtype=np.float64)
    new_uvs = np.zeros((nv, 2), dtype=np.float64)
    for c in range(2):
        new_uvs[:, c] = np.bincount(inv, weights=uvs[:, c], minlength=nv)
    new_uvs /= np.maximum(counts, 1.0)

    # Representative skin weights from cluster seed (already 4-bone normalized)
    new_joints = np.asarray(mesh["joints"], dtype=np.uint16)[first_idx]
    new_weights = np.asarray(mesh["weights"], dtype=np.float32)[first_idx]
    wsum = new_weights.sum(axis=1, keepdims=True)
    new_weights = np.divide(new_weights, wsum, out=new_weights, where=wsum > 0)

    # Remap morph targets by averaging deltas within each vertex cluster
    new_morphs: list[tuple[str, np.ndarray]] = []
    for mname, mdelta in morphs:
        md = np.asarray(mdelta, dtype=np.float64)
        out_d = np.zeros((nv, 3), dtype=np.float64)
        for c in range(3):
            out_d[:, c] = np.bincount(inv, weights=md[:, c], minlength=nv)
        out_d /= np.maximum(counts, 1.0)
        new_morphs.append((mname, out_d.astype(np.float32)))

    out_mesh = {
        "positions": new_pos.astype(np.float32),
        "triangles": kept.astype(np.uint32),
        "colors": new_cols.astype(np.float32),
        "uvs": new_uvs.astype(np.float32),
        "joints": new_joints,
        "weights": new_weights,
    }
    return out_mesh, new_morphs


def build_consolidated_atlas_png(
    swatches_rgb: tuple[tuple[int, int, int], ...] = (
        (158, 148, 140),
        (224, 159, 90),
        (40, 44, 52),
        (235, 228, 215),
    ),
    size: int = 256,
) -> bytes:
    """Create a valid, compact <=1024px RGBA PNG texture atlas using stdlib only."""
    size = min(max(int(size), 16), 1024)
    half = size // 2
    s0, s1, s2, s3 = (swatches_rgb + ((158, 148, 140),) * 4)[:4]
    row_top = (
        bytes([s0[0], s0[1], s0[2], 255]) * half
        + bytes([s1[0], s1[1], s1[2], 255]) * (size - half)
    )
    row_bot = (
        bytes([s2[0], s2[1], s2[2], 255]) * half
        + bytes([s3[0], s3[1], s3[2], 255]) * (size - half)
    )
    raw = (b"\x00" + row_top) * half + (b"\x00" + row_bot) * (size - half)

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, level=6))
        + chunk(b"IEND", b"")
    )


# ---------------------------------------------------------------------------
# 7. Skinned + Morphed GLB & VRM 0.x Binary Serializer
# ---------------------------------------------------------------------------

def _compute_vertex_normals(pos: np.ndarray, idx: np.ndarray) -> np.ndarray:
    n_v = len(pos)
    i0, i1, i2 = idx[:, 0], idx[:, 1], idx[:, 2]
    v0 = pos[i0]
    fn = _cross3(pos[i1] - v0, pos[i2] - v0)
    vn = np.zeros((n_v, 3), dtype=np.float64)
    for c in range(3):
        nc = fn[:, c]
        vn[:, c] = (
            np.bincount(i0, weights=nc, minlength=n_v)
            + np.bincount(i1, weights=nc, minlength=n_v)
            + np.bincount(i2, weights=nc, minlength=n_v)
        )
    return _unit_rows(vn).astype(np.float32)


def write_avatar_glb_or_vrm(
    path: str | Path,
    *,
    profile: str,
    mesh_entries: list[dict[str, Any]],
    joint_names: list[str],
    local_translations: list[list[float]],
    inverse_bind_matrices: np.ndarray,
    materials: list[dict[str, Any]],
    atlas_png: bytes | None = None,
    meta: dict[str, Any] | None = None,
) -> Path:
    """Write a skinned, morphed glTF 2.0 ``.glb`` or VRM 0.x ``.vrm`` binary."""
    def pad4(b: bytes) -> bytes:
        return b + b"\x00" * (-len(b) % 4)

    bin_parts: list[bytes] = []
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    meshes_gltf: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    offset = 0

    def push_bytes(bbytes: bytes, target: int | None = None) -> int:
        nonlocal offset
        raw = pad4(bbytes)
        bv_idx = len(views)
        bv: dict[str, Any] = {
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": len(bbytes),
        }
        if target is not None:
            bv["target"] = target
        views.append(bv)
        bin_parts.append(raw)
        offset += len(raw)
        return bv_idx

    # 1. Build skeleton nodes first so joint node indices are stable
    joint_node_indices: dict[str, int] = {}
    for jname, ltrans in zip(joint_names, local_translations):
        n_idx = len(nodes)
        joint_node_indices[jname] = n_idx
        nodes.append({
            "name": jname,
            "translation": ltrans,
        })
    for jname in joint_names:
        parent = CANONICAL_RIG_PARENTS.get(jname)
        if parent is not None and parent in joint_node_indices:
            p_node = nodes[joint_node_indices[parent]]
            p_node.setdefault("children", []).append(joint_node_indices[jname])

    # Inverse bind matrices accessor
    ibm_arr = np.ascontiguousarray(inverse_bind_matrices, dtype=np.float32)
    bv_ibm = push_bytes(ibm_arr.tobytes())
    acc_ibm = len(accessors)
    accessors.append({
        "bufferView": bv_ibm,
        "componentType": 5126,
        "count": len(joint_names),
        "type": "MAT4",
    })

    skins = [{
        "name": "AnthroForgeHumanoidRig",
        "inverseBindMatrices": acc_ibm,
        "skeleton": joint_node_indices["Root"],
        "joints": [joint_node_indices[j] for j in joint_names],
    }]

    # Optional embedded texture atlas (mobile profile)
    images: list[dict[str, Any]] = []
    textures: list[dict[str, Any]] = []
    samplers: list[dict[str, Any]] = []
    if atlas_png is not None:
        bv_img = push_bytes(atlas_png)
        images.append({"bufferView": bv_img, "mimeType": "image/png", "name": "AvatarAtlas"})
        samplers.append({"magFilter": 9729, "minFilter": 9987, "wrapS": 33071, "wrapT": 33071})
        textures.append({"sampler": 0, "source": 0})

    # 2. Emit skinned mesh primitives & morph targets
    scene_roots = [joint_node_indices["Root"]]
    head_mesh_idx: int | None = None
    head_morph_name_to_idx: dict[str, int] = {}

    for entry in mesh_entries:
        mname = str(entry["name"])
        pos = np.ascontiguousarray(entry["positions"], dtype=np.float32)
        idx = np.ascontiguousarray(entry["triangles"], dtype=np.uint32)
        if not np.isfinite(pos).all():
            raise GeometryError(f"avatar export ({mname}): non-finite vertex positions")
        vn = _compute_vertex_normals(pos, idx)
        uv = np.ascontiguousarray(entry["uvs"], dtype=np.float32)
        col = np.ascontiguousarray(entry["colors"], dtype=np.float32)
        j0 = np.ascontiguousarray(entry["joints"], dtype=np.uint16)
        w0 = np.ascontiguousarray(entry["weights"], dtype=np.float32)

        bv_pos = push_bytes(pos.tobytes(), 34962)
        bv_nrm = push_bytes(vn.tobytes(), 34962)
        bv_uv = push_bytes(uv.tobytes(), 34962)
        bv_col = push_bytes(col.tobytes(), 34962)
        bv_j0 = push_bytes(j0.tobytes(), 34962)
        bv_w0 = push_bytes(w0.tobytes(), 34962)
        bv_idx = push_bytes(idx.tobytes(), 34963)

        acc_pos = len(accessors)
        accessors.append({
            "bufferView": bv_pos, "componentType": 5126, "count": len(pos),
            "type": "VEC3", "min": pos.min(axis=0).tolist(), "max": pos.max(axis=0).tolist(),
        })
        acc_nrm = len(accessors)
        accessors.append({"bufferView": bv_nrm, "componentType": 5126, "count": len(vn), "type": "VEC3"})
        acc_uv = len(accessors)
        accessors.append({"bufferView": bv_uv, "componentType": 5126, "count": len(uv), "type": "VEC2"})
        acc_col = len(accessors)
        accessors.append({"bufferView": bv_col, "componentType": 5126, "count": len(col), "type": "VEC4"})
        acc_j0 = len(accessors)
        accessors.append({"bufferView": bv_j0, "componentType": 5123, "count": len(j0), "type": "VEC4"})
        acc_w0 = len(accessors)
        accessors.append({"bufferView": bv_w0, "componentType": 5126, "count": len(w0), "type": "VEC4"})
        acc_idx = len(accessors)
        accessors.append({"bufferView": bv_idx, "componentType": 5125, "count": int(idx.size), "type": "SCALAR"})

        prim: dict[str, Any] = {
            "attributes": {
                "POSITION": acc_pos,
                "NORMAL": acc_nrm,
                "TEXCOORD_0": acc_uv,
                "COLOR_0": acc_col,
                "JOINTS_0": acc_j0,
                "WEIGHTS_0": acc_w0,
            },
            "indices": acc_idx,
            "mode": 4,
            "material": int(entry.get("material_index", 0)),
        }

        morphs: list[tuple[str, np.ndarray]] = entry.get("morphs") or []
        mesh_obj: dict[str, Any] = {"name": mname, "primitives": [prim]}
        if morphs:
            targets_list: list[dict[str, int]] = []
            target_names: list[str] = []
            for t_i, (tname, tdelta) in enumerate(morphs):
                td = np.ascontiguousarray(tdelta, dtype=np.float32)
                if not np.isfinite(td).all():
                    raise GeometryError(f"avatar export ({mname}:{tname}): non-finite morph delta")
                bv_t = push_bytes(td.tobytes(), 34962)
                acc_t = len(accessors)
                accessors.append({
                    "bufferView": bv_t,
                    "componentType": 5126,
                    "count": len(td),
                    "type": "VEC3",
                    "min": td.min(axis=0).tolist(),
                    "max": td.max(axis=0).tolist(),
                })
                targets_list.append({"POSITION": acc_t})
                target_names.append(tname)
                if entry.get("is_head"):
                    head_morph_name_to_idx[tname] = t_i
            prim["targets"] = targets_list
            mesh_obj["weights"] = [0.0] * len(morphs)
            mesh_obj["extras"] = {"targetNames": target_names}

        m_idx = len(meshes_gltf)
        meshes_gltf.append(mesh_obj)
        if entry.get("is_head"):
            head_mesh_idx = m_idx

        mesh_node_idx = len(nodes)
        nodes.append({"name": mname, "mesh": m_idx, "skin": 0})
        scene_roots.append(mesh_node_idx)

    bin_blob = b"".join(bin_parts)
    gltf: dict[str, Any] = {
        "asset": {
            "version": "2.0",
            "generator": f"AnthroForge Unified Avatar Pipeline ({profile})",
        },
        "scene": 0,
        "scenes": [{"nodes": scene_roots}],
        "nodes": nodes,
        "meshes": meshes_gltf,
        "skins": skins,
        "materials": materials,
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": views,
        "accessors": accessors,
    }
    if images:
        gltf["images"] = images
        gltf["textures"] = textures
        gltf["samplers"] = samplers

    # 3. Attach full VRM 0.x extension for VTuber / VRM exports
    if profile == "vrm":
        meta_info = meta or {}
        human_bones = [
            {
                "bone": vrm_slot,
                "node": joint_node_indices[canon_name],
                "useDefaultValues": True,
            }
            for canon_name, vrm_slot, _ in HUMANOID_54_SPEC
        ]
        blend_groups: list[dict[str, Any]] = []
        for gname, preset, bindings in VRM_BLEND_SHAPE_GROUPS:
            binds = []
            if head_mesh_idx is not None:
                for tname, wval in bindings:
                    if tname in head_morph_name_to_idx:
                        binds.append({
                            "mesh": head_mesh_idx,
                            "index": head_morph_name_to_idx[tname],
                            "weight": float(wval),
                        })
            blend_groups.append({
                "name": gname,
                "presetName": preset,
                "binds": binds,
                "materialValues": [],
                "isBinary": False,
            })

        collider_groups = [
            {
                "node": joint_node_indices["Head"],
                "colliders": [{"offset": {"x": 0.0, "y": 0.03, "z": 0.0}, "radius": 0.11}],
            },
            {
                "node": joint_node_indices["Chest"],
                "colliders": [{"offset": {"x": 0.0, "y": 0.05, "z": 0.0}, "radius": 0.15}],
            },
        ]
        spring_groups = [
            {
                "comment": "Left Ear SpringBone",
                "stiffiness": 1.2,
                "gravityPower": 0.15,
                "gravityDir": {"x": 0.0, "y": -1.0, "z": 0.0},
                "dragForce": 0.45,
                "center": -1,
                "hitRadius": 0.03,
                "bones": [joint_node_indices["Ear_L"]],
                "colliderGroups": [0],
            },
            {
                "comment": "Right Ear SpringBone",
                "stiffiness": 1.2,
                "gravityPower": 0.15,
                "gravityDir": {"x": 0.0, "y": -1.0, "z": 0.0},
                "dragForce": 0.45,
                "center": -1,
                "hitRadius": 0.03,
                "bones": [joint_node_indices["Ear_R"]],
                "colliderGroups": [0],
            },
            {
                "comment": "Tail SpringBone Chain",
                "stiffiness": 0.85,
                "gravityPower": 0.25,
                "gravityDir": {"x": 0.0, "y": -1.0, "z": 0.0},
                "dragForce": 0.40,
                "center": -1,
                "hitRadius": 0.04,
                "bones": [
                    joint_node_indices["Tail_1"],
                    joint_node_indices["Tail_2"],
                    joint_node_indices["Tail_3"],
                ],
                "colliderGroups": [1],
            },
        ]
        mat_props = [
            {
                "name": m.get("name", f"Material_{i}"),
                "shader": "VRM/MToon",
                "renderQueue": 2000,
                "floatProperties": {"_Cutoff": 0.5, "_BumpScale": 1.0, "_ShadeShift": 0.0, "_ShadeToony": 0.65},
                "vectorProperties": {"_Color": m.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1, 1, 1, 1])},
                "textureProperties": {},
                "keywordMap": {},
                "tagMap": {"RenderType": "Opaque"},
            }
            for i, m in enumerate(materials)
        ]
        gltf["extensionsUsed"] = ["VRM"]
        gltf["extensions"] = {
            "VRM": {
                "exporterVersion": "AnthroForge-Unified-1.0",
                "specVersion": "0.0",
                "meta": {
                    "title": str(meta_info.get("title", "AnthroForge Avatar")),
                    "version": "1.0",
                    "author": str(meta_info.get("author", "AnthroForge Creator")),
                    "contactInformation": "",
                    "reference": "",
                    "allowedUserName": "Everyone",
                    "violentUssageName": "Disallow",
                    "sexualUssageName": "Disallow",
                    "commercialUssageName": "Allow",
                    "licenseName": "Other",
                },
                "humanoid": {
                    "humanBones": human_bones,
                    "armStretch": 0.05,
                    "legStretch": 0.05,
                    "upperArmTwist": 0.5,
                    "lowerArmTwist": 0.5,
                    "upperLegTwist": 0.5,
                    "lowerLegTwist": 0.5,
                    "feetSpacing": 0.0,
                    "hasTranslationDoF": False,
                },
                "firstPerson": {
                    "firstPersonBone": joint_node_indices["Head"],
                    "firstPersonBoneOffset": {"x": 0.0, "y": 0.06, "z": 0.0},
                    "meshAnnotations": [],
                    "lookAtTypeName": "Bone",
                    "lookAtHorizontalInner": {"curve": [0, 0, 0, 1, 1, 1, 1, 0], "xRange": 90.0, "yRange": 10.0},
                    "lookAtHorizontalOuter": {"curve": [0, 0, 0, 1, 1, 1, 1, 0], "xRange": 90.0, "yRange": 12.0},
                    "lookAtVerticalDown": {"curve": [0, 0, 0, 1, 1, 1, 1, 0], "xRange": 90.0, "yRange": 8.0},
                    "lookAtVerticalUp": {"curve": [0, 0, 0, 1, 1, 1, 1, 0], "xRange": 90.0, "yRange": 10.0},
                },
                "blendShapeMaster": {
                    "blendShapeGroups": blend_groups,
                },
                "secondaryAnimation": {
                    "boneGroups": spring_groups,
                    "colliderGroups": collider_groups,
                },
                "materialProperties": mat_props,
            }
        }

    raw_json = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_blob = raw_json + b" " * (-len(raw_json) % 4)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(json_blob) + 8 + len(bin_blob)))
        fh.write(struct.pack("<I4s", len(json_blob), b"JSON"))
        fh.write(json_blob)
        fh.write(struct.pack("<I4s", len(bin_blob), b"BIN\x00"))
        fh.write(bin_blob)
    return path


# ---------------------------------------------------------------------------
# 8. Automated Export Gate & Binary Inspector
# ---------------------------------------------------------------------------

def _read_accessor_array(gltf: dict[str, Any], bin_data: bytes, acc_idx: int) -> np.ndarray:
    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    comp_map = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
    dim_map = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
    dtype = comp_map[acc["componentType"]]
    dim = dim_map[acc["type"]]
    count = int(acc["count"])
    start = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    arr = np.frombuffer(bin_data, dtype=dtype, count=count * dim, offset=start)
    return arr.reshape((count, dim)) if dim > 1 else arr


def evaluate_export_package(
    source: str | Path | bytes,
    profile: str = "vrchat-pc",
) -> dict[str, Any]:
    """Parse a compiled ``.glb`` or ``.vrm`` binary, compute stats & predicted
    VRChat PC/Mobile performance ranks, and apply the automated blocking gate.
    """
    if isinstance(source, (str, Path)):
        raw = Path(source).read_bytes()
    else:
        raw = bytes(source)

    blocking: list[str] = []
    warnings: list[str] = []

    if len(raw) < 28 or raw[:4] != b"glTF":
        return {
            "profile": profile,
            "passed": False,
            "blocked": True,
            "blocking_errors": ["Invalid GLB/VRM header magic"],
            "warnings": [],
            "stats": {},
        }

    _magic, version, _total_len = struct.unpack_from("<4sII", raw, 0)
    json_len, json_type = struct.unpack_from("<I4s", raw, 12)
    if version != 2 or json_type != b"JSON":
        return {
            "profile": profile,
            "passed": False,
            "blocked": True,
            "blocking_errors": [f"Unsupported glTF version {version} or malformed JSON chunk"],
            "warnings": [],
            "stats": {},
        }

    gltf = json.loads(raw[20:20 + json_len].decode("utf-8"))
    bin_off = 20 + json_len
    bin_data = b""
    if bin_off + 8 <= len(raw):
        bin_len, bin_type = struct.unpack_from("<I4s", raw, bin_off)
        if bin_type == b"BIN\x00":
            bin_data = raw[bin_off + 8:bin_off + 8 + bin_len]

    nodes = gltf.get("nodes") or []
    meshes = gltf.get("meshes") or []
    skins = gltf.get("skins") or []
    materials = gltf.get("materials") or []

    skinned_meshes = 0
    basic_meshes = 0
    total_tris = 0
    nonfinite_verts = 0
    dropped_skin_verts = 0
    unnormalized_skin_verts = 0
    head_morphs = 0
    body_morphs = 0
    total_morphs = 0
    used_materials: set[int] = set()

    for node in nodes:
        if "mesh" not in node:
            continue
        m_idx = int(node["mesh"])
        m_obj = meshes[m_idx]
        m_name = str(m_obj.get("name", node.get("name", ""))).lower()
        is_skinned = "skin" in node
        if is_skinned:
            skinned_meshes += 1
        else:
            basic_meshes += 1

        for prim in m_obj.get("primitives") or []:
            if "material" in prim:
                used_materials.add(int(prim["material"]))
            attrs = prim.get("attributes") or {}
            if "indices" in prim:
                total_tris += int(gltf["accessors"][prim["indices"]]["count"]) // 3
            elif "POSITION" in attrs:
                total_tris += int(gltf["accessors"][attrs["POSITION"]]["count"]) // 3

            if "POSITION" in attrs:
                p_arr = _read_accessor_array(gltf, bin_data, attrs["POSITION"])
                nonfinite_verts += int((~np.isfinite(p_arr).all(axis=1)).sum())

            if is_skinned:
                if "JOINTS_0" not in attrs or "WEIGHTS_0" not in attrs:
                    n_v = int(gltf["accessors"][attrs["POSITION"]]["count"]) if "POSITION" in attrs else 1
                    dropped_skin_verts += n_v
                else:
                    w_arr = _read_accessor_array(gltf, bin_data, attrs["WEIGHTS_0"]).astype(np.float64)
                    if not np.isfinite(w_arr).all():
                        dropped_skin_verts += int((~np.isfinite(w_arr).all(axis=1)).sum())
                    w_sum = w_arr.sum(axis=1)
                    dropped_skin_verts += int((w_sum <= 1e-4).sum())
                    unnormalized_skin_verts += int((np.abs(w_sum - 1.0) > 1e-2).sum())

            n_targets = len(prim.get("targets") or [])
            total_morphs += n_targets
            if "body" in m_name and "head" not in m_name and "mobile" not in m_name:
                body_morphs += n_targets
            else:
                head_morphs += n_targets

    joint_names: list[str] = []
    if skins:
        joint_names = [str(nodes[j].get("name", "")) for j in skins[0].get("joints") or []]
    prefixed_joints = [j for j in joint_names if j.startswith("bone_")]
    missing_humanoid = sorted(set(HUMANOID_54_BONES) - set(joint_names))

    # VRM inspection
    vrm_ext = (gltf.get("extensions") or {}).get("VRM")
    vrm_valid = False
    vrm_humanoid_count = 0
    vrm_groups: list[str] = []
    vrm_spring_groups = 0
    vrm_has_gaze = False
    if isinstance(vrm_ext, dict):
        hb = (vrm_ext.get("humanoid") or {}).get("humanBones") or []
        vrm_humanoid_count = len(hb)
        bg = (vrm_ext.get("blendShapeMaster") or {}).get("blendShapeGroups") or []
        vrm_groups = [str(g.get("presetName", g.get("name", ""))).lower() for g in bg]
        sg = (vrm_ext.get("secondaryAnimation") or {}).get("boneGroups") or []
        vrm_spring_groups = len(sg)
        fp = vrm_ext.get("firstPerson") or {}
        vrm_has_gaze = bool(fp.get("lookAtTypeName")) and "lookAtHorizontalOuter" in fp
        required_vrm_presets = {"neutral", "blink", "a", "i", "u", "e", "o", "joy", "angry", "sorrow", "lookup", "lookdown"}
        vrm_valid = (
            vrm_humanoid_count >= 54
            and required_vrm_presets.issubset(set(vrm_groups))
            and vrm_spring_groups >= 1
            and vrm_has_gaze
        )

    mat_count = max(len(used_materials), len(materials))
    stats = {
        "file_bytes": len(raw),
        "skinned_meshes": skinned_meshes,
        "basic_meshes": basic_meshes,
        "triangles": total_tris,
        "materials": mat_count,
        "bones": len(joint_names),
        "humanoid_54_mapped": 54 - len(missing_humanoid),
        "missing_humanoid_bones": missing_humanoid,
        "prefixed_joints": prefixed_joints,
        "head_morphs": head_morphs,
        "body_morphs": body_morphs,
        "total_morphs": total_morphs,
        "nonfinite_vertices": nonfinite_verts,
        "dropped_skin_weights": dropped_skin_verts,
        "unnormalized_skin_weights": unnormalized_skin_verts,
        "vrm_valid": vrm_valid,
        "vrm_humanoid_bones": vrm_humanoid_count,
        "vrm_expression_groups": len(vrm_groups),
        "vrm_spring_bone_groups": vrm_spring_groups,
    }

    # Universal hard gates
    if nonfinite_verts > 0:
        blocking.append(f"Contains {nonfinite_verts} non-finite vertex position(s)")
    if dropped_skin_verts > 0:
        blocking.append(f"Dropped skin weights on {dropped_skin_verts} vertex(es)")
    if unnormalized_skin_verts > 0:
        blocking.append(f"Unnormalized skin weights on {unnormalized_skin_verts} vertex(es)")
    if prefixed_joints:
        blocking.append(f"Joints carry forbidden 'bone_' prefix: {prefixed_joints[:5]}")

    limits = PROFILE_LIMITS.get(profile)
    if limits:
        if skinned_meshes > limits["max_skinned_meshes"]:
            blocking.append(
                f"Skinned mesh count {skinned_meshes} exceeds {profile} cap of {limits['max_skinned_meshes']}"
            )
        if skinned_meshes == 0:
            blocking.append(f"{profile} export has 0 skinned meshes")
        if mat_count > limits["max_materials"]:
            blocking.append(
                f"Material count {mat_count} exceeds {profile} cap of {limits['max_materials']}"
            )
        if total_tris > limits["max_triangles"]:
            blocking.append(
                f"Triangle count {total_tris} exceeds {profile} cap of {limits['max_triangles']}"
            )
        if len(joint_names) > limits["max_bones"]:
            blocking.append(
                f"Bone count {len(joint_names)} exceeds {profile} cap of {limits['max_bones']}"
            )
        if head_morphs > limits["max_head_morphs"]:
            blocking.append(
                f"Head morph count {head_morphs} exceeds {profile} cap of {limits['max_head_morphs']}"
            )
        if body_morphs > limits["max_body_morphs"]:
            blocking.append(
                f"Body mesh carries {body_morphs} morph target(s); {profile} requires <= {limits['max_body_morphs']}"
            )
        if len(raw) > limits["max_file_bytes"]:
            blocking.append(
                f"File size {len(raw)} bytes exceeds {profile} cap of {limits['max_file_bytes']} bytes"
            )
        if limits.get("require_humanoid_54") and missing_humanoid:
            blocking.append(
                f"Missing {len(missing_humanoid)} Humanoid bone(s): {missing_humanoid[:6]}"
            )
        if limits.get("require_vrm") and not vrm_valid:
            blocking.append("VRM 0.x extension missing or incomplete (humanoid/expressions/gaze/SpringBones)")

    rank_pc = predict_vrchat_rank(stats, "pc")
    rank_mobile = predict_vrchat_rank(stats, "mobile")

    return {
        "profile": profile,
        "passed": len(blocking) == 0,
        "blocked": len(blocking) > 0,
        "blocking_errors": blocking,
        "warnings": warnings,
        "stats": stats,
        "predicted_rank_pc": rank_pc,
        "predicted_rank_mobile": rank_mobile,
    }


# ---------------------------------------------------------------------------
# 9. High-Level Profile Orchestrator for Core Build Service
# ---------------------------------------------------------------------------

def export_avatar_package(
    out_path: str | Path,
    body_positions_frame1: np.ndarray,
    body_triangles: np.ndarray,
    *,
    profile: str = "vrchat-pc",
    head_meshes_zup: dict[str, tuple[np.ndarray, ...]] | None = None,
    head_mount: dict[str, Any] | None = None,
    character_name: str = "AnthroForge Avatar",
    block_on_failure: bool = True,
) -> tuple[Path, dict[str, Any]]:
    """Compile deformed body + head geometry into a ranked, validated
    ``vrchat-pc``, ``vrchat-mobile``, or ``vrm`` binary package.
    """
    if profile not in ("vrchat-pc", "vrchat-mobile", "vrm"):
        raise ValueError(f"Unsupported avatar export profile: {profile!r}")

    body_gltf = export_positions(body_positions_frame1).astype(np.float32)
    body_tris = np.asarray(body_triangles, dtype=np.uint32)

    # Convert & mount non-anatomy head meshes into world glTF space
    head_parts: list[dict[str, Any]] = []
    if head_meshes_zup:
        h_scale = np.array(head_mount.get("scale", [1.0, 1.0, 1.0]), dtype=np.float64) if head_mount else np.ones(3)
        if head_mount and "translation" in head_mount:
            tx, ty_d, tz_h = (float(x) for x in head_mount["translation"])
            h_trans = np.array([tx, tz_h, ty_d], dtype=np.float64)
        else:
            h_trans = np.zeros(3, dtype=np.float64)

        for mname, entry in head_meshes_zup.items():
            if len(entry) == 3:
                hpos, htris, huvs = entry
            else:
                hpos, htris = entry
                huvs = None
            # Skip internal anatomy underlayers for social-VR/VRM exports
            if mname in ("Skull", "Muscles", "SkullMandible"):
                continue
            gp = (export_head_positions(hpos).astype(np.float64) * h_scale + h_trans).astype(np.float32)
            # Subtle per-part tint so eyes/nose/teeth distinguish cleanly
            if "Eye" in mname or "Iris" in mname or "Pupil" in mname:
                rgba = [0.88, 0.86, 0.82, 1.0]
            elif "Nose" in mname:
                rgba = [0.16, 0.14, 0.14, 1.0]
            elif "Teeth" in mname:
                rgba = [0.95, 0.93, 0.88, 1.0]
            else:
                rgba = [0.62, 0.58, 0.55, 1.0]
            if huvs is not None and len(huvs) == len(gp):
                uv_arr = np.asarray(huvs, dtype=np.float32)
            else:
                uv_arr = np.full((len(gp), 2), 0.75, dtype=np.float32)
            head_parts.append({
                "positions": gp,
                "triangles": np.asarray(htris, dtype=np.uint32),
                "colors": np.tile(np.array(rgba, dtype=np.float32), (len(gp), 1)),
                "uvs": uv_arr,
            })

    merged_head = merge_mesh_parts(head_parts) if head_parts else None
    head_pos_for_rig = merged_head["positions"] if merged_head is not None else None

    joint_names, joint_world, local_translations, ibms = build_canonical_rig(
        body_gltf, head_pos_for_rig
    )

    body_j, body_w = compute_skin_weights(body_gltf, joint_names, joint_world, is_head_mesh=False)
    body_part = {
        "name": "Body",
        "positions": body_gltf,
        "triangles": body_tris,
        "colors": np.tile(np.array([0.62, 0.58, 0.55, 1.0], dtype=np.float32), (len(body_gltf), 1)),
        "uvs": np.full((len(body_gltf), 2), 0.25, dtype=np.float32),
        "joints": body_j,
        "weights": body_w,
        "material_index": 0,
        "is_head": False,
        "morphs": [],  # Body carries 0 morphs on VRChat PC & VRM
    }

    mesh_entries: list[dict[str, Any]] = []
    atlas_png: bytes | None = None

    if profile == "vrchat-mobile":
        parts_to_merge = [body_part]
        if merged_head is not None:
            hj, hw = compute_skin_weights(merged_head["positions"], joint_names, joint_world, is_head_mesh=True)
            merged_head["joints"] = hj
            merged_head["weights"] = hw
            parts_to_merge.append(merged_head)
        single = merge_mesh_parts(parts_to_merge)
        # Generate compact 16-morph subset on head vertices of the single mesh
        body_v_count = len(body_gltf)
        if merged_head is not None:
            h_morphs = generate_head_morph_targets(merged_head["positions"], mobile=True)
            padded_morphs = []
            for tname, td in h_morphs:
                full_d = np.zeros((len(single["positions"]), 3), dtype=np.float32)
                full_d[body_v_count:] = td
                padded_morphs.append((tname, full_d))
        else:
            padded_morphs = generate_head_morph_targets(single["positions"], mobile=True)

        dec_mesh, dec_morphs = decimate_mesh_clustering(
            single, target_tris=13_500, morphs=padded_morphs
        )
        dec_mesh["name"] = "Avatar_Mobile"
        dec_mesh["material_index"] = 0
        dec_mesh["is_head"] = True
        dec_mesh["morphs"] = dec_morphs
        mesh_entries = [dec_mesh]

        atlas_png = build_consolidated_atlas_png(size=256)
        materials = [{
            "name": "Avatar_Mobile_Atlas",
            "pbrMetallicRoughness": {
                "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
                "baseColorTexture": {"index": 0},
                "metallicFactor": 0.0,
                "roughnessFactor": 0.85,
            },
            "doubleSided": False,
        }]
    else:
        # vrchat-pc or vrm: <= 2 skinned meshes (Body with 0 morphs + Head with 38 morphs)
        materials = [{
            "name": "Avatar_Body_Mat",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.62, 0.58, 0.55, 1.0],
                "metallicFactor": 0.0,
                "roughnessFactor": 0.85,
            },
            "doubleSided": False,
        }]
        if merged_head is not None:
            hj, hw = compute_skin_weights(merged_head["positions"], joint_names, joint_world, is_head_mesh=True)
            head_morphs = generate_head_morph_targets(merged_head["positions"], mobile=False)
            merged_head["name"] = "Head"
            merged_head["joints"] = hj
            merged_head["weights"] = hw
            merged_head["material_index"] = 1
            merged_head["is_head"] = True
            merged_head["morphs"] = head_morphs
            materials.append({
                "name": "Avatar_Head_Mat",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [0.65, 0.60, 0.56, 1.0],
                    "metallicFactor": 0.0,
                    "roughnessFactor": 0.82,
                },
                "doubleSided": False,
            })
            mesh_entries = [body_part, merged_head]
        else:
            # Body-only fallback: single mesh with head morphs
            body_part["name"] = "Head"
            body_part["is_head"] = True
            body_part["morphs"] = generate_head_morph_targets(body_gltf, mobile=False)
            mesh_entries = [body_part]

    written = write_avatar_glb_or_vrm(
        out_path,
        profile=profile,
        mesh_entries=mesh_entries,
        joint_names=joint_names,
        local_translations=local_translations,
        inverse_bind_matrices=ibms,
        materials=materials,
        atlas_png=atlas_png,
        meta={"title": character_name},
    )
    report = evaluate_export_package(written, profile=profile)
    if block_on_failure and report["blocked"]:
        written.unlink(missing_ok=True)
        raise GeometryError(
            f"Automated export gate blocked {profile} export: "
            + "; ".join(report["blocking_errors"])
        )
    return written, report
