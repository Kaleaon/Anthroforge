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
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
_CHARS = str(Path(__file__).resolve().parents[2])
_V2 = str(Path(__file__).resolve().parents[3])
for _p in (_CHARS, _V2):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import kaleaon_fields as F
from common.unfold import unfold_exterior_object  # noqa: E402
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
TW3 = unfold_exterior_object(
    TW3,
    tis,
    cage_idx=tcage,
    pin_idx=[tcage[i] for i in rim_t],
    target_dot=0.06,
    step_scale=0.00025,
    fallback_pass=False,
    skip_degenerate=False,
)
JW3 = unfold_exterior_object(
    JW3,
    jaw,
    cage_idx=jcage,
    pin_idx=[jcage[j] for j in rim_j],
    target_dot=0.06,
    step_scale=0.00025,
    fallback_pass=False,
    skip_degenerate=False,
)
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
