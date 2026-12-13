"""Shared fur-card builder for ``characters/sen/scripts``."""

from __future__ import annotations

import math

import bpy
import numpy as np


def build_cards(chosen, path, *, widths, tints, texture_path, rng):
    """Build fur-card strips from ``chosen`` curves and export them to ``path`` as GLB."""
    verts, cols, uvs, faces, idx = [], [], [], [], [0]

    def add_card(pts, region):
        # resample to 5 points along the curve
        seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
        s = np.concatenate([[0], np.cumsum(seg)])
        if s[-1] < 1e-6:
            return
        q = np.stack(
            [np.interp(np.linspace(0, s[-1], 5), s, pts[:, k]) for k in range(3)],
            axis=1,
        )
        w0 = widths[region]
        side = np.array([1.0, 0.0, 0.0])
        tw = rng.uniform(-0.6, 0.6)
        base = idx[0]
        for i, p in enumerate(q):
            t = i / 4.0
            wdt = w0 * (1.0 - 0.85 * t)
            off = side * (wdt / 2) * math.cos(tw * t)
            offz = side * (wdt / 2) * math.sin(tw * t)
            for sgn in (-1, 1):
                verts.append(tuple(p + sgn * off + np.array([0, 0, sgn * offz[0]])))
                cols.append(tints[region])
                uvs.append((0.0 if sgn < 0 else 1.0, 1.0 - t))
            if i:
                a = base + 2 * (i - 1)
                faces.append((a, a + 1, a + 3, a + 2))
        idx[0] += 10

    for pts, region in chosen:
        add_card(pts, region)
    me = bpy.data.meshes.new("Cards")
    me.from_pydata(verts, [], [tuple(f) for f in faces])
    me.update()
    colattr = me.color_attributes.new(name="tint", type="FLOAT_COLOR", domain="POINT")
    for i, c in enumerate(cols):
        colattr.data[i].color = (*c, 1.0)
    uv = me.uv_layers.new(name="UVMap")
    for loop in me.loops:
        uv.data[loop.index].uv = uvs[loop.vertex_index]
    ob = bpy.data.objects.new("FurCards", me)
    bpy.context.scene.collection.objects.link(ob)
    m = bpy.data.materials.new("CardMat")
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(str(texture_path))
    vc = nt.nodes.new("ShaderNodeVertexColor")
    vc.layer_name = "tint"
    nt.links.new(vc.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    bsdf.inputs["Roughness"].default_value = 0.9
    m.surface_render_method = "DITHERED"
    me.materials.append(m)
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(path), export_format="GLB", use_selection=True
    )
    bpy.data.objects.remove(ob, do_unlink=True)
    return len(chosen)
