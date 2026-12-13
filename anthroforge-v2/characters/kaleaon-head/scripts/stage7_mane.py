#!/usr/bin/env python3
"""Kaleaon head Phase 2 - Stage 7: mane shell + tufts (spec S8.7).

NEW authored geometry. The mane is a sculpted shell: the deformed
tissue surface inside a mane zone (everything but the face, with a
temple clearance corridor carved out for the future glasses) is
displaced outward along a smooth star-shaped radial + lateral profile -
fullest at cheek level (S12: max width 1.02 +- 0.05 L at ~0.60 of head
height), tapered at the crown (S13: <= 0.80 x S12), burying all 285
vertices of Ear_L and Ear_R within the 0.005 peek tolerance (S14), with
displacement weights faded strictly to zero at the ManeShell cut rim
before face culling (cliffs < 0.02 L, zero inverted edges). Cheek tufts
and the chin tuft are separate smaller shells from cheek/jaw patches
(standards v2: distinct masses, not part of the mane shell). The
underside stays open for the later groom + braid root (spec S6).

    blender -b --threads 2 --python stage7_mane.py
In:  work/stage6.blend
Out: work/stage7.blend + work/stage7.json
"""
import heapq
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

sys.path.insert(0, str(Path(__file__).parent))
import kaleaon_fields as F
from kaleaon_io import group_weights, world_co

CHAR = Path(__file__).resolve().parent.parent
bpy.ops.wm.open_mainfile(filepath=str(CHAR / "work" / "stage6.blend"))
objs = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
tis, jaw = objs["TissueHead"], objs["Jaw"]
TW_raw, _ = world_co(tis)
L = float(TW_raw[:, 1].max() - TW_raw[:, 1].min())
TU_w, _ = world_co(objs["TeethUpper"])
pal_z = float(TU_w[TU_w[:, 1] > 0.18][:, 2].max())
eye_c = {}
for s in ("L", "R"):
    W0, _ = world_co(objs[f"Eyeball_{s}"])
    eye_c[s] = W0.mean(axis=0)
eye_sym = 0.5 * (eye_c["L"] + eye_c["R"] * np.array([-1.0, 1.0, 1.0]))
eye_c["L"] = eye_sym.copy()
eye_c["R"] = eye_sym * np.array([-1.0, 1.0, 1.0])
eye_y = float(eye_sym[1])
eye_z = float(eye_sym[2])
top_z = float(TW_raw[:, 2].max())
H_abs = top_z - pal_z
report = {"L": L, "pal_z": pal_z, "top_z": top_z, "H_abs": H_abs}

tcage_set = set(int(i) for i in np.where(group_weights(tis, "LipCage") > 0)[0])

ear_base = {}
for s in ("L", "R"):
    EW, _ = world_co(objs[f"Ear_{s}"])
    d = np.sqrt(((EW[:, None, :] - TW_raw[None, :, :]) ** 2).sum(-1)).min(axis=1)
    ear_base[s] = EW[d < np.percentile(d, 25)].mean(axis=0)
eb_sym = 0.5 * (ear_base["L"] + ear_base["R"] * np.array([-1.0, 1.0, 1.0]))
ear_base["L"] = eb_sym.copy()
ear_base["R"] = eb_sym * np.array([-1.0, 1.0, 1.0])

# ---- Strip the 1-ring inward-rolled ear-socket collar and cap the outer convex skull ring
raw_tris = [(p.vertices[0], p.vertices[k], p.vertices[k + 1])
            for p in tis.data.polygons
            for k in range(1, len(p.vertices) - 1)]
ecnt0 = Counter()
for a, b, c in raw_tris:
    for u, v in ((a, b), (b, c), (c, a)):
        ecnt0[(min(u, v), max(u, v))] += 1
bnd_next0 = {u: v for a, b, c in raw_tris
             for u, v in ((a, b), (b, c), (c, a))
             if ecnt0[(min(u, v), max(u, v))] == 1}
seen0, loops0 = set(), []
for s0 in sorted(bnd_next0):
    if s0 in seen0:
        continue
    lp, cur = [], s0
    while cur not in seen0:
        seen0.add(cur)
        lp.append(cur)
        cur = bnd_next0[cur]
    loops0.append(lp)
ear_collar_verts = {v for lp in loops0 if len(lp) == 32 for v in lp}
clean_tris = [t for t in raw_tris
              if not (t[0] in ear_collar_verts or t[1] in ear_collar_verts
                      or t[2] in ear_collar_verts)]

ecnt1, edir1 = Counter(), {}
for a, b, c in clean_tris:
    for u, v in ((a, b), (b, c), (c, a)):
        ecnt1[(min(u, v), max(u, v))] += 1
        edir1[(u, v)] = 1
bnd_next1 = {u: v for (u, v) in edir1 if ecnt1[(min(u, v), max(u, v))] == 1}
seen1, loops1 = set(), []
for s0 in sorted(bnd_next1):
    if s0 in seen1:
        continue
    lp, cur = [], s0
    while cur not in seen1:
        seen1.add(cur)
        lp.append(cur)
        cur = bnd_next1[cur]
    loops1.append(lp)
ear_loops1 = [lp for lp in loops1 if 20 <= len(lp) <= 60]

