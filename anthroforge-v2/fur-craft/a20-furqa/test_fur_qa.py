#!/usr/bin/env python3
"""Equivalence, edge-case, and timing tests for fur_qa.py."""

from pathlib import Path
import time

import numpy as np
from PIL import Image
import pytest

import fur_qa

REPO_ROOT = Path(__file__).resolve().parents[3]
LOD0_ASSETS = [
    REPO_ROOT / "anthroforge-v2" / "fur-prototype" / "fur_cards_lod0.glb",
    REPO_ROOT / "anthroforge-v2" / "characters" / "sen" / "fur_cards_sen_lod0.glb",
]
VIEWS = ["+x", "-x", "+z", "-z", "+y", "-y"]
VIEW_AXES = {
    "+x": (2, 1), "-x": (2, 1),
    "+z": (0, 1), "-z": (0, 1),
    "+y": (0, 2), "-y": (0, 2),
}


def _reference_rasterize(pts2d, tris, res, extent):
    """Original per-triangle reference rasterizer for exact equivalence checks."""
    lo, hi = extent
    scale = res / (hi - lo)
    P = (pts2d - lo) * scale
    mask = np.zeros((res, res), dtype=bool)
    px_m2 = ((hi - lo) / res) ** 2
    if len(tris) == 0:
        return mask, 0.0, 0.0
    T = P[tris]
    area2 = np.abs(
        (T[:, 1, 0] - T[:, 0, 0]) * (T[:, 2, 1] - T[:, 0, 1])
        - (T[:, 2, 0] - T[:, 0, 0]) * (T[:, 1, 1] - T[:, 0, 1])
    ) / 2
    summed_px = float(area2.sum())
    for tri in T:
        mn = np.maximum(tri.min(axis=0).astype(int), 0)
        mx = np.minimum(tri.max(axis=0).astype(int) + 1, res)
        if (mx <= mn).any():
            continue
        ys, xs = np.mgrid[mn[1]:mx[1], mn[0]:mx[0]]
        cx, cy = xs + 0.5, ys + 0.5
        (x0, y0), (x1, y1), (x2, y2) = tri
        d = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(d) < 1e-12:
            continue
        a = ((y1 - y2) * (cx - x2) + (x2 - x1) * (cy - y2)) / d
        b = ((y2 - y0) * (cx - x2) + (x0 - x2) * (cy - y2)) / d
        c = 1 - a - b
        inside = (a >= 0) & (b >= 0) & (c >= 0)
        mask[mn[1]:mx[1], mn[0]:mx[0]] |= inside
    return mask, summed_px * px_m2, float(mask.sum()) * px_m2


def _reference_view_scores(fur, res):
    """Compute reference 6-view coverage, grazing, and overdraw with original logic."""
    verts, tris = fur["verts"], fur["tris"]
    mat_alpha = {}
    for name, img in fur["textures"].items():
        if img is not None:
            mat_alpha[name] = fur_qa.texture_metrics(img)["strand_fill_alpha"]

    def alpha_of(tri_idx):
        m = fur["tri_mat"][tri_idx]
        if m < 0 or m >= len(fur["material_names"]):
            return 0.8
        return mat_alpha.get(fur["material_names"][m], 0.8)

    covs, overs, areas = {}, {}, {}
    gmin = verts.min(axis=0) - 0.05
    gmax = verts.max(axis=0) + 0.05
    for view in VIEWS:
        pts2d, _ = fur_qa.project(verts, view)
        u, v = VIEW_AXES[view]
        extent = (min(gmin[u], gmin[v]), max(gmax[u], gmax[v]))
        _, _, mask_area = _reference_rasterize(pts2d, tris, res, extent)
        hull = fur_qa.convex_hull_area(pts2d)
        covs[view] = mask_area / hull if hull > 0 else 0.0
        areas[view] = mask_area
        ta = np.array([alpha_of(i) for i in range(len(tris))])
        T = pts2d[tris]
        a2 = np.abs(
            (T[:, 1, 0] - T[:, 0, 0]) * (T[:, 2, 1] - T[:, 0, 1])
            - (T[:, 2, 0] - T[:, 0, 0]) * (T[:, 1, 1] - T[:, 0, 1])
        ) / 2
        overs[view] = float((a2 * ta).sum() / mask_area) if mask_area > 0 else 0.0

    coverage = float(np.mean(list(covs.values())))
    best = max(areas.values())
    grazing = float(min(areas.values()) / best) if best > 0 else 0.0
    overdraw = float(np.mean(list(overs.values())))
    return {
        "coverage_by_view": {k: round(v, 3) for k, v in covs.items()},
        "coverage": coverage,
        "grazing_retention": grazing,
        "overdraw": overdraw,
    }


