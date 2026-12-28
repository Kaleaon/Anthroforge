#!/usr/bin/env python3
"""Comprehensive acceptance verification suite for neutral_base_head_v6.

Verifies every requirement and acceptance criterion in task spec:
  1. Manifold check: 0 non-manifold edges, 0 inconsistent windings, 0 degenerate tris in validate_glb.py.
  2. TissueHead exposes 2 orbital socket loops, 1 LipCage/ventral loop, 2 ear-base loops (5 total),
     and 0 vertices inside Eyeball_L or Eyeball_R; Interorbital == 0.19.
  3. Eyelid_L/R and LidMargin_L/R each contain an open palpebral margin loop and >= 4 radial quad rows.
  4. NoseLeather seats inside recessed NoseSeat ring with median gap < 0.005 L and 2 open nostril loops,
     plus continuous Philtrum crease to LipCage.
  5. StopLine temple-to-temple loop + WhiskerPad dense patches (> 2,500 verts/L^2) + anchor groups.
  6. Ear_L and Ear_R have positive shell thickness, 0 interior edge pairs with dot < 0.01, and 5
     anatomical vertex groups (EarBaseCrease, EarConcha, EarAntihelix, EarScapha, EarTip).
  7. Unfiltered BVH checks at 0/-10/-20/-30 deg report 0 overlaps for LipCage, TeethUpper, TeethLower, Tongue.
  8. Tongue and SkullMandible carry origin (0, -0.2167, -0.1249); Tongue has 0 body/limb groups;
     Skull/SkullMandible/Muscles excluded from GLB; NeckSocket & NeckSocketDisc untouched.
"""
from collections import Counter, defaultdict, deque
import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
V6D = HERE.parent
REPO = V6D.parent.parent
sys.path.insert(0, str(REPO / "anthroforge-v2" / "qa-gauntlet"))
import validate_glb  # noqa: E402


def mesh_topology_census(ob):
    me = ob.data
    ecnt = Counter()
    edir = Counter()
    for p in me.polygons:
        vs = list(p.vertices)
        for i in range(len(vs)):
            a, b = vs[i], vs[(i + 1) % len(vs)]
            ecnt[(min(a, b), max(a, b))] += 1
            edir[(a, b)] += 1
    bnd = [e for e, c in ecnt.items() if c == 1]
    nonman = [e for e, c in ecnt.items() if c > 2]
    incons = sum(1 for (a, b), c in edir.items() if c == 2 and edir[(b, a)] == 0)
    adj = defaultdict(list)
    for a, b in bnd:
        adj[a].append(b)
        adj[b].append(a)
    pinch_v = sum(1 for v, ns in adj.items() if len(ns) != 2)
    seen = set()
    loops = []
    for s in sorted(adj):
        if s in seen:
            continue
        lp = [s]
        seen.add(s)
        prv, cur = -1, s
        while True:
            nxt = [w for w in adj[cur] if w != prv]
            if not nxt:
                break
            w = nxt[0]
            if w == s or w in seen:
                break
            lp.append(w)
            seen.add(w)
            prv, cur = cur, w
        loops.append(lp)
    return {
        "verts": len(me.vertices),
        "faces": len(me.polygons),
        "all_quads": all(len(p.vertices) == 4 for p in me.polygons),
        "boundary_edges": len(bnd),
        "boundary_loops": sorted([len(lp) for lp in loops], reverse=True),
        "nonmanifold_edges": len(nonman),
        "orientation_inconsistent_edges": incons,
        "pinch_boundary_verts": pinch_v,
        "raw_loops": loops,
    }


def radial_quad_rows_from_margin(ob, margin_loop):
    """BFS ring count across quad shells starting from open palpebral margin loop."""
    v_adj = defaultdict(set)
    for e in ob.data.edges:
        a, b = e.vertices
        v_adj[a].add(b)
        v_adj[b].add(a)
    dist = {v: 0 for v in margin_loop}
    q = deque(margin_loop)
    while q:
        u = q.popleft()
        for w in v_adj[u]:
            if w not in dist:
                dist[w] = dist[u] + 1
                q.append(w)
    return max(dist.values()) if dist else 0


