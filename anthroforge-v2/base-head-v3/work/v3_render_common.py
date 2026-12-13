"""Shared placement helper for ``base-head-v3/work`` comparison renders."""

from __future__ import annotations

from mathutils import Matrix, Vector


def place(objs, xoff, clay):
    """Normalise ``objs`` to unit Y-length, centre, translate to ``xoff``, and assign ``clay``."""
    vs = []
    for ob in objs:
        vs += [ob.matrix_world @ v.co for v in ob.data.vertices]
    L = max(v.y for v in vs) - min(v.y for v in vs)
    c = Vector(
        (
            sum(v.x for v in vs) / len(vs),
            sum(v.y for v in vs) / len(vs),
            sum(v.z for v in vs) / len(vs),
        )
    )
    M = (
        Matrix.Translation(Vector((xoff, 0, 0)))
        @ Matrix.Scale(1.0 / L, 4)
        @ Matrix.Translation(-c)
    )
    for ob in objs:
        ob.matrix_world = M @ ob.matrix_world
        ob.data.materials.clear()
        ob.data.materials.append(clay)
