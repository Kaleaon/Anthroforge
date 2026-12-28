"""Tests for the shared nearest-vertex spatial helper and head script integration.

Covers:
  - Exact float64 Euclidean parity and deterministic lowest-index tie-breaking
    across scipy, mocked mathutils.kdtree, and pure-NumPy backends.
  - Real-mesh parity, latency (< 100 ms), and peak memory (< 16 MB) on
    neutral_base_head_v5.glb and lion_head_clean.glb.
  - Single-index reuse per TissueHead mesh in verify_kaleaon.py.
  - Zero remaining (N, M, 3) broadcasts in updated build/verification scripts.
  - Clean import-path resolution for build_sen_head.py without SciPy.
"""
from __future__ import annotations

import builtins
import importlib.util
import sys
import time
import tracemalloc
import types
from pathlib import Path

import numpy as np
import pytest

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
CHARS = WS / "anthroforge-v2" / "characters"
if str(CHARS) not in sys.path:
    sys.path.insert(0, str(CHARS))

from common import spatial  # noqa: E402
from common.spatial import SpatialIndex, nearest_vertices  # noqa: E402
from common.verify_head import glb_meshes  # noqa: E402

BASE_V5 = WS / "anthroforge-v2" / "base-head-v5" / "neutral_base_head_v5.glb"
LION_SCAN = WS / "anthroforge-v2" / "model-craft" / "b19-scans" / "lion_head_clean.glb"
HAS_SCIPY = spatial._import_ckdtree() is not None


