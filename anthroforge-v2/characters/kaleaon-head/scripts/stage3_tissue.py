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
import json
import sys
from collections import defaultdict
from pathlib import Path

import bpy
import numpy as np
from mathutils.kdtree import KDTree

sys.path.insert(0, str(Path(__file__).parent))
import kaleaon_fields as F
from kaleaon_io import world_co, set_world, group_weights

CHAR = Path(__file__).resolve().parent.parent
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

# rim pairs from the BASE cage (vertex indices are stable across stages)
tcage = np.where(group_weights(tis, "LipCage") > 0)[0]
jcage = np.where(group_weights(jaw, "LipCage") > 0)[0]
TP0, JP0 = TW0[tcage], JW0[jcage]
d0 = np.sqrt(((TP0[:, None, :] - JP0[None, :, :]) ** 2).sum(-1))
jmin0 = d0.argmin(axis=1)
rim_t = np.where(d0[np.arange(len(TP0)), jmin0] < 0.0005)[0]
rim_j = jmin0[rim_t]
report["rim_pairs_base"] = int(len(rim_t))
# jaw cage grading: base distance to the nearest jaw rim vert, fading cleanly to 0 at outer support row
rim_pts_j = JP0[rim_j]
dj = np.sqrt(((JP0[:, None, :] - rim_pts_j[None, :, :]) ** 2).sum(-1)).min(axis=1)
grade_j = np.exp(-((dj / (0.016 * L)) ** 2)) * (1.0 - F.sstep(dj, 0.025 * L, 0.042 * L))

# ---- margin separation pass (v5's own construction discipline:
# the two margin strips keep >= 0.0035 clearance; the cage blend can
# shear jaw margins across the tuck gap - measured 33 crossings on the
# undeformed base with this counter, concentrated at the commissure
# poles). Jaw margins dive away from the tissue margins, capped steps.
from mathutils import Vector as _V
from mathutils.bvhtree import BVHTree as _BVH


def margin_faces(o, cage_idx, rim_set):
    keep = set(int(i) for i in cage_idx)
    tris = []
    for p in o.data.polygons:
        idx = list(p.vertices)
        if all(v in keep for v in idx) and not all(v in rim_set for v in idx):
            for k in range(1, len(idx) - 1):
                tris.append((idx[0], idx[k], idx[k + 1]))
    return tris


def margin_crossings():
    TWx, _ = world_co(tis)
    JWx, _ = world_co(jaw)
    rim_t_set = set(int(tcage[i]) for i in rim_t)
    rim_j_set = set(int(jcage[i]) for i in rim_j)
    TT = margin_faces(tis, tcage, rim_t_set)
    JT = margin_faces(jaw, jcage, rim_j_set)
    ta = _BVH.FromPolygons([_V(v) for v in TWx], TT, all_triangles=True)
    tb = _BVH.FromPolygons([_V(v) for v in JWx], JT, all_triangles=True)
    return len(ta.overlap(tb))




def separation_pass(rounds=8):  # TRIED, NOT SHIPPED - see KALEAON_HEAD_BUILD.md (both this and a vertex-distance version failed to reduce crossings; reverted)
    """Signed-distance pass: jaw margin verts are placed >= 0.0035
    from the tissue margin SURFACE (BVH nearest triangle + normal),
    on the side the majority of them already occupy. (A vertex-to-
    vertex version of this pass measured no improvement - crossings
    are triangle-level, so the correction has to be too.)"""
    rim_j_set = set(int(jcage[i]) for i in rim_j)
    rim_t_set = set(int(tcage[i]) for i in rim_t)
    movers = np.array([int(jcage[i]) for i in range(len(jcage))
                       if int(jcage[i]) not in rim_j_set])
    TWx, _ = world_co(tis)
    TT = margin_faces(tis, tcage, rim_t_set)
    tree = _BVH.FromPolygons([_V(v) for v in TWx], TT, all_triangles=True)
    JWx, JMx = world_co(jaw)
    # reference side from the current (pre-pass) configuration
    signs = []
    for vi in movers:
        hit = tree.find_nearest(_V(JWx[vi]))
        if hit and hit[3] > 0.002:
            signs.append(float(np.sign(np.dot(
                JWx[vi] - np.array(hit[0]), np.array(hit[1])))))
    S = 1.0 if np.median(signs) >= 0 else -1.0
    for _ in range(rounds):
        JWx, JMx = world_co(jaw)
        moved = 0
        for vi in movers:
            hit = tree.find_nearest(_V(JWx[vi]))
            if not hit:
                continue
            loc = np.array(hit[0])
            nrm = np.array(hit[1])
            sd = S * float(np.dot(JWx[vi] - loc, nrm))
            if sd < 0.0035:
                step = min(0.0035 - sd, 0.004)
                JWx[vi] = JWx[vi] + S * step * nrm
                moved += 1
        set_world(jaw, JWx, JMx)
        if not moved:
            break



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
report["jaw_cage_blend"] = {
    "rim_grade_1.0_count": int((grade_j > 0.999).sum()),
    "cage_verts": int(len(jcage))}

