"""AnthroForge 36-bone rig, skinning, socketed parts, fur-layer cards, and PBR materials.

Implements the canonical 36-bone AnthroForge skeleton contract matching
``anthroforge-v2/qa-gauntlet/validate_glb.py`` (``CONTRACT_BONES``) and
``BONE_HIERARCHY`` in the web editors, with anatomical-guard skinning
(``AUTOSKIN.md``), procedural socketed part meshes, fur-card layers driven by
``FurLibrary`` profiles, and PBR material stacks.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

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
    valid = fn_len[:, 0] > 1e-10
    if not np.any(valid):
        return None
    centers = centers[valid]
    normals = fn[valid] / fn_len[valid]

    # Build a tapered 2-triangle fur card per sampled anchor pointing downward + outward
    card_w = max(0.012 * float(export_scale), avg_length * 0.35)
    card_l = max(0.018 * float(export_scale), avg_length * 0.85)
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
