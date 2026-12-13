#!/usr/bin/env python3
"""Kaleaon head Phase 2 - Stage 3: tissue + jaw (spec S8.3).

Full builder tissue stack + whisker pads on TissueHead; jaw set +
chin mass on Jaw. THE LIP LINE IS ONE STRUCTURE: the v5 cage's rim is
shared by both shells, but the tissue and jaw field stacks move it
differently (measured tear up to 0.034 L at the front rim:
MuzzleLength -25 retracts the upper lip, JawLength 0 leaves the lower
lip behind). The jaw's cage verts are therefore recomputed as a blend
from their BASE positions - rim rows take the tissue transform
verbatim (the same composition the tissue cage received, pads
included, so coincident base pairs land coincident), grading to the
jaw-field position across the strip by base distance to the rim.
Then the smile-line path is shaped into the cage (rim pairs at their
midpoint + path lift, margins graded - the v5 cage's convention).

Fold reporting is split: the cage strip's tucked margins double back
on themselves BY DESIGN (the v5 base itself carries 244/227 adjacent
pairs below 0.01 inside that structure, 0 nonmanifold, 0 inconsistent)
- the fold gate is therefore reported for the EXTERIOR surface (pairs
involving no cage face) with the cage-zone counts alongside.

    blender -b --threads 2 --python stage3_tissue.py
In:  work/stage2.blend
Out: work/stage3.blend + work/stage3.json
"""
from collections import defaultdict
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils.kdtree import KDTree

sys.path.insert(0, str(Path(__file__).parent))
import kaleaon_fields as F
from kaleaon_io import fold_stats, group_weights, set_world, world_co

CHAR = Path(__file__).resolve().parents[1]
V = {k: float(v) for k, v in json.loads(
    (CHAR / "scripts" / "kaleaon_vector.json").read_text()).items()
    if isinstance(v, (int, float))}

bpy.ops.wm.open_mainfile(filepath=str(CHAR / "work" / "stage2.blend"))
objs = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
tis, jaw = objs["TissueHead"], objs["Jaw"]

TW0, TM = world_co(tis)
JW0, JM = world_co(jaw)
EL, _ = world_co(objs["Eyeball_L"])
ER, _ = world_co(objs["Eyeball_R"])
TU, _ = world_co(objs["TeethUpper"])
LM = F.landmarks(TW0, EL, ER, np.array(jaw.matrix_world)[:3, 3], TU)
L = LM["L"]
report = {}

# rim pairs from the BASE v6 cage (micro-slit ~0.4-0.7 mm across shared lip rim)
tcage = np.where(group_weights(tis, "LipCage") > 0)[0]
jcage = np.where(group_weights(jaw, "LipCage") > 0)[0]
TP0, JP0 = TW0[tcage], JW0[jcage]
d0 = np.sqrt(((TP0[:, None, :] - JP0[None, :, :]) ** 2).sum(-1))
jmin0 = d0.argmin(axis=1)
rim_t = np.where(d0[np.arange(len(TP0)), jmin0] < 0.0012 * L)[0]
rim_j = jmin0[rim_t]
report["rim_pairs_base"] = int(len(rim_t))
# jaw cage grading: base distance to the nearest jaw rim vert, fading cleanly to 0 at outer support row
rim_pts_j = JP0[rim_j]
dj = np.sqrt(((JP0[:, None, :] - rim_pts_j[None, :, :]) ** 2).sum(-1)).min(axis=1)
grade_j = np.exp(-((dj / (0.016 * L)) ** 2)) * (1.0 - F.sstep(dj, 0.025 * L, 0.042 * L))

from mathutils import Vector as _V
from mathutils.bvhtree import BVHTree as _BVH


def all_cage_faces(o, cage_idx):
    keep = set(int(i) for i in cage_idx)
    tris = []
    for p in o.data.polygons:
        idx = list(p.vertices)
        if all(v in keep for v in idx):
            for k in range(1, len(idx) - 1):
                tris.append((idx[0], idx[k], idx[k + 1]))
    return tris


