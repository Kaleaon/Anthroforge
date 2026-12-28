#!/usr/bin/env python3
"""Shared nearest-vertex spatial query helper for character head scripts.

Provides ``SpatialIndex`` and ``nearest_vertices`` with automatic backend
selection:
  1. ``scipy``: ``scipy.spatial.cKDTree`` (primary backend).
  2. ``mathutils``: Blender ``mathutils.kdtree.KDTree`` (fallback when SciPy
     is unavailable inside Blender).
  3. ``numpy``: Bounded-memory 3D voxel hash grid + chunked BLAS dot-product
     solver with exact ``float64`` refinement (pure-NumPy fallback).

All backends preserve exact ``float64`` Euclidean nearest-neighbor semantics
and deterministic lowest-index tie-breaking when multiple reference vertices
share the exact same minimum distance.
"""
from __future__ import annotations

import numpy as np

_TIE_RTOL = 1e-12
_TIE_ATOL = 1e-15


def _import_ckdtree():
    try:
        from scipy.spatial import cKDTree
        return cKDTree
    except ImportError:
        return None


def _import_mathutils_kdtree():
    try:
        from mathutils import Vector
        from mathutils.kdtree import KDTree
        return KDTree, Vector
    except ImportError:
        return None


def available_backends() -> list[str]:
    """Return available spatial backends in priority order."""
    backends: list[str] = []
    if _import_ckdtree() is not None:
        backends.append("scipy")
    if _import_mathutils_kdtree() is not None:
        backends.append("mathutils")
    backends.append("numpy")
    return backends


def _as_points_2d(points, name: str) -> tuple[np.ndarray, bool]:
    arr = np.asarray(points, dtype=np.float64)
    if arr.ndim == 1:
        if arr.shape[0] != 3:
            raise ValueError(f"{name} must have shape (N, 3) or (3,), got {arr.shape}")
        return np.ascontiguousarray(arr.reshape(1, 3), dtype=np.float64), True
    if arr.ndim != 2 or arr.shape[1] != 3:
        raise ValueError(f"{name} must have shape (N, 3), got {arr.shape}")
    return np.ascontiguousarray(arr, dtype=np.float64), False