TW_list = [p.copy() for p in TW_raw]
tris_list = list(clean_tris)
lpL = [lp for lp in ear_loops1 if TW_raw[lp, 0].mean() > 0][0]
lpR = [lp for lp in ear_loops1 if TW_raw[lp, 0].mean() < 0][0]
ptsL = TW_raw[lpL]
cenL = ptsL.mean(axis=0)
KL = len(lpL)
n_holeL = np.zeros(3)
for i in range(KL):
    n_holeL += np.cross(ptsL[(i + 1) % KL] - cenL, ptsL[i] - cenL)
n_holeL /= np.linalg.norm(n_holeL)
ptsR = TW_raw[lpR]
lpR_m = [lpR[int(np.argmin(np.linalg.norm(
    ptsR - np.array([-ptsL[k][0], ptsL[k][1], ptsL[k][2]]), axis=1)))]
    for k in range(KL)]


def _cap_ear_loop(loop_ids, is_mirror=False, ref_rings=None):
    K = len(loop_ids)
    rings_i = [loop_ids]
    rings_p = [TW_raw[loop_ids]]
    for ri, frac in enumerate((0.75, 0.50, 0.25)):
        ri_idx, ri_pos = [], []
        dh = 0.012 * L * (1.0 - frac * frac)
        for k in range(K):
            p = ((cenL + frac * (ptsL[k] - cenL) + n_holeL * dh)
                 if not is_mirror
                 else (ref_rings[ri + 1][k] * np.array([-1.0, 1.0, 1.0])))
            ri_idx.append(len(TW_list))
            TW_list.append(p)
            ri_pos.append(p)
        rings_i.append(ri_idx)
        rings_p.append(np.array(ri_pos))
    pc = ((cenL + n_holeL * 0.014 * L) if not is_mirror
          else (ref_rings[-1][0] * np.array([-1.0, 1.0, 1.0])))
    c_idx = len(TW_list)
    TW_list.append(pc)
    rings_p.append(np.array([pc]))
    for ri in range(len(rings_i) - 1):
        Ro, Rn = rings_i[ri], rings_i[ri + 1]
        for k in range(K):
            k1 = (k + 1) % K
            if not is_mirror:
                tris_list.extend([(Ro[k1], Ro[k], Rn[k]),
                                  (Ro[k1], Rn[k], Rn[k1])])
            else:
                tris_list.extend([(Ro[k], Ro[k1], Rn[k1]),
                                  (Ro[k], Rn[k1], Rn[k])])
    Rl = rings_i[-1]
    for k in range(K):
        k1 = (k + 1) % K
        tris_list.append((c_idx, Rl[k1], Rl[k]) if not is_mirror
                         else (c_idx, Rl[k], Rl[k1]))
    return rings_p


ref_r = _cap_ear_loop(lpL, False)
_cap_ear_loop(lpR_m, True, ref_r)

used_tw = sorted(set(v for t in tris_list for v in t))
rm_tw = {v: i for i, v in enumerate(used_tw)}
TW = np.array([TW_list[v] for v in used_tw])
tris = np.array([[rm_tw[v] for v in t] for t in tris_list])
lip_set_tw = {rm_tw[v] for v in tcage_set if v in rm_tw}

N_tw = len(TW)
adj = defaultdict(set)
ef_all = defaultdict(list)
for fi, (a, b, c) in enumerate(tris):
    adj[int(a)].update((int(b), int(c)))
    adj[int(b)].update((int(a), int(c)))
    adj[int(c)].update((int(a), int(b)))
    for u, v in ((a, b), (b, c), (c, a)):
        ef_all[(min(int(u), int(v)), max(int(u), int(v)))].append(fi)

max_deg = max(len(ns) for ns in adj.values())
nbr_idx = np.zeros((N_tw, max_deg), dtype=np.int64)
nbr_w = np.zeros((N_tw, max_deg), dtype=np.float64)
for i in range(N_tw):
    ns = sorted(adj[i])
    if ns:
        nbr_idx[i, :len(ns)] = ns
        nbr_w[i, :len(ns)] = 1.0 / len(ns)


def smooth(field, iters):
    f = field.copy()
    if f.ndim == 1:
        for _ in range(iters):
            f = 0.5 * f + 0.5 * (f[nbr_idx] * nbr_w).sum(axis=1)
    else:
        for _ in range(iters):
            f = 0.5 * f + 0.5 * (f[nbr_idx] * nbr_w[:, :, None]).sum(axis=1)
    return f


def seg_dist_u(P, a, b):
    ab = b - a
    u = np.clip(((P - a) @ ab) / (ab @ ab), 0, 1)
    return np.linalg.norm(P - (a + np.outer(u, ab)), axis=1), u


kd_tw = KDTree(N_tw)
for i, p in enumerate(TW):
    kd_tw.insert(p, i)
kd_tw.balance()
_pair = np.array([kd_tw.find(Vector((-p[0], p[1], p[2])))[1] for p in TW],
                 dtype=np.int64)