def margin_crossings():
    """Unfiltered LipCage vs LipCage BVH triangle overlap count."""
    TWx, _ = world_co(tis)
    JWx, _ = world_co(jaw)
    TT = all_cage_faces(tis, tcage)
    JT = all_cage_faces(jaw, jcage)
    ta = _BVH.FromPolygons([_V(v) for v in TWx], TT, all_triangles=True)
    tb = _BVH.FromPolygons([_V(v) for v in JWx], JT, all_triangles=True)
    return len(ta.overlap(tb))


def enforce_cage_halfspace():
    TWx, TMx = world_co(tis)
    JWx, JMx = world_co(jaw)
    rim_t_verts = tcage[rim_t]
    rim_j_verts = jcage[rim_j]
    rim_t_set = set(int(i) for i in rim_t_verts)
    rim_j_set = set(int(i) for i in rim_j_verts)
    for k_p in range(len(rim_t_verts)):
        ti_v, ji_v = int(rim_t_verts[k_p]), int(rim_j_verts[k_p])
        mid_z = 0.5 * (TWx[ti_v, 2] + JWx[ji_v, 2])
        if TWx[ti_v, 2] - JWx[ji_v, 2] < 0.00055 * L:
            TWx[ti_v, 2] = mid_z + 0.00030 * L
            JWx[ji_v, 2] = mid_z - 0.00030 * L
    rt_pts = TWx[rim_t_verts]
    rj_pts = JWx[rim_j_verts]
    for idx_c in tcage:
        vi = int(idx_c)
        if vi in rim_t_set:
            continue
        kp = int(np.argmin(np.linalg.norm(rt_pts - TWx[vi], axis=1)))
        z_floor = rt_pts[kp, 2] + 0.0020 * L
        if TWx[vi, 2] < z_floor:
            TWx[vi, 2] = z_floor
    for idx_c in jcage:
        vi = int(idx_c)
        if vi in rim_j_set:
            continue
        kp = int(np.argmin(np.linalg.norm(rj_pts - JWx[vi], axis=1)))
        z_ceil = rj_pts[kp, 2] - 0.0020 * L
        if JWx[vi, 2] > z_ceil:
            JWx[vi, 2] = z_ceil
    set_world(tis, TWx, TMx)
    set_world(jaw, JWx, JMx)

report["margin_crossings_base"] = margin_crossings()

# ---- tissue: full stack + whisker pads
W = F.tissue_fields(TW0.copy(), V, LM)
W = F.whisker_pads(W, LM)
set_world(tis, W, TM)

# ---- jaw: jaw set + chin mass
W = F.jaw_fields(JW0.copy(), V, LM)
chin_w = group_weights(jaw, "Chin")
ant = F.sstep(W[:, 1], 0.05 * L, 0.30 * L)
W[:, 2] = W[:, 2] - 0.010 * L * chin_w * ant
W[:, 1] = W[:, 1] + 0.003 * L * chin_w * ant
report["chin_mass"] = {"group_verts": int((chin_w > 0).sum()),
                       "max_drop_L": 0.010}
# ---- jaw cage: blend toward the tissue transform (lip line unity)
JC_tissue = F.whisker_pads(F.tissue_fields(JW0[jcage].copy(), V, LM), LM)
W[jcage] = grade_j[:, None] * JC_tissue + (1.0 - grade_j)[:, None] * W[jcage]
set_world(jaw, W, JM)
enforce_cage_halfspace()
report["jaw_cage_blend"] = {
    "rim_grade_1.0_count": int((grade_j > 0.999).sum()),
    "cage_verts": int(len(jcage))}

report["margin_crossings_after_blend"] = margin_crossings()