def _deduplicate_lowest_index(pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Deduplicate (M, 3) float64 points, preserving the lowest original index."""
    n_pts = len(pts)
    if n_pts <= 1:
        return pts, np.arange(n_pts, dtype=np.int64)
    norm = np.ascontiguousarray(np.where(pts == 0.0, 0.0, pts), dtype=np.float64)
    view = norm.view(np.dtype((np.void, norm.strides[0]))).ravel()
    order = np.argsort(view, kind="mergesort")
    sorted_view = view[order]
    keep = np.empty(n_pts, dtype=bool)
    keep[0] = True
    keep[1:] = sorted_view[1:] != sorted_view[:-1]
    orig_idx = order[keep].astype(np.int64, copy=False)
    orig_idx.sort()
    if len(orig_idx) == n_pts:
        return pts, orig_idx
    return np.ascontiguousarray(pts[orig_idx]), orig_idx


def _exact_best_from_candidates(
    q: np.ndarray,
    unique_pts: np.ndarray,
    unique_orig_idx: np.ndarray,
    cand_unique_indices: np.ndarray,
) -> tuple[float, int]:
    diff = unique_pts[cand_unique_indices] - q
    d2 = np.einsum("ij,ij->i", diff, diff)
    min_d2 = float(d2.min())
    tied_orig = unique_orig_idx[cand_unique_indices[d2 == min_d2]]
    return float(np.sqrt(min_d2)), int(tied_orig.min())


class SpatialIndex:
    """Reusable nearest-vertex spatial index over a 3D point cloud."""

    def __init__(
        self,
        points,
        backend: str = "auto",
        chunk_q: int = 128,
        chunk_r: int = 1024,
    ) -> None:
        ref, _ = _as_points_2d(points, "points")
        self.points: np.ndarray = ref
        self._n_ref: int = len(ref)
        self._unique_pts, self._orig_idx = _deduplicate_lowest_index(ref)
        self._n_unique: int = len(self._unique_pts)
        self._chunk_q: int = max(1, int(chunk_q))
        self._chunk_r: int = max(1, int(chunk_r))
        self._tree = None
        self._mathutils_vec = None
        self._coord_scale: float = (
            max(1.0, float(np.abs(self._unique_pts).max()))
            if self._n_unique > 0
            else 1.0
        )
        self._voxel = None
        self._ref_norm2: np.ndarray | None = None

        self.backend: str = self._resolve_backend(backend)
        if self._n_unique > 1:
            if self.backend == "scipy":
                self._build_scipy()
            elif self.backend == "mathutils":
                self._build_mathutils()
            else:
                self._build_numpy()

    def _resolve_backend(self, backend: str) -> str:
        if backend == "auto":
            if _import_ckdtree() is not None:
                return "scipy"
            if _import_mathutils_kdtree() is not None:
                return "mathutils"
            return "numpy"
        if backend == "scipy":
            if _import_ckdtree() is None:
                raise RuntimeError("Requested 'scipy' backend, but scipy.spatial.cKDTree is unavailable")
            return "scipy"
        if backend == "mathutils":
            if _import_mathutils_kdtree() is None:
                raise RuntimeError("Requested 'mathutils' backend, but mathutils.kdtree is unavailable")
            return "mathutils"
        if backend == "numpy":
            return "numpy"
        raise ValueError(f"Unknown spatial backend: {backend!r}")

    def _build_scipy(self) -> None:
        cKDTree = _import_ckdtree()
        self._tree = cKDTree(self._unique_pts)

    def _build_mathutils(self) -> None:
        KDTree, Vector = _import_mathutils_kdtree()
        kd = KDTree(self._n_unique)
        for i, pt in enumerate(self._unique_pts):
            kd.insert(Vector((float(pt[0]), float(pt[1]), float(pt[2]))), i)
        kd.balance()
        self._tree = kd
        self._mathutils_vec = Vector

    def _build_numpy(self) -> None:
        pts = self._unique_pts
        self._ref_norm2 = np.einsum("ij,ij->i", pts, pts)
        pmin = pts.min(axis=0)
        pmax = pts.max(axis=0)
        span = pmax - pmin
        max_span = float(span.max())
        if max_span <= 0.0:
            self._voxel = {"degenerate": True}
            return

        # Head meshes are 2D surfaces embedded in 3D: scaling grid resolution
        # with sqrt(M) keeps ~2-6 vertices per occupied voxel.
        grid_res = max(float(np.sqrt(self._n_unique)) * 0.5, 1.0)
        h = max(max_span / grid_res, max_span * 1e-6)
        ijk = np.floor((pts - pmin) / h).astype(np.int64)
        dims = ijk.max(axis=0) + 3  # +1 padding on both sides for 3x3x3 lookups
        ijk_s = ijk + 1
        stride_y = int(dims[1])
        stride_z = int(dims[2])
        keys = (ijk_s[:, 0] * stride_y + ijk_s[:, 1]) * stride_z + ijk_s[:, 2]

        order = np.argsort(keys, kind="mergesort")
        sorted_keys = keys[order]
        sorted_pts = np.ascontiguousarray(pts[order])
        sorted_orig = np.ascontiguousarray(self._orig_idx[order])
        unique_keys, starts, counts = np.unique(
            sorted_keys, return_index=True, return_counts=True
        )
        offsets = np.array(
            [
                (dx * stride_y + dy) * stride_z + dz
                for dx in (-1, 0, 1)
                for dy in (-1, 0, 1)
                for dz in (-1, 0, 1)
            ],
            dtype=np.int64,
        )
        self._voxel = {
            "degenerate": False,
            "pmin": pmin,
            "h": h,
            "dims": dims,
            "stride_y": stride_y,
            "stride_z": stride_z,
            "sorted_orig": sorted_orig,
            "sorted_pts": sorted_pts,
            "unique_keys": unique_keys,
            "starts": starts.astype(np.int64, copy=False),
            "counts": counts.astype(np.int64, copy=False),
            "offsets": offsets,
        }

    def query(self, query_points) -> tuple[np.ndarray, np.ndarray] | tuple[float, int]:
        """Return ``(distances, indices)`` for nearest reference vertices.

        If ``query_points`` has shape ``(N, 3)``, returns ``(float64[N], int64[N])``.
        If ``query_points`` has shape ``(3,)``, returns ``(float, int)``.
        """
        q, is_single = _as_points_2d(query_points, "query_points")
        n_q = len(q)
        if n_q == 0:
            return np.empty(0, dtype=np.float64), np.empty(0, dtype=np.int64)
        if self._n_ref == 0:
            raise ValueError("Cannot query an empty SpatialIndex")

        if self._n_unique == 1:
            diff = q - self._unique_pts[0]
            dists = np.sqrt(np.einsum("ij,ij->i", diff, diff))
            indices = np.full(n_q, int(self._orig_idx[0]), dtype=np.int64)
        elif self.backend == "scipy":
            dists, indices = self._query_scipy(q)
        elif self.backend == "mathutils":
            dists, indices = self._query_mathutils(q)
        else:
            dists, indices = self._query_numpy(q)

        if is_single:
            return float(dists[0]), int(indices[0])
        return dists, indices

    def _query_scipy(self, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        d2, i2 = self._tree.query(q, k=2)
        dists = np.ascontiguousarray(d2[:, 0], dtype=np.float64)
        indices = np.ascontiguousarray(self._orig_idx[i2[:, 0]], dtype=np.int64)

        # Refine any tied or near-tied candidates so lowest-index tie-breaking
        # and exact float64 Euclidean distances are guaranteed.
        tie_mask = d2[:, 1] <= dists * (1.0 + _TIE_RTOL) + _TIE_ATOL
        if np.any(tie_mask):
            tied_rows = np.flatnonzero(tie_mask)
            radii = dists[tied_rows] * (1.0 + _TIE_RTOL) + _TIE_ATOL
            for row, rad in zip(tied_rows, radii):
                cands = np.asarray(
                    self._tree.query_ball_point(q[row], r=float(rad)),
                    dtype=np.int64,
                )
                if len(cands) > 0:
                    dists[row], indices[row] = _exact_best_from_candidates(
                        q[row], self._unique_pts, self._orig_idx, cands
                    )
        return dists, indices

    def _query_mathutils(self, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        Vector = self._mathutils_vec
        kd = self._tree
        n_q = len(q)
        dists = np.empty(n_q, dtype=np.float64)
        indices = np.empty(n_q, dtype=np.int64)
        f32_eps = 1e-5 * self._coord_scale

        for row in range(n_q):
            qv = q[row]
            vec = Vector((float(qv[0]), float(qv[1]), float(qv[2])))
            _, idx32, dist32 = kd.find(vec)
            search_r = float(dist32) * (1.0 + 1e-5) + f32_eps
            hits = kd.find_range(vec, search_r)
            if hits:
                cands = np.fromiter(
                    (int(h[1]) for h in hits), dtype=np.int64, count=len(hits)
                )
            else:
                cands = np.array([int(idx32)], dtype=np.int64)
            dists[row], indices[row] = _exact_best_from_candidates(
                qv, self._unique_pts, self._orig_idx, cands
            )
        return dists, indices

    def _query_numpy(self, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        vox = self._voxel
        n_q = len(q)
        if vox["degenerate"]:
            diff = q - self._unique_pts[0]
            return (
                np.sqrt(np.einsum("ij,ij->i", diff, diff)),
                np.full(n_q, int(self._orig_idx[0]), dtype=np.int64),
            )

        best_d2 = np.full(n_q, np.inf, dtype=np.float64)
        best_idx = np.full(n_q, self._n_ref, dtype=np.int64)
        solved = np.zeros(n_q, dtype=bool)

        pmin = vox["pmin"]
        h = vox["h"]
        dims = vox["dims"]
        stride_y = vox["stride_y"]
        stride_z = vox["stride_z"]
        sorted_orig = vox["sorted_orig"]
        sorted_pts = vox["sorted_pts"]
        unique_keys = vox["unique_keys"]
        starts = vox["starts"]
        counts = vox["counts"]
        offsets = vox["offsets"]
        n_unique_cells = len(unique_keys)

        # Process queries in bounded batches to keep temporary arrays tiny.
        vox_batch = max(self._chunk_q * 16, 4096)
        for q0 in range(0, n_q, vox_batch):
            q1 = min(q0 + vox_batch, n_q)
            qb = q[q0:q1]
            rel = qb - pmin
            q_ijk = np.floor(rel / h).astype(np.int64) + 1
            in_grid = (
                (q_ijk[:, 0] >= 1)
                & (q_ijk[:, 0] <= dims[0] - 2)
                & (q_ijk[:, 1] >= 1)
                & (q_ijk[:, 1] <= dims[1] - 2)
                & (q_ijk[:, 2] >= 1)
                & (q_ijk[:, 2] <= dims[2] - 2)
            )
            in_local = np.flatnonzero(in_grid)
            if len(in_local) == 0:
                continue

            q_in = qb[in_local]
            ijk_in = q_ijk[in_local]
            base_keys = (ijk_in[:, 0] * stride_y + ijk_in[:, 1]) * stride_z + ijk_in[:, 2]

            b_d2 = np.full(len(in_local), np.inf, dtype=np.float64)
            b_idx = np.full(len(in_local), self._n_ref, dtype=np.int64)

            for off in offsets:
                nbr_keys = base_keys + off
                pos = np.searchsorted(unique_keys, nbr_keys)
                safe_pos = np.minimum(pos, n_unique_cells - 1)
                hit = (pos < n_unique_cells) & (unique_keys[safe_pos] == nbr_keys)
                if not np.any(hit):
                    continue

                hit_q = np.flatnonzero(hit)
                h_pos = pos[hit_q]
                cur_s = starts[h_pos].copy()
                rem_c = counts[h_pos].copy()

                while len(hit_q) > 0:
                    diff = q_in[hit_q] - sorted_pts[cur_s]
                    d2 = np.einsum("ij,ij->i", diff, diff)
                    c_idx = sorted_orig[cur_s]
                    better = (d2 < b_d2[hit_q]) | (
                        (d2 == b_d2[hit_q]) & (c_idx < b_idx[hit_q])
                    )
                    if np.any(better):
                        upd = hit_q[better]
                        b_d2[upd] = d2[better]
                        b_idx[upd] = c_idx[better]

                    cur_s += 1
                    rem_c -= 1
                    alive = rem_c > 0
                    if not np.any(alive):
                        break
                    hit_q = hit_q[alive]
                    cur_s = cur_s[alive]
                    rem_c = rem_c[alive]

            # Distance from each query to the outer boundary of its 3x3x3 cell box.
            # Any candidate strictly closer than this boundary is provably global.
            cell_local = rel[in_local] - (ijk_in - 1) * h
            outer_dist = np.minimum(cell_local + h, 2.0 * h - cell_local).min(axis=1)
            cert_d2 = (outer_dist * (1.0 - _TIE_RTOL)) ** 2
            certified = b_d2 < cert_d2

            global_rows = q0 + in_local
            best_d2[global_rows] = b_d2
            best_idx[global_rows] = b_idx
            solved[global_rows] = certified

        # Fallback for queries whose nearest neighbor lies outside the 3x3x3 shell
        # (or outside the reference bounding box): bounded-memory chunked dot-product
        # screening with exact float64 Euclidean refinement.
        unresolved = np.flatnonzero(~solved)
        if len(unresolved) > 0:
            self._query_numpy_chunked_dot(q, unresolved, best_d2, best_idx)

        return np.sqrt(best_d2), best_idx

    def _query_numpy_chunked_dot(
        self,
        q: np.ndarray,
        unresolved: np.ndarray,
        best_d2: np.ndarray,
        best_idx: np.ndarray,
    ) -> None:
        pts = self._unique_pts
        orig_idx = self._orig_idx
        r_norm2 = self._ref_norm2
        n_unique = self._n_unique
        cq = self._chunk_q
        cr = self._chunk_r

        for u0 in range(0, len(unresolved), cq):
            rows = unresolved[u0 : u0 + cq]
            qc = q[rows]
            n_qc = len(qc)
            row_arange = np.arange(n_qc)
            qn2 = np.einsum("ij,ij->i", qc, qc)
            cur_d2 = best_d2[rows].copy()
            cur_idx = best_idx[rows].copy()

            for r0 in range(0, n_unique, cr):
                r1 = min(r0 + cr, n_unique)
                rc = pts[r0:r1]
                rn2 = r_norm2[r0:r1]
                rc_orig = orig_idx[r0:r1]

                # Bounded matrix: at most (chunk_q, chunk_r) float64 (~1 MB default).
                d2_approx = qc @ rc.T
                d2_approx *= -2.0
                d2_approx += qn2[:, None]
                d2_approx += rn2[None, :]
                blk_j = np.argmin(d2_approx, axis=1)
                diff_blk = qc - rc[blk_j]
                d2_blk = np.einsum("ij,ij->i", diff_blk, diff_blk)
                g_blk = rc_orig[blk_j]

                better = (d2_blk < cur_d2) | (
                    (d2_blk == cur_d2) & (g_blk < cur_idx)
                )
                if np.any(better):
                    cur_d2[better] = d2_blk[better]
                    cur_idx[better] = g_blk[better]

                # Check if any other entry in this block could tie or beat cur_d2
                # within floating-point cancellation error of ||q||^2 + ||r||^2 - 2 q.r.
                rn2_max = float(rn2.max())
                tol = np.maximum(1e-9 * (qn2 + rn2_max), 1e-12)
                cand_mask = d2_approx <= (cur_d2 + tol)[:, None]
                cand_mask[row_arange, blk_j] = False

                if np.any(cand_mask):
                    cand_qi, cand_ri = np.nonzero(cand_mask)
                    diff = qc[cand_qi] - rc[cand_ri]
                    d2_exact = np.einsum("ij,ij->i", diff, diff)
                    cand_global = rc_orig[cand_ri]

                    for qi_val, d2_val, g_idx in zip(
                        cand_qi.tolist(), d2_exact.tolist(), cand_global.tolist()
                    ):
                        prev = cur_d2[qi_val]
                        if d2_val < prev or (d2_val == prev and g_idx < cur_idx[qi_val]):
                            cur_d2[qi_val] = d2_val
                            cur_idx[qi_val] = g_idx

            best_d2[rows] = cur_d2
            best_idx[rows] = cur_idx


def nearest_vertices(
    query_points,
    reference_points,
    backend: str = "auto",
) -> tuple[np.ndarray, np.ndarray] | tuple[float, int]:
    """Compute exact Euclidean nearest reference vertex for each query point."""
    return SpatialIndex(reference_points, backend=backend).query(query_points)
