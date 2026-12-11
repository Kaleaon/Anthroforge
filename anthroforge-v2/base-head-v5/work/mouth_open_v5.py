"""Mouth-open test for base-head-v5 (B12 F-M7 acceptance evidence).

Poses are rigid-object rotations about the hinge H (the v3/v4 jaw mechanism --
no armature exists yet): Jaw and TeethLower carry loc = H and rotate as
objects; Tongue is carried by the same T(H).Rx.T(-H) matrix stageG used.
Measures, at 0 deg rest AND jaw -10/-20/-30 deg:
  (a) rim gap profile between the tissue and jaw lip-line (edge) rows,
      column-matched;
  (b) commissure separation (tissue vs jaw commissure-group centroids);
  (c) BVH overlap pairs + sampled min clearances on UNFILTERED LipCage
      triangles (all cage faces in LipCage without d > 0.0035 v4-surface
      filtering), TeethUpper, TeethLower, and Tongue;
  (d) jaw face sanity under the rigid pose (area / normal drift -- must be ~0).
Plus a synthetic LIP-PART field test across the LipCage strips.
Read-only by default; pass `-- --write` (or `-- --out PATH`) to write JSON."""
import argparse
import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
V5D = HERE.parent
V4D = V5D.parent / "base-head-v4"

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
ap = argparse.ArgumentParser()
ap.add_argument("--head-dir", default=str(V5D))
ap.add_argument("--stem", default=None)
ap.add_argument("--write", action="store_true")
ap.add_argument("--out", default=None)
ARGS = ap.parse_args(argv)

HEAD_DIR = Path(ARGS.head_dir)
STEM = ARGS.stem or f"neutral_{HEAD_DIR.name.replace('-', '_')}"


def load_head_scene(directory, stem):
    blend_p = directory / f"{stem}.blend"
    glb_p = directory / f"{stem}.glb"
    grp_p = directory / f"{stem}.groups.json"
    loaded_blend = False
    if blend_p.exists():
        try:
            bpy.ops.wm.open_mainfile(filepath=str(blend_p))
            loaded_blend = True
        except RuntimeError:
            loaded_blend = False
    if not loaded_blend:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(glb_p))
        for o in list(bpy.data.objects):
            if o.type != "MESH":
                bpy.data.objects.remove(o, do_unlink=True)
                continue
            bm = bmesh.new()
            bm.from_mesh(o.data)
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
            bm.to_mesh(o.data)
            bm.free()
            o.data.update()
        if grp_p.exists():
            gdata = json.loads(grp_p.read_text())
            for onm, gmap in gdata.items():
                if onm not in bpy.data.objects:
                    continue
                ob = bpy.data.objects[onm]
                # Map welded vertices by index if counts match, else by coordinate fallback
                if isinstance(gmap, dict):
                    for gnm, idxs in gmap.items():
                        valid = [int(i) for i in idxs if int(i) < len(ob.data.vertices)]
                        vg = ob.vertex_groups.new(name=gnm)
                        if valid:
                            vg.add(valid, 1.0, "REPLACE")
        bpy.context.view_layer.update()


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


load_head_scene(HEAD_DIR, STEM)
O = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
H = np.array(tuple(O["Jaw"].location), float)
TIS, JAW = O["TissueHead"], O["Jaw"]
tis_w = np.array([tuple(TIS.matrix_world @ v.co) for v in TIS.data.vertices], float)
jaw_w = np.array([tuple(JAW.matrix_world @ v.co) for v in JAW.data.vertices], float)
tu_w = np.array([tuple(O["TeethUpper"].matrix_world @ v.co) for v in O["TeethUpper"].data.vertices], float)
tl_w = np.array([tuple(O["TeethLower"].matrix_world @ v.co) for v in O["TeethLower"].data.vertices], float)
tongue_w = np.array([tuple(O["Tongue"].matrix_world @ v.co) for v in O["Tongue"].data.vertices], float)


def group_idx(obj, name):
    gi = obj.vertex_groups[name].index
    return sorted(v.index for v in obj.data.vertices if any(g.group == gi for g in v.groups))


tis_cage = group_idx(TIS, "LipCage")
jaw_cage = group_idx(JAW, "LipCage")
jaw_cage_w = jaw_w[jaw_cage]
min_rim_d = min(float(np.min(np.linalg.norm(jaw_cage_w - tis_w[a], axis=1))) for a in tis_cage)
rim_thr = 1e-4 if min_rim_d < 1e-5 else 1.2e-3
edge_pairs = []
for a in tis_cage:
    d = np.linalg.norm(jaw_cage_w - tis_w[a], axis=1)
    j = int(np.argmin(d))
    if d[j] < rim_thr:
        edge_pairs.append((a, jaw_cage[j]))
assert len(edge_pairs) == 81, f"edge row pairs {len(edge_pairs)}"
edge_pairs.sort(key=lambda pr: -tis_w[pr[0]][0])
tis_edge = np.array([tis_w[a] for a, _ in edge_pairs])
jaw_edge = np.array([jaw_w[b] for _, b in edge_pairs])
tis_edge_set = {a for a, _ in edge_pairs}
jaw_edge_set = {b for _, b in edge_pairs}
OUT["edge_row_pairs"] = len(edge_pairs)
OUT["edge_row_max_rest_gap"] = round(float(np.linalg.norm(tis_edge - jaw_edge, axis=1).max()), 6)

# UNFILTERED LipCage vertex sets and triangles (no d > 0.0035 v4-surface filter!)
tis_cset, jaw_cset = set(tis_cage), set(jaw_cage)
tis_stris = tris_of(TIS, tis_cset)
jaw_stris = tris_of(JAW, jaw_cset)
OUT["lipcage_verts"] = {"tissue": len(tis_cage), "jaw": len(jaw_cage)}
OUT["lipcage_unfiltered_tris"] = {"tissue": len(tis_stris), "jaw": len(jaw_stris)}