# ---- smile-line path (preserving v6 micro-slit separation)
TW2, _ = world_co(tis)
JW2, _ = world_co(jaw)
TP, JP = TW2[tcage], JW2[jcage]
d = np.sqrt(((TP[:, None, :] - JP[None, :, :]) ** 2).sum(-1))
pair_d = d[rim_t, rim_j]
report["smile"] = {"rim_gap_before_max": float(pair_d.max()),
                   "rim_gap_before_mean": float(pair_d.mean())}


def smile_dz(x):
    return 0.010 * L * F.sstep(np.abs(x), 0.08 * L, 0.165 * L) ** 2


def unfold_exterior(W_in, o, cage_idx, pin_idx, target_dot=0.06, max_iters=80):
    tris = np.array([(p.vertices[0], p.vertices[k], p.vertices[k + 1])
                     for p in o.data.polygons
                     for k in range(1, len(p.vertices) - 1)], dtype=np.int64)
    cset = set(int(i) for i in cage_idx)
    cface = [all(int(v) in cset for v in t) for t in tris]
    ef = defaultdict(list)
    for fi, (a, b, c) in enumerate(tris):
        for u, v in ((a, b), (b, c), (c, a)):
            ef[(min(int(u), int(v)), max(int(u), int(v)))].append(fi)
    bnd = {v for e, fs in ef.items() if len(fs) != 2 for v in e}
    pins = bnd | set(int(i) for i in pin_idx)
    for ax in range(3):
        pins.add(int(np.argmax(W_in[:, ax])))
        pins.add(int(np.argmin(W_in[:, ax])))
    e0_l, e1_l = [], []
    v2e = defaultdict(list)
    for fs in ef.values():
        if len(fs) == 2 and not (cface[fs[0]] or cface[fs[1]]):
            ei = len(e0_l)
            t0, t1 = tris[fs[0]], tris[fs[1]]
            e0_l.append(t0)
            e1_l.append(t1)
            for v in (int(t0[0]), int(t0[1]), int(t0[2]), int(t1[0]), int(t1[1]), int(t1[2])):
                if not v2e[v] or v2e[v][-1] != ei:
                    v2e[v].append(ei)
    if not e0_l:
        return W_in
    E0 = np.array(e0_l, dtype=np.int64)
    E1 = np.array(e1_l, dtype=np.int64)
    v2e_a = {v: np.array(es, dtype=np.int64) for v, es in v2e.items()}

    def _dots(P, idx=None):
        a0 = E0 if idx is None else E0[idx]
        a1 = E1 if idx is None else E1[idx]
        n0 = np.cross(P[a0[:, 1]] - P[a0[:, 0]], P[a0[:, 2]] - P[a0[:, 0]])
        n1 = np.cross(P[a1[:, 1]] - P[a1[:, 0]], P[a1[:, 2]] - P[a1[:, 0]])
        l0 = np.linalg.norm(n0, axis=1)
        l1 = np.linalg.norm(n1, axis=1)
        ok = (l0 > 1e-11) & (l1 > 1e-11)
        return np.where(ok, np.einsum("ij,ij->i", n0, n1) / np.where(ok, l0 * l1, 1.0), -1.0)

    W_out = W_in.copy()
    if float(_dots(W_out).min()) >= target_dot:
        return W_out
    kd = KDTree(len(W_out))
    for i, p in enumerate(W_out):
        kd.insert(p, i)
    kd.balance()
    mirror = {}
    for i, p in enumerate(W_out):
        _, mv, d_m = kd.find(_V((-p[0], p[1], p[2])))
        if d_m < 5e-3:
            mirror[i] = mv
    margin_t = target_dot + 0.06
    eps = 1e-5
    for _ in range(max_iters):
        ds = _dots(W_out)
        if float(ds.min()) >= target_dot:
            break
        bad_ei = np.where(ds < target_dot)[0]
        bad = set(int(x) for x in E0[bad_ei].ravel()) | set(int(x) for x in E1[bad_ei].ravel())
        cand = bad - pins
        for v in list(cand):
            if v in mirror and mirror[v] not in pins:
                cand.add(mirror[v])
        if not cand:
            break

        def _vloss(vi, pos):
            old = W_out[vi].copy()
            W_out[vi] = pos
            d_loc = _dots(W_out, v2e_a[vi])
            W_out[vi] = old
            pen = np.maximum(0.0, margin_t - d_loc)
            return float(np.dot(pen, pen) + 10.0 * np.sum(d_loc <= -0.999999))

        grad = {}
        for v in cand:
            if v not in v2e_a:
                continue
            gv = np.zeros(3)
            for ax in range(3):
                st = np.zeros(3)
                st[ax] = eps
                gv[ax] = (_vloss(v, W_out[v] + st) - _vloss(v, W_out[v] - st)) / (2 * eps)
            gn = float(np.linalg.norm(gv))
            if gn > 1e-9:
                grad[v] = gv / gn * min(0.0006, 0.00025 * gn)
        for v, dv in grad.items():
            W_out[v] -= dv
        done = set()
        for v in list(grad):
            if v in done:
                continue
            mv = mirror.get(v, v)
            if mv == v:
                if abs(W_out[v][0]) < 1e-5:
                    W_out[v][0] = 0.0
                done.add(v)
            elif mv not in pins:
                m = 0.5 * (W_out[v] + np.array([-W_out[mv][0], W_out[mv][1], W_out[mv][2]])) if mv in grad else W_out[v]
                W_out[v] = m
                W_out[mv] = np.array([-m[0], m[1], m[2]])
                done.add(v)
                done.add(mv)
    return W_out


