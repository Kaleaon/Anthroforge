"""Geometry layer — staged surface-field composition for bodies and heads,
instance loading, fold repair, and single/multi-node GLB export.

Body composition follows ``muscle_tissue.composition.json`` ``field_order``:
``["base", "muscle_field", "tissue_field", "gravity_drape"]``, scaling muscle
fields by ``distribution.muscle.*``, scaling tissue fields by ``tissue.*``,
enforcing ``wrap.factor.*`` circumferential flank floors, routing belly mass
through ``power_belly.{core_share, drape_share, tilt_deg}``, and running
per-stage increment fold repair (``repair_inc``) in float64 before float32 GLB
serialisation.

Head composition evaluates layered craniometric instances (``bone`` ->
``muscle`` -> ``tissue``) on ``base-head-v5``, propagating ``Skull`` and
``Muscles`` forward to ``TissueHead`` and ``SkullMandible`` forward to ``Jaw``
while analytically re-seating eyes, eyelids, nose leather, teeth, tongue,
throat, and ears.
"""

from __future__ import annotations

import json as _json
import os
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .bases import BasePackage
from .errors import GeometryError

DM_M = 0.1  # .target deltas are decimetres

DEFAULT_FIELD_ORDER: tuple[str, ...] = (
    "base",
    "muscle_field",
    "tissue_field",
    "gravity_drape",
)

# Reference neutral profile weights matching muscle_tissue.regional_tissue.json ("lifter")
DEFAULT_TISSUE_PROFILE: dict[str, float] = {
    "abdomen": 1.00,
    "back": 0.55,
    "calf": 0.35,
    "chest": 0.60,
    "flanks": 0.65,
    "foot": 0.15,
    "forearm": 0.25,
    "glutes": 0.70,
    "hand": 0.12,
    "neck": 0.45,
    "thigh": 0.80,
    "upper_arm": 0.55,
}

# Module-level caches to keep full 37-slider + body evaluation well under 100 ms.
_INSTANCE_CACHE: dict[tuple, "InstanceField"] = {}
_HEAD_INSTANCE_CACHE: dict[tuple, "HeadInstanceField"] = {}
_HEAD_BINDING_CACHE: dict[str, dict[str, Any]] = {}
_REST_METRICS_CACHE: dict[int, dict[str, Any]] = {}
_REPAIR_TOPO_CACHE: dict[tuple[int, int, int, int], dict[str, Any]] = {}
_RESOLVED_PATH_CACHE: dict[tuple[str, str], Path] = {}