# ---- Bounded mane mask + rim fade (before face culling)
# Extend face mask all the way below the muzzle and LipCage so lower-muzzle
# and oral-margin vertices are completely excluded from ManeShell.
lip_mask = np.array([i in lip_set_tw for i in range(N_tw)], dtype=bool)
face = ((TW[:, 1] > eye_y - 0.02 * L) & (np.abs(TW[:, 0]) < 0.28 * L)) | lip_mask
face = face | ((TW[:, 2] > eye_z + 0.08 * L)
               & (TW[:, 1] > eye_y - 0.10 * L)
               & (np.abs(TW[:, 0]) < 0.14 * L))

# Temple corridor: carve front eyewear notch around u < 0.24 while arching
# ManeShell outward > 0.06 L over u = 0.4, 0.6, 0.8 and over both ears.
corr = np.full(N_tw, 1e9)
corr_u = np.zeros(N_tw)
for s in ("L", "R"):
    dd, uu = seg_dist_u(TW, eye_c[s], ear_base[s])
    take = dd < corr
    corr = np.where(take, dd, corr)
    corr_u = np.where(take, uu, corr_u)
temple = (corr < 0.065 * L) & (corr_u < 0.24) & (TW[:, 2] > eye_z - 0.02 * L)
zone = (~face) & (~temple)
zone = zone & zone[_pair]

zone_faces = [tuple(t_) for t_ in tris
              if zone[t_[0]] and zone[t_[1]] and zone[t_[2]]]
ef_zone = defaultdict(int)
for a, b, c in zone_faces:
    for u, v in ((a, b), (b, c), (c, a)):
        ef_zone[(min(u, v), max(u, v))] += 1
cut_rim = {v for e, cnt in ef_zone.items()
           if cnt == 1 and len(ef_all[e]) == 2 for v in e}
seeds_cut = cut_rim | set(int(i) for i in np.where(~zone)[0])

d_bnd = np.full(N_tw, 1e9)
pq = []
for s in seeds_cut:
    d_bnd[s] = 0.0
    heapq.heappush(pq, (0.0, s))
while pq:
    cd, u = heapq.heappop(pq)
    if cd > d_bnd[u] + 1e-12:
        continue
    pu = TW[u]
    for v in adj[u]:
        nd = cd + float(np.linalg.norm(TW[v] - pu))
        if nd < d_bnd[v] - 1e-12:
            d_bnd[v] = nd
            heapq.heappush(pq, (nd, v))
d_bnd = 0.5 * (d_bnd + d_bnd[_pair])
d_bnd[list(seeds_cut)] = 0.0

w = F.sstep(d_bnd, 0.0, 0.10 * L)
for _ in range(5):
    w = 0.5 * w + 0.5 * (w[nbr_idx] * nbr_w).sum(axis=1)
    w[list(seeds_cut)] = 0.0
w = 0.5 * (w + w[_pair])
w[list(seeds_cut)] = 0.0

# ---- Star-shaped spherical radial + lateral hood profile (zero focal caustics)
core = np.array([0.0, -0.16 * L, 0.04 * L])
vec_tw = TW - core
r_tw = np.linalg.norm(vec_tw, axis=1)
ray_dir = vec_tw / np.maximum(r_tw[:, None], 1e-12)

# Dense symmetric ear sample (all 285 verts + triangle edge midpoints/centroids)
# so every ear vertex and surface face sits strictly inside ManeShell.
E_L = world_co(objs["Ear_L"])[0]
etris_L = [(p.vertices[0], p.vertices[k], p.vertices[k + 1])
           for p in objs["Ear_L"].data.polygons
           for k in range(1, len(p.vertices) - 1)]
E_pts_L = list(E_L)
for a, b, c in etris_L:
    E_pts_L.extend([0.5 * (E_L[a] + E_L[b]),
                    0.5 * (E_L[b] + E_L[c]),
                    0.5 * (E_L[c] + E_L[a]),
                    (E_L[a] + E_L[b] + E_L[c]) / 3.0])
E_pts_L = np.array(E_pts_L)
E_sym = np.vstack([E_pts_L, E_pts_L * np.array([-1.0, 1.0, 1.0])])
vec_e = E_sym - core
r_e = np.linalg.norm(vec_e, axis=1)
u_e = vec_e / r_e[:, None]
ang_dist = np.arccos(np.clip(ray_dir @ u_e.T, -1.0, 1.0))

e_high = F.sstep(E_sym[:, 2], pal_z + 0.78 * H_abs, pal_z + 0.88 * H_abs)
margin_e = (0.026 * (1.0 - e_high) + 0.015 * e_high) * L
r_req_wide = ((r_e + margin_e)[None, :]
              * np.exp(-((ang_dist / 0.24) ** 4))).max(axis=1)
r_req_tight = ((r_e + margin_e * 0.82)[None, :]
               * np.exp(-((ang_dist / 0.17) ** 4))).max(axis=1)
dr_ear = np.maximum(0.0, r_req_wide - r_tw)
dr_ear = smooth(dr_ear, 8)
dr_ear = 0.5 * (dr_ear + dr_ear[_pair])
dr_ear = np.maximum(dr_ear, np.maximum(0.0, r_req_tight - r_tw))
dr_ear = smooth(dr_ear, 3)
dr_ear = 0.5 * (dr_ear + dr_ear[_pair])

z_c = pal_z + 0.60 * H_abs
cheek = np.exp(-(((TW[:, 2] - (z_c - 0.030 * L)) / (0.070 * L)) ** 2)) \
    * np.exp(-(((TW[:, 1] - (-0.165 * L)) / (0.150 * L)) ** 2)) \
    * F.sstep(np.abs(TW[:, 0]), 0.06 * L, 0.17 * L)
