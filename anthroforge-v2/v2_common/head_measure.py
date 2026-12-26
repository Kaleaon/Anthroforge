"""Shared Blender head-measurement helpers for ``base-head-v4/v5/v6``."""

from __future__ import annotations

from collections import defaultdict
import math

import numpy as np

from .geom import loop_roughness

__all__ = [
    "cent",
    "world_verts",
    "polys_of",
    "section",
    "tris_of",
    "group_set",
    "key5",
    "surface_metrics",
    "measure",
    "muzzle_surface_true",
]


def cent(vs):
    """Return the centroid of a non-empty sequence of ``mathutils.Vector`` points."""
    from mathutils import Vector

    c = Vector((0.0, 0.0, 0.0))
    for v in vs:
        c += v
    return c / len(vs)


def world_verts(ob):
    """Return object vertices transformed into world space as an ``(N, 3)`` float array."""
    return np.array([tuple(ob.matrix_world @ v.co) for v in ob.data.vertices], float)


def polys_of(ob):
    """Return polygon vertex-index tuples for ``ob``."""
    return [tuple(p.vertices) for p in ob.data.polygons]


def section(P, F, y):
    """Edge-plane intersections at plane y: x-extent + chord-length (section curve length)."""
    xs, chord = [], 0.0
    for f in F:
        pts = P[list(f)]
        hit = []
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            if (a[1] - y) * (b[1] - y) < 0 and a[1] != b[1]:
                t = (y - a[1]) / (b[1] - a[1])
                hit.append(a + t * (b - a))
        if len(hit) == 2:
            xs += [hit[0][0], hit[1][0]]
            chord += float(np.linalg.norm(hit[0] - hit[1]))
        elif len(hit) > 2:
            xs += [h[0] for h in hit]
    if not xs:
        return None
    return {
        "width": round(float(max(xs) - min(xs)), 4),
        "chord_len": round(chord, 4),
        "n_pts": len(xs),
    }


def tris_of(ob, vset=None):
    """Return fan-triangulated polygon index triples for ``ob``, optionally filtered to ``vset``."""
    out = []
    for p in ob.data.polygons:
        vs = tuple(p.vertices)
        if vset is not None and not all(v in vset for v in vs):
            continue
        for t in range(1, len(vs) - 1):
            out.append((int(vs[0]), int(vs[t]), int(vs[t + 1])))
    return out


def group_set(ob, name):
    """Return the set of vertex indices belonging to vertex group ``name``, or ``set()`` if absent."""
    gi = ob.vertex_groups.find(name)
    if gi < 0:
        return set()
    return {v.index for v in ob.data.vertices if any(g.group == gi for g in v.groups)}


def key5(c):
    """Round a 3D coordinate to a 5-decimal hashable tuple key."""
    return (round(float(c[0]), 5), round(float(c[1]), 5), round(float(c[2]), 5))


