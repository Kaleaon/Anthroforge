"""Pure-Python / NumPy geometry helpers shared across ``anthroforge-v2``.

Zero ``bpy`` imports, zero ``scipy`` imports, and zero import-time side effects.
"""

from __future__ import annotations

from collections import defaultdict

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


def detect_lipcage_rows(Fw):
    """Detect the 81x5 LipCage oral-margin quad strip topologically and return
    its 5x81 vertex row list (or ``None`` if no LipCage strip is present)."""
    ef = defaultdict(list)
    adj = defaultdict(set)
    for fi, (a, b, c) in enumerate(Fw):
        if a == b or b == c or c == a:
            continue
        for u, v in ((a, b), (b, c), (c, a)):
            ef[(min(int(u), int(v)), max(int(u), int(v)))].append(fi)
            adj[int(u)].add(int(v))
            adj[int(v)].add(int(u))
    bnd = defaultdict(list)
    for (u, v), fs in ef.items():
        if len(fs) == 1:
            bnd[u].append(v)
            bnd[v].append(u)
    seen, loops = set(), []
    for s in sorted(bnd):
        if s in seen:
            continue
        lp = [s]
        seen.add(s)
        prev, cur = -1, s
        while True:
            nxt = [x for x in bnd[cur] if x != prev]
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
        pr = rows[-1]
        cr = [None] * 81
        cr[0] = left_col[r]
        cr[80] = right_col[r]
        used.add(cr[0])
        used.add(cr[80])
        for c in range(1, 80):
            com = (adj[pr[c]] & adj[cr[c - 1]]) - used
            if not com:
                return None
            v = (next(iter(com)) if len(com) == 1
                 else min(com, key=lambda x: len(adj[x])))
            cr[c] = v
            used.add(v)
        rows.append(cr)
    return rows


def detect_lipcage_verts(Fw):
    """Detect the 81x5 LipCage oral-margin quad strip topologically so its
    intentional interior tuck folds are exempted while exterior folds fail."""
    rows = detect_lipcage_rows(Fw)
    return {v for r in rows for v in r} if rows else set()


def dihedral_dots(P, E0, E1, idx=None):
    """Return unit-normal dot products across adjacent triangle pairs ``(E0, E1)``."""
    a0 = E0 if idx is None else E0[idx]
    a1 = E1 if idx is None else E1[idx]
    n0 = np.cross(P[a0[:, 1]] - P[a0[:, 0]], P[a0[:, 2]] - P[a0[:, 0]])
    n1 = np.cross(P[a1[:, 1]] - P[a1[:, 0]], P[a1[:, 2]] - P[a1[:, 0]])
    l0 = np.linalg.norm(n0, axis=1)
    l1 = np.linalg.norm(n1, axis=1)
    ok = (l0 > 1e-11) & (l1 > 1e-11)
    return np.where(ok, np.einsum("ij,ij->i", n0, n1) / np.where(ok, l0 * l1, 1.0), -1.0)


def vertex_dihedral_loss(W, vi, pos, E0, E1, v2e_a, margin_t):
    """Evaluate local dihedral crease penalty for vertex ``vi`` at ``pos``."""
    old = W[vi].copy()
    W[vi] = pos
    d_loc = dihedral_dots(W, E0, E1, v2e_a[vi])
    W[vi] = old
    pen = np.maximum(0.0, margin_t - d_loc)
    return float(np.dot(pen, pen) + 10.0 * np.sum(d_loc <= -0.999999))