temple_arch = np.exp(-(((TW[:, 1] - (-0.06 * L)) / (0.10 * L)) ** 2)) \
    * np.exp(-(((TW[:, 2] - (0.06 * L)) / (0.09 * L)) ** 2)) \
    * F.sstep(np.abs(TW[:, 0]), 0.08 * L, 0.16 * L)
back = F.sstep(TW[:, 1], eye_y - 0.05 * L, eye_y - 0.35 * L)
crown = F.sstep(TW[:, 2], eye_z + 0.10 * L, eye_z + 0.22 * L)

dr_base = (0.055 + 0.115 * cheek + 0.115 * temple_arch
           + 0.055 * back + 0.022 * crown) * L
dr_base = smooth(dr_base, 8)
dr_base = 0.5 * (dr_base + dr_base[_pair])

w_comp = np.where(w > 0.65, 1.0 / np.maximum(w, 0.65), 1.0)
dr_tot = np.maximum(dr_base, dr_ear * w_comp)
dr_tot = smooth(dr_tot, 3)
dr_tot = 0.5 * (dr_tot + dr_tot[_pair])
dr_tot = np.maximum(dr_tot, np.maximum(0.0, r_req_tight - r_tw) * w_comp)
dr_tot = smooth(dr_tot, 2)
dr_tot = 0.5 * (dr_tot + dr_tot[_pair])

D = ray_dir * (dr_tot * w)[:, None]
used = sorted(set(v for f_ in zone_faces for v in f_))
z_after_rad = TW[:, 2] + D[:, 2]


def _raw_stats(D_cur):
    M_c = TW[used] + D_cur[used]
    width = float(np.ptp(M_c[:, 0]))
    imax = int(np.argmax(np.abs(M_c[:, 0])))
    z_at = float(M_c[imax, 2])
    cb = M_c[M_c[:, 2] > pal_z + 0.85 * H_abs]
    return {"width_L": width / L,
            "z_at_max_frac_of_H": (z_at - pal_z) / H_abs,
            "crown_width_L": (float(np.ptp(cb[:, 0])) / L
                              if len(cb) else None)}


report["mane_before_fit"] = _raw_stats(D)

# S13 crown taper: smoothly keep crown_width_L <= 0.804 L (<= 0.80 * 1.02)
# while keeping all 285 ear vertices strictly covered inside ManeShell.
crown_m = F.sstep(z_after_rad, pal_z + 0.76 * H_abs, pal_z + 0.86 * H_abs)
crown_m = smooth(crown_m, 3)
crown_m = 0.5 * (crown_m + crown_m[_pair])
for _ in range(25):
    cb_sel = z_after_rad[used] > pal_z + 0.845 * H_abs
    cw_cur = float(np.ptp((TW[used, 0] + D[used, 0])[cb_sel])) / L
    if cw_cur <= 0.804:
        break
    D[:, 0] *= (1.0 - 0.02 * crown_m)

# S12 width fit: peak smoothly at 1.0200 L around 0.60 H
s12_bell = np.exp(-(((z_after_rad - z_c) / (0.045 * L)) ** 2)) \
    * np.exp(-(((TW[:, 1] - (-0.175 * L)) / (0.120 * L)) ** 2)) \
    * F.sstep(np.abs(TW[:, 0]), 0.10 * L, 0.18 * L) * w \
    * (1.0 - F.sstep(z_after_rad, pal_z + 0.68 * H_abs, pal_z + 0.78 * H_abs)) \
    * F.sstep(z_after_rad, pal_z + 0.48 * H_abs, pal_z + 0.56 * H_abs)
s12_bell = smooth(s12_bell, 2)
s12_bell = 0.5 * (s12_bell + s12_bell[_pair])
band60 = [v for v in used
          if abs((z_after_rad[v] - pal_z) / H_abs - 0.60) < 0.025
          and TW[v, 0] > 0]
ib = max(band60, key=lambda v: s12_bell[v])
for _ in range(25):
    mx = TW[used, 0] + D[used, 0]
    cur_h = float(np.abs(mx).max())
    cur_b = abs(float(TW[ib, 0] + D[ib, 0]))
    if abs(cur_h - 0.510 * L) < 1e-6 and abs(cur_b - cur_h) < 1e-4:
        break
    out_over = ((np.abs((z_after_rad - pal_z) / H_abs - 0.60) > 0.04)
                & (np.abs(TW[:, 0] + D[:, 0]) > 0.502 * L))
    if out_over.any():
        trim = (F.sstep(np.abs((z_after_rad - pal_z) / H_abs - 0.60),
                        0.025, 0.07) * (1.0 - crown_m))
        trim = smooth(trim, 2)
        trim = 0.5 * (trim + trim[_pair])
        D[:, 0] *= (1.0 - 0.03 * trim)
    cur_b = abs(float(TW[ib, 0] + D[ib, 0]))
    D[:, 0] += np.sign(TW[:, 0]) * (
        (0.510 * L - cur_b) / max(float(s12_bell[ib]), 1e-6)) * s12_bell

