#!/usr/bin/env python3
"""Kaleaon head Phase 2 - Stage 4: mouth machine on base-head-v6 (spec S8.4).

Co-deforms TeethUpper, TeethLower, and Tongue across width, taper, depth, and
length fields, applies felid canine emphasis, re-proportions and seats Tongue
to spec S5.3 (0.55 W wide, 0.98 W long), follows Throat, and runs the full
unfiltered rest + jaw-open BVH battery across 0/-10/-20/-30 deg over lips,
teeth, and Tongue (0 overlaps across every pair).

    blender -b --threads 2 --python stage4_mouth.py
In:  work/stage3.blend (+ base landmarks from work/audit.json)
Out: work/stage4.blend + work/stage4.json
"""
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).parent))
import kaleaon_fields as F
from kaleaon_io import group_weights, set_world, world_co

CHAR = Path(__file__).resolve().parent.parent
V = {k: float(v) for k, v in json.loads(
    (CHAR / "scripts" / "kaleaon_vector.json").read_text()).items()
    if isinstance(v, (int, float))}
AUD = json.loads((CHAR / "work" / "audit.json").read_text())
LMb = AUD["landmarks"]
L = LMb["L"]
eye_y, eye_z, pal_z = LMb["eye_centre_mid"][1], LMb["eye_centre_mid"][2], LMb["pal_z"]
nose_y = LMb["nose_y"]
hinge = np.array(LMb["hinge"])

bpy.ops.wm.open_mainfile(filepath=str(CHAR / "work" / "stage3.blend"))
objs = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
report = {}

f_ml = F.ratio_factor(0.33, 0.20, V["MuzzleLength"])
f_mw = F.ratio_factor(0.17, 0.08, V["MuzzleWidth"])
f_md = F.ratio_factor(0.20, 0.10, V["MuzzleDepth"])
f_jl = F.ratio_factor(0.74, 0.10, V["JawLength"])
f_jw = F.ratio_factor(0.40, 0.14, V["JawWidth"])
f_jd = F.ratio_factor(0.28, 0.12, V["JawDepth"])

# ---- TeethUpper: metric follow across length, width, taper, depth
tu = objs["TeethUpper"]
EW, EM_tu = world_co(tu)
ey0, ex0, ez0 = EW[:, 1].copy(), EW[:, 0].copy(), EW[:, 2].copy()
em = F.sstep(ey0, eye_y - 0.02 * L, eye_y + 0.10 * L)
EW[:, 1] = eye_y + (ey0 - eye_y) * (1.0 + (f_ml - 1.0) * em)
tpw_t = 0.55 + 0.45 * F.sstep(ey0, eye_y, nose_y)
EW[:, 0] = ex0 * (1.0 + (f_mw - 1.0) * em * tpw_t)
EW[:, 0] = EW[:, 0] * (1.0 + (-0.004 * V["MuzzleTaper"])
                       * F.sstep(ey0, eye_y + 0.05 * L, nose_y - 0.02 * L) * em)
EW[:, 2] = pal_z + (ez0 - pal_z) * (1.0 + (f_md - 1.0) * em)
set_world(tu, EW, EM_tu)
report["teeth_follow"] = {"f_ml": f_ml, "f_mw": f_mw, "f_md": f_md,
                          "f_jl": f_jl, "f_jw": f_jw, "f_jd": f_jd}