report["margin_crossings_after_blend"] = margin_crossings()

# ---- smile-line path
TW2, _ = world_co(tis)
JW2, _ = world_co(jaw)
TP, JP = TW2[tcage], JW2[jcage]
d = np.sqrt(((TP[:, None, :] - JP[None, :, :]) ** 2).sum(-1))
pair_d = d[rim_t, rim_j]
report["smile"] = {"rim_gap_before_max": float(pair_d.max()),
                   "rim_gap_before_mean": float(pair_d.mean())}


def smile_dz(x):
    return 0.010 * L * F.sstep(np.abs(x), 0.10 * L, 0.2285 * L) ** 2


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
    mid = 0.5 * (TP[i] + JP[j])
    TPn[i] = mid
    JPn[j] = mid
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
TW4, _ = world_co(tis)
JW4, _ = world_co(jaw)
d2 = np.sqrt(((TW4[tcage][:, None, :] - JW4[jcage][None, :, :]) ** 2).sum(-1))
report["smile"]["rim_gap_after_max"] = float(
    d2[rim_t, rim_j].max())
report["smile"]["max_lift_L"] = 0.010
report["margin_crossings_final"] = margin_crossings()


# ---- fold stats, split exterior / cage-zone
def fold_stats(o, cage_idx):
    W5, _ = world_co(o)
    cage_set = set(int(i) for i in cage_idx)
    tris, cage_face = [], []
    for p in o.data.polygons:
        idx = list(p.vertices)
        for k in range(1, len(idx) - 1):
            t = (idx[0], idx[k], idx[k + 1])
            tris.append(t)
            cage_face.append(all(v in cage_set for v in t))
    tris = np.array(tris)
    cage_face = np.array(cage_face)
    A, B, C = W5[tris[:, 0]], W5[tris[:, 1]], W5[tris[:, 2]]
    n = np.cross(B - A, C - A)
    ln = np.linalg.norm(n, axis=1)
    n = n / np.maximum(ln, 1e-12)[:, None]
    edge_faces = defaultdict(list)
    for fi, t in enumerate(tris):
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            edge_faces[(min(a, b), max(a, b))].append(fi)
    ext_dots, cage_dots = [], []
    for fs in edge_faces.values():
        if len(fs) == 2 and ln[fs[0]] > 1e-10 and ln[fs[1]] > 1e-10:
            dot = float(n[fs[0]] @ n[fs[1]])
            (cage_dots if (cage_face[fs[0]] or cage_face[fs[1]])
             else ext_dots).append(dot)
    ext_dots = np.array(ext_dots)
    cage_dots = np.array(cage_dots)
    return {"exterior_pairs": len(ext_dots),
            "exterior_min_dot": float(ext_dots.min()) if len(ext_dots) else None,
            "exterior_below_0.01": int((ext_dots < 0.01).sum()),
            "cage_pairs": len(cage_dots),
            "cage_below_0.01": int((cage_dots < 0.01).sum())}


report["fold"] = {"TissueHead": fold_stats(tis, tcage),
                  "Jaw": fold_stats(jaw, jcage)}

bpy.ops.wm.save_as_mainfile(filepath=str(CHAR / "work" / "stage3.blend"))
(CHAR / "work" / "stage3.json").write_text(json.dumps(report, indent=1))
print(json.dumps(report, indent=1))
print("STAGE 3 DONE")
