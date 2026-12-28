"""Modular socket fitting, boundary seam blending, and clearance verification.

Provides deterministic, Blender-independent assembly helpers so swappable
body/head/appendage parts align to canonical socket rings with smooth normals
and explicit clearance reports (never silently shrinking requested dimensions).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .errors import GeometryError
from .mesh_quality import ClearanceReport, check_mesh_clearance, compute_smooth_normals


@dataclass(frozen=True)
class SocketFitResult:
    transformed_positions: np.ndarray
    scale: float
    rotation: np.ndarray        # (3, 3) proper rotation matrix (det == +1)
    translation: np.ndarray     # (3,) shift applied after scale & rotation
    mean_ring_gap_m: float
    max_ring_gap_m: float
    clearance: ClearanceReport


def fit_socket_transform(
    host_ring: np.ndarray,
    part_ring: np.ndarray,
    *,
    allow_scale: bool = True,
    min_scale: float = 0.25,
    max_scale: float = 4.0,
) -> tuple[float, np.ndarray, np.ndarray]:
    """Compute a similarity transform (scale, R, t) aligning ``part_ring`` onto ``host_ring``.

    Uses Kabsch SVD for proper rotation (``det(R) = +1``) so part winding and
    handedness are always preserved.
    """
    h = np.asarray(host_ring, dtype=np.float64)
    p = np.asarray(part_ring, dtype=np.float64)
    if h.ndim != 2 or h.shape[1] != 3 or len(h) < 3:
        raise GeometryError("fit_socket_transform: host_ring must have shape (K, 3) with K >= 3")
    if p.ndim != 2 or p.shape[1] != 3 or len(p) != len(h):
        raise GeometryError(
            f"fit_socket_transform: part_ring shape {p.shape} must match host_ring shape {h.shape}"
        )
    if not (np.isfinite(h).all() and np.isfinite(p).all()):
        raise GeometryError("fit_socket_transform: socket ring coordinates must be finite")

    h_c = h.mean(axis=0)
    p_c = p.mean(axis=0)
    h_rel = h - h_c
    p_rel = p - p_c

    if allow_scale:
        h_rad = float(np.mean(np.linalg.norm(h_rel, axis=1)))
        p_rad = float(np.mean(np.linalg.norm(p_rel, axis=1)))
        if p_rad < 1e-9:
            raise GeometryError("fit_socket_transform: degenerate part_ring radius")
        scale = float(np.clip(h_rad / p_rad, min_scale, max_scale))
    else:
        scale = 1.0

    cov = (p_rel * scale).T @ h_rel
    u, _, vt = np.linalg.svd(cov)
    r = vt.T @ u.T
    if np.linalg.det(r) < 0.0:
        vt[-1, :] *= -1.0
        r = vt.T @ u.T

    t = h_c - (r @ (p_c * scale))
    return scale, r, t


def blend_socket_seam(
    host_positions: np.ndarray,
    part_positions: np.ndarray,
    host_ring_indices: np.ndarray | list[int],
    part_ring_indices: np.ndarray | list[int],
    *,
    falloff_radius_m: float = 0.04,
    allow_scale: bool = True,
    min_safe_clearance_m: float = 0.002,
) -> SocketFitResult:
    """Align ``part_positions`` to ``host_positions`` via socket rings and smoothly
    blend the boundary ring with cosine falloff for gap-free visual continuity."""
    host = np.asarray(host_positions, dtype=np.float64)
    part = np.asarray(part_positions, dtype=np.float64)
    h_idx = np.asarray(host_ring_indices, dtype=np.int64)
    p_idx = np.asarray(part_ring_indices, dtype=np.int64)

    if len(h_idx) < 3 or len(p_idx) != len(h_idx):
        raise GeometryError("blend_socket_seam: socket ring index lists must match and have length >= 3")
    if int(h_idx.min()) < 0 or int(h_idx.max()) >= len(host):
        raise GeometryError("blend_socket_seam: host_ring_indices out of bounds")
    if int(p_idx.min()) < 0 or int(p_idx.max()) >= len(part):
        raise GeometryError("blend_socket_seam: part_ring_indices out of bounds")

    scale, rot, trans = fit_socket_transform(
        host[h_idx], part[p_idx], allow_scale=allow_scale
    )
    fitted = (part * scale) @ rot.T + trans

    # Cosine-weighted displacement propagation from boundary ring into part interior
    ring_deltas = host[h_idx] - fitted[p_idx]
    if falloff_radius_m > 0.0:
        ring_pts = fitted[p_idx]
        d2 = np.sum((fitted[:, None, :] - ring_pts[None, :, :]) ** 2, axis=2)
        nearest_j = np.argmin(d2, axis=1)
        nearest_d = np.sqrt(d2[np.arange(len(fitted)), nearest_j])
        t = np.clip(nearest_d / falloff_radius_m, 0.0, 1.0)
        weights = 0.5 * (1.0 + np.cos(np.pi * t))
        fitted = fitted + ring_deltas[nearest_j] * weights[:, None]
    else:
        fitted[p_idx] = host[h_idx]

    gaps = np.linalg.norm(fitted[p_idx] - host[h_idx], axis=1)
    # Measure clearance on non-seam interior vertices so the intentional weld isn't flagged
    interior_mask = np.ones(len(fitted), dtype=bool)
    interior_mask[p_idx] = False
    check_pts = fitted[interior_mask] if np.any(interior_mask) else fitted
    clearance = check_mesh_clearance(
        host, check_pts, min_safe_clearance_m=min_safe_clearance_m
    )

    return SocketFitResult(
        transformed_positions=fitted,
        scale=scale,
        rotation=rot,
        translation=trans,
        mean_ring_gap_m=float(gaps.mean()),
        max_ring_gap_m=float(gaps.max()),
        clearance=clearance,
    )


def unify_seam_normals(
    host_positions: np.ndarray,
    host_triangles: np.ndarray,
    part_positions: np.ndarray,
    part_triangles: np.ndarray,
    host_ring_indices: np.ndarray | list[int],
    part_ring_indices: np.ndarray | list[int],
) -> tuple[np.ndarray, np.ndarray]:
    """Average outward smooth normals across paired socket boundary ring vertices."""
    hn = compute_smooth_normals(host_positions, host_triangles)
    pn = compute_smooth_normals(part_positions, part_triangles)
    h_idx = np.asarray(host_ring_indices, dtype=np.int64)
    p_idx = np.asarray(part_ring_indices, dtype=np.int64)
    if len(h_idx) != len(p_idx) or len(h_idx) == 0:
        raise GeometryError("unify_seam_normals: ring index arrays must be non-empty and equal length")

    avg = hn[h_idx] + pn[p_idx]
    norms = np.linalg.norm(avg, axis=1, keepdims=True)
    unit = np.divide(avg, norms, out=hn[h_idx], where=norms > 1e-12)
    hn[h_idx] = unit
    pn[p_idx] = unit
    return hn, pn


def build_socket_summary(fit: SocketFitResult, *, socket_name: str, part_id: str) -> dict[str, Any]:
    """Return a JSON-serializable QA record for an attached modular socket part."""
    return {
        "socket": socket_name,
        "part_id": part_id,
        "scale": round(fit.scale, 6),
        "mean_ring_gap_mm": round(fit.mean_ring_gap_m * 1000.0, 4),
        "max_ring_gap_mm": round(fit.max_ring_gap_m * 1000.0, 4),
        "aabb_overlap": fit.clearance.aabb_overlap,
        "min_interior_clearance_mm": round(fit.clearance.min_vertex_distance_m * 1000.0, 4),
        "warning": fit.clearance.warning,
    }