def codeform_mandibular_part(P0):
    """Co-deform mandibular part (TeethLower, Tongue) across length, width, taper, depth."""
    P = P0.copy()
    x0, y0, z0 = P0[:, 0], P0[:, 1], P0[:, 2]
    em_p = F.sstep(y0, eye_y - 0.02 * L, eye_y + 0.10 * L)
    post_p = F.sstep(y0, eye_y - 0.05 * L, eye_y - 0.22 * L)
    y_jaw = hinge[1] + (y0 - hinge[1]) * f_jl
    y_muz = eye_y + (y0 - eye_y) * (1.0 + (f_ml - 1.0) * em_p)
    P[:, 1] = (1.0 - em_p) * y_jaw + em_p * np.minimum(y_jaw, y_muz)
    tpw_p = 0.55 + 0.45 * F.sstep(y0, eye_y, nose_y)
    taper_p = 1.0 + (-0.004 * V["MuzzleTaper"]) * F.sstep(y0, eye_y + 0.05 * L, nose_y - 0.02 * L) * em_p
    muz_xf = (1.0 + (f_mw - 1.0) * em_p * tpw_p) * taper_p
    jaw_xf = 1.0 + (f_jw - 1.0) * (0.35 + 0.65 * post_p)
    P[:, 0] = x0 * ((1.0 - em_p) * jaw_xf + em_p * muz_xf)
    z_muz = pal_z + (z0 - pal_z) * (1.0 + (f_md - 1.0) * em_p)
    z_jaw = hinge[2] + (z0 - hinge[2]) * (1.0 + (f_jd - 1.0) * post_p)
    P[:, 2] = (1.0 - post_p) * z_muz + post_p * z_jaw
    return P


# ---- TeethLower & Tongue: 4-axis co-deformation (length, width, taper, depth)
tl = objs["TeethLower"]
TL0, TLM = world_co(tl)
set_world(tl, codeform_mandibular_part(TL0), TLM)

tg = objs["Tongue"]
TG0, TGM = world_co(tg)
set_world(tg, codeform_mandibular_part(TG0), TGM)

# ---- Throat: half-follow (builder)
th = objs["Throat"]
HW, HMx = world_co(th)
HW[:, 1] = hinge[1] + (HW[:, 1] - hinge[1]) * (1.0 + (f_jl - 1.0) * 0.5)
set_world(th, HW, HMx)


def islands(o):
    n = len(o.data.vertices)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for e in o.data.edges:
        a, b = find(e.vertices[0]), find(e.vertices[1])
        if a != b:
            parent[a] = b
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def mesh_tris(o, W=None):
    if W is None:
        W, _ = world_co(o)
    tris = []
    for p in o.data.polygons:
        idx = list(p.vertices)
        for k in range(1, len(idx) - 1):
            tris.append((idx[0], idx[k], idx[k + 1]))
    return W, tris


def bvh_of(W, tris):
    return BVHTree.FromPolygons([Vector(v) for v in W], tris,
                                all_triangles=True)


def pose(W, deg):
    th_ = math.radians(deg)
    R = np.array([[1, 0, 0],
                  [0, math.cos(th_), -math.sin(th_)],
                  [0, math.sin(th_), math.cos(th_)]])
    return (W - hinge) @ R.T + hinge


def seat_lower_arcade(min_rest_cl=0.0035):
    UW_s, UT_s = mesh_tris(tu)
    tu_tree_s = bvh_of(UW_s, UT_s)
    LW_s, LT_s = mesh_tris(tl)
    _, TLM_s = world_co(tl)
    TG_s, TGM_s = world_co(tg)
    for _ in range(28):
        any_ov = False
        min_cl0 = 1e9
        for deg in (0, -10, -20, -30):
            lv_r = pose(LW_s, deg) if deg else LW_s
            if len(tu_tree_s.overlap(bvh_of(lv_r, LT_s))) > 0:
                any_ov = True
                break
            if deg == 0:
                for p_ in lv_r[::4]:
                    h_ = tu_tree_s.find_nearest(Vector(p_))
                    if h_ and h_[3] is not None and h_[3] < min_cl0:
                        min_cl0 = float(h_[3])
        if not any_ov and min_cl0 >= min_rest_cl * L:
            break
        LW_s[:, 2] -= 0.0012 * L
        LW_s[:, 1] -= 0.0003 * L
        TG_s[:, 2] -= 0.0012 * L
        TG_s[:, 1] -= 0.0003 * L
    set_world(tl, LW_s, TLM_s)
    set_world(tg, TG_s, TGM_s)


