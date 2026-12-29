"""Shared Cycles studio setup for B4 anatomy pass renders."""

from __future__ import annotations

import sys
from pathlib import Path

import bpy

_V2 = str(Path(__file__).resolve().parents[3])
if _V2 not in sys.path:
    sys.path.insert(0, _V2)
from v2_common.blender_scene import aim_camera  # noqa: E402


def setup(
    *,
    key_energy: float = 900,
    fill_energy: float = 260,
    clay_color: tuple[float, float, float, float] = (0.62, 0.58, 0.55, 1),
):
    """Initialize a headless Cycles CPU studio scene and return the Clay material."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 48
    sc.cycles.device = "CPU"
    sc.render.resolution_x = 460
    sc.render.resolution_y = 580
    sc.render.film_transparent = False
    sc.world = bpy.data.worlds.new("W")
    sc.world.node_tree.nodes["Background"].inputs[0].default_value = (0.16, 0.16, 0.17, 1)
    sc.world.node_tree.nodes["Background"].inputs[1].default_value = 0.7
    cam = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
    sc.collection.objects.link(cam)
    cam.location = (1.02, 1.72, 1.06)
    aim_camera(cam, (0, 0, 0.66))
    sc.camera = cam
    for loc, energy, size in (
        ((1.6, 1.8, 2.4), key_energy, 2.0),
        ((-1.8, 0.6, 1.2), fill_energy, 2.5),
    ):
        ld = bpy.data.lights.new("L", "AREA")
        ld.energy = energy
        ld.shape = "DISK"
        ld.size = size
        lo = bpy.data.objects.new("L", ld)
        lo.location = loc
        sc.collection.objects.link(lo)
        aim_camera(lo, (0, 0, 0.66))
    mat = bpy.data.materials.new("Clay")
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = clay_color
    bsdf.inputs["Roughness"].default_value = 0.62
    return mat