def _brute_force_nn(q: np.ndarray, ref: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Reference O(N*M) exact float64 solver with lowest-index tie-breaking."""
    q = np.asarray(q, dtype=np.float64)
    ref = np.asarray(ref, dtype=np.float64)
    d2 = ((q[:, None, :] - ref[None, :, :]) ** 2).sum(axis=-1)
    idx = np.argmin(d2, axis=1).astype(np.int64)
    dists = np.sqrt(d2[np.arange(len(q)), idx])
    return dists, idx


class _MockVector(tuple):
    def __new__(cls, coords):
        # Match Blender mathutils.Vector float32 coordinate storage.
        arr = np.asarray(coords, dtype=np.float32)
        return super().__new__(cls, (float(arr[0]), float(arr[1]), float(arr[2])))


class _MockKDTree:
    """Minimal float32 mock of Blender's mathutils.kdtree.KDTree."""

    def __init__(self, size: int) -> None:
        self._pts: list[tuple[np.ndarray, int]] = []
        self._arr = np.empty((0, 3), dtype=np.float32)
        self._idx = np.empty(0, dtype=np.int64)

    def insert(self, co, index: int) -> None:
        self._pts.append((np.asarray(co, dtype=np.float32), int(index)))

    def balance(self) -> None:
        if self._pts:
            self._arr = np.vstack([p for p, _ in self._pts]).astype(np.float32)
            self._idx = np.array([i for _, i in self._pts], dtype=np.int64)

    def find(self, co):
        q = np.asarray(co, dtype=np.float32)
        d = np.linalg.norm(self._arr - q, axis=1)
        # Deliberately break ties by highest index to verify SpatialIndex refines to lowest.
        min_d = float(d.min())
        j = int(np.flatnonzero(d == min_d)[-1])
        return _MockVector(self._arr[j]), int(self._idx[j]), float(d[j])

    def find_range(self, co, radius: float):
        q = np.asarray(co, dtype=np.float32)
        d = np.linalg.norm(self._arr - q, axis=1)
        hits = np.flatnonzero(d <= float(radius))
        return [(_MockVector(self._arr[j]), int(self._idx[j]), float(d[j])) for j in hits]


@pytest.fixture
def mock_mathutils(monkeypatch):
    monkeypatch.setattr(
        spatial, "_import_mathutils_kdtree", lambda: (_MockKDTree, _MockVector)
    )


@pytest.mark.parametrize(
    "backend",
    [
        pytest.param("scipy", marks=pytest.mark.skipif(not HAS_SCIPY, reason="scipy not installed")),
        "mathutils",
        "numpy",
    ],
)
def test_synthetic_ties_duplicates_and_edge_cases(backend, mock_mathutils):
    # Reference cloud with exact symmetric ties, duplicates, and -0.0/+0.0.
    ref = np.array(
        [
            [2.0, 0.0, 0.0],   # 0
            [1.0, 0.0, 0.0],   # 1 (ties with 4 for query [0, 0, 0])
            [0.0, -0.0, 0.5],  # 2 (duplicate of 5 with -0.0)
            [-3.0, 1.0, 0.0],  # 3
            [-1.0, 0.0, 0.0],  # 4 (ties with 1)
            [0.0, 0.0, 0.5],   # 5 (duplicate of 2)
            [0.0, 1.0, 0.0],   # 6 (ties with 1 and 4 for [0, 0, 0])
        ],
        dtype=np.float64,
    )
    queries = np.array(
        [
            [0.0, 0.0, 0.0],     # exact tie among indices 1, 4, 6 -> lowest is 1
            [0.0, 0.0, 0.5],     # exact duplicate at indices 2, 5 -> lowest is 2
            [100.0, -50.0, 20.0],  # far outside bounding box
            [-2.9, 1.0, 0.0],
        ],
        dtype=np.float64,
    )

    exp_d, exp_i = _brute_force_nn(queries, ref)
    idx = SpatialIndex(ref, backend=backend)
    assert idx.backend == backend
    got_d, got_i = idx.query(queries)

    assert np.array_equal(got_i, exp_i)
    assert np.allclose(got_d, exp_d, atol=1e-12, rtol=0.0)

    # Single-point (3,) query returns scalar (float, int).
    d0, i0 = idx.query(queries[0])
    assert isinstance(d0, float) and isinstance(i0, int)
    assert i0 == int(exp_i[0])
    assert abs(d0 - float(exp_d[0])) < 1e-12

    # Empty query returns empty arrays.
    de, ie = idx.query(np.empty((0, 3), dtype=np.float64))
    assert de.shape == (0,) and ie.shape == (0,)

    # Single reference point.
    d1, i1 = nearest_vertices(queries, ref[:1], backend=backend)
    assert np.array_equal(i1, np.zeros(len(queries), dtype=np.int64))
    assert np.allclose(d1, np.linalg.norm(queries - ref[0], axis=1), atol=1e-12)

    # All-identical (degenerate) reference points -> always index 0.
    degen = np.tile(np.array([[1.25, -0.5, 0.75]]), (8, 1))
    dd, id_ = nearest_vertices(queries, degen, backend=backend)
    assert np.array_equal(id_, np.zeros(len(queries), dtype=np.int64))
    assert np.allclose(dd, np.linalg.norm(queries - degen[0], axis=1), atol=1e-12)


def test_automatic_backend_fallback_order(monkeypatch, mock_mathutils):
    pts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64)
    if HAS_SCIPY:
        assert SpatialIndex(pts, backend="auto").backend == "scipy"

    monkeypatch.setattr(spatial, "_import_ckdtree", lambda: None)
    assert SpatialIndex(pts, backend="auto").backend == "mathutils"

    monkeypatch.setattr(spatial, "_import_mathutils_kdtree", lambda: None)
    assert SpatialIndex(pts, backend="auto").backend == "numpy"


