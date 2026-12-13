"""Canonical 36-bone AnthroForge rig, seam-unified LBS skinning, and GLB part assembly.

Runtime dependencies: Python standard library + NumPy only (no SciPy),
matching the core test environment in .github/workflows/python-core-tests.yml.
"""

from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import numpy as np

from .errors import GeometryError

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


def _smoothstep(x: np.ndarray, edge0: float, edge1: float) -> np.ndarray:
    t = np.clip((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def compute_seam_unified_weights(
    positions_yup: np.ndarray,
    rig: Optional[RigSpec] = None,
    *,
    allowed_bones: Optional[list[str] | tuple[str, ...]] = None,
    rigid_bone: Optional[str] = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic, continuous world-space 4-influence LBS weight field.

    Because the weight function depends strictly on world-space bind position
    (x, y, z) for a given bone domain, any two vertices sitting on a shared
    seam between body, head, and socket-matched parts receive identical
    (JOINTS_0, WEIGHTS_0) tuples (0.0 L1 weight divergence).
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

    scores = np.zeros((n, len(candidates)), dtype=np.float64)
    x = pts[:, 0]
    y = pts[:, 1]
    z = pts[:, 2]
    jaw_y = float(rig.world_pos["Jaw"][1])

    for ci, bname in enumerate(candidates):
        seg_a, seg_b = rig.segments[bname]
        seg_len = float(np.linalg.norm(seg_b - seg_a))
        sigma = max(0.085, 0.55 * seg_len)
        dist = _segment_distance(pts, seg_a, seg_b)
        w = np.exp(-0.5 * (dist / sigma) ** 2)

        # Smooth anatomical side guards prevent left/right limb cross-bleed
        if bname.endswith("_L"):
            w = w * _smoothstep(x, -0.025, 0.035)
        elif bname.endswith("_R"):
            w = w * _smoothstep(-x, -0.025, 0.035)

        # Jaw guard: restrict Jaw weight on somatic skin to chin/lower-muzzle band
        if bname == "Jaw" and "Head" in candidates:
            hinge_fade = (1.0 - _smoothstep(y, jaw_y - 0.01, jaw_y + 0.045)) * _smoothstep(z, 0.06, 0.11)
            w = w * hinge_fade

        # Ear guard on somatic body/head skin: prevent ears pulling cranium below ear base
        if bname in ("Ear_L", "Ear_R") and "Head" in candidates and len(candidates) > 4:
            ear_y = float(rig.world_pos[bname][1])
            w = w * _smoothstep(y, ear_y - 0.03, ear_y + 0.01)

        scores[:, ci] = w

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


def clean_nondegenerate_triangles(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Filter out zero-area collapsed triangles in float32 so GLB exports pass QA geometry gate."""
    pos32 = np.asarray(positions, dtype=np.float32)
    tris = np.asarray(triangles, dtype=np.uint32).reshape(-1, 3)
    if len(tris) == 0:
        return tris
    a = pos32[tris[:, 0]].astype(np.float64)
    b = pos32[tris[:, 1]].astype(np.float64)
    c = pos32[tris[:, 2]].astype(np.float64)
    cross = np.cross(b - a, c - a)
    area2 = np.einsum("ij,ij->i", cross, cross)
    keep = np.isfinite(area2) & (area2 > 0.0)
    return np.ascontiguousarray(tris[keep], dtype=np.uint32)


def _read_glb_accessor(gltf: dict, blob: bytes, acc_idx: int) -> np.ndarray:
    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    comp_map = {
        5120: ("<i1", 1),
        5121: ("<u1", 1),
        5122: ("<i2", 2),
        5123: ("<u2", 2),
        5125: ("<u4", 4),
        5126: ("<f4", 4),
    }
    type_cnt = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
    dtype_str, bpc = comp_map[acc["componentType"]]
    ncomp = type_cnt[acc["type"]]
    count = int(acc["count"])
    elem_bytes = bpc * ncomp
    stride = int(bv.get("byteStride") or elem_bytes)
    offset = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    if stride == elem_bytes:
        arr = np.frombuffer(blob, dtype=dtype_str, count=count * ncomp, offset=offset)
        return arr.reshape(count, ncomp).copy() if ncomp > 1 else arr.copy()
    raw = np.frombuffer(blob, dtype=np.uint8, count=max(0, (count - 1) * stride + elem_bytes), offset=offset)
    rows = np.lib.stride_tricks.as_strided(raw, shape=(count, elem_bytes), strides=(stride, 1)).copy()
    arr = np.frombuffer(rows.tobytes(), dtype=dtype_str)
    return arr.reshape(count, ncomp) if ncomp > 1 else arr


def _quat_to_mat3(q: list[float] | tuple[float, float, float, float]) -> np.ndarray:
    x, y, z, w = (float(q[0]), float(q[1]), float(q[2]), float(q[3]))
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ], dtype=np.float64)


def _node_local_mat4(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T
    m = np.eye(4, dtype=np.float64)
    r = _quat_to_mat3(node.get("rotation", [0.0, 0.0, 0.0, 1.0]))
    s = np.array(node.get("scale", [1.0, 1.0, 1.0]), dtype=np.float64)
    m[:3, :3] = r * s[None, :]
    m[:3, 3] = np.array(node.get("translation", [0.0, 0.0, 0.0]), dtype=np.float64)
    return m


def load_glb_primitives(path: str | Path) -> list[dict[str, Any]]:
    """Parse a GLB file and return mesh primitives with node world transforms and skin joint names."""
    raw = Path(path).read_bytes()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise GeometryError(f"not a valid GLB file: {path}")
    jlen, _ = struct.unpack_from("<II", raw, 12)
    gltf = json.loads(raw[20:20 + jlen].decode("utf-8"))
    bstart = 20 + jlen + 8
    blob = raw[bstart:] if len(raw) >= bstart else b""

    nodes = gltf.get("nodes", [])
    world: dict[int, np.ndarray] = {}

    def walk(ni: int, parent_m: np.ndarray) -> None:
        if ni in world:
            return
        m = parent_m @ _node_local_mat4(nodes[ni])
        world[ni] = m
        for c in nodes[ni].get("children", []):
            walk(c, m)

    for scene in gltf.get("scenes", []):
        for root_ni in scene.get("nodes", []):
            walk(root_ni, np.eye(4, dtype=np.float64))
    for ni in range(len(nodes)):
        if ni not in world:
            walk(ni, np.eye(4, dtype=np.float64))

    skins = gltf.get("skins", [])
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
            pos = _read_glb_accessor(gltf, blob, attrs["POSITION"]).astype(np.float64)
            wpos = pos @ mat[:3, :3].T + mat[:3, 3]
            det = float(np.linalg.det(mat[:3, :3]))
            if "indices" in prim:
                idx = _read_glb_accessor(gltf, blob, prim["indices"]).reshape(-1).astype(np.uint32)
            else:
                idx = np.arange(len(wpos), dtype=np.uint32)
            tris = idx[: (len(idx) // 3) * 3].reshape(-1, 3)
            if det < 0:
                tris = tris[:, [0, 2, 1]]

            colors = None
            if "COLOR_0" in attrs:
                c_raw = _read_glb_accessor(gltf, blob, attrs["COLOR_0"]).astype(np.float32)
                if c_raw.max() > 1.5:
                    c_raw = c_raw / 255.0
                if c_raw.shape[1] == 3:
                    c_raw = np.hstack([c_raw, np.ones((len(c_raw), 1), dtype=np.float32)])
                colors = c_raw

            joints_raw = None
            weights_raw = None
            if "JOINTS_0" in attrs and "WEIGHTS_0" in attrs and skin_joint_names:
                joints_raw = _read_glb_accessor(gltf, blob, attrs["JOINTS_0"]).astype(np.int64)
                weights_raw = _read_glb_accessor(gltf, blob, attrs["WEIGHTS_0"]).astype(np.float64)
                if weights_raw.max() > 1.5:
                    weights_raw = weights_raw / float(weights_raw.max())

            out.append({
                "node_name": node.get("name") or mesh.get("name") or f"prim_{ni}_{pi}",
                "mesh_name": mesh.get("name") or node.get("name") or f"mesh_{ni}",
                "positions": wpos,
                "triangles": tris,
                "colors": colors,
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

            assembled.append({
                "name": f"{part_id}__{p['node_name']}",
                "part_id": part_id,
                "slot": slot,
                "positions": pos.astype(np.float32),
                "triangles": tris,
                "colors": p["colors"],
                "joints_0": j0,
                "weights_0": w0,
            })
    return assembled


def trim_body_for_anthro_head(
    positions_yup: np.ndarray,
    triangles: np.ndarray,
    body_end: int,
    *,
    neck_cut_y: float = 1.435,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Extract body-only vertices below the neck graft cut for Studio web packs.

    Returns (kept_vertex_indices, sub_positions, remapped_triangles).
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
    sub_tris = clean_nondegenerate_triangles(sub_pos, remap[kept_tris_orig])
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
    rig = rig or RigSpec.canonical()
    horigin = head_origin_yup(rig)
    prims = load_glb_primitives(head_glb_path)

    rigid_head_nodes = {
        "Eyeball_L", "Eyeball_R", "Eyelid_L", "Eyelid_R",
        "Iris_L", "Iris_R", "Pupil_L", "Pupil_R",
        "LidMargin_L", "LidMargin_R", "NoseLeather", "TeethUpper",
    }
    rigid_jaw_nodes = {"TeethLower"}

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

        if nname in rigid_head_nodes:
            j0, w0 = compute_seam_unified_weights(pos, rig, rigid_bone="Head")
        elif nname in rigid_jaw_nodes:
            j0, w0 = compute_seam_unified_weights(pos, rig, rigid_bone="Jaw")
        elif nname == "Ear_L":
            j0, w0 = compute_seam_unified_weights(pos, rig, allowed_bones=("Ear_L", "Head"))
        elif nname == "Ear_R":
            j0, w0 = compute_seam_unified_weights(pos, rig, allowed_bones=("Ear_R", "Head"))
        elif nname in ("Jaw", "Tongue"):
            j0, w0 = compute_seam_unified_weights(pos, rig, allowed_bones=("Jaw", "Head", "Neck"))
        else:
            # TissueHead, NeckSocket, Throat use the EXACT body somatic field -> 0.0 seam divergence!
            j0, w0 = compute_seam_unified_weights(pos, rig, allowed_bones=BODY_SOMATIC_BONES)

        out.append({
            "name": f"head_v5__{nname}",
            "node_name": nname,
            "positions": pos.astype(np.float32),
            "triangles": tris,
            "colors": p["colors"],
            "joints_0": j0,
            "weights_0": w0,
        })
    return out
