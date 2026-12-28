"""Pure-NumPy 3D mesh quality analysis, volume-preserving smoothing,
subdivision, bilateral symmetry auditing, and clearance checking.

Designed to complement ``core.geometry`` without introducing SciPy or Blender
runtime dependencies. All operations validate finite inputs and non-empty
integer triangle topology at the boundary.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from .errors import GeometryError


def _validate_mesh(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    label: str = "mesh",
) -> tuple[np.ndarray, np.ndarray]:
    pos = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(triangles)
    if pos.ndim != 2 or pos.shape[1] != 3 or len(pos) == 0:
        raise GeometryError(f"{label}: positions must be a non-empty (N, 3) array")
    if not np.isfinite(pos).all():
        raise GeometryError(f"{label}: positions contain non-finite values (NaN/Inf)")
    if tris.ndim != 2 or tris.shape[1] != 3 or len(tris) == 0:
        raise GeometryError(f"{label}: triangles must be a non-empty (M, 3) array")
    if tris.dtype.kind not in ("i", "u"):
        raise GeometryError(f"{label}: triangles must have integer dtype, got {tris.dtype}")
    tris_i = tris.astype(np.int64, copy=False)
    if int(tris_i.min()) < 0 or int(tris_i.max()) >= len(pos):
        raise GeometryError(
            f"{label}: triangle index out of bounds [0, {len(pos) - 1}]"
        )
    return pos, tris_i


def compute_triangle_areas(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Return per-triangle surface areas in square metres."""
    pos, tris = _validate_mesh(positions, triangles, label="compute_triangle_areas")
    v0 = pos[tris[:, 0]]
    v1 = pos[tris[:, 1]]
    v2 = pos[tris[:, 2]]
    return 0.5 * np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)


def compute_signed_volume(positions: np.ndarray, triangles: np.ndarray) -> float:
    """Return signed volume (m^3) via the divergence theorem; positive for outward CCW closed shells."""
    pos, tris = _validate_mesh(positions, triangles, label="compute_signed_volume")
    v0 = pos[tris[:, 0]]
    v1 = pos[tris[:, 1]]
    v2 = pos[tris[:, 2]]
    return float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)