def _cross3(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Fast explicit (M, 3) cross product ~4x faster than generic np.cross."""
    out = np.empty_like(a)
    out[:, 0] = a[:, 1] * b[:, 2] - a[:, 2] * b[:, 1]
    out[:, 1] = a[:, 2] * b[:, 0] - a[:, 0] * b[:, 2]
    out[:, 2] = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    return out


def _tri_cross_dot_soa(
    pos: np.ndarray,
    t0: np.ndarray,
    t1: np.ndarray,
    t2: np.ndarray,
    bn0: np.ndarray,
    bn1: np.ndarray,
    bn2: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Compute triangle cross product components (cx, cy, cz) and dot(base_n, cross)
    using contiguous SoA coordinate arrays with minimal temporaries."""
    px = np.ascontiguousarray(pos[:, 0])
    py = np.ascontiguousarray(pos[:, 1])
    pz = np.ascontiguousarray(pos[:, 2])
    x0, y0, z0 = px[t0], py[t0], pz[t0]
    e1x = px[t1]; e1x -= x0
    e1y = py[t1]; e1y -= y0
    e1z = pz[t1]; e1z -= z0
    e2x = px[t2]; e2x -= x0
    e2y = py[t2]; e2y -= y0
    e2z = pz[t2]; e2z -= z0
    cx = e1y * e2z; cx -= e1z * e2y
    cy = e1z * e2x; cy -= e1x * e2z
    cz = e1x * e2y; cz -= e1y * e2x
    dot = bn0 * cx
    dot += bn1 * cy
    dot += bn2 * cz
    return cx, cy, cz, dot


def get_rest_mesh_metrics(positions: np.ndarray, triangles: np.ndarray) -> dict[str, Any]:
    """Cache rest face normals, degenerate mask/count, and unique edges for an
    immutable base mesh array."""
    key = id(positions) ^ (id(triangles) << 1)
    cached = _REST_METRICS_CACHE.get(key)
    if cached is not None and cached["n_verts"] == len(positions) and cached["n_tris"] == len(triangles):
        return cached
    norms = face_normals(positions, triangles)
    dmask = degenerate_face_mask(positions, triangles)
    u0 = np.minimum(triangles[:, [0, 1, 2]], triangles[:, [1, 2, 0]]).ravel()
    u1 = np.maximum(triangles[:, [0, 1, 2]], triangles[:, [1, 2, 0]]).ravel()
    valid = u0 != u1
    u0, u1 = u0[valid], u1[valid]
    packed = u0.astype(np.int64) * max(len(positions), 1) + u1.astype(np.int64)
    uniq = np.unique(packed)
    nv = max(len(positions), 1)
    edges = np.stack([uniq // nv, uniq % nv], axis=1).astype(np.int32)
    entry = {
        "n_verts": len(positions),
        "n_tris": len(triangles),
        "normals": norms,
        "degen_mask": dmask,
        "degen_count": int(dmask.sum()),
        "edges": edges,
    }
    _REST_METRICS_CACHE[key] = entry
    return entry


def parse_target(
    path: str | Path,
    n_verts: int,
    source_verts: int | None = None,
) -> np.ndarray:
    """Parse a MakeHuman .target file into a dense (n_verts, 3) field
    in stored base axes, metres. Raises GeometryError naming the file
    on any malformed line or out-of-range vertex index.

    When ``source_verts`` is given (e.g. 19,158 for MPFB hm08 targets
    applied to the 13,380-vert body-only base package), vertex indices
    in ``[n_verts, source_verts)`` are validated for syntax, finiteness
    and uniqueness and then ignored, while indices ``< 0`` or
    ``>= source_verts`` still raise GeometryError."""
    path = Path(path)
    if not isinstance(n_verts, int) or isinstance(n_verts, bool) or n_verts <= 0:
        raise GeometryError(f"target instance {path}: n_verts must be a positive integer")
    if source_verts is None:
        bound = n_verts
    else:
        if not isinstance(source_verts, int) or isinstance(source_verts, bool) or source_verts < n_verts:
            raise GeometryError(
                f"target instance {path}: source_verts must be an integer >= n_verts ({n_verts})"
            )
        bound = source_verts
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GeometryError(f"target instance {path}: cannot read ({exc})") from exc
    out = np.zeros((n_verts, 3), dtype=np.float64)
    seen: set[int] = set()
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 4:
            raise GeometryError(
                f"target instance {path}:{lineno}: expected '<index> <dx> <dy> <dz>', "
                f"got {line!r}"
            )
        try:
            idx = int(parts[0])
            dx, dy, dz = (float(parts[1]), float(parts[2]), float(parts[3]))
        except ValueError as exc:
            raise GeometryError(
                f"target instance {path}:{lineno}: non-numeric entry {line!r}"
            ) from exc
        if not np.isfinite((dx, dy, dz)).all():
            raise GeometryError(
                f"target instance {path}:{lineno}: vertex deltas must be finite numbers"
            )
        if not (0 <= idx < bound):
            raise GeometryError(
                f"target instance {path}:{lineno}: vertex index {idx} outside "
                f"[0, {bound}) — instance does not belong to this base"
            )
        if idx in seen:
            raise GeometryError(
                f"target instance {path}:{lineno}: duplicate vertex index {idx}"
            )
        seen.add(idx)
        if idx < n_verts:
            # file (dx, dy, dz) dm -> stored (dx, dz, dy) metres
            out[idx] = (dx * DM_M, dz * DM_M, dy * DM_M)
    if not seen:
        raise GeometryError(f"target instance {path}: no vertex deltas found")
    return out


def fmt(v: float) -> str:
    """Format one MakeHuman ``.target`` coordinate in decimetres (3-decimal
    precision with trailing zeros stripped, preserving ``.0`` on whole
    floats and zeros)."""
    s = f"{abs(v):.3f}".rstrip("0")
    if s.endswith("."):
        s += "0"
    if s in ("", "0."):
        s = "0"
    return ("-" + s) if v < 0 else s


def write_target(path: str | Path, delta: np.ndarray, note: str) -> int:
    """Write a canonical-frame ``(N, 3)`` vertex delta (metres, ``(x, y, z)``)
    as a sparse MakeHuman ``.target`` file (decimetres, ``(x, z, y)``),
    emitting vertices with ``max(|d_obj|) > 0.001`` dm. Returns the count of
    moved vertices written."""
    path = Path(path)
    arr = np.asarray(delta, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1:] != (3,) or arr.shape[0] == 0:
        raise GeometryError(
            f"target output {path}: delta must have shape (N, 3) with N > 0, got {arr.shape}"
        )
    if not np.isfinite(arr).all():
        raise GeometryError(f"target output {path}: delta contains non-finite values")
    d_obj = np.stack([arr[:, 0], arr[:, 2], arr[:, 1]], axis=1) / DM_M
    moved = np.where(np.abs(d_obj).max(axis=1) > 0.001)[0]
    raw_lines = str(note).splitlines() or [""]
    note_block = "\n".join(
        line if line.startswith("#") else f"# {line}" for line in raw_lines
    )
    header = (
        "# This is a target file for MakeHuman\n#\n"
        "# It was written by the MakeTarget submodule of MPFB\n#\n"
        "# For more information, see MakeHuman's home page at "
        "http://www.makehumancommunity.org\n#\n# basemesh hm08\n"
        f"{note_block}\n"
    )
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(header)
            for i in moved:
                fh.write(
                    f"{i} {fmt(d_obj[i, 0])} {fmt(d_obj[i, 1])} {fmt(d_obj[i, 2])}\n"
                )
    except OSError as exc:
        raise GeometryError(f"target output {path}: cannot write ({exc})") from exc
    return int(len(moved))


RESIDUE_EPS_M = 1e-7  # 0.1 um solver residue threshold


def _validate_sparse_array(
    slider_id: str,
    name: str,
    idx: np.ndarray,
    val: np.ndarray,
    n_verts: int,
) -> tuple[np.ndarray, np.ndarray]:
    idx_arr = np.asarray(idx)
    if idx_arr.ndim != 1 or not np.issubdtype(idx_arr.dtype, np.integer):
        raise GeometryError(
            f"slider {slider_id!r}: sparse {name} indices must be a 1-D integer array, got {idx_arr.shape}/{idx_arr.dtype}"
        )
    idx_arr = np.ascontiguousarray(idx_arr, dtype=np.int32 if n_verts > 65535 else np.uint16)
    val_arr = np.ascontiguousarray(val, dtype=np.float64)
    if val_arr.ndim != 2 or val_arr.shape != (len(idx_arr), 3):
        raise GeometryError(
            f"slider {slider_id!r}: sparse {name} values must have shape ({len(idx_arr)}, 3), got {val_arr.shape}"
        )
    if not np.isfinite(val_arr).all():
        raise GeometryError(f"slider {slider_id!r}: sparse {name} field contains non-finite values")
    if len(idx_arr):
        if int(idx_arr.min()) < 0 or int(idx_arr.max()) >= n_verts:
            raise GeometryError(
                f"slider {slider_id!r}: sparse {name} vertex index outside [0, {n_verts})"
            )
    return idx_arr, val_arr


def _densify_sparse(idx: np.ndarray, val: np.ndarray, n_verts: int) -> np.ndarray:
    out = np.zeros((n_verts, 3), dtype=np.float64)
    if len(idx):
        out[idx] = val
    return out


def _sparsify_dense(arr: np.ndarray, eps: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    if eps > 0.0:
        nz = np.flatnonzero(np.abs(arr).max(axis=1) > eps)
    else:
        nz = np.flatnonzero(np.any(arr != 0.0, axis=1))
    idx_dtype = np.uint16 if len(arr) <= 65535 else np.uint32
    idx = np.ascontiguousarray(nz, dtype=idx_dtype)
    val = np.ascontiguousarray(arr[nz], dtype=np.float64)
    return idx, val


class InstanceField:
    """A slider's field on one single-mesh base, ready to evaluate at any value.

    Supports both sparse indexed storage (loaded from sparse ``.npz`` packs)
    and dense ``(n_verts, 3)`` construction for full backward compatibility.
    """

    def __init__(
        self,
        slider_id: str,
        base_id: str,
        linear: np.ndarray | None = None,
        sag: np.ndarray | None = None,
        gamma: float = 2.0,
        segments: tuple[tuple[float, float, np.ndarray], ...] = (),
        contact_keys: tuple[tuple[float, np.ndarray], ...] = (),
        max_value: float | None = None,
        *,
        n_verts: int | None = None,
        linear_sparse: tuple[np.ndarray, np.ndarray] | None = None,
        sag_sparse: tuple[np.ndarray, np.ndarray] | None = None,
        segments_sparse: tuple[tuple[float, float, np.ndarray, np.ndarray], ...] = (),
        contact_keys_sparse: tuple[tuple[float, np.ndarray, np.ndarray], ...] = (),
    ) -> None:
        self.slider_id = slider_id
        self.base_id = base_id
        self._linear_dense: np.ndarray | None = None
        self._sag_dense: np.ndarray | None = None
        self._segments_dense: tuple[tuple[float, float, np.ndarray], ...] | None = None
        self._contact_keys_dense: tuple[tuple[float, np.ndarray], ...] | None = None
        self._affected_vertices_cache: np.ndarray | None = None

        if linear_sparse is not None:
            if n_verts is None or n_verts <= 0:
                raise GeometryError(f"slider {self.slider_id!r}: sparse InstanceField requires positive n_verts")
            self.n_verts = int(n_verts)
            self._linear_idx, self._linear_val = _validate_sparse_array(
                self.slider_id, "linear", linear_sparse[0], linear_sparse[1], self.n_verts
            )
            self.is_sparse = True
        else:
            if linear is None:
                raise GeometryError(f"slider {self.slider_id!r}: linear field is required")
            lin_arr = np.asarray(linear, dtype=np.float64)
            if lin_arr.ndim != 2 or lin_arr.shape[1:] != (3,):
                raise GeometryError(
                    f"slider {self.slider_id!r}: linear field must have shape (N, 3), "
                    f"got {lin_arr.shape}"
                )
            if not np.isfinite(lin_arr).all():
                raise GeometryError(f"slider {self.slider_id!r}: linear field contains non-finite values")
            self.n_verts = int(lin_arr.shape[0])
            self._linear_dense = lin_arr
            self._linear_idx, self._linear_val = _sparsify_dense(lin_arr)
            self.is_sparse = False

        if sag_sparse is not None:
            self._sag_idx, self._sag_val = _validate_sparse_array(
                self.slider_id, "sag", sag_sparse[0], sag_sparse[1], self.n_verts
            )
            self._has_sag = True
        elif sag is not None:
            sag_arr = np.asarray(sag, dtype=np.float64)
            if sag_arr.shape != (self.n_verts, 3):
                raise GeometryError(
                    f"slider {self.slider_id!r}: sag field shape {sag_arr.shape} "
                    f"does not match linear field {(self.n_verts, 3)}"
                )
            if not np.isfinite(sag_arr).all():
                raise GeometryError(f"slider {self.slider_id!r}: sag field contains non-finite values")
            self._sag_dense = sag_arr
            self._sag_idx, self._sag_val = _sparsify_dense(sag_arr)
            self._has_sag = True
        else:
            self._sag_idx = None
            self._sag_val = None
            self._has_sag = False

        try:
            self.gamma = float(gamma)
        except (TypeError, ValueError) as exc:
            raise GeometryError(f"slider {self.slider_id!r}: gamma must be a finite positive number") from exc
        if not np.isfinite(self.gamma) or self.gamma <= 0:
            raise GeometryError(f"slider {self.slider_id!r}: gamma must be a finite positive number")

        norm_seg_sparse: list[tuple[float, float, np.ndarray, np.ndarray]] = []
        norm_seg_dense: list[tuple[float, float, np.ndarray]] = []
        prev_to: float | None = None
        if segments_sparse:
            for seg_from, seg_to, sidx, sval in segments_sparse:
                s0, s1 = float(seg_from), float(seg_to)
                if not (np.isfinite(s0) and np.isfinite(s1)) or s1 <= s0:
                    raise GeometryError(
                        f"slider {self.slider_id!r}: invalid segment span [{seg_from}, {seg_to}]"
                    )
                if prev_to is not None and s0 != prev_to:
                    raise GeometryError(
                        f"slider {self.slider_id!r}: non-contiguous segment start {s0} after {prev_to}"
                    )
                vi, vv = _validate_sparse_array(
                    self.slider_id, f"segment[{s0},{s1}]", sidx, sval, self.n_verts
                )
                norm_seg_sparse.append((s0, s1, vi, vv))
                prev_to = s1
        else:
            for seg_from, seg_to, seg_delta in segments:
                s0, s1 = float(seg_from), float(seg_to)
                if not (np.isfinite(s0) and np.isfinite(s1)) or s1 <= s0:
                    raise GeometryError(
                        f"slider {self.slider_id!r}: invalid segment span [{seg_from}, {seg_to}]"
                    )
                if prev_to is not None and s0 != prev_to:
                    raise GeometryError(
                        f"slider {self.slider_id!r}: non-contiguous segment start {s0} after {prev_to}"
                    )
                arr = np.asarray(seg_delta, dtype=np.float64)
                if arr.shape != (self.n_verts, 3) or not np.isfinite(arr).all():
                    raise GeometryError(
                        f"slider {self.slider_id!r}: segment [{s0}, {s1}] field must be finite "
                        f"with shape {(self.n_verts, 3)}, got {arr.shape}"
                    )
                vi, vv = _sparsify_dense(arr)
                norm_seg_sparse.append((s0, s1, vi, vv))
                norm_seg_dense.append((s0, s1, arr))
                prev_to = s1
            if norm_seg_dense:
                self._segments_dense = tuple(norm_seg_dense)
        self._segments_sparse: tuple[tuple[float, float, np.ndarray, np.ndarray], ...] = tuple(norm_seg_sparse)

        norm_keys_sparse: list[tuple[float, np.ndarray, np.ndarray]] = []
        norm_keys_dense: list[tuple[float, np.ndarray]] = []
        prev_key = 0.0
        if contact_keys_sparse:
            for key_at, kidx, kval in sorted(contact_keys_sparse, key=lambda item: float(item[0])):
                k = float(key_at)
                if not np.isfinite(k) or k <= prev_key:
                    raise GeometryError(
                        f"slider {self.slider_id!r}: contact key_at must be strictly increasing "
                        f"positive finite numbers, got {key_at}"
                    )
                vi, vv = _validate_sparse_array(
                    self.slider_id, f"contact_key@{k}", kidx, kval, self.n_verts
                )
                norm_keys_sparse.append((k, vi, vv))
                prev_key = k
        else:
            for key_at, key_field in sorted(contact_keys, key=lambda item: float(item[0])):
                k = float(key_at)
                if not np.isfinite(k) or k <= prev_key:
                    raise GeometryError(
                        f"slider {self.slider_id!r}: contact key_at must be strictly increasing "
                        f"positive finite numbers, got {key_at}"
                    )
                arr = np.asarray(key_field, dtype=np.float64)
                if arr.shape != (self.n_verts, 3) or not np.isfinite(arr).all():
                    raise GeometryError(
                        f"slider {self.slider_id!r}: contact key@{k} field must be finite "
                        f"with shape {(self.n_verts, 3)}, got {arr.shape}"
                    )
                vi, vv = _sparsify_dense(arr)
                norm_keys_sparse.append((k, vi, vv))
                norm_keys_dense.append((k, arr))
                prev_key = k
            if norm_keys_dense:
                self._contact_keys_dense = tuple(norm_keys_dense)
        self._contact_keys_sparse: tuple[tuple[float, np.ndarray, np.ndarray], ...] = tuple(norm_keys_sparse)

        if max_value is None:
            self.max_value: float | None = self._segments_sparse[-1][1] if self._segments_sparse else 1.0
        else:
            self.max_value = float(max_value)
            if not np.isfinite(self.max_value) or self.max_value <= 0:
                raise GeometryError(
                    f"slider {self.slider_id!r}: max_value must be a finite positive number"
                )

    @classmethod
    def from_sparse(
        cls,
        slider_id: str,
        base_id: str,
        n_verts: int,
        linear_idx: np.ndarray,
        linear_val: np.ndarray,
        *,
        sag_idx: np.ndarray | None = None,
        sag_val: np.ndarray | None = None,
        gamma: float = 2.0,
        segments_sparse: tuple[tuple[float, float, np.ndarray, np.ndarray], ...] = (),
        contact_keys_sparse: tuple[tuple[float, np.ndarray, np.ndarray], ...] = (),
        max_value: float | None = None,
    ) -> "InstanceField":
        return cls(
            slider_id=slider_id,
            base_id=base_id,
            n_verts=n_verts,
            linear_sparse=(linear_idx, linear_val),
            sag_sparse=(sag_idx, sag_val) if sag_idx is not None and sag_val is not None else None,
            gamma=gamma,
            segments_sparse=segments_sparse,
            contact_keys_sparse=contact_keys_sparse,
            max_value=max_value,
        )

    @property
    def linear(self) -> np.ndarray:
        if self._linear_dense is None:
            self._linear_dense = _densify_sparse(self._linear_idx, self._linear_val, self.n_verts)
        return self._linear_dense

    @property
    def sag(self) -> np.ndarray | None:
        if not self._has_sag:
            return None
        if self._sag_dense is None:
            assert self._sag_idx is not None and self._sag_val is not None
            self._sag_dense = _densify_sparse(self._sag_idx, self._sag_val, self.n_verts)
        return self._sag_dense

    @property
    def has_sag(self) -> bool:
        return self._has_sag

    @property
    def segments(self) -> tuple[tuple[float, float, np.ndarray], ...]:
        if self._segments_dense is None:
            self._segments_dense = tuple(
                (s0, s1, _densify_sparse(vi, vv, self.n_verts))
                for s0, s1, vi, vv in self._segments_sparse
            )
        return self._segments_dense

    @property
    def contact_keys(self) -> tuple[tuple[float, np.ndarray], ...]:
        if self._contact_keys_dense is None:
            self._contact_keys_dense = tuple(
                (k, _densify_sparse(vi, vv, self.n_verts))
                for k, vi, vv in self._contact_keys_sparse
            )
        return self._contact_keys_dense

    @property
    def affected_vertices(self) -> np.ndarray:
        """Sorted unique vertex indices touched by any component of this field."""
        if self._affected_vertices_cache is None:
            parts: list[np.ndarray] = []
            if len(self._linear_idx):
                parts.append(self._linear_idx.astype(np.int32, copy=False))
            if self._sag_idx is not None and len(self._sag_idx):
                parts.append(self._sag_idx.astype(np.int32, copy=False))
            for _, _, vi, _ in self._segments_sparse:
                if len(vi):
                    parts.append(vi.astype(np.int32, copy=False))
            for _, vi, _ in self._contact_keys_sparse:
                if len(vi):
                    parts.append(vi.astype(np.int32, copy=False))
            if not parts:
                self._affected_vertices_cache = np.empty(0, dtype=np.int32)
            elif len(parts) == 1:
                self._affected_vertices_cache = parts[0]
            else:
                self._affected_vertices_cache = np.unique(np.concatenate(parts))
        return self._affected_vertices_cache

    def clamp(self, value: float) -> tuple[float, str | None]:
        """Clamp ``value`` to this instance's last authored segment."""
        try:
            w = float(value)
        except (TypeError, ValueError) as exc:
            raise GeometryError(f"slider {self.slider_id!r}: slider value must be finite") from exc
        if not np.isfinite(w):
            raise GeometryError(f"slider {self.slider_id!r}: slider value must be finite")
        assert self.max_value is not None
        if w > self.max_value:
            return self.max_value, (
                f"{self.slider_id}: requested {w} exceeds last authored segment "
                f"{self.max_value} on base {self.base_id!r}; clamped to {self.max_value}"
            )
        return w, None

    def _add_indexed(
        self,
        out: np.ndarray,
        idx: np.ndarray,
        val: np.ndarray,
        coeff: float,
        per_vertex_scale: np.ndarray | None,
    ) -> None:
        if not len(idx) or abs(coeff) < 1e-18:
            return
        if per_vertex_scale is None:
            out[idx] += coeff * val
        else:
            out[idx] += (coeff * per_vertex_scale[idx])[:, None] * val

    def accumulate_into(
        self,
        out: np.ndarray,
        value: float,
        *,
        scale: float = 1.0,
        per_vertex_scale: np.ndarray | None = None,
    ) -> np.ndarray:
        """Apply ``scale * (w_base * linear + (w_base^gamma if w_base > 0) * sag + segments + contact)``
        in-place into ``out`` using sparse indexed operations."""
        if abs(scale) < 1e-18:
            return out
        w, _ = self.clamp(value)
        if abs(w) < 1e-18:
            return out
        w_base = min(w, 1.0)
        self._add_indexed(out, self._linear_idx, self._linear_val, scale * w_base, per_vertex_scale)
        if self._has_sag and self._sag_idx is not None and self._sag_val is not None and w_base > 0.0:
            sag_coeff = scale * (w_base ** self.gamma)
            self._add_indexed(out, self._sag_idx, self._sag_val, sag_coeff, per_vertex_scale)
        for seg_from, seg_to, vi, vv in self._segments_sparse:
            if w > seg_from:
                t = min(1.0, (w - seg_from) / (seg_to - seg_from))
                self._add_indexed(out, vi, vv, scale * t, per_vertex_scale)
        if self._contact_keys_sparse and w > 0.0:
            k0, i0, v0 = self._contact_keys_sparse[0]
            if w <= k0:
                self._add_indexed(out, i0, v0, scale * (w / k0), per_vertex_scale)
            else:
                matched = False
                for (ka, ia, va), (kb, ib, vb) in zip(
                    self._contact_keys_sparse, self._contact_keys_sparse[1:]
                ):
                    if w <= kb:
                        alpha = (w - ka) / (kb - ka)
                        self._add_indexed(out, ia, va, scale * (1.0 - alpha), per_vertex_scale)
                        self._add_indexed(out, ib, vb, scale * alpha, per_vertex_scale)
                        matched = True
                        break
                if not matched:
                    _, il, vl = self._contact_keys_sparse[-1]
                    self._add_indexed(out, il, vl, scale, per_vertex_scale)
        return out

    def accumulate_diff_into(
        self,
        out: np.ndarray,
        old_value: float,
        new_value: float,
        *,
        scale: float = 1.0,
        per_vertex_scale: np.ndarray | None = None,
    ) -> np.ndarray:
        """Apply ``scale * (at(new_value) - at(old_value))`` in-place in a single
        sparse pass per component (avoiding double gather-scatter)."""
        if abs(scale) < 1e-18:
            return out
        w_old, _ = self.clamp(old_value) if abs(old_value) >= 1e-18 else (0.0, None)
        w_new, _ = self.clamp(new_value) if abs(new_value) >= 1e-18 else (0.0, None)
        if abs(w_new - w_old) < 1e-18:
            return out
        wb_old = min(w_old, 1.0)
        wb_new = min(w_new, 1.0)
        d_lin = scale * (wb_new - wb_old)
        if abs(d_lin) >= 1e-18:
            self._add_indexed(out, self._linear_idx, self._linear_val, d_lin, per_vertex_scale)
        if self._has_sag and self._sag_idx is not None and self._sag_val is not None:
            s_old = (wb_old ** self.gamma) if wb_old > 0.0 else 0.0
            s_new = (wb_new ** self.gamma) if wb_new > 0.0 else 0.0
            d_sag = scale * (s_new - s_old)
            if abs(d_sag) >= 1e-18:
                self._add_indexed(out, self._sag_idx, self._sag_val, d_sag, per_vertex_scale)
        for seg_from, seg_to, vi, vv in self._segments_sparse:
            t_old = min(1.0, (w_old - seg_from) / (seg_to - seg_from)) if w_old > seg_from else 0.0
            t_new = min(1.0, (w_new - seg_from) / (seg_to - seg_from)) if w_new > seg_from else 0.0
            d_t = scale * (t_new - t_old)
            if abs(d_t) >= 1e-18:
                self._add_indexed(out, vi, vv, d_t, per_vertex_scale)
        if self._contact_keys_sparse:
            if w_old > 0.0:
                self._accumulate_contact_only(out, w_old, -scale, per_vertex_scale)
            if w_new > 0.0:
                self._accumulate_contact_only(out, w_new, scale, per_vertex_scale)
        return out

    def _accumulate_contact_only(
        self,
        out: np.ndarray,
        w: float,
        scale: float,
        per_vertex_scale: np.ndarray | None,
    ) -> None:
        k0, i0, v0 = self._contact_keys_sparse[0]
        if w <= k0:
            self._add_indexed(out, i0, v0, scale * (w / k0), per_vertex_scale)
            return
        for (ka, ia, va), (kb, ib, vb) in zip(
            self._contact_keys_sparse, self._contact_keys_sparse[1:]
        ):
            if w <= kb:
                alpha = (w - ka) / (kb - ka)
                self._add_indexed(out, ia, va, scale * (1.0 - alpha), per_vertex_scale)
                self._add_indexed(out, ib, vb, scale * alpha, per_vertex_scale)
                return
        _, il, vl = self._contact_keys_sparse[-1]
        self._add_indexed(out, il, vl, scale, per_vertex_scale)

    def at(self, value: float) -> np.ndarray:
        """The displacement field at slider value ``value``."""
        disp = np.zeros((self.n_verts, 3), dtype=np.float64)
        return self.accumulate_into(disp, value)


@dataclass
class HeadInstanceField:
    """A layered multi-mesh slider field on ``base-head-v5``."""

    slider_id: str
    base_id: str
    layer: str                               # "bone" | "muscle" | "tissue"
    unit_scale: float
    mesh_deltas: dict[str, np.ndarray]       # mesh_name -> (n_verts, 3) float64

    def weight_for(self, value: float) -> float:
        w = float(value)
        if not np.isfinite(w):
            raise GeometryError(f"slider {self.slider_id!r}: slider value must be finite")
        return w / self.unit_scale


def _resolve(workspace_root: Path, rel: str, slider_id: str) -> Path:
    rkey = (str(workspace_root), str(rel))
    cached_p = _RESOLVED_PATH_CACHE.get(rkey)
    if cached_p is not None:
        return cached_p
    root = Path(workspace_root).resolve()
    p = (root / rel).resolve()
    if not p.is_relative_to(root):
        raise GeometryError(
            f"slider {slider_id!r}: instance path escapes the workspace: {rel} "
            f"(resolved to {p})"
        )
    if not p.is_file():
        raise GeometryError(
            f"slider {slider_id!r}: instance file not found: {rel} "
            f"(resolved to {p})"
        )
    _RESOLVED_PATH_CACHE[rkey] = p
    return p


def _stat_mtime_ns(path: Path, workspace_root: Path, rel: str, slider_id: str) -> int:
    try:
        return os.stat(path).st_mtime_ns
    except FileNotFoundError:
        _RESOLVED_PATH_CACHE.pop((str(workspace_root), str(rel)), None)
        raise GeometryError(
            f"slider {slider_id!r}: instance file not found: {rel} "
            f"(resolved to {path})"
        ) from None


def _resolve_variant(spec: dict, variant: str, slider_id: str):
    variants = spec.get("variants") or {}
    if not isinstance(variants, dict) or variant not in variants:
        declared = sorted(variants) if isinstance(variants, dict) and variants else "none"
        raise GeometryError(
            f"slider {slider_id!r}: unknown instance variant "
            f"{variant!r} (declared: {declared})"
        )
    return variants[variant]


def load_instance(
    slider_id: str,
    instance: dict,
    base_id: str,
    n_verts: int,
    workspace_root: str | Path,
    *,
    variant: str | None = None,
    source_verts: int | None = None,
) -> InstanceField:
    """Load one single-mesh record instance entry as an :class:`InstanceField`."""
    root = Path(workspace_root)
    if not isinstance(instance, dict):
        raise GeometryError(
            f"slider {slider_id!r}: instance for base {base_id!r} "
            "must be an object with 'file' or 'components'"
        )
    arrays = instance.get("arrays")
    if arrays is not None and "linear" in arrays:
        pack_path = _resolve(root, arrays["pack"], slider_id)
        mtime = _stat_mtime_ns(pack_path, root, arrays["pack"], slider_id)
        ckey = ("npz", str(pack_path), mtime, slider_id, base_id, n_verts, variant)
        cached = _INSTANCE_CACHE.get(ckey)
        if cached is not None:
            return cached
        try:
            with np.load(pack_path) as data:
                files = set(data.files)
                linear_key = arrays["linear"]
                is_sparse_pack = (
                    f"{linear_key}__idx" in files and f"{linear_key}__val" in files
                )
                if is_sparse_pack:
                    pack_n_verts = int(data["n_verts"]) if "n_verts" in files else n_verts
                    if pack_n_verts != n_verts:
                        raise GeometryError(
                            f"slider {slider_id!r}: sparse instance pack vertex count {pack_n_verts} "
                            f"does not match base vertex count {n_verts}"
                        )

                    def _read_sparse(key: str) -> tuple[np.ndarray, np.ndarray]:
                        return data[f"{key}__idx"], data[f"{key}__val"].astype(np.float64)

                    contact_keys_sp: list[tuple[float, np.ndarray, np.ndarray]] = []
                    if variant is not None:
                        vspec = _resolve_variant(arrays, variant, slider_id)
                        if vspec.get("contact_keys"):
                            for kspec in vspec["contact_keys"]:
                                ki, kv = _read_sparse(kspec["key"])
                                contact_keys_sp.append((float(kspec["key_at"]), ki, kv))
                        else:
                            linear_key = vspec["linear"]
                    lin_idx, lin_val = _read_sparse(linear_key)
                    sag_idx, sag_val = (
                        _read_sparse(arrays["sag"]) if arrays.get("sag") else (None, None)
                    )
                    segments_sp: list[tuple[float, float, np.ndarray, np.ndarray]] = []
                    for sspec in arrays.get("segments") or ():
                        si, sv = _read_sparse(sspec["key"])
                        segments_sp.append((float(sspec["from"]), float(sspec["to"]), si, sv))
                    fld = InstanceField.from_sparse(
                        slider_id=slider_id,
                        base_id=base_id,
                        n_verts=n_verts,
                        linear_idx=lin_idx,
                        linear_val=lin_val,
                        sag_idx=sag_idx,
                        sag_val=sag_val,
                        gamma=float(arrays.get("gamma", 2.0)),
                        segments_sparse=tuple(segments_sp),
                        contact_keys_sparse=tuple(contact_keys_sp),
                    )
                else:
                    contact_keys: list[tuple[float, np.ndarray]] = []
                    if variant is not None:
                        vspec = _resolve_variant(arrays, variant, slider_id)
                        if vspec.get("contact_keys"):
                            for kspec in vspec["contact_keys"]:
                                contact_keys.append((
                                    float(kspec["key_at"]),
                                    data[kspec["key"]].astype(np.float64),
                                ))
                        else:
                            linear_key = vspec["linear"]
                    linear = data[linear_key].astype(np.float64)
                    sag = (
                        data[arrays["sag"]].astype(np.float64)
                        if arrays.get("sag")
                        else None
                    )
                    segments: list[tuple[float, float, np.ndarray]] = []
                    for sspec in arrays.get("segments") or ():
                        segments.append((
                            float(sspec["from"]),
                            float(sspec["to"]),
                            data[sspec["key"]].astype(np.float64),
                        ))
                    if linear.shape != (n_verts, 3):
                        raise GeometryError(
                            f"slider {slider_id!r}: instance pack field shape {linear.shape} "
                            f"does not match base vertex count {n_verts}"
                        )
                    fld = InstanceField(
                        slider_id=slider_id,
                        base_id=base_id,
                        linear=linear,
                        sag=sag,
                        gamma=float(arrays.get("gamma", 2.0)),
                        segments=tuple(segments),
                        contact_keys=tuple(contact_keys),
                    )
        except GeometryError:
            raise
        except (OSError, KeyError, ValueError) as exc:
            raise GeometryError(
                f"slider {slider_id!r}: unreadable instance pack {pack_path} ({exc})"
            ) from exc
        _INSTANCE_CACHE[ckey] = fld
        return fld

    comps = instance.get("components")
    if comps is not None:
        combined_rel = comps.get("combined")
        contact_keys = []
        if variant is not None:
            vrel = _resolve_variant(comps, variant, slider_id)
            if variant == "contact" and comps.get("contact_keys"):
                for kspec in comps["contact_keys"]:
                    contact_keys.append((
                        float(kspec["key_at"]),
                        parse_target(_resolve(root, kspec["target"], slider_id), n_verts,
                                     source_verts=source_verts),
                    ))
            else:
                combined_rel = vrel
        if not combined_rel or "sag" not in comps:
            raise GeometryError(
                f"slider {slider_id!r}: components instance needs 'combined' and 'sag'"
            )
        cpath = _resolve(root, combined_rel, slider_id)
        spath = _resolve(root, comps["sag"], slider_id)
        seg_specs = comps.get("segments") or ()
        seg_key = tuple(
            (float(s["from"]), float(s["to"]), str(_resolve(root, s["target"], slider_id)))
            for s in seg_specs
        )
        ckey = (
            "comp", str(cpath), cpath.stat().st_mtime_ns,
            str(spath), spath.stat().st_mtime_ns,
            n_verts, source_verts, variant, seg_key,
        )
        cached = _INSTANCE_CACHE.get(ckey)
        if cached is not None:
            return cached
        combined = parse_target(cpath, n_verts, source_verts=source_verts)
        sag = parse_target(spath, n_verts, source_verts=source_verts)
        segments = []
        for sspec in seg_specs:
            segments.append((
                float(sspec["from"]),
                float(sspec["to"]),
                parse_target(_resolve(root, sspec["target"], slider_id), n_verts,
                             source_verts=source_verts),
            ))
        fld = InstanceField(
            slider_id=slider_id,
            base_id=base_id,
            linear=combined - sag,
            sag=sag,
            gamma=float(comps.get("gamma", 2.0)),
            segments=tuple(segments),
            contact_keys=tuple(contact_keys),
        )
        _INSTANCE_CACHE[ckey] = fld
        return fld

    rel = instance.get("file")
    if not rel:
        raise GeometryError(
            f"slider {slider_id!r}: instance for base {base_id!r} declares "
            "neither 'file' nor 'components'"
        )
    fpath = _resolve(root, rel, slider_id)
    ckey = ("file", str(fpath), fpath.stat().st_mtime_ns, n_verts, source_verts)
    cached = _INSTANCE_CACHE.get(ckey)
    if cached is not None:
        return cached
    fld = InstanceField(
        slider_id=slider_id,
        base_id=base_id,
        linear=parse_target(fpath, n_verts, source_verts=source_verts),
    )
    _INSTANCE_CACHE[ckey] = fld
    return fld


def load_head_instance(
    slider_id: str,
    instance: dict,
    head_base: BasePackage,
    workspace_root: str | Path,
) -> HeadInstanceField:
    """Load a multi-mesh layered head slider instance (.npz) onto ``head_base``."""
    root = Path(workspace_root)
    if not isinstance(instance, dict) or "arrays" not in instance:
        raise GeometryError(
            f"slider {slider_id!r}: head instance on {head_base.id!r} requires 'arrays'"
        )
    arrays = instance["arrays"]
    pack_path = _resolve(root, arrays["pack"], slider_id)
    mtime = _stat_mtime_ns(pack_path, root, arrays["pack"], slider_id)
    ckey = (str(pack_path), mtime, slider_id, head_base.id)
    cached = _HEAD_INSTANCE_CACHE.get(ckey)
    if cached is not None:
        return cached

    layer = str(instance.get("layer", "bone"))
    if layer not in ("bone", "muscle", "tissue"):
        raise GeometryError(f"slider {slider_id!r}: invalid head layer {layer!r}")
    try:
        with np.load(pack_path) as data:
            unit_scale = float(data["unit_scale"]) if "unit_scale" in data.files else float(instance.get("unit_scale", 100.0))
            mesh_deltas: dict[str, np.ndarray] = {}
            for mname in arrays.get("meshes", ()):
                key = f"delta__{mname}"
                arr = data[key].astype(np.float64)
                expected_n = head_base.meshes[mname].n_verts
                if arr.shape != (expected_n, 3):
                    raise GeometryError(
                        f"slider {slider_id!r}: mesh {mname!r} delta shape {arr.shape} "
                        f"does not match expected ({expected_n}, 3)"
                    )
                if not np.isfinite(arr).all():
                    raise GeometryError(f"slider {slider_id!r}: non-finite values in {mname!r}")
                mesh_deltas[mname] = arr
    except GeometryError:
        raise
    except (OSError, KeyError, ValueError) as exc:
        raise GeometryError(
            f"slider {slider_id!r}: unreadable head instance pack {pack_path} ({exc})"
        ) from exc

    hfld = HeadInstanceField(
        slider_id=slider_id,
        base_id=head_base.id,
        layer=layer,
        unit_scale=unit_scale,
        mesh_deltas=mesh_deltas,
    )
    _HEAD_INSTANCE_CACHE[ckey] = hfld
    return hfld


# ---------------------------------------------------------------------------
# Normals, fold gate, degenerate gate, & staged increment repair (repair_inc)
# ---------------------------------------------------------------------------

def _triangle_cross(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    v0 = positions[triangles[:, 0]]
    return _cross3(positions[triangles[:, 1]] - v0, positions[triangles[:, 2]] - v0)


def _unit_rows(vectors: np.ndarray) -> np.ndarray:
    lengths = np.sqrt(np.einsum("ij,ij->i", vectors, vectors))[:, None]
    return np.divide(vectors, lengths, out=np.zeros_like(vectors), where=lengths > 0)


def _validate_mesh_arrays(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    prefix: str = "",
    require_non_empty: bool = False,
    require_integer_indices: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    pos, tris = np.asarray(positions), np.asarray(triangles)
    kind = "non-empty shape" if require_non_empty else "shape"
    if pos.ndim != 2 or pos.shape[1:] != (3,) or (require_non_empty and not len(pos)):
        raise GeometryError(f"{prefix}positions must have {kind} (N, 3), got {pos.shape}")
    if tris.ndim != 2 or tris.shape[1:] != (3,) or (require_non_empty and not len(tris)):
        raise GeometryError(f"{prefix}triangles must have {kind} (M, 3), got {tris.shape}")
    if require_integer_indices and not np.issubdtype(tris.dtype, np.integer):
        raise GeometryError(f"{prefix}triangle indices must be integers")
    if tris.size and (tris.min() < 0 or tris.max() >= len(pos)):
        raise GeometryError(f"{prefix}triangle index is outside the vertex array")
    return pos, tris


def face_normals(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Unit face normals; degenerate faces get a zero normal."""
    return _unit_rows(_triangle_cross(positions, triangles))


def count_flips(
    base_positions: np.ndarray,
    positions: np.ndarray,
    triangles: np.ndarray,
    face_mask: np.ndarray | None = None,
) -> int:
    """Fold gate: faces whose normal flipped vs the base pose."""
    nb = get_rest_mesh_metrics(base_positions, triangles)["normals"]
    if face_mask is not None:
        tris = triangles[face_mask]
        nb = nb[face_mask]
    else:
        tris = triangles
    v0 = positions[tris[:, 0]]
    cross = _cross3(positions[tris[:, 1]] - v0, positions[tris[:, 2]] - v0)
    dots = np.einsum("ij,ij->i", nb, cross)
    return int((dots < 0.0).sum())


def degenerate_face_mask(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    area_epsilon: float = 1e-12,
) -> np.ndarray:
    """Return a per-face mask for collapsed or non-finite triangles."""
    pos, tris = _validate_mesh_arrays(positions, triangles)
    cross = _triangle_cross(pos, tris)
    magnitude = np.sqrt(np.einsum("ij,ij->i", cross, cross))
    return ~np.isfinite(magnitude) | (magnitude <= area_epsilon)


def count_degenerate_faces(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    area_epsilon: float = 1e-12,
) -> int:
    """Count faces with cross-product magnitude at or below epsilon (m^2)."""
    return int(degenerate_face_mask(positions, triangles, area_epsilon=area_epsilon).sum())

def lap_smooth_edges(
    arr: np.ndarray,
    edges: np.ndarray,
    mask: np.ndarray | None = None,
    iters: int = 3,
) -> np.ndarray:
    """Vectorised graph Laplacian smoothing over ``edges``."""
    out = np.asarray(arr, dtype=np.float64).copy()
    if len(edges) == 0 or iters <= 0:
        return out
    n = len(out)
    e0 = edges[:, 0]
    e1 = edges[:, 1]
    cnt = (1.0 + np.bincount(e0, minlength=n) + np.bincount(e1, minlength=n)).astype(np.float64)
    if out.ndim == 2:
        inv_cnt = (1.0 / cnt)[:, None]
        cols = out.shape[1]
        for _ in range(iters):
            acc = out.copy()
            for c in range(cols):
                oc = out[:, c]
                acc[:, c] += np.bincount(e0, weights=oc[e1], minlength=n) + np.bincount(e1, weights=oc[e0], minlength=n)
            smoothed = acc * inv_cnt
            out = np.where(mask[:, None], smoothed, out) if mask is not None else smoothed
    else:
        inv_cnt = 1.0 / cnt
        for _ in range(iters):
            acc = out + np.bincount(e0, weights=out[e1], minlength=n) + np.bincount(e1, weights=out[e0], minlength=n)
            smoothed = acc * inv_cnt
            out = np.where(mask, smoothed, out) if mask is not None else smoothed
    return out

def export_positions(positions: np.ndarray) -> np.ndarray:
    """Convert stored Frame-1 character coordinates ``[x, depth(+forward), height(+up)]``
    into right-handed glTF 2.0 coordinates ``[x, height(+Y), depth(+Z)]``.

    Stored Frame-1 packages already permute ``base.obj`` axes once without
    reversing ``mh_tris``; swapping axes 1 and 2 at export restores outward
    right-handed triangle winding while keeping ``mh_tris`` intact.
    """
    arr = np.asarray(positions)
    if arr.ndim != 2 or arr.shape[1:] != (3,) or not len(arr):
        raise GeometryError(
            f"export_positions: positions must have non-empty shape (N, 3), got {arr.shape}"
        )
    return arr[:, [0, 2, 1]]


def export_head_positions(positions: np.ndarray) -> np.ndarray:
    """Convert right-handed Blender Z-up head coordinates ``[+X left, +Y forward, +Z up]``
    into right-handed glTF 2.0 coordinates ``[-X, +Z(+Y up), +Y(+Z forward)]`` (det = +1),
    preserving outward right-handed triangle winding while facing +Z."""
    arr = np.asarray(positions)
    if arr.ndim != 2 or arr.shape[1:] != (3,) or not len(arr):
        raise GeometryError(
            f"export_head_positions: positions must have non-empty shape (N, 3), got {arr.shape}"
        )
    return np.stack([-arr[:, 0], arr[:, 2], arr[:, 1]], axis=1)


def signed_volume(positions: np.ndarray, triangles: np.ndarray) -> float:
    """Signed volume (m^3) of a closed triangle shell via centroid-shifted divergence."""
    pos = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64)
    if pos.ndim != 2 or pos.shape[1:] != (3,):
        raise GeometryError(f"positions must have shape (N, 3), got {pos.shape}")
    if tris.ndim != 2 or tris.shape[1:] != (3,):
        raise GeometryError(f"triangles must have shape (M, 3), got {tris.shape}")
    if not len(pos) or not len(tris):
        return 0.0
    if tris.min() < 0 or tris.max() >= len(pos):
        raise GeometryError("triangle index is outside the vertex array")
    if not np.isfinite(pos).all():
        raise GeometryError("positions contain non-finite values")
    shifted = pos - pos[np.unique(tris)].mean(axis=0)
    a, b, c = shifted[tris[:, 0]], shifted[tris[:, 1]], shifted[tris[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)

def _get_repair_topo(
    base_positions: np.ndarray,
    triangles: np.ndarray,
    face_mask: np.ndarray | None,
    edges: np.ndarray | None,
) -> dict[str, Any]:
    """Cache CSR vertex->neighbor and vertex->triangle adjacency for sub-ms local fold repair."""
    key = (
        id(base_positions),
        id(triangles),
        id(face_mask) if face_mask is not None else 0,
        id(edges) if edges is not None else 0,
    )
    cached = _REPAIR_TOPO_CACHE.get(key)
    if cached is not None and cached["n_verts"] == len(base_positions):
        return cached

    rest_m = get_rest_mesh_metrics(base_positions, triangles)
    if face_mask is not None:
        active_tris = np.ascontiguousarray(triangles[face_mask])
        base_n = np.ascontiguousarray(rest_m["normals"][face_mask])
    else:
        active_tris = triangles
        base_n = rest_m["normals"]
        if edges is None:
            edges = rest_m["edges"]

    n_verts = len(base_positions)
    if edges is None:
        u0 = np.minimum(active_tris[:, [0, 1, 2]], active_tris[:, [1, 2, 0]]).ravel()
        u1 = np.maximum(active_tris[:, [0, 1, 2]], active_tris[:, [1, 2, 0]]).ravel()
        valid = u0 != u1
        nv = max(n_verts, 1)
        uniq = np.unique(u0[valid].astype(np.int64) * nv + u1[valid].astype(np.int64))
        edges = np.stack([uniq // nv, uniq % nv], axis=1).astype(np.int32)

    if len(edges):
        e0 = np.ascontiguousarray(edges[:, 0], dtype=np.int32)
        e1 = np.ascontiguousarray(edges[:, 1], dtype=np.int32)
        src = np.concatenate([e0, e1])
        dst = np.concatenate([e1, e0])
        order = np.argsort(src, kind="mergesort")
        v_nbr_idx = dst[order].astype(np.int32)
        counts = np.bincount(src, minlength=n_verts)
        v_nbr_off = np.zeros(n_verts + 1, dtype=np.int32)
        np.cumsum(counts, out=v_nbr_off[1:])
        rest_dist = np.linalg.norm(base_positions[e0] - base_positions[e1], axis=1)
        rest_dist_sq_thresh = (0.55 * rest_dist) ** 2
    else:
        e0 = np.empty(0, dtype=np.int32)
        e1 = np.empty(0, dtype=np.int32)
        v_nbr_idx = np.empty(0, dtype=np.int32)
        v_nbr_off = np.zeros(n_verts + 1, dtype=np.int32)
        rest_dist = np.empty(0, dtype=np.float64)
        rest_dist_sq_thresh = np.empty(0, dtype=np.float64)

    if len(active_tris):
        t0 = np.ascontiguousarray(active_tris[:, 0], dtype=np.int32)
        t1 = np.ascontiguousarray(active_tris[:, 1], dtype=np.int32)
        t2 = np.ascontiguousarray(active_tris[:, 2], dtype=np.int32)
        bn0 = np.ascontiguousarray(base_n[:, 0], dtype=np.float64)
        bn1 = np.ascontiguousarray(base_n[:, 1], dtype=np.float64)
        bn2 = np.ascontiguousarray(base_n[:, 2], dtype=np.float64)
        tv = active_tris.ravel()
        ti = np.repeat(np.arange(len(active_tris), dtype=np.int32), 3)
        t_order = np.argsort(tv, kind="mergesort")
        v_tri_idx = ti[t_order]
        t_counts = np.bincount(tv, minlength=n_verts)
        v_tri_off = np.zeros(n_verts + 1, dtype=np.int32)
        np.cumsum(t_counts, out=v_tri_off[1:])
    else:
        t0 = t1 = t2 = np.empty(0, dtype=np.int32)
        bn0 = bn1 = bn2 = np.empty(0, dtype=np.float64)
        v_tri_idx = np.empty(0, dtype=np.int32)
        v_tri_off = np.zeros(n_verts + 1, dtype=np.int32)

    topo = {
        "n_verts": n_verts,
        "active_tris": active_tris,
        "t0": t0,
        "t1": t1,
        "t2": t2,
        "base_n": base_n,
        "bn0": bn0,
        "bn1": bn1,
        "bn2": bn2,
        "edges": edges,
        "e0": e0,
        "e1": e1,
        "rest_dist": rest_dist,
        "rest_dist_sq_thresh": rest_dist_sq_thresh,
        "v_nbr_off": v_nbr_off,
        "v_nbr_idx": v_nbr_idx,
        "v_tri_off": v_tri_off,
        "v_tri_idx": v_tri_idx,
    }
    _REPAIR_TOPO_CACHE[key] = topo
    return topo


def _gather_csr(offsets: np.ndarray, indices: np.ndarray, nodes: np.ndarray) -> np.ndarray:
    if len(nodes) == 0:
        return np.empty(0, dtype=np.int32)
    starts = offsets[nodes]
    ends = offsets[nodes + 1]
    lengths = ends - starts
    total = int(lengths.sum())
    if total == 0:
        return np.empty(0, dtype=np.int32)
    pos = np.ones(total, dtype=np.int32)
    nz = lengths > 0
    starts_nz, lengths_nz = starts[nz], lengths[nz]
    cum = np.cumsum(lengths_nz)
    pos[0] = starts_nz[0]
    if len(starts_nz) > 1:
        pos[cum[:-1]] = starts_nz[1:] - (starts_nz[:-1] + lengths_nz[:-1] - 1)
    return indices[np.cumsum(pos)]


def repair_inc(
    base_positions: np.ndarray,
    current_delta: np.ndarray | None,
    inc: np.ndarray,
    triangles: np.ndarray,
    *,
    face_mask: np.ndarray | None = None,
    edges: np.ndarray | None = None,
    min_dot: float = 0.0015,
    max_iters: int = 60,
    max_repair_fraction: float = 0.15,
) -> np.ndarray:
    """Staged increment fold repair (COUPLING_VALIDATION.md &
    build_coupling_validation.py:L760-L793).

    Fast-paths immediately with exact ``inc`` when no face falls below the
    fold threshold, preserving bit-identical single-slider evaluations while
    guaranteeing convergence on multi-field compositions because ``inc -> 0``
    locally recovers the flip-free ``base_positions + current_delta``.
    Refuses to silently erase a globally inverted mesh (more than
    ``max_repair_fraction`` of active triangles flipped) so broken/mirrored
    assets are caught by the build fold gate.
    """
    if not np.any(inc):
        return inc
    topo = _get_repair_topo(base_positions, triangles, face_mask, edges)
    active_tris = topo["active_tris"]
    if len(active_tris) == 0:
        return inc
    bn0, bn1, bn2 = topo["bn0"], topo["bn1"], topo["bn2"]
    t0, t1, t2 = topo["t0"], topo["t1"], topo["t2"]
    edges = topo["edges"]

    sub_pos = base_positions if current_delta is None else (base_positions + current_delta)
    cand_pos = sub_pos + inc
    cx, cy, cz, cross_dot = _tri_cross_dot_soa(cand_pos, t0, t1, t2, bn0, bn1, bn2)
    if not np.any(cross_dot < 0.0):
        return inc
    if int((cross_dot < 0.0).sum()) > max_repair_fraction * len(active_tris):
        return inc

    n_verts = len(base_positions)
    work = inc.copy()
    v_nbr_off = topo["v_nbr_off"]
    v_nbr_idx = topo["v_nbr_idx"]
    v_tri_off = topo["v_tri_off"]
    v_tri_idx = topo["v_tri_idx"]

    # Slope limiter on steep local steps (KAPPA = 0.55 from build_coupling_validation.py)
    smoothed = False
    if len(edges):
        wx = np.ascontiguousarray(work[:, 0])
        wy = np.ascontiguousarray(work[:, 1])
        wz = np.ascontiguousarray(work[:, 2])
        e0_idx, e1_idx = topo["e0"], topo["e1"]
        dx = wx[e0_idx] - wx[e1_idx]
        dy = wy[e0_idx] - wy[e1_idx]
        dz = wz[e0_idx] - wz[e1_idx]
        bad_edges = (dx * dx + dy * dy + dz * dz) > topo["rest_dist_sq_thresh"]
        if np.any(bad_edges):
            smoothed = True
            local_v = np.zeros(n_verts, dtype=bool)
            local_v[edges[bad_edges].ravel()] = True
            for _ in range(2):
                local_v[_gather_csr(v_nbr_off, v_nbr_idx, np.flatnonzero(local_v))] = True
            ring = np.flatnonzero(local_v)
            sub_edges = edges[local_v[e0_idx] & local_v[e1_idx]]
            if len(sub_edges) and len(ring) < n_verts:
                remap = np.empty(n_verts, dtype=np.int32)
                remap[ring] = np.arange(len(ring), dtype=np.int32)
                mapped_edges = remap[sub_edges]
                work_sub = lap_smooth_edges(work[ring], mapped_edges, None, iters=3)
                work = work.copy()
                work[ring] = work_sub
            else:
                work = lap_smooth_edges(work, sub_edges, local_v, iters=3)

    att = np.ones(n_verts, dtype=np.float64)
    if smoothed:
        cx, cy, cz, cur_dot_raw = _tri_cross_dot_soa(sub_pos + work, t0, t1, t2, bn0, bn1, bn2)
    else:
        cur_dot_raw = cross_dot

    cur_len = np.sqrt(cx * cx + cy * cy + cz * cz)
    cur_dots = np.divide(cur_dot_raw, cur_len, out=np.zeros_like(cur_dot_raw), where=cur_len > 0.0)
    bad_f_mask = cur_dots < min_dot
    v_bad = np.zeros(n_verts, dtype=bool)
    v_nbr = np.zeros(n_verts, dtype=bool)
    t_dirty = np.zeros(len(active_tris), dtype=bool)

    for _ in range(max_iters):
        bad_f_idx = np.flatnonzero(bad_f_mask)
        if len(bad_f_idx) == 0:
            break
        v_bad[active_tris[bad_f_idx]] = True
        bad_verts = np.flatnonzero(v_bad)
        v_nbr[_gather_csr(v_nbr_off, v_nbr_idx, bad_verts)] = True
        v_nbr[bad_verts] = False
        only_nbr = np.flatnonzero(v_nbr)
        att[bad_verts] *= 0.78
        if len(only_nbr):
            att[only_nbr] *= 0.93
        v_nbr[bad_verts] = True
        changed_verts = np.flatnonzero(v_nbr)
        t_dirty[_gather_csr(v_tri_off, v_tri_idx, changed_verts)] = True
        dirty_tris = np.flatnonzero(t_dirty)
        if len(dirty_tris):
            i0 = t0[dirty_tris]
            i1 = t1[dirty_tris]
            i2 = t2[dirty_tris]
            p0 = sub_pos[i0] + work[i0] * att[i0, None]
            p1 = sub_pos[i1] + work[i1] * att[i1, None]
            p2 = sub_pos[i2] + work[i2] * att[i2, None]
            cr = _cross3(p1 - p0, p2 - p0)
            ln = np.sqrt(cr[:, 0] * cr[:, 0] + cr[:, 1] * cr[:, 1] + cr[:, 2] * cr[:, 2])
            dot_raw = bn0[dirty_tris] * cr[:, 0] + bn1[dirty_tris] * cr[:, 1] + bn2[dirty_tris] * cr[:, 2]
            new_dots = np.divide(dot_raw, ln, out=np.zeros_like(dot_raw), where=ln > 0.0)
            cur_dots[dirty_tris] = new_dots
            bad_f_mask[dirty_tris] = new_dots < min_dot
            t_dirty[dirty_tris] = False
        v_bad[bad_verts] = False
        v_nbr[changed_verts] = False
    return work * att[:, None]


# ---------------------------------------------------------------------------
# Staged Body Surface-Field Composition (Requirements 1, 2, 3, 4)
# ---------------------------------------------------------------------------

def classify_body_slider_stage(slider_id: str, group: str = "") -> str:
    """Classify a body slider into ``muscle_tissue.composition.json`` field_order:
    ``base``, ``muscle_field``, ``tissue_field``, or ``gravity_drape``."""
    if slider_id in ("body.build.chest_width", "body.chest.broadness"):
        return "base"
    if slider_id in ("body.belly.protrusion", "body.belly.pot"):
        return "gravity_drape"
    if slider_id in (
        "body.build.tissue_strongman",
        "body.tissue.level",
        "body.chubby",
        "body.tissue.mass_smooth",
    ) or group.startswith("body/tissue"):
        return "tissue_field"
    return "muscle_field"


def _sstep(x: np.ndarray, a: float, b: float) -> np.ndarray:
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def enforce_circumferential_wrap(
    base: BasePackage,
    tissue_inc: np.ndarray,
    derived: dict[str, float],
    *,
    floor_ratio: float = 0.40,
) -> np.ndarray:
    """Enforce ``wrap.factor.{chest, waist}`` side-sector radial gain floors on
    the tissue increment before fold repair (MUSCLE_TISSUE_MODEL.md §4)."""
    if (
        base.torso_h is None
        or base.torso_theta is None
        or base.torso_axis_xy is None
        or base.torso_mask is None
    ):
        return tissue_inc

    h = base.torso_h
    th = base.torso_theta
    torso = base.torso_mask
    er_x = np.sin(th)
    er_y = np.cos(th)
    out = tissue_inc.copy()

    bands = (
        ("waist", "abdomen", 0.44, 0.70),
        ("chest", "chest", 0.70, 0.94),
    )
    boost_total = np.zeros_like(out)
    any_boost = False

    for band_name, front_reg, h_lo, h_hi in bands:
        front_t = float(derived.get(f"tissue.{front_reg}", 0.0))
        if front_t < 0.05:
            continue
        wrap_factor = float(derived.get(f"wrap.factor.{band_name}", 0.35))
        in_band = torso & (h >= h_lo) & (h < h_hi)
        front_sec = in_band & (np.abs(th) <= 0.65)
        side_sec = in_band & (np.abs(th) >= 0.95) & (np.abs(th) <= 2.05)
        if front_sec.sum() < 8 or side_sec.sum() < 8:
            continue

        dr = out[:, 0] * er_x + out[:, 1] * er_y
        dr_front = float(np.maximum(dr[front_sec], 0.0).mean())
        if dr_front <= 1e-5:
            continue
        dr_side = float(np.maximum(dr[side_sec], 0.0).mean())

        # Side-sector radial gain floor rises monotonically with wrap.factor.<band>
        # and enforces floor_ratio (0.40) whenever front >= 0.30.
        req_ratio = wrap_factor * 0.55
        if front_t >= 0.30:
            req_ratio = max(req_ratio, floor_ratio)
        target_side = dr_front * req_ratio
        if dr_side < target_side:
            deficit = target_side - dr_side
            h_bell = _sstep(h, h_lo - 0.08, h_lo + 0.05) * (1.0 - _sstep(h, h_hi - 0.05, h_hi + 0.08))
            th_abs = np.abs(th)
            th_bell = _sstep(th_abs, 0.65, 1.15) * (1.0 - _sstep(th_abs, 1.85, 2.35))
            w_flank = np.where(torso, h_bell * th_bell, 0.0)
            boost_total[:, 0] += deficit * w_flank * er_x
            boost_total[:, 1] += deficit * w_flank * er_y
            any_boost = True

    if any_boost and base.body_edges is not None:
        body_mask = np.zeros(base.n_verts, dtype=bool)
        body_mask[:base.body_end] = True
        boost_total = lap_smooth_edges(boost_total, base.body_edges, body_mask, iters=4)
        out = out + boost_total
    return out


@dataclass
class BodyCompositionResult:
    positions: np.ndarray
    applied: list[str]
    unapplied: list[str]
    stage_order_used: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def compose_body_fields(
    base: BasePackage,
    effective_sliders: dict[str, float],
    derived: dict[str, float],
    slider_registry: Any,
    workspace_root: str | Path,
    *,
    field_order: tuple[str, ...] | list[str] = DEFAULT_FIELD_ORDER,
    tissue_profile: dict[str, float] | None = None,
    wrap_floor_ratio: float = 0.40,
    belly_variant: str | None = None,
    instance_loader: Any = None,
) -> BodyCompositionResult:
    """Evaluate body morphs and coupling substrates in staged ``field_order``:
    ``base -> muscle_field -> tissue_field -> gravity_drape``."""
    ref_prof = tissue_profile or DEFAULT_TISSUE_PROFILE

    # Smooth per-vertex distribution.muscle.* and tissue.* / distribution.tissue.* maps
    if base.macro_weights is not None:
        m_vec = np.array(
            [float(derived.get(f"distribution.muscle.{m}", 1.0)) for m in base.macro_names],
            dtype=np.float64,
        )
        mfac = base.macro_weights @ m_vec
        t_macro_vec = np.array(
            [float(derived.get(f"distribution.tissue.{m}", 1.0)) for m in base.macro_names],
            dtype=np.float64,
        )
        tfac_macro = base.macro_weights @ t_macro_vec
    else:
        mfac = np.ones(base.n_verts, dtype=np.float64)
        tfac_macro = np.ones(base.n_verts, dtype=np.float64)

    t_level = float(derived.get("tissue.level", 0.0))
    if t_level > 1e-12 and base.region_weights is not None:
        r_vec = np.array(
            [
                float(derived.get(f"tissue.{r}", t_level * ref_prof.get(r, 0.5)))
                / max(t_level * ref_prof.get(r, 0.5), 1e-12)
                for r in base.region_names
            ],
            dtype=np.float64,
        )
        rfac = base.region_weights @ r_vec
    else:
        rfac = tfac_macro.copy()

    # Keep non-body HM08 helper vertices (13380..n_verts) at uniform unit scale so
    # helper shells never develop step discontinuities across regional boundaries.
    if base.body_end < base.n_verts:
        mfac = mfac.copy()
        rfac = rfac.copy()
        mfac[base.body_end:] = 1.0
        rfac[base.body_end:] = 1.0

    # Partition active body sliders by stage vs unapplied
    stage_instances: dict[str, list[tuple[str, float, InstanceField]]] = {
        s: [] for s in field_order
    }
    applied_set: set[str] = set()
    unapplied_candidates: list[str] = []
    instance_warnings: list[str] = []

    for sid in sorted(effective_sliders):
        if sid.startswith("head."):
            continue
        val = float(effective_sliders[sid])
        if abs(val) < 1e-12:
            continue
        rec = slider_registry.find(sid)
        inst = (rec.instances or {}).get(base.id) if rec else None
        if inst is not None:
            st = classify_body_slider_stage(sid, rec.group if rec else "")
            if st not in stage_instances:
                st = field_order[-1]
            variant = belly_variant if sid == "body.belly.protrusion" else None
            loader = instance_loader or load_instance
            fld = loader(
                sid, inst, base.id, base.n_verts, workspace_root,
                variant=variant, source_verts=base.source_n_verts,
            )
            applied_val, cap_warning = fld.clamp(val)
            if cap_warning is not None:
                instance_warnings.append(cap_warning)
            stage_instances[st].append((sid, applied_val, fld))
            applied_set.add(sid)
        else:
            unapplied_candidates.append(sid)

    has_explicit_muscle_core = any(
        sid in applied_set for sid in ("body.build.muscle", "body.build.bara_strongman")
    )
    has_explicit_whole_tissue = any(
        sid in applied_set
        for sid in ("body.build.tissue_strongman", "body.build.bara_strongman")
    )

    total_delta = np.zeros_like(base.positions, dtype=np.float64)
    body_Moved = False
    chest_mf = float(derived.get("distribution.muscle.chest", 1.0))

    for stage in field_order:
        stage_inc: np.ndarray | None = None

        if stage == "base":
            for sid, val, fld in stage_instances.get("base", ()):
                if stage_inc is None:
                    stage_inc = np.zeros((base.n_verts, 3), dtype=np.float64)
                fld.accumulate_into(stage_inc, val, scale=chest_mf)

        elif stage == "muscle_field":
            for sid, val, fld in stage_instances.get("muscle_field", ()):
                if stage_inc is None:
                    stage_inc = np.zeros((base.n_verts, 3), dtype=np.float64)
                fld.accumulate_into(stage_inc, val, per_vertex_scale=mfac)
            # Activate summary body.muscle substrate when no explicit muscle-core morph is set
            raw_m = float(effective_sliders.get("body.muscle", 0.0))
            if abs(raw_m) >= 1e-12 and not has_explicit_muscle_core and base.muscle_substrate is not None:
                term = (raw_m * base.muscle_substrate) * mfac[:, None]
                if stage_inc is None:
                    stage_inc = term
                else:
                    stage_inc += term
                applied_set.add("body.muscle")

        elif stage == "tissue_field":
            for sid, val, fld in stage_instances.get("tissue_field", ()):
                if stage_inc is None:
                    stage_inc = np.zeros((base.n_verts, 3), dtype=np.float64)
                fld.accumulate_into(stage_inc, val, per_vertex_scale=rfac)
            # Activate regional tissue substrate when tissue.level > 0 and no explicit whole-body tissue morph overrides it
            if (
                t_level > 1e-12
                and not has_explicit_whole_tissue
                and base.tissue_lin is not None
                and base.tissue_sag is not None
            ):
                d_sub = (t_level * base.tissue_lin + (t_level ** 2) * base.tissue_sag) * rfac[:, None]
                if "body.belly.protrusion" in applied_set and base.region_weights is not None:
                    belly_w = min(1.0, abs(float(effective_sliders.get("body.belly.protrusion", 0.0))))
                    ab_idx = base.region_names.index("abdomen")
                    d_sub *= (1.0 - belly_w * base.region_weights[:, ab_idx])[:, None]
                if stage_inc is None:
                    stage_inc = d_sub
                else:
                    stage_inc += d_sub
                for driver_sid in ("body.tissue.level", "body.chubby", "body.tissue.mass_smooth", "body.belly.pot"):
                    if abs(float(effective_sliders.get(driver_sid, 0.0))) >= 1e-12:
                        applied_set.add(driver_sid)
            if stage_inc is not None and np.any(stage_inc):
                stage_inc = enforce_circumferential_wrap(
                    base, stage_inc, derived, floor_ratio=wrap_floor_ratio
                )

        elif stage == "gravity_drape":
            core_share = float(derived.get("power_belly.core_share", 0.0))
            drape_share = float(derived.get("power_belly.drape_share", 1.0))
            tilt_deg = float(derived.get("power_belly.tilt_deg", 0.0))

            for sid, val, fld in stage_instances.get("gravity_drape", ()):
                if sid == "body.belly.protrusion":
                    d_drape = fld.at(val)
                    if (abs(core_share) > 1e-12 or abs(tilt_deg) > 1e-12) and fld.sag is not None:
                        # Route belly between pendant v5.1 fat-drape (drape_share) and firm
                        # built-core wall + high-dome support (core_share) + pelvic posture tilt.
                        w_base = min(val, 1.0)
                        sag_term = (w_base ** fld.gamma) * fld.sag if w_base > 0.0 else 0.0
                        extra_hyper = d_drape - (w_base * fld.linear + sag_term)
                        d_core = w_base * fld.linear + 0.20 * sag_term + extra_hyper
                        if base.torso_h is not None and base.torso_theta is not None and base.torso_mask is not None:
                            ab_dome = (
                                np.where(base.torso_mask, 1.0, 0.0)
                                * _sstep(base.torso_h, 0.34, 0.52)
                                * (1.0 - _sstep(base.torso_h, 0.62, 0.78))
                                * (1.0 - _sstep(np.abs(base.torso_theta), 0.55, 1.35))
                            )
                            d_core[:, 1] += 0.014 * val * ab_dome
                            d_core[:, 2] += 0.016 * abs(val) * ab_dome
                        routed = drape_share * d_drape + core_share * d_core
                        if base.posture_tilt is not None and abs(tilt_deg) > 1e-12:
                            routed += (tilt_deg * abs(val)) * base.posture_tilt
                        term = routed * rfac[:, None]
                    else:
                        # At muscle == 0 (core_share == 0, tilt_deg == 0) and dist == 0 (rfac == 1),
                        # degenerates bit-for-bit to pure fld.at(val).
                        if np.allclose(rfac, 1.0, atol=1e-12):
                            term = d_drape
                        else:
                            term = d_drape * rfac[:, None]
                else:
                    term = fld.at(val) * rfac[:, None]
                if stage_inc is None:
                    stage_inc = term
                else:
                    stage_inc += term

            # If power_belly is active via body.belly.pot without body.belly.protrusion,
            # apply the power_belly core lift + posture tilt increment onto the abdomen.
            if (
                "body.belly.protrusion" not in applied_set
                and abs(float(effective_sliders.get("body.belly.pot", 0.0))) >= 1e-12
                and (abs(core_share) > 1e-12 or abs(tilt_deg) > 1e-12)
                and base.posture_tilt is not None
            ):
                pot_w = float(effective_sliders["body.belly.pot"])
                term = (tilt_deg * abs(pot_w)) * base.posture_tilt
                if stage_inc is None:
                    stage_inc = term
                else:
                    stage_inc += term
                applied_set.add("body.belly.pot")

        if stage_inc is not None and np.any(stage_inc):
            body_Moved = True
            if base.body_end == base.n_verts or not np.any(stage_inc[base.body_end:]):
                stage_inc = repair_inc(
                    base.positions,
                    total_delta,
                    stage_inc,
                    base.triangles,
                    face_mask=base.body_face_mask,
                    edges=base.body_edges,
                )
            else:
                stage_inc = repair_inc(
                    base.positions,
                    total_delta,
                    stage_inc,
                    base.triangles,
                )
            total_delta += stage_inc

    # Mark body.distribution as applied whenever it steered active body geometry
    dist_val = float(effective_sliders.get("body.distribution", 0.0))
    if abs(dist_val) >= 1e-12 and body_Moved and base.macro_weights is not None:
        applied_set.add("body.distribution")

    applied = sorted(applied_set)
    unapplied = sorted(sid for sid in unapplied_candidates if sid not in applied_set)
    return BodyCompositionResult(
        positions=base.positions + total_delta,
        applied=applied,
        unapplied=unapplied,
        stage_order_used=list(field_order),
        warnings=instance_warnings,
    )


# ---------------------------------------------------------------------------
# Layered Head Surface-Field Composition & Part Re-Seating (Reqs 5, 6, 7, 8)
# ---------------------------------------------------------------------------

def _get_head_bindings(head_base: BasePackage) -> dict[str, Any]:
    cached = _HEAD_BINDING_CACHE.get(head_base.id)
    if cached is not None:
        return cached

    th_pos = head_base.meshes["TissueHead"].positions
    jw_pos = head_base.meshes["Jaw"].positions
    gt = head_base.vertex_groups["TissueHead"]
    gj = head_base.vertex_groups["Jaw"]

    # Inner orbital rim vertices for left & right eye assemblies
    eye_l_c = head_base.meshes["Eyeball_L"].positions.mean(axis=0)
    eye_r_c = head_base.meshes["Eyeball_R"].positions.mean(axis=0)
    sock_l = gt["EyeSocketL"]
    sock_r = gt["EyeSocketR"]
    rim_l = sock_l[np.linalg.norm(th_pos[sock_l] - eye_l_c, axis=1) < 0.085]
    rim_r = sock_r[np.linalg.norm(th_pos[sock_r] - eye_r_c, axis=1) < 0.085]
    if len(rim_l) < 8:
        rim_l = sock_l
    if len(rim_r) < 8:
        rim_r = sock_r

    # Cranial attachment anchors for Ear_L and Ear_R
    cran_idx = gt["Cranium"]
    eb_l_c = head_base.meshes["Ear_L"].positions[head_base.vertex_groups["Ear_L"]["EarBase_L"]].mean(axis=0)
    eb_r_c = head_base.meshes["Ear_R"].positions[head_base.vertex_groups["Ear_R"]["EarBase_R"]].mean(axis=0)
    ear_anc_l = cran_idx[np.argsort(np.linalg.norm(th_pos[cran_idx] - eb_l_c, axis=1))[:16]]
    ear_anc_r = cran_idx[np.argsort(np.linalg.norm(th_pos[cran_idx] - eb_r_c, axis=1))[:16]]

    # Maxillary arch vertices for TeethUpper & mandibular arch vertices for TeethLower/Tongue
    tu_pos = head_base.meshes["TeethUpper"].positions
    tl_pos = head_base.meshes["TeethLower"].positions
    muz_idx = gt["Muzzle"]
    maxilla_anc = muz_idx[(th_pos[muz_idx, 2] < -0.08) & (th_pos[muz_idx, 1] > 0.02)]
    if len(maxilla_anc) < 12:
        maxilla_anc = gt["LipCage"]
    mand_anc = gj["Chin"]
    if len(mand_anc) < 12:
        mand_anc = gj["LipCage"]

    # Submental throat anchor on Jaw
    thr_c = head_base.meshes["Throat"].positions.mean(axis=0)
    throat_anc = np.argsort(np.linalg.norm(jw_pos - thr_c, axis=1))[:16]

    bindings = {
        "eye_l_c": eye_l_c,
        "eye_r_c": eye_r_c,
        "rim_l": rim_l,
        "rim_r": rim_r,
        "ear_anc_l": ear_anc_l,
        "ear_anc_r": ear_anc_r,
        "nose_grp": gt["NoseLeather"],
        "maxilla_anc": maxilla_anc,
        "mand_anc": mand_anc,
        "tu_center": tu_pos.mean(axis=0),
        "tl_center": tl_pos.mean(axis=0),
        "throat_anc": throat_anc,
    }
    _HEAD_BINDING_CACHE[head_base.id] = bindings
    return bindings


def _eye_socket_params(
    rest_rim: np.ndarray,
    def_rim: np.ndarray,
) -> tuple[float, np.ndarray, np.ndarray]:
    c0 = rest_rim.mean(axis=0)
    c1 = def_rim.mean(axis=0)
    dc = c1 - c0
    r0 = float(np.linalg.norm(rest_rim - c0, axis=1).mean())
    r1 = float(np.linalg.norm(def_rim - c1, axis=1).mean())
    scale = float(np.clip(r1 / max(r0, 1e-9), 0.55, 1.65))

    # 2D horizontal (X, Y) Procrustes yaw rotation for orbital convergence
    A = (rest_rim[:, :2] - c0[:2])
    B = (def_rim[:, :2] - c1[:2])
    H = A.T @ B
    u, _, vt = np.linalg.svd(H)
    R2 = vt.T @ u.T
    if np.linalg.det(R2) < 0:
        vt[-1, :] *= -1.0
        R2 = vt.T @ u.T
    R3 = np.eye(3, dtype=np.float64)
    R3[:2, :2] = R2
    return scale, R3, dc


def _eye_socket_transform(
    rest_rim: np.ndarray,
    def_rim: np.ndarray,
    eye_center: np.ndarray,
    part_pos: np.ndarray,
) -> np.ndarray:
    scale, R3, dc = _eye_socket_params(rest_rim, def_rim)
    rel = part_pos - eye_center
    return (rel * scale) @ R3.T + eye_center + dc


def _arch_box_transform(
    rest_anc: np.ndarray,
    def_anc: np.ndarray,
    part_pos: np.ndarray,
) -> np.ndarray:
    """Smooth axis-aligned arch tracking so TeethUpper, TeethLower, Tongue, and
    NoseLeather scale and translate cleanly inside the rostrum / jaw without
    crossing the oral lip seal."""
    c0 = rest_anc.mean(axis=0)
    c1 = def_anc.mean(axis=0)
    span0 = np.maximum(np.std(rest_anc, axis=0), 1e-4)
    span1 = np.maximum(np.std(def_anc, axis=0), 1e-4)
    scale = np.clip(span1 / span0, 0.60, 1.60)
    return (part_pos - c0) * scale[None, :] + c1


@dataclass
class HeadCompositionResult:
    meshes: dict[str, np.ndarray]          # mesh_name -> deformed float64 positions
    applied: list[str]
    unapplied: list[str]
    flips_surface: int
    flips_all: int
    min_surface_dot: float
    base_degenerate_faces: int
    degenerate_faces: int
    new_degenerate_faces: int


def compose_head_fields(
    head_base: BasePackage,
    head_slider_values: dict[str, float],
    slider_registry: Any,
    workspace_root: str | Path,
) -> HeadCompositionResult:
    """Compose bone -> muscle -> tissue head slider fields on ``base-head-v5``,
    propagate forward thickness offsets, re-seat eyes/teeth/parts, and run
    float64 fold repair."""
    applied: list[str] = []
    unapplied: list[str] = []

    by_layer: dict[str, list[tuple[float, HeadInstanceField]]] = {
        "bone": [],
        "muscle": [],
        "tissue": [],
    }

    for sid in sorted(head_slider_values):
        val = float(head_slider_values[sid])
        if abs(val) < 1e-12:
            continue
        rec = slider_registry.find(sid)
        inst = (rec.instances or {}).get(head_base.id) if rec else None
        if inst is None:
            unapplied.append(sid)
            continue
        hfld = load_head_instance(sid, inst, head_base, workspace_root)
        by_layer[hfld.layer].append((hfld.weight_for(val), hfld))
        applied.append(sid)

    # Fast path when no head sliders are active: exact rest meshes (0.0 m parity)
    if not applied:
        rest_meshes = {name: mp.positions.copy() for name, mp in head_base.meshes.items()}
        rest_degen = sum(
            get_rest_mesh_metrics(mp.positions, mp.triangles)["degen_count"]
            for mp in head_base.meshes.values()
        )
        return HeadCompositionResult(
            meshes=rest_meshes,
            applied=[],
            unapplied=unapplied,
            flips_surface=0,
            flips_all=0,
            min_surface_dot=1.0,
            base_degenerate_faces=rest_degen,
            degenerate_faces=rest_degen,
            new_degenerate_faces=0,
        )

    sk_rest = head_base.meshes["Skull"].positions
    mu_rest = head_base.meshes["Muscles"].positions
    skm_rest = head_base.meshes["SkullMandible"].positions
    th_rest = head_base.meshes["TissueHead"].positions
    jw_rest = head_base.meshes["Jaw"].positions
    el_rest = head_base.meshes["Ear_L"].positions
    er_rest = head_base.meshes["Ear_R"].positions

    # Stage 1: Bone layer
    d_sk = np.zeros_like(sk_rest)
    d_mu_bone = np.zeros_like(mu_rest)
    d_skm = np.zeros_like(skm_rest)
    d_th_bone_res = np.zeros_like(th_rest)
    d_jw_bone_res = np.zeros_like(jw_rest)
    d_el = np.zeros_like(el_rest)
    d_er = np.zeros_like(er_rest)
    for w, hfld in by_layer["bone"]:
        md = hfld.mesh_deltas
        if "Skull" in md:
            d_sk += w * md["Skull"]
        if "Muscles" in md:
            d_mu_bone += w * md["Muscles"]
        if "SkullMandible" in md:
            d_skm += w * md["SkullMandible"]
        if "TissueHead" in md:
            d_th_bone_res += w * md["TissueHead"]
        if "Jaw" in md:
            d_jw_bone_res += w * md["Jaw"]
        if "Ear_L" in md:
            d_el += w * md["Ear_L"]
        if "Ear_R" in md:
            d_er += w * md["Ear_R"]

    # Stage 2: Muscle layer
    d_mu_own = np.zeros_like(mu_rest)
    d_th_muscle = np.zeros_like(th_rest)
    for w, hfld in by_layer["muscle"]:
        md = hfld.mesh_deltas
        if "Muscles" in md:
            d_mu_own += w * md["Muscles"]
        if "TissueHead" in md:
            d_th_muscle += w * md["TissueHead"]

    # Stage 3: Forward reconstruction (Skull/Muscles -> TissueHead, SkullMandible -> Jaw) + Tissue layer
    sk_pos = sk_rest + d_sk
    mu_pos = mu_rest + d_mu_bone + d_mu_own
    skm_pos = skm_rest + d_skm

    sk_vid = head_base.layer_maps["skull_to_tissue_vid"]
    mu_vid = head_base.layer_maps["muscles_to_tissue_vid"]
    n_th = len(th_rest)
    sk_target = sk_pos + head_base.layer_maps["skull_to_tissue_offset"]
    mu_target = mu_pos + head_base.layer_maps["muscles_to_tissue_offset"]
    cnt = (
        np.bincount(sk_vid, minlength=n_th)
        + np.bincount(mu_vid, minlength=n_th)
    ).astype(np.float64)
    acc = np.column_stack([
        np.bincount(sk_vid, weights=sk_target[:, c], minlength=n_th)
        + np.bincount(mu_vid, weights=mu_target[:, c], minlength=n_th)
        for c in range(3)
    ])
    th_bone_muscle = (acc / cnt[:, None]) + d_th_bone_res + d_th_muscle

    d_th_tissue = np.zeros_like(th_rest)
    d_jw_tissue = np.zeros_like(jw_rest)
    for w, hfld in by_layer["tissue"]:
        md = hfld.mesh_deltas
        if "TissueHead" in md:
            d_th_tissue += w * md["TissueHead"]
        if "Jaw" in md:
            d_jw_tissue += w * md["Jaw"]

    # Fold-safe staged increments on TissueHead, Jaw, Skull, Muscles, SkullMandible, Ears
    th_total_inc = (th_bone_muscle - th_rest) + d_th_tissue
    th_repaired_inc = repair_inc(
        th_rest,
        None,
        th_total_inc,
        head_base.meshes["TissueHead"].triangles,
        edges=head_base.meshes["TissueHead"].edges,
    )
    th_pos = th_rest + th_repaired_inc

    # Keep Skull & Muscles clean if extreme multi-slider stacking needed repair
    sk_pos = repair_inc(
        sk_rest,
        None,
        d_sk,
        head_base.meshes["Skull"].triangles,
        edges=head_base.meshes["Skull"].edges,
    ) + sk_rest
    mu_pos = repair_inc(
        mu_rest,
        None,
        d_mu_bone + d_mu_own,
        head_base.meshes["Muscles"].triangles,
        edges=head_base.meshes["Muscles"].edges,
    ) + mu_rest

    jw_total_inc = (skm_pos + head_base.layer_maps["mandible_to_jaw_offset"] - jw_rest) + d_jw_bone_res + d_jw_tissue
    jw_repaired_inc = repair_inc(
        jw_rest,
        None,
        jw_total_inc,
        head_base.meshes["Jaw"].triangles,
        edges=head_base.meshes["Jaw"].edges,
    )
    jw_pos = jw_rest + jw_repaired_inc
    skm_pos = skm_rest + repair_inc(
        skm_rest,
        None,
        d_skm,
        head_base.meshes["SkullMandible"].triangles,
        edges=head_base.meshes["SkullMandible"].edges,
    )

    # Analytical Part Re-Seating (eyes, lids, nose, teeth, tongue, throat, ears)
    bind = _get_head_bindings(head_base)
    cran_shift_l = th_pos[bind["ear_anc_l"]].mean(axis=0) - th_rest[bind["ear_anc_l"]].mean(axis=0)
    cran_shift_r = th_pos[bind["ear_anc_r"]].mean(axis=0) - th_rest[bind["ear_anc_r"]].mean(axis=0)
    el_pos = el_rest + repair_inc(
        el_rest, None, d_el, head_base.meshes["Ear_L"].triangles, edges=head_base.meshes["Ear_L"].edges
    ) + cran_shift_l
    er_pos = er_rest + repair_inc(
        er_rest, None, d_er, head_base.meshes["Ear_R"].triangles, edges=head_base.meshes["Ear_R"].edges
    ) + cran_shift_r

    deformed: dict[str, np.ndarray] = {
        "TissueHead": th_pos,
        "Jaw": jw_pos,
        "Ear_L": el_pos,
        "Ear_R": er_pos,
        "Skull": sk_pos,
        "Muscles": mu_pos,
        "SkullMandible": skm_pos,
    }

    # Left & Right Eye Assemblies
    scale_l, R3_l, dc_l = _eye_socket_params(th_rest[bind["rim_l"]], th_pos[bind["rim_l"]])
    scale_r, R3_r, dc_r = _eye_socket_params(th_rest[bind["rim_r"]], th_pos[bind["rim_r"]])
    eye_c_l = bind["eye_l_c"]
    eye_c_r = bind["eye_r_c"]
    for mname in ("Eyeball_L", "Iris_L", "Pupil_L", "Eyelid_L", "LidMargin_L"):
        deformed[mname] = ((head_base.meshes[mname].positions - eye_c_l) * scale_l) @ R3_l.T + eye_c_l + dc_l
    for mname in ("Eyeball_R", "Iris_R", "Pupil_R", "Eyelid_R", "LidMargin_R"):
        deformed[mname] = ((head_base.meshes[mname].positions - eye_c_r) * scale_r) @ R3_r.T + eye_c_r + dc_r

    # NoseLeather, TeethUpper, TeethLower, Tongue, Throat, NeckSocket
    deformed["NoseLeather"] = _arch_box_transform(
        th_rest[bind["nose_grp"]],
        th_pos[bind["nose_grp"]],
        head_base.meshes["NoseLeather"].positions,
    )
    deformed["TeethUpper"] = _arch_box_transform(
        th_rest[bind["maxilla_anc"]],
        th_pos[bind["maxilla_anc"]],
        head_base.meshes["TeethUpper"].positions,
    )
    deformed["TeethLower"] = _arch_box_transform(
        jw_rest[bind["mand_anc"]],
        jw_pos[bind["mand_anc"]],
        head_base.meshes["TeethLower"].positions,
    )
    deformed["Tongue"] = _arch_box_transform(
        jw_rest[bind["mand_anc"]],
        jw_pos[bind["mand_anc"]],
        head_base.meshes["Tongue"].positions,
    )
    throat_shift = jw_pos[bind["throat_anc"]].mean(axis=0) - jw_rest[bind["throat_anc"]].mean(axis=0)
    deformed["Throat"] = head_base.meshes["Throat"].positions + throat_shift
    deformed["NeckSocket"] = head_base.meshes["NeckSocket"].positions.copy()
    deformed["NeckSocketDisc"] = head_base.meshes["NeckSocketDisc"].positions.copy()

    # Audit fold gate & degenerate triangles across head meshes
    flips_surface = 0
    flips_all = 0
    min_surface_dot = 1.0
    base_degen_total = 0
    def_degen_total = 0
    new_degen = 0
    for mname, mp in head_base.meshes.items():
        rest_m = get_rest_mesh_metrics(mp.positions, mp.triangles)
        base_degen_total += rest_m["degen_count"]
        # Rigidly / positively scaled part meshes (eyes, teeth, tongue, throat, neck socket)
        # preserve orientation (det > 0) and rest triangle rank by construction.
        if mp.role == "part":
            def_degen_total += rest_m["degen_count"]
            continue
        dpos = deformed[mname]
        topo = _get_repair_topo(mp.positions, mp.triangles, None, mp.edges)
        cx, cy, cz, dot_raw = _tri_cross_dot_soa(
            dpos, topo["t0"], topo["t1"], topo["t2"], topo["bn0"], topo["bn1"], topo["bn2"]
        )
        mag = np.sqrt(cx * cx + cy * cy + cz * cz)
        d_mask = ~np.isfinite(mag) | (mag <= 1e-12)
        dots = np.divide(dot_raw, mag, out=np.zeros_like(dot_raw), where=mag > 0.0)
        f_cnt = int((dots < 0.0).sum())
        flips_all += f_cnt
        if mp.role == "surface":
            flips_surface += f_cnt
            if len(dots):
                min_surface_dot = min(min_surface_dot, float(dots.min()))
        def_degen_total += int(d_mask.sum())
        new_degen += int((d_mask & ~rest_m["degen_mask"]).sum())

    return HeadCompositionResult(
        meshes=deformed,
        applied=applied,
        unapplied=unapplied,
        flips_surface=flips_surface,
        flips_all=flips_all,
        min_surface_dot=min_surface_dot,
        base_degenerate_faces=base_degen_total,
        degenerate_faces=def_degen_total,
        new_degenerate_faces=new_degen,
    )


# ---------------------------------------------------------------------------
# Single-Node & Multi-Node GLB Export (Requirement 8)
# ---------------------------------------------------------------------------

def _validate_and_prepare_mesh(
    name: str,
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    coord_mode: str = "frame1",
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    source_positions, source_triangles = _validate_mesh_arrays(
        positions,
        triangles,
        prefix=f"write_glb ({name}): ",
        require_non_empty=True,
        require_integer_indices=True,
    )
    if coord_mode == "frame1":
        # Convert Frame-1 [x, depth, height] -> glTF [x, height(+Y), depth(+Z)]
        # WITHOUT reversing triangle indices (restores outward right-handed winding).
        converted = export_positions(source_positions)
    elif coord_mode == "blender_zup":
        # Convert Blender Z-up [+X left, +Y forward, +Z up] -> glTF [-X, +Z(+Y), +Y(+Z)]
        # (proper rotation det = +1, preserves outward right-handed winding & +Z forward).
        converted = export_head_positions(source_positions)
    else:
        converted = source_positions
    pos = np.ascontiguousarray(converted, dtype=np.float32)
    idx = np.ascontiguousarray(source_triangles, dtype=np.uint32)
    # A non-finite vertex would serialise as an invalid NaN/Infinity
    # token in the glTF JSON chunk (accessor min/max) — refuse the
    # export instead of writing a file no strict parser accepts.
    if not np.isfinite(pos).all():
        raise GeometryError(
            f"write_glb ({name}): vertex positions contain non-finite values (NaN or infinity) — "
            "refusing to write an invalid GLB"
        )
    n_v = len(pos)
    i0, i1, i2 = idx[:, 0], idx[:, 1], idx[:, 2]
    v0 = pos[i0]
    fn = _cross3(pos[i1] - v0, pos[i2] - v0)
    if not np.isfinite(fn).all():
        raise GeometryError(f"write_glb ({name}): computed normals contain non-finite values")
    vn = np.empty((n_v, 3), dtype=np.float64)
    for c in range(3):
        nc = fn[:, c]
        vn[:, c] = (
            np.bincount(i0, weights=nc, minlength=n_v)
            + np.bincount(i1, weights=nc, minlength=n_v)
            + np.bincount(i2, weights=nc, minlength=n_v)
        )
    vn = _unit_rows(vn).astype(np.float32)
    return pos, vn, idx


def write_glb(
    path: str | Path,
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    head_meshes: dict[str, tuple[np.ndarray, np.ndarray]] | None = None,
    head_mount: dict[str, Any] | None = None,
    morph_targets: list[tuple[str, np.ndarray]] | dict[str, np.ndarray] | None = None,
    morph_weights: list[float] | None = None,
) -> Path:
    """Write a valid glTF 2.0 binary ``.glb``.

    When ``head_meshes`` is omitted, writes the single-node ``body`` GLB
    expected by legacy callers. When ``head_meshes`` is provided (mapping
    ``mesh_name -> (positions, triangles)``), writes a multi-node GLB
    containing ``body`` plus ``head_root`` parenting all head surface, part,
    and optional anatomy nodes (``Skull``, ``Muscles``, ``SkullMandible``).

    When ``morph_targets`` is provided (sequence of ``(name, delta_positions)``
    or dict mapping ``name -> delta_positions`` in stored Frame-1 axes), writes
    standard ``bufferView`` float32 ``POSITION`` morph target accessors into
    ``primitives[0].targets``, sets ``mesh.weights``, and records
    ``mesh.extras.targetNames``. Solver residue ``<= 1e-7 m`` is zeroed before
    casting to float32 so HTTP compression shrinks empty regions.
    """

    def pad4(b: bytes) -> bytes:
        return b + b"\x00" * (-len(b) % 4)

    bin_parts: list[bytes] = []
    views: list[dict] = []
    accessors: list[dict] = []
    meshes: list[dict] = []
    nodes: list[dict] = []
    scene_roots: list[int] = []
    offset = 0

    def append_mesh_primitive(
        name: str,
        p_arr: np.ndarray,
        t_arr: np.ndarray,
        *,
        coord_mode: str = "frame1",
        prim_morph_targets: list[tuple[str, np.ndarray]] | None = None,
        prim_morph_weights: list[float] | None = None,
    ) -> int:
        nonlocal offset
        pos, vn, idx = _validate_and_prepare_mesh(name, p_arr, t_arr, coord_mode=coord_mode)
        bv_indices: list[int] = []
        for arr, target in ((pos, 34962), (vn, 34962), (idx, 34963)):
            bbytes = arr.tobytes()
            raw = pad4(bbytes)
            bv_indices.append(len(views))
            views.append({
                "buffer": 0,
                "byteOffset": offset,
                "byteLength": len(bbytes),
                "target": target,
            })
            bin_parts.append(raw)
            offset += len(raw)

        acc_pos = len(accessors)
        accessors.append({
            "bufferView": bv_indices[0],
            "componentType": 5126,
            "count": len(pos),
            "type": "VEC3",
            "min": pos.min(axis=0).tolist(),
            "max": pos.max(axis=0).tolist(),
        })
        acc_nrm = len(accessors)
        accessors.append({
            "bufferView": bv_indices[1],
            "componentType": 5126,
            "count": len(vn),
            "type": "VEC3",
        })
        acc_idx = len(accessors)
        accessors.append({
            "bufferView": bv_indices[2],
            "componentType": 5125,
            "count": int(idx.size),
            "type": "SCALAR",
        })
        prim_obj: dict[str, Any] = {
            "attributes": {"POSITION": acc_pos, "NORMAL": acc_nrm},
            "indices": acc_idx,
            "mode": 4,
            "material": 0,
        }
        mesh_obj: dict[str, Any] = {
            "name": name,
            "primitives": [prim_obj],
        }

        if prim_morph_targets:
            n_v = len(pos)
            target_entries: list[dict[str, int]] = []
            target_names: list[str] = []
            for tname, tdelta in prim_morph_targets:
                d_arr = np.asarray(tdelta, dtype=np.float64)
                if d_arr.shape != (n_v, 3):
                    raise GeometryError(
                        f"write_glb ({name}): morph target {tname!r} shape {d_arr.shape} "
                        f"does not match vertex count {n_v}"
                    )
                if not np.isfinite(d_arr).all():
                    raise GeometryError(
                        f"write_glb ({name}): morph target {tname!r} contains non-finite values"
                    )
                if coord_mode == "frame1":
                    d_conv = export_positions(d_arr)
                elif coord_mode == "blender_zup":
                    d_conv = export_head_positions(d_arr)
                else:
                    d_conv = d_arr
                # Zero solver dust <= 0.1 um before float32 cast for compact HTTP compression.
                d_clean = np.where(np.abs(d_conv) <= RESIDUE_EPS_M, 0.0, d_conv)
                d_f32 = np.ascontiguousarray(d_clean, dtype=np.float32)
                bbytes = d_f32.tobytes()
                raw = pad4(bbytes)
                bv_idx = len(views)
                views.append({
                    "buffer": 0,
                    "byteOffset": offset,
                    "byteLength": len(bbytes),
                    "target": 34962,
                })
                bin_parts.append(raw)
                offset += len(raw)
                acc_t = len(accessors)
                accessors.append({
                    "bufferView": bv_idx,
                    "componentType": 5126,
                    "count": n_v,
                    "type": "VEC3",
                    "min": d_f32.min(axis=0).tolist(),
                    "max": d_f32.max(axis=0).tolist(),
                })
                target_entries.append({"POSITION": acc_t})
                target_names.append(str(tname))
            prim_obj["targets"] = target_entries
            if prim_morph_weights is not None:
                if len(prim_morph_weights) != len(target_entries):
                    raise GeometryError(
                        f"write_glb ({name}): morph_weights length {len(prim_morph_weights)} "
                        f"does not match morph_targets count {len(target_entries)}"
                    )
                mesh_obj["weights"] = [float(w) for w in prim_morph_weights]
            else:
                mesh_obj["weights"] = [0.0] * len(target_entries)
            mesh_obj["extras"] = {"targetNames": target_names}

        mesh_idx = len(meshes)
        meshes.append(mesh_obj)
        return mesh_idx

    norm_targets: list[tuple[str, np.ndarray]] | None = None
    if morph_targets is not None:
        if isinstance(morph_targets, dict):
            norm_targets = list(morph_targets.items())
        else:
            norm_targets = list(morph_targets)

    body_mesh_idx = append_mesh_primitive(
        "body",
        positions,
        triangles,
        coord_mode="frame1",
        prim_morph_targets=norm_targets,
        prim_morph_weights=morph_weights,
    )
    nodes.append({"mesh": body_mesh_idx, "name": "body"})
    scene_roots.append(0)

    if head_meshes:
        head_root_idx = len(nodes)
        head_root_node: dict[str, Any] = {"name": "head_root", "children": []}
        if head_mount:
            if "translation" in head_mount:
                # Convert Frame-1 [x, depth, height] -> glTF [x, height(+Y), depth(+Z)]
                tx, ty_d, tz_h = (float(x) for x in head_mount["translation"])
                head_root_node["translation"] = [tx, tz_h, ty_d]
            if "rotation" in head_mount:
                head_root_node["rotation"] = [float(x) for x in head_mount["rotation"]]
            if "scale" in head_mount:
                head_root_node["scale"] = [float(x) for x in head_mount["scale"]]
        nodes.append(head_root_node)
        scene_roots.append(head_root_idx)

        for mname, (hpos, htris) in head_meshes.items():
            midx = append_mesh_primitive(mname, hpos, htris, coord_mode="blender_zup")
            child_idx = len(nodes)
            nodes.append({"mesh": midx, "name": mname})
            head_root_node["children"].append(child_idx)

    bin_blob = b"".join(bin_parts)
    gltf = {
        "asset": {"version": "2.0", "generator": "AnthroForge core.geometry"},
        "scene": 0,
        "scenes": [{"nodes": scene_roots}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": [{
            "name": "body",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.62, 0.58, 0.55, 1.0],
                "metallicFactor": 0.0,
                "roughnessFactor": 0.85,
            },
            "doubleSided": False,
        }],
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": views,
        "accessors": accessors,
    }
    raw_json = _json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_blob = raw_json + b" " * (-len(raw_json) % 4)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(json_blob) + 8 + len(bin_blob)))
        fh.write(struct.pack("<I4s", len(json_blob), b"JSON"))
        fh.write(json_blob)
        fh.write(struct.pack("<I4s", len(bin_blob), b"BIN\x00"))
        fh.write(bin_blob)
    return path