@pytest.mark.parametrize("glb_path", LOD0_ASSETS, ids=lambda p: p.name)
def test_rasterize_pixel_exact_on_lod0_assets(glb_path):
    fur = fur_qa.load_fur_glb(str(glb_path))
    verts, tris = fur["verts"], fur["tris"]
    gmin = verts.min(axis=0) - 0.05
    gmax = verts.max(axis=0) + 0.05

    for view in VIEWS:
        pts2d, _ = fur_qa.project(verts, view)
        u, v = VIEW_AXES[view]
        extent = (min(gmin[u], gmin[v]), max(gmax[u], gmax[v]))
        mask, summed, mask_area = fur_qa.rasterize(pts2d, tris, 256, extent)
        ref_mask, ref_summed, ref_mask_area = _reference_rasterize(pts2d, tris, 256, extent)

        assert np.array_equal(mask, ref_mask), f"Mask mismatch on {glb_path.name} view {view}"
        assert summed == pytest.approx(ref_summed, rel=0.0, abs=1e-12)
        assert mask_area == pytest.approx(ref_mask_area, rel=0.0, abs=1e-12)


@pytest.mark.parametrize("glb_path", LOD0_ASSETS, ids=lambda p: p.name)
def test_score_lod_and_gates_exact_on_lod0_assets(glb_path):
    fur = fur_qa.load_fur_glb(str(glb_path))
    got = fur_qa.score_lod(fur, 256)
    ref = _reference_view_scores(fur, 256)

    assert got["coverage_by_view"] == ref["coverage_by_view"]
    assert got["coverage"] == pytest.approx(ref["coverage"], rel=0.0, abs=1e-12)
    assert got["grazing_retention"] == pytest.approx(ref["grazing_retention"], rel=0.0, abs=1e-12)
    assert got["overdraw"] == pytest.approx(ref["overdraw"], rel=0.0, abs=1e-12)

    # Gate verdicts must match reference scores identically
    for name, key, passed, warned in [
        ("silhouette_coverage", "coverage", 0.55, 0.35),
        ("grazing_retention", "grazing_retention", 0.55, 0.35),
    ]:
        assert fur_qa.gate(name, got[key], passed, warned) == fur_qa.gate(
            name, ref[key], passed, warned
        )


@pytest.mark.parametrize("glb_path", LOD0_ASSETS, ids=lambda p: p.name)
def test_rasterize_six_view_timing_on_lod0_assets(glb_path):
    fur = fur_qa.load_fur_glb(str(glb_path))
    verts, tris = fur["verts"], fur["tris"]
    gmin = verts.min(axis=0) - 0.05
    gmax = verts.max(axis=0) + 0.05

    projected = []
    for view in VIEWS:
        pts2d, _ = fur_qa.project(verts, view)
        u, v = VIEW_AXES[view]
        extent = (min(gmin[u], gmin[v]), max(gmax[u], gmax[v]))
        projected.append((pts2d, extent))

    t0 = time.perf_counter()
    for pts2d, extent in projected:
        fur_qa.rasterize(pts2d, tris, 256, extent)
    elapsed = time.perf_counter() - t0

    assert elapsed < 0.5, f"6-view rasterize on {glb_path.name} took {elapsed:.3f}s (expected < 0.5s)"