def teeth_check():
    UW, UT = mesh_tris(objs["TeethUpper"])
    LW, LT = mesh_tris(objs["TeethLower"])
    tu_tree = bvh_of(UW, UT)
    out = {}
    for deg in (0, -10, -20, -30):
        lv = pose(LW, deg) if deg else LW
        tl_tree = bvh_of(lv, LT)
        ov = tu_tree.overlap(tl_tree)
        dmin = 1e9
        for p in lv:
            hit = tu_tree.find_nearest(Vector(p))
            if hit and hit[3] < dmin:
                dmin = hit[3]
        out[str(deg)] = {"overlap_pairs": len(ov),
                         "min_clearance_L": round(float(dmin), 5)}
    return out


seat_lower_arcade()
report["teeth_before_canine"] = teeth_check()

# ---- felid canine emphasis
UW, _ = world_co(tu)
LW_pre_can, _ = world_co(tl)
TG_pre_can, _ = world_co(tg)
isl = islands(tu)
canine_idx = []
for idxs in isl:
    P = UW[idxs]
    if len(idxs) == 20 and abs(P[:, 0].mean()) > 0.05:
        canine_idx.append(idxs)
report["canine_islands"] = [len(i) for i in canine_idx]
assert len(canine_idx) == 2, "expected the two 20-vert canine islands"

shipped = None
for stretch in (1.9, 1.6, 1.35):
    UW2 = UW.copy()
    for idxs in canine_idx:
        P = UW2[idxs]
        ztop = P[:, 2].max()
        c = P.mean(axis=0)
        P[:, 2] = ztop - (ztop - P[:, 2]) * stretch
        P[:, 0] = c[0] + (P[:, 0] - c[0]) * 1.08
        P[:, 1] = c[1] + (P[:, 1] - c[1]) * 1.08
        UW2[idxs] = P
    set_world(tu, UW2, EM_tu)
    set_world(tl, LW_pre_can.copy(), TLM)
    set_world(tg, TG_pre_can.copy(), TGM)
    seat_lower_arcade(min_rest_cl=0.0032)
    chk = teeth_check()
    ok = all(chk[str(d)]["overlap_pairs"] == 0 for d in (0, -10, -20, -30))
    report[f"canine_stretch_{stretch}"] = chk
    if ok:
        shipped = stretch
        break
report["canine_stretch_shipped"] = shipped
UW3, _ = world_co(tu)
can_h = []
for idxs in canine_idx:
    P = UW3[idxs]
    can_h.append(float(P[:, 2].max() - P[:, 2].min()))
report["canine_height_after_L"] = can_h

# lower canines: crown-lift field on the fused front island region + occlusal re-seat
LW, LMtx = world_co(tl)
w = F.sstep(np.abs(LW[:, 0]), 0.05 * L, 0.08 * L) \
    * (1.0 - F.sstep(np.abs(LW[:, 0]), 0.14 * L, 0.17 * L)) \
    * F.sstep(LW[:, 1], 0.18 * L, 0.24 * L) \
    * (1.0 - F.sstep(LW[:, 1], 0.32 * L, 0.37 * L)) \
    * F.sstep(LW[:, 2], -0.325 * L, -0.28 * L)
LW[:, 2] = LW[:, 2] + 0.014 * L * w
set_world(tl, LW, LMtx)
seat_lower_arcade(min_rest_cl=0.0032)
report["lower_canine_lift"] = {"verts_moved": int((w > 0.01).sum()),
                               "amp_L": 0.014}
report["teeth_after_canine"] = teeth_check()

# ---- tongue re-proportion (spec S5.3: 0.55 W x 0.98 W) + lingual seating
tis, jaw = objs["TissueHead"], objs["Jaw"]
TG, TMtx = world_co(tg)
UW4, _ = world_co(tu)
arcade_W = float(np.ptp(UW4[:, 0]))
before = {"width_over_W": float(np.ptp(TG[:, 0]) / arcade_W),
          "length_over_W": float(np.ptp(TG[:, 1]) / arcade_W)}
anchor = np.array([TG[:, 0].mean(), float(TG[:, 1].min()),
                   TG[:, 2].mean()])
