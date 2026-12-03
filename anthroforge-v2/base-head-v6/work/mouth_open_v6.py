#!/usr/bin/env python3
"""Mouth-open and rest occlusion test for neutral_base_head_v6.

Evaluates UNFILTERED LipCage triangles (all 5 rows x 81 cols = 405 verts / 640 tris
per shell — no v4 surface-distance filtering and no rim-row exclusion), TeethUpper,
TeethLower, and Tongue at 0 deg rest AND -10/-20/-30 deg jaw open poses, plus
rigid-pose invariance and synthetic lip-part strain.

Writes base-head-v6/work/mouth_open_v6.json and asserts 0 BVH overlaps everywhere.
"""
import json
import math
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
V6D = HERE.parent
OUT = {}


def tris_of(obj, vset=None):
    tris = []
    for p in obj.data.polygons:
        vs = tuple(p.vertices)
        if vset is not None and not all(v in vset for v in vs):
            continue
        for t in range(1, len(vs) - 1):
            tris.append((int(vs[0]), int(vs[t]), int(vs[t + 1])))
    return tris


def bvh(pts, tris):
    return BVHTree.FromPolygons([Vector(tuple(p)) for p in pts], tris, all_triangles=True)


def min_clear(bvh_a, pts_b):
    d = 1e9
    for p in pts_b:
        _, _, _, dist = bvh_a.find_nearest(Vector(tuple(p)))
        if dist is not None:
            d = min(d, float(dist))
    return d


bpy.ops.wm.open_mainfile(filepath=str(V6D / "neutral_base_head_v6.blend"))
O = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
H = np.array(tuple(O["Jaw"].location), float)
TIS, JAW = O["TissueHead"], O["Jaw"]
tis_w = np.array([tuple(TIS.matrix_world @ v.co) for v in TIS.data.vertices], float)
jaw_w = np.array([tuple(JAW.matrix_world @ v.co) for v in JAW.data.vertices], float)
tu_w = np.array([tuple(O["TeethUpper"].matrix_world @ v.co) for v in O["TeethUpper"].data.vertices], float)
tl_w = np.array([tuple(O["TeethLower"].matrix_world @ v.co) for v in O["TeethLower"].data.vertices], float)
tg_w = np.array([tuple(O["Tongue"].matrix_world @ v.co) for v in O["Tongue"].data.vertices], float)


def group_idx(obj, name):
    gi = obj.vertex_groups[name].index
    return sorted(v.index for v in obj.data.vertices if any(g.group == gi for g in v.groups))


tis_cage = group_idx(TIS, "LipCage")
jaw_cage = group_idx(JAW, "LipCage")
tis_cset, jaw_cset = set(tis_cage), set(jaw_cage)

# Unfiltered LipCage triangles (all 640 triangles per shell!)
tis_ctris = tris_of(TIS, tis_cset)
jaw_ctris = tris_of(JAW, jaw_cset)
OUT["lipcage_verts"] = {"tissue": len(tis_cage), "jaw": len(jaw_cage)}
OUT["lipcage_unfiltered_tris"] = {"tissue": len(tis_ctris), "jaw": len(jaw_ctris)}

# Match the 81 rim pairs across TissueHead & Jaw LipCage (< 1.2e-3 resting micro-slit)
jaw_cage_w = jaw_w[jaw_cage]
edge_pairs = []
for a in tis_cage:
    d = np.linalg.norm(jaw_cage_w - tis_w[a], axis=1)
    j = int(np.argmin(d))
    if d[j] < 1.2e-3:
        edge_pairs.append((a, jaw_cage[j]))
assert len(edge_pairs) == 81, f"Expected 81 rim pairs, got {len(edge_pairs)}"
edge_pairs.sort(key=lambda pr: -tis_w[pr[0]][0])
tis_edge = np.array([tis_w[a] for a, _ in edge_pairs])
jaw_edge = np.array([jaw_w[b] for _, b in edge_pairs])
tis_edge_set = {a for a, _ in edge_pairs}
jaw_edge_set = {b for _, b in edge_pairs}
OUT["edge_row_pairs"] = len(edge_pairs)
OUT["edge_row_max_rest_gap"] = round(float(np.linalg.norm(tis_edge - jaw_edge, axis=1).max()), 6)

