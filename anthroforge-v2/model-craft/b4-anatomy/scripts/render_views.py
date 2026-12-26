#!/usr/bin/env python3
"""Corrected re-render of the B4 pass OBJs (finisher pass, Nov 12 2026).

The original render_passes.py renders are unusable as evidence: Blender's
OBJ importer assumes Y-up, but build_passes.py writes Z-up OBJs, so the
torso was laid on its side (length along +Y) and the fixed camera framed
a horizontal tube in the corner of the frame.

Fix applied here, and nothing else: clear the rotation the OBJ importer
stamps on the object. The importer copies the vertex data verbatim AND
sets object rotation +90 deg about X (its Y-up assumption), which tips
an already-Z-up file over onto -Y. Setting rotation to zero leaves the
verbatim data standing as written: +Z up, +Y front. Camera position,
resolution and sample count are copied from the original script. One
further change, also evidence-driven: the original light energies
(900/260 W area disks ~2.5 m away) blow the clay out to flat white, so
no surface relief is readable in any frame; key/fill are reduced to
150/45 W and the clay albedo to 0.55 so the pass relief actually reads.
Outputs go to renders/passN_view.png; the original renders are kept.

Run: blender -b --threads 2 --python render_views.py
"""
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

MAT = setup(key_energy=150, fill_energy=45, clay_color=(0.55, 0.51, 0.48, 1))
for name in ("pass0_blockout", "pass1", "pass2", "pass3", "pass4"):
    for ob in list(bpy.context.scene.objects):
        if ob.type == "MESH":
            bpy.data.objects.remove(ob, do_unlink=True)
    bpy.ops.wm.obj_import(filepath=str(WORK / f"{name}.obj"))
    ob = bpy.context.active_object
    # THE FIX: OBJ data is already Z-up verbatim; the importer additionally
    # stamped rotation +90 deg about X (Y-up assumption), tipping the torso
    # onto -Y. Clear it and the mesh stands as authored.
    ob.rotation_euler = (0, 0, 0)
    ob.data.materials.append(MAT)
    if name != "pass0_blockout":
        for poly in ob.data.polygons:
            poly.use_smooth = True
    bpy.context.scene.render.filepath = str(REND / f"{name}_view.png")
    bpy.ops.render.render(write_still=True)
    print("rendered", name)
print("done")
