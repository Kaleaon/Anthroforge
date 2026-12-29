#!/usr/bin/env python3
"""Render each demo pass with Cycles (headless; Workbench/Eevee abort
on this VM for lack of libEGL). Run:
  blender -b --python render_passes.py
Fixed camera/light/material across passes so only the sculpt changes."""
from pathlib import Path
import sys

import bpy

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from b4_render_common import setup  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "work"
REND = ROOT / "renders"
REND.mkdir(exist_ok=True)

MAT = setup(key_energy=900, fill_energy=260, clay_color=(0.62, 0.58, 0.55, 1))
for name in ("pass4",):
    for ob in list(bpy.context.scene.objects):
        if ob.type == "MESH":
            bpy.data.objects.remove(ob, do_unlink=True)
    bpy.ops.wm.obj_import(filepath=str(WORK / f"{name}.obj"))
    ob = bpy.context.active_object
    ob.data.materials.append(MAT)
    if name != "pass0_blockout":
        for poly in ob.data.polygons:
            poly.use_smooth = True
    bpy.context.scene.render.filepath = str(REND / f"{name}.png")
    bpy.ops.render.render(write_still=True)
    print("rendered", name)
print("done")