def test_real_mesh_parity_v5_and_lion_scan():
    v5 = glb_meshes(BASE_V5)
    tw_v5 = v5["TissueHead"][0]
    ear_l = v5["Ear_L"][0]
    ear_r = v5["Ear_R"][0]
    mir_v5 = tw_v5 * np.array([-1.0, 1.0, 1.0])

    # Ear seating parity on v5 against exact brute-force float64 reference.
    idx_numpy = SpatialIndex(tw_v5, backend="numpy")
    indices_to_check = [idx_numpy]
    if HAS_SCIPY:
        indices_to_check.insert(0, SpatialIndex(tw_v5, backend="scipy"))
    for ear in (ear_l, ear_r):
        ref_d, ref_i = _brute_force_nn(ear, tw_v5)
        for idx in indices_to_check:
            got_d, got_i = idx.query(ear)
            assert np.array_equal(got_i, ref_i)
            assert float(np.abs(got_d - ref_d).max()) < 1e-12

    # Mirror pairing parity on v5: sampled brute-force + cross-backend check.
    dn_m, in_m = idx_numpy.query(mir_v5)
    sample = np.linspace(0, len(mir_v5) - 1, 256, dtype=int)
    ref_ds, ref_is = _brute_force_nn(mir_v5[sample], tw_v5)
    assert np.array_equal(in_m[sample], ref_is)
    assert float(np.abs(dn_m[sample] - ref_ds).max()) < 1e-12
    if HAS_SCIPY:
        ds_m, is_m = indices_to_check[0].query(mir_v5)
        assert np.array_equal(is_m, in_m)
        assert float(np.abs(ds_m - dn_m).max()) < 1e-12

    # Mirror pairing parity on lion_head_clean.glb: sampled brute-force + cross-backend.
    lion = glb_meshes(LION_SCAN)["lion_head"][0]
    mir_lion = lion * np.array([-1.0, 1.0, 1.0])
    sample_l = np.linspace(0, len(mir_lion) - 1, 256, dtype=int)
    ref_dl, ref_il = _brute_force_nn(mir_lion[sample_l], lion)
    if HAS_SCIPY:
        ls_d, ls_i = SpatialIndex(lion, backend="scipy").query(mir_lion)
        ln_d, ln_i = SpatialIndex(lion, backend="numpy").query(mir_lion)
        assert np.array_equal(ls_i, ln_i)
        assert float(np.abs(ls_d - ln_d).max()) < 1e-12
        assert np.array_equal(ls_i[sample_l], ref_il)
        assert float(np.abs(ls_d[sample_l] - ref_dl).max()) < 1e-12
    else:
        ln_d, ln_i = SpatialIndex(lion, backend="numpy").query(mir_lion[sample_l])
        assert np.array_equal(ln_i, ref_il)
        assert float(np.abs(ln_d - ref_dl).max()) < 1e-12


def test_latency_and_peak_memory_budgets():
    v5 = glb_meshes(BASE_V5)
    tw_v5 = v5["TissueHead"][0]
    ear_l = v5["Ear_L"][0]
    ear_r = v5["Ear_R"][0]
    mir_v5 = tw_v5 * np.array([-1.0, 1.0, 1.0])
    lion = glb_meshes(LION_SCAN)["lion_head"][0]
    mir_lion = lion * np.array([-1.0, 1.0, 1.0])

    if HAS_SCIPY:
        # Warm scipy import once outside tracemalloc.
        SpatialIndex(tw_v5[:8], backend="scipy").query(tw_v5[:4])

        # Default (scipy) backend: < 100 ms and < 16 MB peak allocation.
        for label, ref, queries in [
            ("v5_ears", tw_v5, [ear_l, ear_r]),
            ("v5_mirror", tw_v5, [mir_v5]),
            ("lion_mirror", lion, [mir_lion]),
        ]:
            times_ms = []
            peak_mb = 0.0
            for _ in range(3):
                tracemalloc.start()
                t0 = time.perf_counter()
                idx = SpatialIndex(ref, backend="scipy")
                for q in queries:
                    idx.query(q)
                times_ms.append((time.perf_counter() - t0) * 1000.0)
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                peak_mb = max(peak_mb, peak / (1024 * 1024))
            assert min(times_ms) < 100.0, f"{label} took {times_ms} ms (budget < 100 ms)"
            assert peak_mb < 16.0, f"{label} peak allocation {peak_mb:.2f} MB (budget < 16 MB)"

    # Pure-NumPy fallback: strictly < 16 MB peak allocation on both meshes.
    for label, ref, queries in [
        ("v5_ears_numpy", tw_v5, [ear_l, ear_r]),
        ("lion_mirror_numpy", lion, [mir_lion[:512]]),
    ]:
        tracemalloc.start()
        idx = SpatialIndex(ref, backend="numpy")
        for q in queries:
            idx.query(q)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peak_mb = peak / (1024 * 1024)
        assert peak_mb < 16.0, f"{label} peak allocation {peak_mb:.2f} MB (budget < 16 MB)"


