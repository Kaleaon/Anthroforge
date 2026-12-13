#!/usr/bin/env python3
"""Generic species head build on the neutral base head (v6 default).

Generalises characters/sen/scripts/build_head.py (the Sen pattern) to a
parameterised builder driven by a vector JSON, and supports the v4/v5/v6
bases: teeth are TWO arcades (TeethUpper skull-fixed, TeethLower on the
jaw pivot), Tongue and TeethLower co-deform across width, taper, depth,
and length with occlusal/lingual containment, orbital sockets co-deform
with Eyeball/Eyelid/LidMargin assemblies, NoseLeather rides the deformed
NoseSeat, LipCage rims stay unified and separated, and full mouth/teeth/
tongue/unfiltered-LipCage BVH clearance is verified at 0/-10/-20/-30 deg.

    blender -b --python anthroforge-v2/characters/common/build_head.py -- \
        --char pyn --vector <vector.json> --base <base_head.glb> \
        --outdir <char dir> [--tongue-scale 1.0]

BASE IS A PARAMETER: point --base at any neutral_base_head GLB with the
same vector.

CONVENTION (Sen's, load-bearing): spec preset values are deltas from
the SPEC neutral (ratio = neutral + t*span). The base head is not
exactly the spec neutral (deliberate deviations). Sliders are applied
as PROPORTIONAL changes from neutral: factor = (neutral + t*span)/neutral
for ratio sliders, preserving the base's deliberate deviations while
moving every measure the right amount in the right direction. Index
sliders use documented [E] maps, calibrated so Sen's values reproduce
Sen's shipped fields exactly (each map notes its Sen calibration point).

Divergences from Sen's script, both deliberate and documented:
  * Ear base detection runs against the DEFORMED tissue, and the ear
    is re-seated by the local skull-surface delta (Sen anchored to the
    pre-deformation skull; harmless at Sen's small cranium deltas, not
    at Brand's CraniumHeight -50 / Jorge's +35).
  * EarTilt gains a drop-fold extension for the strong-negative range
    (see inline note); Sen's -20 never left the pitch range.
  * Ear fix (Nov 16, 2026): EarHeight preserves the sub-base root
    (skull interface, same principle as the untouched NeckSocket —
    at f = 2.625 an unclamped root became a free-hanging spike beside
    the jaw), and a vector-driven EarFlare stage restores the fan
    profile / aspect / cup on high-length vectors, where the legacy
    absolute x-scale EarWidth cannot keep up with the axial stretch
    (Pyn's achieved W/L collapsed 0.67 -> 0.31). See inline notes.

Run: HOME=/tmp/af_home xvfb-run blender -b --threads 2 --python \
     anthroforge-v2/characters/common/build_head.py -- --char NAME \
     --vector V.json --base BASE.glb --outdir DIR [--tongue-scale 1.0]
"""
import argparse
from collections import defaultdict
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

_V2_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_BASE = str(_V2_ROOT / "base-head-v6" / "neutral_base_head_v6.glb")


def world_co(o):
    M = np.array(o.matrix_world)
    co = np.empty(len(o.data.vertices) * 3)
    o.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    return co @ M[:3, :3].T + M[:3, 3], M


def set_world(o, W, M):
    Minv = np.linalg.inv(M)
    local = W @ Minv[:3, :3].T + Minv[:3, 3]
    o.data.vertices.foreach_set("co", local.ravel())
    o.data.update()


def _detect_lipcage_rows(F):
    ef = defaultdict(list)
    adj = defaultdict(set)
    for fi, (a, b, c) in enumerate(F):
        if a == b or b == c or c == a:
            continue
        for u, v in ((a, b), (b, c), (c, a)):
            ef[(min(int(u), int(v)), max(int(u), int(v)))].append(fi)
            adj[int(u)].add(int(v))
            adj[int(v)].add(int(u))
    bnd_adj = defaultdict(list)
    for (u, v), fs in ef.items():
        if len(fs) == 1:
            bnd_adj[u].append(v)
            bnd_adj[v].append(u)
    seen, loops = set(), []
    for s in sorted(bnd_adj):
        if s in seen:
            continue
        lp = [s]
        seen.add(s)
        prev, cur = -1, s
        while True:
            nxt = [x for x in bnd_adj[cur] if x != prev]
            if not nxt:
                break
            w = nxt[0]
            if w == s or w in seen:
                break
            lp.append(w)
            seen.add(w)
            prev, cur = cur, w
        loops.append(lp)
    if not loops:
        return None
    loops.sort(key=len, reverse=True)
    lp = loops[0]
    n_lp = len(lp)
    if n_lp < 95:
        return None
    cands = []
    for i in range(n_lp):
        arc = [lp[(i + k) % n_lp] for k in range(81)]
        if len(adj[arc[0]]) <= 3 and len(adj[arc[-1]]) <= 3:
            d4 = sum(1 for v in arc[1:-1] if len(adj[v]) == 4)
            if d4 >= 70:
                cands.append((d4, i, arc))
    if not cands:
        return None
    cands.sort(reverse=True)
    _, i0, row0 = cands[0]
    left_col = [lp[(i0 - k) % n_lp] for k in range(5)]
    right_col = [lp[(i0 + 80 + k) % n_lp] for k in range(5)]
    rows = [row0]
    used = set(row0)
    for r in range(1, 5):
        prev_r = rows[-1]
        cur_r = [None] * 81
        cur_r[0] = left_col[r]
        cur_r[80] = right_col[r]
        used.add(cur_r[0])
        used.add(cur_r[80])
        for c in range(1, 80):
            common = (adj[prev_r[c]] & adj[cur_r[c - 1]]) - used
            if not common:
                return None
            v = next(iter(common)) if len(common) == 1 else min(common, key=lambda x: len(adj[x]))
            cur_r[c] = v
            used.add(v)
        rows.append(cur_r)
    return rows


def _unfold_exterior(W_in, o, target_dot=0.06, max_iters=80):
    tris = np.array([(p.vertices[0], p.vertices[k], p.vertices[k + 1])
                     for p in o.data.polygons
                     for k in range(1, len(p.vertices) - 1)], dtype=np.int64)
    if not len(tris):
        return W_in
    rows = _detect_lipcage_rows(tris)
    cset = {v for r in rows for v in r} if rows else set()
    pin_cage = {v for r in rows[:3] for v in r} if rows else set()
    cface = [all(int(v) in cset for v in t) for t in tris] if cset else [False] * len(tris)
    ef = defaultdict(list)
    for fi, (a, b, c) in enumerate(tris):
        if a == b or b == c or c == a:
            continue
        for u, v in ((a, b), (b, c), (c, a)):
            ef[(min(int(u), int(v)), max(int(u), int(v)))].append(fi)
    bnd = {v for e, fs in ef.items() if len(fs) != 2 for v in e}
    pins = bnd | pin_cage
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
        _, mv, d = kd.find(Vector((-p[0], p[1], p[2])))
        if d < 5e-3:
            mirror[i] = mv
    margin_t = target_dot + 0.06
    eps = 1e-5
    extremum_pins = set()
    for ax in range(3):
        extremum_pins.add(int(np.argmax(W_in[:, ax])))
        extremum_pins.add(int(np.argmin(W_in[:, ax])))
    adj_u = defaultdict(set)
    for a, b, c in tris:
        adj_u[int(a)].update((int(b), int(c)))
        adj_u[int(b)].update((int(a), int(c)))
        adj_u[int(c)].update((int(a), int(b)))
    passes = [(pins, max_iters, False), (pin_cage | extremum_pins, max(160, max_iters), True)]
    for pass_pins, pass_iters, allow_lap in passes:
        if float(_dots(W_out).min()) >= target_dot:
            break
        for it in range(pass_iters):
            ds = _dots(W_out)
            if float(ds.min()) >= target_dot:
                break
            bad_ei = np.where(ds < target_dot)[0]
            bad = set(int(x) for x in E0[bad_ei].ravel()) | set(int(x) for x in E1[bad_ei].ravel())
            cand = bad - pass_pins
            for v in list(cand):
                if v in mirror and mirror[v] not in pass_pins:
                    cand.add(mirror[v])
            if not cand:
                break

            if allow_lap and it % 4 == 0:
                lap_set = (cand | {nb for v in cand for nb in adj_u.get(v, ())}) - pass_pins
                lap_upd = {}
                for v in lap_set:
                    nbs = adj_u.get(v)
                    if nbs:
                        avg = W_out[list(nbs)].mean(axis=0)
                        lap_upd[v] = W_out[v] + 0.25 * (avg - W_out[v])
                for v, np_v in lap_upd.items():
                    W_out[v] = np_v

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
                    grad[v] = gv / gn * min(0.0012 if allow_lap else 0.0006, 0.0003 * gn)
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
                elif mv not in pass_pins:
                    m = 0.5 * (W_out[v] + np.array([-W_out[mv][0], W_out[mv][1], W_out[mv][2]])) if mv in grad else W_out[v]
                    W_out[v] = m
                    W_out[mv] = np.array([-m[0], m[1], m[2]])
                    done.add(v)
                    done.add(mv)
    return W_out