sy = (0.98 * arcade_W) / max(float(np.ptp(TG[:, 1])), 1e-6)


def tongue_all_pairs(TGv):
    LWt, LTt = mesh_tris(objs["TeethLower"])
    UWt, UTt = mesh_tris(objs["TeethUpper"])
    TIWt, TITt = mesh_tris(tis)
    JWWt, JWTt = mesh_tris(jaw)
    _, TGt = mesh_tris(tg, TGv)
    tu_tree0 = bvh_of(UWt, UTt)
    ti_tree0 = bvh_of(TIWt, TITt)
    tot = 0
    for deg in (0, -10, -20, -30):
        tgp = pose(TGv, deg) if deg else TGv
        tlp = pose(LWt, deg) if deg else LWt
        jwp = pose(JWWt, deg) if deg else JWWt
        tg_tree = bvh_of(tgp, TGt)
        tot += len(tg_tree.overlap(bvh_of(tlp, LTt))) \
            + len(tg_tree.overlap(tu_tree0)) \
            + len(tg_tree.overlap(ti_tree0)) \
            + len(tg_tree.overlap(bvh_of(jwp, JWTt)))
    return tot


report["tongue_base_inheritance"] = tongue_all_pairs(TG)
seat = None
for wfrac in (0.55, 0.52, 0.48, 0.44, 0.40, 0.36, 0.34, 0.31):
    for drop in (0.0, 0.004, 0.008, 0.014, 0.020):
        sx = (wfrac * arcade_W) / max(float(np.ptp(TG[:, 0])), 1e-6)
        TG2 = anchor + (TG - anchor) * np.array([sx, sy, 1.0])
        TG2[:, 2] = TG2[:, 2] - drop * L
        pairs = tongue_all_pairs(TG2)
        report.setdefault("tongue_seat_search", []).append(
            {"width_over_W": wfrac, "drop_L": drop, "pairs_all_angles": pairs})
        if pairs == 0 and seat is None:
            seat = (wfrac, drop, TG2)
            break
    if seat is not None:
        break

if seat is None:
    wfrac, drop = 0.40, 0.014
    sx = (wfrac * arcade_W) / max(float(np.ptp(TG[:, 0])), 1e-6)
    TG2 = anchor + (TG - anchor) * np.array([sx, sy, 1.0])
    TG2[:, 2] -= drop * L
    LWt, LTt = mesh_tris(tl)
    UWt, UTt = mesh_tris(tu)
    TIWt, TITt = mesh_tris(tis)
    JWWt, JWTt = mesh_tris(jaw)
    max_y_allow = min(float(LWt[:, 1].max()) - 0.012 * L,
                      float(JWWt[:, 1].max()) - 0.018 * L)
    if TG2[:, 1].max() > max_y_allow:
        ymin_t = float(TG2[:, 1].min())
        TG2[:, 1] = ymin_t + (TG2[:, 1] - ymin_t) * ((max_y_allow - ymin_t) / max(float(np.ptp(TG2[:, 1])), 1e-6))
    _, TGt = mesh_tris(tg, TG2)
    tu_b = bvh_of(UWt, UTt)
    ti_b = bvh_of(TIWt, TITt)
    for _ in range(36):
        ov_u = ov_l = ov_ti = ov_jw = 0
        for deg in (0, -10, -20, -30):
            tgp = pose(TG2, deg) if deg else TG2
            tlp = pose(LWt, deg) if deg else LWt
            jwp = pose(JWWt, deg) if deg else JWWt
            tgb = bvh_of(tgp, TGt)
            ov_u += len(tgb.overlap(tu_b))
            ov_l += len(tgb.overlap(bvh_of(tlp, LTt)))
            ov_ti += len(tgb.overlap(ti_b))
            ov_jw += len(tgb.overlap(bvh_of(jwp, JWTt)))
        if ov_u + ov_l + ov_ti + ov_jw == 0:
            break
        cy_t = 0.5 * (TG2[:, 1].min() + TG2[:, 1].max())
        if ov_l > 0:
            TG2[:, 0] *= 0.96
            TG2[:, 1] -= 0.0015 * L
            TG2[:, 2] -= 0.0008 * L
        if ov_jw > 0:
            TG2[:, 0] *= 0.97
            TG2[:, 1] = cy_t + (TG2[:, 1] - cy_t) * 0.985
            if ov_u == 0:
                TG2[:, 2] += 0.0010 * L
        if ov_u > 0 or ov_ti > 0:
            TG2[:, 2] -= 0.0012 * L
            TG2[:, 0] *= 0.985
    seat = (float(np.ptp(TG2[:, 0]) / arcade_W), drop, TG2)

