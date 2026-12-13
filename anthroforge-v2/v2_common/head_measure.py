"""Shared Blender head-measurement helpers for ``base-head-v4/v5/v6``."""

from __future__ import annotations

import bpy
import numpy as np
from mathutils import Vector


def _default_cent(vs):
    return sum(vs, Vector()) / len(vs)


def measure(tissue, ears, eye_objs, pal_obj, jaw_obj=None, ear_excl=None, *, cent=None):
    """Compute anatomical head measurements from tissue, ears, eyes, palate, and jaw."""
    cent_fn = _default_cent if cent is None else cent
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


def muzzle_surface_true(*, world_verts, polys_of, cent, section):
    """Measure true muzzle cross-section at ``ycan`` on merged TissueHead+Jaw
    and tissue-only meshes."""
    O = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
    T = world_verts(O["TissueHead"])
    J = world_verts(O["Jaw"])
    TF = polys_of(O["TissueHead"])
    JF = [tuple(i + len(T) for i in f) for f in polys_of(O["Jaw"])]
    evs = []
    for nm in ("Eyeball_L", "Eyeball_R"):
        evs += [O[nm].matrix_world @ v.co for v in O[nm].data.vertices]
    el = [v for v in evs if v.x < 0]
    er = [v for v in evs if v.x >= 0]
    ec = (cent(el) + cent(er)) / 2
    nose = float(T[:, 1].max())
    ycan = float(ec.y + 0.5 * (nose - ec.y))
    M = np.vstack([T, J])
    MF = TF + JF
    sm = section(M, MF, ycan)
    st = section(T, TF, ycan)
    return {"ycan": round(ycan, 5), "merged": sm, "tissue_only": st}
