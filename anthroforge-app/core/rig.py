"""Canonical 36-bone rig contract, prebaked UV/weight authoring, and joint re-seating.

Pure-NumPy implementation (zero Blender runtime dependency) matching the
AnthroForge 36-bone contract (``validate_glb.py`` ``CONTRACT_BONES`` and
``anthroforge_3d_pro_v2.html`` ``BONE_HIERARCHY``).
"""

from __future__ import annotations

from typing import Sequence

import numpy as np

# Exact 36-bone hierarchy: (bone_name, parent_name_or_None)
RIG_HIERARCHY: tuple[tuple[str, str | None], ...] = (
    ("Root", None),
    ("Pelvis", "Root"),
    ("Spine1", "Pelvis"),
    ("Chest", "Spine1"),
    ("Neck", "Chest"),
    ("Head", "Neck"),
    ("Jaw", "Head"),
    ("Ear_L", "Head"),
    ("Ear_R", "Head"),
    ("Shoulder_L", "Chest"),
    ("Elbow_L", "Shoulder_L"),
    ("Wrist_L", "Elbow_L"),
    ("Shoulder_R", "Chest"),
    ("Elbow_R", "Shoulder_R"),
    ("Wrist_R", "Elbow_R"),
    ("Hip_L", "Pelvis"),
    ("Knee_L", "Hip_L"),
    ("Ankle_L", "Knee_L"),
    ("Foot_L", "Ankle_L"),
    ("Hip_R", "Pelvis"),
    ("Knee_R", "Hip_R"),
    ("Ankle_R", "Knee_R"),
    ("Foot_R", "Ankle_R"),
    ("Wing_L1", "Chest"),
    ("Wing_L2", "Wing_L1"),
    ("Wing_R1", "Chest"),
    ("Wing_R2", "Wing_R1"),
    ("Tail_1", "Pelvis"),
    ("Tail_2", "Tail_1"),
    ("Tail_3", "Tail_2"),
    ("GenBase", "Pelvis"),
    ("GenScrot", "GenBase"),
    ("Gen01", "GenBase"),
    ("Gen02", "Gen01"),
    ("Gen03", "Gen02"),
    ("Gen04", "Gen03"),
)

CONTRACT_BONES: tuple[str, ...] = tuple(name for name, _ in RIG_HIERARCHY)
BONE_INDEX: dict[str, int] = {name: i for i, name in enumerate(CONTRACT_BONES)}
RIG_PARENTS: tuple[int | None, ...] = tuple(
    None if parent is None else BONE_INDEX[parent] for _, parent in RIG_HIERARCHY
)

assert len(CONTRACT_BONES) == 36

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
) -> np.ndarray:
    """Vectorised graph Laplacian smoothing over mesh edges."""
    out = np.asarray(weights, dtype=np.float64).copy()
    if len(edges) == 0 or iters <= 0:
        return out
    n = len(out)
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
        out = acc * inv_cnt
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

    # Compute anatomically partitioned skin weights across the 19 body-deforming bones
    # (Torso/Head: Pelvis, Spine1, Chest, Neck, Head; Arms: Shoulder/Elbow/Wrist L/R;
    #  Legs: Hip/Knee/Ankle/Foot L/R). Appendage bones (Wing/Tail/Gen/Ear/Jaw) carry 0
    # weight on the base body mesh and are reserved for equipped parts/head.
    body_segments: list[tuple[int, np.ndarray, np.ndarray, str]] = [
        # Torso & Head
        (BONE_INDEX["Pelvis"], joints[BONE_INDEX["Pelvis"]], joints[BONE_INDEX["Spine1"]], "torso"),
        (BONE_INDEX["Spine1"], joints[BONE_INDEX["Spine1"]], joints[BONE_INDEX["Chest"]], "torso"),
        (BONE_INDEX["Chest"], joints[BONE_INDEX["Chest"]], joints[BONE_INDEX["Neck"]], "torso"),
        (BONE_INDEX["Neck"], joints[BONE_INDEX["Neck"]], joints[BONE_INDEX["Head"]], "torso"),
        (BONE_INDEX["Head"], joints[BONE_INDEX["Head"]], np.array([0.0, y_head, z_max]), "torso"),
        # Left Arm (+X)
        (BONE_INDEX["Shoulder_L"], sh_l, el_l, "arm_l"),
        (BONE_INDEX["Elbow_L"], el_l, wr_l, "arm_l"),
        (BONE_INDEX["Wrist_L"], wr_l, wr_l + 0.35 * (wr_l - el_l), "arm_l"),
        # Right Arm (-X)
        (BONE_INDEX["Shoulder_R"], sh_r, el_r, "arm_r"),
        (BONE_INDEX["Elbow_R"], el_r, wr_r, "arm_r"),
        (BONE_INDEX["Wrist_R"], wr_r, wr_r + 0.35 * (wr_r - el_r), "arm_r"),
        # Left Leg (+X)
        (BONE_INDEX["Hip_L"], hip_l, knee_l, "leg_l"),
        (BONE_INDEX["Knee_L"], knee_l, ank_l, "leg_l"),
        (BONE_INDEX["Ankle_L"], ank_l, foot_l, "leg_l"),
        (BONE_INDEX["Foot_L"], foot_l, foot_l + np.array([0.0, 0.08, 0.0]), "leg_l"),
        # Right Leg (-X)
        (BONE_INDEX["Hip_R"], hip_r, knee_r, "leg_r"),
        (BONE_INDEX["Knee_R"], knee_r, ank_r, "leg_r"),
        (BONE_INDEX["Ankle_R"], ank_r, foot_r, "leg_r"),
        (BONE_INDEX["Foot_R"], foot_r, foot_r + np.array([0.0, 0.08, 0.0]), "leg_r"),
    ]

    arm_l_m = arm_mask & (pos[:, 0] >= 0.0)
    arm_r_m = arm_mask & (pos[:, 0] < 0.0)
    leg_l_m = leg_mask & (pos[:, 0] >= 0.0)
    leg_r_m = leg_mask & (pos[:, 0] < 0.0)
    torso_m = ~arm_mask & ~leg_mask

    part_masks = {
        "torso": torso_m,
        "arm_l": arm_l_m,
        "arm_r": arm_r_m,
        "leg_l": leg_l_m,
        "leg_r": leg_r_m,
    }

    dense_w = np.zeros((n_verts, 36), dtype=np.float64)
    sigma = 0.085  # smooth falloff radius in metres
    for b_idx, seg_a, seg_b, part in body_segments:
        dist = _point_to_segment_dist(pos, seg_a, seg_b)
        w = np.exp(-((dist / sigma) ** 2))
        # Restrict primary weight to its anatomical partition to prevent arm/torso or L/R bleed
        pmask = part_masks[part]
        w = np.where(pmask, w, 0.0)
        dense_w[:, b_idx] = w

    # Ensure every vertex has non-zero raw weight before smoothing
    row_sum = dense_w.sum(axis=1)
    zero_rows = row_sum < 1e-12
    if np.any(zero_rows):
        dense_w[zero_rows, BONE_INDEX["Pelvis"]] = 1.0
        row_sum = dense_w.sum(axis=1)
    dense_w /= row_sum[:, None]

    # Laplacian smoothing across region borders (3 passes, APP_BLUEPRINT §8.2)
    dense_w = _lap_smooth_weights(dense_w, body_edges, iters=3)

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
