"""AnthroForge 36-bone rig, seam-unified LBS skinning, socketed parts, fur-layer cards, PBR materials, and GLB part assembly.

Implements the canonical 36-bone AnthroForge skeleton contract matching
``anthroforge-v2/qa-gauntlet/validate_glb.py`` (``CONTRACT_BONES``) and
``BONE_HIERARCHY`` in the web editors, with anatomical-guard skinning
(``AUTOSKIN.md``), seam-unified weights, authored GLB part assembly,
procedural socketed part meshes, fur-card layers driven by ``FurLibrary``
profiles, and PBR material stacks.

Runtime dependencies: Python standard library + NumPy only (no SciPy),
matching the core test environment in .github/workflows/python-core-tests.yml.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np

from .errors import GeometryError
from .geometry import smoothstep
from .glb_io import compute_world_matrices, parse_glb, read_glb_accessor

# Canonical 36-bone AnthroForge rig (matches qa-gauntlet CONTRACT_BONES verbatim).
# Local offsets are in glTF Y-up, +Z-forward metres for a unit-scale (~1.75 m) hm08 body.
BONE_HIERARCHY_36: tuple[tuple[str, str | None, tuple[float, float, float]], ...] = (
    ("Root", None, (0.0, -0.8168, 0.0)),
    ("Pelvis", "Root", (0.0, 0.8768, 0.04)),
    ("Spine1", "Pelvis", (0.0, 0.18, 0.0)),
    ("Chest", "Spine1", (0.0, 0.25, 0.0)),
    ("Neck", "Chest", (0.0, 0.20, 0.02)),
    ("Head", "Neck", (0.0, 0.08, 0.02)),
    ("Jaw", "Head", (0.0, -0.04, 0.06)),
    ("Ear_L", "Head", (0.07, 0.08, -0.01)),
    ("Ear_R", "Head", (-0.07, 0.08, -0.01)),
    ("Shoulder_L", "Chest", (0.16, 0.14, 0.0)),
    ("Elbow_L", "Shoulder_L", (0.19, -0.18, -0.01)),
    ("Wrist_L", "Elbow_L", (0.16, -0.18, 0.02)),
    ("Shoulder_R", "Chest", (-0.16, 0.14, 0.0)),
    ("Elbow_R", "Shoulder_R", (-0.19, -0.18, -0.01)),
    ("Wrist_R", "Elbow_R", (-0.16, -0.18, 0.02)),
    ("Hip_L", "Pelvis", (0.10, -0.05, 0.0)),
    ("Knee_L", "Hip_L", (0.01, -0.39, 0.02)),
    ("Ankle_L", "Knee_L", (0.0, -0.38, -0.02)),
    ("Foot_L", "Ankle_L", (0.0, -0.06, 0.10)),
    ("Hip_R", "Pelvis", (-0.10, -0.05, 0.0)),
    ("Knee_R", "Hip_R", (-0.01, -0.39, 0.02)),
    ("Ankle_R", "Knee_R", (0.0, -0.38, -0.02)),
    ("Foot_R", "Ankle_R", (0.0, -0.06, 0.10)),
    ("Wing_L1", "Chest", (0.09, 0.12, -0.10)),
    ("Wing_L2", "Wing_L1", (0.34, 0.16, -0.06)),
    ("Wing_R1", "Chest", (-0.09, 0.12, -0.10)),
    ("Wing_R2", "Wing_R1", (-0.34, 0.16, -0.06)),
    ("Tail_1", "Pelvis", (0.0, -0.03, -0.11)),
    ("Tail_2", "Tail_1", (0.0, -0.05, -0.24)),
    ("Tail_3", "Tail_2", (0.0, 0.02, -0.26)),
    ("GenBase", "Pelvis", (0.0, -0.08, 0.10)),
    ("GenScrot", "GenBase", (0.0, -0.04, 0.01)),
    ("Gen01", "GenBase", (0.0, 0.01, 0.03)),
    ("Gen02", "Gen01", (0.0, -0.01, 0.05)),
    ("Gen03", "Gen02", (0.0, 0.0, 0.05)),
    ("Gen04", "Gen03", (0.0, 0.01, 0.04)),
)

CONTRACT_BONES_36: tuple[str, ...] = tuple(name for name, _, _ in BONE_HIERARCHY_36)
BONE_INDEX_36: dict[str, int] = {name: i for i, name in enumerate(CONTRACT_BONES_36)}

# Body-weighted bone segments (parent -> child) for body mesh LBS skinning.
_BODY_SEGMENTS: tuple[tuple[str, str], ...] = (
    ("Pelvis", "Spine1"),
    ("Spine1", "Chest"),
    ("Chest", "Neck"),
    ("Neck", "Head"),
    ("Shoulder_L", "Elbow_L"),
    ("Elbow_L", "Wrist_L"),
    ("Shoulder_R", "Elbow_R"),
    ("Elbow_R", "Wrist_R"),
    ("Hip_L", "Knee_L"),
    ("Knee_L", "Ankle_L"),
    ("Ankle_L", "Foot_L"),
    ("Hip_R", "Knee_R"),
    ("Knee_R", "Ankle_R"),
    ("Ankle_R", "Foot_R"),
)

ADULT_PART_IDS: frozenset[str] = frozenset({
    "pelvis_canine",
    "pelvis_draconic",
    "pelvis_equine",
})
ADULT_SLOTS: frozenset[str] = frozenset({
    "pelvis.genital",
})


def is_adult_part(slot: str, part_id: str, manifest: dict[str, Any] | None = None) -> bool:
    """Return True if an equipped part is adult-only anatomy."""
    if manifest is not None and manifest.get("adult_only") is True:
        return True
    if slot in ADULT_SLOTS:
        return True
    pid = (part_id or "").lower()
    if pid in ADULT_PART_IDS:
        return True
    if slot == "pelvis" and pid not in ("", "pelvis_smooth", "pelvis_bulge"):
        return True
    return False


def compute_rig_layout(export_scale: float = 1.0) -> tuple[list[dict[str, Any]], np.ndarray, np.ndarray]:
    """Build local translations, world positions (36, 3), and column-major
    inverse bind matrices (36, 16) float32 for the 36-bone AnthroForge rig."""
    s = float(export_scale)
    local_specs: list[dict[str, Any]] = []
    world = np.zeros((len(BONE_HIERARCHY_36), 3), dtype=np.float64)
    for idx, (name, parent, pos) in enumerate(BONE_HIERARCHY_36):
        t = np.array([pos[0] * s, pos[1] * s, pos[2] * s], dtype=np.float64)
        if parent is None:
            world[idx] = t
        else:
            world[idx] = world[BONE_INDEX_36[parent]] + t
        local_specs.append({
            "name": name,
            "parent": parent,
            "translation": [float(t[0]), float(t[1]), float(t[2])],
        })
    ibms = np.zeros((len(BONE_HIERARCHY_36), 16), dtype=np.float32)
    ibms[:, 0] = 1.0
    ibms[:, 5] = 1.0
    ibms[:, 10] = 1.0
    ibms[:, 15] = 1.0
    # glTF MAT4 is column-major: translation sits in elements 12, 13, 14.
    ibms[:, 12] = (-world[:, 0]).astype(np.float32)
    ibms[:, 13] = (-world[:, 1]).astype(np.float32)
    ibms[:, 14] = (-world[:, 2]).astype(np.float32)
    return local_specs, world, ibms


def _normalize_top4(joints: np.ndarray, weights: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Prune to top-4 influences and normalize weights to sum to 1.0."""
    n = len(weights)
    w_sum = weights.sum(axis=1, keepdims=True)
    zero_mask = (w_sum[:, 0] <= 1e-12)
    if np.any(zero_mask):
        joints[zero_mask] = 0
        weights[zero_mask] = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        w_sum = weights.sum(axis=1, keepdims=True)
    weights = (weights / w_sum).astype(np.float32)
    return joints.astype(np.uint16), weights


