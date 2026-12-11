#!/usr/bin/env python3
"""Accuracy, edge-case, and bounded-memory tests for validate_glb2.uv_overlap_estimate."""

import os
import sys
import tracemalloc
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
V2_ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
REPO_ROOT = os.path.abspath(os.path.join(V2_ROOT, ".."))
MODELS_ROOT = os.path.abspath(os.path.join(REPO_ROOT, "..", "anthroforge-models"))

if HERE not in sys.path:
    sys.path.insert(0, HERE)

import validate_glb2 as v2  # noqa: E402

TWO_MB = 2 * 1024 * 1024


def _load_uv_primitives(glb_path):
    gltf, binbuf = v2.parse_glb(glb_path)
    prims = []
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs or "TEXCOORD_0" not in attrs:
                continue
            pos = v2.read_accessor(gltf, binbuf, attrs["POSITION"])
            tris = v2.prim_tris(gltf, binbuf, prim, len(pos))
            if tris is None or len(tris) == 0:
                continue
            uv = v2.read_accessor(gltf, binbuf, attrs["TEXCOORD_0"]).astype(np.float64)
            prims.append((uv, tris))
    return prims


def _peak_uv_overlap_memory(uv, tris):
    tracemalloc.start()
    try:
        res = v2.uv_overlap_estimate(uv, tris)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return res, peak


# ------------------------------------------------------------------ edge cases
def test_empty_mesh_returns_none():
    uv = np.zeros((0, 2), dtype=np.float64)
    tris = np.zeros((0, 3), dtype=np.int64)
    assert v2.uv_overlap_estimate(uv, tris) is None


def test_zero_area_uv_shell_returns_none():
    uv = np.array([[0.25, 0.25], [0.25, 0.25], [0.25, 0.25]], dtype=np.float64)
    tris = np.array([[0, 1, 2]], dtype=np.int64)
    assert v2.uv_overlap_estimate(uv, tris) is None


def test_tiled_out_of_range_uvs_return_none_across_chunks():
    # Place an out-of-range vertex beyond the 16,384-vertex slice boundary.
    uv = np.full((20000, 2), 0.5, dtype=np.float64)
    uv[0] = [0.0, 0.0]
    uv[1] = [1.0, 0.0]
    uv[2] = [0.0, 1.0]
    uv[19999] = [1.5, 0.5]
    tris = np.array([[0, 1, 2]], dtype=np.int64)
    assert v2.uv_overlap_estimate(uv, tris) is None

    uv_neg = uv.copy()
    uv_neg[19999] = [-0.01, 0.5]
    assert v2.uv_overlap_estimate(uv_neg, tris) is None


def test_horizontal_and_degenerate_triangles_emit_no_warnings():
    uv = np.array([
        # Valid unit square (2 triangles)
        [0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0],
        # Horizontal collinear degenerate triangle
        [0.1, 0.5], [0.5, 0.5], [0.9, 0.5],
        # Vertical collinear degenerate triangle
        [0.5, 0.1], [0.5, 0.5], [0.5, 0.9],
        # Sub-EPS_AREA sliver triangle
        [0.2, 0.2], [0.2 + 1e-8, 0.2], [0.2, 0.2 + 1e-8],
    ], dtype=np.float64)
    tris = np.array([
        [0, 1, 2], [0, 2, 3],
        [4, 5, 6],
        [7, 8, 9],
        [10, 11, 12],
    ], dtype=np.int64)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        est, total = v2.uv_overlap_estimate(uv, tris)
    assert est == 0.0
    assert total == pytest.approx(1.0, abs=1e-9)


def test_clean_tiled_grid_shared_interior_edges_no_double_count():
    # 8x8 quad grid split into 128 triangles cleanly covering [0, 1]^2.
    # Shared horizontal, vertical, and diagonal edges must not double-count.
    n = 8
    xs = np.linspace(0.0, 1.0, n + 1)
    ys = np.linspace(0.0, 1.0, n + 1)
    gx, gy = np.meshgrid(xs, ys, indexing="xy")
    uv = np.stack([gx.ravel(), gy.ravel()], axis=1)
    tris = []
    for r in range(n):
        for c in range(n):
            i0 = r * (n + 1) + c
            i1 = i0 + 1
            i2 = i0 + (n + 1)
            i3 = i2 + 1
            tris.append([i0, i1, i3])
            tris.append([i0, i3, i2])
    tris = np.array(tris, dtype=np.int64)
    est, total = v2.uv_overlap_estimate(uv, tris)
    assert est == 0.0
    assert total == pytest.approx(1.0, abs=1e-9)


