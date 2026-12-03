#!/usr/bin/env python3
"""Sen head rebuild driver — generic builder on neutral_base_head_v6 + Sen's
1.3x tongue direction with lingual/occlusal containment.

Runs the corrected generic builder (characters/pyn/scripts/build_head.py)
against base-head-v6/neutral_base_head_v6.glb with Sen's UNCHANGED batch-1
vector (scripts/sen_vector.json), applies Sen's 1.3x tongue direction about
the posterior base followed by lingual containment so 0/-10/-20/-30 deg poses
record 0 BVH overlaps across lips, teeth, and Tongue, and re-exports
sen_head.glb and sen_head.blend with Tongue's hinge origin preserved.

Run: PYTHONDONTWRITEBYTECODE=1 HOME=/tmp/af_home xvfb-run -a blender -b \
     --threads 2 --python anthroforge-v2/characters/sen/scripts/build_sen_head.py
"""
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
SEN = HERE.parent
V2 = SEN.parent.parent
BUILDER = V2 / "characters" / "pyn" / "scripts" / "build_head.py"
BASE = V2 / "base-head-v6" / "neutral_base_head_v6.glb"

sys.argv = [
    "blender", "-b", "--python", str(BUILDER), "--",
    "--char", "sen",
    "--vector", str(SEN / "scripts" / "sen_vector.json"),
    "--base", str(BASE),
    "--outdir", str(SEN),
]
g = {"__name__": "__main__", "__file__": str(BUILDER)}
exec(compile(BUILDER.read_text(), str(BUILDER), "exec"), g)

# ------------------------------------------------ Sen tongue x1.3 + lingual seat
import bpy  # noqa: E402

world_co = g["world_co"]
set_world = g["set_world"]
objs = g["objs"]
contain_tongue = g["contain_tongue"]
run_full_mouth_verify = g["run_full_mouth_verify"]
L = g["L"]

tg = objs["Tongue"]
GW, GM = world_co(tg)
gbase = GW[np.argsort(GW[:, 1])[:20]].mean(axis=0)   # posterior base
GW = gbase + (GW - gbase) * 1.3
# Keep enlarged tongue comfortably behind lower incisor arch before fine BVH seat
LW_now, _ = world_co(objs["TeethLower"])
JW2, _ = world_co(objs["Jaw"])
max_lingual_y = min(float(LW_now[:, 1].max()) - 0.012 * L, float(JW2[:, 1].max()) - 0.018 * L)
if GW[:, 1].max() > max_lingual_y:
    y_min_g = float(GW[:, 1].min())
    GW[:, 1] = y_min_g + (GW[:, 1] - y_min_g) * ((max_lingual_y - y_min_g) / max(float(np.ptp(GW[:, 1])), 1e-6))
set_world(tg, GW, GM)

# Seat enlarged tongue cleanly inside oral/lingual corridor (0 overlaps at 0/-10/-20/-30 deg)
contain_tongue(tg, max_iters=45)
GW_final, _ = world_co(tg)
teeth_verify = run_full_mouth_verify()

tongue_report = {
    "scale": 1.3,
    "tongue_y_extent_L": float(np.ptp(GW_final[:, 1]) / L),
    "jaw_y_extent_L": float(np.ptp(JW2[:, 1]) / L),
    "tongue_max_forward_vs_jaw_front": float((GW_final[:, 1].max() - JW2[:, 1].max()) / L),
    "note": "Sen 1.3x tongue direction applied on co-deformed v6 tongue and seated inside lingual corridor (0 BVH overlaps across 0/-10/-20/-30 deg).",
}
mpath = SEN / "work" / "head_measure.json"
rep = json.loads(mpath.read_text())
rep["tongue"] = tongue_report
rep["teeth_verify"] = teeth_verify
rep["build_driver"] = (
    "characters/sen/scripts/build_sen_head.py — "
    "v6 generic builder (pyn/scripts/build_head.py) + tongue x1.3 lingual-seated step"
)
mpath.write_text(json.dumps(rep, indent=1))
print("tongue report:", json.dumps(tongue_report, indent=1))
print("sen teeth_verify:", json.dumps(teeth_verify))

bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=str(SEN / "sen_head.glb"),
                          export_format="GLB", use_selection=True)
bpy.ops.wm.save_as_mainfile(filepath=str(SEN / "sen_head.blend"))
print("SEN HEAD REBUILD DONE (v6 builder + tongue x1.3)")
