"""Pure-Python / NumPy geometry helpers shared across ``anthroforge-v2``.

Zero ``bpy`` imports, zero ``scipy`` imports, and zero import-time side effects.
"""

from __future__ import annotations

import numpy as np


def loop_roughness(pts):
    """Mean deviation of a nearest-neighbor ordered closed loop from its
    5-point circular moving average (returns ``None`` for fewer than 8 pts)."""
    pts = [np.array(p) for p in pts]
    if len(pts) < 8:
        return None
    unused = pts[1:]
    order = [pts[0]]
    while unused:
        d = [np.linalg.norm(p - order[-1]) for p in unused]
        order.append(unused.pop(int(np.argmin(d))))
    arr = np.array(order)
    sm = np.zeros_like(arr)
    for k in (-2, -1, 0, 1, 2):
        sm += np.roll(arr, k, axis=0)
    sm /= 5.0
    return float(np.linalg.norm(arr - sm, axis=1).mean())


def world_co(o):
    """Return ``(world_vertices, matrix_world_array)`` for a mesh object."""
    M = np.array(o.matrix_world)
    co = np.empty(len(o.data.vertices) * 3)
    o.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    return co @ M[:3, :3].T + M[:3, 3], M


def islands(o):
    """Connected components of a mesh by edge adjacency."""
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


def tri_tri(p1, p2, p3, q1, q2, q3):
    """Return ``True`` if any edge of triangle ``(p1, p2, p3)`` intersects
    triangle ``(q1, q2, q3)`` or vice versa."""

    def edge_tri(a, b, t1, t2, t3):
        d = b - a
        e1 = t2 - t1
        e2 = t3 - t1
        n = np.cross(e1, e2)
        dn = d @ n
        if abs(dn) < 1e-12:
            return False
        t = ((t1 - a) @ n) / dn
        if t < -1e-9 or t > 1 + 1e-9:
            return False
        p = a + t * d
        u = p - t1
        uu, uv, vv = e1 @ e1, e1 @ e2, e2 @ e2
        wu, wv = u @ e1, u @ e2
        den = uv * uv - uu * vv
        if abs(den) < 1e-14:
            return False
        s = (uv * wv - vv * wu) / den
        tt = (uv * wu - uu * wv) / den
        return s >= -1e-9 and tt >= -1e-9 and s + tt <= 1 + 1e-9

    P = [p1, p2, p3]
    Q = [q1, q2, q3]
    for i in range(3):
        for j in range(3):
            if edge_tri(P[i], P[(i + 1) % 3], *Q):
                return True
            if edge_tri(Q[j], Q[(j + 1) % 3], *P):
                return True
    return False
