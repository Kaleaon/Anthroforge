"""Headless unit tests for ``v2_common.head_measure`` and ``v2_common.head_mouth``.

Verifies that pure-NumPy/Python helpers import and execute cleanly with
``sys.modules["bpy"] = None`` (no Blender runtime required), and validates
optional callback overrides on ``muzzle_surface_true`` plus missing-group
semantics on ``group_set`` vs ``group_idx``.
"""

from __future__ import annotations

import math
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
V2 = WS / "anthroforge-v2"
if str(V2) not in sys.path:
    sys.path.insert(0, str(V2))


def test_head_measure_and_head_mouth_import_without_bpy():
    """Both ``v2_common.head_measure`` and ``v2_common.head_mouth`` import
    cleanly when ``bpy`` and ``mathutils`` are blocked, with zero stdout/stderr."""
    probe = (
        "import sys\n"
        f"sys.path.insert(0, {str(V2)!r})\n"
        "sys.modules['bpy'] = None\n"
        "sys.modules['mathutils'] = None\n"
        "sys.modules['mathutils.bvhtree'] = None\n"
        "from v2_common import head_measure, head_mouth\n"
        "assert callable(head_measure.section)\n"
        "assert callable(head_measure.key5)\n"
        "assert callable(head_mouth.Rx)\n"
        "assert callable(head_mouth.rot_x)\n"
        "assert callable(head_mouth.tri_stats)\n"
        "assert callable(head_mouth.col_and_dist)\n"
        "assert callable(head_mouth.strip_strain)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout == ""
    assert proc.stderr == ""


def test_section_and_key5_without_bpy(monkeypatch):
    """``section`` and ``key5`` work cleanly with ``sys.modules['bpy'] = None``."""
    monkeypatch.setitem(sys.modules, "bpy", None)
    from v2_common.head_measure import key5, section

    # key5 rounds to 5 decimals and returns a hashable 3-tuple of floats
    assert key5(np.array([0.123456, -0.000004, 1.999999])) == (0.12346, -0.0, 2.0)
    assert key5((1, 2, 3)) == (1.0, 2.0, 3.0)

    # Unit box along x in [-1, 1], y in [0, 2], z in [0, 1] (top + bottom quads)
    P = np.array(
        [
            [-1.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [1.0, 2.0, 0.0],
            [-1.0, 2.0, 0.0],
            [-1.0, 0.0, 1.0],
            [1.0, 0.0, 1.0],
            [1.0, 2.0, 1.0],
            [-1.0, 2.0, 1.0],
        ],
        dtype=float,
    )
    F = [(0, 1, 2, 3), (4, 5, 6, 7)]

    res = section(P, F, 1.0)
    assert res == {"width": 2.0, "chord_len": 4.0, "n_pts": 4}

    # Plane outside mesh returns None
    assert section(P, F, 3.0) is None


def test_rx_and_rot_x_without_bpy(monkeypatch):
    """``Rx`` produces an orthonormal X-axis rotation matrix and ``rot_x``
    rotates points rigidly around the explicit ``hinge``."""
    monkeypatch.setitem(sys.modules, "bpy", None)
    from v2_common.head_mouth import Rx, rot_x

    R0 = Rx(0.0)
    np.testing.assert_allclose(R0, np.eye(3), atol=1e-12)

    R90 = Rx(90.0)
    np.testing.assert_allclose(R90.T @ R90, np.eye(3), atol=1e-12)
    assert np.isclose(np.linalg.det(R90), 1.0, atol=1e-12)
    np.testing.assert_allclose(R90 @ np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0]), atol=1e-12)

    hinge = np.array([0.0, -0.1, -0.2])
    pts = np.array([hinge, hinge + np.array([0.5, 1.0, 0.0]), hinge + np.array([-0.2, 0.0, 0.5])])
    rotated = rot_x(pts, -30.0, hinge)

    # Hinge is a fixed point
    np.testing.assert_allclose(rotated[0], hinge, atol=1e-12)
    # Distances from hinge are preserved
    d0 = np.linalg.norm(pts - hinge, axis=1)
    d1 = np.linalg.norm(rotated - hinge, axis=1)
    np.testing.assert_allclose(d1, d0, atol=1e-12)
    # Rotating back restores original points
    restored = rot_x(rotated, 30.0, hinge)
    np.testing.assert_allclose(restored, pts, atol=1e-12)


def test_tri_stats_col_and_dist_and_strip_strain_without_bpy(monkeypatch):
    """``tri_stats``, ``col_and_dist``, and ``strip_strain`` (both
    ``assert_no_flips=False`` and ``True``) work with ``bpy`` blocked."""
    monkeypatch.setitem(sys.modules, "bpy", None)
    from v2_common.head_mouth import col_and_dist, strip_strain, tri_stats

    P0 = np.array(
        [
            [0.0, 0.0, 0.0],
            [2.0, 0.0, 0.0],
            [0.0, 3.0, 0.0],
            [1.0, 1.0, 0.0],
        ],
        dtype=float,
    )
    tris = [(0, 1, 2)]

    areas, normals = tri_stats(P0, tris)
    np.testing.assert_allclose(areas, [3.0], atol=1e-12)
    np.testing.assert_allclose(normals, [[0.0, 0.0, 1.0]], atol=1e-12)

    # col_and_dist picks nearest rim point
    rim = np.array([[0.0, 0.0, 0.0], [1.0, 1.1, 0.0], [5.0, 5.0, 0.0]])
    k, dk = col_and_dist(P0, 3, rim)
    assert k == 1
    assert math.isclose(dk, 0.1, abs_tol=1e-12)

    # strip_strain on unchanged mesh
    same = strip_strain(P0, P0.copy(), tris, assert_no_flips=True)
    assert same == {
        "max_edge_stretch": 1.0,
        "min_area_ratio": 1.0,
        "flipped": 0,
        "tris": 1,
    }

    # strip_strain on 2x uniform scale
    scaled = strip_strain(P0, P0 * 2.0, tris, assert_no_flips=True)
    assert scaled == {
        "max_edge_stretch": 2.0,
        "min_area_ratio": 4.0,
        "flipped": 0,
        "tris": 1,
    }

    # strip_strain on flipped triangle (swap y sign of vertex 2)
    P_flip = P0.copy()
    P_flip[2] = [0.0, -3.0, 0.0]
    unasserted = strip_strain(P0, P_flip, tris, assert_no_flips=False)
    assert unasserted["flipped"] == 1
    assert unasserted["tris"] == 1

    with pytest.raises(AssertionError, match="Flipped faces in lip-part test: 1"):
        strip_strain(P0, P_flip, tris, assert_no_flips=True)