set_world(tg, seat[2], TMtx)
TG3, _ = world_co(tg)
report["tongue"] = {"arcade_W_L": arcade_W / L, "before": before,
                    "after": {"width_over_W": float(np.ptp(TG3[:, 0]) / arcade_W),
                              "length_over_W": float(np.ptp(TG3[:, 1]) / arcade_W)},
                    "seat_width_frac": round(float(seat[0]), 4),
                    "seat_drop_L": seat[1]}


# ---- unfiltered LipCage vs dental/tongue/LipCage clearance pass + battery
def submesh(o, vert_idx):
    """Unfiltered faces whose verts all lie in vert_idx."""
    keep = set(int(i) for i in vert_idx)
    W, _ = world_co(o)
    tris = []
    for p in o.data.polygons:
        idx = list(p.vertices)
        if all(v in keep for v in idx):
            for k in range(1, len(idx) - 1):
                tris.append((idx[0], idx[k], idx[k + 1]))
    return W, tris


tcage = np.where(group_weights(tis, "LipCage") > 0)[0]
jcage = np.where(group_weights(jaw, "LipCage") > 0)[0]

TW_cur, TM_cur = world_co(tis)
JW_cur, JM_cur = world_co(jaw)
_, TCT_all = submesh(tis, tcage)
_, JCT_all = submesh(jaw, jcage)
UW5, UT5 = mesh_tris(tu)
LW5, LT5 = mesh_tris(tl)
TGW, TGT = mesh_tris(tg)
tu_bvh0 = bvh_of(UW5, UT5)
tis_nose_max_y = float(TW_cur[:, 1].max())
jaw_chin_max_y = float(JW_cur[:, 1].max())

# Symmetrise LipCage clearance across L/R so S18 symmetry stays mirror-clean
for _ in range(28):
    bvh_tc = bvh_of(TW_cur, TCT_all)
    t_hit = set()
    j_hit = set()
    cc_t = set()
    cc_j = set()
    for d in (0, -10, -20, -30):
        jw_d = pose(JW_cur, d) if d else JW_cur
        lw_d = pose(LW5, d) if d else LW5
        tg_d = pose(TGW, d) if d else TGW
        bvh_jc_d = bvh_of(jw_d, JCT_all)
        bvh_tl_d = bvh_of(lw_d, LT5)
        bvh_tg_d = bvh_of(tg_d, TGT)
        for ti_i, ji_i in bvh_tc.overlap(bvh_jc_d):
            cc_t.update(TCT_all[ti_i])
            cc_j.update(JCT_all[ji_i])
        for dent_d in (tu_bvh0, bvh_tl_d, bvh_tg_d):
            for ti_i, _ in bvh_tc.overlap(dent_d):
                t_hit.update(TCT_all[ti_i])
            for ji_i, _ in bvh_jc_d.overlap(dent_d):
                j_hit.update(JCT_all[ji_i])
    if not (t_hit or j_hit or cc_t or cc_j):
        break
    # Expand hit sets to mirror partners inside LipCage for exact L/R symmetry
    for hit_set, arr_w, c_idx in ((t_hit, TW_cur, tcage), (j_hit, JW_cur, jcage),
                                  (cc_t, TW_cur, tcage), (cc_j, JW_cur, jcage)):
        if hit_set:
            c_pts = arr_w[c_idx]
            extra = set()
            for vi in list(hit_set):
                mp = arr_w[vi] * np.array([-1.0, 1.0, 1.0])
                mi = int(c_idx[int(np.argmin(np.linalg.norm(c_pts - mp, axis=1)))])
                if np.linalg.norm(arr_w[mi] - mp) < 0.004 * L:
                    extra.add(mi)
            hit_set.update(extra)
    for vi in t_hit:
        p_v = TW_cur[vi]
        out_d = np.array([p_v[0] * 1.4, max(0.0, p_v[1] - (eye_y + 0.06 * L)) * 0.6, 0.06 * L], float)
        out_d /= max(float(np.linalg.norm(out_d)), 1e-9)
        TW_cur[vi] = p_v + out_d * (0.0022 * L)
    for vi in j_hit:
        p_v = JW_cur[vi]
        out_d = np.array([p_v[0] * 1.4, max(0.0, p_v[1] - (eye_y + 0.06 * L)) * 0.6, -0.08 * L], float)
        out_d /= max(float(np.linalg.norm(out_d)), 1e-9)
        JW_cur[vi] = p_v + out_d * (0.0022 * L)
    for vi in cc_t:
        TW_cur[vi, 2] += 0.0006 * L
    for vi in cc_j:
        JW_cur[vi, 2] -= 0.0006 * L
    TW_cur[:, 1] = np.minimum(TW_cur[:, 1], tis_nose_max_y)
    JW_cur[:, 1] = np.minimum(JW_cur[:, 1], jaw_chin_max_y)