def test_rasterize_empty_triangles():
    pts2d = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
    for empty_tris in (np.empty((0, 3), dtype=np.int64), []):
        mask, summed, mask_area = fur_qa.rasterize(pts2d, empty_tris, 32, (0.0, 1.0))
        assert mask.shape == (32, 32)
        assert mask.dtype == bool
        assert not mask.any()
        assert summed == 0.0
        assert mask_area == 0.0


def test_rasterize_out_of_bounds_preserves_summed_area():
    pts2d = np.array(
        [
            [-2.0, -2.0], [-1.0, -2.0], [-2.0, -1.0],  # below/left of extent
            [2.0, 2.0], [3.0, 2.0], [2.0, 3.0],        # above/right of extent
            [0.2, 2.0], [0.8, 2.0], [0.5, 3.0],        # x in-bounds, y out-of-bounds
        ],
        dtype=np.float64,
    )
    tris = np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8]], dtype=np.int64)
    mask, summed, mask_area = fur_qa.rasterize(pts2d, tris, 64, (0.0, 1.0))
    ref_mask, ref_summed, ref_mask_area = _reference_rasterize(pts2d, tris, 64, (0.0, 1.0))

    assert np.array_equal(mask, ref_mask)
    assert not mask.any()
    assert mask_area == 0.0
    assert summed == pytest.approx(ref_summed, rel=0.0, abs=1e-12)
    assert summed > 0.0


def test_rasterize_degenerate_and_collinear_triangles():
    pts2d = np.array(
        [
            # Collinear (d == 0)
            [0.1, 0.1], [0.5, 0.5], [0.9, 0.9],
            # Coincident vertices (d == 0)
            [0.3, 0.3], [0.3, 0.3], [0.3, 0.3],
            # Nearly collinear (|d| < 1e-12 in pixel space)
            [0.1, 0.2], [0.5, 0.2], [0.3, 0.2 + 1e-18],
            # Valid triangle
            [0.2, 0.2], [0.8, 0.2], [0.5, 0.8],
        ],
        dtype=np.float64,
    )
    tris = np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8], [9, 10, 11]], dtype=np.int64)
    mask, summed, mask_area = fur_qa.rasterize(pts2d, tris, 64, (0.0, 1.0))
    ref_mask, ref_summed, ref_mask_area = _reference_rasterize(pts2d, tris, 64, (0.0, 1.0))

    assert np.array_equal(mask, ref_mask)
    assert summed == pytest.approx(ref_summed, rel=0.0, abs=1e-12)
    assert mask_area == pytest.approx(ref_mask_area, rel=0.0, abs=1e-12)


def test_rasterize_non_finite_triangles_skipped_safely():
    pts2d = np.array(
        [
            [np.nan, 0.1], [0.5, 0.5], [0.9, 0.1],
            [np.inf, 0.2], [0.4, 0.8], [0.6, 0.2],
            [0.2, 0.2], [0.8, 0.2], [0.5, 0.8],
        ],
        dtype=np.float64,
    )
    tris = np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8]], dtype=np.int64)
    mask, summed, mask_area = fur_qa.rasterize(pts2d, tris, 64, (0.0, 1.0))
    ref_mask, _, ref_mask_area = _reference_rasterize(pts2d, tris[2:3], 64, (0.0, 1.0))

    assert np.array_equal(mask, ref_mask)
    assert mask_area == pytest.approx(ref_mask_area, rel=0.0, abs=1e-12)
    assert np.isnan(summed)

    # All non-finite triangles return empty mask without raising
    mask_only_nan, _, mask_area_only_nan = fur_qa.rasterize(pts2d, tris[:2], 64, (0.0, 1.0))
    assert not mask_only_nan.any()
    assert mask_area_only_nan == 0.0


