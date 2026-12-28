#!/usr/bin/env python3
"""Kaleaon head Phase 2 - Stage 5: eyes + nose (spec S8.5).

EyeSize/EyeSpacing (builder machinery, side from position) + the
OrbitHeight assembly shift (the band field's peak delta, applied to
the assemblies as a pure z shift - skull/muscles/tissue took the same
field as a band in stages 2/3). Lid rest coverage measured before and
after by anterior projection. Nose: carried to the deformed muzzle by
the material-point seat delta (builder's ear method; base tissue read
from the stage-2 checkpoint), then the builder's NoseSize scale.

    blender -b --threads 2 --python stage5_eyes.py
In:  work/stage4.blend (+ stage2.blend for base tissue)
Out: work/stage5.blend + work/stage5.json
"""
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import kaleaon_fields as F
from kaleaon_io import group_weights, set_world, world_co

CHAR = Path(__file__).resolve().parent.parent
V = {k: float(v) for k, v in json.loads(
    (CHAR / "scripts" / "kaleaon_vector.json").read_text()).items()
    if isinstance(v, (int, float))}
AUD = json.loads((CHAR / "work" / "audit.json").read_text())
L = AUD["landmarks"]["L"]

bpy.ops.wm.open_mainfile(filepath=str(CHAR / "work" / "stage4.blend"))
objs = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
report = {}

# base tissue (for the nose & orbital seat delta) from the stage-2 checkpoint
with bpy.data.libraries.load(str(CHAR / "work" / "stage2.blend")) as (src, dst):
    dst.objects = ["TissueHead"]
base_tissue_obj = dst.objects[0]
TW_base, _ = world_co(base_tissue_obj)
bpy.data.objects.remove(base_tissue_obj, do_unlink=True)
TW_cur, TM_cur = world_co(objs["TissueHead"])


def lid_coverage(s):
    IR, _ = world_co(objs[f"Iris_{s}"])
    LD, _ = world_co(objs[f"Eyelid_{s}"])
    cov = 0
    for p in IR:
        d2 = (LD[:, 0] - p[0]) ** 2 + (LD[:, 2] - p[2]) ** 2
        j = int(np.argmin(d2))
        if d2[j] < (0.015 * L) ** 2 and LD[j, 1] > p[1] - 0.005 * L:
            cov += 1
    return cov / len(IR)


report["lid_coverage_before"] = {s: lid_coverage(s) for s in ("L", "R")}

# ---- eyes
eye_c = {}
for s in ("L", "R"):
    W0, _ = world_co(objs[f"Eyeball_{s}"])
    eye_c[s] = W0.mean(axis=0)
LM = {"L": L, "orbit_height_base": AUD["landmarks"]["orbit_height_L"]}
d_oh = F.orbit_height_delta(V, LM)
report["orbit_height_delta_L"] = float(d_oh)
d_eye = (V["EyeSpacing"] / 100.0) * 0.08 / 2.0 * L
f_eye = F.ratio_factor(0.15, 0.10, V["EyeSize"])
eye_fwd_val = V.get("EyeForwardness", 0.0)
TW_socket = TW_cur.copy()
eye_r0 = {}
eye_c_new = {}
for s in ("L", "R"):
    eb_w0, _ = world_co(objs[f"Eyeball_{s}"])
    r0 = float(np.linalg.norm(eb_w0 - eye_c[s], axis=1).max())
    eye_r0[s] = r0
    c_cur = eye_c[s].copy()
    c_cur[2] += d_oh
    c = c_cur.copy()
    side = 1.0 if eye_c[s][0] >= 0 else -1.0
    c[0] += side * d_eye
    eye_c_new[s] = c
    yaw_a = math.radians(-side * 0.05 * eye_fwd_val)
    cy_, sy_ = math.cos(yaw_a), math.sin(yaw_a)
    Rz = np.array([[cy_, -sy_, 0.0], [sy_, cy_, 0.0], [0.0, 0.0, 1.0]])

    d_orig = np.linalg.norm(TW_base - eye_c[s], axis=1)
    same_hemi = F.sstep(TW_base[:, 0] * side, 0.015 * L, 0.045 * L)
    w_seat = (1.0 - F.sstep(d_orig, 1.22 * r0, 1.90 * r0)) * same_hemi
    P_seat = c + ((TW_base - eye_c[s]) * f_eye) @ Rz.T
    TW_socket = (1.0 - w_seat)[:, None] * TW_socket + w_seat[:, None] * P_seat

    for part in ("Eyeball", "Iris", "Pupil", "Eyelid", "LidMargin"):
        o = objs[f"{part}_{s}"]
        W2, M2 = world_co(o)
        W2 = c + ((W2 - eye_c[s]) * f_eye) @ Rz.T
        set_world(o, W2, M2)

from collections import defaultdict as _dd
tis_obj = objs["TissueHead"]
lip_s = set(int(i) for i in np.where(group_weights(tis_obj, "LipCage") > 0)[0])
neck_s = set(int(i) for i in np.where(group_weights(tis_obj, "NeckSocket") > 0)[0])
tris_l, adj_v, ecnt_v = [], _dd(set), _dd(int)
for p in tis_obj.data.polygons:
    iv = list(p.vertices)
    for k in range(len(iv)):
        a, b = iv[k], iv[(k + 1) % len(iv)]
        adj_v[a].add(b)
        adj_v[b].add(a)
        ecnt_v[(min(a, b), max(a, b))] += 1
    for k in range(1, len(iv) - 1):
        tris_l.append((iv[0], iv[k], iv[k + 1]))