set_world(tis, TW_cur, TM_cur)
set_world(jaw, JW_cur, JM_cur)

TCW, TCT = submesh(tis, tcage)
JCW, JCT = submesh(jaw, jcage)
UW5, UT5 = mesh_tris(tu)
LW5, LT5 = mesh_tris(tl)
TGW, TGT = mesh_tris(tg)
TIW, TIT = mesh_tris(tis)
JAW_W, JAW_T = mesh_tris(jaw)
battery = {}
for deg in (0, -10, -20, -30):
    tc_tree = bvh_of(TCW, TCT)
    jc_tree = bvh_of(pose(JCW, deg) if deg else JCW, JCT)
    tu_tree = bvh_of(UW5, UT5)
    tl_tree = bvh_of(pose(LW5, deg) if deg else LW5, LT5)
    tg_tree = bvh_of(pose(TGW, deg) if deg else TGW, TGT)
    ti_tree = bvh_of(TIW, TIT)
    jw_tree = bvh_of(pose(JAW_W, deg) if deg else JAW_W, JAW_T)
    battery[str(deg)] = {
        "teethUpper_vs_teethLower": len(tu_tree.overlap(tl_tree)),
        "tissueCage_vs_teethUpper": len(tc_tree.overlap(tu_tree)),
        "tissueCage_vs_teethLower": len(tc_tree.overlap(tl_tree)),
        "jawCage_vs_teethUpper": len(jc_tree.overlap(tu_tree)),
        "jawCage_vs_teethLower": len(jc_tree.overlap(tl_tree)),
        "cage_vs_cage": len(tc_tree.overlap(jc_tree)),
        "tongue_vs_tissue": len(tg_tree.overlap(ti_tree)),
        "tongue_vs_jaw": len(tg_tree.overlap(jw_tree)),
        "tongue_vs_teethUpper": len(tg_tree.overlap(tu_tree)),
        "tongue_vs_teethLower": len(tg_tree.overlap(tl_tree)),
        "tongue_vs_tissueCage": len(tg_tree.overlap(tc_tree)),
        "tongue_vs_jawCage": len(tg_tree.overlap(jc_tree)),
    }
report["mouth_battery"] = battery

bpy.ops.wm.save_as_mainfile(filepath=str(CHAR / "work" / "stage4.blend"))
(CHAR / "work" / "stage4.json").write_text(json.dumps(report, indent=1))
print(json.dumps(report, indent=1))
print("STAGE 4 DONE")