@pytest.mark.parametrize("chunk_pixels", [17, 64, 256])
def test_rasterize_multi_chunk_and_oversized_triangle(monkeypatch, chunk_pixels):
    rng = np.random.default_rng(42)
    n_tris = 40
    pts2d = rng.uniform(-0.1, 1.1, size=(n_tris * 3, 2))
    # Include one large triangle spanning most of the 64x64 grid (> chunk_pixels)
    big_tri = np.array([[0.05, 0.05], [0.95, 0.05], [0.5, 0.95]], dtype=np.float64)
    pts2d = np.vstack([pts2d, big_tri])
    tris = np.arange(len(pts2d), dtype=np.int64).reshape(-1, 3)

    ref_mask, ref_summed, ref_mask_area = _reference_rasterize(pts2d, tris, 64, (0.0, 1.0))
    monkeypatch.setattr(fur_qa, "_RASTER_CHUNK_PIXELS", chunk_pixels)
    mask, summed, mask_area = fur_qa.rasterize(pts2d, tris, 64, (0.0, 1.0))

    assert np.array_equal(mask, ref_mask)
    assert summed == pytest.approx(ref_summed, rel=0.0, abs=1e-12)
    assert mask_area == pytest.approx(ref_mask_area, rel=0.0, abs=1e-12)


def _make_synthetic_fur(tri_mat, material_names, textures):
    """Build a minimal 4-card synthetic fur mesh for score_lod() material tests."""
    verts = []
    uvs = []
    tris = []
    offsets = [(0.0, 0.0, 0.0), (0.3, 0.0, 0.0), (0.0, 0.3, 0.0), (0.3, 0.3, 0.0)]
    for i, (ox, oy, oz) in enumerate(offsets):
        base = i * 4
        verts.extend([
            [ox, oy, oz],
            [ox + 0.1, oy, oz + 0.02],
            [ox, oy + 0.2, oz + 0.05],
            [ox + 0.1, oy + 0.2, oz + 0.07],
        ])
        uvs.extend([[0.0, 1.0], [1.0, 1.0], [0.0, 0.0], [1.0, 0.0]])
        tris.extend([[base, base + 1, base + 2], [base + 1, base + 3, base + 2]])
    return {
        "verts": np.array(verts, dtype=np.float64),
        "uv": np.array(uvs, dtype=np.float64),
        "tris": np.array(tris, dtype=np.int64),
        "tri_mat": np.array(tri_mat, dtype=np.int64),
        "material_names": material_names,
        "textures": textures,
    }


def test_score_lod_fallback_materials():
    # Create an RGBA image with known strand_fill_alpha = 0.5 (128/255 > 0.03)
    rgba = np.zeros((16, 16, 4), dtype=np.uint8)
    rgba[:, :, :3] = 200
    rgba[:, :, 3] = 128
    img = Image.fromarray(rgba, mode="RGBA")

    # Mix: valid textured material (0), untextured material (1 -> None),
    # negative index (-1), and out-of-range index (5)
    fur_mixed = _make_synthetic_fur(
        tri_mat=[0, 0, 1, 1, -1, -1, 5, 99],
        material_names=["Textured", "Untextured"],
        textures={"Textured": img, "Untextured": None},
    )
    got_mixed = fur_qa.score_lod(fur_mixed, 64)
    ref_mixed = _reference_view_scores(fur_mixed, 64)
    assert got_mixed["overdraw"] == pytest.approx(ref_mixed["overdraw"], rel=0.0, abs=1e-12)

    # Empty material_names list -> every triangle falls back to 0.8
    fur_empty_mats = _make_synthetic_fur(
        tri_mat=[-1, 0, 1, 2, -1, 0, 1, 2],
        material_names=[],
        textures={},
    )
    got_empty = fur_qa.score_lod(fur_empty_mats, 64)
    ref_empty = _reference_view_scores(fur_empty_mats, 64)
    assert got_empty["overdraw"] == pytest.approx(ref_empty["overdraw"], rel=0.0, abs=1e-12)
    assert got_empty["overdraw"] > 0.0