def surface_metrics(*, seam_tol=None):
    """Compute cheek facet dihedral, vertex-normal step, and seam roughness on TissueHead+Jaw.

    When ``seam_tol is None`` (v4/v5), seam vertices are matched via exact ``key5`` rounding.
    When ``seam_tol`` is provided (e.g. ``5e-4`` for v6), jaw vertices within Euclidean
    distance ``< seam_tol`` of ``TissueHead`` are collected as seam points.
    """
    import bpy

    T = bpy.data.objects["TissueHead"]
    J = bpy.data.objects["Jaw"]
    H = np.array(tuple(J.location))
    Tv = np.array([tuple(v.co) for v in T.data.vertices], float)
    Jv = np.array([tuple(np.array(tuple(v.co)) + H) for v in J.data.vertices], float)
    P = np.vstack([Tv, Jv])
    off = len(Tv)
    Pf = [tuple(p.vertices) for p in T.data.polygons] + [
        tuple(i + off for i in p.vertices) for p in J.data.polygons
    ]
    tris = []
    for f in Pf:
        for t in range(1, len(f) - 1):
            tris.append((int(f[0]), int(f[t]), int(f[t + 1])))
    tris = np.array(tris)
    fn = np.cross(P[tris[:, 1]] - P[tris[:, 0]], P[tris[:, 2]] - P[tris[:, 0]])
    fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
    cent_t = P[tris].mean(axis=1)
    ef = defaultdict(list)
    for fi, t in enumerate(tris):
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            ef[(min(a, b), max(a, b))].append(fi)
    eye_z = -0.00787
    dih, nstep = [], []
    vn = np.zeros_like(P)
    for fi, t in enumerate(tris):
        for vi in t:
            vn[vi] += fn[fi]
    vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)
    for (a, b), fs in ef.items():
        if len(fs) != 2:
            continue
        c = cent_t[fs[0]]
        if abs(c[1] + 0.02) < 0.17 and c[2] < eye_z + 0.05:
            dih.append(
                math.degrees(math.acos(max(-1, min(1, float(fn[fs[0]] @ fn[fs[1]])))))
            )
            nstep.append(
                math.degrees(math.acos(max(-1, min(1, float(vn[a] @ vn[b])))))
            )
    if seam_tol is None:
        A = {key5(tuple(v.co)) for v in T.data.vertices}
        Bv = [np.array(tuple(v.co)) + H for v in J.data.vertices]
        pts = [p for p in Bv if key5(p) in A]
    else:
        pts = []
        for p in Jv:
            d = np.linalg.norm(Tv - p, axis=1).min()
            if d < seam_tol:
                pts.append(p)
    return {
        "cheek_facet_deg": round(float(np.mean(dih)), 2),
        "cheek_vnormal_step_deg": round(float(np.mean(nstep)), 2),
        "seam_rough": round(loop_roughness(pts), 5),
        "seam_pts": len(pts),
    }