def test_verify_kaleaon_reuses_single_index_per_tissue_mesh(monkeypatch, tmp_path):
    vk_dir = CHARS / "kaleaon-head" / "scripts"
    if str(vk_dir) not in sys.path:
        sys.path.insert(0, str(vk_dir))
    import verify_kaleaon  # noqa: E402
    from common import verify_head  # noqa: E402

    built_counts: list[int] = []

    class _CountingSpatialIndex(SpatialIndex):
        def __init__(self, points, *args, **kwargs):
            built_counts.append(len(points))
            super().__init__(points, *args, **kwargs)

    monkeypatch.setattr(verify_kaleaon, "SpatialIndex", _CountingSpatialIndex)
    monkeypatch.setattr(verify_head, "SpatialIndex", _CountingSpatialIndex)

    res = verify_kaleaon.verify_kaleaon(
        out=tmp_path / "verify_kaleaon.json",
        head_verify_out=tmp_path / "head_verify.json",
    )
    assert res["S14_growth_ray"]["L"]["buried"] is True
    assert res["S14_growth_ray"]["R"]["buried"] is True
    # 2 TissueHead meshes (base + built) + 2 non-TissueHead symmetry meshes (Jaw, ManeShell).
    assert len(built_counts) == 4, f"Expected 4 SpatialIndex builds, got {built_counts}"


def test_no_dense_3d_broadcasts_remain_in_updated_scripts():
    targets = [
        CHARS / "common" / "build_head.py",
        CHARS / "common" / "verify_head.py",
        CHARS / "sen" / "scripts" / "build_head.py",
        CHARS / "sen" / "scripts" / "verify_head.py",
        CHARS / "kaleaon-head" / "scripts" / "stage6_ears.py",
        CHARS / "kaleaon-head" / "scripts" / "stage7_mane.py",
        CHARS / "kaleaon-head" / "scripts" / "verify_kaleaon.py",
    ]
    for path in targets:
        text = path.read_text(encoding="utf-8")
        assert "[:, None, :]" not in text, f"Dense 3D broadcast remains in {path}"
        assert "[None, :, :]" not in text, f"Dense 3D broadcast remains in {path}"


def test_build_sen_head_imports_cleanly_without_scipy(monkeypatch):
    """Constraint 4 & Scenario 3: build_sen_head.py imports common.build_head
    in-process without import errors even when SciPy is unavailable."""
    # Provide lightweight stub bpy/mathutils modules for non-Blender Python.
    fake_bpy = types.ModuleType("bpy")
    fake_mathutils = types.ModuleType("mathutils")
    fake_mathutils.Matrix = object
    fake_mathutils.Vector = _MockVector
    fake_bvh = types.ModuleType("mathutils.bvhtree")
    fake_bvh.BVHTree = object
    fake_kd = types.ModuleType("mathutils.kdtree")
    fake_kd.KDTree = _MockKDTree

    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    monkeypatch.setitem(sys.modules, "mathutils", fake_mathutils)
    monkeypatch.setitem(sys.modules, "mathutils.bvhtree", fake_bvh)
    monkeypatch.setitem(sys.modules, "mathutils.kdtree", fake_kd)

    # Remove cached common.build_head and simulate missing scipy.
    monkeypatch.delitem(sys.modules, "common.build_head", raising=False)
    real_import = builtins.__import__

    def _no_scipy_import(name, *args, **kwargs):
        if name == "scipy" or name.startswith("scipy."):
            raise ImportError("simulated missing scipy")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_scipy_import)

    spec = importlib.util.spec_from_file_location(
        "build_sen_head_test", CHARS / "sen" / "scripts" / "build_sen_head.py"
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(mod)
    assert callable(mod.build_head)
    assert callable(mod.main)