def compute_body_skin_weights(
    positions_gltf: np.ndarray,
    joint_world: np.ndarray,
    export_scale: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute smooth, normalized 4-influence skin weights for a body mesh
    across the 15 active body bones of the 36-bone AnthroForge rig."""
    pos = np.asarray(positions_gltf, dtype=np.float32)
    n = len(pos)
    s_f32 = np.float32(export_scale)
    sigma = np.float32(max(0.08 * float(export_scale), 1e-4))
    inv_2s2 = np.float32(1.0 / (2.0 * float(sigma) * float(sigma)))

    bone_names = (
        "Pelvis", "Spine1", "Chest", "Neck", "Head",
        "Shoulder_L", "Elbow_L", "Wrist_L",
        "Shoulder_R", "Elbow_R", "Wrist_R",
        "Hip_L", "Knee_L", "Ankle_L", "Foot_L",
        "Hip_R", "Knee_R", "Ankle_R", "Foot_R",
    )
    bone_ids = np.array([BONE_INDEX_36[b] for b in bone_names], dtype=np.uint16)
    b_map = {b: i for i, b in enumerate(bone_names)}

    jw = np.asarray(joint_world, dtype=np.float32)
    px, py, pz = pos[:, 0], pos[:, 1], pos[:, 2]

    # Distance squared to each joint point (vectorized float32, no BLAS thread overhead)
    pts = jw[bone_ids]  # (19, 3)
    dx = px[:, None] - pts[None, :, 0]
    dy = py[:, None] - pts[None, :, 1]
    dz = pz[:, None] - pts[None, :, 2]
    d2 = dx * dx + dy * dy + dz * dz

    for parent, child in _BODY_SEGMENTS:
        pi = b_map.get(parent)
        if pi is None:
            continue
        p0 = jw[BONE_INDEX_36[parent]]
        p1 = jw[BONE_INDEX_36[child]]
        abx = p1[0] - p0[0]
        aby = p1[1] - p0[1]
        abz = p1[2] - p0[2]
        ab2 = float(abx * abx + aby * aby + abz * abz)
        if ab2 <= 1e-12:
            continue
        inv_ab2 = np.float32(1.0 / ab2)
        rx = px - p0[0]
        ry = py - p0[1]
        rz = pz - p0[2]
        t = np.clip((rx * abx + ry * aby + rz * abz) * inv_ab2, np.float32(0.0), np.float32(1.0))
        ex = rx - t * abx
        ey = ry - t * aby
        ez = rz - t * abz
        seg_d2 = ex * ex + ey * ey + ez * ez
        np.minimum(d2[:, pi], seg_d2, out=d2[:, pi])

    # Prevent cross-side limb bleeding (L limbs on +X, R limbs on -X)
    left_cols = [b_map[b] for b in ("Shoulder_L", "Elbow_L", "Wrist_L", "Hip_L", "Knee_L", "Ankle_L", "Foot_L")]
    right_cols = [b_map[b] for b in ("Shoulder_R", "Elbow_R", "Wrist_R", "Hip_R", "Knee_R", "Ankle_R", "Foot_R")]
    thresh = np.float32(0.02) * s_f32
    pen = np.float32((0.5 * float(export_scale)) ** 2)
    right_verts = px < -thresh
    left_verts = px > thresh
    if np.any(right_verts):
        for col in left_cols:
            d2[right_verts, col] += pen
    if np.any(left_verts):
        for col in right_cols:
            d2[left_verts, col] += pen

    # Pick top-4 nearest bones per vertex using 4-pass argmin (faster than argpartition on N x 19)
    d2_work = d2.copy()
    row_idx = np.arange(n)
    order = np.empty((n, 4), dtype=np.intp)
    top_d2 = np.empty((n, 4), dtype=np.float32)
    inf32 = np.float32(np.inf)
    for k in range(4):
        col = np.argmin(d2_work, axis=1)
        order[:, k] = col
        top_d2[:, k] = d2_work[row_idx, col]
        d2_work[row_idx, col] = inf32
    min_d2 = top_d2[:, 0:1]
    raw_w = np.exp(-(top_d2 - min_d2) * inv_2s2)
    joints = bone_ids[order]
    return _normalize_top4(joints, raw_w.astype(np.float32))


def compute_head_mesh_skin_weights(
    mesh_name: str,
    positions_gltf: np.ndarray,
    joint_world: np.ndarray,
    export_scale: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Anatomical-guard skinning for base-head-v5 meshes (AUTOSKIN.md)."""
    n = len(positions_gltf)
    joints = np.zeros((n, 4), dtype=np.uint16)
    weights = np.zeros((n, 4), dtype=np.float32)

    head_i = BONE_INDEX_36["Head"]
    jaw_i = BONE_INDEX_36["Jaw"]
    neck_i = BONE_INDEX_36["Neck"]
    ear_l_i = BONE_INDEX_36["Ear_L"]
    ear_r_i = BONE_INDEX_36["Ear_R"]

    if mesh_name == "Ear_L":
        joints[:, 0] = ear_l_i
        weights[:, 0] = 1.0
        return joints, weights
    if mesh_name == "Ear_R":
        joints[:, 0] = ear_r_i
        weights[:, 0] = 1.0
        return joints, weights
    if mesh_name in ("TeethLower", "SkullMandible"):
        joints[:, 0] = jaw_i
        weights[:, 0] = 1.0
        return joints, weights
    if mesh_name in ("NeckSocket", "NeckSocketDisc"):
        joints[:, 0] = neck_i
        weights[:, 0] = 1.0
        return joints, weights
    if mesh_name in (
        "Eyeball_L", "Eyeball_R", "Iris_L", "Iris_R", "Pupil_L", "Pupil_R",
        "Eyelid_L", "Eyelid_R", "LidMargin_L", "LidMargin_R",
        "NoseLeather", "TeethUpper", "Skull",
    ):
        joints[:, 0] = head_i
        weights[:, 0] = 1.0
        return joints, weights
    if mesh_name in ("Jaw", "Tongue", "Throat"):
        joints[:, 0] = jaw_i
        joints[:, 1] = head_i
        weights[:, 0] = 0.85 if mesh_name == "Jaw" else 0.65
        weights[:, 1] = 1.0 - weights[:, 0]
        return joints, weights

    # TissueHead / Muscles: smooth Head + Neck + guarded Jaw hinge fade
    pos = np.asarray(positions_gltf, dtype=np.float64)
    y = pos[:, 1]
    y_min, y_max = float(y.min()), float(y.max())
    span = max(y_max - y_min, 1e-4)
    yn = (y - y_min) / span  # 0 at bottom of neck/chin, 1 at crown
    neck_w = np.clip((0.28 - yn) / 0.28, 0.0, 0.65)
    z = pos[:, 2]
    z_mid = float(np.median(z))
    jaw_w = np.where((z > z_mid) & (yn < 0.38), np.clip((0.38 - yn) / 0.38, 0.0, 0.45), 0.0)
    head_w = np.maximum(0.15, 1.0 - neck_w - jaw_w)
    joints[:, 0] = head_i
    joints[:, 1] = neck_i
    joints[:, 2] = jaw_i
    weights[:, 0] = head_w.astype(np.float32)
    weights[:, 1] = neck_w.astype(np.float32)
    weights[:, 2] = jaw_w.astype(np.float32)
    return _normalize_top4(joints, weights)


def _hex_to_rgba(hex_str: str, default: tuple[float, float, float, float]) -> list[float]:
    if not isinstance(hex_str, str):
        return list(default)
    s = hex_str.strip().lstrip("#")
    if len(s) != 6:
        return list(default)
    try:
        r = int(s[0:2], 16) / 255.0
        g = int(s[2:4], 16) / 255.0
        b = int(s[4:6], 16) / 255.0
        # Convert sRGB hex to linear-ish glTF baseColorFactor
        return [round(r ** 2.2, 4), round(g ** 2.2, 4), round(b ** 2.2, 4), 1.0]
    except ValueError:
        return list(default)


def build_pbr_materials(
    materials_spec: dict[str, Any] | None = None,
    fur_profile: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Build glTF 2.0 PBR materials from character.materials and fur profile."""
    colors = (materials_spec or {}).get("colors") if isinstance(materials_spec, dict) else None
    if not isinstance(colors, dict):
        colors = {}

    fur_regions = (fur_profile or {}).get("regions") if isinstance(fur_profile, dict) else None
    fur_torso = (fur_regions or {}).get("torso.front") or {}
    fur_colour = fur_torso.get("colour") or {}

    primary_rgba = _hex_to_rgba(
        colors.get("primary") or fur_colour.get("tip") or "",
        (0.62, 0.58, 0.55, 1.0),
    )
    secondary_rgba = _hex_to_rgba(
        colors.get("secondary") or fur_colour.get("root") or "",
        (0.45, 0.42, 0.40, 1.0),
    )
    accent_rgba = _hex_to_rgba(
        colors.get("accent") or "",
        (0.18, 0.16, 0.16, 1.0),
    )
    finish = str(colors.get("finish", "fur")).lower()
    roughness = 0.88 if finish == "fur" else (0.35 if finish == "cyber" else 0.65)
    metallic = 0.35 if finish == "cyber" else 0.0

    primary_mat = {
        "name": "body",
        "pbrMetallicRoughness": {
            "baseColorFactor": primary_rgba,
            "metallicFactor": metallic,
            "roughnessFactor": roughness,
        },
        "doubleSided": False,
    }
    has_extra_channels = any(k in colors for k in ("secondary", "accent", "glow", "claws"))
    if not has_extra_channels:
        mat_map = {
            "body": 0,
            "fur_coat": 0,
            "nose_accent": 0,
            "eye_sclera": 0,
            "teeth_ivory": 0,
            "oral_tissue": 0,
            "part_accent": 0,
        }
        return [primary_mat], mat_map

    mats = [
        primary_mat,
        {
            "name": "fur_coat",
            "pbrMetallicRoughness": {
                "baseColorFactor": secondary_rgba,
                "metallicFactor": 0.0,
                "roughnessFactor": 0.92,
            },
            "doubleSided": False,
        },
        {
            "name": "nose_accent",
            "pbrMetallicRoughness": {
                "baseColorFactor": accent_rgba,
                "metallicFactor": 0.0,
                "roughnessFactor": 0.45,
            },
            "doubleSided": False,
        },
        {
            "name": "eye_sclera",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.92, 0.90, 0.88, 1.0],
                "metallicFactor": 0.0,
                "roughnessFactor": 0.18,
            },
            "doubleSided": False,
        },
        {
            "name": "teeth_ivory",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.88, 0.84, 0.74, 1.0],
                "metallicFactor": 0.0,
                "roughnessFactor": 0.35,
            },
            "doubleSided": False,
        },
        {
            "name": "oral_tissue",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.68, 0.28, 0.30, 1.0],
                "metallicFactor": 0.0,
                "roughnessFactor": 0.55,
            },
            "doubleSided": False,
        },
        {
            "name": "part_accent",
            "pbrMetallicRoughness": {
                "baseColorFactor": primary_rgba,
                "metallicFactor": metallic,
                "roughnessFactor": roughness,
            },
            "doubleSided": False,
        },
    ]
    mat_map = {m["name"]: i for i, m in enumerate(mats)}
    return mats, mat_map


def material_index_for_head_mesh(mesh_name: str, mat_map: dict[str, int]) -> int:
    if mesh_name in ("Eyeball_L", "Eyeball_R"):
        return mat_map["eye_sclera"]
    if mesh_name in ("Iris_L", "Iris_R", "Pupil_L", "Pupil_R", "NoseLeather"):
        return mat_map["nose_accent"]
    if mesh_name in ("TeethUpper", "TeethLower"):
        return mat_map["teeth_ivory"]
    if mesh_name in ("Tongue", "Throat"):
        return mat_map["oral_tissue"]
    return mat_map["body"]


def _make_closed_tube(
    centers: np.ndarray,
    radii: np.ndarray,
    n_seg: int = 8,
) -> tuple[np.ndarray, np.ndarray]:
    """Build a watertight, outward-wound closed tube along ``centers`` (K, 3)
    with positive signed volume and zero degenerate triangles."""
    k = len(centers)
    angles = np.linspace(0.0, 2.0 * math.pi, n_seg, endpoint=False)
    rings: list[np.ndarray] = []
    for i in range(k):
        if i == 0:
            tangent = centers[1] - centers[0]
        elif i == k - 1:
            tangent = centers[-1] - centers[-2]
        else:
            tangent = centers[i + 1] - centers[i - 1]
        t_len = float(np.linalg.norm(tangent))
        t_vec = tangent / max(t_len, 1e-9)
        ref = np.array([0.0, 1.0, 0.0]) if abs(t_vec[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
        u = np.cross(ref, t_vec)
        u /= max(float(np.linalg.norm(u)), 1e-9)
        v = np.cross(t_vec, u)
        r = float(radii[i])
        ring = np.array([
            centers[i] + r * (math.cos(a) * u + math.sin(a) * v)
            for a in angles
        ], dtype=np.float64)
        rings.append(ring)

    verts = np.vstack([
        centers[0:1] - 0.005 * ((centers[1] - centers[0]) / max(float(np.linalg.norm(centers[1] - centers[0])), 1e-9)),
        *rings,
        centers[-1:] + 0.005 * ((centers[-1] - centers[-2]) / max(float(np.linalg.norm(centers[-1] - centers[-2])), 1e-9)),
    ])
    tris: list[tuple[int, int, int]] = []
    start_cap = 0
    end_cap = len(verts) - 1
    # Start cap
    for j in range(n_seg):
        jn = (j + 1) % n_seg
        tris.append((start_cap, 1 + jn, 1 + j))
    # Side quads
    for i in range(k - 1):
        r0 = 1 + i * n_seg
        r1 = 1 + (i + 1) * n_seg
        for j in range(n_seg):
            jn = (j + 1) % n_seg
            tris.append((r0 + j, r0 + jn, r1 + jn))
            tris.append((r0 + j, r1 + jn, r1 + j))
    # End cap
    last_ring = 1 + (k - 1) * n_seg
    for j in range(n_seg):
        jn = (j + 1) % n_seg
        tris.append((end_cap, last_ring + j, last_ring + jn))

    tri_arr = np.array(tris, dtype=np.int64)
    # Verify outward winding via signed volume; flip if negative.
    shifted = verts - verts.mean(axis=0)
    a, b, c = shifted[tri_arr[:, 0]], shifted[tri_arr[:, 1]], shifted[tri_arr[:, 2]]
    vol = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)
    if vol < 0.0:
        tri_arr = tri_arr[:, [0, 2, 1]]
    return verts, tri_arr


def build_socketed_part_mesh(
    slot: str,
    part_id: str,
    joint_world: np.ndarray,
    export_scale: float = 1.0,
) -> dict[str, Any] | None:
    """Generate a watertight, skinned, outward-wound socketed part mesh for an
    equipped character part entry (tail, wings, horns, pelvis addon, etc.)."""
    s = float(export_scale)
    pid = (part_id or "").lower()
    if pid in ("wing_none", "tail_none", "pelvis_smooth", ""):
        return None

    if slot == "tail" or pid.startswith("tail"):
        p1 = joint_world[BONE_INDEX_36["Tail_1"]]
        p2 = joint_world[BONE_INDEX_36["Tail_2"]]
        p3 = joint_world[BONE_INDEX_36["Tail_3"]]
        p4 = p3 + np.array([0.0, 0.04 * s, -0.22 * s])
        centers = np.vstack([p1, p2, p3, p4])
        radii = np.array([0.045, 0.055, 0.045, 0.018], dtype=np.float64) * s
        verts, tris = _make_closed_tube(centers, radii, n_seg=8)
        n = len(verts)
        joints = np.zeros((n, 4), dtype=np.uint16)
        weights = np.zeros((n, 4), dtype=np.float32)
        t1, t2, t3 = BONE_INDEX_36["Tail_1"], BONE_INDEX_36["Tail_2"], BONE_INDEX_36["Tail_3"]
        z_norm = np.clip((p1[2] - verts[:, 2]) / max(abs(p1[2] - p4[2]), 1e-4), 0.0, 1.0)
        joints[:, 0] = t1
        joints[:, 1] = t2
        joints[:, 2] = t3
        weights[:, 0] = np.clip(1.0 - 2.0 * z_norm, 0.0, 1.0).astype(np.float32)
        weights[:, 1] = np.clip(1.0 - np.abs(2.0 * z_norm - 1.0), 0.0, 1.0).astype(np.float32)
        weights[:, 2] = np.clip(2.0 * z_norm - 1.0, 0.0, 1.0).astype(np.float32)
        joints, weights = _normalize_top4(joints, weights)
        return {
            "name": f"part_{slot}_{part_id}",
            "positions": verts,
            "triangles": tris,
            "joints": joints,
            "weights": weights,
            "material": "part_accent",
        }

    if slot == "wings" or pid.startswith("wing"):
        all_v: list[np.ndarray] = []
        all_t: list[np.ndarray] = []
        all_j: list[np.ndarray] = []
        all_w: list[np.ndarray] = []
        v_off = 0
        for side, b1_name, b2_name, sgn in (("L", "Wing_L1", "Wing_L2", 1.0), ("R", "Wing_R1", "Wing_R2", -1.0)):
            p1 = joint_world[BONE_INDEX_36[b1_name]]
            p2 = joint_world[BONE_INDEX_36[b2_name]]
            p3 = p2 + np.array([sgn * 0.28 * s, 0.08 * s, -0.06 * s])
            centers = np.vstack([p1, p2, p3])
            radii = np.array([0.032, 0.026, 0.012], dtype=np.float64) * s
            verts, tris = _make_closed_tube(centers, radii, n_seg=6)
            n = len(verts)
            j = np.zeros((n, 4), dtype=np.uint16)
            w = np.zeros((n, 4), dtype=np.float32)
            j[:, 0] = BONE_INDEX_36[b1_name]
            j[:, 1] = BONE_INDEX_36[b2_name]
            frac = np.clip((np.abs(verts[:, 0]) - abs(p1[0])) / max(abs(p3[0] - p1[0]), 1e-4), 0.0, 1.0)
            w[:, 0] = (1.0 - frac).astype(np.float32)
            w[:, 1] = frac.astype(np.float32)
            j, w = _normalize_top4(j, w)
            all_v.append(verts)
            all_t.append(tris + v_off)
            all_j.append(j)
            all_w.append(w)
            v_off += n
        return {
            "name": f"part_{slot}_{part_id}",
            "positions": np.vstack(all_v),
            "triangles": np.vstack(all_t),
            "joints": np.vstack(all_j),
            "weights": np.vstack(all_w),
            "material": "part_accent",
        }

    if slot in ("pelvis", "pelvis.genital") or pid.startswith("pelvis_"):
        p0 = joint_world[BONE_INDEX_36["GenBase"]]
        p1 = joint_world[BONE_INDEX_36["Gen01"]]
        p2 = joint_world[BONE_INDEX_36["Gen02"]]
        p3 = joint_world[BONE_INDEX_36["Gen03"]]
        centers = np.vstack([p0, p1, p2, p3])
        radii = np.array([0.028, 0.026, 0.022, 0.015], dtype=np.float64) * s
        verts, tris = _make_closed_tube(centers, radii, n_seg=8)
        n = len(verts)
        j = np.zeros((n, 4), dtype=np.uint16)
        w = np.zeros((n, 4), dtype=np.float32)
        j[:, 0] = BONE_INDEX_36["GenBase"]
        j[:, 1] = BONE_INDEX_36["Gen01"]
        j[:, 2] = BONE_INDEX_36["Gen02"]
        w[:, 0] = 0.4
        w[:, 1] = 0.35
        w[:, 2] = 0.25
        return {
            "name": f"part_{slot}_{part_id}",
            "positions": verts,
            "triangles": tris,
            "joints": j,
            "weights": w,
            "material": "part_accent",
        }

    # Generic head/horn/accessory socketed part attached to Head or Chest
    anchor_bone = "Head" if slot in ("head", "ears", "horns", "brow") else "Chest"
    p0 = joint_world[BONE_INDEX_36[anchor_bone]] + np.array([0.0, 0.06 * s, 0.0])
    p1 = p0 + np.array([0.0, 0.08 * s, 0.02 * s])
    verts, tris = _make_closed_tube(np.vstack([p0, p1]), np.array([0.022 * s, 0.012 * s]), n_seg=6)
    n = len(verts)
    j = np.zeros((n, 4), dtype=np.uint16)
    w = np.zeros((n, 4), dtype=np.float32)
    j[:, 0] = BONE_INDEX_36[anchor_bone]
    w[:, 0] = 1.0
    return {
        "name": f"part_{slot}_{part_id}",
        "positions": verts,
        "triangles": tris,
        "joints": j,
        "weights": w,
        "material": "part_accent",
    }


def build_fur_layer_mesh(
    body_positions_gltf: np.ndarray,
    body_triangles: np.ndarray,
    body_end: int,
    fur_profile: dict[str, Any],
    joint_world: np.ndarray,
    export_scale: float = 1.0,
) -> dict[str, Any] | None:
    """Generate a lightweight, skinned, outward-oriented fur-card layer over the
    body surface driven by ``fur_profile`` density and length parameters."""
    regions = fur_profile.get("regions") if isinstance(fur_profile, dict) else None
    if not isinstance(regions, dict) or not regions:
        return None

    # Aggregate coat density & card length from torso/ruff regions
    densities = [float(r.get("density", 0.5)) for r in regions.values() if isinstance(r, dict)]
    lengths = [float(r.get("length_m", 0.04)) for r in regions.values() if isinstance(r, dict)]
    avg_density = float(np.clip(np.mean(densities) if densities else 0.5, 0.1, 1.0))
    avg_length = float(np.clip(np.mean(lengths) if lengths else 0.04, 0.01, 0.15)) * float(export_scale)

    # Select well-spaced body triangles as fur card anchors
    body_mask = (body_triangles < body_end).all(axis=1)
    body_tris = body_triangles[body_mask]
    if len(body_tris) == 0:
        return None

    target_cards = max(32, min(280, int(round(avg_density * 240))))
    step = max(1, len(body_tris) // target_cards)
    sampled = body_tris[::step][:target_cards]

    pos = np.asarray(body_positions_gltf, dtype=np.float64)
    v0 = pos[sampled[:, 0]]
    v1 = pos[sampled[:, 1]]
    v2 = pos[sampled[:, 2]]
    centers = (v0 + v1 + v2) / 3.0
    e1 = v1 - v0
    e2 = v2 - v0
    fn = np.cross(e1, e2)
    fn_len = np.linalg.norm(fn, axis=1, keepdims=True)
    card_w = max(0.012 * float(export_scale), avg_length * 0.35)
    card_l = max(0.018 * float(export_scale), avg_length * 0.85)
    floor_y = float(pos[:, 1].min()) if len(pos) else 0.0
    valid = (fn_len[:, 0] > 1e-10) & (centers[:, 1] > floor_y + card_l * 1.1)
    if not np.any(valid):
        return None
    centers = centers[valid]
    normals = fn[valid] / fn_len[valid]

    # Build a tapered 2-triangle fur card per sampled anchor pointing downward + outward
    down = np.array([0.0, -1.0, 0.0], dtype=np.float64)

    n_cards = len(centers)
    card_verts = np.zeros((n_cards * 4, 3), dtype=np.float64)
    card_tris = np.zeros((n_cards * 2, 3), dtype=np.int64)

    for i in range(n_cards):
        nrm = normals[i]
        # Tangent along coat flow (projected downward)
        flow = down - float(np.dot(down, nrm)) * nrm
        flen = float(np.linalg.norm(flow))
        if flen < 1e-6:
            flow = np.array([0.0, 0.0, -1.0], dtype=np.float64)
            flow = flow - float(np.dot(flow, nrm)) * nrm
            flen = max(float(np.linalg.norm(flow)), 1e-6)
        flow /= flen
        side = np.cross(nrm, flow)
        side /= max(float(np.linalg.norm(side)), 1e-6)

        root = centers[i] + 0.002 * float(export_scale) * nrm
        tip = root + card_l * flow + 0.35 * card_l * nrm
        p_bl = root - 0.5 * card_w * side
        p_br = root + 0.5 * card_w * side
        p_tl = tip - 0.2 * card_w * side
        p_tr = tip + 0.2 * card_w * side

        base_v = i * 4
        card_verts[base_v + 0] = p_bl
        card_verts[base_v + 1] = p_br
        card_verts[base_v + 2] = p_tr
        card_verts[base_v + 3] = p_tl

        # Ensure outward-facing normal agrees with surface normal
        c_nrm = np.cross(p_br - p_bl, p_tr - p_bl)
        if float(np.dot(c_nrm, nrm)) >= 0.0:
            card_tris[i * 2 + 0] = (base_v, base_v + 1, base_v + 2)
            card_tris[i * 2 + 1] = (base_v, base_v + 2, base_v + 3)
        else:
            card_tris[i * 2 + 0] = (base_v, base_v + 2, base_v + 1)
            card_tris[i * 2 + 1] = (base_v, base_v + 3, base_v + 2)

    joints, weights = compute_body_skin_weights(card_verts, joint_world, export_scale=export_scale)
    return {
        "name": f"fur_{fur_profile.get('profile', 'coat')}",
        "positions": card_verts,
        "triangles": card_tris,
        "joints": joints,
        "weights": weights,
        "material": "fur_coat",
    }


# Canonical 36-bone contract (must match qa-gauntlet/validate_glb.py CONTRACT_BONES)
CONTRACT_BONES: tuple[str, ...] = (
    "Root", "Pelvis", "Spine1", "Chest", "Neck", "Head", "Jaw", "Ear_L", "Ear_R",
    "Shoulder_L", "Elbow_L", "Wrist_L", "Shoulder_R", "Elbow_R", "Wrist_R",
    "Hip_L", "Knee_L", "Ankle_L", "Foot_L", "Hip_R", "Knee_R", "Ankle_R", "Foot_R",
    "Wing_L1", "Wing_L2", "Wing_R1", "Wing_R2",
    "Tail_1", "Tail_2", "Tail_3",
    "GenBase", "GenScrot", "Gen01", "Gen02", "Gen03", "Gen04",
)

BONE_INDEX: dict[str, int] = {name: idx for idx, name in enumerate(CONTRACT_BONES)}

BONE_PARENTS: dict[str, Optional[str]] = {
    "Root": None,
    "Pelvis": "Root",
    "Spine1": "Pelvis",
    "Chest": "Spine1",
    "Neck": "Chest",
    "Head": "Neck",
    "Jaw": "Head",
    "Ear_L": "Head",
    "Ear_R": "Head",
    "Shoulder_L": "Chest",
    "Elbow_L": "Shoulder_L",
    "Wrist_L": "Elbow_L",
    "Shoulder_R": "Chest",
    "Elbow_R": "Shoulder_R",
    "Wrist_R": "Elbow_R",
    "Hip_L": "Pelvis",
    "Knee_L": "Hip_L",
    "Ankle_L": "Knee_L",
    "Foot_L": "Ankle_L",
    "Hip_R": "Pelvis",
    "Knee_R": "Hip_R",
    "Ankle_R": "Knee_R",
    "Foot_R": "Ankle_R",
    "Wing_L1": "Chest",
    "Wing_L2": "Wing_L1",
    "Wing_R1": "Chest",
    "Wing_R2": "Wing_R1",
    "Tail_1": "Pelvis",
    "Tail_2": "Tail_1",
    "Tail_3": "Tail_2",
    "GenBase": "Pelvis",
    "GenScrot": "GenBase",
    "Gen01": "GenBase",
    "Gen02": "Gen01",
    "Gen03": "Gen02",
    "Gen04": "Gen03",
}

RIG_HIERARCHY: tuple[tuple[str, str | None], ...] = tuple(
    (b, BONE_PARENTS[b]) for b in CONTRACT_BONES
)
RIG_PARENTS: tuple[int | None, ...] = tuple(
    None if BONE_PARENTS[b] is None else BONE_INDEX[BONE_PARENTS[b]]
    for b in CONTRACT_BONES
)
assert len(CONTRACT_BONES) == 36

# Canonical world rest joint positions in glTF Y-up metres (+X char left, +Y up, +Z forward)
DEFAULT_WORLD_REST_POS: dict[str, tuple[float, float, float]] = {
    "Root": (0.0, 0.0, 0.0),
    "Pelvis": (0.0, 0.850, 0.018),
    "Spine1": (0.0, 1.030, 0.022),
    "Chest": (0.0, 1.240, 0.015),
    "Neck": (0.0, 1.410, 0.025),
    "Head": (0.0, 1.485, 0.055),
    "Jaw": (0.0, 1.445, 0.095),
    "Ear_L": (0.068, 1.545, 0.045),
    "Ear_R": (-0.068, 1.545, 0.045),
    "Shoulder_L": (0.188, 1.240, 0.008),
    "Elbow_L": (0.348, 1.130, 0.037),
    "Wrist_L": (0.476, 0.963, 0.265),
    "Shoulder_R": (-0.188, 1.240, 0.008),
    "Elbow_R": (-0.348, 1.130, 0.037),
    "Wrist_R": (-0.476, 0.963, 0.265),
    "Hip_L": (0.098, 0.800, 0.016),
    "Knee_L": (0.147, 0.461, 0.025),
    "Ankle_L": (0.184, 0.079, 0.026),
    "Foot_L": (0.189, 0.015, 0.148),
    "Hip_R": (-0.098, 0.800, 0.016),
    "Knee_R": (-0.147, 0.461, 0.025),
    "Ankle_R": (-0.184, 0.079, 0.026),
    "Foot_R": (-0.189, 0.015, 0.148),
    "Wing_L1": (0.100, 1.300, -0.090),
    "Wing_L2": (0.380, 1.440, -0.150),
    "Wing_R1": (-0.100, 1.300, -0.090),
    "Wing_R2": (-0.380, 1.440, -0.150),
    "Tail_1": (0.0, 0.830, -0.095),
    "Tail_2": (0.0, 0.800, -0.235),
    "Tail_3": (0.0, 0.830, -0.375),
    "GenBase": (0.0, 0.790, 0.105),
    "GenScrot": (0.0, 0.750, 0.110),
    "Gen01": (0.0, 0.795, 0.135),
    "Gen02": (0.0, 0.790, 0.175),
    "Gen03": (0.0, 0.790, 0.215),
    "Gen04": (0.0, 0.795, 0.250),
}

# Somatic deform bones used on general body/head/coat surfaces (excludes Root, Wings, Tail, Gen*)
BODY_SOMATIC_BONES: tuple[str, ...] = (
    "Pelvis", "Spine1", "Chest", "Neck", "Head", "Jaw", "Ear_L", "Ear_R",
    "Shoulder_L", "Elbow_L", "Wrist_L", "Shoulder_R", "Elbow_R", "Wrist_R",
    "Hip_L", "Knee_L", "Ankle_L", "Foot_L", "Hip_R", "Knee_R", "Ankle_R", "Foot_R",
)

# Torso-to-head axial chain (excludes Jaw, Ear_L, Ear_R to prevent facial/cranial bleed)
TORSO_HEAD_BONES: tuple[str, ...] = (
    "Pelvis", "Spine1", "Chest", "Neck", "Head",
)

# Module sub-bone -> nearest contract bone mapping so assembled characters maintain 36/36 contract
MODULE_BONE_REMAP: dict[str, str] = {
    "EarBase_L": "Ear_L", "Ear1_L": "Ear_L", "Ear2_L": "Ear_L", "EarTip_L": "Ear_L",
    "EarBase_R": "Ear_R", "Ear1_R": "Ear_R", "Ear2_R": "Ear_R", "EarTip_R": "Ear_R",
    "Tail_4": "Tail_3", "Tail_5": "Tail_3", "Tail_6": "Tail_3",
    "Hock_L": "Ankle_L", "Hock_R": "Ankle_R",
    "Metatarsus_L": "Foot_L", "Dewclaw_L": "Foot_L",
    "Toe2_1_L": "Foot_L", "Toe2_2_L": "Foot_L",
    "Toe3_1_L": "Foot_L", "Toe3_2_L": "Foot_L",
    "Toe4_1_L": "Foot_L", "Toe4_2_L": "Foot_L",
    "Toe5_1_L": "Foot_L", "Toe5_2_L": "Foot_L",
    "Metatarsus_R": "Foot_R", "Dewclaw_R": "Foot_R",
    "Toe2_1_R": "Foot_R", "Toe2_2_R": "Foot_R",
    "Toe3_1_R": "Foot_R", "Toe3_2_R": "Foot_R",
    "Toe4_1_R": "Foot_R", "Toe4_2_R": "Foot_R",
    "Toe5_1_R": "Foot_R", "Toe5_2_R": "Foot_R",
    "Thumb1_L": "Wrist_L", "Thumb2_L": "Wrist_L", "Thumb3_L": "Wrist_L",
    "Index1_L": "Wrist_L", "Index2_L": "Wrist_L", "Index3_L": "Wrist_L",
    "Middle1_L": "Wrist_L", "Middle2_L": "Wrist_L", "Middle3_L": "Wrist_L",
    "Ring1_L": "Wrist_L", "Ring2_L": "Wrist_L", "Ring3_L": "Wrist_L",
    "Pinky1_L": "Wrist_L", "Pinky2_L": "Wrist_L", "Pinky3_L": "Wrist_L",
    "Thumb1_R": "Wrist_R", "Thumb2_R": "Wrist_R", "Thumb3_R": "Wrist_R",
    "Index1_R": "Wrist_R", "Index2_R": "Wrist_R", "Index3_R": "Wrist_R",
    "Middle1_R": "Wrist_R", "Middle2_R": "Wrist_R", "Middle3_R": "Wrist_R",
    "Ring1_R": "Wrist_R", "Ring2_R": "Wrist_R", "Ring3_R": "Wrist_R",
    "Pinky1_R": "Wrist_R", "Pinky2_R": "Wrist_R", "Pinky3_R": "Wrist_R",
}

HEAD_V5_SCALE: float = 0.42 / 1.74  # Canonical Sen/Pyn head-units -> metres scale


def frame1_to_gltf_yup(positions: np.ndarray, *, z_floor: Optional[float] = None) -> tuple[np.ndarray, float]:
    """Convert stored base frame-1 [width, depth(+fwd), height(+up)] to glTF Y-up [X, Y(+up), Z(+fwd)].

    Note: frame 1 was constructed as [obj.x, obj.z, obj.y] without flipping
    triangle winding, so permuting back to [X, Z_f1 - z_floor, Y_f1] restores
    outward right-handed CCW face normals with the original triangle indices.
    """
    pos = np.asarray(positions, dtype=np.float64)
    floor = float(pos[:, 2].min()) if z_floor is None else float(z_floor)
    yup = np.stack([pos[:, 0], pos[:, 2] - floor, pos[:, 1]], axis=1)
    return yup, floor


def frame1_delta_to_gltf_yup(delta: np.ndarray) -> np.ndarray:
    """Convert a frame-1 displacement field [dx, dfwd, dup] to glTF Y-up [dx, dup, dfwd]."""
    d = np.asarray(delta, dtype=np.float64)
    return np.stack([d[:, 0], d[:, 2], d[:, 1]], axis=1)


@dataclass(frozen=True)
class RigSpec:
    """36-bone rig geometry in glTF Y-up metres."""

    names: tuple[str, ...]
    parents: dict[str, Optional[str]]
    world_pos: dict[str, np.ndarray]
    local_pos: dict[str, np.ndarray]
    segments: dict[str, tuple[np.ndarray, np.ndarray]]
    inverse_bind_matrices_colmajor: np.ndarray  # (36, 16) float32 column-major

    @classmethod
    def canonical(cls, height_scale: float = 1.0, *, y_offset: float = 0.0) -> "RigSpec":
        offset_vec = np.array([0.0, float(y_offset), 0.0], dtype=np.float64)
        world_pos: dict[str, np.ndarray] = {
            b: np.array(DEFAULT_WORLD_REST_POS[b], dtype=np.float64) * float(height_scale) + offset_vec
            for b in CONTRACT_BONES
        }
        local_pos: dict[str, np.ndarray] = {}
        for b in CONTRACT_BONES:
            p = BONE_PARENTS[b]
            local_pos[b] = world_pos[b] - world_pos[p] if p is not None else world_pos[b].copy()

        # Primary segment endpoints for distance-to-bone skinning
        seg_tail_child: dict[str, Optional[str]] = {
            "Root": "Pelvis",
            "Pelvis": "Spine1",
            "Spine1": "Chest",
            "Chest": "Neck",
            "Neck": "Head",
            "Head": None,
            "Jaw": None,
            "Ear_L": None,
            "Ear_R": None,
            "Shoulder_L": "Elbow_L",
            "Elbow_L": "Wrist_L",
            "Wrist_L": None,
            "Shoulder_R": "Elbow_R",
            "Elbow_R": "Wrist_R",
            "Wrist_R": None,
            "Hip_L": "Knee_L",
            "Knee_L": "Ankle_L",
            "Ankle_L": "Foot_L",
            "Foot_L": None,
            "Hip_R": "Knee_R",
            "Knee_R": "Ankle_R",
            "Ankle_R": "Foot_R",
            "Foot_R": None,
            "Wing_L1": "Wing_L2",
            "Wing_L2": None,
            "Wing_R1": "Wing_R2",
            "Wing_R2": None,
            "Tail_1": "Tail_2",
            "Tail_2": "Tail_3",
            "Tail_3": None,
            "GenBase": "Gen01",
            "GenScrot": None,
            "Gen01": "Gen02",
            "Gen02": "Gen03",
            "Gen03": "Gen04",
            "Gen04": None,
        }
        leaf_offsets = {
            "Head": np.array([0.0, 0.14, 0.02]),
            "Jaw": np.array([0.0, -0.025, 0.075]),
            "Ear_L": np.array([0.045, 0.085, 0.0]),
            "Ear_R": np.array([-0.045, 0.085, 0.0]),
            "Wrist_L": np.array([0.055, -0.075, 0.045]),
            "Wrist_R": np.array([-0.055, -0.075, 0.045]),
            "Foot_L": np.array([0.0, -0.005, 0.065]),
            "Foot_R": np.array([0.0, -0.005, 0.065]),
            "Wing_L2": np.array([0.24, 0.08, -0.04]),
            "Wing_R2": np.array([-0.24, 0.08, -0.04]),
            "Tail_3": np.array([0.0, 0.03, -0.14]),
            "GenScrot": np.array([0.0, -0.03, 0.0]),
            "Gen04": np.array([0.0, 0.005, 0.035]),
        }
        segments: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for b in CONTRACT_BONES:
            head = world_pos[b]
            child = seg_tail_child[b]
            if child is not None:
                tail = world_pos[child]
            else:
                tail = head + leaf_offsets[b] * float(height_scale)
            segments[b] = (head, tail)

        ibms = np.zeros((len(CONTRACT_BONES), 16), dtype=np.float32)
        for idx, b in enumerate(CONTRACT_BONES):
            # Row-major inverse bind matrix for pure translation T(w) is T(-w);
            # glTF stores 4x4 matrices column-major -> mat.T.ravel()
            mat = np.eye(4, dtype=np.float32)
            mat[:3, 3] = (-world_pos[b]).astype(np.float32)
            ibms[idx] = mat.T.ravel()

        return cls(
            names=CONTRACT_BONES,
            parents=dict(BONE_PARENTS),
            world_pos=world_pos,
            local_pos=local_pos,
            segments=segments,
            inverse_bind_matrices_colmajor=ibms,
        )

    @classmethod
    def from_world_positions(
        cls,
        world_positions_yup: np.ndarray,
        *,
        height_scale: float = 1.0,
    ) -> "RigSpec":
        """Build a RigSpec directly from a (36, 3) Y-up joint position array."""
        jp = np.asarray(world_positions_yup, dtype=np.float64)
        if jp.shape != (len(CONTRACT_BONES), 3) or not np.isfinite(jp).all():
            raise GeometryError(
                f"RigSpec.from_world_positions: expected finite ({len(CONTRACT_BONES)}, 3) array, got {jp.shape}"
            )
        world_pos: dict[str, np.ndarray] = {
            b: jp[idx].copy() for idx, b in enumerate(CONTRACT_BONES)
        }
        local_pos: dict[str, np.ndarray] = {}
        for b in CONTRACT_BONES:
            p = BONE_PARENTS[b]
            local_pos[b] = world_pos[b] - world_pos[p] if p is not None else world_pos[b].copy()

        seg_tail_child: dict[str, Optional[str]] = {
            "Root": "Pelvis",
            "Pelvis": "Spine1",
            "Spine1": "Chest",
            "Chest": "Neck",
            "Neck": "Head",
            "Head": None,
            "Jaw": None,
            "Ear_L": None,
            "Ear_R": None,
            "Shoulder_L": "Elbow_L",
            "Elbow_L": "Wrist_L",
            "Wrist_L": None,
            "Shoulder_R": "Elbow_R",
            "Elbow_R": "Wrist_R",
            "Wrist_R": None,
            "Hip_L": "Knee_L",
            "Knee_L": "Ankle_L",
            "Ankle_L": "Foot_L",
            "Foot_L": None,
            "Hip_R": "Knee_R",
            "Knee_R": "Ankle_R",
            "Ankle_R": "Foot_R",
            "Foot_R": None,
            "Wing_L1": "Wing_L2",
            "Wing_L2": None,
            "Wing_R1": "Wing_R2",
            "Wing_R2": None,
            "Tail_1": "Tail_2",
            "Tail_2": "Tail_3",
            "Tail_3": None,
            "GenBase": "Gen01",
            "GenScrot": None,
            "Gen01": "Gen02",
            "Gen02": "Gen03",
            "Gen03": "Gen04",
            "Gen04": None,
        }
        leaf_offsets = {
            "Head": np.array([0.0, 0.14, 0.02]),
            "Jaw": np.array([0.0, -0.025, 0.075]),
            "Ear_L": np.array([0.045, 0.085, 0.0]),
            "Ear_R": np.array([-0.045, 0.085, 0.0]),
            "Wrist_L": np.array([0.055, -0.075, 0.045]),
            "Wrist_R": np.array([-0.055, -0.075, 0.045]),
            "Foot_L": np.array([0.0, -0.005, 0.065]),
            "Foot_R": np.array([0.0, -0.005, 0.065]),
            "Wing_L2": np.array([0.24, 0.08, -0.04]),
            "Wing_R2": np.array([-0.24, 0.08, -0.04]),
            "Tail_3": np.array([0.0, 0.03, -0.14]),
            "GenScrot": np.array([0.0, -0.03, 0.0]),
            "Gen04": np.array([0.0, 0.005, 0.035]),
        }
        segments: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for b in CONTRACT_BONES:
            head = world_pos[b]
            child = seg_tail_child[b]
            if child is not None:
                tail = world_pos[child]
            else:
                tail = head + leaf_offsets[b] * float(height_scale)
            segments[b] = (head, tail)

        ibms = np.zeros((len(CONTRACT_BONES), 16), dtype=np.float32)
        for idx, b in enumerate(CONTRACT_BONES):
            mat = np.eye(4, dtype=np.float32)
            mat[:3, 3] = (-world_pos[b]).astype(np.float32)
            ibms[idx] = mat.T.ravel()

        return cls(
            names=CONTRACT_BONES,
            parents=dict(BONE_PARENTS),
            world_pos=world_pos,
            local_pos=local_pos,
            segments=segments,
            inverse_bind_matrices_colmajor=ibms,
        )

    def to_skin_dict(
        self,
        joints_0: np.ndarray,
        weights_0: np.ndarray,
    ) -> dict[str, Any]:
        """Build the skin descriptor consumed by core.geometry.write_glb."""
        return {
            "bone_names": list(self.names),
            "parents": dict(self.parents),
            "local_translations": {b: self.local_pos[b].tolist() for b in self.names},
            "inverse_bind_matrices": self.inverse_bind_matrices_colmajor,
            "joints_0": np.ascontiguousarray(joints_0, dtype=np.uint16),
            "weights_0": np.ascontiguousarray(weights_0, dtype=np.float32),
        }


def _segment_distance(points: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    denom = float(ab @ ab)
    if denom <= 1e-12:
        return np.linalg.norm(points - a, axis=1)
    t = np.clip(((points - a) @ ab) / denom, 0.0, 1.0)
    proj = a + t[:, None] * ab
    return np.linalg.norm(points - proj, axis=1)


def _unit_vec(v: np.ndarray, fallback: tuple[float, float, float] = (0.0, 1.0, 0.0)) -> np.ndarray:
    norm = float(np.linalg.norm(v))
    if norm <= 1e-12:
        return np.array(fallback, dtype=np.float64)
    return v / norm


def _chain_joint_plane_weights(
    pts: np.ndarray,
    joint_planes: Sequence[tuple[np.ndarray, np.ndarray, float]],
) -> np.ndarray:
    """Compute exact partition-of-unity weights along a linear parent-child bone chain.

    For a chain of ``m`` bones with ``m - 1`` consecutive joint planes
    ``(plane_center, unit_axis, half_width)``, each plane produces
    ``alpha_i = smoothstep(-half_width_i, +half_width_i, (p - center_i) . axis_i)``.
    Non-adjacent bones receive strictly 0.0 weight outside their narrow transition bands.
    """
    n = len(pts)
    m = len(joint_planes) + 1
    out = np.zeros((n, m), dtype=np.float64)
    if m == 1:
        out[:, 0] = 1.0
        return out

    alphas: list[np.ndarray] = []
    for center, axis, half_w in joint_planes:
        hw = max(float(half_w), 1e-4)
        s = (pts - center[None, :]) @ axis
        alphas.append(smoothstep(-hw, hw, s))

    # Product cascade guarantees sum_i w_i == 1.0 identically with zero non-adjacent bleed
    rem = np.ones(n, dtype=np.float64)
    for i, a in enumerate(alphas):
        out[:, i] = rem * (1.0 - a)
        rem = rem * a
    out[:, -1] = rem
    return out


def _min_chain_segment_distance(
    pts: np.ndarray,
    bones: Sequence[str],
    rig: RigSpec,
) -> np.ndarray:
    dists = [_segment_distance(pts, *rig.segments[b]) for b in bones]
    return np.minimum.reduce(dists)


def _compute_somatic_chain_weights(
    pts: np.ndarray,
    rig: RigSpec,
    cand_set: set[str],
) -> dict[str, np.ndarray]:
    """Deterministic world-space joint-plane capsule blending for somatic body/head meshes.

    Partitions space across torso-head, left/right arm, and left/right leg chains with
    narrow (2-4 cm) joint transition bands and locks cranial, distal hand, and distal
    foot zones to 1.0 on Head, Wrist_L/R, and Foot_L/R respectively.
    """
    n = len(pts)
    x = pts[:, 0]
    y = pts[:, 1]
    wp = rig.world_pos

    torso_chain = [b for b in TORSO_HEAD_BONES if b in cand_set]
    arm_l_chain = [b for b in ("Shoulder_L", "Elbow_L", "Wrist_L") if b in cand_set]
    arm_r_chain = [b for b in ("Shoulder_R", "Elbow_R", "Wrist_R") if b in cand_set]
    leg_l_chain = [b for b in ("Hip_L", "Knee_L", "Ankle_L", "Foot_L") if b in cand_set]
    leg_r_chain = [b for b in ("Hip_R", "Knee_R", "Ankle_R", "Foot_R") if b in cand_set]

    # 1. Per-chain axial joint-plane weights
    chain_bone_w: dict[str, np.ndarray] = {}

    if torso_chain:
        planes: list[tuple[np.ndarray, np.ndarray, float]] = []
        for p_b, c_b in zip(torso_chain[:-1], torso_chain[1:]):
            u = _unit_vec(wp[c_b] - wp[p_b], (0.0, 1.0, 0.0))
            seg_len = float(np.linalg.norm(wp[c_b] - wp[p_b]))
            if p_b == "Neck" and c_b == "Head":
                # Centered midway between Neck and Head with 3 cm band:
                # preserves exact neck-cut continuity (y=1.435) and locks entire cranium
                # (including upper muzzle / NoseLeather / Eyeballs) to Head = 1.0.
                center = wp[p_b] + 0.50 * (wp[c_b] - wp[p_b])
                hw = min(0.015, max(0.010, 0.20 * seg_len))
            else:
                center = wp[c_b]
                hw = min(0.018, max(0.010, 0.12 * seg_len))
            planes.append((center, u, hw))
        tw = _chain_joint_plane_weights(pts, planes)
        for idx, b in enumerate(torso_chain):
            chain_bone_w[b] = tw[:, idx]

    for arm_chain in (arm_l_chain, arm_r_chain):
        if not arm_chain:
            continue
        planes = []
        for p_b, c_b in zip(arm_chain[:-1], arm_chain[1:]):
            u = _unit_vec(wp[c_b] - wp[p_b], (1.0 if c_b.endswith("_L") else -1.0, 0.0, 0.0))
            seg_len = float(np.linalg.norm(wp[c_b] - wp[p_b]))
            if c_b.startswith("Wrist_"):
                # Place 3 cm wrist transition band immediately proximal to Wrist joint plane
                # so all distal hand vertices beyond Wrist_L/R are strictly locked to 1.0.
                hw = min(0.015, max(0.010, 0.08 * seg_len))
                center = wp[c_b] - hw * u
            else:
                hw = min(0.018, max(0.010, 0.10 * seg_len))
                center = wp[c_b]
            planes.append((center, u, hw))
        aw = _chain_joint_plane_weights(pts, planes)
        for idx, b in enumerate(arm_chain):
            chain_bone_w[b] = aw[:, idx]

    for leg_chain in (leg_l_chain, leg_r_chain):
        if not leg_chain:
            continue
        planes = []
        for p_b, c_b in zip(leg_chain[:-1], leg_chain[1:]):
            u = _unit_vec(wp[c_b] - wp[p_b], (0.0, -1.0, 0.0))
            seg_len = float(np.linalg.norm(wp[c_b] - wp[p_b]))
            if c_b.startswith("Foot_"):
                # Narrow 3 cm ankle-to-foot band locking distal foot vertices to Foot_L/R = 1.0
                hw = min(0.015, max(0.010, 0.12 * seg_len))
                center = wp[p_b] + 0.35 * (wp[c_b] - wp[p_b])
            elif c_b.startswith("Ankle_"):
                hw = min(0.015, max(0.010, 0.08 * seg_len))
                center = wp[c_b]
            else:
                hw = min(0.018, max(0.010, 0.10 * seg_len))
                center = wp[c_b]
            planes.append((center, u, hw))
        lw = _chain_joint_plane_weights(pts, planes)
        for idx, b in enumerate(leg_chain):
            chain_bone_w[b] = lw[:, idx]

    # 2. Smooth, narrow-band chain membership weights (zero cross-chain bleed away from roots)
    # Torso-head is the default chain; arms blend out past Shoulder_L/R, legs blend out below Hip_L/R.
    has_arms = bool(arm_l_chain or arm_r_chain)
    has_legs = bool(leg_l_chain or leg_r_chain)

    if not has_arms and not has_legs:
        return chain_bone_w

    torso_d = (
        _min_chain_segment_distance(pts, torso_chain, rig)
        if torso_chain
        else np.full(n, 1e6, dtype=np.float64)
    )

    arm_l_m = np.zeros(n, dtype=np.float64)
    arm_r_m = np.zeros(n, dtype=np.float64)
    leg_l_m = np.zeros(n, dtype=np.float64)
    leg_r_m = np.zeros(n, dtype=np.float64)

    # Strict neck/head guard so limbs never bleed onto neck seam or cranium
    neck_y = float(wp["Neck"][1])
    below_neck_guard = 1.0 - smoothstep(neck_y - 0.06, neck_y - 0.02, y)

    if arm_l_chain:
        d_al = _min_chain_segment_distance(pts, arm_l_chain, rig)
        u_sh_l = _unit_vec(wp["Shoulder_L"] - wp["Chest"], (1.0, 0.0, 0.0))
        s_sh_l = (pts - wp["Shoulder_L"][None, :]) @ u_sh_l
        # Arm starts smoothly across a 3 cm band around Shoulder_L plane & capsule competition
        plane_gate = smoothstep(-0.020, 0.015, s_sh_l)
        dist_gate = smoothstep(-0.015, 0.015, torso_d - d_al)
        side_gate = smoothstep(0.02, 0.06, x)
        arm_l_m = np.maximum(plane_gate * side_gate, dist_gate * smoothstep(-0.04, 0.0, s_sh_l)) * below_neck_guard

    if arm_r_chain:
        d_ar = _min_chain_segment_distance(pts, arm_r_chain, rig)
        u_sh_r = _unit_vec(wp["Shoulder_R"] - wp["Chest"], (-1.0, 0.0, 0.0))
        s_sh_r = (pts - wp["Shoulder_R"][None, :]) @ u_sh_r
        plane_gate = smoothstep(-0.020, 0.015, s_sh_r)
        dist_gate = smoothstep(-0.015, 0.015, torso_d - d_ar)
        side_gate = smoothstep(0.02, 0.06, -x)
        arm_r_m = np.maximum(plane_gate * side_gate, dist_gate * smoothstep(-0.04, 0.0, s_sh_r)) * below_neck_guard

    if leg_l_chain or leg_r_chain:
        hip_y = float(wp["Hip_L"][1]) if "Hip_L" in wp else float(wp["Pelvis"][1]) - 0.05
        # Smooth 3.5 cm transition across hip plane; above hip_y + 0.018 legs have strictly 0.0 weight
        below_hip = 1.0 - smoothstep(hip_y - 0.018, hip_y + 0.018, y)
        # Ensure arms win if a hand hangs down near hip height
        not_arm = np.clip(1.0 - (arm_l_m + arm_r_m), 0.0, 1.0)
        leg_total = below_hip * not_arm
        if leg_l_chain and leg_r_chain:
            # Narrow 2 cm midline split prevents L/R thigh cross-bleed
            l_share = smoothstep(-0.010, 0.010, x)
            leg_l_m = leg_total * l_share
            leg_r_m = leg_total * (1.0 - l_share)
        elif leg_l_chain:
            leg_l_m = leg_total * smoothstep(-0.010, 0.010, x)
        elif leg_r_chain:
            leg_r_m = leg_total * smoothstep(-0.010, 0.010, -x)

    limb_sum = arm_l_m + arm_r_m + leg_l_m + leg_r_m
    over = limb_sum > 1.0
    if np.any(over):
        inv = 1.0 / limb_sum[over]
        arm_l_m[over] *= inv
        arm_r_m[over] *= inv
        leg_l_m[over] *= inv
        leg_r_m[over] *= inv
        limb_sum = arm_l_m + arm_r_m + leg_l_m + leg_r_m

    torso_m = np.clip(1.0 - limb_sum, 0.0, 1.0) if torso_chain else np.zeros(n, dtype=np.float64)

    out: dict[str, np.ndarray] = {}
    for b in torso_chain:
        out[b] = torso_m * chain_bone_w[b]
    for b in arm_l_chain:
        out[b] = arm_l_m * chain_bone_w[b]
    for b in arm_r_chain:
        out[b] = arm_r_m * chain_bone_w[b]
    for b in leg_l_chain:
        out[b] = leg_l_m * chain_bone_w[b]
    for b in leg_r_chain:
        out[b] = leg_r_m * chain_bone_w[b]
    return out


def _compute_subset_joint_plane_weights(
    pts: np.ndarray,
    rig: RigSpec,
    candidates: list[str],
) -> dict[str, np.ndarray]:
    """Joint-plane blending for targeted bone subsets (e.g. Jaw/Head, Ear/Head, Tail, Wings, Gen*)."""
    n = len(pts)
    wp = rig.world_pos
    cand_set = set(candidates)

    if len(candidates) == 1:
        return {candidates[0]: np.ones(n, dtype=np.float64)}

    # Specialised tight hinge band for ("Jaw", "Head")
    if cand_set == {"Jaw", "Head"}:
        u_hj = _unit_vec(wp["Jaw"] - wp["Head"], (0.0, -0.7071, 0.7071))
        # Tight 2 cm hinge transition band along Head -> Jaw centered at +1.5 cm from Head:
        # posterior/superior TMJ hinge stays on Head while all mandible skin around
        # TeethLower (s_hj >= 3.4 cm) reaches Jaw = 1.0.
        center = wp["Head"] + 0.015 * u_hj
        w_pair = _chain_joint_plane_weights(pts, [(center, u_hj, 0.010)])
        return {"Head": w_pair[:, 0], "Jaw": w_pair[:, 1]}

    # Specialised ear-base transition for ("Ear_L", "Head"), ("Ear_R", "Head"), or ("Ear_L", "Ear_R", "Head")
    if cand_set <= {"Ear_L", "Ear_R", "Head"} and "Head" in cand_set:
        out: dict[str, np.ndarray] = {"Head": np.ones(n, dtype=np.float64)}
        x = pts[:, 0]
        for eb in ("Ear_L", "Ear_R"):
            if eb not in cand_set:
                continue
            seg_a, seg_b = rig.segments[eb]
            u_ear = _unit_vec(seg_b - seg_a, (0.45 if eb == "Ear_L" else -0.45, 0.89, 0.0))
            side = smoothstep(-0.010, 0.010, x) if eb == "Ear_L" else smoothstep(-0.010, 0.010, -x)
            s = (pts - seg_a[None, :]) @ u_ear
            a_ear = smoothstep(-0.012, 0.012, s) * side
            out[eb] = a_ear
            out["Head"] = np.clip(out["Head"] - a_ear, 0.0, 1.0)
        return out

    # General parent-child chain/tree in candidates
    roots = [b for b in candidates if BONE_PARENTS.get(b) not in cand_set]
    children_map: dict[str, list[str]] = {b: [] for b in candidates}
    for b in candidates:
        p = BONE_PARENTS.get(b)
        if p in cand_set:
            children_map[p].append(b)

    # Check if candidates form a single linear chain
    if len(roots) == 1 and all(len(v) <= 1 for v in children_map.values()):
        chain = [roots[0]]
        while children_map[chain[-1]]:
            chain.append(children_map[chain[-1]][0])
        planes: list[tuple[np.ndarray, np.ndarray, float]] = []
        for p_b, c_b in zip(chain[:-1], chain[1:]):
            u = _unit_vec(wp[c_b] - wp[p_b], (0.0, 1.0, 0.0))
            seg_len = float(np.linalg.norm(wp[c_b] - wp[p_b]))
            hw = min(0.015, max(0.008, 0.18 * seg_len))
            planes.append((wp[c_b], u, hw))
        cw = _chain_joint_plane_weights(pts, planes)
        return {b: cw[:, i] for i, b in enumerate(chain)}

    # General multi-branch tree: compute capsule distance per bone and sharp narrow-band competition
    out = {}
    dists = np.stack([_segment_distance(pts, *rig.segments[b]) for b in candidates], axis=1)
    min_d = dists.min(axis=1, keepdims=True)
    # 3 cm narrow-band ramp: bones > 3 cm farther than nearest bone contribute strictly 0.0
    band = 0.030
    raw = np.clip(1.0 - (dists - min_d) / band, 0.0, 1.0)
    raw = raw * raw * (3.0 - 2.0 * raw)
    # Apply L/R side guards
    x = pts[:, 0]
    for ci, b in enumerate(candidates):
        if b.endswith("_L"):
            raw[:, ci] *= smoothstep(-0.015, 0.015, x)
        elif b.endswith("_R"):
            raw[:, ci] *= smoothstep(-0.015, 0.015, -x)
        out[b] = raw[:, ci]
    return out



def compute_seam_unified_weights(
    positions_yup: np.ndarray,
    rig: Optional[RigSpec] = None,
    *,
    allowed_bones: Optional[list[str] | tuple[str, ...]] = None,
    rigid_bone: Optional[str] = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic, continuous world-space 4-influence LBS weight field.

    Uses narrow (2-4 cm) joint-plane capsule blending along parent-child bone
    chains with explicit cranial, jaw, and distal extremity locks. Because the
    weight function depends strictly on world-space bind position (x, y, z),
    any two vertices sitting on a shared seam between body, head, and
    socket-matched parts receive identical (JOINTS_0, WEIGHTS_0) tuples
    (0.0 L1 weight divergence).
    """
    rig = rig or RigSpec.canonical()
    pts = np.asarray(positions_yup, dtype=np.float64)
    n = len(pts)
    if n == 0:
        return np.zeros((0, 4), dtype=np.uint16), np.zeros((0, 4), dtype=np.float32)

    if rigid_bone is not None:
        bidx = BONE_INDEX[rigid_bone]
        joints = np.zeros((n, 4), dtype=np.uint16)
        weights = np.zeros((n, 4), dtype=np.float32)
        joints[:, 0] = bidx
        weights[:, 0] = 1.0
        return joints, weights

    candidates = list(allowed_bones) if allowed_bones else list(BODY_SOMATIC_BONES)
    candidates = [b for b in candidates if b in BONE_INDEX and b != "Root"]
    if not candidates:
        candidates = ["Pelvis"]

    cand_set = set(candidates)
    somatic_core = set(TORSO_HEAD_BONES) | {
        "Shoulder_L", "Elbow_L", "Wrist_L", "Shoulder_R", "Elbow_R", "Wrist_R",
        "Hip_L", "Knee_L", "Ankle_L", "Foot_L", "Hip_R", "Knee_R", "Ankle_R", "Foot_R",
    }

    if cand_set <= (somatic_core | {"Jaw", "Ear_L", "Ear_R"}) and len(cand_set & somatic_core) >= 3:
        # Full or partial somatic body/torso-head domain: Jaw/Ear_L/Ear_R do not bleed onto
        # torso, neck, cranium, or upper muzzle.
        weight_map = _compute_somatic_chain_weights(pts, rig, cand_set)
    else:
        weight_map = _compute_subset_joint_plane_weights(pts, rig, candidates)

    scores = np.zeros((n, len(candidates)), dtype=np.float64)
    for ci, bname in enumerate(candidates):
        if bname in weight_map:
            scores[:, ci] = weight_map[bname]

    # Top-4 influences in canonical bone index order on ties
    k_take = min(4, len(candidates))
    order = np.argsort(-scores, axis=1, kind="mergesort")[:, :k_take]
    top_w = np.take_along_axis(scores, order, axis=1)
    top_w[top_w < 1e-4] = 0.0

    cand_indices = np.array([BONE_INDEX[b] for b in candidates], dtype=np.uint16)
    top_j = cand_indices[order]

    joints = np.zeros((n, 4), dtype=np.uint16)
    weights = np.zeros((n, 4), dtype=np.float32)
    joints[:, :k_take] = top_j
    row_sums = top_w.sum(axis=1, keepdims=True)
    zero_rows = (row_sums[:, 0] <= 1e-8)
    row_sums[zero_rows] = 1.0
    norm_w = (top_w / row_sums).astype(np.float32)
    if np.any(zero_rows):
        # Fallback to nearest candidate bone if far from all segments
        nearest_ci = np.argmin(
            np.stack([_segment_distance(pts[zero_rows], *rig.segments[b]) for b in candidates], axis=1),
            axis=1,
        )
        joints[zero_rows, 0] = cand_indices[nearest_ci]
        norm_w[zero_rows] = 0.0
        norm_w[zero_rows, 0] = 1.0

    weights[:, :k_take] = norm_w
    # Zero out joint index where weight is 0 for determinism and cleanliness
    joints = np.where(weights > 0.0, joints, 0).astype(np.uint16)
    # Renormalize in float32 so sum == 1.0 to machine precision
    f32_sum = weights.sum(axis=1, keepdims=True)
    f32_sum[f32_sum == 0] = 1.0
    weights = weights / f32_sum
    return joints, weights


def seam_l1_divergence(
    pos_a: np.ndarray,
    joints_a: np.ndarray,
    weights_a: np.ndarray,
    pos_b: np.ndarray,
    joints_b: np.ndarray,
    weights_b: np.ndarray,
    *,
    tol_m: float = 1e-4,
) -> tuple[int, float]:
    """Compute (matched_seam_pair_count, max_L1_weight_divergence) across shared seam vertices."""
    if len(pos_a) == 0 or len(pos_b) == 0:
        return 0, 0.0

    pa = np.asarray(pos_a, dtype=np.float64)
    pb = np.asarray(pos_b, dtype=np.float64)

    # Filter both vertex sets to their shared AABB expanded by tol_m
    lo = np.maximum(pa.min(axis=0), pb.min(axis=0)) - tol_m
    hi = np.minimum(pa.max(axis=0), pb.max(axis=0)) + tol_m
    if np.any(lo > hi):
        return 0, 0.0

    idx_a = np.flatnonzero(np.all((pa >= lo) & (pa <= hi), axis=1))
    idx_b = np.flatnonzero(np.all((pb >= lo) & (pb <= hi), axis=1))
    if len(idx_a) == 0 or len(idx_b) == 0:
        return 0, 0.0

    pa_sub = pa[idx_a]
    pb_sub = pb[idx_b]
    tol2 = float(tol_m) * float(tol_m)
    matched_a: list[np.ndarray] = []
    matched_b: list[np.ndarray] = []

    chunk = 256
    for start in range(0, len(pa_sub), chunk):
        block = pa_sub[start : start + chunk]
        diffs = block[:, None, :] - pb_sub[None, :, :]
        dist2 = np.einsum("ijk,ijk->ij", diffs, diffs)
        loc_pairs = np.argwhere(dist2 <= tol2)
        if len(loc_pairs):
            matched_a.append(idx_a[start + loc_pairs[:, 0]])
            matched_b.append(idx_b[loc_pairs[:, 1]])

    if not matched_a:
        return 0, 0.0

    ma = np.concatenate(matched_a)
    mb = np.concatenate(matched_b)

    wa = np.zeros((len(ma), len(CONTRACT_BONES)), dtype=np.float64)
    wb = np.zeros((len(mb), len(CONTRACT_BONES)), dtype=np.float64)
    rows = np.arange(len(ma))
    for k in range(4):
        np.add.at(wa, (rows, joints_a[ma, k]), weights_a[ma, k])
        np.add.at(wb, (rows, joints_b[mb, k]), weights_b[mb, k])

    l1 = np.abs(wa - wb).sum(axis=1)
    return int(len(ma)), float(l1.max())


def clean_nondegenerate_triangles(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    return_mask: bool = False,
) -> np.ndarray | tuple[np.ndarray, np.ndarray]:
    """Filter out zero-area collapsed triangles in float32 so GLB exports pass QA geometry gate."""
    pos32 = np.asarray(positions, dtype=np.float32)
    tris = np.asarray(triangles, dtype=np.uint32).reshape(-1, 3)
    if len(tris) == 0:
        empty_mask = np.zeros((0,), dtype=bool)
        return (tris, empty_mask) if return_mask else tris
    a = pos32[tris[:, 0]].astype(np.float64)
    b = pos32[tris[:, 1]].astype(np.float64)
    c = pos32[tris[:, 2]].astype(np.float64)
    cross = np.cross(b - a, c - a)
    area2 = np.einsum("ij,ij->i", cross, cross)
    keep = np.isfinite(area2) & (area2 > 0.0)
    cleaned = np.ascontiguousarray(tris[keep], dtype=np.uint32)
    return (cleaned, keep) if return_mask else cleaned


def weld_primitive_vertices(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    uvs: Optional[np.ndarray] = None,
    normals: Optional[np.ndarray] = None,
    colors: Optional[np.ndarray] = None,
    joints_0: Optional[np.ndarray] = None,
    weights_0: Optional[np.ndarray] = None,
    pos_tol: float = 1e-5,
    uv_tol: float = 1e-5,
    normal_tol: float = 1e-4,
    color_tol: float = 1e-3,
    weight_tol: float = 1e-4,
) -> dict[str, Any]:
    """Weld coincident vertices while preserving UV, normal, color, and skin-weight seams.

    Merges vertices whose quantized positions and present attributes match within
    tight tolerances, remaps triangle indices, drops collapsed/zero-area triangles,
    and compacts any unreferenced vertices.
    """
    pos = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    n = len(pos)
    if n == 0 or len(tris) == 0:
        return {
            "positions": pos.astype(np.float32),
            "triangles": np.zeros((0, 3), dtype=np.uint32),
            "uvs": uvs,
            "normals": normals,
            "colors": colors,
            "joints_0": joints_0,
            "weights_0": weights_0,
        }

    key_cols: list[np.ndarray] = [np.round(pos / pos_tol).astype(np.int64)]
    if uvs is not None:
        key_cols.append(np.round(np.asarray(uvs, dtype=np.float64) / uv_tol).astype(np.int64))
    if normals is not None:
        key_cols.append(np.round(np.asarray(normals, dtype=np.float64) / normal_tol).astype(np.int64))
    if colors is not None:
        key_cols.append(np.round(np.asarray(colors, dtype=np.float64) / color_tol).astype(np.int64))
    if joints_0 is not None and weights_0 is not None:
        j_arr = np.asarray(joints_0, dtype=np.int64)
        w_arr = np.asarray(weights_0, dtype=np.float64)
        w_q = np.round(w_arr / weight_tol).astype(np.int64)
        # Mask joint IDs for zero-weight slots so unused slots do not split identical weights
        j_masked = np.where(w_q > 0, j_arr, 0)
        key_cols.append(j_masked)
        key_cols.append(w_q)

    keys = np.ascontiguousarray(np.hstack(key_cols), dtype=np.int64)
    _, first_idx, inv_raw = np.unique(keys, axis=0, return_index=True, return_inverse=True)

    # Preserve deterministic first-occurrence vertex ordering
    order = np.argsort(first_idx, kind="mergesort")
    rank = np.empty(len(order), dtype=np.int64)
    rank[order] = np.arange(len(order), dtype=np.int64)
    first_ordered = first_idx[order]
    inv = rank[inv_raw]
    n_weld = len(first_ordered)

    # Average coincident positions within tolerance
    counts = np.bincount(inv, minlength=n_weld).astype(np.float64)
    new_pos = np.empty((n_weld, 3), dtype=np.float64)
    for ax in range(3):
        new_pos[:, ax] = np.bincount(inv, weights=pos[:, ax], minlength=n_weld) / counts

    new_uvs = np.ascontiguousarray(np.asarray(uvs)[first_ordered]) if uvs is not None else None
    new_colors = np.ascontiguousarray(np.asarray(colors)[first_ordered]) if colors is not None else None
    new_joints = np.ascontiguousarray(np.asarray(joints_0)[first_ordered]) if joints_0 is not None else None
    new_weights = np.ascontiguousarray(np.asarray(weights_0)[first_ordered]) if weights_0 is not None else None

    new_normals = None
    if normals is not None:
        nrm_in = np.asarray(normals, dtype=np.float64)
        avg_n = np.empty((n_weld, 3), dtype=np.float64)
        for ax in range(3):
            avg_n[:, ax] = np.bincount(inv, weights=nrm_in[:, ax], minlength=n_weld)
        lens = np.linalg.norm(avg_n, axis=1, keepdims=True)
        safe = lens > 1e-12
        avg_n = np.divide(avg_n, lens, out=np.zeros_like(avg_n), where=safe)
        if not np.all(safe):
            avg_n[~safe[:, 0]] = nrm_in[first_ordered[~safe[:, 0]]]
        new_normals = np.ascontiguousarray(avg_n, dtype=np.float32)

    remapped = inv[tris]
    distinct = (remapped[:, 0] != remapped[:, 1]) & (remapped[:, 1] != remapped[:, 2]) & (remapped[:, 2] != remapped[:, 0])
    remapped_tris = clean_nondegenerate_triangles(new_pos, remapped[distinct])
    if len(remapped_tris) == 0:
        return {
            "positions": np.zeros((0, 3), dtype=np.float32),
            "triangles": np.zeros((0, 3), dtype=np.uint32),
            "uvs": new_uvs[:0] if new_uvs is not None else None,
            "normals": new_normals[:0] if new_normals is not None else None,
            "colors": new_colors[:0] if new_colors is not None else None,
            "joints_0": new_joints[:0] if new_joints is not None else None,
            "weights_0": new_weights[:0] if new_weights is not None else None,
        }

    # Compact any vertices orphaned by dropping degenerate triangles
    used = np.unique(remapped_tris)
    if len(used) < n_weld:
        compact_map = np.full(n_weld, -1, dtype=np.int64)
        compact_map[used] = np.arange(len(used), dtype=np.int64)
        remapped_tris = np.ascontiguousarray(compact_map[remapped_tris], dtype=np.uint32)
        new_pos = new_pos[used]
        if new_uvs is not None:
            new_uvs = np.ascontiguousarray(new_uvs[used])
        if new_normals is not None:
            new_normals = np.ascontiguousarray(new_normals[used])
        if new_colors is not None:
            new_colors = np.ascontiguousarray(new_colors[used])
        if new_joints is not None:
            new_joints = np.ascontiguousarray(new_joints[used])
        if new_weights is not None:
            new_weights = np.ascontiguousarray(new_weights[used])

    return {
        "positions": np.ascontiguousarray(new_pos, dtype=np.float32),
        "triangles": remapped_tris,
        "uvs": new_uvs,
        "normals": new_normals,
        "colors": new_colors,
        "joints_0": new_joints,
        "weights_0": new_weights,
    }


def load_glb_primitives(path: str | Path) -> list[dict[str, Any]]:
    """Parse a GLB file and return mesh primitives with node world transforms and skin joint names."""
    gltf, blob = parse_glb(path)
    nodes = gltf.get("nodes", [])
    world = compute_world_matrices(gltf)

    skins = gltf.get("skins", [])
    gltf_materials = gltf.get("materials", [])
    out: list[dict[str, Any]] = []
    for ni, node in enumerate(nodes):
        if "mesh" not in node:
            continue
        mesh = gltf["meshes"][node["mesh"]]
        mat = world[ni]
        skin_joint_names: Optional[list[str]] = None
        if "skin" in node and node["skin"] < len(skins):
            sk = skins[node["skin"]]
            skin_joint_names = [nodes[j].get("name", f"joint_{j}") for j in sk.get("joints", [])]

        for pi, prim in enumerate(mesh.get("primitives", [])):
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                continue
            pos = read_glb_accessor(gltf, blob, attrs["POSITION"]).astype(np.float64)
            wpos = pos @ mat[:3, :3].T + mat[:3, 3]
            det = float(np.linalg.det(mat[:3, :3]))
            if "indices" in prim:
                idx = read_glb_accessor(gltf, blob, prim["indices"]).reshape(-1).astype(np.uint32)
            else:
                idx = np.arange(len(wpos), dtype=np.uint32)
            tris = idx[: (len(idx) // 3) * 3].reshape(-1, 3)
            if det < 0:
                tris = tris[:, [0, 2, 1]]

            uvs = None
            if "TEXCOORD_0" in attrs:
                uv_raw = read_glb_accessor(gltf, blob, attrs["TEXCOORD_0"]).astype(np.float32)
                if uv_raw.ndim == 2 and uv_raw.shape == (len(wpos), 2) and np.isfinite(uv_raw).all():
                    uvs = np.ascontiguousarray(np.clip(uv_raw, 0.0, 1.0), dtype=np.float32)

            colors = None
            if "COLOR_0" in attrs:
                c_raw = read_glb_accessor(gltf, blob, attrs["COLOR_0"]).astype(np.float32)
                if c_raw.max() > 1.5:
                    c_raw = c_raw / 255.0
                if c_raw.shape[1] == 3:
                    c_raw = np.hstack([c_raw, np.ones((len(c_raw), 1), dtype=np.float32)])
                colors = c_raw

            material: Optional[dict[str, Any]] = None
            mat_idx = prim.get("material")
            if isinstance(mat_idx, int) and 0 <= mat_idx < len(gltf_materials):
                raw_mat = gltf_materials[mat_idx]
                pbr_raw = raw_mat.get("pbrMetallicRoughness") or {}
                pbr_out: dict[str, Any] = {}
                if pbr_raw.get("baseColorFactor") is not None:
                    bcf = [float(x) for x in pbr_raw["baseColorFactor"]]
                    if len(bcf) == 3:
                        bcf.append(1.0)
                    pbr_out["baseColorFactor"] = bcf[:4]
                if pbr_raw.get("metallicFactor") is not None:
                    pbr_out["metallicFactor"] = float(pbr_raw["metallicFactor"])
                if pbr_raw.get("roughnessFactor") is not None:
                    pbr_out["roughnessFactor"] = float(pbr_raw["roughnessFactor"])
                material = {
                    "name": str(raw_mat.get("name") or f"part_mat_{mat_idx}"),
                    "pbrMetallicRoughness": pbr_out,
                    "doubleSided": bool(raw_mat.get("doubleSided", False)),
                }

            joints_raw = None
            weights_raw = None
            if "JOINTS_0" in attrs and "WEIGHTS_0" in attrs and skin_joint_names:
                joints_raw = read_glb_accessor(gltf, blob, attrs["JOINTS_0"]).astype(np.int64)
                weights_raw = read_glb_accessor(gltf, blob, attrs["WEIGHTS_0"]).astype(np.float64)
                if weights_raw.max() > 1.5:
                    weights_raw = weights_raw / float(weights_raw.max())

            out.append({
                "node_name": node.get("name") or mesh.get("name") or f"prim_{ni}_{pi}",
                "mesh_name": mesh.get("name") or node.get("name") or f"mesh_{ni}",
                "positions": wpos,
                "triangles": tris,
                "uvs": uvs,
                "colors": colors,
                "material": material,
                "joints_raw": joints_raw,
                "weights_raw": weights_raw,
                "skin_joint_names": skin_joint_names,
            })
    return out


def _rot_y_180(pos: np.ndarray) -> np.ndarray:
    """Proper rotation by 180 deg around +Y: (x, y, z) -> (-x, y, -z), det = +1."""
    return np.stack([-pos[:, 0], pos[:, 1], -pos[:, 2]], axis=1)


def _mirror_x(pos: np.ndarray, tris: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Mirror across X=0 and flip triangle winding so outward normals remain CCW."""
    mpos = np.stack([-pos[:, 0], pos[:, 1], pos[:, 2]], axis=1)
    mtris = tris[:, [0, 2, 1]].copy()
    return mpos, mtris


def _remap_authored_weights(
    joints_raw: np.ndarray,
    weights_raw: np.ndarray,
    joint_names: list[str],
    *,
    swap_lr: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """Remap part-local joint weights onto the 36 CONTRACT_BONES (collapsing duplicates)."""
    n = len(joints_raw)
    dense = np.zeros((n, len(CONTRACT_BONES)), dtype=np.float64)
    mapped_indices: list[int] = []
    for jname in joint_names:
        target = MODULE_BONE_REMAP.get(jname, jname)
        if swap_lr:
            if target.endswith("_L"):
                target = target[:-2] + "_R"
            elif target.endswith("_R"):
                target = target[:-2] + "_L"
        mapped_indices.append(BONE_INDEX.get(target, BONE_INDEX["Pelvis"]))
    map_arr = np.array(mapped_indices, dtype=np.int64)
    for k in range(joints_raw.shape[1]):
        ji = np.clip(joints_raw[:, k], 0, len(map_arr) - 1)
        ci = map_arr[ji]
        np.add.at(dense, (np.arange(n), ci), weights_raw[:, k])

    order = np.argsort(-dense, axis=1, kind="mergesort")[:, :4]
    top_w = np.take_along_axis(dense, order, axis=1)
    top_w[top_w < 1e-5] = 0.0
    sums = top_w.sum(axis=1, keepdims=True)
    zero = sums[:, 0] <= 1e-8
    sums[zero] = 1.0
    norm_w = (top_w / sums).astype(np.float32)
    if np.any(zero):
        order[zero, 0] = map_arr[0]
        norm_w[zero] = 0.0
        norm_w[zero, 0] = 1.0
    fsum = norm_w.sum(axis=1, keepdims=True)
    fsum[fsum == 0] = 1.0
    return order.astype(np.uint16), (norm_w / fsum).astype(np.float32)


def head_origin_yup(rig: Optional[RigSpec] = None) -> np.ndarray:
    """World Y-up position of neutral_base_head_v5's local origin when seated on the neck."""
    rig = rig or RigSpec.canonical()
    # Places TissueHead (local bottom -0.075 m) at Y ~ 1.425 m and Z ~ -0.03..+0.15 m,
    # seating flush onto the hm08 cylindrical neck cut at Y = 1.435 m with zero gap.
    return rig.world_pos["Head"] + np.array([0.0, 0.015, 0.035], dtype=np.float64)


def _synthesize_cylindrical_uvs(positions: np.ndarray) -> np.ndarray:
    """Generate deterministic single-tile [0, 1] cylindrical UVs along a mesh's longest axis."""
    pos = np.asarray(positions, dtype=np.float64)
    if len(pos) == 0:
        return np.zeros((0, 2), dtype=np.float32)
    mins = pos.min(axis=0)
    maxs = pos.max(axis=0)
    center = 0.5 * (mins + maxs)
    rel = pos - center
    spans = maxs - mins
    axis = int(np.argmax(spans))
    if axis == 0:
        ax_a, ax_b, ax_h = 1, 2, 0
    elif axis == 1:
        ax_a, ax_b, ax_h = 0, 2, 1
    else:
        ax_a, ax_b, ax_h = 0, 1, 2
    theta = (np.arctan2(rel[:, ax_a], rel[:, ax_b]) + np.pi) / (2.0 * np.pi)
    h_span = max(float(spans[ax_h]), 1e-8)
    v = (pos[:, ax_h] - float(mins[ax_h])) / h_span
    uv = np.stack([0.02 + 0.96 * theta, 0.02 + 0.96 * v], axis=1)
    uv = np.where(np.isfinite(uv), uv, 0.5)
    return np.ascontiguousarray(np.clip(uv, 0.0, 1.0), dtype=np.float32)


def assemble_part_primitives(
    part_id: str,
    slot: str,
    manifest: dict[str, Any],
    mesh_paths: list[Path],
    rig: Optional[RigSpec] = None,
) -> list[dict[str, Any]]:
    """Load, orient, place, clean, and skin a validated part's primitives onto the 36-bone rig."""
    rig = rig or RigSpec.canonical()
    horigin = head_origin_yup(rig)
    skin_cfg = manifest.get("skin") or {}
    skin_mode = skin_cfg.get("mode", "inherit")
    skin_bones = [MODULE_BONE_REMAP.get(b, b) for b in (skin_cfg.get("bones") or [])]
    skin_bones = [b for b in skin_bones if b in BONE_INDEX]

    assembled: list[dict[str, Any]] = []
    for mpath in mesh_paths:
        prims = load_glb_primitives(mpath)
        for p in prims:
            pos = p["positions"].copy()
            tris = p["triangles"].copy()
            swap_lr = False

            # Place part into character Y-up (+X char-left, +Y up, +Z forward) socket frame
            if part_id in ("fur_cheek_tufts", "fur_chest_ruff", "fur_ear_tufts"):
                # Authored in neutral_base_head_v3 local head units facing -Z
                pos = _rot_y_180(pos * HEAD_V5_SCALE) + horigin
            elif part_id == "ear_canine_upright":
                is_left = slot.endswith(".L") or mpath.stem.endswith("_L")
                anchor = rig.world_pos["Ear_L" if is_left else "Ear_R"]
                pos = _rot_y_180(pos) + anchor
            elif part_id == "horns_curved_pair":
                pos = _rot_y_180(pos) + (horigin + np.array([0.0, 0.065, -0.035]))
            elif part_id in ("tail_canine_bushy", "fur_tail_clumps"):
                pos = _rot_y_180(pos) + rig.world_pos["Tail_1"]
            elif part_id in ("legs_digitigrade_l", "legs_digitigrade_r"):
                # Authored floor-to-hip in metres with toes +Z, but L at -X and R at +X:
                # mirror X so L sits on +X (Hip_L) and R sits on -X (Hip_R).
                pos, tris = _mirror_x(pos, tris)
                target_side_L = (part_id == "legs_digitigrade_l") or slot.endswith(".L")
                cur_mean_x = float(pos[:, 0].mean())
                if (target_side_L and cur_mean_x < 0) or ((not target_side_L) and cur_mean_x > 0):
                    pos, tris = _mirror_x(pos, tris)
                    swap_lr = True
            elif part_id == "paw_foot_digi_r":
                # Origin at ground under hock, claws facing -Z -> rotate 180 around Y -> claws +Z
                pos = _rot_y_180(pos)
                if slot.endswith(".L"):
                    pos, tris = _mirror_x(pos, tris)
                    swap_lr = True
                    pos[:, 0] += float(rig.world_pos["Ankle_L"][0])
                    pos[:, 2] += float(rig.world_pos["Ankle_L"][2])
                else:
                    pos[:, 0] += float(rig.world_pos["Ankle_R"][0])
                    pos[:, 2] += float(rig.world_pos["Ankle_R"][2])
            elif part_id == "paw_hand_r":
                # Raw paw_hand_r has wrist cuff at (0,0,0), fingers along -Z, palm along -Y.
                # Align -Z with the right forearm vector (Wrist_R - Elbow_R) so fingers extend
                # naturally out from the forearm cuff in A-pose.
                forearm_dir = rig.world_pos["Wrist_R"] - rig.world_pos["Elbow_R"]
                f_axis = forearm_dir / np.linalg.norm(forearm_dir)  # target for local -Z
                z_new = -f_axis
                # Keep palm (-Y) facing slightly inward/downward
                up_ref = np.array([-0.35, 0.85, 0.38], dtype=np.float64)
                x_new = np.cross(up_ref, z_new)
                x_new = x_new / np.linalg.norm(x_new)
                y_new = np.cross(z_new, x_new)
                rot_r = np.column_stack([x_new, y_new, z_new])  # det == +1 proper rotation
                cuff_seat_r = rig.world_pos["Elbow_R"] + 0.76 * forearm_dir
                pos = (pos @ rot_r.T) + cuff_seat_r
                if slot.endswith(".L"):
                    pos, tris = _mirror_x(pos, tris)
                    swap_lr = True
            elif slot == "pelvis.genital":
                # If part isn't already near GenBase height, seat at GenBase
                if abs(float(pos[:, 1].mean()) - float(rig.world_pos["GenBase"][1])) > 0.35:
                    pos = pos + rig.world_pos["GenBase"]

            tris = clean_nondegenerate_triangles(pos, tris)
            if len(tris) == 0:
                continue

            if skin_mode == "rigid" and skin_bones:
                j0, w0 = compute_seam_unified_weights(pos, rig, rigid_bone=skin_bones[0])
            elif (
                skin_mode == "own-weights"
                and p["joints_raw"] is not None
                and p["weights_raw"] is not None
                and p["skin_joint_names"]
            ):
                j0, w0 = _remap_authored_weights(
                    p["joints_raw"], p["weights_raw"], p["skin_joint_names"], swap_lr=swap_lr
                )
            else:
                j0, w0 = compute_seam_unified_weights(
                    pos, rig, allowed_bones=skin_bones or BODY_SOMATIC_BONES
                )

            p_mat = p.get("material")
            mat_copy: Optional[dict[str, Any]] = None
            if isinstance(p_mat, dict):
                mat_copy = {
                    "name": p_mat.get("name"),
                    "pbrMetallicRoughness": dict(p_mat.get("pbrMetallicRoughness") or {}),
                    "doubleSided": bool(p_mat.get("doubleSided", False)),
                }

            uvs = p.get("uvs")
            if uvs is None or uvs.shape != (len(pos), 2) or not np.isfinite(uvs).all():
                uvs = _synthesize_cylindrical_uvs(pos)
            else:
                uvs = np.ascontiguousarray(np.clip(uvs, 0.0, 1.0), dtype=np.float32)

            welded = weld_primitive_vertices(
                pos,
                tris,
                uvs=uvs,
                colors=p["colors"],
                joints_0=j0,
                weights_0=w0,
            )
            if len(welded["triangles"]) == 0:
                continue

            assembled.append({
                "name": f"{part_id}__{p['node_name']}",
                "part_id": part_id,
                "slot": slot,
                "positions": welded["positions"],
                "triangles": welded["triangles"],
                "uvs": welded["uvs"],
                "colors": welded["colors"],
                "material": mat_copy,
                "joints_0": welded["joints_0"],
                "weights_0": welded["weights_0"],
            })
    return assembled


def trimmed_bones_for_parts(
    assembled_parts: Sequence[dict[str, Any]],
) -> set[str]:
    """Return the set of canonical 36-bone names whose host body triangles should be trimmed."""
    trim_bones: set[str] = set()
    for entry in assembled_parts or ():
        pid = str(entry.get("part") or entry.get("part_id") or "")
        slot = str(entry.get("slot") or "")
        if pid in ("legs_digitigrade_l", "legs_digitigrade_r"):
            is_left = slot.endswith(".L") or (not slot.endswith(".R") and pid == "legs_digitigrade_l")
            if is_left:
                trim_bones.update(("Hip_L", "Knee_L", "Ankle_L", "Foot_L"))
            else:
                trim_bones.update(("Hip_R", "Knee_R", "Ankle_R", "Foot_R"))
        elif pid in ("paw_foot_digi_r", "paw_foot_digi_l"):
            is_left = slot.endswith(".L") or (not slot.endswith(".R") and pid == "paw_foot_digi_l")
            if is_left:
                trim_bones.update(("Ankle_L", "Foot_L"))
            else:
                trim_bones.update(("Ankle_R", "Foot_R"))
        elif pid in ("paw_hand_r", "paw_hand_l"):
            is_left = slot.endswith(".L") or (not slot.endswith(".R") and pid == "paw_hand_l")
            trim_bones.add("Wrist_L" if is_left else "Wrist_R")
    return trim_bones


def compute_host_limb_trim_mask(
    triangles: np.ndarray,
    joints_0: np.ndarray,
    weights_0: np.ndarray,
    assembled_parts: Sequence[dict[str, Any]],
    *,
    weight_threshold: float = 0.5,
) -> Optional[np.ndarray]:
    """Compute a boolean keep mask over host triangles by skin-weight ownership of replaced limb bones.

    Returns ``None`` when no limb-replacing parts are equipped or no triangles are trimmed.
    """
    trim_bones = trimmed_bones_for_parts(assembled_parts)
    if not trim_bones or len(triangles) == 0:
        return None
    bidx = np.array([BONE_INDEX[b] for b in trim_bones if b in BONE_INDEX], dtype=np.int64)
    if len(bidx) == 0:
        return None
    j_arr = np.asarray(joints_0, dtype=np.int64)
    w_arr = np.asarray(weights_0, dtype=np.float64)
    trim_weight = np.where(np.isin(j_arr, bidx), w_arr, 0.0).sum(axis=1)
    keep_vert = trim_weight < float(weight_threshold)
    tris = np.asarray(triangles, dtype=np.int64)
    face_keep = keep_vert[tris[:, 0]] & keep_vert[tris[:, 1]] & keep_vert[tris[:, 2]]
    if bool(face_keep.all()):
        return None
    return face_keep


def trim_body_for_anthro_head(
    positions_yup: np.ndarray,
    triangles: np.ndarray,
    body_end: int,
    *,
    neck_cut_y: float = 1.435,
    uv_triangles: np.ndarray | None = None,
) -> tuple[np.ndarray, ...]:
    """Extract body-only vertices below the neck graft cut for Studio web packs.

    Returns ``(kept_vertex_indices, sub_positions, remapped_triangles)`` when
    ``uv_triangles`` is omitted, or ``(kept_vertex_indices, sub_positions,
    remapped_triangles, kept_uv_triangles)`` when ``uv_triangles`` is provided.
    """
    n_total = len(positions_yup)
    is_body = np.arange(n_total) < int(body_end)
    below_cut = is_body & ~(
        (positions_yup[:, 1] > neck_cut_y) & (np.abs(positions_yup[:, 0]) < 0.13)
    )
    face_keep = below_cut[triangles[:, 0]] & below_cut[triangles[:, 1]] & below_cut[triangles[:, 2]]
    kept_tris_orig = triangles[face_keep]
    used_verts = np.unique(kept_tris_orig)
    remap = np.full(n_total, -1, dtype=np.int64)
    remap[used_verts] = np.arange(len(used_verts), dtype=np.int64)
    sub_pos = positions_yup[used_verts]
    sub_tris, keep_mask = clean_nondegenerate_triangles(
        sub_pos, remap[kept_tris_orig], return_mask=True
    )
    if uv_triangles is not None:
        uv_tris_arr = np.asarray(uv_triangles, dtype=np.uint32).reshape(-1, 3)
        sub_uv_tris = np.ascontiguousarray(uv_tris_arr[face_keep][keep_mask], dtype=np.uint32)
        return used_verts, sub_pos, sub_tris, sub_uv_tris
    return used_verts, sub_pos, sub_tris


def load_head_v5_skinned(
    head_glb_path: str | Path,
    rig: Optional[RigSpec] = None,
    *,
    include_ears: bool = True,
) -> list[dict[str, Any]]:
    """Load neutral_base_head_v5.glb into glTF Y-up metres on the canonical 36-bone rig.

    Uses the exact same compute_seam_unified_weights field on TissueHead/NeckSocket
    so any vertex shared with or touching the body neck seam has 0.0 L1 divergence.
    """
    from .geometry import compute_tangents, compute_vertex_normals

    rig = rig or RigSpec.canonical()
    horigin = head_origin_yup(rig)
    prims = load_glb_primitives(head_glb_path)

    rigid_head_nodes = {
        "Eyeball_L", "Eyeball_R", "Eyelid_L", "Eyelid_R",
        "Iris_L", "Iris_R", "Pupil_L", "Pupil_R",
        "LidMargin_L", "LidMargin_R", "NoseLeather", "TeethUpper",
        "Skull", "Muscles",
    }
    rigid_jaw_nodes = {"TeethLower", "SkullMandible"}

    out: list[dict[str, Any]] = []
    for p in prims:
        nname = p["node_name"]
        if nname == "NeckSocketDisc":
            # Internal construction cap disc; omit from exterior display/rigged shell
            continue
        if not include_ears and nname in ("Ear_L", "Ear_R"):
            continue

        # Flip Z -> -Z (and triangle winding) rather than (-X, Y, -Z) so Ear_L (+X) stays on +X!
        pos = p["positions"].copy() * HEAD_V5_SCALE
        pos[:, 2] = -pos[:, 2]
        pos = pos + horigin
        tris = clean_nondegenerate_triangles(pos, p["triangles"][:, [0, 2, 1]])
        if len(tris) == 0:
            continue

        uvs = p.get("uvs")
        if uvs is None or uvs.shape != (len(pos), 2) or not np.isfinite(uvs).all():
            uvs = _synthesize_cylindrical_uvs(pos)
        else:
            uvs = np.ascontiguousarray(np.clip(uvs, 0.0, 1.0), dtype=np.float32)

        if nname in rigid_head_nodes:
            j0, w0 = compute_seam_unified_weights(pos, rig, rigid_bone="Head")
        elif nname in rigid_jaw_nodes:
            j0, w0 = compute_seam_unified_weights(pos, rig, rigid_bone="Jaw")
        elif nname == "Ear_L":
            j0, w0 = compute_seam_unified_weights(pos, rig, allowed_bones=("Ear_L", "Head"))
        elif nname == "Ear_R":
            j0, w0 = compute_seam_unified_weights(pos, rig, allowed_bones=("Ear_R", "Head"))
        elif nname in ("Jaw", "Tongue", "SkullMandible"):
            j0, w0 = compute_seam_unified_weights(pos, rig, allowed_bones=("Jaw", "Head"))
        else:
            # TissueHead, NeckSocket, Throat use torso-head chain only (zero Jaw/Ear bleed,
            # identical to BODY_SOMATIC_BONES at neck cut -> 0.0 seam divergence!)
            j0, w0 = compute_seam_unified_weights(pos, rig, allowed_bones=TORSO_HEAD_BONES)

        welded = weld_primitive_vertices(
            pos,
            tris,
            uvs=uvs,
            colors=p["colors"],
            joints_0=j0,
            weights_0=w0,
        )
        if len(welded["triangles"]) == 0:
            continue

        pos_f32 = welded["positions"]
        nrm_f32 = compute_vertex_normals(pos_f32, welded["triangles"])
        tan_f32 = compute_tangents(pos_f32, nrm_f32, welded["uvs"], welded["triangles"])

        out.append({
            "name": f"head_v5__{nname}",
            "node_name": nname,
            "positions": pos_f32,
            "triangles": welded["triangles"],
            "uvs": welded["uvs"],
            "tangents": tan_f32,
            "colors": welded["colors"],
            "joints_0": welded["joints_0"],
            "weights_0": welded["weights_0"],
        })
    return out


# ===========================================================================
# Prebaked hm08 base-package rig, UV, joint re-seating, and bind-pose utilities
# ===========================================================================

# Midline joints whose X coordinate is always snapped to 0.0 for symmetry.
_MIDLINE_JOINTS = frozenset({
    "Root", "Pelvis", "Spine1", "Chest", "Neck", "Head", "Jaw",
    "Tail_1", "Tail_2", "Tail_3",
    "GenBase", "GenScrot", "Gen01", "Gen02", "Gen03", "Gen04",
})


def _lap_smooth_weights(
    weights: np.ndarray,
    edges: np.ndarray,
    iters: int = 3,
    *,
    active_mask: Optional[np.ndarray] = None,
) -> np.ndarray:
    """Vectorised graph Laplacian smoothing over mesh edges.

    When ``active_mask`` (boolean array of length N) is provided, only vertices
    marked True are updated; locked zones remain untouched at their exact weights.
    """
    out = np.asarray(weights, dtype=np.float64).copy()
    if len(edges) == 0 or iters <= 0:
        return out
    n = len(out)
    mask = None if active_mask is None else np.asarray(active_mask, dtype=bool)
    if mask is not None and not np.any(mask):
        return out
    e0 = edges[:, 0]
    e1 = edges[:, 1]
    cnt = (1.0 + np.bincount(e0, minlength=n) + np.bincount(e1, minlength=n)).astype(np.float64)
    inv_cnt = (1.0 / cnt)[:, None]
    cols = out.shape[1]
    for _ in range(iters):
        acc = out.copy()
        for c in range(cols):
            oc = out[:, c]
            acc[:, c] += (
                np.bincount(e0, weights=oc[e1], minlength=n)
                + np.bincount(e1, weights=oc[e0], minlength=n)
            )
        smoothed = acc * inv_cnt
        if mask is None:
            out = smoothed
        else:
            out[mask] = smoothed[mask]
    return out


def _point_to_segment_dist(points: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Euclidean distance from each point (N, 3) to line segment [a, b]."""
    ab = b - a
    ab2 = float(np.dot(ab, ab))
    if ab2 < 1e-12:
        return np.linalg.norm(points - a[None, :], axis=1)
    t = np.clip(((points - a[None, :]) @ ab) / ab2, 0.0, 1.0)
    proj = a[None, :] + t[:, None] * ab[None, :]
    return np.linalg.norm(points - proj, axis=1)


def compute_hm08_uvs(
    positions: np.ndarray,
    torso_h: np.ndarray,
    torso_theta: np.ndarray,
    torso_mask: np.ndarray,
) -> np.ndarray:
    """Compute deterministic, finite ``(N, 2)`` float32 UVs in ``[0, 1]^2``
    for an hm08 body base in Frame-1 coordinates ``[x, depth(+Y), height(+Z)]``.

    Uses a clean cylindrical projection around the body centreline mapped into
    ``[0.02, 0.98]^2`` so every vertex has valid, symmetric, non-NaN UVs.
    """
    pos = np.asarray(positions, dtype=np.float64)
    z = pos[:, 2]
    z_min = float(z.min())
    z_max = float(z.max())
    z_span = max(z_max - z_min, 1e-6)

    # Smooth cylindrical angle around body midline (x, y_depth - y_mid)
    y_mid = float(np.median(pos[:, 1]))
    angle = np.arctan2(pos[:, 0], pos[:, 1] - y_mid)  # [-pi, pi]
    u = 0.5 + angle / (2.0 * np.pi)
    v = (z - z_min) / z_span

    # Slight blend toward torso cylindrical coordinates on torso vertices for smooth seams
    if torso_theta is not None and torso_mask is not None and len(torso_theta) == len(pos):
        u_torso = 0.5 + np.asarray(torso_theta, dtype=np.float64) / (2.0 * np.pi)
        u = np.where(torso_mask, u_torso, u)

    u = np.clip(u, 0.0, 1.0)
    v = np.clip(v, 0.0, 1.0)
    return np.column_stack([u, v]).astype(np.float32)


def compute_hm08_rig_and_weights(
    positions: np.ndarray,
    body_edges: np.ndarray,
    crotch: float,
    neck: float,
    *,
    region_weights: np.ndarray | None = None,
    region_names: Sequence[str] | None = None,
    landmark_k: int = 8,
) -> dict[str, np.ndarray]:
    """Compute canonical 36-bone rest positions, landmark re-seating indices/offsets,
    and anatomically partitioned top-4 skin weights on an hm08 body base.

    All positions are in Frame-1 ``[x, depth(+Y), height(+Z)]`` metres.
    """
    pos = np.asarray(positions, dtype=np.float64)
    n_verts = len(pos)
    z = pos[:, 2]
    z_min = float(z.min())
    z_max = float(z.max())
    body_h = z_max - z_min

    # Helper to find the median (y_depth) of midline vertices near height z0
    def midline_y(z0: float, band: float = 0.03) -> float:
        m = (np.abs(z - z0) <= band) & (np.abs(pos[:, 0]) <= 0.14)
        if m.sum() >= 4:
            return float(0.5 * (pos[m, 1].min() + pos[m, 1].max()))
        return float(np.median(pos[:, 1]))

    # Torso centerline heights in Frame-1
    z_pelvis = crotch + 0.14 * (neck - crotch)
    z_spine1 = crotch + 0.44 * (neck - crotch)
    z_chest = crotch + 0.76 * (neck - crotch)
    z_neck = neck
    z_head = neck + 0.45 * (z_max - neck)

    y_pelvis = midline_y(z_pelvis)
    y_spine1 = midline_y(z_spine1)
    y_chest = midline_y(z_chest)
    y_neck = midline_y(z_neck)
    y_head = midline_y(z_head)

    # Identify arm and leg vertex masks (preferring region_weights when available)
    arm_mask = np.zeros(n_verts, dtype=bool)
    leg_mask = np.zeros(n_verts, dtype=bool)
    if region_weights is not None and region_names is not None:
        ridx = {name: i for i, name in enumerate(region_names)}
        arm_w = (
            region_weights[:, ridx["upper_arm"]]
            + region_weights[:, ridx["forearm"]]
            + region_weights[:, ridx["hand"]]
        )
        leg_w = (
            region_weights[:, ridx["thigh"]]
            + region_weights[:, ridx["calf"]]
            + region_weights[:, ridx["foot"]]
        )
        arm_mask = arm_w > 0.35
        leg_mask = (leg_w > 0.35) & ~arm_mask
    else:
        arm_mask = (np.abs(pos[:, 0]) > 0.20) & (z > crotch) & (z < neck + 0.05)
        leg_mask = (z < crotch - 0.008) & ~arm_mask

    # Compute symmetric Left (+X) and Right (-X) limb joints from mesh geometry
    def _arm_joints(sgn: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        am = arm_mask & (pos[:, 0] * sgn > 0.05)
        if am.sum() < 20:
            return (
                np.array([sgn * 0.17, y_chest, neck - 0.06]),
                np.array([sgn * 0.34, y_chest - 0.02, z_spine1 + 0.06]),
                np.array([sgn * 0.50, y_chest + 0.02, z_pelvis + 0.05]),
            )
        p = pos[am]
        # Sort along distance from shoulder root (|x| increasing)
        x_abs = np.abs(p[:, 0])
        x_lo = float(np.percentile(x_abs, 5))
        x_hi = float(np.percentile(x_abs, 92))
        sh_m = x_abs <= x_lo + 0.10 * (x_hi - x_lo)
        el_m = np.abs(x_abs - (x_lo + 0.45 * (x_hi - x_lo))) <= 0.06 * (x_hi - x_lo)
        wr_m = np.abs(x_abs - (x_lo + 0.80 * (x_hi - x_lo))) <= 0.06 * (x_hi - x_lo)
        shoulder = p[sh_m].mean(axis=0) if sh_m.any() else p[np.argmin(x_abs)]
        elbow = p[el_m].mean(axis=0) if el_m.any() else 0.5 * (shoulder + p[np.argmax(x_abs)])
        wrist = p[wr_m].mean(axis=0) if wr_m.any() else p[np.argmax(x_abs)]
        return shoulder, elbow, wrist

    def _leg_joints(sgn: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        lg = leg_mask & (pos[:, 0] * sgn > 0.01)
        if lg.sum() < 20:
            return (
                np.array([sgn * 0.10, y_pelvis, crotch - 0.02]),
                np.array([sgn * 0.10, y_pelvis + 0.01, z_min + 0.28 * body_h]),
                np.array([sgn * 0.10, y_pelvis - 0.02, z_min + 0.05 * body_h]),
                np.array([sgn * 0.10, y_pelvis + 0.10, z_min + 0.015 * body_h]),
            )
        p = pos[lg]
        pz = p[:, 2]
        z_top = float(np.percentile(pz, 95))
        z_bot = float(pz.min())
        z_knee = z_bot + 0.50 * (z_top - z_bot)
        z_ankle = z_bot + 0.09 * (z_top - z_bot)
        band = 0.04 * (z_top - z_bot)

        hip_m = pz >= z_top - band
        knee_m = np.abs(pz - z_knee) <= band
        ankle_m = np.abs(pz - z_ankle) <= band
        foot_m = pz <= z_bot + 0.04 * (z_top - z_bot)

        hip = p[hip_m].mean(axis=0) if hip_m.any() else np.array([sgn * 0.10, y_pelvis, crotch])
        knee = p[knee_m].mean(axis=0) if knee_m.any() else np.array([sgn * 0.10, y_pelvis, z_knee])
        ankle = p[ankle_m].mean(axis=0) if ankle_m.any() else np.array([sgn * 0.10, y_pelvis, z_ankle])
        if foot_m.any():
            fp = p[foot_m]
            foot = np.array([
                float(fp[:, 0].mean()),
                float(np.percentile(fp[:, 1], 75)),
                float(z_bot + 0.015),
            ])
        else:
            foot = ankle + np.array([0.0, 0.10, -0.05])
        return hip, knee, ankle, foot

    sh_l, el_l, wr_l = _arm_joints(+1.0)
    sh_r, el_r, wr_r = _arm_joints(-1.0)
    # Enforce exact left/right X symmetry at rest
    for l_pt, r_pt in ((sh_l, sh_r), (el_l, el_r), (wr_l, wr_r)):
        xm = 0.5 * (abs(l_pt[0]) + abs(r_pt[0]))
        ym = 0.5 * (l_pt[1] + r_pt[1])
        zm = 0.5 * (l_pt[2] + r_pt[2])
        l_pt[:] = [xm, ym, zm]
        r_pt[:] = [-xm, ym, zm]

    hip_l, knee_l, ank_l, foot_l = _leg_joints(+1.0)
    hip_r, knee_r, ank_r, foot_r = _leg_joints(-1.0)
    for l_pt, r_pt in ((hip_l, hip_r), (knee_l, knee_r), (ank_l, ank_r), (foot_l, foot_r)):
        xm = 0.5 * (abs(l_pt[0]) + abs(r_pt[0]))
        ym = 0.5 * (l_pt[1] + r_pt[1])
        zm = 0.5 * (l_pt[2] + r_pt[2])
        l_pt[:] = [xm, ym, zm]
        r_pt[:] = [-xm, ym, zm]

    # Assemble all 36 rest joint positions in Frame-1 [x, depth(+Y), height(+Z)]
    # Every bone has a non-zero offset from its parent (> 2 cm) so Blender/Unity never collapse bones.
    joints = np.zeros((36, 3), dtype=np.float64)
    joints[BONE_INDEX["Root"]] = [0.0, 0.0, z_min]
    joints[BONE_INDEX["Pelvis"]] = [0.0, y_pelvis, z_pelvis]
    joints[BONE_INDEX["Spine1"]] = [0.0, y_spine1, z_spine1]
    joints[BONE_INDEX["Chest"]] = [0.0, y_chest, z_chest]
    joints[BONE_INDEX["Neck"]] = [0.0, y_neck, z_neck]
    joints[BONE_INDEX["Head"]] = [0.0, y_head, z_head]
    joints[BONE_INDEX["Jaw"]] = [0.0, y_head + 0.08, z_head - 0.03]
    joints[BONE_INDEX["Ear_L"]] = [0.09, y_head - 0.02, z_head + 0.10]
    joints[BONE_INDEX["Ear_R"]] = [-0.09, y_head - 0.02, z_head + 0.10]

    joints[BONE_INDEX["Shoulder_L"]] = sh_l
    joints[BONE_INDEX["Elbow_L"]] = el_l
    joints[BONE_INDEX["Wrist_L"]] = wr_l
    joints[BONE_INDEX["Shoulder_R"]] = sh_r
    joints[BONE_INDEX["Elbow_R"]] = el_r
    joints[BONE_INDEX["Wrist_R"]] = wr_r

    joints[BONE_INDEX["Hip_L"]] = hip_l
    joints[BONE_INDEX["Knee_L"]] = knee_l
    joints[BONE_INDEX["Ankle_L"]] = ank_l
    joints[BONE_INDEX["Foot_L"]] = foot_l
    joints[BONE_INDEX["Hip_R"]] = hip_r
    joints[BONE_INDEX["Knee_R"]] = knee_r
    joints[BONE_INDEX["Ankle_R"]] = ank_r
    joints[BONE_INDEX["Foot_R"]] = foot_r

    # Dorsal wing chains (relative to Chest)
    chest_p = joints[BONE_INDEX["Chest"]]
    joints[BONE_INDEX["Wing_L1"]] = chest_p + np.array([0.10, -0.12, 0.10])
    joints[BONE_INDEX["Wing_L2"]] = joints[BONE_INDEX["Wing_L1"]] + np.array([0.28, -0.06, 0.12])
    joints[BONE_INDEX["Wing_R1"]] = chest_p + np.array([-0.10, -0.12, 0.10])
    joints[BONE_INDEX["Wing_R2"]] = joints[BONE_INDEX["Wing_R1"]] + np.array([-0.28, -0.06, 0.12])

    # Tail chain (relative to Pelvis)
    pelv_p = joints[BONE_INDEX["Pelvis"]]
    joints[BONE_INDEX["Tail_1"]] = pelv_p + np.array([0.0, -0.12, -0.02])
    joints[BONE_INDEX["Tail_2"]] = joints[BONE_INDEX["Tail_1"]] + np.array([0.0, -0.22, -0.04])
    joints[BONE_INDEX["Tail_3"]] = joints[BONE_INDEX["Tail_2"]] + np.array([0.0, -0.24, 0.02])

    # Pelvic / Genital chain (relative to Pelvis)
    joints[BONE_INDEX["GenBase"]] = pelv_p + np.array([0.0, 0.10, -0.07])
    joints[BONE_INDEX["GenScrot"]] = joints[BONE_INDEX["GenBase"]] + np.array([0.0, 0.01, -0.04])
    joints[BONE_INDEX["Gen01"]] = joints[BONE_INDEX["GenBase"]] + np.array([0.0, 0.03, 0.01])
    joints[BONE_INDEX["Gen02"]] = joints[BONE_INDEX["Gen01"]] + np.array([0.0, 0.05, -0.01])
    joints[BONE_INDEX["Gen03"]] = joints[BONE_INDEX["Gen02"]] + np.array([0.0, 0.05, 0.00])
    joints[BONE_INDEX["Gen04"]] = joints[BONE_INDEX["Gen03"]] + np.array([0.0, 0.04, 0.01])

    # Compute landmark vertex indices (36, K) and rest offsets (36, 3) for joint re-seating
    k = min(int(landmark_k), n_verts)
    landmark_indices = np.zeros((36, k), dtype=np.int32)
    landmark_offsets = np.zeros((36, 3), dtype=np.float64)
    for j in range(36):
        d2 = np.sum((pos - joints[j][None, :]) ** 2, axis=1)
        nearest = np.argpartition(d2, k)[:k]
        nearest = nearest[np.argsort(d2[nearest])]
        landmark_indices[j] = nearest.astype(np.int32)
        landmark_offsets[j] = joints[j] - pos[nearest].mean(axis=0)

    # Compute anatomically partitioned joint-plane skin weights across the 19 body-deforming
    # bones (Torso/Head: Pelvis, Spine1, Chest, Neck, Head; Arms: Shoulder/Elbow/Wrist L/R;
    # Legs: Hip/Knee/Ankle/Foot L/R). Guided by region_weights with narrow (2-4 cm) joint
    # transition bands and explicit locks on cranial, distal hand, and distal foot zones.
    arm_l_m = arm_mask & (pos[:, 0] >= 0.0)
    arm_r_m = arm_mask & (pos[:, 0] < 0.0)
    leg_l_m = leg_mask & (pos[:, 0] >= 0.0)
    leg_r_m = leg_mask & (pos[:, 0] < 0.0)
    torso_m = ~arm_mask & ~leg_mask

    hand_w = np.zeros(n_verts, dtype=np.float64)
    foot_w = np.zeros(n_verts, dtype=np.float64)
    if region_weights is not None and region_names is not None:
        ridx = {name: i for i, name in enumerate(region_names)}
        if "hand" in ridx:
            hand_w = np.asarray(region_weights[:, ridx["hand"]], dtype=np.float64)
        if "foot" in ridx:
            foot_w = np.asarray(region_weights[:, ridx["foot"]], dtype=np.float64)

    dense_w = np.zeros((n_verts, 36), dtype=np.float64)
    locked_mask = np.zeros(n_verts, dtype=bool)

    # 1. Torso & Head chain (Pelvis -> Spine1 -> Chest -> Neck -> Head)
    if np.any(torso_m):
        tp = pos[torso_m]
        torso_bones = ("Pelvis", "Spine1", "Chest", "Neck", "Head")
        torso_planes: list[tuple[np.ndarray, np.ndarray, float]] = []
        for p_b, c_b in zip(torso_bones[:-1], torso_bones[1:]):
            pa = joints[BONE_INDEX[p_b]]
            pb = joints[BONE_INDEX[c_b]]
            u = _unit_vec(pb - pa, (0.0, 0.0, 1.0))
            seg_len = float(np.linalg.norm(pb - pa))
            if p_b == "Neck" and c_b == "Head":
                center = pa + 0.50 * (pb - pa)
                hw = min(0.015, max(0.010, 0.20 * seg_len))
            else:
                center = pb
                hw = min(0.018, max(0.010, 0.12 * seg_len))
            torso_planes.append((center, u, hw))
        tw = _chain_joint_plane_weights(tp, torso_planes)
        for idx, b in enumerate(torso_bones):
            dense_w[torso_m, BONE_INDEX[b]] = tw[:, idx]
        # Lock cranial vertices above the Neck -> Head transition band to Head = 1.0
        cranial_local = tw[:, -1] >= 1.0 - 1e-6
        torso_indices = np.flatnonzero(torso_m)
        locked_mask[torso_indices[cranial_local]] = True

    # 2. Left and Right Arm chains (Shoulder -> Elbow -> Wrist)
    for amask, sh_p, el_p, wr_p, bones in (
        (arm_l_m, sh_l, el_l, wr_l, ("Shoulder_L", "Elbow_L", "Wrist_L")),
        (arm_r_m, sh_r, el_r, wr_r, ("Shoulder_R", "Elbow_R", "Wrist_R")),
    ):
        if not np.any(amask):
            continue
        ap = pos[amask]
        u_se = _unit_vec(el_p - sh_p, (1.0 if bones[0].endswith("_L") else -1.0, 0.0, 0.0))
        u_ew = _unit_vec(wr_p - el_p, (1.0 if bones[0].endswith("_L") else -1.0, 0.0, 0.0))
        len_se = float(np.linalg.norm(el_p - sh_p))
        len_ew = float(np.linalg.norm(wr_p - el_p))
        hw_el = min(0.018, max(0.010, 0.10 * len_se))
        hw_wr = min(0.015, max(0.010, 0.08 * len_ew))
        # Center wrist transition immediately proximal to Wrist joint plane so all distal
        # hand vertices beyond Wrist_L/R (and strong hand-region vertices) lock to 1.0.
        wr_center = wr_p - hw_wr * u_ew
        aw = _chain_joint_plane_weights(
            ap,
            [
                (el_p, u_se, hw_el),
                (wr_center, u_ew, hw_wr),
            ],
        )
        # Guide distal hand lock with region_weights["hand"]
        s_wr = (ap - wr_p[None, :]) @ u_ew
        hand_lock = (s_wr >= 0.0) | ((hand_w[amask] > 0.65) & (s_wr >= -0.025))
        if np.any(hand_lock):
            aw[hand_lock] = 0.0
            aw[hand_lock, 2] = 1.0
        for idx, b in enumerate(bones):
            dense_w[amask, BONE_INDEX[b]] = aw[:, idx]
        arm_indices = np.flatnonzero(amask)
        locked_mask[arm_indices[hand_lock | (aw[:, 2] >= 1.0 - 1e-6)]] = True

    # 3. Left and Right Leg chains (Hip -> Knee -> Ankle -> Foot)
    for lmask, hip_p, kn_p, an_p, ft_p, bones in (
        (leg_l_m, hip_l, knee_l, ank_l, foot_l, ("Hip_L", "Knee_L", "Ankle_L", "Foot_L")),
        (leg_r_m, hip_r, knee_r, ank_r, foot_r, ("Hip_R", "Knee_R", "Ankle_R", "Foot_R")),
    ):
        if not np.any(lmask):
            continue
        lp = pos[lmask]
        u_hk = _unit_vec(kn_p - hip_p, (0.0, 0.0, -1.0))
        u_ka = _unit_vec(an_p - kn_p, (0.0, 0.0, -1.0))
        u_af = _unit_vec(ft_p - an_p, (0.0, 1.0, 0.0))
        hw_kn = min(0.018, max(0.010, 0.10 * float(np.linalg.norm(kn_p - hip_p))))
        hw_an = min(0.015, max(0.010, 0.08 * float(np.linalg.norm(an_p - kn_p))))
        hw_ft = min(0.015, max(0.010, 0.12 * float(np.linalg.norm(ft_p - an_p))))
        ft_center = an_p + 0.35 * (ft_p - an_p)
        lw = _chain_joint_plane_weights(
            lp,
            [
                (kn_p, u_hk, hw_kn),
                (an_p, u_ka, hw_an),
                (ft_center, u_af, hw_ft),
            ],
        )
        s_ft = (lp - ft_center[None, :]) @ u_af
        foot_lock = (s_ft >= hw_ft) | ((foot_w[lmask] > 0.75) & (s_ft >= 0.0))
        if np.any(foot_lock):
            lw[foot_lock] = 0.0
            lw[foot_lock, 3] = 1.0
        for idx, b in enumerate(bones):
            dense_w[lmask, BONE_INDEX[b]] = lw[:, idx]
        leg_indices = np.flatnonzero(lmask)
        locked_mask[leg_indices[foot_lock | (lw[:, 3] >= 1.0 - 1e-6)]] = True

    # Ensure every vertex has non-zero raw weight before smoothing
    row_sum = dense_w.sum(axis=1)
    zero_rows = row_sum < 1e-12
    if np.any(zero_rows):
        dense_w[zero_rows, BONE_INDEX["Pelvis"]] = 1.0
        row_sum = dense_w.sum(axis=1)
    dense_w /= row_sum[:, None]

    # Restrict Laplacian smoothing to unlocked joint transition bands & partition borders
    # (1-ring around partition seams or vertices with blended weights < 0.999) so locked
    # cranial, distal hand, and distal foot zones are never diluted.
    part_id = np.zeros(n_verts, dtype=np.int32)
    part_id[arm_l_m] = 1
    part_id[arm_r_m] = 2
    part_id[leg_l_m] = 3
    part_id[leg_r_m] = 4
    transition_mask = dense_w.max(axis=1) < 0.999
    if len(body_edges) > 0:
        e0 = body_edges[:, 0]
        e1 = body_edges[:, 1]
        border_edge = part_id[e0] != part_id[e1]
        if np.any(border_edge):
            transition_mask[e0[border_edge]] = True
            transition_mask[e1[border_edge]] = True
    smooth_active = transition_mask & ~locked_mask
    dense_w = _lap_smooth_weights(dense_w, body_edges, iters=3, active_mask=smooth_active)

    # Top-4 influences per vertex, prune < 0.01, renormalise to exact 1.0
    top_idx = np.argpartition(-dense_w, 4, axis=1)[:, :4]
    top_w = np.take_along_axis(dense_w, top_idx, axis=1)
    # Sort descending by weight for deterministic ordering
    order = np.argsort(-top_w, axis=1)
    top_idx = np.take_along_axis(top_idx, order, axis=1)
    top_w = np.take_along_axis(top_w, order, axis=1)

    top_w = np.where(top_w >= 0.01, top_w, 0.0)
    w_sum = top_w.sum(axis=1, keepdims=True)
    # Fallback to primary bone if all pruned
    empty = (w_sum[:, 0] <= 1e-12)
    if np.any(empty):
        top_w[empty, 0] = 1.0
        w_sum = top_w.sum(axis=1, keepdims=True)
    top_w = (top_w / w_sum).astype(np.float32)
    # Re-normalise float32 sum precisely
    top_w /= top_w.sum(axis=1, keepdims=True)
    # Zero out joint index where weight is 0 for cleanliness
    skin_joints = np.where(top_w > 0.0, top_idx, 0).astype(np.uint8)

    return {
        "joint_rest_positions": joints.astype(np.float64),
        "joint_landmark_indices": landmark_indices,
        "joint_landmark_offsets": landmark_offsets.astype(np.float64),
        "skin_joints": skin_joints,
        "skin_weights": top_w.astype(np.float32),
    }


def reseat_joints(
    positions: np.ndarray,
    landmark_indices: np.ndarray,
    landmark_offsets: np.ndarray,
) -> np.ndarray:
    """Re-seat the 36 contract joints on a deformed Frame-1 body mesh.

    For each joint ``j``, computes ``mean(positions[landmark_indices[j]]) + landmark_offsets[j]``,
    grounds ``Root`` at ``[0, 0, min_z]``, and snaps midline joints to ``x = 0``.
    """
    pos = np.asarray(positions, dtype=np.float64)
    idx = np.asarray(landmark_indices, dtype=np.int64)
    off = np.asarray(landmark_offsets, dtype=np.float64)
    if idx.shape[0] != 36 or off.shape != (36, 3):
        raise ValueError(
            f"reseat_joints: expected 36 joints, got indices {idx.shape} and offsets {off.shape}"
        )
    joints = pos[idx].mean(axis=1) + off
    joints[BONE_INDEX["Root"]] = [0.0, 0.0, float(pos[:, 2].min())]
    for name in _MIDLINE_JOINTS:
        joints[BONE_INDEX[name], 0] = 0.0
    return joints


def compute_bind_pose_deviation(
    positions_yup: np.ndarray,
    skin_joints: np.ndarray,
    skin_weights: np.ndarray,
    joint_world_positions_yup: np.ndarray,
    joint_parents: Sequence[int | None] = RIG_PARENTS,
) -> float:
    """Compute max Euclidean bind-pose deviation (metres) between linear-blend-skinned
    vertices and unskinned vertices using glTF world joint transforms + inverse bind matrices."""
    pos = np.asarray(positions_yup, dtype=np.float64)
    j_idx = np.asarray(skin_joints, dtype=np.int64)
    w = np.asarray(skin_weights, dtype=np.float64)
    jw = np.asarray(joint_world_positions_yup, dtype=np.float64)
    n_joints = len(jw)

    # Local translations from world positions, then compose forward kinematics + IBMs
    local_t = np.zeros_like(jw)
    for j in range(n_joints):
        p = joint_parents[j]
        local_t[j] = jw[j] if p is None else (jw[j] - jw[p])

    fk_world = np.zeros((n_joints, 4, 4), dtype=np.float64)
    for j in range(n_joints):
        m = np.eye(4, dtype=np.float64)
        m[:3, 3] = local_t[j]
        p = joint_parents[j]
        fk_world[j] = m if p is None else (fk_world[p] @ m)

    # Inverse bind matrices as float32 (matching glTF serialisation precision)
    ibm = np.broadcast_to(np.eye(4, dtype=np.float32), (n_joints, 4, 4)).copy()
    ibm[:, :3, 3] = (-jw).astype(np.float32)

    skin_mats = fk_world @ ibm.astype(np.float64)  # (J, 4, 4)

    # Evaluate LBS: sum_k w_k * (skin_mats[j_k] @ [p, 1])
    pos_h = np.concatenate([pos, np.ones((len(pos), 1), dtype=np.float64)], axis=1)
    skinned = np.zeros((len(pos), 3), dtype=np.float64)
    for k in range(4):
        mats_k = skin_mats[j_idx[:, k]]  # (N, 4, 4)
        transformed = np.einsum("nij,nj->ni", mats_k[:, :3, :], pos_h)
        skinned += w[:, k : k + 1] * transformed

    return float(np.linalg.norm(skinned - pos, axis=1).max())


def _rotation_matrix_axis_angle(axis: Sequence[float], angle_deg: float) -> np.ndarray:
    """Rodrigues 3x3 rotation matrix for a right-handed rotation around ``axis`` by ``angle_deg``."""
    a = np.asarray(axis, dtype=np.float64)
    norm = float(np.linalg.norm(a))
    if norm <= 1e-12 or abs(float(angle_deg)) <= 1e-12:
        return np.eye(3, dtype=np.float64)
    x, y, z = a / norm
    th = math.radians(float(angle_deg))
    c = math.cos(th)
    s = math.sin(th)
    one_c = 1.0 - c
    return np.array([
        [c + x * x * one_c, x * y * one_c - z * s, x * z * one_c + y * s],
        [y * x * one_c + z * s, c + y * y * one_c, y * z * one_c - x * s],
        [z * x * one_c - y * s, z * y * one_c + x * s, c + z * z * one_c],
    ], dtype=np.float64)


def evaluate_posed_lbs(
    positions_yup: np.ndarray,
    skin_joints: np.ndarray,
    skin_weights: np.ndarray,
    joint_world_positions_yup: np.ndarray,
    bone_rotations_deg: Optional[dict[str, tuple[Sequence[float], float]]] = None,
    joint_parents: Sequence[int | None] = RIG_PARENTS,
) -> np.ndarray:
    """Evaluate posed linear blend skinning (LBS) in glTF Y-up metres.

    ``bone_rotations_deg`` maps canonical bone names (e.g. ``"Head"``, ``"Jaw"``,
    ``"Wrist_L"``, ``"Wrist_R"``) to ``(axis, angle_deg)`` local joint rotations.
    Returns ``(N, 3)`` float64 posed vertex positions.
    """
    pos = np.asarray(positions_yup, dtype=np.float64)
    if len(pos) == 0:
        return pos.copy()
    j_idx = np.asarray(skin_joints, dtype=np.int64)
    w = np.asarray(skin_weights, dtype=np.float64)
    jw = np.asarray(joint_world_positions_yup, dtype=np.float64)
    n_joints = len(jw)
    rot_map = bone_rotations_deg or {}

    local_t = np.zeros_like(jw)
    for j in range(n_joints):
        p = joint_parents[j]
        local_t[j] = jw[j] if p is None else (jw[j] - jw[p])

    fk_world = np.zeros((n_joints, 4, 4), dtype=np.float64)
    for j in range(n_joints):
        m = np.eye(4, dtype=np.float64)
        m[:3, 3] = local_t[j]
        bname = CONTRACT_BONES[j] if j < len(CONTRACT_BONES) else None
        if bname in rot_map:
            axis, deg = rot_map[bname]
            m[:3, :3] = _rotation_matrix_axis_angle(axis, deg)
        p = joint_parents[j]
        fk_world[j] = m if p is None else (fk_world[p] @ m)

    ibm = np.broadcast_to(np.eye(4, dtype=np.float32), (n_joints, 4, 4)).copy()
    ibm[:, :3, 3] = (-jw).astype(np.float32)
    skin_mats = fk_world @ ibm.astype(np.float64)

    pos_h = np.concatenate([pos, np.ones((len(pos), 1), dtype=np.float64)], axis=1)
    skinned = np.zeros((len(pos), 3), dtype=np.float64)
    for k in range(j_idx.shape[1]):
        mats_k = skin_mats[j_idx[:, k]]
        transformed = np.einsum("nij,nj->ni", mats_k[:, :3, :], pos_h)
        skinned += w[:, k : k + 1] * transformed
    return skinned


def posed_part_separation(
    bind_a: np.ndarray,
    posed_a: np.ndarray,
    bind_b: np.ndarray,
    posed_b: np.ndarray,
    *,
    max_bind_dist_m: Optional[float] = None,
) -> float:
    """Return max posed displacement separation (metres) between part A and nearest bind vertices of B."""
    pa = np.asarray(bind_a, dtype=np.float64)
    pb = np.asarray(bind_b, dtype=np.float64)
    qa = np.asarray(posed_a, dtype=np.float64)
    qb = np.asarray(posed_b, dtype=np.float64)
    if len(pa) == 0 or len(pb) == 0:
        return 0.0

    # Chunked nearest-neighbor lookup (pure NumPy, bounded memory)
    nn = np.empty(len(pa), dtype=np.int64)
    bind_d = np.empty(len(pa), dtype=np.float64)
    chunk = 256
    for start in range(0, len(pa), chunk):
        block = pa[start : start + chunk]
        diffs = block[:, None, :] - pb[None, :, :]
        d2 = np.einsum("ijk,ijk->ij", diffs, diffs)
        idx = np.argmin(d2, axis=1)
        nn[start : start + chunk] = idx
        bind_d[start : start + chunk] = np.sqrt(d2[np.arange(len(block)), idx])

    if max_bind_dist_m is not None:
        mask = bind_d <= float(max_bind_dist_m)
        if not np.any(mask):
            return 0.0
    else:
        mask = np.ones(len(pa), dtype=bool)

    bind_dist = bind_d[mask]
    posed_dist = np.linalg.norm(qa[mask] - qb[nn[mask]], axis=1)
    return float(np.abs(posed_dist - bind_dist).max())