# ------------------------------------------------------------ asset accuracy
def test_accuracy_neutral_base_head():
    path = os.path.join(V2_ROOT, "base-head", "neutral_base_head.glb")
    rep = v2.validate2(path)
    assert rep["parses"] is True
    assert rep["uv"]["overlap_estimate_max"] == 0.0
    assert rep["uv"]["overlap_estimate_area_weighted"] == 0.0
    assert rep["status2"]["uv"] == "ok"


def test_accuracy_tri_fan():
    path = os.path.join(V2_ROOT, "fur-craft", "a2-cards", "cards", "tri_fan.glb")
    rep = v2.validate2(path)
    assert rep["parses"] is True
    assert rep["uv"]["overlap_estimate_max"] == pytest.approx(2.0 / 3.0, abs=0.01)
    assert rep["uv"]["overlap_estimate_area_weighted"] == pytest.approx(2.0 / 3.0, abs=0.01)
    assert rep["status2"]["uv"] == "warn"


def test_accuracy_sen_composed():
    path = os.path.join(V2_ROOT, "characters", "sen", "sen_composed.glb")
    rep = v2.validate2(path)
    assert rep["parses"] is True
    assert rep["uv"]["overlap_estimate_max"] == pytest.approx(0.50, abs=0.02)


def test_accuracy_peridot_vrm():
    path = os.path.join(MODELS_ROOT, "peridot_v1.1", "peridot_v1.1", "VRM", "peridot_v1.1_VRM.vrm")
    if not os.path.exists(path):
        pytest.skip(f"Sibling anthroforge-models asset not present: {path}")
    rep = v2.validate2(path)
    assert rep["parses"] is True
    assert rep["uv"]["overlap_estimate_max"] == pytest.approx(0.50, abs=0.02)
    assert rep["status2"]["uv"] == "warn"


def test_downstream_contract_neutral_base_head_v2_and_fur_cards_atlas():
    head_v2 = os.path.join(V2_ROOT, "base-head-v2", "neutral_base_head_v2.glb")
    rep_head = v2.validate2(head_v2)
    assert rep_head["parses"] is True
    assert rep_head["uv"]["overlap_estimate_area_weighted"] > 0.20
    assert rep_head["status2"]["uv"] == "warn"

    atlas = os.path.join(V2_ROOT, "fur-craft", "a13-atlas", "fur_cards_lod0_atlas.glb")
    rep_atlas = v2.validate2(atlas)
    assert rep_atlas["parses"] is True
    assert rep_atlas["uv"]["overlap_estimate_max"] > 0.99
    assert rep_atlas["uv"]["overlap_estimate_area_weighted"] > 0.99
    assert rep_atlas["status2"]["uv"] == "warn"


# ------------------------------------------------------------ bounded memory
@pytest.mark.parametrize(
    "rel_path",
    [
        os.path.join("characters", "sen", "fur_cards_sen_lod0.glb"),
        os.path.join("fur-prototype", "fur_cards_lod1.glb"),
    ],
)
def test_bounded_memory_shipped_fur_cards(rel_path):
    path = os.path.join(V2_ROOT, rel_path)
    prims = _load_uv_primitives(path)
    assert len(prims) > 0
    for uv, tris in prims:
        res, peak = _peak_uv_overlap_memory(uv, tris)
        assert res is not None
        est, total = res
        assert est > 0.99
        assert total > 1.0
        assert peak < TWO_MB, (
            f"{rel_path}: uv_overlap_estimate peak {peak / (1024 * 1024):.3f} MiB >= 2 MiB"
        )


def test_bounded_memory_60000_stacked_cards():
    # 60,000 stacked full-UV quads (120,000 triangles) matching the LOD0 fur budget.
    uv = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float64)
    tris = np.tile(np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64), (60000, 1))
    res, peak = _peak_uv_overlap_memory(uv, tris)
    assert res is not None
    est, total = res
    assert est == pytest.approx(1.0, abs=1e-4)
    assert total == pytest.approx(60000.0, abs=1e-6)
    assert peak < TWO_MB, (
        f"60,000 stacked cards peak {peak / (1024 * 1024):.3f} MiB >= 2 MiB"
    )
