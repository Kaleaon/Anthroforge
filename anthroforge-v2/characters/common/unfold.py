#!/usr/bin/env python3
"""Shared exterior dihedral-crease unfolding solver for character head scripts.

Provides ``unfold_exterior_mesh`` (pure-NumPy + ``SpatialIndex``, zero ``bpy``
dependency) and ``unfold_exterior_object`` (thin Blender mesh object adapter
with optional LipCage row detection via ``v2_common.geom.detect_lipcage_rows``).
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import sys

import numpy as np

_CHARS_DIR = str(Path(__file__).resolve().parent.parent)
_V2 = str(Path(__file__).resolve().parents[2])
for _p in (_CHARS_DIR, _V2):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from common.spatial import SpatialIndex  # noqa: E402
from v2_common.geom import (  # noqa: E402
    detect_lipcage_rows,
    dihedral_dots,
    vertex_dihedral_loss,
)


def unfold_exterior_mesh(
    W_in,
    F_in,
    cage_idx=None,
    pin_idx=None,
    target_dot=0.06,
    max_iters=80,
    step_scale=0.0003,
    fallback_pass=True,
    pass2_pin_idx=None,
    pass2_min_iters=160,
    lap_every=4,
    lap_weight=0.25,
    skip_degenerate=True,
):
    """Unfold exterior dihedral creases on a triangulated mesh ``(W_in, F_in)``.

    Parameters
    ----------
    W_in : array-like of shape (N, 3)
        Input vertex positions in world space.
    F_in : array-like of shape (M, 3)
        Triangle vertex index array.
    cage_idx : iterable of int or None
        Optional LipCage vertex indices whose interior faces are excluded from
        the exterior fold check.
    pin_idx : iterable of int or None
        Additional vertex indices pinned during pass 1 (and by default during
        pass 2 unless ``pass2_pin_idx`` is explicitly provided).
    target_dot : float
        Minimum target unit-normal dot product across interior exterior edges.
    max_iters : int
        Maximum gradient-descent iterations for pass 1.
    step_scale : float
        Gradient step multiplier ``step_scale * ||grad||`` (clamped to
        ``0.0006`` in pass 1 and ``0.0012`` in pass 2).
    fallback_pass : bool
        If ``True``, run a second pass that relaxes boundary pins and applies
        periodic local Laplacian smoothing when pass 1 does not reach
        ``target_dot``.
    pass2_pin_idx : iterable of int or None
        Explicit pin set for pass 2. When ``None``, defaults to
        ``pin_idx | extremum_pins`` (dropping boundary pins only).
    pass2_min_iters : int
        Minimum iteration budget for pass 2 (runs ``max(pass2_min_iters, max_iters)``).
    lap_every : int
        Apply local Laplacian smoothing every ``lap_every`` iterations in pass 2.
    lap_weight : float
        Laplacian smoothing blend weight in pass 2.
    skip_degenerate : bool
        If ``True``, ignore degenerate triangles (repeated vertex indices) when
        building edge adjacency.
    """
    W_arr = np.asarray(W_in, dtype=np.float64)
    F_arr = np.asarray(F_in, dtype=np.int64)
    if len(F_arr) == 0:
        return W_arr.copy()

    cset = set(int(i) for i in cage_idx) if cage_idx is not None else set()
    cface = (
        [all(int(v) in cset for v in t) for t in F_arr]
        if cset
        else [False] * len(F_arr)
    )

    ef = defaultdict(list)
    for fi, (a, b, c) in enumerate(F_arr):
        if skip_degenerate and (a == b or b == c or c == a):
            continue
        for u, v in ((a, b), (b, c), (c, a)):
            ef[(min(int(u), int(v)), max(int(u), int(v)))].append(fi)

    bnd = {v for e, fs in ef.items() if len(fs) != 2 for v in e}
    pin_set = set(int(i) for i in pin_idx) if pin_idx is not None else set()
    extremum_pins = set()
    for ax in range(3):
        extremum_pins.add(int(np.argmax(W_arr[:, ax])))
        extremum_pins.add(int(np.argmin(W_arr[:, ax])))
    pins = bnd | pin_set | extremum_pins

    e0_l, e1_l = [], []
    v2e = defaultdict(list)
    for fs in ef.values():
        if len(fs) == 2 and not (cface[fs[0]] or cface[fs[1]]):
            ei = len(e0_l)
            t0, t1 = F_arr[fs[0]], F_arr[fs[1]]
            e0_l.append(t0)
            e1_l.append(t1)
            for v in (
                int(t0[0]), int(t0[1]), int(t0[2]),
                int(t1[0]), int(t1[1]), int(t1[2]),
            ):
                if not v2e[v] or v2e[v][-1] != ei:
                    v2e[v].append(ei)
    if not e0_l:
        return W_arr.copy()

    E0 = np.array(e0_l, dtype=np.int64)
    E1 = np.array(e1_l, dtype=np.int64)
    v2e_a = {v: np.array(es, dtype=np.int64) for v, es in v2e.items()}

    W_out = W_arr.copy()
    if float(dihedral_dots(W_out, E0, E1).min()) >= target_dot:
        return W_out

    mirrored_q = W_out.copy()
    mirrored_q[:, 0] = -mirrored_q[:, 0]
    dists, nearest_idx = SpatialIndex(W_out).query(mirrored_q)
    mirror = {
        int(i): int(mv)
        for i, (mv, dm) in enumerate(zip(nearest_idx, dists))
        if dm < 5e-3
    }

    margin_t = target_dot + 0.06
    eps = 1e-5

    passes = [(pins, max_iters, False)]
    adj_u = None
    if fallback_pass:
        adj_u = defaultdict(set)
        for a, b, c in F_arr:
            adj_u[int(a)].update((int(b), int(c)))
            adj_u[int(b)].update((int(a), int(c)))
            adj_u[int(c)].update((int(a), int(b)))
        p2_pins = (
            set(int(i) for i in pass2_pin_idx)
            if pass2_pin_idx is not None
            else (pin_set | extremum_pins)
        )
        passes.append((p2_pins, max(pass2_min_iters, max_iters), True))

    for pass_pins, pass_iters, allow_lap in passes:
        if float(dihedral_dots(W_out, E0, E1).min()) >= target_dot:
            break
        for it in range(pass_iters):
            ds = dihedral_dots(W_out, E0, E1)
            if float(ds.min()) >= target_dot:
                break
            bad_ei = np.where(ds < target_dot)[0]
            bad = (
                set(int(x) for x in E0[bad_ei].ravel())
                | set(int(x) for x in E1[bad_ei].ravel())
            )
            cand = bad - pass_pins
            for v in list(cand):
                if v in mirror and mirror[v] not in pass_pins:
                    cand.add(mirror[v])
            if not cand:
                break

            if allow_lap and lap_every > 0 and it % lap_every == 0:
                lap_set = (
                    cand | {nb for v in cand for nb in adj_u.get(v, ())}
                ) - pass_pins
                lap_upd = {}
                for v in lap_set:
                    nbs = adj_u.get(v)
                    if nbs:
                        avg = W_out[list(nbs)].mean(axis=0)
                        lap_upd[v] = W_out[v] + lap_weight * (avg - W_out[v])
                for v, np_v in lap_upd.items():
                    W_out[v] = np_v

            grad = {}
            max_step = 0.0012 if allow_lap else 0.0006
            for v in cand:
                if v not in v2e_a:
                    continue
                gv = np.zeros(3)
                for ax in range(3):
                    st = np.zeros(3)
                    st[ax] = eps
                    gv[ax] = (
                        vertex_dihedral_loss(
                            W_out, v, W_out[v] + st, E0, E1, v2e_a, margin_t
                        )
                        - vertex_dihedral_loss(
                            W_out, v, W_out[v] - st, E0, E1, v2e_a, margin_t
                        )
                    ) / (2 * eps)
                gn = float(np.linalg.norm(gv))
                if gn > 1e-9:
                    grad[v] = gv / gn * min(max_step, step_scale * gn)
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
                    m = (
                        0.5
                        * (
                            W_out[v]
                            + np.array([-W_out[mv][0], W_out[mv][1], W_out[mv][2]])
                        )
                        if mv in grad
                        else W_out[v]
                    )
                    W_out[v] = m
                    W_out[mv] = np.array([-m[0], m[1], m[2]])
                    done.add(v)
                    done.add(mv)
    return W_out


def unfold_exterior_object(
    W_in,
    o,
    cage_idx=None,
    pin_idx=None,
    detect_lipcage=True,
    target_dot=0.06,
    max_iters=80,
    step_scale=0.0003,
    fallback_pass=True,
    pass2_pin_idx=None,
    pass2_min_iters=160,
    lap_every=4,
    lap_weight=0.25,
    skip_degenerate=True,
):
    """Triangulate ``o.data.polygons``, optionally detect LipCage rows, and
    delegate to :func:`unfold_exterior_mesh`."""
    tris = np.array(
        [
            (p.vertices[0], p.vertices[k], p.vertices[k + 1])
            for p in o.data.polygons
            for k in range(1, len(p.vertices) - 1)
        ],
        dtype=np.int64,
    )
    if not len(tris):
        return np.asarray(W_in, dtype=np.float64).copy()

    if detect_lipcage and cage_idx is None:
        rows = detect_lipcage_rows(tris)
        cage_idx = {v for r in rows for v in r} if rows else set()
        pin_cage = {v for r in rows[:3] for v in r} if rows else set()
        pin_idx = pin_cage | (
            set(int(i) for i in pin_idx) if pin_idx is not None else set()
        )

    return unfold_exterior_mesh(
        W_in,
        tris,
        cage_idx=cage_idx,
        pin_idx=pin_idx,
        target_dot=target_dot,
        max_iters=max_iters,
        step_scale=step_scale,
        fallback_pass=fallback_pass,
        pass2_pin_idx=pass2_pin_idx,
        pass2_min_iters=pass2_min_iters,
        lap_every=lap_every,
        lap_weight=lap_weight,
        skip_degenerate=skip_degenerate,
    )