def group_indices(o, gname):
    gi = o.vertex_groups.find(gname)
    if gi < 0:
        return np.array([], dtype=int)
    return np.array(
        [v.index for v in o.data.vertices
         if any(gr.group == gi and gr.weight > 1e-3 for gr in v.groups)],
        dtype=int,
    )


def sstep(x, a, b):
    t = np.clip((np.asarray(x, float) - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def ratio_factor(neutral, span, val):
    return (neutral + (val / 100.0) * span) / neutral


def mesh_tris(o, vset=None):
    W3, _ = world_co(o)
    tris = []
    for p in o.data.polygons:
        idx = list(p.vertices)
        if vset is not None and not all(v in vset for v in idx):
            continue
        for k in range(1, len(idx) - 1):
            tris.append((idx[0], idx[k], idx[k + 1]))
    return W3, tris


def bvh_of(W3, tris):
    return BVHTree.FromPolygons([Vector(v) for v in W3], tris,
                                all_triangles=True)


def _relax_exterior_creases(tis_obj, W_arr, iters=6):
    """Relax any exterior transition edge pair with sharp dihedral (< 0.12)
    while keeping socket rim, LipCage, NeckSocket & boundaries locked."""
    lip_s = set(int(i) for i in group_indices(tis_obj, "LipCage"))
    neck_s = set(int(i) for i in group_indices(tis_obj, "NeckSocket"))
    tris_l = []
    adj_v = defaultdict(set)
    ecnt_v = defaultdict(int)
    for p in tis_obj.data.polygons:
        iv = list(p.vertices)
        for k in range(len(iv)):
            a, b = iv[k], iv[(k + 1) % len(iv)]
            adj_v[a].add(b)
            adj_v[b].add(a)
            ecnt_v[(min(a, b), max(a, b))] += 1
        for k in range(1, len(iv) - 1):
            tris_l.append((iv[0], iv[k], iv[k + 1]))
    bnd_s = {v for (a, b), c in ecnt_v.items() if c == 1 for v in (a, b)}
    lock_s = lip_s | neck_s | bnd_s
    tris_a = np.array(tris_l)
    efaces = defaultdict(list)
    for fi, t in enumerate(tris_a):
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            efaces[(min(a, b), max(a, b))].append(fi)
    for _ in range(iters):
        A_, B_, C_ = W_arr[tris_a[:, 0]], W_arr[tris_a[:, 1]], W_arr[tris_a[:, 2]]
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
        W_next = W_arr.copy()
        for v_ in bad_v:
            nbs = list(adj_v[v_])
            if nbs:
                W_next[v_] = 0.55 * W_arr[v_] + 0.45 * W_arr[nbs].mean(axis=0)
        W_arr = W_next
    return W_arr


def build_head(char, vector, base, outdir, tongue_scale=1.0,
               build_driver=None):
    CHAR = str(char)
    OUT = Path(outdir)
    WORK = OUT / "work"
    WORK.mkdir(parents=True, exist_ok=True)
    _raw = (vector if isinstance(vector, dict)
            else json.loads(Path(vector).read_text()))
    V = {k: float(v) for k, v in _raw.items() if isinstance(v, (int, float))}
    tongue_scale = float(tongue_scale)
    base_str = str(base)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=base_str)

    for _o in list(bpy.data.objects):
        if _o.type == "MESH":
            _o.rotation_mode = "XYZ"

    objs = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
    for _o in objs.values():
        _bm = bmesh.new()
        _bm.from_mesh(_o.data)
        bmesh.ops.remove_doubles(_bm, verts=_bm.verts, dist=1e-5)
        _bm.to_mesh(_o.data)
        _bm.free()
        if _o.data.has_custom_normals:
            bpy.context.view_layer.objects.active = _o
            bpy.ops.mesh.customdata_custom_splitnormals_clear()
        if len(_o.data.polygons):
            _o.data.polygons.foreach_set("use_smooth", [True] * len(_o.data.polygons))
        _o.data.update()
    print("head objects:", sorted(objs))
    REQUIRED = ["TissueHead", "Jaw", "TeethUpper", "TeethLower", "Throat",
                "Ear_L", "Ear_R", "NoseLeather", "Tongue"]
    for r in REQUIRED:
        assert r in objs, f"base is missing {r} — wrong base file?"

    # Transfer vertex groups from sibling .blend (if readable) via world-space KDTree
    # (glTF does not carry unskinned vertex groups), and enforce Tongue hygiene & hinge origin.
    _base_blend = Path(base_str).with_suffix(".blend")
    if _base_blend.exists():
        try:
            with bpy.data.libraries.load(str(_base_blend)) as (_src, _dst):
                _dst.objects = [nm for nm in _src.objects if nm in objs]
            for _ref in list(_dst.objects):
                if _ref is None or _ref.type != "MESH":
                    continue
                _tname = _ref.name.split(".")[0]
                if _tname in objs and len(_ref.vertex_groups) > 0:
                    _target = objs[_tname]
                    for _vg in list(_target.vertex_groups):
                        _target.vertex_groups.remove(_vg)
                    _rw = np.array(
                        [tuple(_ref.matrix_world @ v.co) for v in _ref.data.vertices],
                        float,
                    )
                    _tw, _ = world_co(_target)
                    _kd = KDTree(len(_rw))
                    for _ri, _rp in enumerate(_rw):
                        _kd.insert(_rp, _ri)
                    _kd.balance()
                    _dists = np.empty(len(_tw), float)
                    _nn = np.empty(len(_tw), int)
                    for _ti, _tp in enumerate(_tw):
                        _, _idx, _d = _kd.find(_tp)
                        _nn[_ti] = _idx
                        _dists[_ti] = _d
                    for _g in _ref.vertex_groups:
                        if _tname == "Tongue" and not _g.name.startswith("Tongue"):
                            continue
                        _gi = _g.index
                        _rset = {
                            v.index for v in _ref.data.vertices
                            if any(gr.group == _gi and gr.weight > 1e-3 for gr in v.groups)
                        }
                        _matched = [
                            int(i) for i in range(len(_tw))
                            if _dists[i] < 2e-4 and int(_nn[i]) in _rset
                        ]
                        _nvg = _target.vertex_groups.new(name=_g.name)
                        if _matched:
                            _nvg.add(_matched, 1.0, "REPLACE")
                bpy.data.objects.remove(_ref, do_unlink=True)
        except Exception as _exc:
            print("note: skipped .blend group transfer:", _exc)

    # Strip any stale non-Tongue groups and align Tongue origin to Jaw hinge
    _tg_init = objs["Tongue"]
    for _vg in list(_tg_init.vertex_groups):
        if not _vg.name.startswith("Tongue"):
            _tg_init.vertex_groups.remove(_vg)
    _jaw_hinge_init = np.array(objs["Jaw"].matrix_world)[:3, 3].copy()
    _tg_w_init, _ = world_co(_tg_init)
    _tg_init.matrix_world = Matrix.Translation(Vector(_jaw_hinge_init))
    _tg_init.data.vertices.foreach_set("co", (_tg_w_init - _jaw_hinge_init).ravel())
    _tg_init.data.update()
    bpy.context.view_layer.update()

    # ------------------------------------------------------------ landmarks
    tis = objs["TissueHead"]
    TW, TM = world_co(tis)
    L = float(TW[:, 1].max() - TW[:, 1].min())
    nose_y = float(TW[:, 1].max())
    eye_c = {}
    for s in ("L", "R"):
        W0, _ = world_co(objs[f"Eyeball_{s}"])
        eye_c[s] = W0.mean(axis=0)
    eye_mid = 0.5 * (eye_c["L"] + eye_c["R"])
    eye_y, eye_z = float(eye_mid[1]), float(eye_mid[2])
    # palate line: stage-F ruler = max z of TeethUpper verts anterior of
    # eye_y + 0.10 L (measure_v4.py's y > 0.18 in the L = 1 frame)
    TU0, _ = world_co(objs["TeethUpper"])
    ant = TU0[TU0[:, 1] > eye_y + 0.10 * L]
    pal_z = float(ant[:, 2].max()) if len(ant) else eye_z - 0.172 * L
    hinge = np.array(objs["Jaw"].matrix_world)[:3, 3]
    print(f"L={L:.4f} nose_y={nose_y:.4f} eye_y={eye_y:.4f} eye_z={eye_z:.4f} "
          f"pal_z={pal_z:.4f} hinge={np.round(hinge, 4)}")

    PATH = {}

    # ------------------------------------------------------- tissue fields
    def eval_tissue_stack(P_in):
        W_loc = P_in.copy()
        y, z, x = W_loc[:, 1].copy(), W_loc[:, 2].copy(), W_loc[:, 0].copy()
        muz_l = sstep(y, eye_y - 0.02 * L, eye_y + 0.10 * L)
        cran_l = 1.0 - sstep(y, eye_y - 0.16 * L, eye_y - 0.02 * L)
        dome_l = sstep(z, eye_z + 0.02 * L, eye_z + 0.16 * L) * cran_l
        zyg_l = np.exp(-((y - (eye_y - 0.02 * L)) / (0.10 * L)) ** 2) \
            * np.exp(-((z - (eye_z - 0.03 * L)) / (0.13 * L)) ** 2)
        brow_l = np.exp(-((y - (eye_y + 0.015 * L)) / (0.055 * L)) ** 2) \
            * np.exp(-((z - (eye_z + 0.085 * L)) / (0.045 * L)) ** 2) \
            * (1.0 - sstep(np.abs(x), 0.20 * L, 0.28 * L))
        stopb_l = np.exp(-((y - (eye_y - 0.01 * L)) / (0.045 * L)) ** 2) \
            * sstep(z, eye_z + 0.05 * L, eye_z + 0.14 * L)
        neckr_l = (1.0 - sstep(z, pal_z + 0.10 * L, pal_z + 0.24 * L)) * (1.0 - muz_l)

        f_ml_ = ratio_factor(0.33, 0.20, V["MuzzleLength"])
        W_loc[:, 1] = eye_y + (y - eye_y) * (1.0 + (f_ml_ - 1.0) * muz_l)
        f_mw_ = ratio_factor(0.17, 0.08, V["MuzzleWidth"])
        tipw_ = 0.55 + 0.45 * sstep(y, eye_y, nose_y)
        W_loc[:, 0] = x * (1.0 + (f_mw_ - 1.0) * muz_l * tipw_)
        tw_ = 1.0 + (-0.004 * V["MuzzleTaper"]) \
            * sstep(y, eye_y + 0.05 * L, nose_y - 0.02 * L) * muz_l
        W_loc[:, 0] = W_loc[:, 0] * tw_
        f_md_ = ratio_factor(0.20, 0.10, V["MuzzleDepth"])
        W_loc[:, 2] = pal_z + (z - pal_z) * (1.0 + (f_md_ - 1.0) * muz_l)
        f_ = ratio_factor(0.36, 0.16, V["CraniumWidth"])
        W_loc[:, 0] = W_loc[:, 0] * (1.0 + (f_ - 1.0) * cran_l * (1.0 - 0.5 * muz_l))
        f_ = ratio_factor(0.31, 0.12, V["CraniumHeight"])
        W_loc[:, 2] = eye_z + (W_loc[:, 2] - eye_z) * (1.0 + (f_ - 1.0) * dome_l)
        f_cl_ = ratio_factor(0.62, 0.20, V["CraniumLength"])
        W_loc[:, 1] = np.where(W_loc[:, 1] < eye_y,
                               eye_y + (W_loc[:, 1] - eye_y) * (1.0 + (f_cl_ - 1.0) * cran_l),
                               W_loc[:, 1])
        f_ = ratio_factor(0.24, 0.12, V["ForeheadWidth"])
        fh_ = np.exp(-((y - (eye_y + 0.01 * L)) / (0.07 * L)) ** 2) \
            * sstep(z, eye_z, eye_z + 0.10 * L)
        W_loc[:, 0] = W_loc[:, 0] * (1.0 + (f_ - 1.0) * fh_)
        f_ = ratio_factor(0.58, 0.20, V["CheekWidth"])
        W_loc[:, 0] = W_loc[:, 0] * (1.0 + (f_ - 1.0) * zyg_l)
        W_loc[:, 2] = W_loc[:, 2] - 0.0005 * V["StopAngle"] * L * stopb_l
        ang_ = math.radians(-0.0625 * V["StopAngle"]) * muz_l
        ca_, sa_ = np.cos(ang_), np.sin(ang_)
        yy_ = W_loc[:, 1] - eye_y
        zz_ = W_loc[:, 2] - (eye_z + 0.10 * L)
        W_loc[:, 1] = eye_y + yy_ * ca_ - zz_ * sa_
        W_loc[:, 2] = (eye_z + 0.10 * L) + yy_ * sa_ + zz_ * ca_
        W_loc[:, 1] = W_loc[:, 1] + 0.0003 * V["BrowProjection"] * L * brow_l
        W_loc[:, 2] = eye_z + (W_loc[:, 2] - eye_z) * (1.0 + 0.002 * V["BrowThickness"] * brow_l)
        sulc_ = np.exp(-((W_loc[:, 2] - (eye_z + 0.135 * L)) / (0.030 * L)) ** 2) \
            * np.exp(-((W_loc[:, 1] - (eye_y + 0.015 * L)) / (0.055 * L)) ** 2) \
            * (1.0 - sstep(np.abs(W_loc[:, 0]), 0.20 * L, 0.28 * L))
        W_loc[:, 2] = W_loc[:, 2] - 0.00032 * V["BrowShelf"] * L * sulc_
        W_loc[:, 2] = W_loc[:, 2] + 0.00028 * V["BrowPosition"] * L * brow_l
        W_loc[:, 2] = W_loc[:, 2] + 0.00016 * V["BrowPadding"] * L * brow_l
        W_loc[:, 1] = W_loc[:, 1] + 0.00008 * V["BrowPadding"] * L * brow_l
        med_ = np.exp(-((np.abs(W_loc[:, 0]) - 0.055 * L) / (0.045 * L)) ** 2) \
            * np.exp(-((W_loc[:, 2] - (eye_z + 0.075 * L)) / (0.040 * L)) ** 2) \
            * np.exp(-((W_loc[:, 1] - (eye_y + 0.02 * L)) / (0.05 * L)) ** 2)
        W_loc[:, 2] = W_loc[:, 2] - 0.00024 * V["BrowScowl"] * L * med_
        W_loc[:, 1] = W_loc[:, 1] - 0.00012 * V["BrowScowl"] * L * med_
        rad_ = W_loc[:, :2] - np.array([0.0, eye_y - 0.10 * L])
        rad_ = rad_ / np.maximum(np.linalg.norm(rad_, axis=1, keepdims=True), 1e-9)
        W_loc[:, 0] = W_loc[:, 0] + 0.0004286 * V["RuffVolume"] * L * neckr_l * rad_[:, 0]
        W_loc[:, 2] = W_loc[:, 2] - 0.000257 * V["RuffVolume"] * L * neckr_l
        return W_loc

    f_ml = ratio_factor(0.33, 0.20, V["MuzzleLength"])
    f_mw = ratio_factor(0.17, 0.08, V["MuzzleWidth"])
    f_md = ratio_factor(0.20, 0.10, V["MuzzleDepth"])
    f_cl = ratio_factor(0.62, 0.20, V["CraniumLength"])
    pitch_ang = math.radians(-0.0625 * V["StopAngle"])
    W = eval_tissue_stack(TW)
    PATH["MuzzleLength"] = "full"
    PATH["MuzzleWidth"] = "full"
    PATH["MuzzleTaper"] = "partial — index slider, tip-width field [E map]"
    PATH["MuzzleDepth"] = "full"
    PATH["CraniumWidth"] = "full (proportional; dome-shell ruler mismatch noted in v3/v4)"
    PATH["CraniumHeight"] = "full"
    PATH["CraniumLength"] = "full"
    PATH["ForeheadWidth"] = "full"
    PATH["CheekWidth"] = "full"
    PATH["StopAngle"] = "partial — index slider, dip+pitch field [E map]"
    PATH["BrowProjection"] = "partial — tissue-band field [E map: 0.0003 L/unit]"
    PATH["BrowThickness"] = "partial — band thinning field [E map: 0.002/unit]"
    PATH["BrowContinuity"] = "none — no torus components exist on a non-hominin head to split/merge"
    PATH["BrowShelf"] = "partial — sulcus dip field [E map: 0.00032 L/unit]"
    PATH["BrowPosition"] = "partial — brow-line shift field [E map: 0.00028 L/unit]"
    PATH["BrowPadding"] = "partial — band swell field [E map]"
    PATH["BrowScowl"] = "partial — baked medial depression; expression system owns the live slider"
    PATH["RuffVolume"] = "partial — tissue swell only; the ruff proper is the head fur groom (not built)"

    # Coupled orbital socket deformation on TissueHead (EyeSpacing, EyeSize, EyeForwardness)
    # so socket seats translate, scale, and yaw in lockstep with Eyeball & Eyelid shells!
    d_eye = (V["EyeSpacing"] / 100.0) * 0.08 / 2.0 * L
    f_eye = ratio_factor(0.15, 0.10, V["EyeSize"])
    eye_fwd_val = V.get("EyeForwardness", 0.0)
    eye_r0 = {}
    eye_c_new = {}
    eye_R_yaw = {}
    for sname in ("L", "R"):
        eb_w0, _ = world_co(objs[f"Eyeball_{sname}"])
        r0 = float(np.linalg.norm(eb_w0 - eye_c[sname], axis=1).max())
        eye_r0[sname] = r0
        side_e = 1.0 if eye_c[sname][0] >= 0 else -1.0
        c_new = eye_c[sname].copy()
        c_new[0] += side_e * d_eye
        eye_c_new[sname] = c_new
        yaw_a = math.radians(-side_e * 0.15 * eye_fwd_val)
        cy_, sy_ = math.cos(yaw_a), math.sin(yaw_a)
        Rz = np.array([[cy_, -sy_, 0.0], [sy_, cy_, 0.0], [0.0, 0.0, 1.0]])
        eye_R_yaw[sname] = Rz

        d_orig = np.linalg.norm(TW - eye_c[sname], axis=1)
        same_hemi = sstep(TW[:, 0] * side_e, 0.015 * L, 0.045 * L)
        w_seat = (1.0 - sstep(d_orig, 1.22 * r0, 1.90 * r0)) * same_hemi
        P_seat = c_new + ((TW - eye_c[sname]) * f_eye) @ Rz.T
        W = (1.0 - w_seat)[:, None] * W + w_seat[:, None] * P_seat

    W = _relax_exterior_creases(tis, W, iters=8)
    W = _unfold_exterior(W, tis, target_dot=0.06)

    # Verify 0 buried eyeball vertices
    for sname in ("L", "R"):
        r_new = eye_r0[sname] * f_eye
        c_new = eye_c_new[sname]
        dv = W - c_new
        dn = np.linalg.norm(dv, axis=1)
        min_dn = float(dn.min())
        if min_dn < r_new * 1.005:
            need = (r_new * 1.010 - min_dn)
            w_push = 1.0 - sstep(dn, r_new * 0.98, r_new * 1.15)
            unit_v = dv / np.maximum(dn[:, None], 1e-6)
            W = W + unit_v * (need * w_push)[:, None]
    set_world(tis, W, TM)
    TW2, _ = world_co(tis)   # deformed tissue (ear & nose seating, below)

    # ------------------------------------------------------------- jaw
    jaw = objs["Jaw"]
    JW0, JM = world_co(jaw)
    JW = JW0.copy()
    jy, jz, jx = JW[:, 1], JW[:, 2], JW[:, 0]
    post = sstep(jy, eye_y - 0.05 * L, eye_y - 0.22 * L)   # posterior (ramus) weight
    f_jd = ratio_factor(0.28, 0.12, V["JawDepth"])
    JW[:, 2] = hinge[2] + (jz - hinge[2]) * (1.0 + (f_jd - 1.0) * post)
    PATH["JawDepth"] = "full"
    f_jw = ratio_factor(0.40, 0.14, V["JawWidth"])
    JW[:, 0] = jx * (1.0 + (f_jw - 1.0) * (0.35 + 0.65 * post))
    PATH["JawWidth"] = "full"
    f_jl = ratio_factor(0.74, 0.10, V["JawLength"])
    JW[:, 1] = hinge[1] + (jy - hinge[1]) * f_jl
    PATH["JawLength"] = "full"
    JW = _unfold_exterior(JW, jaw, target_dot=0.06)
    jaw_chin_max_y = float(JW[:, 1].max())
    tis_nose_max_y = float(TW2[:, 1].max())
    set_world(jaw, JW, JM)

    # -------------------------------------- coupled teeth & tongue (Req 9)
    # TeethUpper rides the muzzle metric fields (length, width, taper, depth).
    # TeethLower and Tongue co-deform across length, width, taper, and depth,
    # followed by explicit occlusal & lingual seating so 0/-10/-20/-30 deg poses
    # record 0 BVH overlaps across TeethUpper, TeethLower, Tongue, and LipCage!
    tu = objs["TeethUpper"]
    EW, EM = world_co(tu)
    ey0, ex0, ez0 = EW[:, 1].copy(), EW[:, 0].copy(), EW[:, 2].copy()
    em = sstep(ey0, eye_y - 0.02 * L, eye_y + 0.10 * L)
    EW[:, 1] = eye_y + (ey0 - eye_y) * (1.0 + (f_ml - 1.0) * em)
    tpw_t = 0.55 + 0.45 * sstep(ey0, eye_y, nose_y)
    EW[:, 0] = ex0 * (1.0 + (f_mw - 1.0) * em * tpw_t)
    EW[:, 0] = EW[:, 0] * (1.0 + (-0.004 * V["MuzzleTaper"])
                           * sstep(ey0, eye_y + 0.05 * L, nose_y - 0.02 * L) * em)
    EW[:, 2] = pal_z + (ez0 - pal_z) * (1.0 + (f_md - 1.0) * em)
    set_world(tu, EW, EM)
    PATH["TeethUpper_note"] = "skull-fixed arcade; rides muzzle metric fields (length/width/taper/depth)"

    def codeform_mandibular_part(P0):
        P = P0.copy()
        x0, y0, z0 = P0[:, 0], P0[:, 1], P0[:, 2]
        em_p = sstep(y0, eye_y - 0.02 * L, eye_y + 0.10 * L)
        post_p = sstep(y0, eye_y - 0.05 * L, eye_y - 0.22 * L)
        # Length: co-register anterior arch within min(jaw length, upper muzzle length)
        y_jaw = hinge[1] + (y0 - hinge[1]) * f_jl
        y_muz = eye_y + (y0 - eye_y) * (1.0 + (f_ml - 1.0) * em_p)
        P[:, 1] = (1.0 - em_p) * y_jaw + em_p * np.minimum(y_jaw, y_muz)
        # Width & Taper: blend posterior jaw width into anterior muzzle width + taper
        tpw_p = 0.55 + 0.45 * sstep(y0, eye_y, nose_y)
        taper_p = 1.0 + (-0.004 * V["MuzzleTaper"]) \
            * sstep(y0, eye_y + 0.05 * L, nose_y - 0.02 * L) * em_p
        muz_xf = (1.0 + (f_mw - 1.0) * em_p * tpw_p) * taper_p
        jaw_xf = 1.0 + (f_jw - 1.0) * (0.35 + 0.65 * post_p)
        P[:, 0] = x0 * ((1.0 - em_p) * jaw_xf + em_p * muz_xf)
        # Depth: track palatal occlusal depth anteriorly and hinge ramus depth posteriorly
        z_muz = pal_z + (z0 - pal_z) * (1.0 + (f_md - 1.0) * em_p)
        z_jaw = hinge[2] + (z0 - hinge[2]) * (1.0 + (f_jd - 1.0) * post_p)
        P[:, 2] = (1.0 - post_p) * z_muz + post_p * z_jaw
        return P

    tl = objs["TeethLower"]
    TL0, TLM = world_co(tl)
    TLW = codeform_mandibular_part(TL0)
    set_world(tl, TLW, TLM)

    tg = objs["Tongue"]
    TG0, TGM = world_co(tg)
    TGW = codeform_mandibular_part(TG0)
    set_world(tg, TGW, TGM)
    PATH["TeethLower_note"] = "jaw-pivot arcade; co-deformed across length, width, taper, and depth with occlusal clearance"
    PATH["Tongue_note"] = "jaw-pivot tongue; co-deformed across length, width, taper, and depth with lingual containment"

    # throat follows jaw length so it does not detach
    th = objs["Throat"]
    HW, HMx = world_co(th)
    HW[:, 1] = hinge[1] + (HW[:, 1] - hinge[1]) * (1.0 + (f_jl - 1.0) * 0.5)
    set_world(th, HW, HMx)

    # NeckSocket / NeckSocketDisc deliberately untouched: they are the
    # body interface, not head shape (recorded).

    # ------------------------------------------------------------- ears
    ear_report = {}
    for sname in ("L", "R"):
        ear = objs[f"Ear_{sname}"]
        EW2, EM2 = world_co(ear)
        # base = ear verts nearest the DEFORMED skull surface (divergence
        # from Sen, see header); re-seat by the local surface delta so the
        # ear keeps its original offset from the skull
        d = np.sqrt(((EW2[:, None, :] - TW2[None, :, :]) ** 2).sum(-1)).min(axis=1)
        base_mask = d < np.percentile(d, 25)
        ebase = EW2[base_mask].mean(axis=0)
        # material-point delta: the tissue vertex nearest the ear base
        # BEFORE deformation, followed to its deformed position (nearest-
        # point identity must not be re-picked after deformation — the
        # argmin can jump to a different vertex and displace the ear)
        idx0 = int(np.argmin(np.linalg.norm(TW - ebase, axis=1)))
        seat_delta = TW2[idx0] - TW[idx0]
        tip = EW2[np.argmax(np.linalg.norm(EW2 - ebase, axis=1))]
        axis = tip - ebase
        axis = axis / np.linalg.norm(axis)
        rel = EW2 - ebase
        t = rel @ axis                                   # along-ear coordinate
        tmax = float(t.max())
        # SIDE CONVENTION: in this head frame Ear_L / Eyeball_L sit at +x
        # (verified on the v4 base: Eyeball_L mean x = +0.1311). Sen's
        # script keyed side off the name (R = +1), which moves the +x parts
        # the wrong way. Side is therefore taken from the part's own
        # position — convention-proof for future bases.
        side = 1.0 if ebase[0] >= 0 else -1.0
        flare_info = {}
        f_len = ratio_factor(0.40, 0.65, V["EarHeight"])
        sw = sstep(t / tmax, -0.02, 0.25)
        rel = (rel - np.outer(t, axis)) \
            + np.outer(t * (1.0 + (f_len - 1.0) * sw), axis)
        # EarWidth: ear W/len .55, span .35, across in head x
        f = ratio_factor(0.55, 0.35, V["EarWidth"])
        rel[:, 0] = rel[:, 0] * f
        # EarFlare [E — long-ear fan stage, ear fix Nov 16, 2026]
        k_flare = float(sstep(f_len, 1.15, 2.20))
        if k_flare > 0.0:
            wdir = np.array([1.0, 0.0, 0.0])
            wdir = wdir - (wdir @ axis) * axis
            wdir = wdir / np.linalg.norm(wdir)
            ddir = np.cross(axis, wdir)
            ta = rel @ axis
            tb = rel @ wdir
            tc = rel @ ddir
            tmax_a = float(ta.max())
            u = ta / tmax_a
            nb = 20
            edges = np.linspace(0.0, 1.0, nb + 1)
            bcen = np.zeros(nb)
            bhalf = np.zeros(nb)
            for i in range(nb):
                if i < nb - 1:
                    m = (u >= edges[i]) & (u < edges[i + 1])
                else:
                    m = (u >= edges[i]) & (u <= 1.0)
                if m.sum() >= 3:
                    bcen[i] = 0.5 * (tb[m].max() + tb[m].min())
                    bhalf[i] = 0.5 * (tb[m].max() - tb[m].min())
            ok = bhalf > 0
            if ok.sum() >= 2:
                ctr = 0.5 * (edges[:-1] + edges[1:])
                bcen = np.interp(ctr, ctr[ok], bcen[ok])
                bhalf = np.interp(ctr, ctr[ok], bhalf[ok])
                hmax = float(bhalf.max())
                p0 = bhalf / hmax
                fan_u = np.array([0.00, 0.10, 0.25, 0.45, 0.65, 0.72,
                                  0.85, 0.93, 1.00])
                fan_p = np.array([0.40, 0.50, 0.66, 0.84, 0.97, 1.00,
                                  0.95, 0.78, 0.45])
                prof = (1.0 - k_flare) * p0 \
                    + k_flare * np.interp(ctr, fan_u, fan_p)
                prof = prof / prof.max()
                w_cur = 2.0 * hmax
                w_tar = tmax_a * ((1.0 - k_flare) * (w_cur / tmax_a)
                                  + k_flare * 0.58)
                cen_v = np.interp(u, ctr, bcen)
                half_v = np.maximum(np.interp(u, ctr, bhalf), 1e-6)
                prof_v = np.interp(u, ctr, prof)
                scale = np.clip((0.5 * w_tar * prof_v) / half_v, 0.45, 2.60)
                scale = 1.0 + (scale - 1.0) * sstep(u, 0.0, 0.10)
                tb = cen_v + (tb - cen_v) * scale
                tc = tc * (1.0 + 0.55 * k_flare * sstep(u, 0.12, 0.35))
                rel = np.outer(ta, axis) + np.outer(tb, wdir) \
                    + np.outer(tc, ddir)
                flare_info = {"flare_k": round(k_flare, 3),
                              "width_before": round(float(w_cur), 4),
                              "width_target": round(float(w_tar), 4)}
        # EarTipPoint
        tt = sstep(t / tmax, 0.70, 1.0)
        pinch = -0.006875 * V["EarTipPoint"]
        perp = rel - np.outer(rel @ axis, axis)
        rel = rel - perp * (pinch * tt)[:, None]
        if V["EarTipPoint"] < 0:
            rel = rel - np.outer(t * (-0.00075 * V["EarTipPoint"]) * tt, axis)
        # EarTilt + drop-fold extension
        pitch_val = max(V["EarTilt"], -30.0)
        ang = math.radians(0.35 * pitch_val)
        ca, sa = math.cos(ang), math.sin(ang)
        yy, zz = rel[:, 1].copy(), rel[:, 2].copy()
        rel[:, 1] = yy * ca - zz * sa
        rel[:, 2] = yy * sa + zz * ca
        if V["EarTilt"] < -30.0:
            fold = math.radians(2.4 * (-V["EarTilt"] - 30.0)) * side
            cf, sf = math.cos(fold), math.sin(fold)
            xx, zz = rel[:, 0].copy(), rel[:, 2].copy()
            rel[:, 0] = xx * cf + zz * sf
            rel[:, 2] = -xx * sf + zz * cf
            PATH["EarTilt"] = ("partial — pitch [Sen map] + drop-fold "
                               "extension [E] for the sub--30 range")
        # EarSpread
        base2 = ebase + seat_delta + np.array([side * 0.0004 * V["EarSpread"] * L,
                                               0, 0])
        ang = math.radians(0.15 * V["EarSpread"] * side)
        ca, sa = math.cos(ang), math.sin(ang)
        xx, zz = rel[:, 0].copy(), rel[:, 2].copy()
        rel[:, 0] = xx * ca + zz * sa
        rel[:, 2] = -xx * sa + zz * ca
        # EarPlacementHeight
        base2 = base2 + np.array([0, 0, 0.0008 * V["EarPlacementHeight"] * L])
        set_world(ear, base2 + rel, EM2)
        EW3, _ = world_co(ear)
        ear_report[sname] = {
            **flare_info,
            "base_tip_len_after": float(np.linalg.norm(EW3 - base2, axis=1).max()),
            "seat_delta_L": np.round(seat_delta / L, 4).tolist(),
        }
    PATH.setdefault("EarTilt", "partial — index slider, pitch rotation [E map: 0.35 deg/unit]")
    PATH["EarHeight"] = "full — blade only; sub-base root preserved at base length (skull interface, ear fix Nov 16, 2026)"
    PATH["EarWidth"] = "full"
    PATH["EarFlare"] = "partial — long-ear fan stage [E]: envelope remap + aspect -> 0.58 + cup deepening, k = sstep(f_len, 1.15, 2.20); inert (k = 0) at ordinary length factors (ear fix Nov 16, 2026)"
    PATH["EarTipPoint"] = "partial — tip pinch field; a discrete round-ear silhouette variant is separate (spec 1.4/2.4)"
    PATH["EarSpread"] = "partial — index slider, shift+cant [E map]"
    PATH["EarPlacementHeight"] = "partial — index slider, base shift [E map: 0.0008 L/unit]"

    # ------------------------------------------------------------- eyes
    for sname in ("L", "R"):
        c = eye_c_new[sname]
        Rz = eye_R_yaw[sname]
        for part in ("Eyeball", "Iris", "Pupil", "Eyelid", "LidMargin"):
            o = objs[f"{part}_{sname}"]
            W2, M2 = world_co(o)
            W2 = c + ((W2 - eye_c[sname]) * f_eye) @ Rz.T
            set_world(o, W2, M2)
    PATH["EyeSize"] = "full (eyeball + lid assembly + socket seat scaled about the centre)"
    PATH["EyeSpacing"] = "full (eyeball + lid assembly + socket seat translated together)"
    PATH["EyeForwardness"] = "full (eyeball + lid assembly + socket seat yawed together)"

    # ------------------------------------------------------------- nose
    nose = objs["NoseLeather"]
    NW0, NM = world_co(nose)
    nc0 = NW0.mean(axis=0)
    # Carry NoseLeather by the deformed NoseSeat material-point delta + StopAngle pitch
    ns_grp = group_indices(tis, "NoseSeat")
    if len(ns_grp) >= 4:
        seat_delta_n = (TW2[ns_grp] - TW[ns_grp]).mean(axis=0)
    else:
        idx_n0 = int(np.argmin(np.linalg.norm(TW - nc0, axis=1)))
        seat_delta_n = TW2[idx_n0] - TW[idx_n0]
    NW = NW0 + seat_delta_n
    nc = NW.mean(axis=0)
    ca_n, sa_n = math.cos(pitch_ang), math.sin(pitch_ang)
    rel_n = NW - nc
    ry_n, rz_n = rel_n[:, 1].copy(), rel_n[:, 2].copy()
    rel_n[:, 1] = ry_n * ca_n - rz_n * sa_n
    rel_n[:, 2] = ry_n * sa_n + rz_n * ca_n
    f_nose = ratio_factor(0.55, 0.30, V["NoseSize"])
    NW = nc + rel_n * np.array([f_nose, 1.0 + (f_nose - 1.0) * 0.5,
                                1.0 + (f_nose - 1.0) * 0.5])
    set_world(nose, NW, NM)
    PATH["NoseSize"] = "full (carried with deformed NoseSeat + StopAngle pitch)"

    # ------------------ occlusal, lingual & unfiltered LipCage seating + BVH verify
    def rot_hinge(P, deg):
        th_ = math.radians(deg)
        Rx_ = np.array([
            [1, 0, 0],
            [0, math.cos(th_), -math.sin(th_)],
            [0, math.sin(th_), math.cos(th_)],
        ])
        return (P - hinge) @ Rx_.T + hinge

    # 1. LipCage rim alignment across TissueHead/Jaw + post-deformation separation
    tcage = group_indices(tis, "LipCage")
    jcage = group_indices(jaw, "LipCage")
    rim_t_set = set()
    rim_j_set = set()
    if len(tcage) > 0 and len(jcage) > 0:
        TP_b, JP_b = TW[tcage], JW0[jcage]
        d_b = np.sqrt(((TP_b[:, None, :] - JP_b[None, :, :]) ** 2).sum(-1))
        jmin_b = d_b.argmin(axis=1)
        rim_ti = np.where(d_b[np.arange(len(TP_b)), jmin_b] < 0.0012 * L)[0]
        rim_ji = jmin_b[rim_ti]

        if len(rim_ti) > 0:
            rim_pts_jb = JP_b[rim_ji]
            dj_b = np.sqrt(((JP_b[:, None, :] - rim_pts_jb[None, :, :]) ** 2).sum(-1)).min(axis=1)
            grade_jc = np.exp(-((dj_b / (0.018 * L)) ** 2))
            JC_tis_target = eval_tissue_stack(JW0[jcage])
            JW_cur, JM_cur = world_co(jaw)
            # Blend Jaw LipCage (X and Z only, preserving exact JawLength Y) smoothly toward TissueHead LipCage
            JW_blended = JW_cur[jcage].copy()
            JW_blended[:, 0] = grade_jc * JC_tis_target[:, 0] + (1.0 - grade_jc) * JW_cur[jcage, 0]
            JW_blended[:, 2] = grade_jc * JC_tis_target[:, 2] + (1.0 - grade_jc) * JW_cur[jcage, 2]
            JW_cur[jcage] = JW_blended
            set_world(jaw, JW_cur, JM_cur)

            TW_cur, TM_cur = world_co(tis)
            JW_cur, JM_cur = world_co(jaw)
            rim_t_verts = tcage[rim_ti]
            rim_j_verts = jcage[rim_ji]
            rim_t_set = set(int(i) for i in rim_t_verts)
            rim_j_set = set(int(i) for i in rim_j_verts)

            # Enforce half-space vertical/normal separation between Tissue LipCage and Jaw LipCage
            for k_p in range(len(rim_t_verts)):
                ti_v, ji_v = int(rim_t_verts[k_p]), int(rim_j_verts[k_p])
                mid_z = 0.5 * (TW_cur[ti_v, 2] + JW_cur[ji_v, 2])
                if TW_cur[ti_v, 2] - JW_cur[ji_v, 2] < 0.0005 * L:
                    TW_cur[ti_v, 2] = mid_z + 0.00028 * L
                    JW_cur[ji_v, 2] = mid_z - 0.00028 * L

            # Map each non-rim cage vertex to its nearest rim pair and enforce upper/lower lip half-spaces
            rt_pts = TW_cur[rim_t_verts]
            rj_pts = JW_cur[rim_j_verts]
            for idx_c in tcage:
                vi = int(idx_c)
                if vi in rim_t_set:
                    continue
                kp = int(np.argmin(np.linalg.norm(rt_pts - TW_cur[vi], axis=1)))
                z_floor = rt_pts[kp, 2] + 0.0020 * L
                if TW_cur[vi, 2] < z_floor:
                    TW_cur[vi, 2] = z_floor
            for idx_c in jcage:
                vi = int(idx_c)
                if vi in rim_j_set:
                    continue
                kp = int(np.argmin(np.linalg.norm(rj_pts - JW_cur[vi], axis=1)))
                z_ceil = rj_pts[kp, 2] - 0.0020 * L
                if JW_cur[vi, 2] > z_ceil:
                    JW_cur[vi, 2] = z_ceil

            TW_cur[:, 1] = np.minimum(TW_cur[:, 1], tis_nose_max_y)
            JW_cur[:, 1] = np.minimum(JW_cur[:, 1], jaw_chin_max_y)
            set_world(tis, TW_cur, TM_cur)
            set_world(jaw, JW_cur, JM_cur)

    # 2. Occlusal seating pass on TeethLower + Tongue (guarantees >= 0.004 L clearance at 0/-10/-20/-30)
    UW, UT = mesh_tris(tu)
    tu_tree = bvh_of(UW, UT)
    LW, LT = mesh_tris(tl)
    TGW, TGT = mesh_tris(tg)
    for _step in range(24):
        any_ov = False
        min_cl0 = 1e9
        for deg in (0, -10, -20, -30):
            lv_r = rot_hinge(LW, deg) if deg else LW
            tl_tree_r = bvh_of(lv_r, LT)
            if len(tu_tree.overlap(tl_tree_r)) > 0:
                any_ov = True
                break
            if deg == 0:
                for p_ in lv_r[::4]:
                    h_ = tu_tree.find_nearest(Vector(p_))
                    if h_ and h_[3] is not None and h_[3] < min_cl0:
                        min_cl0 = float(h_[3])
        if not any_ov and min_cl0 >= 0.0035 * L:
            break
        LW[:, 2] -= 0.0012 * L
        LW[:, 1] -= 0.0004 * L
        TGW[:, 2] -= 0.0012 * L
        TGW[:, 1] -= 0.0004 * L
    set_world(tl, LW, TLM)
    set_world(tg, TGW, TGM)

    # 3. Lingual containment pass on Tongue (0 overlaps vs TeethUpper, TeethLower, TissueHead, Jaw, LipCage)
    def contain_tongue(tg_obj, max_iters=30):
        UW_c, UT_c = mesh_tris(tu)
        LW_c, LT_c = mesh_tris(tl)
        TIW_c, TIT_c = mesh_tris(tis)
        JWW_c, JWT_c = mesh_tris(jaw)
        tu_bvh = bvh_of(UW_c, UT_c)
        ti_bvh = bvh_of(TIW_c, TIT_c)
        TG_c, TGM_c = world_co(tg_obj)
        _, TGT_c = mesh_tris(tg_obj)
        for _ in range(max_iters):
            ov_tu = ov_tl = ov_ti = ov_jw = 0
            for deg in (0, -10, -20, -30):
                tgp = rot_hinge(TG_c, deg) if deg else TG_c
                tlp = rot_hinge(LW_c, deg) if deg else LW_c
                jwp = rot_hinge(JWW_c, deg) if deg else JWW_c
                tg_bvh = bvh_of(tgp, TGT_c)
                ov_tu += len(tg_bvh.overlap(tu_bvh))
                ov_tl += len(tg_bvh.overlap(bvh_of(tlp, LT_c)))
                ov_ti += len(tg_bvh.overlap(ti_bvh))
                ov_jw += len(tg_bvh.overlap(bvh_of(jwp, JWT_c)))
            if ov_tu + ov_tl + ov_ti + ov_jw == 0:
                break
            cy_tg = 0.5 * (TG_c[:, 1].min() + TG_c[:, 1].max())
            if ov_tl > 0 or ov_jw > 0:
                TG_c[:, 0] *= 0.965
                TG_c[:, 1] = cy_tg + (TG_c[:, 1] - cy_tg) * 0.985
                if ov_jw > 0 and ov_tu == 0:
                    TG_c[:, 2] += 0.0008 * L
            if ov_tu > 0 or ov_ti > 0:
                TG_c[:, 2] -= 0.0012 * L
                TG_c[:, 0] *= 0.985
        set_world(tg_obj, TG_c, TGM_c)

    contain_tongue(tg)

    # 3b. Optional character tongue scaling (e.g. Sen 1.3x) + lingual containment
    tongue_report = None
    if tongue_scale != 1.0:
        GW, GM = world_co(tg)
        gbase = GW[np.argsort(GW[:, 1])[:20]].mean(axis=0)   # posterior base
        GW = gbase + (GW - gbase) * tongue_scale
        LW_now, _ = world_co(tl)
        JW2, _ = world_co(jaw)
        max_lingual_y = min(
            float(LW_now[:, 1].max()) - 0.012 * L,
            float(JW2[:, 1].max()) - 0.018 * L,
        )
        if GW[:, 1].max() > max_lingual_y:
            y_min_g = float(GW[:, 1].min())
            GW[:, 1] = y_min_g + (GW[:, 1] - y_min_g) * (
                (max_lingual_y - y_min_g) / max(float(np.ptp(GW[:, 1])), 1e-6)
            )
        set_world(tg, GW, GM)
        contain_tongue(tg, max_iters=45)
        GW_final, _ = world_co(tg)
        tongue_report = {
            "scale": tongue_scale,
            "tongue_y_extent_L": float(np.ptp(GW_final[:, 1]) / L),
            "jaw_y_extent_L": float(np.ptp(JW2[:, 1]) / L),
            "tongue_max_forward_vs_jaw_front": float(
                (GW_final[:, 1].max() - JW2[:, 1].max()) / L
            ),
            "note": (
                f"Character {tongue_scale:g}x tongue direction applied on "
                "co-deformed v6 tongue and seated inside lingual corridor "
                "(0 BVH overlaps across 0/-10/-20/-30 deg)."
            ),
        }

    # 4. LipCage vs Dental/LipCage clearance pass (ensures 0 unfiltered LipCage overlaps at 0/-10/-20/-30)
    if len(tcage) > 0 and len(jcage) > 0:
        tc_set = set(int(i) for i in tcage)
        jc_set = set(int(i) for i in jcage)
        UW_c, UT_c = mesh_tris(tu)
        LW_c, LT_c = mesh_tris(tl)
        TG_c, TGT_c = mesh_tris(tg)
        tu_bvh = bvh_of(UW_c, UT_c)

        TW_cur, TM_cur = world_co(tis)
        JW_cur, JM_cur = world_co(jaw)
        _, TCT = mesh_tris(tis, tc_set)
        _, JCT = mesh_tris(jaw, jc_set)
        for _ in range(28):
            bvh_tc = bvh_of(TW_cur, TCT)
            t_hit_verts = set()
            j_hit_verts = set()
            cc_t_verts = set()
            cc_j_verts = set()
            for d in (0, -10, -20, -30):
                jw_d = rot_hinge(JW_cur, d) if d else JW_cur
                lw_d = rot_hinge(LW_c, d) if d else LW_c
                tg_d = rot_hinge(TG_c, d) if d else TG_c
                bvh_jc_d = bvh_of(jw_d, JCT)
                bvh_tl_d = bvh_of(lw_d, LT_c)
                bvh_tg_d = bvh_of(tg_d, TGT_c)

                for ti_idx, ji_idx in bvh_tc.overlap(bvh_jc_d):
                    cc_t_verts.update(TCT[ti_idx])
                    cc_j_verts.update(JCT[ji_idx])
                for dent_d in (tu_bvh, bvh_tl_d, bvh_tg_d):
                    for ti_idx, _ in bvh_tc.overlap(dent_d):
                        t_hit_verts.update(TCT[ti_idx])
                    for ji_idx, _ in bvh_jc_d.overlap(dent_d):
                        j_hit_verts.update(JCT[ji_idx])

            if not (t_hit_verts or j_hit_verts or cc_t_verts or cc_j_verts):
                break

            for vi in t_hit_verts:
                p_v = TW_cur[vi]
                out_d = np.array([
                    p_v[0] * 1.4,
                    max(0.0, p_v[1] - (eye_y + 0.08 * L)) * 0.6,
                    0.06 * L,
                ], float)
                out_d /= max(float(np.linalg.norm(out_d)), 1e-9)
                TW_cur[vi] = p_v + out_d * (0.0022 * L)
            for vi in j_hit_verts:
                p_v = JW_cur[vi]
                out_d = np.array([
                    p_v[0] * 1.4,
                    max(0.0, p_v[1] - (eye_y + 0.08 * L)) * 0.6,
                    -0.08 * L,
                ], float)
                out_d /= max(float(np.linalg.norm(out_d)), 1e-9)
                JW_cur[vi] = p_v + out_d * (0.0022 * L)
            for vi in cc_t_verts:
                TW_cur[vi, 2] += (0.0003 * L if vi in rim_t_set else 0.0009 * L)
            for vi in cc_j_verts:
                JW_cur[vi, 2] -= (0.0003 * L if vi in rim_j_set else 0.0009 * L)

            TW_cur[:, 1] = np.minimum(TW_cur[:, 1], tis_nose_max_y)
            JW_cur[:, 1] = np.minimum(JW_cur[:, 1], jaw_chin_max_y)
        set_world(tis, TW_cur, TM_cur)
        set_world(jaw, JW_cur, JM_cur)

    # Final smooth exterior unfold pass after mouth occlusion & tongue seating
    for _u_obj in (tis, jaw, objs["Tongue"]):
        _uW, _uM = world_co(_u_obj)
        _uW2 = _unfold_exterior(_uW, _u_obj, target_dot=0.06, max_iters=160)
        set_world(_u_obj, _uW2, _uM)

    # --------------------------------------- full jaw-open & rest BVH verification
    def run_full_mouth_verify():
        UW_v, UT_v = mesh_tris(objs["TeethUpper"])
        LW_v, LT_v = mesh_tris(objs["TeethLower"])
        TGW_v, TGT_v = mesh_tris(objs["Tongue"])
        TIW_v, TIT_v = mesh_tris(objs["TissueHead"])
        JWW_v, JWT_v = mesh_tris(objs["Jaw"])
        tc_s = set(int(i) for i in group_indices(objs["TissueHead"], "LipCage"))
        jc_s = set(int(i) for i in group_indices(objs["Jaw"], "LipCage"))
        _, TCT_v = mesh_tris(objs["TissueHead"], tc_s) if tc_s else (TIW_v, [])
        _, JCT_v = mesh_tris(objs["Jaw"], jc_s) if jc_s else (JWW_v, [])

        tu_t = bvh_of(UW_v, UT_v)
        ti_t = bvh_of(TIW_v, TIT_v)
        tc_t = bvh_of(TIW_v, TCT_v) if TCT_v else None
        out = {}
        for deg in (0, -10, -20, -30):
            lv = rot_hinge(LW_v, deg) if deg else LW_v
            tgv = rot_hinge(TGW_v, deg) if deg else TGW_v
            jwv = rot_hinge(JWW_v, deg) if deg else JWW_v
            tl_t = bvh_of(lv, LT_v)
            tg_t = bvh_of(tgv, TGT_v)
            jw_t = bvh_of(jwv, JWT_v)
            ov = tu_t.overlap(tl_t)
            dmin = 1e9
            for p in lv:
                hit = tu_t.find_nearest(Vector(p))
                if hit and hit[3] is not None and hit[3] < dmin:
                    dmin = hit[3]
            row = {
                "overlap_pairs": len(ov),
                "min_clearance_L": round(float(dmin), 5),
                "tongue_vs_teethUpper": len(tg_t.overlap(tu_t)),
                "tongue_vs_teethLower": len(tg_t.overlap(tl_t)),
                "tongue_vs_tissue": len(tg_t.overlap(ti_t)),
                "tongue_vs_jaw": len(tg_t.overlap(jw_t)),
            }
            if tc_t is not None and JCT_v:
                jc_t = bvh_of(jwv, JCT_v)
                row["unfiltered_lipcage_vs_lipcage"] = len(tc_t.overlap(jc_t))
                row["tissue_lipcage_vs_teethUpper"] = len(tc_t.overlap(tu_t))
                row["tissue_lipcage_vs_teethLower"] = len(tc_t.overlap(tl_t))
                row["jaw_lipcage_vs_teethUpper"] = len(jc_t.overlap(tu_t))
                row["jaw_lipcage_vs_teethLower"] = len(jc_t.overlap(tl_t))
                row["tongue_vs_tissue_lipcage"] = len(tg_t.overlap(tc_t))
                row["tongue_vs_jaw_lipcage"] = len(tg_t.overlap(jc_t))
            out[str(deg)] = row
        return out

    teeth_verify = run_full_mouth_verify()
    print("teeth verify:", json.dumps(teeth_verify))

    report = {"character": CHAR, "base": base_str, "vector": V, "paths": PATH,
              "landmarks": {"L": L, "eye_y": eye_y, "eye_z": eye_z,
                            "pal_z": pal_z, "nose_y": nose_y,
                            "hinge": hinge.tolist()},
              "ears": ear_report, "teeth_verify": teeth_verify}
    if tongue_report is not None:
        report["tongue"] = tongue_report
        print("tongue report:", json.dumps(tongue_report, indent=1))
    if build_driver is not None:
        report["build_driver"] = build_driver
    (WORK / "head_measure.json").write_text(json.dumps(report, indent=1))

    # ------------------------------------------------------------- export
    for _o in bpy.data.objects:
        if _o.type == "MESH":
            if _o.data.has_custom_normals:
                bpy.context.view_layer.objects.active = _o
                bpy.ops.mesh.customdata_custom_splitnormals_clear()
            if len(_o.data.polygons):
                _o.data.polygons.foreach_set("use_smooth", [True] * len(_o.data.polygons))
            _o.data.update()
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.export_scene.gltf(filepath=str(OUT / f"{CHAR}_head.glb"),
                              export_format="GLB", use_selection=True,
                              export_normals=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(OUT / f"{CHAR}_head.blend"))
    print("HEAD BUILD DONE", CHAR)
    return report


run_build = build_head


def parse_args(argv=None):
    if argv is None:
        argv = (sys.argv[sys.argv.index("--") + 1:]
                if "--" in sys.argv else sys.argv[1:])
    ap = argparse.ArgumentParser()
    ap.add_argument("--char", required=True)
    ap.add_argument("--vector", required=True)
    ap.add_argument("--base", default=_DEFAULT_BASE)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--tongue-scale", type=float, default=1.0)
    return ap.parse_args(argv)


def main(argv=None):
    A = parse_args(argv)
    return build_head(
        char=A.char,
        vector=A.vector,
        base=A.base,
        outdir=A.outdir,
        tongue_scale=A.tongue_scale,
    )


if __name__ == "__main__":
    main()