tu_tris = tris_of(O["TeethUpper"])
tl_tris = tris_of(O["TeethLower"])
tg_tris = tris_of(O["Tongue"])
tis_all_tris = tris_of(TIS)
jaw_all_tris = tris_of(JAW)

bvh_tu = bvh(tu_w, tu_tris)
bvh_tis_c = bvh(tis_w, tis_ctris)
bvh_tis_all = bvh(tis_w, tis_all_tris)


def Rx(deg):
    th = math.radians(deg)
    return np.array([[1, 0, 0], [0, math.cos(th), -math.sin(th)], [0, math.sin(th), math.cos(th)]])


def rot(P, deg):
    return (P - H) @ Rx(deg).T + H


comL_t = np.array([tis_w[i] for i in group_idx(TIS, "CommissureL")]).mean(axis=0)
comR_t = np.array([tis_w[i] for i in group_idx(TIS, "CommissureR")]).mean(axis=0)
comL_j = np.array([jaw_w[i] for i in group_idx(JAW, "CommissureL")]).mean(axis=0)
comR_j = np.array([jaw_w[i] for i in group_idx(JAW, "CommissureR")]).mean(axis=0)
OUT["commissure_centroids_rest"] = {
    "tissue_L": [round(float(x), 4) for x in comL_t],
    "tissue_R": [round(float(x), 4) for x in comR_t],
    "jaw_L": [round(float(x), 4) for x in comL_j],
    "jaw_R": [round(float(x), 4) for x in comR_j],
}

cen_col = int(np.argmin(np.abs(tis_edge[:, 0])))
front = np.abs(tis_edge[:, 0]) < 0.10
res = {}
for deg in (0, -10, -20, -30):
    je = rot(jaw_edge, deg)
    gap = np.linalg.norm(tis_edge - je, axis=1)
    tl_r = rot(tl_w, deg)
    tg_r = rot(tg_w, deg)
    jw_r = rot(jaw_w, deg)

    bvh_tl = bvh(tl_r, tl_tris)
    bvh_tg = bvh(tg_r, tg_tris)
    bvh_jc = bvh(jw_r, jaw_ctris)
    bvh_jw_all = bvh(jw_r, jaw_all_tris)

    pose_rec = {
        "rim_gap_centre": round(float(gap[cen_col]), 4),
        "rim_gap_front_mean": round(float(gap[front].mean()), 4),
        "rim_gap_max": round(float(gap.max()), 4),
        "rim_gap_commissure_L": round(float(gap[0]), 4),
        "rim_gap_commissure_R": round(float(gap[-1]), 4),
        "commissure_sep_L": round(float(np.linalg.norm(comL_t - rot(comL_j[None, :], deg)[0])), 4),
        "commissure_sep_R": round(float(np.linalg.norm(comR_t - rot(comR_j[None, :], deg)[0])), 4),
        "overlap_unfiltered_lipcage_vs_lipcage": len(bvh_tis_c.overlap(bvh_jc)),
        "overlap_tissueLipCage_vs_teethLower": len(bvh_tis_c.overlap(bvh_tl)),
        "overlap_tissueLipCage_vs_teethUpper": len(bvh_tis_c.overlap(bvh_tu)),
        "overlap_jawLipCage_vs_teethUpper": len(bvh_jc.overlap(bvh_tu)),
        "overlap_jawLipCage_vs_teethLower": len(bvh_jc.overlap(bvh_tl)),
        "overlap_teethUpper_vs_teethLower": len(bvh_tu.overlap(bvh_tl)),
        "overlap_tongue_vs_teethUpper": len(bvh_tg.overlap(bvh_tu)),
        "overlap_tongue_vs_teethLower": len(bvh_tg.overlap(bvh_tl)),
        "overlap_tongue_vs_tissueLipCage": len(bvh_tg.overlap(bvh_tis_c)),
        "overlap_tongue_vs_jawLipCage": len(bvh_tg.overlap(bvh_jc)),
        "overlap_tongue_vs_tissueHead": len(bvh_tg.overlap(bvh_tis_all)),
        "overlap_tongue_vs_jaw": len(bvh_tg.overlap(bvh_jw_all)),
        "clear_tissueLipCage_teethLower": round(min(min_clear(bvh_tl, tis_w[tis_cage]), min_clear(bvh_tis_c, tl_r[::5])), 4),
        "clear_jawLipCage_teethUpper": round(min(min_clear(bvh_tu, jw_r[jaw_cage]), min_clear(bvh_jc, tu_w[::5])), 4),
    }
    for k_ov, v_ov in pose_rec.items():
        if k_ov.startswith("overlap_"):
            assert v_ov == 0, f"Overlap failure at {deg} deg: {k_ov}={v_ov}"
    res[str(deg)] = pose_rec
