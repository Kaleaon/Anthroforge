"""Shared fur-state duplication helper for ``fur-craft/a17-states/work``."""

from __future__ import annotations

import bpy


def make_state_copy(base_ob, state_id, apply_fn):
    """Clone ``base_ob`` with unique particle settings and ``FurHair`` material."""
    ob = base_ob.copy()
    ob.data = base_ob.data.copy()
    ob.name = f"BaraWolfBody_{state_id}"
    bpy.context.scene.collection.objects.link(ob)
    # unique settings per system
    for ps in ob.particle_systems:
        ps.settings = ps.settings.copy()
        ps.settings.name = f"{ps.name}_{state_id}"
    # state material in the same hair slot
    me = ob.data
    slot = next(i for i, m in enumerate(me.materials) if m and m.name == "FurHair")
    mat = bpy.data.materials["FurHair"].copy()
    mat.name = f"FurHair_{state_id}"
    me.materials[slot] = mat
    for ps in ob.particle_systems:
        ps.settings.material = slot + 1
    if apply_fn:
        apply_fn(ob, mat)
    ob["fur_state"] = state_id
    return ob
