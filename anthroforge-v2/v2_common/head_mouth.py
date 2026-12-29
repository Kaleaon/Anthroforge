"""Shared jaw-rotation, BVH clearance, and lip-strain helpers for ``base-head-v*``."""

from __future__ import annotations

import math

import numpy as np

__all__ = [
    "bvh",
    "min_clear",
    "group_idx",
    "Rx",
    "rot_x",
    "tri_stats",
    "col_and_dist",
    "strip_strain",
]


def bvh(pts, tris):
    """Build a ``mathutils.bvhtree.BVHTree`` from 3D points and triangle index triples."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    return BVHTree.FromPolygons([Vector(tuple(p)) for p in pts], tris, all_triangles=True)


def min_clear(bvh_a, pts_b):
    """Return minimum nearest-point distance from ``pts_b`` to ``bvh_a``."""
    from mathutils import Vector

    d = 1e9
    for p in pts_b:
        _, _, _, dist = bvh_a.find_nearest(Vector(tuple(p)))
        if dist is not None:
            d = min(d, float(dist))
    return d


def group_idx(obj, name):
    """Return sorted vertex indices in vertex group ``name`` (raises ``KeyError`` if missing)."""
    gi = obj.vertex_groups[name].index
    return sorted(v.index for v in obj.data.vertices if any(g.group == gi for g in v.groups))


def Rx(deg):
    """Return the 3x3 X-axis rotation matrix for angle ``deg`` (degrees)."""
    th = math.radians(deg)
    return np.array(
        [[1, 0, 0], [0, math.cos(th), -math.sin(th)], [0, math.sin(th), math.cos(th)]]
    )


def rot_x(P, deg, hinge):
    """Rotate point array ``P`` by ``deg`` degrees around X through ``hinge``."""
    return (P - hinge) @ Rx(deg).T + hinge


def tri_stats(P, tris):
    """Return triangle areas and unit normals for vertices ``P`` and triangles ``tris``."""
    T = P[np.array(tris)]
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    a = np.linalg.norm(n, axis=1) / 2
    return a, n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def col_and_dist(P, i, rim_arr):
    """Return nearest column index and Euclidean distance from ``P[i]`` to ``rim_arr``."""
    d = np.linalg.norm(rim_arr - P[i], axis=1)
    k = int(np.argmin(d))
    return k, float(d[k])


def strip_strain(P0, P1, tris, *, assert_no_flips=False):
    """Compute edge-stretch, area-ratio, and flipped-face metrics between ``P0`` and ``P1``."""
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
    if assert_no_flips:
        assert flips == 0, f"Flipped faces in lip-part test: {flips}"
    return {
        "max_edge_stretch": round(float(stretch), 4),
        "min_area_ratio": round(float((a1_ / np.maximum(a0_, 1e-12)).min()), 4),
        "flipped": flips,
        "tris": len(tris),
    }
