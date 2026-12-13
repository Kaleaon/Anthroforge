"""Shared Blender 5.2 scene, lighting, camera, material, and I/O helpers."""

from __future__ import annotations

import os

import bpy
import numpy as np


def evaluated(human, M):
    """Return evaluated world-space vertex positions for ``human`` using matrix ``M``."""
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev = human.evaluated_get(dg)
    co = np.empty(len(ev.data.vertices) * 3)
    ev.data.vertices.foreach_get("co", co)
    return co.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]


def sun(scene, name, rot, energy, color=(1, 1, 1)):
    """Create and link a SUN light into ``scene``."""
    d = bpy.data.lights.new(name, "SUN")
    d.energy = energy
    d.color = color
    o = bpy.data.objects.new(name, d)
    o.rotation_euler = rot
    scene.collection.objects.link(o)


def clay(name, rgb, rough=0.85):
    """Create a Principled BSDF clay material with RGB base color and roughness."""
    m = bpy.data.materials.new(name)
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
    bsdf.inputs["Roughness"].default_value = rough
    return m


def world_stl(obj, path):
    """Export evaluated ``obj`` transformed into world space as an STL file."""
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = bpy.data.meshes.new_from_object(ev)
    me.transform(obj.matrix_world)
    tmp = bpy.data.objects.new("tmp_stl", me)
    bpy.context.collection.objects.link(tmp)
    bpy.ops.object.select_all(action="DESELECT")
    tmp.select_set(True)
    bpy.context.view_layer.objects.active = tmp
    bpy.ops.wm.stl_export(filepath=path, export_selected_objects=True)
    bpy.data.objects.remove(tmp, do_unlink=True)
    bpy.data.meshes.remove(me)


def add_light(name, loc, energy, size=2.0):
    """Create and link a DISK AREA light at ``loc``."""
    ld = bpy.data.lights.new(name, "AREA")
    ld.energy = energy
    ld.shape = "DISK"
    ld.size = size
    lo = bpy.data.objects.new(name, ld)
    bpy.context.collection.objects.link(lo)
    lo.location = loc
    return lo


def add_camera(name, loc, target, lens=55, *, aim):
    """Create, link, place, and aim a camera using the caller's ``aim`` helper."""
    cd = bpy.data.cameras.new(name)
    co = bpy.data.objects.new(name, cd)
    bpy.context.collection.objects.link(co)
    co.location = loc
    aim(co, target)
    cd.lens = lens
    return co


def import_part(parts_dir, fname):
    """Import a GLB/glTF part from ``parts_dir`` and return ``(new_objs, roots)``."""
    before = set(bpy.context.scene.objects)
    bpy.ops.import_scene.gltf(filepath=os.path.join(parts_dir, fname))
    new = [o for o in bpy.context.scene.objects if o not in before]
    roots = [o for o in new if o.parent is None]
    return new, roots
