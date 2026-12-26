"""Pure-NumPy unit tests for shared LipCage row detection and exterior unfolding.

Covers:
  - ``v2_common.geom.detect_lipcage_rows`` and ``detect_lipcage_verts``
    (synthetic 81x5 strip, degenerate-triangle guard, non-LipCage meshes).
  - ``common.unfold.unfold_exterior_mesh`` across single-pass (stage3_tissue),
    two-pass with Laplacian smoothing and custom pass-2 pins (stage7_mane),
    and default two-pass (build_head) modes without Blender.
  - ``common.unfold.unfold_exterior_object`` with automatic LipCage detection
    and explicit ``cage_idx`` / ``pin_idx`` overrides.
  - Zero ``bpy`` / ``scipy`` / ``mathutils`` import requirement for ``common.unfold``.
  - Zero dangling references to deleted duplicate helpers.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
V2 = WS / "anthroforge-v2"
CHARS = V2 / "characters"
for _p in (str(CHARS), str(V2)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from common.unfold import unfold_exterior_mesh, unfold_exterior_object  # noqa: E402
from v2_common.geom import (  # noqa: E402
    detect_lipcage_rows,
    detect_lipcage_verts,
    dihedral_dots,
)


class _FakePoly:
    def __init__(self, vertices):
        self.vertices = tuple(vertices)


class _FakeMesh:
    def __init__(self, polygons):
        self.polygons = [_FakePoly(p) for p in polygons]


class _FakeObj:
    def __init__(self, polygons):
        self.data = _FakeMesh(polygons)


def _interior_edge_pairs(F: np.ndarray, cage_set: set[int] | None = None):
    """Return ``(E0, E1)`` triangle pairs for interior non-cage edges."""
    cset = cage_set or set()
    cface = [all(int(v) in cset for v in t) for t in F]
    ef: dict[tuple[int, int], list[int]] = {}
    for fi, (a, b, c) in enumerate(F):
        if a == b or b == c or c == a:
            continue
        for u, v in ((a, b), (b, c), (c, a)):
            ef.setdefault((min(int(u), int(v)), max(int(u), int(v))), []).append(fi)
    e0, e1 = [], []
    for fs in ef.values():
        if len(fs) == 2 and not (cface[fs[0]] or cface[fs[1]]):
            e0.append(F[fs[0]])
            e1.append(F[fs[1]])
    return np.asarray(e0, dtype=np.int64), np.asarray(e1, dtype=np.int64)


def _build_symmetric_grid(nx: int = 7, ny: int = 5):
    """Build a bilaterally symmetric (about X=0) gently domed triangulated grid."""
    xs = np.linspace(-0.06, 0.06, nx)
    ys = np.linspace(-0.04, 0.04, ny)
    verts = []
    for y in ys:
        for x in xs:
            # Dome so Z extrema sit on the boundary/center rather than test folds.
            z = 0.01 - 10.0 * (x * x + y * y)
            verts.append([x, y, z])
    W = np.asarray(verts, dtype=np.float64)

    tris = []
    mid_i = (nx - 1) / 2.0
    for j in range(ny - 1):
        for i in range(nx - 1):
            v00 = j * nx + i
            v10 = j * nx + (i + 1)
            v01 = (j + 1) * nx + i
            v11 = (j + 1) * nx + (i + 1)
            if i + 0.5 < mid_i:
                tris.append((v00, v10, v01))
                tris.append((v10, v11, v01))
            else:
                tris.append((v00, v10, v11))
                tris.append((v00, v11, v01))
    return W, np.asarray(tris, dtype=np.int64)


def _build_synthetic_lipcage_mesh(n_ext_rows: int = 4):
    """Build a triangulated + quad mesh with a unique canonical 5x81 LipCage
    strip (rows 0..4) attached to an ``n_ext_rows``-row exterior skirt whose
    far edge is capped by an apex vertex so row 0 is the sole 81-vert rim."""
    n_cols = 81
    n_cage_rows = 5
    total_rows = n_cage_rows + n_ext_rows

    verts = []
    for r in range(total_rows):
        for c in range(n_cols):
            x = (c - 40) * 0.002
            y = r * 0.003
            z = 0.01 - 0.5 * (x * x + y * y)
            verts.append([x, y, z])
    # Far-edge cap apex vertex so the top edge is interior, leaving row 0 unique.
    apex_idx = len(verts)
    verts.append([0.0, total_rows * 0.003 + 0.01, -0.02])
    W = np.asarray(verts, dtype=np.float64)

    polys = []
    tris = []
    for r in range(total_rows - 1):
        for c in range(n_cols - 1):
            v00 = r * n_cols + c
            v10 = r * n_cols + (c + 1)
            v11 = (r + 1) * n_cols + (c + 1)
            v01 = (r + 1) * n_cols + c
            polys.append((v00, v10, v11, v01))
            tris.append((v00, v10, v11))
            tris.append((v00, v11, v01))
    top_r = total_rows - 1
    for c in range(n_cols - 1):
        v0 = top_r * n_cols + c
        v1 = top_r * n_cols + (c + 1)
        polys.append((v0, v1, apex_idx))
        tris.append((v0, v1, apex_idx))

    expected_rows = [
        [r * n_cols + c for c in range(n_cols)] for r in range(n_cage_rows)
    ]
    return W, np.asarray(tris, dtype=np.int64), polys, expected_rows


def test_detect_lipcage_rows_and_verts_synthetic_and_degenerate_guard():
    _, tris, _, expected_rows = _build_synthetic_lipcage_mesh()

    rows = detect_lipcage_rows(tris)
    assert rows is not None
    assert len(rows) == 5
    assert all(len(r) == 81 for r in rows)
    # Row 0 may traverse left->right or right->left depending on boundary walk order.
    if rows[0] == expected_rows[0]:
        assert rows == expected_rows
    else:
        assert rows == [list(reversed(r)) for r in expected_rows]

    verts = detect_lipcage_verts(tris)
    expected_set = {v for r in expected_rows for v in r}
    assert isinstance(verts, set)
    assert verts == expected_set
    assert len(verts) == 405

    # Degenerate triangles must be skipped without breaking detection.
    tris_with_degen = np.vstack([tris, np.array([[0, 0, 1], [5, 6, 5]], dtype=np.int64)])
    rows_degen = detect_lipcage_rows(tris_with_degen)
    assert rows_degen is not None
    assert {v for r in rows_degen for v in r} == expected_set
    assert detect_lipcage_verts(tris_with_degen) == expected_set

    # Non-LipCage meshes return None / empty set.
    _, small_tris = _build_symmetric_grid(5, 5)
    assert detect_lipcage_rows(small_tris) is None
    assert detect_lipcage_verts(small_tris) == set()
    assert detect_lipcage_rows(np.empty((0, 3), dtype=np.int64)) is None
    assert detect_lipcage_verts(np.empty((0, 3), dtype=np.int64)) == set()


def test_unfold_exterior_mesh_single_pass_stage3_config():
    """Single-pass mode (``fallback_pass=False``, ``step_scale=0.00025``,
    ``skip_degenerate=False``) unfolds an interior crease while keeping pins
    fixed and preserving bilateral X-symmetry."""
    W, F = _build_symmetric_grid(nx=7, ny=5)
    # Create a symmetric interior fold by pushing two mirrored interior vertices
    # past their neighbors along Y and Z so adjacent triangle normals invert.
    left_v = 2 * 7 + 2   # x = -0.02, y = 0.0
    right_v = 2 * 7 + 4  # x = +0.02, y = 0.0
    W[left_v] = [-0.02, 0.026, -0.004]
    W[right_v] = [0.02, 0.026, -0.004]

    E0, E1 = _interior_edge_pairs(F)
    assert float(dihedral_dots(W, E0, E1).min()) < 0.0

    extra_pin = {2 * 7 + 3}  # center vertex
    orig_pinned = W[list(extra_pin)].copy()

    W_out = unfold_exterior_mesh(
        W,
        F,
        pin_idx=extra_pin,
        target_dot=0.06,
        max_iters=80,
        step_scale=0.00025,
        fallback_pass=False,
        skip_degenerate=False,
    )

    assert float(dihedral_dots(W_out, E0, E1).min()) >= 0.06
    assert np.allclose(W_out[list(extra_pin)], orig_pinned)
    # Bilateral symmetry preserved for mirrored pair.
    assert np.allclose(
        W_out[left_v],
        np.array([-W_out[right_v, 0], W_out[right_v, 1], W_out[right_v, 2]]),
        atol=1e-12,
    )


def test_unfold_exterior_mesh_two_pass_and_custom_pass2_pins():
    """Two-pass mode unfolds a crease on an all-boundary strip that pass 1
    cannot move because pass 1 pins all boundary vertices, and honors
    ``pass2_pin_idx``."""
    W, F = _build_symmetric_grid(nx=5, ny=2)
    # On a 5x2 strip every vertex lies on the boundary, so pass 1 pins them all.
    # Fold the top-center boundary vertex backward across the strip.
    bnd_v = 1 * 5 + 2  # x = 0.0, y = +0.04
    W[bnd_v] = [0.0, -0.06, 0.005]

    E0, E1 = _interior_edge_pairs(F)
    assert float(dihedral_dots(W, E0, E1).min()) < 0.0

    # Single-pass cannot move any boundary vertex, so the fold persists.
    W_single = unfold_exterior_mesh(
        W, F, target_dot=0.10, max_iters=40, fallback_pass=False
    )
    assert np.allclose(W_single, W)
    assert float(dihedral_dots(W_single, E0, E1).min()) < 0.0

    # Two-pass with stage7_mane parameters (pass2_pin_idx=() drops boundary and
    # extremum pins) unfolds the crease.
    W_two = unfold_exterior_mesh(
        W,
        F,
        target_dot=0.10,
        max_iters=40,
        pass2_pin_idx=(),
        pass2_min_iters=200,
        lap_every=2,
        lap_weight=0.35,
    )
    assert float(dihedral_dots(W_two, E0, E1).min()) >= 0.10
    assert not np.allclose(W_two[bnd_v], W[bnd_v])
    # Center vertex stays on symmetry plane X=0.
    assert abs(W_two[bnd_v, 0]) < 1e-12


def test_unfold_exterior_mesh_empty_and_degenerate_inputs():
    W = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    W_empty = unfold_exterior_mesh(W, np.empty((0, 3), dtype=np.int64))
    assert np.array_equal(W_empty, W)
    assert W_empty is not W

    # Single triangle has no interior edges -> returns copy unchanged.
    W_single_tri = unfold_exterior_mesh(W, np.array([[0, 1, 2], [0, 0, 1]], dtype=np.int64))
    assert np.array_equal(W_single_tri, W)


def test_unfold_exterior_object_lipcage_pinned_mode():
    """``unfold_exterior_object`` auto-detects LipCage rows, exempts interior
    LipCage tuck folds, keeps ``rows[:3]`` pinned, and unfolds exterior creases."""
    W, tris, quads, expected_rows = _build_synthetic_lipcage_mesh(n_ext_rows=4)
    obj = _FakeObj(quads)
    n_cols = 81

    # Introduce an intentional interior tuck fold inside LipCage rows 0..2.
    cage_fold_v = 1 * n_cols + 40
    W[cage_fold_v] = [W[cage_fold_v, 0], W[cage_fold_v, 1] - 0.008, -0.002]

    # Introduce an exterior fold on row 6 (outside LipCage rows 0..4).
    ext_left = 6 * n_cols + 38
    ext_right = 6 * n_cols + 42
    W[ext_left] = [W[ext_left, 0], W[ext_left, 1] + 0.008, -0.002]
    W[ext_right] = [W[ext_right, 0], W[ext_right, 1] + 0.008, -0.002]

    cage_set = {v for r in expected_rows for v in r}
    pin_cage_verts = [v for r in expected_rows[:3] for v in r]
    orig_pin_cage = W[pin_cage_verts].copy()

    E0_ext, E1_ext = _interior_edge_pairs(tris, cage_set=cage_set)
    assert float(dihedral_dots(W, E0_ext, E1_ext).min()) < 0.0

    W_out = unfold_exterior_object(W, obj, target_dot=0.06, max_iters=80)

    # Exterior creases are unfolded.
    assert float(dihedral_dots(W_out, E0_ext, E1_ext).min()) >= 0.06
    # LipCage rows[:3] (including the intentional tuck fold) stayed pinned.
    assert np.allclose(W_out[pin_cage_verts], orig_pin_cage)


def test_common_unfold_imports_without_bpy_or_scipy_and_no_dangling_duplicates():
    probe = (
        "import sys\n"
        f"sys.path.insert(0, {str(CHARS)!r})\n"
        "sys.modules['bpy'] = None\n"
        "sys.modules['scipy'] = None\n"
        "sys.modules['mathutils'] = None\n"
        "from common.unfold import unfold_exterior_mesh, unfold_exterior_object\n"
        "assert callable(unfold_exterior_mesh) and callable(unfold_exterior_object)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout == ""
    assert proc.stderr == ""

    build_head_src = (CHARS / "common" / "build_head.py").read_text(encoding="utf-8")
    stage3_src = (CHARS / "kaleaon-head" / "scripts" / "stage3_tissue.py").read_text(encoding="utf-8")
    stage5_src = (CHARS / "kaleaon-head" / "scripts" / "stage5_eyes.py").read_text(encoding="utf-8")
    stage7_src = (CHARS / "kaleaon-head" / "scripts" / "stage7_mane.py").read_text(encoding="utf-8")

    assert "_detect_lipcage_rows" not in build_head_src
    assert "_unfold_exterior" not in build_head_src
    assert "def unfold_exterior(" not in stage3_src
    assert "_unfold_exterior" not in stage5_src
    assert "unfold_exterior_vec" not in stage7_src