def measure(tissue, ears, eye_objs, pal_obj, jaw_obj=None, ear_excl=None, *, cent=None):
    """Compute anatomical head measurements from tissue, ears, eyes, palate, and jaw."""
    from mathutils import Vector

    cent_fn = globals()["cent"] if cent is None else cent
    tv = [tissue.matrix_world @ v.co for v in tissue.data.vertices]
    tvx = [v for i, v in enumerate(tv) if not ear_excl or i not in ear_excl]
    nose = max(v.y for v in tv)
    occ = min(v.y for v in tv)
    L = nose - occ
    top = max(v.z for v in tv)
    pal = max(
        v.z
        for v in [pal_obj.matrix_world @ v.co for v in pal_obj.data.vertices]
        if v.y > 0.18
    )
    evs = []
    for eo in eye_objs:
        evs += [eo.matrix_world @ v.co for v in eo.data.vertices]
    el = [v for v in evs if v.x < 0]
    er = [v for v in evs if v.x >= 0]
    cl, cr = cent_fn(el), cent_fn(er)
    ec = (cl + cr) / 2
    ball = max(
        max(v.x for v in el) - min(v.x for v in el),
        max(v.y for v in el) - min(v.y for v in el),
        max(v.z for v in el) - min(v.z for v in el),
    )
    ycan = ec.y + 0.5 * (nose - ec.y)
    sec = [v for v in tv if abs(v.y - ycan) < 0.02]
    cran = [
        v for v in tvx if ec.y - 0.42 <= v.y <= ec.y - 0.06 and v.z >= top - 0.11
    ]
    estats = []
    for eo in ears:
        vs = [eo.matrix_world @ v.co for v in eo.data.vertices]
        low = sorted(vs, key=lambda v: v.z)[: max(8, len(vs) // 7)]
        b = cent_fn(low)
        tip = max(vs, key=lambda v: (v - b).length)
        estats.append((b, tip, (tip - b).length))
    eb = (estats[0][0] + estats[1][0]) / 2 if estats else Vector((0, 0, pal + 0.25))
    r = {
        "L": round(L, 4),
        "ZB": round(max(v.x for v in tvx) - min(v.x for v in tvx), 4),
        "CraniumWidth_domeShell": round(max(v.x for v in cran) - min(v.x for v in cran), 4)
        if cran
        else None,
        "MuzzleWidth": round(max(v.x for v in sec) - min(v.x for v in sec), 4)
        if sec
        else None,
        "MuzzleDepth": round((max(v.z for v in sec) - pal), 4) if sec else None,
        "SkullHeight_domeRise": round(top - ec.z, 4),
        "MuzzleFrac_antOrbit": round((nose - (ec.y + ball / 2)) / L, 4),
        "OrbitDiameter": round(ball, 4),
        "Interorbital": round(abs(cl.x - cr.x) - ball, 4),
        "OrbitHeight": round(ec.z - pal, 4),
        "OrbitRise": round(
            (max((v.z for v in tv if abs(v.y - ec.y) < 0.03), default=ec.z) - ec.z), 4
        ),
        "EarLength": round((estats[0][2] + estats[1][2]) / 2, 4) if estats else None,
        "EarBaseHeight_abovePalate": round(eb.z - pal, 4) if estats else None,
        "EarBase_belowSkullTop": round(top - eb.z, 4) if estats else None,
        "EarTip_aboveSkullTop": round(
            max(estats[0][1].z, estats[1][1].z) - top, 4
        )
        if estats
        else None,
        "eye_centre": [round(v, 4) for v in ec],
        "pal_z": round(pal, 4),
    }
    hinge_y = eb.y - 0.02
    r["EarTipHeight_abovePalate"] = (
        round((max(estats[0][1].z, estats[1][1].z) - pal), 4) if estats else None
    )
    if jaw_obj is not None:
        jw = [jaw_obj.matrix_world @ v.co for v in jaw_obj.data.vertices]
        band = [v for v in jw if hinge_y - 0.03 <= v.y <= hinge_y + 0.05]
        r["JawLength"] = round(max(v.y for v in jw) - hinge_y, 4)
        r["JawWidth"] = (
            round(max(v.x for v in band) - min(v.x for v in band), 4) if band else None
        )
        r["RamusDepth"] = (
            round(max(v.z for v in band) - min(v.z for v in band), 4) if band else None
        )
        r["FullHeadHeight"] = round(top - min(v.z for v in jw), 4)
    return r


def muzzle_surface_true(*, world_verts=None, polys_of=None, cent=None, section=None):
    """Measure true muzzle cross-section at ``ycan`` on merged TissueHead+Jaw
    and tissue-only meshes."""
    import bpy

    wv_fn = globals()["world_verts"] if world_verts is None else world_verts
    po_fn = globals()["polys_of"] if polys_of is None else polys_of
    cent_fn = globals()["cent"] if cent is None else cent
    sec_fn = globals()["section"] if section is None else section

    O = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
    T = wv_fn(O["TissueHead"])
    J = wv_fn(O["Jaw"])
    TF = po_fn(O["TissueHead"])
    JF = [tuple(i + len(T) for i in f) for f in po_fn(O["Jaw"])]
    evs = []
    for nm in ("Eyeball_L", "Eyeball_R"):
        evs += [O[nm].matrix_world @ v.co for v in O[nm].data.vertices]
    el = [v for v in evs if v.x < 0]
    er = [v for v in evs if v.x >= 0]
    ec = (cent_fn(el) + cent_fn(er)) / 2
    nose = float(T[:, 1].max())
    ycan = float(ec.y + 0.5 * (nose - ec.y))
    M = np.vstack([T, J])
    MF = TF + JF
    sm = sec_fn(M, MF, ycan)
    st = sec_fn(T, TF, ycan)
    return {"ycan": round(ycan, 5), "merged": sm, "tissue_only": st}
