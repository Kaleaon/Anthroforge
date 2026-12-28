"""Final measurement of the v4 deliverable with v3 stageF's rulers, verbatim,
plus facet/seam/teeth metrics computed identically on the delivered v3 and v4 blends."""
import bpy, json, math, sys
from pathlib import Path
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

_V2 = Path(__file__).resolve().parents[2]
if str(_V2) not in sys.path:
    sys.path.insert(0, str(_V2))
from v2_common.head_measure import measure, surface_metrics  # noqa: E402

V3D = "/home/hatch/workspace/anthroforge-v2/base-head-v3"
V4D = "/home/hatch/workspace/anthroforge-v2/base-head-v4"

def teeth_verify(upper_name, lower_names):
    """lower_names: list of objects that rotate with the jaw (split parts)."""
    U = bpy.data.objects[upper_name]
    H = np.array(tuple(bpy.data.objects["Jaw"].location))
    uv = [tuple(v.co) for v in U.data.vertices]
    ut = []
    for p in U.data.polygons:
        for t in range(1, len(p.vertices) - 1): ut.append((p.vertices[0], p.vertices[t], p.vertices[t + 1]))
    tu = BVHTree.FromPolygons([Vector(v) for v in uv], ut, all_triangles=True)
    lv0, lt = [], []
    for nm in lower_names:
        ob = bpy.data.objects[nm]
        base = len(lv0)
        lv0 += [tuple(ob.matrix_world @ v.co) for v in ob.data.vertices]
        for p in ob.data.polygons:
            for t in range(1, len(p.vertices) - 1): lt.append((p.vertices[0] + base, p.vertices[t] + base, p.vertices[t + 1] + base))
    lv0 = np.array(lv0)
    res = {}
    for deg in (-10, -20, -30):
        th = math.radians(deg)
        R = np.array([[1, 0, 0], [0, math.cos(th), -math.sin(th)], [0, math.sin(th), math.cos(th)]])
        lv = (lv0 - H) @ R.T + H
        tl = BVHTree.FromPolygons([Vector(v) for v in lv], lt, all_triangles=True)
        res[str(deg)] = {"overlap_pairs": len(tu.overlap(tl))}
    return res

# ---------------- v3 (fused arcade: verify not applicable; measure with TeethArcade as pal)
bpy.ops.wm.open_mainfile(filepath=V3D + "/neutral_base_head_v3.blend")
O3 = {o.name: o for o in bpy.data.objects}
m3 = measure(O3["TissueHead"], [O3["Ear_L"], O3["Ear_R"]], [O3["Eyeball_L"], O3["Eyeball_R"]], O3["TeethArcade"], O3["Jaw"])
s3 = surface_metrics()
print("V3 measure", json.dumps(m3)); print("V3 surface", json.dumps(s3))

# ---------------- v4
bpy.ops.wm.open_mainfile(filepath=V4D + "/neutral_base_head_v4.blend")
O4 = {o.name: o for o in bpy.data.objects}
m4 = measure(O4["TissueHead"], [O4["Ear_L"], O4["Ear_R"]], [O4["Eyeball_L"], O4["Eyeball_R"]], O4["TeethUpper"], O4["Jaw"])
s4 = surface_metrics()
tv4 = teeth_verify("TeethUpper", ["TeethLower"])
print("V4 measure", json.dumps(m4)); print("V4 surface", json.dumps(s4)); print("V4 teeth", json.dumps(tv4))

v3props = json.load(open(V3D + "/proportions.json"))
TARGETS = v3props["result"]
table, deltas, all_ok = {}, {}, True
for k, row in TARGETS.items():
    v3m = row["measured"]; v4m = m4.get(k)
    d3 = row["dev_pct"]; d4 = round(100 * (v4m - row["target"]) / row["target"], 1) if v4m is not None else None
    ok = (d4 is not None) and abs(d4) <= abs(d3) + 0.05
    all_ok = all_ok and ok
    table[k] = {"measured": v4m, "target": row["target"], "dev_pct": d4, "source": row["source"]}
    deltas[k] = {"v3_measured": v3m, "v4_measured": v4m, "v3_dev_pct": d3, "v4_dev_pct": d4, "within_v3_dev": ok}
props = {"meta": {"L_definition": "nose tip to occiput, tissue Y extent, normalised to 1.0",
                  "targets": "species-head-spec.md neutral column (unchanged from v3)",
                  "note": "v4 = v3 geometry subdivided + sculpt-smoothed, jaw seam re-cut, teeth split. Gates must hold |dev| <= v3's |dev|."},
         "result": table,
         "result_extra": {k: m4[k] for k in ("EarBaseHeight_abovePalate", "EarBase_belowSkullTop", "EarTip_aboveSkullTop", "FullHeadHeight", "eye_centre", "pal_z")},
         "v3_result": {k: v["measured"] for k, v in TARGETS.items()},
         "gate_deltas_v3_to_v4": deltas,
         "all_gates_within_v3_dev": all_ok,
         "surface_metrics": {"v3": s3, "v4": s4},
         "teeth_split_verify_bvh_overlap": tv4}
with open(V4D + "/proportions.json", "w") as f: json.dump(props, f, indent=1)
json.dump({"m3": m3, "s3": s3, "m4": m4, "s4": s4, "teeth": tv4, "all_ok": all_ok},
          open(V4D + "/work/final_measure_v4.json", "w"), indent=1)
print("ALL GATES WITHIN V3 DEV:", all_ok)
print("DELTAS", json.dumps(deltas, indent=1))