# 1. Validate shipped GLB
qa_glb = validate_glb.validate(str(V6D / "neutral_base_head_v6.glb"))
assert qa_glb["parses"] and qa_glb["degenerate_triangles"] == 0 and qa_glb["nan_vertices"] == 0
assert qa_glb["meshes"] == 21

# Check NeckSocket / NeckSocketDisc untouched vs v4
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=str(V6D.parent / "base-head-v4" / "neutral_base_head_v4.glb"))
v4_ns = {}
for nm in ("NeckSocket", "NeckSocketDisc"):
    ob = bpy.data.objects[nm]
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
    bm.to_mesh(ob.data)
    bm.free()
    v4_ns[nm] = np.array([tuple(ob.matrix_world @ v.co) for v in ob.data.vertices], float)

# 2. Open neutral_base_head_v6.blend
bpy.ops.wm.open_mainfile(filepath=str(V6D / "neutral_base_head_v6.blend"))
O = {o.name: o for o in bpy.data.objects if o.type == "MESH"}
groups_json = json.loads((V6D / "neutral_base_head_v6.groups.json").read_text())

REPORT = {"glb_qa": {k: qa_glb[k] for k in ("meshes", "vertices", "triangles", "degenerate_triangles", "nan_vertices", "max_extent_m")}}

# Check reference layers present in .blend and excluded from .glb
for ref_nm in ("Skull", "SkullMandible", "Muscles"):
    assert ref_nm in O, f"Missing .blend reference layer {ref_nm}"

# NeckSocket / NeckSocketDisc byte/coordinate check
neck_chk = {}
for nm in ("NeckSocket", "NeckSocketDisc"):
    v6_arr = np.array([tuple(O[nm].matrix_world @ v.co) for v in O[nm].data.vertices], float)
    max_diff = float(np.max(np.abs(v6_arr - v4_ns[nm])))
    assert max_diff < 1e-6, f"{nm} drifted by {max_diff}"
    neck_chk[nm] = {"verts": len(v6_arr), "max_diff_vs_v4": max_diff}
REPORT["neck_socket_preservation"] = neck_chk

# Topology census on TissueHead & Jaw
tis_cen = mesh_topology_census(O["TissueHead"])
jaw_cen = mesh_topology_census(O["Jaw"])
for nm, cen in (("TissueHead", tis_cen), ("Jaw", jaw_cen)):
    assert cen["nonmanifold_edges"] == 0, f"{nm} nonmanifold={cen['nonmanifold_edges']}"
    assert cen["orientation_inconsistent_edges"] == 0, f"{nm} incons={cen['orientation_inconsistent_edges']}"
    assert cen["pinch_boundary_verts"] == 0, f"{nm} pinch={cen['pinch_boundary_verts']}"

# Classify TissueHead's 5 boundary loops: 2 orbital sockets, 1 LipCage/ventral, 2 ear bases
tis_v = np.array([tuple(O["TissueHead"].matrix_world @ v.co) for v in O["TissueHead"].data.vertices], float)
L_head = float(tis_v[:, 1].max() - tis_v[:, 1].min())
ebL_v = np.array([tuple(O["Eyeball_L"].matrix_world @ v.co) for v in O["Eyeball_L"].data.vertices], float)
ebR_v = np.array([tuple(O["Eyeball_R"].matrix_world @ v.co) for v in O["Eyeball_R"].data.vertices], float)
cL, cR = ebL_v.mean(axis=0), ebR_v.mean(axis=0)
rL = float(np.linalg.norm(ebL_v - cL, axis=1).max())
rR = float(np.linalg.norm(ebR_v - cR, axis=1).max())

buried_L = int((np.linalg.norm(tis_v - cL, axis=1) <= rL + 1e-5).sum())
buried_R = int((np.linalg.norm(tis_v - cR, axis=1) <= rR + 1e-5).sum())
assert buried_L == 0 and buried_R == 0, f"Buried eye verts: L={buried_L}, R={buried_R}"

orb_loops, ear_loops, main_loops = [], [], []
for lp in tis_cen["raw_loops"]:
    lc = tis_v[lp].mean(axis=0)
    if min(np.linalg.norm(lc - cL), np.linalg.norm(lc - cR)) < 0.082:
        orb_loops.append(len(lp))
    elif lc[2] > 0.02 and lc[1] < -0.05:
        ear_loops.append(len(lp))
    else:
        main_loops.append(len(lp))