D = 0.5 * (D + D[_pair] * np.array([-1.0, 1.0, 1.0]))
D[list(seeds_cut)] = 0.0
MP = TW + D


def unfold_exterior_vec(W_in, F_in, pin_extra=None, target_dot=0.10, max_iters=80):
    F_arr = np.asarray(F_in, dtype=np.int64)
    ef = defaultdict(list)
    for fi, (a, b, c) in enumerate(F_arr):
        if a == b or b == c or c == a:
            continue
        for u, v in ((a, b), (b, c), (c, a)):
            ef[(min(int(u), int(v)), max(int(u), int(v)))].append(fi)
    bnd = {v for e, fs in ef.items() if len(fs) != 2 for v in e}
    pins = bnd | (set(pin_extra) if pin_extra else set())
    for ax in range(3):
        pins.add(int(np.argmax(W_in[:, ax])))
        pins.add(int(np.argmin(W_in[:, ax])))
    e0_l, e1_l = [], []
    v2e = defaultdict(list)
    for fs in ef.values():
        if len(fs) == 2:
            ei = len(e0_l)
            t0, t1 = F_arr[fs[0]], F_arr[fs[1]]
            e0_l.append(t0)
            e1_l.append(t1)
            for v in (int(t0[0]), int(t0[1]), int(t0[2]),
                      int(t1[0]), int(t1[1]), int(t1[2])):
                if not v2e[v] or v2e[v][-1] != ei:
                    v2e[v].append(ei)
    if not e0_l:
        return W_in.copy()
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
        return np.where(ok, np.einsum("ij,ij->i", n0, n1)
                        / np.where(ok, l0 * l1, 1.0), -1.0)

    W_o = W_in.copy()
    if float(_dots(W_o).min()) >= target_dot:
        return W_o
    kd = KDTree(len(W_o))
    for i, p in enumerate(W_o):
        kd.insert(p, i)
    kd.balance()
    mirror = {}
    for i, p in enumerate(W_o):
        _, mv, dm = kd.find(Vector((-p[0], p[1], p[2])))
        if dm < 5e-3:
            mirror[i] = mv
    margin_t = target_dot + 0.06
    eps = 1e-5
    adj_u = defaultdict(set)
    for a, b, c in F_arr:
        adj_u[int(a)].update((int(b), int(c)))
        adj_u[int(b)].update((int(a), int(c)))
        adj_u[int(c)].update((int(a), int(b)))
    extra_pins = set(pin_extra) if pin_extra else set()
    passes = [(pins, max_iters, False), (extra_pins, max(200, max_iters), True)]
    for pass_pins, pass_iters, allow_lap in passes:
        if float(_dots(W_o).min()) >= target_dot:
            break
        for it in range(pass_iters):
            ds = _dots(W_o)
            if float(ds.min()) >= target_dot:
                break
            bad_ei = np.where(ds < target_dot)[0]
            bad = (set(int(x) for x in E0[bad_ei].ravel())
                   | set(int(x) for x in E1[bad_ei].ravel()))
            cand = bad - pass_pins
            for v in list(cand):
                if v in mirror and mirror[v] not in pass_pins:
                    cand.add(mirror[v])
            if not cand:
                break

            if allow_lap and it % 2 == 0:
                lap_set = (cand | {nb for v in cand for nb in adj_u.get(v, ())}) - pass_pins
                lap_upd = {}
                for v in lap_set:
                    nbs = adj_u.get(v)
                    if nbs:
                        avg = W_o[list(nbs)].mean(axis=0)
                        lap_upd[v] = W_o[v] + 0.35 * (avg - W_o[v])
                for v, np_v in lap_upd.items():
                    W_o[v] = np_v

            def _vloss(vi, pos):
                old = W_o[vi].copy()
                W_o[vi] = pos
                dl = _dots(W_o, v2e_a[vi])
                W_o[vi] = old
                pen = np.maximum(0.0, margin_t - dl)
                return float(np.dot(pen, pen) + 10.0 * np.sum(dl <= -0.999999))

            grad = {}
            for v in cand:
                if v not in v2e_a:
                    continue
                gv = np.zeros(3)
                for ax in range(3):
                    st = np.zeros(3)
                    st[ax] = eps
                    gv[ax] = (_vloss(v, W_o[v] + st) - _vloss(v, W_o[v] - st)) / (2 * eps)
                gn = float(np.linalg.norm(gv))
                if gn > 1e-9:
                    grad[v] = gv / gn * min(0.0012 if allow_lap else 0.0006, 0.0003 * gn)
            for v, dv in grad.items():
                W_o[v] -= dv
            done = set()
            for v in list(grad):
                if v in done:
                    continue
                mv = mirror.get(v, v)
                if mv == v:
                    if abs(W_o[v][0]) < 1e-5:
                        W_o[v][0] = 0.0
                    done.add(v)
                elif mv not in pass_pins:
                    m = (0.5 * (W_o[v] + np.array([-W_o[mv][0], W_o[mv][1], W_o[mv][2]]))
                         if mv in grad else W_o[v])
                    W_o[v] = m
                    W_o[mv] = np.array([-m[0], m[1], m[2]])
                    done.add(v)
                    done.add(mv)
    return W_o