tu_tris = tris_of(O["TeethUpper"])
tl_tris = tris_of(O["TeethLower"])
tg_tris = tris_of(O["Tongue"])
bvh_tu = bvh(tu_w, tu_tris)
bvh_tis_c = bvh(tis_w, tis_stris)


def Rx(deg):
    th = math.radians(deg)
    return np.array([[1, 0, 0], [0, math.cos(th), -math.sin(th)], [0, math.sin(th), math.cos(th)]])


def rot(P, deg):
    return (P - H) @ Rx(deg).T + H


comL_t = np.array([tis_w[i] for i in group_idx(TIS, "CommissureL")]).mean(axis=0)
comR_t = np.array([tis_w[i] for i in group_idx(TIS, "CommissureR")]).mean(axis=0)
comL_j = np.array([jaw_w[i] for i in group_idx(JAW, "CommissureL")]).mean(axis=0)
comR_j = np.array([jaw_w[i] for i in group_idx(JAW, "CommissureR")]).mean(axis=0)

cen_col = int(np.argmin(np.abs(tis_edge[:, 0])))
front = np.abs(tis_edge[:, 0]) < 0.10
res = {}
for deg in (0, -10, -20, -30):
    je = rot(jaw_edge, deg)
    gap = np.linalg.norm(tis_edge - je, axis=1)
    tl_r = rot(tl_w, deg)
    tg_r = rot(tongue_w, deg)
    jm_r = rot(jaw_w, deg)
    bvh_tl = bvh(tl_r, tl_tris)
    bvh_tg = bvh(tg_r, tg_tris)
    bvh_jc = bvh(jm_r, jaw_stris)
    res[str(deg)] = {
        "rim_gap_centre": round(float(gap[cen_col]), 4),
        "rim_gap_front_mean": round(float(gap[front].mean()), 4),
        "rim_gap_max": round(float(gap.max()), 4),
        "rim_gap_commissure_L": round(float(gap[0]), 4),
        "rim_gap_commissure_R": round(float(gap[-1]), 4),
        "commissure_sep_L": round(float(np.linalg.norm(comL_t - rot(comL_j[None, :], deg)[0])), 4),
        "commissure_sep_R": round(float(np.linalg.norm(comR_t - rot(comR_j[None, :], deg)[0])), 4),
        "overlap_tissueLipCage_vs_teethLower": len(bvh_tis_c.overlap(bvh_tl)),
        "overlap_jawLipCage_vs_teethUpper": len(bvh_jc.overlap(bvh_tu)),
        "overlap_tissueLipCage_vs_teethUpper": len(bvh_tis_c.overlap(bvh_tu)),
        "overlap_jawLipCage_vs_teethLower_rot": len(bvh_jc.overlap(bvh_tl)),
        "overlap_unfiltered_lipcage_vs_lipcage": len(bvh_tis_c.overlap(bvh_jc)),
        "overlap_teethUpper_vs_teethLower": len(bvh_tu.overlap(bvh_tl)),
        "overlap_tongue_vs_teethUpper": len(bvh_tg.overlap(bvh_tu)),
        "overlap_tongue_vs_teethLower": len(bvh_tg.overlap(bvh_tl)),
        "overlap_tongue_vs_tissueLipCage": len(bvh_tg.overlap(bvh_tis_c)),
        "overlap_tongue_vs_jawLipCage": len(bvh_tg.overlap(bvh_jc)),
        "clear_tissueLipCage_teethLower": round(min(min_clear(bvh_tl, tis_w[tis_cage]), min_clear(bvh_tis_c, tl_r[::5])), 4),
        "clear_jawLipCage_teethUpper": round(min(min_clear(bvh_tu, jm_r[jaw_cage]), min_clear(bvh_jc, tu_w[::5])), 4),
    }
OUT["jaw_pose"] = res

jaw_tris = tris_of(JAW)


def tri_stats(P, tris):
    T = P[np.array(tris)]
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    a = np.linalg.norm(n, axis=1) / 2
    return a, n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


a0, n0 = tri_stats(jaw_w, jaw_tris)
a1, n1 = tri_stats(rot(jaw_w, -30), jaw_tris)
n1_back = n1 @ Rx(-30)
OUT["jaw_rigid_pose_check"] = {
    "min_area_rest": round(float(a0.min()), 6),
    "max_area_drift": round(float(np.abs(a1 - a0).max()), 8),
    "max_normal_drift_deg": round(float(np.degrees(np.arccos(np.clip(np.einsum("ij,ij->i", n0, n1_back), -1, 1))).max()), 6),
}

# ---- synthetic lip-part field test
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
    return {
        "max_edge_stretch": round(float(stretch), 4),
        "min_area_ratio": round(float((a1_ / np.maximum(a0_, 1e-12)).min()), 4),
        "flipped": flips,
        "tris": len(tris),
    }


part_gap = float(np.linalg.norm(tis_w2[edge_pairs[cen_col][0]] - jaw_w2[edge_pairs[cen_col][1]]))
OUT["lip_part_field_test"] = {
    "centre_parting_achieved": round(part_gap, 4),
    "tissue_strip": strip_strain(tis_w, tis_w2, tis_stris),
    "jaw_strip": strip_strain(jaw_w, jaw_w2, jaw_stris),
}
print(json.dumps(OUT, indent=1))
if ARGS.out:
    Path(ARGS.out).write_text(json.dumps(OUT, indent=1))
elif ARGS.write:
    (HEAD_DIR / "work" / f"mouth_open_{HEAD_DIR.name.split('-')[-1]}.json").write_text(json.dumps(OUT, indent=1))
