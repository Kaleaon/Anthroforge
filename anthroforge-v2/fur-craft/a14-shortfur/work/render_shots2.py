"""A14 render pass v2 — flat studio world (the v3 HDRI world costs ~4.5x
per sample under this VM's CPU quota; bisected in work/probe3 runs).
Area-light studio: key / fill / rim. Close-ups render with only their
own group visible. Denoise on; samples sized for judgement, not print.
"""
import bpy, sys
from functools import partial
from pathlib import Path
from mathutils import Vector

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from shot_common import shoot as _shoot
ROOT = "/home/hatch/workspace/anthroforge-v2/fur-craft/a14-shortfur"
bpy.ops.wm.open_mainfile(filepath=ROOT + "/shortfur_compare.blend")
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.render.use_compositing = False
scene.cycles.use_denoising = True
scene.cycles.transparent_max_bounces = 32
scene.render.image_settings.file_format = 'PNG'

# flat world
w = bpy.data.worlds.new("A14Studio")
scene.world = w
bg = w.node_tree.nodes["Background"]
bg.inputs[0].default_value = (0.145, 0.145, 0.15, 1.0)
bg.inputs[1].default_value = 1.0

def look_at(obj, target):
    obj.rotation_euler = (target - obj.location).to_track_quat('-Z', 'Y').to_euler()

def area(name, pos, energy, size):
    ob = bpy.data.objects.new(name, bpy.data.lights.new(name, 'AREA'))
    ob.data.energy = energy; ob.data.shape = 'DISK'; ob.data.size = size
    ob.location = pos; scene.collection.objects.link(ob)
    look_at(ob, Vector((0, 0, 0)))
    return ob

area("A14_Key", Vector((1.8, 3.4, 2.8)), 260, 2.5)
area("A14_Fill", Vector((-3.2, 2.4, 0.3)), 90, 3.0)
rim = bpy.data.objects.get("A14_Rim")   # built into the blend already
if rim: rim.data.energy = 420

GROUPS = ["ctrl", "t1", "t2", "t3"]
def show_only(group):
    for ob in bpy.data.objects:
        if ob.type in ('CAMERA', 'LIGHT'):
            continue
        if ob.name == "A14_Floor":
            ob.hide_render = False
        elif group is None:
            ob.hide_render = False
        else:
            ob.hide_render = not (ob.name.startswith(f"A14_{group}_") or
                                  ob.name.startswith(f"A14_{group} ") or
                                  (group == "t2" and ob.name.startswith("A14_t2")) or
                                  ob.name == "A14_label_" + {"ctrl": "BASE", "t1": "T1 VELVET",
                                                              "t2": "T2 SHELLS", "t3": "T3 PELT"}[group])
    if group == "t2":   # shells belong to t2 whatever their prefix state
        for ob in bpy.data.objects:
            if "_shell" in ob.name:
                ob.hide_render = False

shoot = partial(_shoot, scene, ROOT)

if "--calib" in sys.argv:
    show_only("ctrl")
    shoot("CamClose_ctrl", "calib_ctrl", 300, 300, 16)
else:
    for g in GROUPS:
        show_only(g)
        shoot(f"CamClose_{g}", f"render_close_{g}", 720, 720, 32)
    show_only("t2")
    shoot("CamGrazeT2", "render_grazing_t2", 1000, 700, 32)
    show_only(None)
    shoot("CamLineup", "render_lineup", 1440, 780, 28)
print("A14 RENDERS DONE", flush=True)
