"""Tests for core.mesh_quality and core.socket_assembly pure-NumPy 3D modeling helpers."""

from __future__ import annotations

import numpy as np
import pytest

from core.errors import GeometryError
from core.mesh_quality import (
    analyze_mesh_quality,
    audit_bilateral_symmetry,
    check_mesh_clearance,
    compute_signed_volume,
    compute_smooth_normals,
    extract_boundary_loops,
    subdivide_triangles,
    taubin_smooth,
)
from core.socket_assembly import (
    blend_socket_seam,
    build_socket_summary,
    fit_socket_transform,
    unify_seam_normals,
)


def _make_octahedron(radius: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    pos = np.array(
        [
            [radius, 0.0, 0.0],
            [-radius, 0.0, 0.0],
            [0.0, radius, 0.0],
            [0.0, -radius, 0.0],
            [0.0, 0.0, radius],
            [0.0, 0.0, -radius],
        ],
        dtype=np.float64,
    )
    tris = np.array(
        [
            [0, 2, 4],
            [2, 1, 4],
            [1, 3, 4],
            [3, 0, 4],
            [2, 0, 5],
            [1, 2, 5],
            [3, 1, 5],
            [0, 3, 5],
        ],
        dtype=np.int64,
    )
    return pos, tris


def _make_open_ring_cylinder(
    *,
    radius: float = 0.1,
    height: float = 0.2,
    sides: int = 16,
    z0: float = 0.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    angles = np.linspace(0.0, 2.0 * np.pi, sides, endpoint=False)
    bottom = np.column_stack([radius * np.cos(angles), radius * np.sin(angles), np.full(sides, z0)])
    top = np.column_stack([radius * np.cos(angles), radius * np.sin(angles), np.full(sides, z0 + height)])
    pos = np.vstack([bottom, top])
    tris = []
    for i in range(sides):
        j = (i + 1) % sides
        tris.append((i, j, sides + j))
        tris.append((i, sides + j, sides + i))
    return pos, np.asarray(tris, dtype=np.int64), np.arange(sides), np.arange(sides, 2 * sides)


def test_mesh_quality_closed_manifold_and_rejects_bad_input():
    pos, tris = _make_octahedron(1.0)
    rep = analyze_mesh_quality(pos, tris, require_closed=True)
    assert rep.passed is True
    assert rep.is_closed_manifold is True
    assert rep.degenerate_triangles == 0
    assert rep.non_manifold_edges == 0
    assert rep.inconsistent_winding_edges == 0
    assert rep.signed_volume_m3 == pytest.approx(4.0 / 3.0, rel=1e-6)
    assert rep.to_dict()["vertex_count"] == 6

    bad_pos = pos.copy()
    bad_pos[0, 0] = np.nan
    with pytest.raises(GeometryError):
        analyze_mesh_quality(bad_pos, tris)


def test_mesh_quality_detects_winding_flip_and_boundary_loops():
    pos, tris = _make_octahedron(0.5)
    flipped = tris.copy()
    flipped[0] = flipped[0, [0, 2, 1]]
    rep_flip = analyze_mesh_quality(pos, flipped)
    assert rep_flip.inconsistent_winding_edges > 0
    assert rep_flip.passed is False

    cyl_pos, cyl_tris, bot_idx, top_idx = _make_open_ring_cylinder()
    loops = extract_boundary_loops(cyl_tris)
    assert len(loops) == 2
    assert sorted(len(lp) for lp in loops) == [len(bot_idx), len(top_idx)]
    rep_cyl = analyze_mesh_quality(cyl_pos, cyl_tris, require_closed=False)
    assert rep_cyl.passed is True
    assert rep_cyl.is_closed_manifold is False
    assert rep_cyl.boundary_loop_count == 2


def test_subdivide_and_taubin_smooth_preserve_volume_and_symmetry():
    pos, tris = _make_octahedron(0.8)
    v0 = compute_signed_volume(pos, tris)
    sub_pos, sub_tris = subdivide_triangles(pos, tris, smooth_weight=0.0)
    assert len(sub_tris) == len(tris) * 4
    rep_sub = analyze_mesh_quality(sub_pos, sub_tris, require_closed=True)
    assert rep_sub.passed is True
    assert rep_sub.signed_volume_m3 == pytest.approx(v0, rel=1e-6)

    # Taubin smooth reduces sharp spikes while preserving closed volume better than shrinking
    spiky = sub_pos.copy()
    spiky[0, 0] += 0.12
    smoothed = taubin_smooth(spiky, sub_tris, iterations=4, lamb=0.45, mu=-0.48)
    assert smoothed[0, 0] < spiky[0, 0]
    assert np.isfinite(smoothed).all()

    sym = audit_bilateral_symmetry(sub_pos)
    assert sym.symmetric is True
    assert sym.unmatched_vertices == 0
    assert sym.max_error_m < 1e-6

    asym = sub_pos.copy()
    asym[0, 0] += 0.05
    sym_asym = audit_bilateral_symmetry(asym, tolerance_m=1e-3)
    assert sym_asym.symmetric is False
    assert sym_asym.unmatched_vertices >= 1


def test_socket_fit_seam_blend_normals_and_clearance():
    host_pos, host_tris, _, host_top = _make_open_ring_cylinder(radius=0.10, height=0.30, sides=16, z0=0.0)
    # Part is scaled down, offset, and rotated around Z
    part_raw, part_tris, part_bot, _ = _make_open_ring_cylinder(radius=0.05, height=0.18, sides=16, z0=0.0)
    theta = np.deg2rad(22.0)
    rz = np.array(
        [[np.cos(theta), -np.sin(theta), 0.0], [np.sin(theta), np.cos(theta), 0.0], [0.0, 0.0, 1.0]]
    )
    part_pos = part_raw @ rz.T + np.array([0.25, -0.15, 0.55])

    scale, rot, _ = fit_socket_transform(host_pos[host_top], part_pos[part_bot])
    assert scale == pytest.approx(2.0, rel=1e-5)
    assert np.linalg.det(rot) == pytest.approx(1.0, abs=1e-6)

    fit = blend_socket_seam(
        host_pos,
        part_pos,
        host_top,
        part_bot,
        falloff_radius_m=0.06,
        allow_scale=True,
        min_safe_clearance_m=0.002,
    )
    assert fit.mean_ring_gap_m < 1e-9
    assert fit.max_ring_gap_m < 1e-9
    assert fit.clearance.min_vertex_distance_m > 0.05

    hn, pn = unify_seam_normals(
        host_pos, host_tris, fit.transformed_positions, part_tris, host_top, part_bot
    )
    assert np.allclose(hn[host_top], pn[part_bot], atol=1e-9)
    assert np.allclose(np.linalg.norm(compute_smooth_normals(host_pos, host_tris), axis=1), 1.0, atol=1e-6)

    summary = build_socket_summary(fit, socket_name="neck", part_id="head_test")
    assert summary["socket"] == "neck"
    assert summary["max_ring_gap_mm"] == 0.0

    # Clearance warning triggers loudly on near-touching geometry without silently moving it
    clr = check_mesh_clearance(host_pos, host_pos + np.array([0.0005, 0.0, 0.0]), min_safe_clearance_m=0.002)
    assert clr.warning is not None
    assert clr.aabb_overlap is True
