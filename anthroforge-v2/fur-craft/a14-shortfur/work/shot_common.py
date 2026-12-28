"""Shared Cycles shot-render helper for ``fur-craft/a14-shortfur/work``."""

from __future__ import annotations

import time

import bpy


def shoot(scene, out_dir, cam_name, out, w, h, samples):
    """Render ``cam_name`` into ``out_dir`` at ``(w, h)`` with ``samples`` Cycles samples."""
    t0 = time.time()
    scene.camera = bpy.data.objects[cam_name]
    scene.render.resolution_x = w
    scene.render.resolution_y = h
    scene.cycles.samples = samples
    scene.render.filepath = out_dir + "/renders/" + out
    bpy.ops.render.render(write_still=True)
    print(f"A14 SHOT {out} {time.time()-t0:.0f}s", flush=True)