OUT["jaw_pose"] = res


def tri_stats(P, tris):
    T = P[np.array(tris)]
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    a = np.linalg.norm(n, axis=1) / 2
    return a, n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


a0, n0 = tri_stats(jaw_w, jaw_all_tris)
a1, n1 = tri_stats(rot(jaw_w, -30), jaw_all_tris)
n1_back = n1 @ Rx(-30)
OUT["jaw_rigid_pose_check"] = {
    "min_area_rest": round(float(a0.min()), 6),
    "max_area_drift": round(float(np.abs(a1 - a0).max()), 8),
    "max_normal_drift_deg": round(float(np.degrees(np.arccos(np.clip(np.einsum("ij,ij->i", n0, n1_back), -1, 1))).max()), 6),
}

# Synthetic lip-part field test on full unfiltered cage strips
cols = np.arange(81)
fall = np.cos(np.clip((np.abs(cols - cen_col)) / 20.0, 0, 1) * math.pi / 2) ** 2
trav = rot(jaw_edge, -20) - jaw_edge
trav /= np.maximum(np.linalg.norm(trav, axis=1, keepdims=True), 1e-12)


def col_and_dist(P, i, rim_arr):
    d = np.linalg.norm(rim_arr - P[i], axis=1)
    k = int(np.argmin(d))
    return k, float(d[k])


tis_w2 = tis_w.copy()
jaw_w2 = jaw_w.copy()
for i in tis_cage:
    k, dk = col_and_dist(tis_w, i, tis_edge)
    w = 1.0 if i in tis_edge_set else (0.60 if dk < 0.012 else 0.35)
    tis_w2[i] -= trav[k] * 0.01 * fall[k] * w
for i in jaw_cage:
    k, dk = col_and_dist(jaw_w, i, jaw_edge)
    w = 1.0 if i in jaw_edge_set else (0.60 if dk < 0.012 else 0.35)
    jaw_w2[i] += trav[k] * 0.01 * fall[k] * w


def strip_strain(P0, P1, tris):
    T0 = P0[np.array(tris)]
    T1 = P1[np.array(tris)]

    def edges(T):
        return np.stack(
            [
                np.linalg.norm(T[:, 1] - T[:, 0], axis=1),
                np.linalg.norm(T[:, 2] - T[:, 1], axis=1),
                np.linalg.norm(T[:, 0] - T[:, 2], axis=1),
            ],
            axis=1,
        )

    e0, e1 = edges(T0), edges(T1)
    stretch = (e1 / np.maximum(e0, 1e-12)).max()
    n0_ = np.cross(T0[:, 1] - T0[:, 0], T0[:, 2] - T0[:, 0])
    n1_ = np.cross(T1[:, 1] - T1[:, 0], T1[:, 2] - T1[:, 0])
    a0_ = np.linalg.norm(n0_, axis=1)
    a1_ = np.linalg.norm(n1_, axis=1)
    flips = int((np.einsum("ij,ij->i", n0_, n1_) < 0).sum())
    assert flips == 0, f"Flipped faces in lip-part test: {flips}"
    return {
        "max_edge_stretch": round(float(stretch), 4),
        "min_area_ratio": round(float((a1_ / np.maximum(a0_, 1e-12)).min()), 4),
        "flipped": flips,
        "tris": len(tris),
    }


part_gap = float(np.linalg.norm(tis_w2[edge_pairs[cen_col][0]] - jaw_w2[edge_pairs[cen_col][1]]))
OUT["lip_part_field_test"] = {
    "centre_parting_achieved": round(part_gap, 4),
    "tissue_strip": strip_strain(tis_w, tis_w2, tis_ctris),
    "jaw_strip": strip_strain(jaw_w, jaw_w2, jaw_ctris),
}

(V6D / "work" / "mouth_open_v6.json").write_text(json.dumps(OUT, indent=1))
print(json.dumps(OUT, indent=1))
print("MOUTH_OPEN_V6_OK")