def _subdiv_pair(V1, V2, F_in, rim_set):
    V1o, V2o = list(V1), list(V2)
    rim_o = set(rim_set)
    em, Fo = {}, []
    for a, b, c in F_in:
        a, b, c = int(a), int(b), int(c)
        ms = []
        for u, v in ((a, b), (b, c), (c, a)):
            e = (min(u, v), max(u, v))
            m = em.get(e)
            if m is None:
                m = len(V1o)
                V1o.append(0.5 * (V1[u] + V1[v]))
                V2o.append(0.5 * (V2[u] + V2[v]))
                if u in rim_set and v in rim_set:
                    rim_o.add(m)
                em[e] = m
            ms.append(m)
        Fo.extend([(a, ms[0], ms[2]), (ms[0], b, ms[1]),
                   (ms[2], ms[1], c), (ms[0], ms[1], ms[2])])
    return np.array(V1o), np.array(V2o), np.array(Fo), rim_o


remap = {v: i for i, v in enumerate(used)}
mane_faces_0 = np.array([[remap[v] for v in f_] for f_ in zone_faces], dtype=int)
TW_u = TW[used].copy()
MW_0 = MP[used].copy()
cut_u_set = {remap[v] for v in cut_rim if v in remap}
adj0_u = defaultdict(set)
for a, b, c in mane_faces_0:
    adj0_u[int(a)].update((int(b), int(c)))
    adj0_u[int(b)].update((int(a), int(c)))
    adj0_u[int(c)].update((int(a), int(b)))
ring1_pin = {nb for u in cut_u_set for nb in adj0_u[u]} | cut_u_set
MW_0 = unfold_exterior_vec(MW_0, mane_faces_0, pin_extra=cut_u_set,
                           target_dot=0.10, max_iters=80)

# Coplanar 1->4 subdivision preserves exact dihedral angles, guarantees dense
# (y,z)-bin silhouette coverage over all 285 ear vertices, and halves rim step
# cliff to < 0.015 L (< 0.02 L).
mane_verts, TW_u, mane_faces_arr, cut_u_set = _subdiv_pair(
    MW_0, TW_u, mane_faces_0, cut_u_set)
mane_verts, TW_u, mane_faces_arr, cut_u_set = _subdiv_pair(
    mane_verts, TW_u, mane_faces_arr, cut_u_set)
mane_faces = [tuple(int(x) for x in f) for f in mane_faces_arr]


def add_mesh(name, verts, faces):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(v) for v in verts], [],
                     [tuple(f) for f in faces])
    if len(mesh.polygons):
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.update()
    o = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(o)
    return o


def _edge_fold_stats(V_arr, F_arr):
    F_a = np.asarray(F_arr, dtype=np.int64)
    A_, B_, C_ = V_arr[F_a[:, 0]], V_arr[F_a[:, 1]], V_arr[F_a[:, 2]]
    nn = np.cross(B_ - A_, C_ - A_)
    ln = np.linalg.norm(nn, axis=1)
    nn /= np.maximum(ln[:, None], 1e-12)
    ef = defaultdict(list)
    for fi, (a, b, c) in enumerate(F_a):
        for u, v in ((a, b), (b, c), (c, a)):
            ef[(min(int(u), int(v)), max(int(u), int(v)))].append(fi)
    dots = np.array([float(nn[fs[0]] @ nn[fs[1]])
                     for fs in ef.values() if len(fs) == 2])
    nonman = sum(1 for fs in ef.values() if len(fs) > 2)
    return {
        "exterior_pairs": int(len(dots)),
        "exterior_min_dot": float(dots.min()) if len(dots) else None,
        "exterior_below_0.01": int((dots < 0.01).sum()),
        "inverted_below_0.0": int((dots < 0.0).sum()),
        "non_manifold_edges": int(nonman),
    }


mane = add_mesh("ManeShell", mane_verts, mane_faces)
MW, _ = world_co(mane)


def mane_stats(MW_arr):
    width = float(np.ptp(MW_arr[:, 0]))
    imax = int(np.argmax(np.abs(MW_arr[:, 0])))
    z_at = float(MW_arr[imax, 2])
    crown_band = MW_arr[MW_arr[:, 2] > pal_z + 0.85 * H_abs]
    return {"width_L": width / L,
            "z_at_max_frac_of_H": (z_at - pal_z) / H_abs,
            "crown_width_L": (float(np.ptp(crown_band[:, 0])) / L
                              if len(crown_band) else None)}


report["mane"] = mane_stats(MW)

# Rim cliff metrics (< 0.02 L)
adj_u = defaultdict(set)
for a, b, c in mane_faces_arr:
    adj_u[int(a)].update((int(b), int(c)))
    adj_u[int(b)].update((int(a), int(c)))
    adj_u[int(c)].update((int(a), int(b)))
disp_u = np.linalg.norm(MW - TW_u, axis=1) / L
ring1_cut = {nb for u in cut_u_set for nb in adj_u[u]} - cut_u_set
cut_rim_max_L = float(disp_u[list(cut_u_set)].max()) if cut_u_set else 0.0
ring1_cliff_max_L = float(disp_u[list(ring1_cut)].max()) if ring1_cut else 0.0
report["rim_cliff_max_L"] = ring1_cliff_max_L
report["rim_cliff"] = {
    "cut_rim_max_L": cut_rim_max_L,
    "ring1_cliff_max_L": ring1_cliff_max_L,
    "max_L": max(cut_rim_max_L, ring1_cliff_max_L),
}

