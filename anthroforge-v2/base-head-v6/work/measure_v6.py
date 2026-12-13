#!/usr/bin/env python3
"""Final measurement of neutral_base_head_v6 against v4 proportions and occlusion gates.

Evaluates:
  - Stage-F proportion rulers on v4 (welded GLB reference) and v6 side by side
  - Surface-true merged-surface MuzzleWidth section at ycan
  - Non-orbital gates within v4 deviation tolerances + explicit Interorbital = 0.19 target
  - Unfiltered LipCage, TeethUpper, TeethLower, and Tongue BVH overlaps at 0/-10/-20/-30 deg

Writes base-head-v6/proportions.json and base-head-v6/work/final_measure_v6.json.
"""
from collections import defaultdict
import json
import math
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
V6D = HERE.parent
V4D = V6D.parent / "base-head-v4"


def load_welded_glb(glb_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(glb_path))
    for o in list(bpy.data.objects):
        if o.type != "MESH":
            bpy.data.objects.remove(o, do_unlink=True)
            continue
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
        bm.to_mesh(o.data)
        bm.free()
        o.data.update()
    bpy.context.view_layer.update()


def cent(vs):
    c = Vector((0.0, 0.0, 0.0))
    for v in vs:
        c += v
    return c / len(vs)


def measure(tissue, ears, eye_objs, pal_obj, jaw_obj=None, ear_excl=None):
    tv = [tissue.matrix_world @ v.co for v in tissue.data.vertices]
    tvx = [v for i, v in enumerate(tv) if not ear_excl or i not in ear_excl]
    nose = max(v.y for v in tv)
    occ = min(v.y for v in tv)
    L = nose - occ
    top = max(v.z for v in tv)
    pal = max(v.z for v in [pal_obj.matrix_world @ v.co for v in pal_obj.data.vertices] if v.y > 0.18)
    evs = []
    for eo in eye_objs:
        evs += [eo.matrix_world @ v.co for v in eo.data.vertices]
    el = [v for v in evs if v.x < 0]
    er = [v for v in evs if v.x >= 0]
    cl, cr = cent(el), cent(er)
    ec = (cl + cr) / 2
    ball = max(
        max(v.x for v in el) - min(v.x for v in el),
        max(v.y for v in el) - min(v.y for v in el),
        max(v.z for v in el) - min(v.z for v in el),
    )
    ycan = ec.y + 0.5 * (nose - ec.y)
    sec = [v for v in tv if abs(v.y - ycan) < 0.02]
    cran = [v for v in tvx if ec.y - 0.42 <= v.y <= ec.y - 0.06 and v.z >= top - 0.11]
    estats = []
    for eo in ears:
        vs = [eo.matrix_world @ v.co for v in eo.data.vertices]
        low = sorted(vs, key=lambda v: v.z)[:max(8, len(vs) // 7)]
        b = cent(low)
        tip = max(vs, key=lambda v: (v - b).length)
        estats.append((b, tip, (tip - b).length))
    eb = (estats[0][0] + estats[1][0]) / 2 if estats else Vector((0, 0, pal + 0.25))
    r = {
        "L": round(L, 4),
        "ZB": round(max(v.x for v in tvx) - min(v.x for v in tvx), 4),
        "CraniumWidth_domeShell": round(max(v.x for v in cran) - min(v.x for v in cran), 4) if cran else None,
        "MuzzleWidth": round(max(v.x for v in sec) - min(v.x for v in sec), 4) if sec else None,
        "MuzzleDepth": round((max(v.z for v in sec) - pal), 4) if sec else None,
        "SkullHeight_domeRise": round(top - ec.z, 4),
        "MuzzleFrac_antOrbit": round((nose - (ec.y + ball / 2)) / L, 4),
        "OrbitDiameter": round(ball, 4),
        "Interorbital": round(abs(cl.x - cr.x) - ball, 4),
        "OrbitHeight": round(ec.z - pal, 4),
        "OrbitRise": round((max((v.z for v in tv if abs(v.y - ec.y) < 0.03), default=ec.z) - ec.z), 4),
        "EarLength": round((estats[0][2] + estats[1][2]) / 2, 4) if estats else None,
        "EarBaseHeight_abovePalate": round(eb.z - pal, 4) if estats else None,
        "EarBase_belowSkullTop": round(top - eb.z, 4) if estats else None,
        "EarTip_aboveSkullTop": round(max(estats[0][1].z, estats[1][1].z) - top, 4) if estats else None,
        "eye_centre": [round(v, 4) for v in ec],
        "pal_z": round(pal, 4),
    }
    hinge_y = eb.y - 0.02
    r["EarTipHeight_abovePalate"] = round((max(estats[0][1].z, estats[1][1].z) - pal), 4) if estats else None
    if jaw_obj is not None:
        jw = [jaw_obj.matrix_world @ v.co for v in jaw_obj.data.vertices]
        band = [v for v in jw if hinge_y - 0.03 <= v.y <= hinge_y + 0.05]
        r["JawLength"] = round(max(v.y for v in jw) - hinge_y, 4)
        r["JawWidth"] = round(max(v.x for v in band) - min(v.x for v in band), 4) if band else None
        r["RamusDepth"] = round(max(v.z for v in band) - min(v.z for v in band), 4) if band else None
        r["FullHeadHeight"] = round(top - min(v.z for v in jw), 4)
    return r


def loop_roughness(pts):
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


def surface_metrics():
    T = bpy.data.objects["TissueHead"]
    J = bpy.data.objects["Jaw"]
    H = np.array(tuple(J.location))
    Tv = np.array([tuple(v.co) for v in T.data.vertices], float)
    Jv = np.array([tuple(np.array(tuple(v.co)) + H) for v in J.data.vertices], float)
    P = np.vstack([Tv, Jv])
    off = len(Tv)
    Pf = [tuple(p.vertices) for p in T.data.polygons] + [tuple(i + off for i in p.vertices) for p in J.data.polygons]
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
            dih.append(math.degrees(math.acos(max(-1, min(1, float(fn[fs[0]] @ fn[fs[1]]))))))
            nstep.append(math.degrees(math.acos(max(-1, min(1, float(vn[a] @ vn[b]))))))
    # Match seam/rim twin points within 5e-4 (covers posterior exact seam + 0.36mm resting lip slit)
    pts = []
    for p in Jv:
        d = np.linalg.norm(Tv - p, axis=1).min()
        if d < 5e-4:
            pts.append(p)
    return {
        "cheek_facet_deg": round(float(np.mean(dih)), 2),
        "cheek_vnormal_step_deg": round(float(np.mean(nstep)), 2),
        "seam_rough": round(loop_roughness(pts), 5),
        "seam_pts": len(pts),
    }


def tris_of(ob, vset=None):
    tris = []
    for p in ob.data.polygons:
        vs = tuple(p.vertices)
        if vset is not None and not all(v in vset for v in vs):
            continue
        for t in range(1, len(vs) - 1):
            tris.append((int(vs[0]), int(vs[t]), int(vs[t + 1])))
    return tris


def group_set(ob, gname):
    gi = ob.vertex_groups.find(gname)
    if gi < 0:
        return set()
    return {v.index for v in ob.data.vertices if any(g.group == gi for g in v.groups)}


def teeth_and_occlusion_verify():
    """Evaluates 0 deg rest pose alongside -10/-20/-30 deg open angles for
    TeethUpper, TeethLower, Tongue, and UNFILTERED LipCage triangles."""
    O = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
    H = np.array(tuple(O["Jaw"].location), float)
    tu_v = np.array([tuple(O["TeethUpper"].matrix_world @ v.co) for v in O["TeethUpper"].data.vertices], float)
    tl_v0 = np.array([tuple(O["TeethLower"].matrix_world @ v.co) for v in O["TeethLower"].data.vertices], float)
    tg_v0 = np.array([tuple(O["Tongue"].matrix_world @ v.co) for v in O["Tongue"].data.vertices], float)
    tis_v = np.array([tuple(O["TissueHead"].matrix_world @ v.co) for v in O["TissueHead"].data.vertices], float)
    jaw_v0 = np.array([tuple(O["Jaw"].matrix_world @ v.co) for v in O["Jaw"].data.vertices], float)

    tu_t = tris_of(O["TeethUpper"])
    tl_t = tris_of(O["TeethLower"])
    tg_t = tris_of(O["Tongue"])
    tc_set = group_set(O["TissueHead"], "LipCage")
    jc_set = group_set(O["Jaw"], "LipCage")
    tc_t = tris_of(O["TissueHead"], tc_set) if tc_set else []
    jc_t = tris_of(O["Jaw"], jc_set) if jc_set else []

    bvh_tu = BVHTree.FromPolygons([Vector(tuple(v)) for v in tu_v], tu_t, all_triangles=True)
    bvh_tc = BVHTree.FromPolygons([Vector(tuple(v)) for v in tis_v], tc_t, all_triangles=True) if tc_t else None

    res = {}
    for deg in (0, -10, -20, -30):
        th = math.radians(deg)
        R = np.array([[1, 0, 0], [0, math.cos(th), -math.sin(th)], [0, math.sin(th), math.cos(th)]])
        tl_v = (tl_v0 - H) @ R.T + H
        tg_v = (tg_v0 - H) @ R.T + H
        jaw_v = (jaw_v0 - H) @ R.T + H

        bvh_tl = BVHTree.FromPolygons([Vector(tuple(v)) for v in tl_v], tl_t, all_triangles=True)
        bvh_tg = BVHTree.FromPolygons([Vector(tuple(v)) for v in tg_v], tg_t, all_triangles=True)
        bvh_jc = BVHTree.FromPolygons([Vector(tuple(v)) for v in jaw_v], jc_t, all_triangles=True) if jc_t else None

        dmin = 1e9
        for p in tl_v[::5]:
            _, _, _, dist = bvh_tu.find_nearest(Vector(tuple(p)))
            if dist is not None:
                dmin = min(dmin, float(dist))

        entry = {
            "overlap_pairs": len(bvh_tu.overlap(bvh_tl)),
            "min_clearance_sampled": round(dmin, 4),
            "tongue_vs_teethUpper": len(bvh_tg.overlap(bvh_tu)),
            "tongue_vs_teethLower": len(bvh_tg.overlap(bvh_tl)),
        }
        if bvh_tc is not None and bvh_jc is not None:
            entry["lipcage_unfiltered_vs_lipcage"] = len(bvh_tc.overlap(bvh_jc))
            entry["tissue_lipcage_vs_teethUpper"] = len(bvh_tc.overlap(bvh_tu))
            entry["tissue_lipcage_vs_teethLower"] = len(bvh_tc.overlap(bvh_tl))
            entry["jaw_lipcage_vs_teethUpper"] = len(bvh_jc.overlap(bvh_tu))
            entry["jaw_lipcage_vs_teethLower"] = len(bvh_jc.overlap(bvh_tl))
            entry["tongue_vs_tissue_lipcage"] = len(bvh_tg.overlap(bvh_tc))
            entry["tongue_vs_jaw_lipcage"] = len(bvh_tg.overlap(bvh_jc))
        res[str(deg)] = entry
    return res


def world_verts(ob):
    return np.array([tuple(ob.matrix_world @ v.co) for v in ob.data.vertices], float)


def polys_of(ob):
    return [tuple(p.vertices) for p in ob.data.polygons]


def section(P, F, y):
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
    return {"width": round(float(max(xs) - min(xs)), 4), "chord_len": round(chord, 4), "n_pts": len(xs)}


def muzzle_surface_true():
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


# ---------------- v4 reference (welded GLB)
load_welded_glb(V4D / "neutral_base_head_v4.glb")
O4 = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
m4 = measure(O4["TissueHead"], [O4["Ear_L"], O4["Ear_R"]], [O4["Eyeball_L"], O4["Eyeball_R"]], O4["TeethUpper"], O4["Jaw"])
s4 = surface_metrics()
mw4 = muzzle_surface_true()

# ---------------- v6
bpy.ops.wm.open_mainfile(filepath=str(V6D / "neutral_base_head_v6.blend"))
O6 = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
m6 = measure(O6["TissueHead"], [O6["Ear_L"], O6["Ear_R"]], [O6["Eyeball_L"], O6["Eyeball_R"]], O6["TeethUpper"], O6["Jaw"])
s6 = surface_metrics()
mw6 = muzzle_surface_true()
tv6 = teeth_and_occlusion_verify()

v4props = json.loads((V4D / "proportions.json").read_text())
TARGETS = v4props["result"]
table, deltas = {}, {}
all_non_orbital_ok = True
all_ok = True

for k, row in TARGETS.items():
    tgt = row["target"]
    if k == "MuzzleWidth":
        v6m = mw6["merged"]["width"]
        v4m = mw4["merged"]["width"]
    else:
        v6m = m6.get(k)
        v4m = row["measured"]
    d4 = round(100 * (v4m - tgt) / tgt, 1)
    d6 = round(100 * (v6m - tgt) / tgt, 1) if v6m is not None else None
    if k == "Interorbital":
        ok = (v6m is not None) and abs(v6m - tgt) <= 0.002
    else:
        ok = (d6 is not None) and abs(d6) <= abs(d4) + 0.05
        all_non_orbital_ok = all_non_orbital_ok and ok
    all_ok = all_ok and ok
    entry = {"measured": v6m, "target": tgt, "dev_pct": d6, "source": row["source"]}
    if k == "MuzzleWidth":
        entry["measure"] = "surface-true merged-surface section at ycan (governing; vertex-slab superseded)"
        entry["slab_tissue_value"] = m6.get("MuzzleWidth")
        entry["section_chord_len"] = mw6["merged"]["chord_len"]
        entry["ycan"] = mw6["ycan"]
    table[k] = entry
    deltas[k] = {
        "v4_measured": v4m,
        "v6_measured": v6m,
        "v4_dev_pct": d4,
        "v6_dev_pct": d6,
        "within_v4_dev": ok,
    }

props = {
    "meta": {
        "L_definition": "nose tip to occiput, tissue Y extent, normalised to 1.0",
        "targets": "species-head-spec.md neutral column (unchanged from v3)",
        "note": (
            "v6 = full B12 facial topology & mouth occlusion canon on v4: "
            "4-loop concentric orbital sockets + open-margin eyelids at Interorbital = 0.19 (0.0% dev), "
            "recessed NoseSeat + 2 open nostril pocket loops + continuous Philtrum, "
            "temple-to-temple StopLine + dense WhiskerPad patches, "
            "commissures near (+-0.165, 0.08, -0.18) with post-pinch LipCage separation, "
            "two-sided cartilage ears (0 interior folds < 0.01), and seated dental/Tongue "
            "occlusion with 0 unfiltered BVH overlaps at 0/-10/-20/-30 deg."
        ),
    },
    "result": table,
    "result_extra": {
        k: m6[k]
        for k in (
            "EarBaseHeight_abovePalate",
            "EarBase_belowSkullTop",
            "EarTip_aboveSkullTop",
            "FullHeadHeight",
            "eye_centre",
            "pal_z",
        )
    },
    "v4_result": {k: (mw4["merged"]["width"] if k == "MuzzleWidth" else TARGETS[k]["measured"]) for k in TARGETS},
    "gate_deltas_v4_to_v6": deltas,
    "all_non_orbital_gates_within_v4_dev": all_non_orbital_ok,
    "all_gates_within_v4_dev": all_ok,
    "surface_metrics": {"v4": s4, "v6": s6},
    "muzzle_width_surface_true": {"v4": mw4, "v6": mw6},
    "teeth_split_verify_bvh_overlap": tv6,
}

(V6D / "proportions.json").write_text(json.dumps(props, indent=1))
(V6D / "work" / "final_measure_v6.json").write_text(
    json.dumps(
        {
            "m4": m4,
            "s4": s4,
            "mw4": mw4,
            "m6": m6,
            "s6": s6,
            "mw6": mw6,
            "teeth": tv6,
            "all_non_orbital_ok": all_non_orbital_ok,
            "all_ok": all_ok,
        },
        indent=1,
    )
)
print("ALL NON-ORBITAL GATES WITHIN V4 DEV:", all_non_orbital_ok)
print("ALL GATES PASS:", all_ok)
print("TEETH & OCCLUSION:", json.dumps(tv6, indent=1))
assert all_non_orbital_ok and all_ok, "Proportion gate check failed!"
for deg_k, rec in tv6.items():
    for ok_k, cnt in rec.items():
        if ok_k == "min_clearance_sampled":
            continue
        assert cnt == 0, f"Non-zero BVH overlap at {deg_k} deg: {ok_k}={cnt}"
print("MEASURE_V6_OK")