def test_group_set_fallback_vs_group_idx_keyerror(monkeypatch):
    """``group_set`` returns ``set()`` for missing vertex groups while
    ``group_idx`` raises ``KeyError``."""
    monkeypatch.setitem(sys.modules, "bpy", None)
    from v2_common.head_measure import group_set
    from v2_common.head_mouth import group_idx

    class _GroupEntry:
        def __init__(self, index: int):
            self.index = index

    class _VertexGroups(dict):
        def find(self, name: str) -> int:
            return self[name].index if name in self else -1

    class _VGroupRef:
        def __init__(self, group: int):
            self.group = group

    class _Vert:
        def __init__(self, index: int, groups: list[int]):
            self.index = index
            self.groups = [_VGroupRef(g) for g in groups]

    obj = types.SimpleNamespace(
        vertex_groups=_VertexGroups({"LipCage": _GroupEntry(0)}),
        data=types.SimpleNamespace(
            vertices=[_Vert(5, [0]), _Vert(2, [0]), _Vert(7, [1])],
        ),
    )

    assert group_set(obj, "LipCage") == {2, 5}
    assert group_set(obj, "Missing") == set()
    assert group_idx(obj, "LipCage") == [2, 5]
    with pytest.raises(KeyError):
        group_idx(obj, "Missing")


def test_muzzle_surface_true_zero_args_and_overrides(monkeypatch):
    """``muzzle_surface_true()`` succeeds with zero arguments using default
    shared helpers and also respects optional keyword overrides."""
    from v2_common import head_measure

    class _Vec:
        def __init__(self, x: float, y: float, z: float):
            self.x, self.y, self.z = float(x), float(y), float(z)

        def __iter__(self):
            return iter((self.x, self.y, self.z))

        def __add__(self, other):
            return _Vec(self.x + other.x, self.y + other.y, self.z + other.z)

        def __truediv__(self, s: float):
            return _Vec(self.x / s, self.y / s, self.z / s)

    class _IdentityMat:
        def __matmul__(self, v):
            return v

    def _mesh_obj(name: str, verts: list[tuple[float, float, float]], polys: list[tuple[int, ...]]):
        return types.SimpleNamespace(
            name=name,
            type="MESH",
            matrix_world=_IdentityMat(),
            data=types.SimpleNamespace(
                vertices=[types.SimpleNamespace(co=_Vec(*v)) for v in verts],
                polygons=[types.SimpleNamespace(vertices=p) for p in polys],
            ),
        )

    tissue = _mesh_obj(
        "TissueHead",
        [(-0.2, 0.0, 0.0), (0.2, 0.0, 0.0), (0.2, 0.4, 0.0), (-0.2, 0.4, 0.0)],
        [(0, 1, 2, 3)],
    )
    jaw = _mesh_obj(
        "Jaw",
        [(-0.25, 0.0, -0.1), (0.25, 0.0, -0.1), (0.25, 0.4, -0.1), (-0.25, 0.4, -0.1)],
        [(0, 1, 2, 3)],
    )
    eye_l = _mesh_obj("Eyeball_L", [(-0.1, 0.0, 0.0)], [])
    eye_r = _mesh_obj("Eyeball_R", [(0.1, 0.0, 0.0)], [])

    fake_bpy = types.SimpleNamespace(
        data=types.SimpleNamespace(objects=[tissue, jaw, eye_l, eye_r])
    )
    fake_mathutils = types.SimpleNamespace(Vector=lambda t: _Vec(*t))
    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    monkeypatch.setitem(sys.modules, "mathutils", fake_mathutils)

    # Zero-argument call uses shared defaults
    res = head_measure.muzzle_surface_true()
    assert res["ycan"] == 0.2
    assert res["tissue_only"]["width"] == 0.4
    assert res["merged"]["width"] == 0.5

    # Keyword overrides are respected
    called = {"wv": 0, "po": 0, "cent": 0, "sec": 0}

    def custom_wv(ob):
        called["wv"] += 1
        return head_measure.world_verts(ob)

    def custom_po(ob):
        called["po"] += 1
        return head_measure.polys_of(ob)

    def custom_cent(vs):
        called["cent"] += 1
        return head_measure.cent(vs)

    def custom_sec(P, F, y):
        called["sec"] += 1
        return head_measure.section(P, F, y)

    res2 = head_measure.muzzle_surface_true(
        world_verts=custom_wv,
        polys_of=custom_po,
        cent=custom_cent,
        section=custom_sec,
    )
    assert res2 == res
    assert called == {"wv": 2, "po": 2, "cent": 2, "sec": 2}