# S14: ear burial by (y,z)-grid silhouette test + lateral ray + growth-ray + BVH
BIN = 0.02
grid = defaultdict(float)
for p in MW:
    key = (int(np.floor(p[1] / BIN)), int(np.floor(p[2] / BIN)))
    grid[key] = max(grid[key], abs(p[0]))
mane_tree = BVHTree.FromPolygons([Vector(v) for v in MW],
                                 mane_faces, all_triangles=True)
burial = {}
for s in ("L", "R"):
    EW, _ = world_co(objs[f"Ear_{s}"])
    side = 1.0 if EW[:, 0].mean() >= 0 else -1.0
    proud = []
    ray_proud = 0
    for p in EW:
        best = 0.0
        ky, kz = int(np.floor(p[1] / BIN)), int(np.floor(p[2] / BIN))
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                best = max(best, grid.get((ky + dy, kz + dz), 0.0))
        if abs(p[0]) > best + 0.005:
            proud.append((float(abs(p[0]) - best), p))
        rhit = mane_tree.ray_cast(Vector((side * 2.0, p[1], p[2])),
                                  Vector((-side, 0.0, 0.0)), 10.0)
        if rhit is None or rhit[0] is None or abs(p[0]) > abs(float(rhit[0][0])) + 0.005:
            ray_proud += 1
    proud.sort(key=lambda r: -r[0])
    etris = [(p.vertices[0], p.vertices[k], p.vertices[k + 1])
             for p in objs[f"Ear_{s}"].data.polygons
             for k in range(1, len(p.vertices) - 1)]
    etree = BVHTree.FromPolygons([Vector(v) for v in EW], etris,
                                 all_triangles=True)
    ov = len(mane_tree.overlap(etree))
    d_q = np.sqrt(((EW[:, None, :] - TW_raw[None, :, :]) ** 2).sum(-1)).min(axis=1)
    qb = EW[d_q < np.percentile(d_q, 25)].mean(axis=0)
    tip = EW[int(np.argmax(np.linalg.norm(EW - qb, axis=1)))]
    dir_v = tip - qb
    dist_tip = float(np.linalg.norm(dir_v))
    ghit = mane_tree.ray_cast(Vector(qb), Vector(dir_v / dist_tip), dist_tip * 3)
    gsurf = float(ghit[3]) if (ghit and ghit[0] is not None) else None
    burial[s] = {
        "proud_verts": len(proud),
        "ray_proud_verts": ray_proud,
        "total_verts": len(EW),
        "max_protrusion_L": (proud[0][0] / L if proud else 0.0),
        "worst_at": (np.round(proud[0][1], 4).tolist() if proud else None),
        "ear_mane_intersections": ov,
        "growth_ray_buried": bool(gsurf is not None and gsurf >= dist_tip - 0.005),
    }
report["ear_burial"] = burial

# temple corridor clearance
clr = []
for s in ("L", "R"):
    for u in (0.2, 0.4, 0.6, 0.8):
        p = eye_c[s] + u * (ear_base[s] - eye_c[s])
        hit = mane_tree.find_nearest(Vector(p))
        clr.append(float(hit[3]) if hit else None)
report["temple_corridor_min_dist"] = min(x for x in clr if x is not None)
report["temple_corridor_min_dist_L"] = report["temple_corridor_min_dist"] / L

# ---- cheek tufts (distinct masses flanking the muzzle, smooth + unfolded)
raw_t_arr = np.array(raw_tris, dtype=np.int64)
adj_raw = defaultdict(set)
for a, b, c in raw_t_arr:
    adj_raw[int(a)].update((int(b), int(c)))
    adj_raw[int(b)].update((int(a), int(c)))
    adj_raw[int(c)].update((int(a), int(b)))
A_r, B_r, C_r = TW_raw[raw_t_arr[:, 0]], TW_raw[raw_t_arr[:, 1]], TW_raw[raw_t_arr[:, 2]]
fn_r = np.cross(B_r - A_r, C_r - A_r)
vn_raw = np.zeros_like(TW_raw)
for i in range(3):
    np.add.at(vn_raw, raw_t_arr[:, i], fn_r)
vn_raw /= np.maximum(np.linalg.norm(vn_raw, axis=1, keepdims=True), 1e-12)


def _smooth_raw(field, iters):
    f = field.copy()
    for _ in range(iters):
        g = f.copy()
        for i, ns in adj_raw.items():
            if ns:
                g[i] = 0.5 * f[i] + 0.5 * np.mean([f[j] for j in ns], axis=0)
        f = g
    return f


vn_raw_s = _smooth_raw(vn_raw, 4)
vn_raw_s /= np.maximum(np.linalg.norm(vn_raw_s, axis=1, keepdims=True), 1e-12)

tuft_folds = {}
m_L = ((TW_raw[:, 0] > 0.17 * L)
       & (TW_raw[:, 1] > eye_y - 0.16 * L) & (TW_raw[:, 1] < eye_y + 0.10 * L)
       & (TW_raw[:, 2] > pal_z + 0.03 * L) & (TW_raw[:, 2] < pal_z + 0.24 * L)
       & (~np.array([i in tcage_set for i in range(len(TW_raw))], dtype=bool)))