TPn, JPn = TP.copy(), JP.copy()
for k in range(len(rim_t)):
    i, j = rim_t[k], rim_j[k]
    half_slit = max(0.5 * float(TP[i, 2] - JP[j, 2]), 0.00030 * L)
    mid = 0.5 * (TP[i] + JP[j])
    TPn[i] = mid + np.array([0.0, 0.0, half_slit])
    JPn[j] = mid - np.array([0.0, 0.0, half_slit])
rim_pts = TPn[rim_t]
for Pn in (TPn, JPn):
    dd = np.sqrt(((Pn[:, None, :] - rim_pts[None, :, :]) ** 2).sum(-1)).min(axis=1)
    grade = 1.0 - F.sstep(dd, 0.004 * L, 0.038 * L)
    Pn[:, 2] = Pn[:, 2] + smile_dz(Pn[:, 0]) * grade
TW3, JW3 = TW2.copy(), JW2.copy()
TW3[tcage] = TPn
JW3[jcage] = JPn
TW3 = unfold_exterior(TW3, tis, tcage, [tcage[i] for i in rim_t], target_dot=0.06)
JW3 = unfold_exterior(JW3, jaw, jcage, [jcage[j] for j in rim_j], target_dot=0.06)
set_world(tis, TW3, TM)
set_world(jaw, JW3, JM)
enforce_cage_halfspace()
TW4, _ = world_co(tis)
JW4, _ = world_co(jaw)
d2 = np.sqrt(((TW4[tcage][:, None, :] - JW4[jcage][None, :, :]) ** 2).sum(-1))
report["smile"]["rim_gap_after_max"] = float(
    d2[rim_t, rim_j].max())
report["smile"]["max_lift_L"] = 0.010
report["margin_crossings_final"] = margin_crossings()


# ---- fold stats, split exterior / cage-zone
report["fold"] = {"TissueHead": fold_stats(tis, tcage),
                  "Jaw": fold_stats(jaw, jcage)}

bpy.ops.wm.save_as_mainfile(filepath=str(CHAR / "work" / "stage3.blend"))
(CHAR / "work" / "stage3.json").write_text(json.dumps(report, indent=1))
print(json.dumps(report, indent=1))
print("STAGE 3 DONE")
