"""Shared render helper for ``fur-prototype/work``."""

from __future__ import annotations

import bpy


def render(
    name,
    res,
    cam_pos,
    cam_tgt,
    lens,
    systems,
    cards_visible,
    *,
    cam,
    ob,
    cards0,
    sc,
    base,
    set_camera,
    set_system_visibility,
):
    """Position camera, toggle particle/card visibility, and render still to ``base/name.png``."""
    set_camera(cam, cam_pos, cam_tgt, lens=lens)
    set_system_visibility(ob, systems)
    cards0.hide_render = not cards_visible
    sc.render.resolution_x, sc.render.resolution_y = res
    sc.render.filepath = f"{base}/{name}.png"
    bpy.ops.render.render(write_still=True)
    print("RENDERED", name, flush=True)