tf_L = [tuple(t_) for t_ in raw_t_arr if m_L[t_[0]] and m_L[t_[1]] and m_L[t_[2]]]
ef_t = defaultdict(int)
for a, b, c in tf_L:
    for u, v in ((a, b), (b, c), (c, a)):
        ef_t[(min(int(u), int(v)), max(int(u), int(v)))] += 1
tbnd = {v for e, cnt in ef_t.items() if cnt == 1 for v in e}
wf = _smooth_raw(m_L.astype(float), 5)
wf[list(tbnd)] = 0.0
hang = 1.0 - (TW_raw[:, 2] - (pal_z + 0.03 * L)) / (0.21 * L)
P_L = TW_raw + vn_raw_s * (0.030 * L * wf)[:, None]
P_L[:, 2] = P_L[:, 2] - 0.045 * L * np.clip(hang, 0, 1) * wf
P_L[:, 1] = P_L[:, 1] - 0.012 * L * wf
used_t = sorted(set(int(v) for f_ in tf_L for v in f_))
rm_t = {v: i for i, v in enumerate(used_t)}
tf_loc_L = [tuple(rm_t[int(v)] for v in f_) for f_ in tf_L]
pv_L = unfold_exterior_vec(P_L[used_t], tf_loc_L, target_dot=0.10, max_iters=80)
add_mesh("CheekTuft_L", pv_L, tf_loc_L)
tuft_folds["CheekTuft_L"] = _edge_fold_stats(pv_L, tf_loc_L)
report["cheek_tuft_L"] = {"verts": len(used_t), "faces": len(tf_loc_L)}

pv_R = pv_L * np.array([-1.0, 1.0, 1.0])
tf_loc_R = [(a, c, b) for (a, b, c) in tf_loc_L]
add_mesh("CheekTuft_R", pv_R, tf_loc_R)
tuft_folds["CheekTuft_R"] = _edge_fold_stats(pv_R, tf_loc_R)
report["cheek_tuft_R"] = {"verts": len(used_t), "faces": len(tf_loc_R)}

# ---- chin tuft (under-chin mass from the jaw's Chin patch, excluding LipCage)
JW, _ = world_co(jaw)
chin_w = group_weights(jaw, "Chin")
jcage_set = set(int(i) for i in np.where(group_weights(jaw, "LipCage") > 0)[0])
jcage_mask = np.array([i in jcage_set for i in range(len(JW))], dtype=bool)
jm = (chin_w > 0.35) & (JW[:, 1] > 0.10 * L) & (~jcage_mask)
jtris = []
for p in jaw.data.polygons:
    idx = list(p.vertices)
    for k in range(1, len(idx) - 1):
        jtris.append((idx[0], idx[k], idx[k + 1]))
jtris = np.array(jtris)
adj_j = defaultdict(set)
for a, b, c in jtris:
    adj_j[int(a)].update((int(b), int(c)))
    adj_j[int(b)].update((int(a), int(c)))
    adj_j[int(c)].update((int(a), int(b)))
cf = [tuple(t_) for t_ in jtris if jm[t_[0]] and jm[t_[1]] and jm[t_[2]]]
ef_c = defaultdict(int)
for a, b, c in cf:
    for u, v in ((a, b), (b, c), (c, a)):
        ef_c[(min(int(u), int(v)), max(int(u), int(v)))] += 1
cbnd = {v for e, cnt in ef_c.items() if cnt == 1 for v in e}
cw_f = np.where(jm, chin_w, 0.0)
for _ in range(5):
    g_c = cw_f.copy()
    for i, ns in adj_j.items():
        if ns:
            g_c[i] = 0.5 * cw_f[i] + 0.5 * float(np.mean([cw_f[j] for j in ns]))
    cw_f = g_c
    cw_f[list(cbnd)] = 0.0
CP = JW.copy()
CP[:, 2] = CP[:, 2] - 0.038 * L * cw_f
CP[:, 1] = CP[:, 1] + 0.007 * L * cw_f
CP[:, 0] = CP[:, 0] * (1.0 - 0.06 * cw_f)
used_c = sorted(set(int(v) for f_ in cf for v in f_))
rm_c = {v: i for i, v in enumerate(used_c)}
cf_loc = [tuple(rm_c[int(v)] for v in f_) for f_ in cf]
pv_c = unfold_exterior_vec(CP[used_c], cf_loc, target_dot=0.10, max_iters=120)
add_mesh("ChinTuft", pv_c, cf_loc)
tuft_folds["ChinTuft"] = _edge_fold_stats(pv_c, cf_loc)
report["chin_tuft"] = {"verts": len(used_c), "faces": len(cf_loc)}

mane_fold = _edge_fold_stats(MW, mane_faces)
report["inverted_edges"] = mane_fold["inverted_below_0.0"]
report["fold"] = {"ManeShell": mane_fold, **tuft_folds}

bpy.ops.wm.save_as_mainfile(filepath=str(CHAR / "work" / "stage7.blend"))
(CHAR / "work" / "stage7.json").write_text(json.dumps(report, indent=1))
print(json.dumps(report, indent=1))
print("STAGE 7 DONE")