bnd_s = {v for (a, b), c_ in ecnt_v.items() if c_ == 1 for v in (a, b)}
lock_s = lip_s | neck_s | bnd_s
tris_a = np.array(tris_l)
efaces = _dd(list)
for fi, t in enumerate(tris_a):
    for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
        efaces[(min(a, b), max(a, b))].append(fi)
for _ in range(8):
    A_, B_, C_ = TW_socket[tris_a[:, 0]], TW_socket[tris_a[:, 1]], TW_socket[tris_a[:, 2]]
    n_ = np.cross(B_ - A_, C_ - A_)
    n_ /= np.maximum(np.linalg.norm(n_, axis=1, keepdims=True), 1e-12)
    bad_v = set()
    for (a, b), fl in efaces.items():
        if len(fl) == 2 and (a not in lip_s or b not in lip_s):
            if float(n_[fl[0]] @ n_[fl[1]]) < 0.12:
                for v_ in (*tris_a[fl[0]], *tris_a[fl[1]]):
                    if int(v_) not in lock_s:
                        bad_v.add(int(v_))
    if not bad_v:
        break
    W_next = TW_socket.copy()
    for v_ in bad_v:
        nbs = list(adj_v[v_])
        if nbs:
            W_next[v_] = 0.55 * TW_socket[v_] + 0.45 * TW_socket[nbs].mean(axis=0)
    TW_socket = W_next

for s in ("L", "R"):
    r_new = eye_r0[s] * f_eye
    c_new = eye_c_new[s]
    dv = TW_socket - c_new
    dn = np.linalg.norm(dv, axis=1)
    min_dn = float(dn.min())
    if min_dn < r_new * 1.005:
        need = (r_new * 1.010 - min_dn)
        w_push = 1.0 - F.sstep(dn, r_new * 0.98, r_new * 1.15)
        unit_v = dv / np.maximum(dn[:, None], 1e-6)
        TW_socket = TW_socket + unit_v * (need * w_push)[:, None]

set_world(objs["TissueHead"], TW_socket, TM_cur)
TW_cur = TW_socket
report["eye"] = {"spacing_delta_per_side_L": float(d_eye),
                 "size_factor": float(f_eye)}
report["lid_coverage_after"] = {s: lid_coverage(s) for s in ("L", "R")}

# closure budget: upper margin lowest point vs lower margin highest
for s in ("L", "R"):
    MG, _ = world_co(objs[f"LidMargin_{s}"])
    IR, _ = world_co(objs[f"Iris_{s}"])
    cx = IR[:, 0].mean()
    near = MG[np.abs(MG[:, 0] - cx) < 0.35 * np.ptp(IR[:, 0])]
    upper = near[near[:, 2] > IR[:, 2].mean()]
    lower = near[near[:, 2] <= IR[:, 2].mean()]
    report.setdefault("closure", {})[s] = {
        "upper_margin_min_z": float(upper[:, 2].min()) if len(upper) else None,
        "lower_margin_max_z": float(lower[:, 2].max()) if len(lower) else None,
        "gap_to_close_L": (float(upper[:, 2].min() - lower[:, 2].max())
                           if len(upper) and len(lower) else None),
        "iris_diameter_L": float(np.ptp(IR[:, 2])),
    }

# ---- nose: NoseSeat delta + StopAngle pitch + builder scale
nose = objs["NoseLeather"]
NW, NM = world_co(nose)
nc = NW.mean(axis=0)
ns_w = group_weights(objs["TissueHead"], "NoseSeat")
ns_idx = np.where(ns_w > 0.1)[0]
if len(ns_idx) >= 4:
    seat_delta = (TW_cur[ns_idx] - TW_base[ns_idx]).mean(axis=0)
else:
    idx0 = int(np.argmin(np.linalg.norm(TW_base - nc, axis=1)))
    seat_delta = TW_cur[idx0] - TW_base[idx0]
NW = NW + seat_delta
nc = NW.mean(axis=0)
pitch_n = math.radians(-0.0625 * V["StopAngle"])
ca_n, sa_n = math.cos(pitch_n), math.sin(pitch_n)
rel_n = NW - nc
ry_n, rz_n = rel_n[:, 1].copy(), rel_n[:, 2].copy()
rel_n[:, 1] = ry_n * ca_n - rz_n * sa_n
rel_n[:, 2] = ry_n * sa_n + rz_n * ca_n
f = F.ratio_factor(0.55, 0.30, V["NoseSize"])
NW = nc + rel_n * np.array([f, 1.0 + (f - 1.0) * 0.5,
                            1.0 + (f - 1.0) * 0.5])
set_world(nose, NW, NM)
report["nose"] = {"seat_delta": np.round(seat_delta, 4).tolist(),
                  "size_factor": float(f)}

# Unfold any eye-socket exterior creases introduced by orbital re-seating
if str(CHAR.parent) not in sys.path:
    sys.path.insert(0, str(CHAR.parent))
from common.unfold import unfold_exterior_object  # noqa: E402
_tis_s5 = objs["TissueHead"]
_tW_s5, _tM_s5 = world_co(_tis_s5)
_tW_s5 = unfold_exterior_object(_tW_s5, _tis_s5, target_dot=0.06, max_iters=160)
set_world(_tis_s5, _tW_s5, _tM_s5)

bpy.ops.wm.save_as_mainfile(filepath=str(CHAR / "work" / "stage5.blend"))
(CHAR / "work" / "stage5.json").write_text(json.dumps(report, indent=1))
print(json.dumps(report, indent=1))
print("STAGE 5 DONE")
