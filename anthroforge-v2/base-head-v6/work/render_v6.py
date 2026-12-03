#!/usr/bin/env python3
"""Clay studio renders for neutral_base_head_v6:
  - head_v6_front.png
  - head_v6_threequarter.png
  - head_v6_profile.png
  - head_v6_jawopen_threequarter.png (-25 deg)

Matches render_v5.py camera & lighting setup for 1:1 comparison; Note that
Tongue in v6 already carries its origin at H = (0, -0.2167, -0.1249), so
Jaw, TeethLower, and Tongue all rotate purely via rotation_euler!
"""
import math
from pathlib import Path

import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
RENDERS = OUT / "renders"
RENDERS.mkdir(parents=True, exist_ok=True)

bpy.ops.wm.open_mainfile(filepath=str(OUT / "neutral_base_head_v6.blend"))
REF = {"Skull", "SkullMandible", "Muscles"}
O = {o.name: o for o in bpy.data.objects}
FINAL = [n for n, o in O.items() if o.type == "MESH" and n not in REF]

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 48
scene.cycles.use_denoising = False
scene.cycles.device = "CPU"
scene.render.resolution_x = 950
scene.render.resolution_y = 950

world = bpy.data.worlds.new("W")
world.use_nodes = True
scene.world = world
bg = world.node_tree.nodes["Background"]
bg.inputs["Color"].default_value = (0.16, 0.16, 0.17, 1.0)
bg.inputs["Strength"].default_value = 1.15


def sun(name, rot, energy, color=(1, 1, 1)):
    d = bpy.data.lights.new(name, "SUN")
    d.energy = energy
    d.color = color
    o = bpy.data.objects.new(name, d)
    o.rotation_euler = rot
    scene.collection.objects.link(o)


sun("KeySun", (math.radians(55), math.radians(10), math.radians(35)), 3.2)
sun("FillSun", (math.radians(70), math.radians(-15), math.radians(-120)), 1.1, (0.9, 0.95, 1.0))
sun("BackSun", (math.radians(100), math.radians(20), math.radians(160)), 1.6, (1.0, 0.98, 0.92))

clay = bpy.data.materials.new("Clay")
clay.use_nodes = True
bsdf = clay.node_tree.nodes["Principled BSDF"]
bsdf.inputs["Base Color"].default_value = (0.72, 0.70, 0.68, 1.0)
bsdf.inputs["Roughness"].default_value = 0.58

clay_dark = bpy.data.materials.new("ClayFeature")
clay_dark.use_nodes = True
bsdf_d = clay_dark.node_tree.nodes["Principled BSDF"]
bsdf_d.inputs["Base Color"].default_value = (0.50, 0.48, 0.47, 1.0)
bsdf_d.inputs["Roughness"].default_value = 0.45

clay_eye = bpy.data.materials.new("ClayEye")
clay_eye.use_nodes = True
bsdf_e = clay_eye.node_tree.nodes["Principled BSDF"]
bsdf_e.inputs["Base Color"].default_value = (0.86, 0.85, 0.83, 1.0)
bsdf_e.inputs["Roughness"].default_value = 0.25

for n in FINAL:
    o = O[n]
    o.hide_render = False
    o.data.materials.clear()
    if n in ("Iris_L", "Iris_R", "Pupil_L", "Pupil_R", "NoseLeather", "LidMargin_L", "LidMargin_R"):
        o.data.materials.append(clay_dark)
    elif n in ("Eyeball_L", "Eyeball_R", "TeethUpper", "TeethLower"):
        o.data.materials.append(clay_eye)
    else:
        o.data.materials.append(clay)
for n in REF:
    if n in O:
        O[n].hide_render = True

cam_data = bpy.data.cameras.new("Cam")
cam_data.lens = 82
cam = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam


def look_at(obj, target):
    obj.rotation_euler = (target - obj.location).to_track_quat("-Z", "Y").to_euler()


def shoot(name, pos, target):
    cam.location = pos
    look_at(cam, target)
    scene.render.filepath = str(RENDERS / name)
    bpy.ops.render.render(write_still=True)


def pose_jaw(deg):
    rad = math.radians(deg)
    for nm in ("Jaw", "TeethLower", "Tongue"):
        O[nm].rotation_mode = "XYZ"
        O[nm].rotation_euler = (rad, 0.0, 0.0)
    bpy.context.view_layer.update()


def unpose():
    for nm in ("Jaw", "TeethLower", "Tongue"):
        O[nm].rotation_mode = "XYZ"
        O[nm].rotation_euler = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()


shoot("head_v6_front.png", Vector((0, 2.1, 0.10)), Vector((0, -0.01, 0.05)))
shoot("head_v6_threequarter.png", Vector((1.35, 1.45, 0.62)), Vector((0, -0.01, 0.03)))
shoot("head_v6_profile.png", Vector((2.1, 0, 0.06)), Vector((0, -0.01, 0.02)))
pose_jaw(-25)
shoot("head_v6_jawopen_threequarter.png", Vector((1.35, 1.45, 0.62)), Vector((0, -0.01, 0.03)))
unpose()
print("V6 RENDERS DONE", sorted(FINAL))