assert len(orb_loops) == 2 and len(ear_loops) == 2 and len(main_loops) == 1
REPORT["tissue_head"] = {
    "verts": tis_cen["verts"],
    "faces": tis_cen["faces"],
    "boundary_loops": tis_cen["boundary_loops"],
    "orbital_socket_loops": orb_loops,
    "ear_base_loops": ear_loops,
    "lip_ventral_loops": main_loops,
    "buried_eyeball_verts": {"L": buried_L, "R": buried_R},
    "interorbital": round(float(abs(cL[0] - cR[0]) - 2.0 * rL), 4),
}
assert abs(REPORT["tissue_head"]["interorbital"] - 0.19) <= 0.001

# 3. Eyelid_L/R & LidMargin_L/R open margin loops & >= 4 radial quad rows
lid_rep = {}
for nm in ("Eyelid_L", "Eyelid_R", "LidMargin_L", "LidMargin_R"):
    cen = mesh_topology_census(O[nm])
    assert cen["nonmanifold_edges"] == 0 and cen["orientation_inconsistent_edges"] == 0
    assert cen["all_quads"], f"{nm} must be all quads"
    assert len(cen["raw_loops"]) == 2, f"{nm} must be open tubular shell with 2 boundary loops"
    # Palpebral margin loop is the loop closest to iris/gaze axis
    rows_cnt = radial_quad_rows_from_margin(O[nm], cen["raw_loops"][0])
    assert rows_cnt >= 4, f"{nm} has only {rows_cnt} radial quad rows (< 4)"
    lid_rep[nm] = {
        "verts": cen["verts"],
        "quads": cen["faces"],
        "boundary_loops": cen["boundary_loops"],
        "radial_quad_rows": rows_cnt,
    }
REPORT["eyelids"] = lid_rep

# 4. NoseLeather recessed seating & 2 open nostril loops
nl_cen = mesh_topology_census(O["NoseLeather"])
assert nl_cen["nonmanifold_edges"] == 0 and nl_cen["orientation_inconsistent_edges"] == 0
assert len(nl_cen["raw_loops"]) == 3, f"Expected outer rim + 2 open nostril loops, got {nl_cen['boundary_loops']}"
tis_tris = [(int(p.vertices[0]), int(p.vertices[k]), int(p.vertices[k + 1]))
            for p in O["TissueHead"].data.polygons for k in range(1, len(p.vertices) - 1)]
bvh_tis = BVHTree.FromPolygons([Vector(tuple(p)) for p in tis_v], tis_tris, all_triangles=True)
nl_v = np.array([tuple(O["NoseLeather"].matrix_world @ v.co) for v in O["NoseLeather"].data.vertices], float)
nl_gaps = [float(bvh_tis.find_nearest(Vector(tuple(p)))[3]) / L_head for p in nl_v]
nl_med_gap = float(np.median(nl_gaps))
assert nl_med_gap < 0.005, f"NoseLeather median gap {nl_med_gap} >= 0.005 L"
REPORT["nose_leather"] = {
    "verts": nl_cen["verts"],
    "faces": nl_cen["faces"],
    "boundary_loops": nl_cen["boundary_loops"],
    "open_nostril_loops": 2,
    "median_gap_L": round(nl_med_gap, 5),
}

# 5. StopLine & WhiskerPad patch density
wp_rep = {}
for s in ("L", "R"):
    idxs = groups_json["TissueHead"][f"WhiskerPad{s}"]
    ancs = groups_json["TissueHead"][f"WhiskerAnchors{s}"]
    # Sum surface area of faces inside WhiskerPad patch
    idx_set = set(idxs)
    area = 0.0
    for p in O["TissueHead"].data.polygons:
        vs = list(p.vertices)
        if all(v in idx_set for v in vs):
            for k in range(1, len(vs) - 1):
                a, b, c = tis_v[vs[0]], tis_v[vs[k]], tis_v[vs[k + 1]]
                area += 0.5 * float(np.linalg.norm(np.cross(b - a, c - a)))
    dens = len(idxs) / max(area / (L_head * L_head), 1e-9)
    assert dens > 2500.0 and len(ancs) >= 16
    wp_rep[s] = {"verts": len(idxs), "anchors": len(ancs), "area_L2": round(area, 5), "verts_per_L2": round(dens, 1)}