def compute_smooth_normals(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Area-weighted smooth per-vertex normals (unit length; zero for isolated vertices)."""
    pos, tris = _validate_mesh(positions, triangles, label="compute_smooth_normals")
    v0 = pos[tris[:, 0]]
    v1 = pos[tris[:, 1]]
    v2 = pos[tris[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    vn = np.zeros_like(pos, dtype=np.float64)
    np.add.at(vn, tris[:, 0], fn)
    np.add.at(vn, tris[:, 1], fn)
    np.add.at(vn, tris[:, 2], fn)
    norms = np.linalg.norm(vn, axis=1, keepdims=True)
    return np.divide(vn, norms, out=np.zeros_like(vn), where=norms > 1e-15)


def extract_boundary_loops(triangles: np.ndarray) -> list[list[int]]:
    """Return ordered vertex cycles for every open boundary loop in ``triangles``."""
    tris = np.asarray(triangles, dtype=np.int64)
    if tris.ndim != 2 or tris.shape[1] != 3:
        raise GeometryError("extract_boundary_loops: triangles must have shape (M, 3)")
    directed_counts: Counter[tuple[int, int]] = Counter()
    for a, b, c in tris:
        ia, ib, ic = int(a), int(b), int(c)
        directed_counts[(ia, ib)] += 1
        directed_counts[(ib, ic)] += 1
        directed_counts[(ic, ia)] += 1

    next_map: dict[int, list[int]] = defaultdict(list)
    for (u, v), cnt in directed_counts.items():
        if cnt == 1 and directed_counts.get((v, u), 0) == 0:
            next_map[u].append(v)

    visited_edges: set[tuple[int, int]] = set()
    loops: list[list[int]] = []
    for start in sorted(next_map):
        for nxt in next_map[start]:
            if (start, nxt) in visited_edges:
                continue
            loop = [start]
            u, v = start, nxt
            while True:
                visited_edges.add((u, v))
                if v == start:
                    break
                loop.append(v)
                candidates = [w for w in next_map.get(v, ()) if (v, w) not in visited_edges]
                if not candidates:
                    break
                u, v = v, candidates[0]
            loops.append(loop)
    return loops


@dataclass(frozen=True)
class MeshQualityReport:
    vertex_count: int
    triangle_count: int
    degenerate_triangles: int
    non_manifold_edges: int
    inconsistent_winding_edges: int
    boundary_edges: int
    boundary_loop_count: int
    is_closed_manifold: bool
    surface_area_m2: float
    signed_volume_m3: float
    min_edge_m: float
    max_edge_m: float
    median_aspect_ratio: float
    bbox_min: tuple[float, float, float]
    bbox_max: tuple[float, float, float]
    passed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def analyze_mesh_quality(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    area_eps: float = 1e-12,
    require_closed: bool = False,
) -> MeshQualityReport:
    """Compute a comprehensive manifold, winding, aspect-ratio, and volume QA report."""
    pos, tris = _validate_mesh(positions, triangles, label="analyze_mesh_quality")
    v0 = pos[tris[:, 0]]
    v1 = pos[tris[:, 1]]
    v2 = pos[tris[:, 2]]
    e0 = np.linalg.norm(v1 - v0, axis=1)
    e1 = np.linalg.norm(v2 - v1, axis=1)
    e2 = np.linalg.norm(v0 - v2, axis=1)
    areas = 0.5 * np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)
    degen = int(np.sum(areas <= area_eps))

    # Edge-level manifold & winding audit (undirected and directed counts)
    undirected: Counter[tuple[int, int]] = Counter()
    directed: Counter[tuple[int, int]] = Counter()
    for a, b, c in tris:
        ia, ib, ic = int(a), int(b), int(c)
        for u, v in ((ia, ib), (ib, ic), (ic, ia)):
            key = (u, v) if u < v else (v, u)
            undirected[key] += 1
            directed[(u, v)] += 1

    boundary_edges = 0
    non_manifold_edges = 0
    inconsistent_winding_edges = 0
    for (u, v), cnt in undirected.items():
        if cnt == 1:
            boundary_edges += 1
        elif cnt == 2:
            if directed.get((u, v), 0) != 1 or directed.get((v, u), 0) != 1:
                inconsistent_winding_edges += 1
        else:
            non_manifold_edges += 1

    loops = extract_boundary_loops(tris) if boundary_edges > 0 else []
    is_closed_manifold = (
        boundary_edges == 0
        and non_manifold_edges == 0
        and inconsistent_winding_edges == 0
    )

    all_edges = np.concatenate([e0, e1, e2])
    min_edge = float(all_edges.min())
    max_edge = float(all_edges.max())

    # Triangle aspect ratio: l_max / (2 * area / l_max) = l_max^2 / (2 * area)
    max_side = np.maximum(np.maximum(e0, e1), e2)
    valid = areas > area_eps
    if np.any(valid):
        aspect = (max_side[valid] ** 2) / (2.0 * areas[valid])
        median_aspect = float(np.median(aspect))
    else:
        median_aspect = float("inf")

    s_vol = compute_signed_volume(pos, tris)
    bmin = tuple(float(x) for x in pos.min(axis=0))
    bmax = tuple(float(x) for x in pos.max(axis=0))

    passed = (
        degen == 0
        and non_manifold_edges == 0
        and inconsistent_winding_edges == 0
        and (not require_closed or (is_closed_manifold and s_vol > 0.0))
    )

    return MeshQualityReport(
        vertex_count=int(len(pos)),
        triangle_count=int(len(tris)),
        degenerate_triangles=degen,
        non_manifold_edges=non_manifold_edges,
        inconsistent_winding_edges=inconsistent_winding_edges,
        boundary_edges=boundary_edges,
        boundary_loop_count=len(loops),
        is_closed_manifold=is_closed_manifold,
        surface_area_m2=float(np.sum(areas)),
        signed_volume_m3=s_vol,
        min_edge_m=min_edge,
        max_edge_m=max_edge,
        median_aspect_ratio=median_aspect,
        bbox_min=bmin,
        bbox_max=bmax,
        passed=passed,
    )


def _unique_edges(triangles: np.ndarray) -> np.ndarray:
    e01 = triangles[:, [0, 1]]
    e12 = triangles[:, [1, 2]]
    e20 = triangles[:, [2, 0]]
    edges = np.vstack([e01, e12, e20])
    edges.sort(axis=1)
    return np.unique(edges, axis=0)


def taubin_smooth(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    iterations: int = 4,
    lamb: float = 0.5,
    mu: float = -0.53,
    pinned_mask: np.ndarray | None = None,
) -> np.ndarray:
    """Volume-preserving Taubin (lambda/mu) mesh smoothing.

    Alternates a shrinking Laplacian step (``lamb > 0``) with an inflating
    step (``mu < -lamb``) to remove faceting without collapsing character volume.
    """
    pos, tris = _validate_mesh(positions, triangles, label="taubin_smooth")
    if iterations < 0:
        raise GeometryError("taubin_smooth: iterations must be >= 0")
    if not (0.0 < lamb < 1.0) or not (-1.0 < mu < -lamb):
        raise GeometryError("taubin_smooth: require 0 < lamb < 1 and -1 < mu < -lamb")

    out = pos.copy()
    if iterations == 0:
        return out

    edges = _unique_edges(tris)
    n_v = len(pos)
    deg = np.zeros(n_v, dtype=np.float64)
    np.add.at(deg, edges[:, 0], 1.0)
    np.add.at(deg, edges[:, 1], 1.0)
    inv_deg = np.divide(1.0, deg, out=np.zeros_like(deg), where=deg > 0.0)

    if pinned_mask is not None:
        pin = np.asarray(pinned_mask, dtype=bool)
        if pin.shape != (n_v,):
            raise GeometryError(f"taubin_smooth: pinned_mask shape {pin.shape} != ({n_v},)")
    else:
        pin = None

    def _step(cur: np.ndarray, factor: float) -> np.ndarray:
        nbr_sum = np.zeros_like(cur)
        np.add.at(nbr_sum, edges[:, 0], cur[edges[:, 1]])
        np.add.at(nbr_sum, edges[:, 1], cur[edges[:, 0]])
        lap = nbr_sum * inv_deg[:, None] - cur
        nxt = cur + factor * lap
        if pin is not None:
            nxt[pin] = cur[pin]
        return nxt

    for _ in range(iterations):
        out = _step(out, lamb)
        out = _step(out, mu)
    return out


def subdivide_triangles(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    smooth_weight: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """One-level 1->4 midpoint triangle subdivision preserving outward winding.

    When ``smooth_weight > 0``, applies a gentle Taubin pass on the subdivided
    surface for smoother organic silhouettes without shrinking overall volume.
    """
    pos, tris = _validate_mesh(positions, triangles, label="subdivide_triangles")
    midpoint_idx: dict[tuple[int, int], int] = {}
    new_verts: list[np.ndarray] = list(pos)
    new_tris: list[tuple[int, int, int]] = []

    def _get_mid(u: int, v: int) -> int:
        key = (u, v) if u < v else (v, u)
        idx = midpoint_idx.get(key)
        if idx is None:
            idx = len(new_verts)
            new_verts.append(0.5 * (pos[u] + pos[v]))
            midpoint_idx[key] = idx
        return idx

    for a, b, c in tris:
        ia, ib, ic = int(a), int(b), int(c)
        ab = _get_mid(ia, ib)
        bc = _get_mid(ib, ic)
        ca = _get_mid(ic, ia)
        new_tris.append((ia, ab, ca))
        new_tris.append((ab, ib, bc))
        new_tris.append((ca, bc, ic))
        new_tris.append((ab, bc, ca))

    out_pos = np.asarray(new_verts, dtype=np.float64)
    out_tris = np.asarray(new_tris, dtype=np.int64)
    if smooth_weight > 0.0:
        w = float(np.clip(smooth_weight, 0.05, 0.65))
        out_pos = taubin_smooth(out_pos, out_tris, iterations=2, lamb=w, mu=-(w + 0.03))
    return out_pos, out_tris


@dataclass(frozen=True)
class SymmetryAudit:
    matched_vertices: int
    unmatched_vertices: int
    max_error_m: float
    mean_error_m: float
    symmetric: bool


def audit_bilateral_symmetry(
    positions: np.ndarray,
    *,
    tolerance_m: float = 1e-3,
    midline_eps_m: float = 1e-5,
) -> SymmetryAudit:
    """Audit X=0 bilateral mirror symmetry by nearest-partner matching."""
    pos = np.asarray(positions, dtype=np.float64)
    if pos.ndim != 2 or pos.shape[1] != 3 or len(pos) == 0:
        raise GeometryError("audit_bilateral_symmetry: positions must be a non-empty (N, 3) array")
    if not np.isfinite(pos).all():
        raise GeometryError("audit_bilateral_symmetry: positions contain non-finite values")

    mir = pos.copy()
    mir[:, 0] *= -1.0

    # Chunked nearest-distance search keeps memory bounded for large meshes
    n = len(pos)
    dists = np.empty(n, dtype=np.float64)
    chunk = 1024
    for start in range(0, n, chunk):
        end = min(start + chunk, n)
        d2 = np.sum((pos[start:end, None, :] - mir[None, :, :]) ** 2, axis=2)
        dists[start:end] = np.sqrt(d2.min(axis=1))

    midline = np.abs(pos[:, 0]) <= midline_eps_m
    non_mid = ~midline
    matched = int(np.sum(dists <= tolerance_m))
    unmatched = int(n - matched)
    max_err = float(dists.max()) if n else 0.0
    mean_err = float(dists[non_mid].mean()) if np.any(non_mid) else 0.0
    return SymmetryAudit(
        matched_vertices=matched,
        unmatched_vertices=unmatched,
        max_error_m=max_err,
        mean_error_m=mean_err,
        symmetric=(unmatched == 0),
    )


@dataclass(frozen=True)
class ClearanceReport:
    aabb_overlap: bool
    min_vertex_distance_m: float
    nearest_pair: tuple[int, int]
    warning: str | None


def check_mesh_clearance(
    host_positions: np.ndarray,
    part_positions: np.ndarray,
    *,
    min_safe_clearance_m: float = 0.002,
) -> ClearanceReport:
    """Measure AABB overlap and minimum vertex-to-vertex clearance between host and part."""
    host = np.asarray(host_positions, dtype=np.float64)
    part = np.asarray(part_positions, dtype=np.float64)
    if host.ndim != 2 or host.shape[1] != 3 or len(host) == 0:
        raise GeometryError("check_mesh_clearance: host_positions must be non-empty (N, 3)")
    if part.ndim != 2 or part.shape[1] != 3 or len(part) == 0:
        raise GeometryError("check_mesh_clearance: part_positions must be non-empty (M, 3)")
    if not (np.isfinite(host).all() and np.isfinite(part).all()):
        raise GeometryError("check_mesh_clearance: positions contain non-finite values")

    h_min, h_max = host.min(axis=0), host.max(axis=0)
    p_min, p_max = part.min(axis=0), part.max(axis=0)
    aabb_overlap = bool(np.all(h_min <= p_max) and np.all(p_min <= h_max))

    best_d2 = float("inf")
    best_i = 0
    best_j = 0
    chunk = 512
    for start in range(0, len(part), chunk):
        end = min(start + chunk, len(part))
        d2 = np.sum((part[start:end, None, :] - host[None, :, :]) ** 2, axis=2)
        flat_idx = int(np.argmin(d2))
        local_i, local_j = divmod(flat_idx, len(host))
        val = float(d2[local_i, local_j])
        if val < best_d2:
            best_d2 = val
            best_i = start + local_i
            best_j = local_j

    min_d = float(np.sqrt(best_d2))
    warning: str | None = None
    if min_d < min_safe_clearance_m:
        warning = (
            f"Clearance {min_d * 1000.0:.2f} mm is below safe threshold "
            f"{min_safe_clearance_m * 1000.0:.2f} mm (host vert {best_j}, part vert {best_i})"
        )
    return ClearanceReport(
        aabb_overlap=aabb_overlap,
        min_vertex_distance_m=min_d,
        nearest_pair=(best_j, best_i),
        warning=warning,
    )