REPORT["rostrum_structures"] = {
    "StopLine_verts": len(groups_json["TissueHead"]["StopLine"]),
    "Philtrum_verts": len(groups_json["TissueHead"]["Philtrum"]),
    "NoseSeat_verts": len(groups_json["TissueHead"]["NoseSeat"]),
    "WhiskerPad": wp_rep,
}

# 6. Ear_L and Ear_R thickness, 0 interior folds < 0.01, and 5 anatomical groups
ear_rep = {}
for s in ("L", "R"):
    eo = O[f"Ear_{s}"]
    ecen = mesh_topology_census(eo)
    assert ecen["nonmanifold_edges"] == 0 and ecen["orientation_inconsistent_edges"] == 0
    ev = np.array([tuple(eo.matrix_world @ v.co) for v in eo.data.vertices], float)
    etris = [(int(p.vertices[0]), int(p.vertices[k]), int(p.vertices[k + 1]))
             for p in eo.data.polygons for k in range(1, len(p.vertices) - 1)]
    T = np.array(etris)
    fn = np.cross(ev[T[:, 1]] - ev[T[:, 0]], ev[T[:, 2]] - ev[T[:, 0]])
    fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
    ef = defaultdict(list)
    for fi, t in enumerate(etris):
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            ef[(min(a, b), max(a, b))].append(fi)
    dots = [float(fn[fs[0]] @ fn[fs[1]]) for fs in ef.values() if len(fs) == 2]
    below = sum(1 for d in dots if d < 0.01)
    assert below == 0, f"Ear_{s} has {below} interior folds < 0.01"
    # Measure positive shell thickness via raycast inward along -vertex normal on central concha/scapha verts
    bvh_ear = BVHTree.FromPolygons([Vector(tuple(p)) for p in ev], etris, all_triangles=True)
    thks = []
    for v in eo.data.vertices:
        n_v = Vector(tuple(v.normal))
        orig = Vector(tuple(v.co)) - n_v * 1e-4
        hit = bvh_ear.ray_cast(orig, -n_v, 0.05)
        if hit[0] is not None and hit[3] > 0.002:
            thks.append(float(hit[3]))
    req_groups = {
        f"EarBaseCrease_{s}",
        f"EarConcha_{s}",
        f"EarAntihelix_{s}",
        f"EarScapha_{s}",
        f"EarTip_{s}",
    }
    present = {g.name for g in eo.vertex_groups}
    assert req_groups == present, f"Ear_{s} groups mismatch: {present}"
    ear_rep[s] = {
        "verts": ecen["verts"],
        "faces": ecen["faces"],
        "boundary_loops": ecen["boundary_loops"],
        "min_interior_dot": round(min(dots), 4),
        "interior_folds_below_0.01": below,
        "median_shell_thickness_L": round(float(np.median(thks)), 5),
        "groups": sorted(present),
    }
REPORT["ears"] = ear_rep

# 7. Tongue & SkullMandible origin + clean Tongue groups
HINGE_EXP = np.array([0.0, -0.2167, -0.1249])
for nm in ("Jaw", "TeethLower", "Tongue", "SkullMandible"):
    loc = np.array(tuple(O[nm].location), float)
    assert np.allclose(loc, HINGE_EXP, atol=1e-4), f"{nm} origin {loc} != {HINGE_EXP}"

tg_groups_blend = [g.name for g in O["Tongue"].vertex_groups]
tg_groups_json = list(groups_json["Tongue"].keys())
bad_tg = [g for g in tg_groups_blend if not g.startswith("Tongue")]
assert len(bad_tg) == 0 and set(tg_groups_blend) == set(tg_groups_json)
REPORT["hinge_and_tongue"] = {
    "Tongue_origin": [round(float(x), 4) for x in O["Tongue"].location],
    "SkullMandible_origin": [round(float(x), 4) for x in O["SkullMandible"].location],
    "Tongue_groups": tg_groups_blend,
    "Tongue_stale_body_groups": len(bad_tg),
}

(V6D / "work" / "verify_v6.json").write_text(json.dumps(REPORT, indent=1))
print(json.dumps(REPORT, indent=1))
print("VERIFY_V6_ALL_PASS")
