"""Geometry layer — staged surface-field composition for bodies and heads,
instance loading, fold repair, and single/multi-node skinned & PBR GLB export.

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

import hashlib
import json as _json
import os
import stat
import struct
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .bases import BasePackage
from .errors import GeometryError
from .glb_io import _pack_glb_prefix, pack_glb

DM_M = 0.1  # .target deltas are decimetres

DEFAULT_FIELD_ORDER: tuple[str, ...] = (
    "bone_cage",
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

# Module-level caches guarded by _CACHE_LOCK to keep builds fast and thread-safe.
_CACHE_LOCK = threading.RLock()
_INSTANCE_CACHE: dict[tuple, tuple[tuple, InstanceField]] = {}
_HEAD_INSTANCE_CACHE: dict[tuple, tuple[tuple[int, int], HeadInstanceField]] = {}
_HEAD_BINDING_CACHE: dict[str, tuple[BasePackage, dict[str, Any]]] = {}
_REST_METRICS_CACHE: dict[tuple[int, int], dict[str, Any]] = {}
_SEAM_SPLIT_CACHE: dict[tuple, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
_HEAD_EXPORT_CACHE: dict[tuple, tuple] = {}
_PRIM_EXPORT_CACHE: dict[tuple, dict] = {}
_REPAIR_TOPO_CACHE: dict[tuple[int, int, int, int], dict[str, Any]] = {}
_MORPH_DELTA_CACHE: dict[int, tuple[np.ndarray, tuple[int, int], bytes, list[float], list[float]]] = {}
_HEAD_GLB_MESH_CACHE: dict[tuple[str, int, int], tuple[np.ndarray, np.ndarray, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]]] = {}
_UV_SPLIT_CACHE: dict[tuple[int, int, int], tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
_UV_SEAM_CACHE: dict[tuple[int, int, int], tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
_HEAD_GLB_PREP_CACHE: dict[
    tuple[int, int, int],
    tuple[
        np.ndarray,
        np.ndarray,
        np.ndarray,
        np.ndarray,
        np.ndarray,
        tuple[list[float], list[float]],
        tuple[list[float], list[float]],
    ],
] = {}
_TANGENT_UV_CACHE: dict[tuple[int, int], dict[str, Any]] = {}
_BONE_CAGE_CACHE: dict[tuple[int, int, float], Any] = {}
_RESOLVED_PATH_CACHE: dict[tuple[str, str], Path] = {}
_MAX_DERIVED_CACHE_ENTRIES = 64


def _freeze_instance_field(fld: InstanceField) -> InstanceField:
    fld._frozen = True
    fld._linear_idx.setflags(write=False)
    fld._linear_val.setflags(write=False)
    if fld._sag_idx is not None:
        fld._sag_idx.setflags(write=False)
    if fld._sag_val is not None:
        fld._sag_val.setflags(write=False)
    for _, _, vi, vv in fld._segments_sparse:
        vi.setflags(write=False)
        vv.setflags(write=False)
    for _, vi, vv in fld._contact_keys_sparse:
        vi.setflags(write=False)
        vv.setflags(write=False)
    if fld._linear_dense is not None:
        fld._linear_dense.setflags(write=False)
    if fld._sag_dense is not None:
        fld._sag_dense.setflags(write=False)
    if fld._segments_dense is not None:
        for _, _, seg_arr in fld._segments_dense:
            seg_arr.setflags(write=False)
    if fld._contact_keys_dense is not None:
        for _, key_arr in fld._contact_keys_dense:
            key_arr.setflags(write=False)
    return fld


def _freeze_head_instance_field(hfld: HeadInstanceField) -> HeadInstanceField:
    for arr in hfld.mesh_deltas.values():
        arr.setflags(write=False)
    return hfld


_MAX_HEAD_MESH_PREP_CACHE_ENTRIES = 512
_HEAD_MESH_PREP_CACHE: OrderedDict[
    tuple[str, tuple[int, ...], tuple[int, ...], tuple[int, ...], bytes],
    tuple[
        np.ndarray,
        np.ndarray,
        np.ndarray,
        np.ndarray,
        np.ndarray,
        tuple[list[float], list[float]],
        tuple[list[float], list[float]],
    ],
] = OrderedDict()
_HEAD_MESH_PREP_ID_CACHE: OrderedDict[
    tuple[str, int, int, int],
    tuple[
        np.ndarray,
        np.ndarray,
        np.ndarray | None,
        tuple[
            np.ndarray,
            np.ndarray,
            np.ndarray,
            np.ndarray,
            np.ndarray,
            tuple[list[float], list[float]],
            tuple[list[float], list[float]],
        ],
    ],
] = OrderedDict()
_HEAD_SKIN_CACHE: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}
_UV_SEAM_SPLIT_CACHE: dict[
    tuple[int, int, int, int], tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]
] = {}
_UV_SEAM_SPLIT_ID_CACHE: dict[tuple[int, int, int, int], tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
_SKIN_SEAM_CACHE: dict[tuple[int, int, int], tuple[np.ndarray, np.ndarray]] = {}
_MORPH_TARGET_CACHE: dict[
    tuple[int, int], tuple[np.ndarray, bytes, list[float], list[float]]
] = {}


def clear_geometry_caches() -> None:
    """Clear all geometry caches (primarily for tests)."""
    with _CACHE_LOCK:
        _INSTANCE_CACHE.clear()
        _HEAD_INSTANCE_CACHE.clear()
        _HEAD_BINDING_CACHE.clear()
        _HEAD_MESH_PREP_ID_CACHE.clear()
        _HEAD_MESH_PREP_CACHE.clear()
        _HEAD_SKIN_CACHE.clear()
        _UV_SEAM_SPLIT_CACHE.clear()
        _UV_SEAM_SPLIT_ID_CACHE.clear()
        _TANGENT_UV_CACHE.clear()
        _SKIN_SEAM_CACHE.clear()
        _REST_METRICS_CACHE.clear()
        _REPAIR_TOPO_CACHE.clear()
        _SEAM_SPLIT_CACHE.clear()
        _HEAD_EXPORT_CACHE.clear()
        _PRIM_EXPORT_CACHE.clear()
        _UV_SEAM_CACHE.clear()
        _HEAD_GLB_PREP_CACHE.clear()
        _MORPH_TARGET_CACHE.clear()
        _RESOLVED_PATH_CACHE.clear()
        _MORPH_DELTA_CACHE.clear()
        _HEAD_GLB_MESH_CACHE.clear()
        _UV_SPLIT_CACHE.clear()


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
    key = (id(positions), id(triangles))
    with _CACHE_LOCK:
        cached = _REST_METRICS_CACHE.get(key)
        if (
            cached is not None
            and cached["positions"] is positions
            and cached["triangles"] is triangles
        ):
            return cached
    norms, dmask = face_normals_and_degeneracy(positions, triangles)
    u0 = np.minimum(triangles[:, [0, 1, 2]], triangles[:, [1, 2, 0]]).ravel()
    u1 = np.maximum(triangles[:, [0, 1, 2]], triangles[:, [1, 2, 0]]).ravel()
    valid = u0 != u1
    u0, u1 = u0[valid], u1[valid]
    packed = u0.astype(np.int64) * max(len(positions), 1) + u1.astype(np.int64)
    uniq = np.unique(packed)
    nv = max(len(positions), 1)
    edges = np.stack([uniq // nv, uniq % nv], axis=1).astype(np.int32)
    norms.setflags(write=False)
    dmask.setflags(write=False)
    edges.setflags(write=False)
    entry = {
        "positions": positions,
        "triangles": triangles,
        "n_verts": len(positions),
        "n_tris": len(triangles),
        "normals": norms,
        "degen_mask": dmask,
        "degen_count": int(dmask.sum()),
        "edges": edges,
    }
    with _CACHE_LOCK:
        if len(_REST_METRICS_CACHE) >= _MAX_DERIVED_CACHE_ENTRIES:
            _REST_METRICS_CACHE.pop(next(iter(_REST_METRICS_CACHE)))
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
    idx_arr = np.ascontiguousarray(idx_arr, dtype=np.intp)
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
        self._frozen: bool = False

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
            arr = _densify_sparse(self._linear_idx, self._linear_val, self.n_verts)
            if self._frozen:
                arr.setflags(write=False)
            self._linear_dense = arr
        return self._linear_dense

    @property
    def sag(self) -> np.ndarray | None:
        if not self._has_sag:
            return None
        if self._sag_dense is None:
            assert self._sag_idx is not None and self._sag_val is not None
            arr = _densify_sparse(self._sag_idx, self._sag_val, self.n_verts)
            if self._frozen:
                arr.setflags(write=False)
            self._sag_dense = arr
        return self._sag_dense

    @property
    def has_sag(self) -> bool:
        return self._has_sag

    @property
    def segments(self) -> tuple[tuple[float, float, np.ndarray], ...]:
        if self._segments_dense is None:
            segs: list[tuple[float, float, np.ndarray]] = []
            for s0, s1, vi, vv in self._segments_sparse:
                arr = _densify_sparse(vi, vv, self.n_verts)
                if self._frozen:
                    arr.setflags(write=False)
                segs.append((s0, s1, arr))
            self._segments_dense = tuple(segs)
        return self._segments_dense

    @property
    def contact_keys(self) -> tuple[tuple[float, np.ndarray], ...]:
        if self._contact_keys_dense is None:
            keys: list[tuple[float, np.ndarray]] = []
            for k, vi, vv in self._contact_keys_sparse:
                arr = _densify_sparse(vi, vv, self.n_verts)
                if self._frozen:
                    arr.setflags(write=False)
                keys.append((k, arr))
            self._contact_keys_dense = tuple(keys)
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
    """A layered multi-mesh slider field or pose record on ``base-head-v5``."""

    slider_id: str
    base_id: str
    layer: str                               # "bone" | "muscle" | "tissue"
    unit_scale: float
    mesh_deltas: dict[str, np.ndarray]       # mesh_name -> (n_verts, 3) float64
    pose: dict[str, Any] | None = None

    def weight_for(self, value: float) -> float:
        w = float(value)
        if not np.isfinite(w):
            raise GeometryError(f"slider {self.slider_id!r}: slider value must be finite")
        return w / self.unit_scale


def _resolve_and_stat(
    workspace_root: Path, rel: str, slider_id: str
) -> tuple[Path, tuple[int, int]]:
    """Enforce workspace containment and stat the target file in one step."""
    cache_key = (str(workspace_root), rel)
    with _CACHE_LOCK:
        p = _RESOLVED_PATH_CACHE.get(cache_key)
    if p is None:
        root = Path(workspace_root).resolve()
        p = (root / rel).resolve()
        if not p.is_relative_to(root):
            raise GeometryError(
                f"slider {slider_id!r}: instance path escapes the workspace: {rel} "
                f"(resolved to {p})"
            )
        with _CACHE_LOCK:
            if len(_RESOLVED_PATH_CACHE) >= 512:
                _RESOLVED_PATH_CACHE.clear()
            _RESOLVED_PATH_CACHE[cache_key] = p
    try:
        st = os.stat(p)
    except OSError:
        raise GeometryError(
            f"slider {slider_id!r}: instance file not found: {rel} "
            f"(resolved to {p})"
        ) from None
    if not stat.S_ISREG(st.st_mode):
        raise GeometryError(
            f"slider {slider_id!r}: instance file not found: {rel} "
            f"(resolved to {p})"
        )
    return p, (st.st_mtime_ns, st.st_size)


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
        pack_path, pack_sig = _resolve_and_stat(root, arrays["pack"], slider_id)
        linear_key = arrays["linear"]
        contact_specs: tuple[tuple[float, str], ...] = ()
        if variant is not None:
            vspec = _resolve_variant(arrays, variant, slider_id)
            if vspec.get("contact_keys"):
                contact_specs = tuple(
                    (float(kspec["key_at"]), str(kspec["key"]))
                    for kspec in vspec["contact_keys"]
                )
            else:
                linear_key = vspec["linear"]
        seg_specs_key = tuple(
            (float(sspec["from"]), float(sspec["to"]), str(sspec["key"]))
            for sspec in (arrays.get("segments") or ())
        )
        sag_key = arrays.get("sag")
        gamma = float(arrays.get("gamma", 2.0))
        ckey = (
            "npz",
            str(pack_path),
            slider_id,
            base_id,
            n_verts,
            variant,
            linear_key,
            sag_key,
            gamma,
            seg_specs_key,
            contact_specs,
        )
        with _CACHE_LOCK:
            cached = _INSTANCE_CACHE.get(ckey)
            if cached is not None and cached[0] == pack_sig:
                return cached[1]
        try:
            with np.load(pack_path) as data:
                files = set(data.files)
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

                    contact_keys_sp: list[tuple[float, np.ndarray, np.ndarray]] = [
                        (key_at, *_read_sparse(arr_key))
                        for key_at, arr_key in contact_specs
                    ]
                    lin_idx, lin_val = _read_sparse(linear_key)
                    sag_idx, sag_val = _read_sparse(sag_key) if sag_key else (None, None)
                    segments_sp: list[tuple[float, float, np.ndarray, np.ndarray]] = [
                        (s_from, s_to, *_read_sparse(arr_key))
                        for s_from, s_to, arr_key in seg_specs_key
                    ]
                    fld = InstanceField.from_sparse(
                        slider_id=slider_id,
                        base_id=base_id,
                        n_verts=n_verts,
                        linear_idx=lin_idx,
                        linear_val=lin_val,
                        sag_idx=sag_idx,
                        sag_val=sag_val,
                        gamma=gamma,
                        segments_sparse=tuple(segments_sp),
                        contact_keys_sparse=tuple(contact_keys_sp),
                    )
                else:
                    contact_keys: list[tuple[float, np.ndarray]] = [
                        (key_at, data[arr_key].astype(np.float64))
                        for key_at, arr_key in contact_specs
                    ]
                    linear = data[linear_key].astype(np.float64)
                    sag = (
                        data[sag_key].astype(np.float64)
                        if sag_key
                        else None
                    )
                    segments: list[tuple[float, float, np.ndarray]] = [
                        (s_from, s_to, data[arr_key].astype(np.float64))
                        for s_from, s_to, arr_key in seg_specs_key
                    ]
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
                        gamma=gamma,
                        segments=tuple(segments),
                        contact_keys=tuple(contact_keys),
                    )
        except GeometryError:
            raise
        except (OSError, KeyError, ValueError) as exc:
            raise GeometryError(
                f"slider {slider_id!r}: unreadable instance pack {pack_path} ({exc})"
            ) from exc
        fld = _freeze_instance_field(fld)
        with _CACHE_LOCK:
            _INSTANCE_CACHE[ckey] = (pack_sig, fld)
        return fld

    comps = instance.get("components")
    if comps is not None:
        combined_rel = comps.get("combined")
        ck_resolved: list[tuple[float, Path, tuple[int, int]]] = []
        if variant is not None:
            vrel = _resolve_variant(comps, variant, slider_id)
            if variant == "contact" and comps.get("contact_keys"):
                for kspec in comps["contact_keys"]:
                    kpath, ksig = _resolve_and_stat(root, kspec["target"], slider_id)
                    ck_resolved.append((float(kspec["key_at"]), kpath, ksig))
            else:
                combined_rel = vrel
        if not combined_rel or "sag" not in comps:
            raise GeometryError(
                f"slider {slider_id!r}: components instance needs 'combined' and 'sag'"
            )
        cpath, csig = _resolve_and_stat(root, combined_rel, slider_id)
        spath, ssig = _resolve_and_stat(root, comps["sag"], slider_id)
        seg_specs = comps.get("segments") or ()
        seg_resolved: list[tuple[float, float, Path, tuple[int, int]]] = []
        for sspec in seg_specs:
            seg_path, seg_sig = _resolve_and_stat(root, sspec["target"], slider_id)
            seg_resolved.append((float(sspec["from"]), float(sspec["to"]), seg_path, seg_sig))
        gamma = float(comps.get("gamma", 2.0))
        seg_paths_key = tuple((s0, s1, str(p)) for s0, s1, p, _ in seg_resolved)
        ck_paths_key = tuple((k, str(p)) for k, p, _ in ck_resolved)
        comp_sig = (
            csig,
            ssig,
            tuple(sig for _, _, _, sig in seg_resolved),
            tuple(sig for _, _, sig in ck_resolved),
        )
        ckey = (
            "comp",
            slider_id,
            base_id,
            str(cpath),
            str(spath),
            n_verts,
            source_verts,
            variant,
            gamma,
            seg_paths_key,
            ck_paths_key,
        )
        with _CACHE_LOCK:
            cached = _INSTANCE_CACHE.get(ckey)
            if cached is not None and cached[0] == comp_sig:
                return cached[1]
        combined = parse_target(cpath, n_verts, source_verts=source_verts)
        sag = parse_target(spath, n_verts, source_verts=source_verts)
        segments = [
            (s0, s1, parse_target(p, n_verts, source_verts=source_verts))
            for s0, s1, p, _ in seg_resolved
        ]
        contact_keys = [
            (key_at, parse_target(p, n_verts, source_verts=source_verts))
            for key_at, p, _ in ck_resolved
        ]
        fld = _freeze_instance_field(
            InstanceField(
                slider_id=slider_id,
                base_id=base_id,
                linear=combined - sag,
                sag=sag,
                gamma=gamma,
                segments=tuple(segments),
                contact_keys=tuple(contact_keys),
            )
        )
        with _CACHE_LOCK:
            _INSTANCE_CACHE[ckey] = (comp_sig, fld)
        return fld

    rel = instance.get("file")
    if not rel:
        raise GeometryError(
            f"slider {slider_id!r}: instance for base {base_id!r} declares "
            "neither 'file' nor 'components'"
        )
    fpath, fsig = _resolve_and_stat(root, rel, slider_id)
    ckey = ("file", str(fpath), slider_id, base_id, n_verts, source_verts)
    with _CACHE_LOCK:
        cached = _INSTANCE_CACHE.get(ckey)
        if cached is not None and cached[0] == fsig:
            return cached[1]
    fld = _freeze_instance_field(
        InstanceField(
            slider_id=slider_id,
            base_id=base_id,
            linear=parse_target(fpath, n_verts, source_verts=source_verts),
        )
    )
    with _CACHE_LOCK:
        _INSTANCE_CACHE[ckey] = (fsig, fld)
    return fld


def load_head_instance(
    slider_id: str,
    instance: dict,
    head_base: BasePackage,
    workspace_root: str | Path,
) -> HeadInstanceField:
    """Load a multi-mesh layered head slider instance (.npz and/or pose) onto ``head_base``."""
    root = Path(workspace_root)
    if not isinstance(instance, dict) or ("arrays" not in instance and "pose" not in instance):
        raise GeometryError(
            f"slider {slider_id!r}: head instance on {head_base.id!r} requires 'arrays' or 'pose'"
        )
    layer = str(instance.get("layer", "bone"))
    if layer not in ("bone", "muscle", "tissue"):
        raise GeometryError(f"slider {slider_id!r}: invalid head layer {layer!r}")
    pose = dict(instance["pose"]) if isinstance(instance.get("pose"), dict) else None

    if "arrays" not in instance:
        pose_sig = (0, 0)
        ckey = ("head_pose", slider_id, head_base.id, layer, repr(pose))
        with _CACHE_LOCK:
            cached = _HEAD_INSTANCE_CACHE.get(ckey)
            if cached is not None and cached[0] == pose_sig:
                return cached[1]
        hfld = _freeze_head_instance_field(
            HeadInstanceField(
                slider_id=slider_id,
                base_id=head_base.id,
                layer=layer,
                unit_scale=float(instance.get("unit_scale", 100.0)),
                mesh_deltas={},
                pose=pose,
            )
        )
        with _CACHE_LOCK:
            _HEAD_INSTANCE_CACHE[ckey] = (pose_sig, hfld)
        return hfld

    arrays = instance["arrays"]
    pack_path, pack_sig = _resolve_and_stat(root, arrays["pack"], slider_id)
    mesh_names = tuple(arrays.get("meshes", ()))
    ckey = ("head", str(pack_path), slider_id, head_base.id, layer, mesh_names, repr(pose))
    with _CACHE_LOCK:
        cached = _HEAD_INSTANCE_CACHE.get(ckey)
        if cached is not None and cached[0] == pack_sig:
            return cached[1]

    try:
        with np.load(pack_path) as data:
            unit_scale = float(data["unit_scale"]) if "unit_scale" in data.files else float(instance.get("unit_scale", 100.0))
            mesh_deltas: dict[str, np.ndarray] = {}
            for mname in mesh_names:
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

    hfld = _freeze_head_instance_field(
        HeadInstanceField(
            slider_id=slider_id,
            base_id=head_base.id,
            layer=layer,
            unit_scale=unit_scale,
            mesh_deltas=mesh_deltas,
            pose=pose,
        )
    )
    with _CACHE_LOCK:
        _HEAD_INSTANCE_CACHE[ckey] = (pack_sig, hfld)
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


def face_normals_and_degeneracy(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    area_epsilon: float = 1e-12,
    return_cross: bool = False,
) -> tuple[np.ndarray, ...]:
    """Compute float64 unit face normals and collapsed/non-finite face mask
    in a single triangle-vertex gather pass."""
    pos, tris = _validate_mesh_arrays(positions, triangles)
    pos64 = np.asarray(pos, dtype=np.float64)
    if len(tris) == 0:
        empty_n = np.empty((0, 3), dtype=np.float64)
        empty_m = np.empty((0,), dtype=np.bool_)
        if return_cross:
            return empty_n, empty_m, np.empty((0, 3), dtype=np.float64)
        return empty_n, empty_m
    v0 = pos64[tris[:, 0]]
    cross = _cross3(pos64[tris[:, 1]] - v0, pos64[tris[:, 2]] - v0)
    ln = np.sqrt(np.einsum("ij,ij->i", cross, cross))
    normals = np.divide(cross, ln[:, None], out=np.zeros_like(cross), where=ln[:, None] > 0.0)
    degen_mask = ~np.isfinite(ln) | (ln <= area_epsilon)
    if return_cross:
        return normals, degen_mask, cross
    return normals, degen_mask


def face_normals(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Unit face normals; degenerate faces get a zero normal."""
    normals, _ = face_normals_and_degeneracy(positions, triangles)
    return normals


def count_flips(
    base_positions: np.ndarray,
    positions: np.ndarray,
    triangles: np.ndarray,
    face_mask: np.ndarray | None = None,
    *,
    dots: np.ndarray | None = None,
) -> int:
    """Fold gate: faces whose normal flipped vs the base pose."""
    if dots is not None:
        sel = dots[face_mask] if face_mask is not None else dots
        return int((sel < 0.0).sum())
    nb = get_rest_mesh_metrics(base_positions, triangles)["normals"]
    if face_mask is not None:
        tris = triangles[face_mask]
        nb = nb[face_mask]
    else:
        tris = triangles
    v0 = positions[tris[:, 0]]
    cross = _cross3(positions[tris[:, 1]] - v0, positions[tris[:, 2]] - v0)
    d = np.einsum("ij,ij->i", nb, cross)
    return int((d < 0.0).sum())


def degenerate_face_mask(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    area_epsilon: float = 1e-12,
) -> np.ndarray:
    """Return a per-face mask for collapsed or non-finite triangles."""
    _, degen_mask = face_normals_and_degeneracy(positions, triangles, area_epsilon=area_epsilon)
    return degen_mask


def face_normals_and_degenerate_mask(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    area_epsilon: float = 1e-12,
    return_cross: bool = False,
) -> tuple[np.ndarray, ...]:
    """Compute unit face normals and degenerate-face mask in a single pass."""
    pos, tris = _validate_mesh_arrays(positions, triangles)
    cross = _triangle_cross(pos, tris)
    magnitude = np.sqrt(np.einsum("ij,ij->i", cross, cross))
    degen_mask = ~np.isfinite(magnitude) | (magnitude <= area_epsilon)
    lengths = magnitude[:, None]
    normals = np.divide(cross, lengths, out=np.zeros_like(cross), where=lengths > 0)
    if return_cross:
        return normals, degen_mask, cross
    return normals, degen_mask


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
    into glTF 2.0 Y-up coordinates ``[+X left, +Z(+Y up), +Y(+Z forward)]`` (det = -1).

    Callers must reverse triangle winding (``tris[:, [0, 2, 1]]``) to preserve
    outward right-handed normals while keeping ``Ear_L``/``Eyeball_L`` at ``+X``
    and ``Ear_R``/``Eyeball_R`` at ``-X``."""
    arr = np.asarray(positions)
    if arr.ndim != 2 or arr.shape[1:] != (3,) or not len(arr):
        raise GeometryError(
            f"export_head_positions: positions must have non-empty shape (N, 3), got {arr.shape}"
        )
    return arr[:, [0, 2, 1]]


def signed_volume(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    face_cross: np.ndarray | None = None,
) -> float:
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
    if face_cross is not None:
        fc = np.asarray(face_cross, dtype=np.float64)
        c = pos.mean(axis=0)
        a = pos[tris[:, 0]] - c
        return float(np.einsum("ij,ij->i", a, fc).sum() / 6.0)
    used = np.zeros(len(pos), dtype=bool)
    used[tris] = True
    shifted = pos - pos[used].mean(axis=0)
    a, b, c = shifted[tris[:, 0]], shifted[tris[:, 1]], shifted[tris[:, 2]]
    cr = _cross3(b, c)
    return float((a[:, 0] * cr[:, 0] + a[:, 1] * cr[:, 1] + a[:, 2] * cr[:, 2]).sum() / 6.0)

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
    with _CACHE_LOCK:
        cached = _REPAIR_TOPO_CACHE.get(key)
        if (
            cached is not None
            and cached["_base_positions"] is base_positions
            and cached["_triangles"] is triangles
            and cached["_face_mask"] is face_mask
            and cached["_edges_in"] is edges
        ):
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
        "_base_positions": base_positions,
        "_triangles": triangles,
        "_face_mask": face_mask,
        "_edges_in": edges,
        "v_nbr_off": v_nbr_off,
        "v_nbr_idx": v_nbr_idx,
        "v_tri_off": v_tri_off,
        "v_tri_idx": v_tri_idx,
    }
    with _CACHE_LOCK:
        if len(_REPAIR_TOPO_CACHE) >= _MAX_DERIVED_CACHE_ENTRIES:
            _REPAIR_TOPO_CACHE.pop(next(iter(_REPAIR_TOPO_CACHE)))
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
    att_bad: float = 0.78,
    att_nbr: float = 0.93,
    apply_slope_limit: bool = True,
    check_margin_on_entry: bool = False,
    min_step_tol: float = 0.0,
    raise_on_nonconvergence: bool = False,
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
    entry_dots: np.ndarray | None = None
    if check_margin_on_entry:
        entry_len = np.sqrt(cx * cx + cy * cy + cz * cz)
        entry_dots = np.divide(cross_dot, entry_len, out=np.zeros_like(cross_dot), where=entry_len > 0.0)
        entry_bad = entry_dots < min_dot
        if not np.any(entry_bad):
            return inc
        if int(entry_bad.sum()) > max_repair_fraction * len(active_tris):
            return inc
    else:
        if not np.any(cross_dot < 0.0):
            return inc
        if int((cross_dot < 0.0).sum()) > max_repair_fraction * len(active_tris):
            return inc

    n_verts = len(base_positions)
    work = np.array(inc, dtype=np.float64, copy=True)
    v_nbr_off = topo["v_nbr_off"]
    v_nbr_idx = topo["v_nbr_idx"]
    v_tri_off = topo["v_tri_off"]
    v_tri_idx = topo["v_tri_idx"]

    # Slope limiter on steep local steps (KAPPA = 0.55 from build_coupling_validation.py)
    smoothed = False
    if apply_slope_limit and len(edges):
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
        cur_len = np.sqrt(cx * cx + cy * cy + cz * cz)
        cur_dots = np.divide(cur_dot_raw, cur_len, out=np.zeros_like(cur_dot_raw), where=cur_len > 0.0)
    elif entry_dots is not None:
        cur_dots = entry_dots
    else:
        cur_len = np.sqrt(cx * cx + cy * cy + cz * cz)
        cur_dots = np.divide(cross_dot, cur_len, out=np.zeros_like(cross_dot), where=cur_len > 0.0)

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
        if min_step_tol > 0.0 and float(np.abs(work[bad_verts] * att[bad_verts, None]).max()) < min_step_tol:
            v_bad[bad_verts] = False
            break
        v_nbr[_gather_csr(v_nbr_off, v_nbr_idx, bad_verts)] = True
        v_nbr[bad_verts] = False
        only_nbr = np.flatnonzero(v_nbr)
        att[bad_verts] *= att_bad
        if len(only_nbr):
            att[only_nbr] *= att_nbr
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
    else:
        if raise_on_nonconvergence and np.any(bad_f_mask):
            raise GeometryError(f"repair_inc did not converge within {max_iters} iterations")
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


def smoothstep(
    edge0: float | np.ndarray,
    edge1: float | np.ndarray,
    x: float | np.ndarray,
    *,
    dtype: Any = None,
) -> np.ndarray:
    """Hermite smoothstep interpolation on ``[edge0, edge1]``.

    Supports both ascending (``edge0 < edge1``) and descending
    (``edge0 > edge1``) edge pairs, guarding zero-width edges safely.
    """
    if dtype == np.float32:
        x32 = np.asarray(x, dtype=np.float32)
        e0 = np.asarray(edge0, dtype=np.float32) if isinstance(edge0, np.ndarray) else np.float32(edge0)
        e1 = np.asarray(edge1, dtype=np.float32) if isinstance(edge1, np.ndarray) else np.float32(edge1)
        if isinstance(e0, np.ndarray) or isinstance(e1, np.ndarray):
            diff = e1 - e0
            denom = np.where(diff != np.float32(0.0), diff, np.float32(1.0))
        else:
            diff = np.float32(e1 - e0)
            denom = diff if diff != np.float32(0.0) else np.float32(1.0)
        t = np.clip((x32 - e0) / denom, np.float32(0.0), np.float32(1.0))
        return t * t * (np.float32(3.0) - np.float32(2.0) * t)
    x_arr = np.asarray(x, dtype=np.float64) if dtype == np.float64 else np.asarray(x)
    denom = np.where(edge1 != edge0, edge1 - edge0, 1.0)
    t = np.clip((x_arr - edge0) / denom, 0.0, 1.0)
    res = t * t * (3.0 - 2.0 * t)
    if dtype is not None:
        return np.asarray(res, dtype=dtype)
    return res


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
            h_bell = smoothstep(h_lo - 0.08, h_lo + 0.05, h) * (1.0 - smoothstep(h_hi - 0.05, h_hi + 0.08, h))
            th_abs = np.abs(th)
            th_bell = smoothstep(0.65, 1.15, th_abs) * (1.0 - smoothstep(1.85, 2.35, th_abs))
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


@dataclass(frozen=True)
class BoneProxyPrimitive:
    """One parametric skeletal proxy (capsule or ellipsoid) in Frame-1 metres."""

    name: str
    kind: str  # "capsule" | "ellipsoid"
    bone_names: tuple[str, ...]
    p0: np.ndarray  # (3,) capsule start or ellipsoid center
    p1: np.ndarray  # (3,) capsule end or ellipsoid semi-axes (rx, ry, rz)
    radius: float   # capsule radius (0.0 for ellipsoid)
    clearance_m: float = 0.004


@dataclass(frozen=True)
class BoneCage:
    """Parametric Stage 0 skeletal proxy derived from the 36-bone RigSpec."""

    primitives: tuple[BoneProxyPrimitive, ...]
    clearance_m: float = 0.004
    joint_positions_f1: dict[str, np.ndarray] = field(default_factory=dict)


def _frame1_joints_from_base(base: BasePackage, rig: Any | None = None) -> dict[str, np.ndarray]:
    """Resolve somatic 36-bone rest joint positions in Frame-1 [X, depth(+fwd), height(+up)]."""
    from .rig import BODY_SOMATIC_BONES, CONTRACT_BONES, RigSpec

    joints: dict[str, np.ndarray] = {}
    if rig is not None and hasattr(rig, "world_pos"):
        z_floor = float(base.positions[:, 2].min()) if len(base.positions) else 0.0
        for b in BODY_SOMATIC_BONES:
            if b in rig.world_pos:
                wp = np.asarray(rig.world_pos[b], dtype=np.float64)
                joints[b] = np.array([wp[0], wp[2], wp[1] + z_floor], dtype=np.float64)
        return joints

    if base.joint_rest_positions is not None and len(base.joint_rest_positions) >= len(CONTRACT_BONES):
        jp = np.asarray(base.joint_rest_positions, dtype=np.float64)
        for idx, b in enumerate(CONTRACT_BONES):
            if b in BODY_SOMATIC_BONES:
                joints[b] = jp[idx].copy()
        return joints

    # Fallback: derive Frame-1 rest joints from canonical RigSpec scaled to base height
    z_min = float(base.positions[:, 2].min()) if len(base.positions) else 0.0
    z_max = float(base.positions[:, 2].max()) if len(base.positions) else 1.70
    height_scale = max((z_max - z_min) / 1.70, 0.25)
    canon = RigSpec.canonical(height_scale=height_scale)
    for b in BODY_SOMATIC_BONES:
        wp = canon.world_pos[b]
        joints[b] = np.array([wp[0], wp[2], wp[1] + z_min], dtype=np.float64)
    return joints


def _capsule_sdf(pts: np.ndarray, a: np.ndarray, b: np.ndarray, r: float) -> tuple[np.ndarray, np.ndarray]:
    """Signed distance and outward unit direction from a capsule (a, b, r)."""
    ab = b - a
    ab_sq = float(np.dot(ab, ab))
    ap = pts - a
    if ab_sq <= 1e-12:
        closest = np.broadcast_to(a, pts.shape)
    else:
        t = np.clip((ap @ ab) / ab_sq, 0.0, 1.0)
        closest = a + t[:, None] * ab
    diff = pts - closest
    dist = np.linalg.norm(diff, axis=1)
    safe = np.where(dist > 1e-12, dist, 1.0)
    grad = np.where((dist > 1e-12)[:, None], diff / safe[:, None], np.array([0.0, 1.0, 0.0]))
    return dist - r, grad


def _ellipsoid_sdf(pts: np.ndarray, center: np.ndarray, radii: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Approximate metric signed distance and outward unit normal for an axis-aligned ellipsoid."""
    r = np.maximum(np.asarray(radii, dtype=np.float64), 1e-6)
    d = pts - center
    q = d / r
    k0 = np.linalg.norm(q, axis=1)
    g = d / (r * r)
    g_norm = np.linalg.norm(g, axis=1)
    safe_g = np.where(g_norm > 1e-12, g_norm, 1.0)
    # Exact surface at k0 == 1; gradient-normalized metric depth near boundary
    k1 = np.linalg.norm(q / r, axis=1)
    safe_k1 = np.where(k1 > 1e-12, k1, 1.0)
    sdf = np.where(k0 > 1e-12, k0 * (k0 - 1.0) / safe_k1, -float(r.min()))
    grad = np.where((g_norm > 1e-12)[:, None], g / safe_g[:, None], np.array([0.0, 1.0, 0.0]))
    return sdf, grad


def build_parametric_bone_cage(
    base: BasePackage,
    *,
    rig: Any | None = None,
    clearance_m: float = 0.004,
) -> BoneCage:
    """Derive a Stage 0 parametric skeletal proxy (ribcage, pelvis, spine, limb shafts)
    directly from the 36-bone RigSpec rest joints, calibrated to fit strictly inside
    the rest body surface with at least ``clearance_m`` minimum tissue floor."""
    cache_key = (
        id(base.positions),
        id(base.joint_rest_positions) if base.joint_rest_positions is not None else 0,
        round(float(clearance_m), 6),
    )
    if rig is None:
        with _CACHE_LOCK:
            cached = _BONE_CAGE_CACHE.get(cache_key)
            if cached is not None:
                return cached

    jp = _frame1_joints_from_base(base, rig=rig)
    body_pts = np.asarray(base.positions[: base.body_end], dtype=np.float64)
    clr = max(float(clearance_m), 0.0)
    rest_margin = 0.005  # 5 mm safety margin below rest surface for zero-fur bit-exactness

    def _fit_capsule(name: str, b0: str, b1: str, nominal_r: float) -> BoneProxyPrimitive | None:
        if b0 not in jp or b1 not in jp:
            return None
        p0, p1 = jp[b0], jp[b1]
        # Inset endpoints (15%) so shaft proxies sit cleanly in the diaphysis away from joint creases
        ab = p1 - p0
        seg_len = float(np.linalg.norm(ab))
        if seg_len < 1e-4:
            return None
        a = p0 + 0.15 * ab
        b = p1 - 0.15 * ab
        r = float(nominal_r)
        prim_clr = clr
        if len(body_pts):
            dist_rest, _ = _capsule_sdf(body_pts, a, b, 0.0)
            min_d = float(dist_rest.min())
            avail = min_d - rest_margin
            if avail <= 0.002:
                return None
            if avail < prim_clr + 0.002:
                prim_clr = max(avail * 0.5, 0.001)
                r = max(avail - prim_clr, 0.001)
            else:
                r = min(r, avail - prim_clr)
        return BoneProxyPrimitive(
            name=name,
            kind="capsule",
            bone_names=(b0, b1),
            p0=a,
            p1=b,
            radius=r,
            clearance_m=prim_clr,
        )

    def _fit_ellipsoid(
        name: str,
        bone_names: tuple[str, ...],
        center: np.ndarray,
        nominal_radii: np.ndarray,
    ) -> BoneProxyPrimitive:
        radii = np.asarray(nominal_radii, dtype=np.float64).copy()
        prim_clr = clr
        if len(body_pts):
            for _ in range(8):
                sd_rest, _ = _ellipsoid_sdf(body_pts, center, radii + prim_clr)
                min_sd = float(sd_rest.min())
                if min_sd >= rest_margin:
                    break
                total_r = radii + prim_clr
                deficit = (rest_margin - min_sd) + 0.0005
                scale = max(0.25, 1.0 - deficit / max(float(total_r.min()), 0.02))
                radii = np.maximum(total_r * scale - prim_clr, 0.006)
        return BoneProxyPrimitive(
            name=name,
            kind="ellipsoid",
            bone_names=bone_names,
            p0=center,
            p1=radii,
            radius=0.0,
            clearance_m=prim_clr,
        )

    prims: list[BoneProxyPrimitive] = []

    # 1. Ribcage ellipsoid (Spine1 -> Chest, spanned by Shoulder_L / Shoulder_R)
    if all(b in jp for b in ("Spine1", "Chest", "Shoulder_L", "Shoulder_R")):
        rib_center = 0.35 * jp["Spine1"] + 0.65 * jp["Chest"]
        sh_span = float(abs(jp["Shoulder_L"][0] - jp["Shoulder_R"][0]))
        ch_span = float(abs(jp["Chest"][2] - jp["Spine1"][2]))
        rib_radii = np.array([
            max(0.28 * sh_span, 0.055),
            max(0.18 * sh_span, 0.042),
            max(0.52 * ch_span, 0.070),
        ], dtype=np.float64)
        prims.append(_fit_ellipsoid("ribcage", ("Spine1", "Chest"), rib_center, rib_radii))

    # 2. Pelvis ellipsoid (Pelvis, Hip_L, Hip_R)
    if all(b in jp for b in ("Pelvis", "Hip_L", "Hip_R")):
        hip_mid = 0.5 * (jp["Hip_L"] + jp["Hip_R"])
        pel_center = 0.55 * jp["Pelvis"] + 0.45 * hip_mid
        hip_span = float(abs(jp["Hip_L"][0] - jp["Hip_R"][0]))
        pel_radii = np.array([
            max(0.52 * hip_span, 0.050),
            max(0.28 * hip_span, 0.036),
            max(0.32 * hip_span, 0.042),
        ], dtype=np.float64)
        prims.append(_fit_ellipsoid("pelvis", ("Pelvis", "Hip_L", "Hip_R"), pel_center, pel_radii))

    # 3. Spine capsules (Pelvis -> Spine1 -> Chest -> Neck)
    for name, b0, b1, r in (
        ("spine_lumbar", "Pelvis", "Spine1", 0.024),
        ("spine_thoracic", "Spine1", "Chest", 0.024),
        ("spine_cervical", "Chest", "Neck", 0.018),
    ):
        cap = _fit_capsule(name, b0, b1, r)
        if cap is not None:
            prims.append(cap)

    # 4. Limb shaft capsules (humerus, forearm, femur, tibia)
    for name, b0, b1, r in (
        ("humerus_L", "Shoulder_L", "Elbow_L", 0.018),
        ("humerus_R", "Shoulder_R", "Elbow_R", 0.018),
        ("forearm_L", "Elbow_L", "Wrist_L", 0.014),
        ("forearm_R", "Elbow_R", "Wrist_R", 0.014),
        ("femur_L", "Hip_L", "Knee_L", 0.024),
        ("femur_R", "Hip_R", "Knee_R", 0.024),
        ("tibia_L", "Knee_L", "Ankle_L", 0.018),
        ("tibia_R", "Knee_R", "Ankle_R", 0.018),
    ):
        cap = _fit_capsule(name, b0, b1, r)
        if cap is not None:
            prims.append(cap)

    cage = BoneCage(
        primitives=tuple(prims),
        clearance_m=clr,
        joint_positions_f1=jp,
    )
    if rig is None:
        with _CACHE_LOCK:
            if len(_BONE_CAGE_CACHE) >= _MAX_DERIVED_CACHE_ENTRIES:
                _BONE_CAGE_CACHE.pop(next(iter(_BONE_CAGE_CACHE)))
            _BONE_CAGE_CACHE[cache_key] = cage
    return cage


def signed_distance_to_bone_cage(
    positions: np.ndarray,
    cage: BoneCage,
    *,
    return_gradients: bool = False,
    inside_only: bool = False,
) -> np.ndarray | tuple[np.ndarray, np.ndarray]:
    """Vectorized signed distance from Frame-1 vertices to the bone-cage clearance surface.

    Negative values indicate penetration inside the bone proxy + minimum tissue clearance.
    When ``inside_only=True``, vertices outside a primitive's bounding box are skipped
    (returning ``+inf`` for guaranteed-outside vertices) for sub-millisecond clearance checks.
    """
    pts = np.asarray(positions, dtype=np.float64)
    n = len(pts)
    if n == 0 or not cage.primitives:
        empty_sd = np.full(n, np.inf, dtype=np.float64)
        if return_gradients:
            return empty_sd, np.zeros((n, 3), dtype=np.float64)
        return empty_sd

    min_sd = np.full(n, np.inf, dtype=np.float64)
    min_grad = np.zeros((n, 3), dtype=np.float64) if return_gradients else None

    px, py, pz = pts[:, 0], pts[:, 1], pts[:, 2]
    for prim in cage.primitives:
        if inside_only:
            if prim.kind == "capsule":
                pad = prim.radius + prim.clearance_m
                lo = np.minimum(prim.p0, prim.p1) - pad
                hi = np.maximum(prim.p0, prim.p1) + pad
            else:
                pad_v = prim.p1 + prim.clearance_m
                lo = prim.p0 - pad_v
                hi = prim.p0 + pad_v
            cand_idx = np.flatnonzero(
                (px >= lo[0]) & (px <= hi[0])
                & (py >= lo[1]) & (py <= hi[1])
                & (pz >= lo[2]) & (pz <= hi[2])
            )
            if len(cand_idx) == 0:
                continue
            sub_pts = pts[cand_idx]
            if prim.kind == "capsule":
                sd_sub, grad_sub = _capsule_sdf(sub_pts, prim.p0, prim.p1, prim.radius + prim.clearance_m)
            else:
                sd_sub, grad_sub = _ellipsoid_sdf(sub_pts, prim.p0, prim.p1 + prim.clearance_m)
            closer_sub = sd_sub < min_sd[cand_idx]
            if np.any(closer_sub):
                hit = cand_idx[closer_sub]
                min_sd[hit] = sd_sub[closer_sub]
                if min_grad is not None:
                    min_grad[hit] = grad_sub[closer_sub]
        else:
            if prim.kind == "capsule":
                sd, grad = _capsule_sdf(pts, prim.p0, prim.p1, prim.radius + prim.clearance_m)
            else:
                sd, grad = _ellipsoid_sdf(pts, prim.p0, prim.p1 + prim.clearance_m)
            closer = sd < min_sd
            if np.any(closer):
                min_sd = np.where(closer, sd, min_sd)
                if min_grad is not None:
                    min_grad[closer] = grad[closer]

    if return_gradients:
        assert min_grad is not None
        return min_sd, min_grad
    return min_sd


def _outward_frame1_vertex_normals(
    positions: np.ndarray,
    triangles: np.ndarray,
    face_mask: np.ndarray | None = None,
) -> np.ndarray:
    """Compute outward unit vertex normals in Frame-1 coordinates.

    Frame-1 triangles have inward cross-product winding (restored to outward CCW
    when Y/Z are swapped in glTF Y-up), so negating the Frame-1 cross product
    yields outward Frame-1 surface normals.
    """
    tris = triangles[face_mask] if face_mask is not None else triangles
    v0 = positions[tris[:, 0]]
    v1 = positions[tris[:, 1]]
    v2 = positions[tris[:, 2]]
    fc = -_cross3(v1 - v0, v2 - v0)
    vn = np.zeros_like(positions, dtype=np.float64)
    np.add.at(vn, tris[:, 0], fc)
    np.add.at(vn, tris[:, 1], fc)
    np.add.at(vn, tris[:, 2], fc)
    return _unit_rows(vn)


def enforce_bone_cage_clearance(
    base_positions: np.ndarray,
    current_delta: np.ndarray,
    stage_inc: np.ndarray,
    triangles: np.ndarray,
    cage: BoneCage,
    *,
    body_end: int,
    body_face_mask: np.ndarray | None = None,
    max_iters: int = 4,
) -> tuple[np.ndarray, int]:
    """Project any body vertex that crosses inside the bone-cage clearance surface
    outward along its surface normal before fold repair.

    When zero vertices violate clearance, returns ``(stage_inc, 0)`` untouched
    for bit-for-bit regression compatibility.
    """
    if not cage.primitives or body_end <= 0:
        return stage_inc, 0

    inc_body = stage_inc[:body_end]
    moved_idx = np.flatnonzero((inc_body[:, 0] != 0.0) | (inc_body[:, 1] != 0.0) | (inc_body[:, 2] != 0.0))
    if len(moved_idx) == 0:
        return stage_inc, 0

    cand_moved = base_positions[moved_idx] + current_delta[moved_idx] + inc_body[moved_idx]
    sd_moved = signed_distance_to_bone_cage(
        cand_moved, cage, return_gradients=False, inside_only=True
    )
    if not np.any(sd_moved < 0.0):
        return stage_inc, 0

    cand = base_positions + current_delta + stage_inc
    sd, grad = signed_distance_to_bone_cage(
        cand[:body_end], cage, return_gradients=True, inside_only=True
    )

    out_inc = stage_inc.copy()
    clamped_mask = np.zeros(body_end, dtype=bool)
    surf_nrm = _outward_frame1_vertex_normals(cand, triangles, face_mask=body_face_mask)[:body_end]

    for _ in range(max_iters):
        idx = np.flatnonzero(sd < 0.0)
        if len(idx) == 0:
            break
        clamped_mask[idx] = True
        n_v = surf_nrm[idx]
        g_v = grad[idx]
        # Project outward along the surface normal when aligned with the proxy outward
        # gradient; blend toward the proxy gradient when oblique to guarantee exit.
        align = np.einsum("ij,ij->i", n_v, g_v)
        use_surf = align >= 0.35
        push_dir = np.where(use_surf[:, None], n_v, g_v)
        push_dir = _unit_rows(push_dir)
        denom = np.maximum(np.einsum("ij,ij->i", push_dir, g_v), 0.35)
        push_dist = (-sd[idx] / denom) + 1e-4
        out_inc[idx] += push_dir * push_dist[:, None]
        cand_body = base_positions[:body_end] + current_delta[:body_end] + out_inc[:body_end]
        sd, grad = signed_distance_to_bone_cage(
            cand_body, cage, return_gradients=True, inside_only=True
        )

    return out_inc, int(clamped_mask.sum())


@dataclass
class BodyCompositionResult:
    positions: np.ndarray
    applied: list[str]
    unapplied: list[str]
    stage_order_used: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    bone_cage_clamped_verts: int = 0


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
                for r in base.tissue_region_names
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
        if sid.startswith(("head.", "expr.")):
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
    bone_cage: BoneCage | None = None
    bone_cage_clamped_total = 0

    for stage in field_order:
        stage_inc: np.ndarray | None = None

        if stage == "bone_cage":
            bone_cage = build_parametric_bone_cage(base)
            continue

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
                    ab_idx = base.tissue_region_names.index("abdomen")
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
                                * smoothstep(0.34, 0.52, base.torso_h)
                                * (1.0 - smoothstep(0.62, 0.78, base.torso_h))
                                * (1.0 - smoothstep(0.55, 1.35, np.abs(base.torso_theta)))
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

            # If body.belly.protrusion is absent, map general belly preset sliders
            # (body.belly.pot / body.himbo.torso_belly) onto the base's composite belly
            # shape (when instanced) plus power_belly posture tilt.
            if "body.belly.protrusion" not in applied_set:
                pot_w = float(effective_sliders.get("body.belly.pot", 0.0))
                tb_w = float(effective_sliders.get("body.himbo.torso_belly", 0.0))
                belly_drive = max(
                    0.25 * pot_w if pot_w > 1e-12 else 0.0,
                    0.22 * tb_w if tb_w > 1e-12 else 0.0,
                )
                if belly_drive > 1e-12:
                    belly_rec = slider_registry.find("body.belly.protrusion") if slider_registry else None
                    belly_inst = (belly_rec.instances or {}).get(base.id) if belly_rec else None
                    if belly_inst is not None:
                        loader = instance_loader or load_instance
                        bfld = loader(
                            "body.belly.protrusion", belly_inst, base.id, base.n_verts,
                            workspace_root, variant=belly_variant, source_verts=base.source_n_verts,
                        )
                        bw, _ = bfld.clamp(min(1.0, belly_drive))
                        d_drape = bfld.at(bw)
                        if (abs(core_share) > 1e-12 or abs(tilt_deg) > 1e-12) and bfld.sag is not None:
                            sag_term = (bw ** bfld.gamma) * bfld.sag if bw > 0.0 else 0.0
                            d_core = bw * bfld.linear + 0.20 * sag_term
                            routed = drape_share * d_drape + core_share * d_core
                            if base.posture_tilt is not None and abs(tilt_deg) > 1e-12:
                                routed = routed + (tilt_deg * bw) * base.posture_tilt
                            term = routed * rfac[:, None]
                        else:
                            term = d_drape * rfac[:, None]
                        stage_inc = term if stage_inc is None else (stage_inc + term)
                        if abs(pot_w) >= 1e-12:
                            applied_set.add("body.belly.pot")
                        if abs(tb_w) >= 1e-12:
                            applied_set.add("body.himbo.torso_belly")
                    elif (
                        abs(pot_w) >= 1e-12
                        and (abs(core_share) > 1e-12 or abs(tilt_deg) > 1e-12)
                        and base.posture_tilt is not None
                    ):
                        term = (tilt_deg * abs(pot_w)) * base.posture_tilt
                        stage_inc = term if stage_inc is None else (stage_inc + term)
                        applied_set.add("body.belly.pot")

        if stage_inc is not None and np.any(stage_inc):
            body_Moved = True
            if bone_cage is not None and stage in ("muscle_field", "tissue_field", "gravity_drape"):
                stage_inc, n_clamped = enforce_bone_cage_clearance(
                    base.positions,
                    total_delta,
                    stage_inc,
                    base.triangles,
                    bone_cage,
                    body_end=base.body_end,
                    body_face_mask=base.body_face_mask,
                )
                bone_cage_clamped_total += n_clamped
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
        bone_cage_clamped_verts=bone_cage_clamped_total,
    )


# ---------------------------------------------------------------------------
# Layered Head Surface-Field Composition & Part Re-Seating (Reqs 5, 6, 7, 8)
# ---------------------------------------------------------------------------

def _get_head_bindings(head_base: BasePackage) -> dict[str, Any]:
    with _CACHE_LOCK:
        cached = _HEAD_BINDING_CACHE.get(head_base.id)
        if cached is not None and cached[0] is head_base:
            return cached[1]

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
    with _CACHE_LOCK:
        _HEAD_BINDING_CACHE[head_base.id] = (head_base, bindings)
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


def _rot_xyz_deg(rx_deg: float, ry_deg: float, rz_deg: float) -> np.ndarray:
    """Intrinsic XYZ Euler rotation matrix in float64 (Blender Z-up frame)."""
    rx, ry, rz = np.deg2rad([rx_deg, ry_deg, rz_deg])
    cx, sx = float(np.cos(rx)), float(np.sin(rx))
    cy, sy = float(np.cos(ry)), float(np.sin(ry))
    cz, sz = float(np.cos(rz)), float(np.sin(rz))
    Rx = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float64)
    Ry = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float64)
    Rz = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    return Rz @ Ry @ Rx


def compose_head_fields(
    head_base: BasePackage,
    head_slider_values: dict[str, float],
    slider_registry: Any,
    workspace_root: str | Path,
    *,
    expr_slider_values: dict[str, float] | None = None,
) -> HeadCompositionResult:
    """Compose bone -> muscle -> tissue head slider fields and FACS expression
    deltas/poses on ``base-head-v5``, propagate forward thickness offsets,
    re-seat eyes/teeth/parts, and run float64 fold repair."""
    applied: list[str] = []
    unapplied: list[str] = []

    by_layer: dict[str, list[tuple[float, HeadInstanceField]]] = {
        "bone": [],
        "muscle": [],
        "tissue": [],
    }
    pose_entries: list[tuple[float, dict[str, Any]]] = []

    combined_values: dict[str, float] = dict(head_slider_values)
    if expr_slider_values:
        for sid, val in expr_slider_values.items():
            if abs(float(val)) >= 1e-12:
                combined_values[sid] = float(val)

    for sid in sorted(combined_values):
        val = float(combined_values[sid])
        if abs(val) < 1e-12:
            continue
        rec = slider_registry.find(sid)
        inst = (rec.instances or {}).get(head_base.id) if rec else None
        if inst is None:
            unapplied.append(sid)
            continue
        hfld = load_head_instance(sid, inst, head_base, workspace_root)
        w = hfld.weight_for(val)
        if hfld.mesh_deltas:
            by_layer[hfld.layer].append((w, hfld))
        if hfld.pose:
            pose_entries.append((w, hfld.pose))
        applied.append(sid)

    # Fast path when no head sliders are active: exact rest meshes (0.0 m parity)
    if not applied:
        rest_meshes = {
            name: (mp.positions if not mp.positions.flags.writeable else mp.positions.copy())
            for name, mp in head_base.meshes.items()
        }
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

    # Stage 2: Muscle layer (never deforms Skull or SkullMandible)
    d_mu_own = np.zeros_like(mu_rest)
    d_th_muscle = np.zeros_like(th_rest)
    d_jw_muscle = np.zeros_like(jw_rest)
    for w, hfld in by_layer["muscle"]:
        md = hfld.mesh_deltas
        if "Muscles" in md:
            d_mu_own += w * md["Muscles"]
        if "TissueHead" in md:
            d_th_muscle += w * md["TissueHead"]
        if "Jaw" in md:
            d_jw_muscle += w * md["Jaw"]
        if "Ear_L" in md:
            d_el += w * md["Ear_L"]
        if "Ear_R" in md:
            d_er += w * md["Ear_R"]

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

    jw_total_inc = (skm_pos + head_base.layer_maps["mandible_to_jaw_offset"] - jw_rest) + d_jw_bone_res + d_jw_muscle + d_jw_tissue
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

    # Stage 4: Rigid FACS Pose Records (Jaw hinge/slide, Ear pinna rotation, Eyelid closure)
    if pose_entries:
        jaw_rx = 0.0
        jaw_tr = np.zeros(3, dtype=np.float64)
        ear_rx = 0.0
        ear_ry = 0.0
        ear_rz = 0.0
        lid_rx = 0.0
        for w, pspec in pose_entries:
            tgt = pspec.get("target")
            if tgt == "jaw":
                jaw_rx += w * float(pspec.get("rot_x_deg", 0.0))
                if "translate" in pspec:
                    jaw_tr += w * np.asarray(pspec["translate"], dtype=np.float64)
            elif tgt == "ears":
                ear_rx += w * float(pspec.get("rot_x_deg", 0.0))
                ear_ry += w * float(pspec.get("rot_y_deg", 0.0))
                ear_rz += w * float(pspec.get("rot_z_deg", 0.0))
            elif tgt == "eyelids":
                lid_rx += w * float(pspec.get("rot_x_deg", 0.0))

        if abs(jaw_rx) > 1e-9 or np.linalg.norm(jaw_tr) > 1e-12:
            hinge = head_base.layer_maps["jaw_hinge"]
            R_jaw = _rot_xyz_deg(jaw_rx, 0.0, 0.0)
            for mname in ("Jaw", "SkullMandible", "TeethLower", "Tongue"):
                deformed[mname] = (deformed[mname] - hinge) @ R_jaw.T + hinge + jaw_tr

        if abs(ear_rx) > 1e-9 or abs(ear_ry) > 1e-9 or abs(ear_rz) > 1e-9:
            eb_l_idx = head_base.vertex_groups["Ear_L"]["EarBase_L"]
            eb_r_idx = head_base.vertex_groups["Ear_R"]["EarBase_R"]
            piv_l = deformed["Ear_L"][eb_l_idx].mean(axis=0)
            piv_r = deformed["Ear_R"][eb_r_idx].mean(axis=0)
            R_el = _rot_xyz_deg(ear_rx, ear_ry, ear_rz)
            R_er = _rot_xyz_deg(ear_rx, -ear_ry, -ear_rz)
            deformed["Ear_L"] = (deformed["Ear_L"] - piv_l) @ R_el.T + piv_l
            deformed["Ear_R"] = (deformed["Ear_R"] - piv_r) @ R_er.T + piv_r

        if abs(lid_rx) > 1e-9:
            R_lid = _rot_xyz_deg(lid_rx, 0.0, 0.0)
            c_l = eye_c_l + dc_l
            c_r = eye_c_r + dc_r
            for mname in ("Eyelid_L", "LidMargin_L"):
                deformed[mname] = (deformed[mname] - c_l) @ R_lid.T + c_l
            for mname in ("Eyelid_R", "LidMargin_R"):
                deformed[mname] = (deformed[mname] - c_r) @ R_lid.T + c_r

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

def generate_cylindrical_uvs(positions: np.ndarray) -> np.ndarray:
    """Compute deterministic normalized cylindrical UVs in [0, 1] from glTF
    Y-up positions ``(N, 3)`` as a fallback when explicit UVs are not supplied."""
    pos = np.asarray(positions, dtype=np.float64)
    if pos.ndim != 2 or pos.shape[1:] != (3,) or not len(pos):
        raise GeometryError(
            f"generate_cylindrical_uvs: positions must have non-empty shape (N, 3), got {pos.shape}"
        )
    center_xz = 0.5 * (pos[:, [0, 2]].min(axis=0) + pos[:, [0, 2]].max(axis=0))
    dx = pos[:, 0] - center_xz[0]
    dz = pos[:, 2] - center_xz[1]
    u = (np.arctan2(dx, dz) / (2.0 * np.pi) + 0.5) % 1.0
    y_min = float(pos[:, 1].min())
    y_span = float(pos[:, 1].max() - y_min)
    if y_span > 1e-8:
        v = (pos[:, 1] - y_min) / y_span
    else:
        x_min = float(pos[:, 0].min())
        x_span = float(pos[:, 0].max() - x_min)
        v = (pos[:, 0] - x_min) / x_span if x_span > 1e-8 else np.zeros(len(pos), dtype=np.float64)
    return np.ascontiguousarray(np.stack([u, v], axis=1), dtype=np.float32)

def _vertex_normals_from_face_normals(
    n_verts: int,
    triangles: np.ndarray,
    face_normals_arr: np.ndarray,
    *,
    coord_mode: str = "frame1",
    prefix: str = "write_glb: ",
    zero_fallback: np.ndarray | None = None,
    dtype: Any = np.float32,
) -> np.ndarray:
    """Validate precomputed face normals, transform into glTF space, and
    accumulate unit per-vertex normals via ``np.bincount``."""
    fn_src = np.asarray(face_normals_arr, dtype=np.float64)
    if fn_src.shape != (len(triangles), 3):
        raise GeometryError(
            f"{prefix}face_normals must have shape ({len(triangles)}, 3), "
            f"got {fn_src.shape}"
        )
    if not np.isfinite(fn_src).all():
        raise GeometryError(f"{prefix}face_normals contain non-finite values")
    if coord_mode == "frame1":
        # export_positions swaps axes 1 and 2 (det = -1) without reversing triangles,
        # so outward glTF normals negate the swapped Frame-1 normal: -S(n).
        fn = -fn_src[:, [0, 2, 1]]
    elif coord_mode == "blender_zup":
        fn = np.stack([-fn_src[:, 0], fn_src[:, 2], fn_src[:, 1]], axis=1)
    else:
        fn = fn_src
    i0, i1, i2 = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    vn = np.empty((n_verts, 3), dtype=np.float64)
    for c in range(3):
        nc = fn[:, c]
        vn[:, c] = (
            np.bincount(i0, weights=nc, minlength=n_verts)
            + np.bincount(i1, weights=nc, minlength=n_verts)
            + np.bincount(i2, weights=nc, minlength=n_verts)
        )
    if zero_fallback is not None:
        ln = np.sqrt(np.einsum("ij,ij->i", vn, vn))[:, None]
        unit = np.where(ln > 1e-12, vn / np.maximum(ln, 1e-12), zero_fallback)
        return np.ascontiguousarray(unit, dtype=dtype)
    return np.ascontiguousarray(_unit_rows(vn), dtype=dtype)


def compute_vertex_normals(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    face_normals: np.ndarray | None = None,
    coord_mode: str = "gltf",
    face_cross: np.ndarray | None = None,
    zero_fallback: tuple[float, float, float] | np.ndarray = (0.0, 1.0, 0.0),
    dtype: Any = np.float32,
    unit_face_normals: bool = False,
    ensure_outward: bool = False,
) -> np.ndarray:
    """Compute unit per-vertex normals on welded canonical topology."""
    pos = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64)
    if pos.ndim != 2 or pos.shape[1:] != (3,) or not len(pos):
        raise GeometryError(f"compute_vertex_normals: positions must have shape (N, 3), got {pos.shape}")
    if tris.ndim != 2 or tris.shape[1:] != (3,) or not len(tris):
        raise GeometryError(f"compute_vertex_normals: triangles must have shape (M, 3), got {tris.shape}")
    if tris.min() < 0 or tris.max() >= len(pos):
        raise GeometryError("compute_vertex_normals: triangle index is outside the vertex array")
    if not np.isfinite(pos).all():
        raise GeometryError("compute_vertex_normals: positions contain non-finite values")

    fallback = np.asarray(zero_fallback, dtype=np.float64)

    if face_normals is not None:
        return _vertex_normals_from_face_normals(
            len(pos),
            tris,
            face_normals,
            coord_mode=coord_mode,
            prefix="compute_vertex_normals: ",
            zero_fallback=fallback,
            dtype=dtype,
        )

    i0, i1, i2 = tris[:, 0], tris[:, 1], tris[:, 2]
    if face_cross is not None:
        fn = np.asarray(face_cross, dtype=np.float64)
    else:
        v0 = pos[i0]
        fn = _cross3(pos[i1] - v0, pos[i2] - v0)
    fn_orient = fn
    if unit_face_normals:
        fl = np.sqrt(np.einsum("ij,ij->i", fn, fn))[:, None]
        fn = np.divide(fn, fl, out=np.zeros_like(fn), where=fl > 1e-15)
    n_v = len(pos)
    vn = np.empty((n_v, 3), dtype=np.float64)
    for c in range(3):
        fc = fn[:, c]
        vn[:, c] = (
            np.bincount(i0, weights=fc, minlength=n_v)
            + np.bincount(i1, weights=fc, minlength=n_v)
            + np.bincount(i2, weights=fc, minlength=n_v)
        )
    ln = np.sqrt(np.einsum("ij,ij->i", vn, vn))[:, None]
    unit = np.where(ln > 1e-12, vn / np.maximum(ln, 1e-12), fallback)
    if ensure_outward:
        tri_centers = (pos[i0] + pos[i1] + pos[i2]) / 3.0
        mesh_center = tri_centers.mean(axis=0)
        if float(np.einsum("ij,ij->i", tri_centers - mesh_center, fn_orient).sum()) < 0.0:
            unit = -unit
    return np.ascontiguousarray(unit, dtype=dtype)

def split_uv_seams(
    positions: np.ndarray,
    triangles: np.ndarray,
    uvs: np.ndarray,
    uv_triangles: np.ndarray,
    normals: np.ndarray | None = None,
    *,
    return_vertex_map: bool = False,
) -> tuple[np.ndarray, ...]:
    """Split canonical vertices along UV seams (and shared-texel mirror folds).

    Must be called AFTER canonical float64 slider deformation and fold-gate
    evaluation. Preserves smooth welded ``normals`` across UV seams while
    deduplicating ``(vertex_idx, uv_idx, uv_handedness)`` corner wedges so
    mirrored shared-texel islands receive clean MikkTSpace handedness.

    Returns ``(wedge_positions, wedge_normals, wedge_uvs, wedge_triangles)``.
    """
    pos = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(triangles)
    uv = np.asarray(uvs, dtype=np.float64)
    uv_tris = np.asarray(uv_triangles)

    if pos.ndim != 2 or pos.shape[1:] != (3,) or not len(pos):
        raise GeometryError(f"split_uv_seams: positions must have non-empty shape (N, 3), got {pos.shape}")
    if not np.isfinite(pos).all():
        raise GeometryError("split_uv_seams: positions contain non-finite values")
    if tris.ndim != 2 or tris.shape[1:] != (3,) or not len(tris):
        raise GeometryError(f"split_uv_seams: triangles must have non-empty shape (M, 3), got {tris.shape}")
    if not np.issubdtype(tris.dtype, np.integer):
        raise GeometryError("split_uv_seams: triangle indices must be integers")
    if tris.min() < 0 or tris.max() >= len(pos):
        raise GeometryError("split_uv_seams: triangle index is outside the vertex array")

    if uv.ndim != 2 or uv.shape[1:] != (2,) or not len(uv):
        raise GeometryError(f"split_uv_seams: uvs must have non-empty shape (K, 2), got {uv.shape}")
    if not np.isfinite(uv).all():
        raise GeometryError("split_uv_seams: uvs contain non-finite values")
    if uv.min() < -1e-6 or uv.max() > 1.0 + 1e-6:
        raise GeometryError(
            f"split_uv_seams: UV coordinates must lie in single [0, 1] tile (no UDIMs); "
            f"got range [{uv.min():.4f}, {uv.max():.4f}]"
        )
    uv = np.clip(uv, 0.0, 1.0)

    if uv_tris.shape != tris.shape:
        raise GeometryError(
            f"split_uv_seams: uv_triangles shape {uv_tris.shape} does not match triangles {tris.shape}"
        )
    if not np.issubdtype(uv_tris.dtype, np.integer):
        raise GeometryError("split_uv_seams: uv_triangles indices must be integers")
    if uv_tris.min() < 0 or uv_tris.max() >= len(uv):
        raise GeometryError("split_uv_seams: uv_triangles index is outside the uvs array")

    if normals is None:
        nrm = compute_vertex_normals(pos, tris)
    else:
        nrm = np.asarray(normals, dtype=np.float32)
        if nrm.shape != pos.shape or not np.isfinite(nrm).all():
            raise GeometryError("split_uv_seams: normals must be finite with shape matching positions")

    can_cache_split = (
        isinstance(triangles, np.ndarray)
        and isinstance(uvs, np.ndarray)
        and isinstance(uv_triangles, np.ndarray)
        and not triangles.flags.writeable
        and not uvs.flags.writeable
        and not uv_triangles.flags.writeable
    )
    split_key = (id(triangles), id(uvs), id(uv_triangles), len(pos))
    if can_cache_split:
        with _CACHE_LOCK:
            cached_id = _UV_SEAM_SPLIT_ID_CACHE.get(split_key)
            if (
                cached_id is not None
                and cached_id[0] is triangles
                and cached_id[1] is uvs
                and cached_id[2] is uv_triangles
            ):
                _, _, _, w_v, wedge_uv_cached, wedge_tris_cached = cached_id
                wedge_pos = np.ascontiguousarray(pos[w_v], dtype=np.float32)
                wedge_nrm = np.ascontiguousarray(nrm[w_v], dtype=np.float32)
                if return_vertex_map:
                    return wedge_pos, wedge_nrm, wedge_uv_cached, wedge_tris_cached, w_v
                return wedge_pos, wedge_nrm, wedge_uv_cached, wedge_tris_cached

    cached_split = None
    if can_cache_split:
        with _CACHE_LOCK:
            uv_entry = _UV_SEAM_SPLIT_CACHE.get(split_key)
            if (
                uv_entry is not None
                and uv_entry[0] is triangles
                and uv_entry[1] is uvs
                and uv_entry[2] is uv_triangles
            ):
                cached_split = uv_entry

    if cached_split is not None:
        _, _, _, w_v, wedge_uv, wedge_tris = cached_split
    else:
        tris_i64 = tris.astype(np.int64, copy=False)
        uv_tris_i64 = uv_tris.astype(np.int64, copy=False)
        uv_c = np.ascontiguousarray(uv, dtype=np.float64)

        # Determine per-triangle UV orientation sign (0 = positive/degenerate, 1 = mirrored negative)
        # so shared-texel mirror seams split cleanly for opposite tangent handedness.
        duv1 = uv_c[uv_tris_i64[:, 1]] - uv_c[uv_tris_i64[:, 0]]
        duv2 = uv_c[uv_tris_i64[:, 2]] - uv_c[uv_tris_i64[:, 0]]
        det = duv1[:, 0] * duv2[:, 1] - duv2[:, 0] * duv1[:, 1]
        mirrored_flag = (det < -1e-12).astype(np.int64)
        corner_mirror = np.repeat(mirrored_flag, 3)

        v_flat = tris_i64.ravel()
        uv_flat = uv_tris_i64.ravel()
        n_uv = np.int64(len(uv_c))
        keys = (v_flat * n_uv + uv_flat) * 2 + corner_mirror
        unique_keys, inverse = np.unique(keys, return_inverse=True)

        pair_keys = unique_keys // 2
        w_v = pair_keys // n_uv
        w_uv = pair_keys % n_uv
        # Keep the first wedge of each canonical vertex in original 0..N-1 order
        # (appending seam-split duplicates after N-1) so canonical indices like
        # base.navel remain valid in exported POSITION/NORMAL buffers.
        first_mask = np.empty(len(w_v), dtype=bool)
        first_mask[0] = True
        first_mask[1:] = w_v[1:] != w_v[:-1]
        if int(first_mask.sum()) == len(pos):
            order = np.concatenate([np.flatnonzero(first_mask), np.flatnonzero(~first_mask)])
            remap = np.empty(len(order), dtype=np.int64)
            remap[order] = np.arange(len(order), dtype=np.int64)
            w_v = w_v[order]
            w_uv = w_uv[order]
            inverse = remap[inverse]
        wedge_uv = np.ascontiguousarray(uv_c[w_uv], dtype=np.float32)
        wedge_tris = np.ascontiguousarray(inverse.reshape(-1, 3), dtype=np.uint32)
        wedge_uv = np.ascontiguousarray(uv[w_uv], dtype=np.float32)
        if can_cache_split:
            w_v.setflags(write=False)
            wedge_uv.setflags(write=False)
            wedge_tris.setflags(write=False)
            with _CACHE_LOCK:
                if len(_UV_SEAM_SPLIT_CACHE) >= _MAX_DERIVED_CACHE_ENTRIES:
                    _UV_SEAM_SPLIT_CACHE.pop(next(iter(_UV_SEAM_SPLIT_CACHE)))
                _UV_SEAM_SPLIT_CACHE[split_key] = (
                    triangles,
                    uvs,
                    uv_triangles,
                    w_v,
                    wedge_uv,
                    wedge_tris,
                )

    wedge_pos = np.ascontiguousarray(pos[w_v], dtype=np.float32)
    wedge_nrm = np.ascontiguousarray(nrm[w_v], dtype=np.float32)
    if can_cache_split:
        with _CACHE_LOCK:
            if len(_UV_SEAM_SPLIT_ID_CACHE) >= _MAX_DERIVED_CACHE_ENTRIES:
                _UV_SEAM_SPLIT_ID_CACHE.pop(next(iter(_UV_SEAM_SPLIT_ID_CACHE)))
            _UV_SEAM_SPLIT_ID_CACHE[split_key] = (
                triangles,
                uvs,
                uv_triangles,
                w_v,
                wedge_uv,
                wedge_tris,
            )
    if return_vertex_map:
        return wedge_pos, wedge_nrm, wedge_uv, wedge_tris, w_v
    return wedge_pos, wedge_nrm, wedge_uv, wedge_tris

def compute_tangents(
    positions: np.ndarray,
    normals: np.ndarray,
    uvs: np.ndarray,
    triangles: np.ndarray,
) -> np.ndarray:
    """Compute MikkTSpace/Lengyel per-vertex TANGENT vectors (VEC4 float32).

    Returns shape ``(N, 4)`` where ``xyz`` is a unit tangent orthogonal to
    ``normals`` and ``w`` in ``{-1.0, +1.0}`` encodes bitangent handedness
    (``B = w * cross(N, T)``).
    """
    pos = np.asarray(positions, dtype=np.float64)
    nrm = np.asarray(normals, dtype=np.float64)

    if pos.ndim != 2 or pos.shape[1:] != (3,) or not len(pos):
        raise GeometryError(f"compute_tangents: positions must have shape (N, 3), got {pos.shape}")
    if nrm.shape != pos.shape:
        raise GeometryError(f"compute_tangents: normals shape {nrm.shape} != positions {pos.shape}")

    uv_cacheable = (
        isinstance(uvs, np.ndarray)
        and isinstance(triangles, np.ndarray)
        and not uvs.flags.writeable
        and not triangles.flags.writeable
    )
    uv_coeffs = None
    if uv_cacheable:
        tkey = (id(uvs), id(triangles))
        with _CACHE_LOCK:
            cand = _TANGENT_UV_CACHE.get(tkey)
            if (
                cand is not None
                and cand["uvs"] is uvs
                and cand["triangles"] is triangles
                and cand["n_verts"] == len(pos)
            ):
                uv_coeffs = cand

    if uv_coeffs is not None:
        if not (np.isfinite(pos).all() and np.isfinite(nrm).all()):
            raise GeometryError("compute_tangents: inputs contain non-finite values")
        i0 = uv_coeffs["i0"]
        i1 = uv_coeffs["i1"]
        i2 = uv_coeffs["i2"]
        a1 = uv_coeffs["a1"]
        b1 = uv_coeffs["b1"]
        a2 = uv_coeffs["a2"]
        b2 = uv_coeffs["b2"]
    else:
        uv = np.asarray(uvs, dtype=np.float64)
        tris = np.asarray(triangles)
        if uv.shape != (len(pos), 2):
            raise GeometryError(f"compute_tangents: uvs shape {uv.shape} != ({len(pos)}, 2)")
        if tris.ndim != 2 or tris.shape[1:] != (3,) or not len(tris):
            raise GeometryError(f"compute_tangents: triangles must have shape (M, 3), got {tris.shape}")
        if not np.issubdtype(tris.dtype, np.integer):
            raise GeometryError("compute_tangents: triangle indices must be integers")
        if tris.min() < 0 or tris.max() >= len(pos):
            raise GeometryError("compute_tangents: triangle index is outside the vertex array")
        if not (np.isfinite(pos).all() and np.isfinite(nrm).all() and np.isfinite(uv).all()):
            raise GeometryError("compute_tangents: inputs contain non-finite values")

        tris_i64 = tris.astype(np.int64, copy=False)
        i0, i1, i2 = tris_i64[:, 0], tris_i64[:, 1], tris_i64[:, 2]
        uv0 = uv[i0]
        duv1_0 = uv[i1, 0] - uv0[:, 0]
        duv1_1 = uv[i1, 1] - uv0[:, 1]
        duv2_0 = uv[i2, 0] - uv0[:, 0]
        duv2_1 = uv[i2, 1] - uv0[:, 1]

        det = duv1_0 * duv2_1 - duv2_0 * duv1_1
        valid = np.abs(det) > 1e-12
        inv_det = np.where(valid, 1.0 / np.where(valid, det, 1.0), 0.0)
        a1 = duv2_1 * inv_det
        b1 = duv1_1 * inv_det
        a2 = duv1_0 * inv_det
        b2 = duv2_0 * inv_det
        if uv_cacheable:
            i0_c = np.ascontiguousarray(i0)
            i1_c = np.ascontiguousarray(i1)
            i2_c = np.ascontiguousarray(i2)
            for arr in (i0_c, i1_c, i2_c, a1, b1, a2, b2):
                arr.setflags(write=False)
            with _CACHE_LOCK:
                if len(_TANGENT_UV_CACHE) >= _MAX_DERIVED_CACHE_ENTRIES:
                    _TANGENT_UV_CACHE.pop(next(iter(_TANGENT_UV_CACHE)))
                _TANGENT_UV_CACHE[tkey] = {
                    "uvs": uvs,
                    "triangles": triangles,
                    "n_verts": len(pos),
                    "i0": i0_c,
                    "i1": i1_c,
                    "i2": i2_c,
                    "a1": a1,
                    "b1": b1,
                    "a2": a2,
                    "b2": b2,
                }

    nrm_len = np.sqrt(nrm[:, 0] ** 2 + nrm[:, 1] ** 2 + nrm[:, 2] ** 2)
    valid_n = nrm_len > 1e-12
    nrm = np.where(valid_n[:, None], nrm / np.where(valid_n, nrm_len, 1.0)[:, None], np.array([0.0, 1.0, 0.0]))

    n_v = len(pos)
    tan1 = np.empty((n_v, 3), dtype=np.float64)
    tan2 = np.empty((n_v, 3), dtype=np.float64)
    for c in range(3):
        pc = np.ascontiguousarray(pos[:, c])
        p0c = pc[i0]
        e1c = pc[i1] - p0c
        e2c = pc[i2] - p0c
        sc = a1 * e1c - b1 * e2c
        tc = a2 * e2c - b2 * e1c
        tan1[:, c] = (
            np.bincount(i0, weights=sc, minlength=n_v)
            + np.bincount(i1, weights=sc, minlength=n_v)
            + np.bincount(i2, weights=sc, minlength=n_v)
        )
        tan2[:, c] = (
            np.bincount(i0, weights=tc, minlength=n_v)
            + np.bincount(i1, weights=tc, minlength=n_v)
            + np.bincount(i2, weights=tc, minlength=n_v)
        )

    dot_nt = nrm[:, 0] * tan1[:, 0] + nrm[:, 1] * tan1[:, 1] + nrm[:, 2] * tan1[:, 2]
    t_ortho = tan1 - nrm * dot_nt[:, None]
    t_len = np.sqrt(t_ortho[:, 0] ** 2 + t_ortho[:, 1] ** 2 + t_ortho[:, 2] ** 2)

    good = t_len > 1e-8
    t_unit = t_ortho / np.where(good, t_len, 1.0)[:, None]
    if not np.all(good):
        bad = ~good
        nb = nrm[bad]
        ref = np.where(np.abs(nb[:, 0:1]) < 0.9, np.array([1.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0]))
        fb = _cross3(nb, ref)
        fb /= np.maximum(np.linalg.norm(fb, axis=1, keepdims=True), 1e-12)
        t_unit[bad] = fb

    cross_nt = _cross3(nrm, t_unit)
    dot_ct = cross_nt[:, 0] * tan2[:, 0] + cross_nt[:, 1] * tan2[:, 1] + cross_nt[:, 2] * tan2[:, 2]
    handed = np.where(good & (dot_ct < 0.0), -1.0, 1.0)
    out = np.empty((n_v, 4), dtype=np.float32)
    out[:, :3] = t_unit
    out[:, 3] = handed
    return out

def build_gltf_material_spec(
    record: object,
    *,
    name: str | None = None,
    base_color_hex: str | None = None,
    roughness: float | None = None,
    coat_weight: float | None = None,
    sheen_tint_hex: str | None = None,
    anisotropy_strength: float | None = None,
    anisotropy_rotation_rad: float | None = None,
    base_color_png: bytes | None = None,
    metallic_roughness_png: bytes | None = None,
    normal_png: bytes | None = None,
) -> dict:
    """Build a calibrated material descriptor for :func:`write_glb` from a
    :class:`~core.materials.MaterialRecord` and character overrides."""
    from .materials import is_hex_color, srgb_hex_to_linear, srgb_hex_to_rgb01, srgb_to_linear_channel

    mat_name = name or getattr(record, "id", "material")
    hex_col = base_color_hex if is_hex_color(base_color_hex) else record.default_base_color_hex()
    rough_val = float(roughness if roughness is not None else record.default_roughness())
    coat_w = float(coat_weight if coat_weight is not None else record.coat_weight())
    coat_r = float(record.coat_roughness())
    sheen_w = float(record.sheen_weight())
    sheen_r = float(record.sheen_roughness())
    aniso_s = float(
        anisotropy_strength if anisotropy_strength is not None else record.anisotropy_strength()
    )
    aniso_rot = float(
        anisotropy_rotation_rad
        if anisotropy_rotation_rad is not None
        else record.anisotropy_rotation_rad()
    )
    ior_val = float(record.ior())
    spec_val = float(record.specular_level())
    trans_w = float(record.transmission_weight())
    alpha_mode = str(record.alpha_mode())
    alpha_cutoff = record.alpha_cutoff()
    double_sided = bool(record.double_sided())
    normal_scale = float(record.normal_strength())

    if base_color_png is not None:
        # Baked baseColorTexture already encodes base sRGB colour + markings
        base_factor = [1.0, 1.0, 1.0, 1.0]
    else:
        r_l, g_l, b_l = srgb_hex_to_linear(hex_col)
        base_factor = [round(r_l, 6), round(g_l, 6), round(b_l, 6), 1.0]

    rough_factor = 1.0 if metallic_roughness_png is not None else round(rough_val, 4)

    pbr_mr: dict = {
        "baseColorFactor": base_factor,
        "metallicFactor": 0.0,
        "roughnessFactor": rough_factor,
    }
    extensions: dict = {}
    if abs(ior_val - 1.5) > 1e-4:
        extensions["KHR_materials_ior"] = {"ior": round(ior_val, 4)}
    extensions["KHR_materials_specular"] = {"specularFactor": round(spec_val, 4)}

    if sheen_w > 0.0:
        if is_hex_color(sheen_tint_hex) and sheen_tint_hex.upper() != "#FFFFFF":
            sr, sg, sb = srgb_hex_to_linear(sheen_tint_hex)
        else:
            # FUR_SHADING.md §2.2: guard-hair highlight tint of the coat, never white
            br, bg, bb = srgb_hex_to_rgb01(hex_col)
            hr = min(0.94, br + 0.30 * (0.94 - br))
            hg = min(0.92, bg + 0.30 * (0.92 - bg))
            hb = min(0.88, bb + 0.30 * (0.88 - bb))
            sr, sg, sb = (
                srgb_to_linear_channel(hr),
                srgb_to_linear_channel(hg),
                srgb_to_linear_channel(hb),
            )
        extensions["KHR_materials_sheen"] = {
            "sheenColorFactor": [
                round(sr * sheen_w, 5),
                round(sg * sheen_w, 5),
                round(sb * sheen_w, 5),
            ],
            "sheenRoughnessFactor": round(sheen_r, 4),
        }

    if coat_w > 0.0:
        extensions["KHR_materials_clearcoat"] = {
            "clearcoatFactor": round(coat_w, 4),
            "clearcoatRoughnessFactor": round(coat_r, 4),
        }

    if trans_w > 0.0:
        extensions["KHR_materials_transmission"] = {
            "transmissionFactor": round(trans_w, 4),
        }

    if aniso_s > 0.0:
        extensions["KHR_materials_anisotropy"] = {
            "anisotropyStrength": round(aniso_s, 4),
            "anisotropyRotation": round(aniso_rot, 5),
        }

    spec: dict = {
        "name": mat_name,
        "pbrMetallicRoughness": pbr_mr,
    }
    if extensions:
        spec["extensions"] = extensions
    if alpha_mode != "OPAQUE":
        spec["alphaMode"] = alpha_mode
        if alpha_mode == "MASK" and alpha_cutoff is not None:
            spec["alphaCutoff"] = round(float(alpha_cutoff), 4)
    spec["doubleSided"] = double_sided
    if base_color_png is not None:
        spec["_base_color_png"] = base_color_png
    if metallic_roughness_png is not None:
        spec["_metallic_roughness_png"] = metallic_roughness_png
    if normal_png is not None and normal_scale > 0.0:
        spec["_normal_png"] = normal_png
        spec["_normal_scale"] = round(max(normal_scale, 0.05), 4)
    return spec


def _validate_and_prepare_mesh(
    name: str,
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    coord_mode: str = "frame1",
    uvs: np.ndarray | None = None,
    face_normals: np.ndarray | None = None,
    normals: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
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
        # Convert Blender Z-up [+X left, +Y forward, +Z up] -> glTF [+X left, +Z(+Y), +Y(+Z)]
        # (det = -1); reverse triangle winding to preserve outward right-handed normals.
        converted = export_head_positions(source_positions)
        source_triangles = source_triangles[:, [0, 2, 1]]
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
    if uvs is not None:
        uv_arr = np.ascontiguousarray(uvs, dtype=np.float32)
        if uv_arr.ndim != 2 or uv_arr.shape != (n_v, 2):
            raise GeometryError(
                f"write_glb ({name}): uvs must have shape ({n_v}, 2), got {uv_arr.shape}"
            )
        if not np.isfinite(uv_arr).all():
            raise GeometryError(
                f"write_glb ({name}): uvs contain non-finite values (NaN or infinity)"
            )
    else:
        uv_arr = generate_cylindrical_uvs(pos)
    if normals is not None:
        nrm_arr = np.asarray(normals, dtype=np.float64)
        if nrm_arr.ndim != 2 or nrm_arr.shape != pos.shape:
            raise GeometryError(
                f"write_glb ({name}): normals must have shape {pos.shape}, got {nrm_arr.shape}"
            )
        if not np.isfinite(nrm_arr).all():
            raise GeometryError(
                f"write_glb ({name}): normals contain non-finite values"
            )
        vn = np.ascontiguousarray(nrm_arr, dtype=np.float32)
        return pos, vn, uv_arr, idx
    i0, i1, i2 = idx[:, 0], idx[:, 1], idx[:, 2]
    if face_normals is not None:
        fn_src = np.asarray(face_normals, dtype=np.float64)
        if fn_src.shape != (len(source_triangles), 3):
            raise GeometryError(
                f"write_glb ({name}): face_normals must have shape ({len(source_triangles)}, 3), "
                f"got {fn_src.shape}"
            )
        if not np.isfinite(fn_src).all():
            raise GeometryError(f"write_glb ({name}): face_normals contain non-finite values")
        if coord_mode == "frame1":
            # export_positions swaps axes 1 and 2 (det = -1) without reversing triangles,
            # so outward glTF normals negate the swapped Frame-1 normal: -S(n).
            fn = -fn_src[:, [0, 2, 1]]
        elif coord_mode == "blender_zup":
            fn = fn_src[:, [0, 2, 1]]
        else:
            fn = fn_src
    else:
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
    return pos, vn, uv_arr, idx


def build_head_morph_targets(
    head_base: BasePackage,
    slider_registry: Any,
    workspace_root: str | Path,
    *,
    target_ids: tuple[str, ...] | None = None,
) -> dict[str, list[tuple[str, np.ndarray]]]:
    """Build named glTF morph target delta lists (in Blender Z-up metres,
    converted to glTF by ``write_glb``) for blink and FACS expression sliders."""
    if target_ids is None:
        target_ids = (
            "expr.lid.blink",
            "expr.brow.inner_raise",
            "expr.brow.outer_raise",
            "expr.brow.lower",
            "expr.lid.raise",
            "expr.lid.tighten",
            "expr.cheek.raise",
            "expr.nose.wrinkle",
            "expr.lip.lift",
            "expr.muzzle.whisker_pad",
            "expr.lip.corner_pull",
            "expr.lip.corner_depress",
            "expr.lip.pucker",
            "expr.lip.tighten",
            "expr.lip.stretch",
            "expr.chin.raise",
            "expr.lip.lower_depress",
        )
    per_mesh: dict[str, list[tuple[str, np.ndarray]]] = {}
    for sid in target_ids:
        rec = slider_registry.find(sid)
        inst = (rec.instances or {}).get(head_base.id) if rec else None
        if inst is None or "arrays" not in inst:
            continue
        hfld = load_head_instance(sid, inst, head_base, workspace_root)
        for mname in ("TissueHead", "Jaw", "Ear_L", "Ear_R"):
            if mname in hfld.mesh_deltas:
                per_mesh.setdefault(mname, []).append((sid, hfld.mesh_deltas[mname]))
    return per_mesh


def _closed_loft_tube(
    centers: np.ndarray,
    radii_x: np.ndarray,
    radii_y: np.ndarray,
    *,
    sides: int = 16,
) -> tuple[np.ndarray, np.ndarray]:
    """Build a watertight, outward-wound closed lofted tube in glTF Y-up coords."""
    centers = np.asarray(centers, dtype=np.float64)
    rx = np.asarray(radii_x, dtype=np.float64)
    ry = np.asarray(radii_y, dtype=np.float64)
    m = len(centers)
    if m < 2:
        raise GeometryError("_closed_loft_tube requires at least 2 stations")

    # Compute smooth tangents and orthonormal frames via parallel transport.
    tangents = np.zeros((m, 3), dtype=np.float64)
    tangents[0] = centers[1] - centers[0]
    tangents[-1] = centers[-1] - centers[-2]
    if m > 2:
        tangents[1:-1] = centers[2:] - centers[:-2]
    tnorm = np.linalg.norm(tangents, axis=1, keepdims=True)
    tangents = np.where(tnorm > 1e-12, tangents / np.maximum(tnorm, 1e-12), np.array([0.0, -1.0, 0.0]))

    # Initial reference normal
    t0 = tangents[0]
    ref = np.array([1.0, 0.0, 0.0]) if abs(t0[0]) < 0.85 else np.array([0.0, 1.0, 0.0])
    u = np.cross(t0, ref)
    u /= max(float(np.linalg.norm(u)), 1e-12)
    v = np.cross(t0, u)
    v /= max(float(np.linalg.norm(v)), 1e-12)

    angles = np.linspace(0.0, 2.0 * np.pi, sides, endpoint=False)
    cos_a = np.cos(angles)
    sin_a = np.sin(angles)

    rings = np.empty((m, sides, 3), dtype=np.float64)
    for k in range(m):
        tk = tangents[k]
        if k > 0:
            # Project previous u onto plane orthogonal to tk
            u_proj = u - np.dot(u, tk) * tk
            un = float(np.linalg.norm(u_proj))
            if un > 1e-9:
                u = u_proj / un
            else:
                ref_k = np.array([1.0, 0.0, 0.0]) if abs(tk[0]) < 0.85 else np.array([0.0, 1.0, 0.0])
                u = np.cross(tk, ref_k)
                u /= max(float(np.linalg.norm(u)), 1e-12)
            v = np.cross(tk, u)
            v /= max(float(np.linalg.norm(v)), 1e-12)
        rings[k] = (
            centers[k][None, :]
            + (rx[k] * cos_a)[:, None] * u[None, :]
            + (ry[k] * sin_a)[:, None] * v[None, :]
        )

    start_bevel_off = max(min(rx[0], ry[0]) * 0.25, 0.004)
    start_cap_off = max(min(rx[0], ry[0]) * 0.48, 0.008)
    end_bevel_off = max(min(rx[-1], ry[-1]) * 0.25, 0.004)
    end_cap_off = max(min(rx[-1], ry[-1]) * 0.48, 0.008)

    start_bevel = (
        (centers[0] - tangents[0] * start_bevel_off)[None, :]
        + 0.62 * (rings[0] - centers[0][None, :])
    )
    end_bevel = (
        (centers[-1] + tangents[-1] * end_bevel_off)[None, :]
        + 0.62 * (rings[-1] - centers[-1][None, :])
    )
    start_cap = centers[0] - tangents[0] * start_cap_off
    end_cap = centers[-1] + tangents[-1] * end_cap_off

    all_rings = np.concatenate([start_bevel[None, :, :], rings, end_bevel[None, :, :]], axis=0)
    m_all = len(all_rings)
    verts = np.vstack([all_rings.reshape(-1, 3), start_cap[None, :], end_cap[None, :]])
    start_idx = m_all * sides
    end_idx = m_all * sides + 1

    tris: list[tuple[int, int, int]] = []
    for k in range(m_all - 1):
        b0 = k * sides
        b1 = (k + 1) * sides
        for j in range(sides):
            jn = (j + 1) % sides
            tris.append((b0 + j, b1 + j, b1 + jn))
            tris.append((b0 + j, b1 + jn, b0 + jn))
    for j in range(sides):
        jn = (j + 1) % sides
        tris.append((start_idx, j, jn))
        b_last = (m_all - 1) * sides
        tris.append((end_idx, b_last + jn, b_last + j))

    tri_arr = np.asarray(tris, dtype=np.int64)
    if signed_volume(verts, tri_arr) < 0.0:
        tri_arr = tri_arr[:, [0, 2, 1]]
    return verts, tri_arr


def build_plan_lower_body(
    body_plan: str,
    leg_style: str = "plantigrade",
    plan_sliders: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Build watertight modular lower-body + collar meshes in glTF Y-up space.

    Returns a dict with:
      - ``meshes``: ``{node_name: (positions_gltf, triangles)}``
      - ``torso_offset_y``: vertical shift (metres) for hm08 upper body if used
      - ``head_mount_override``: optional Frame-1 ``{"translation": [x, depth, height]}``
      - ``ground_y``: minimum Y across all generated plan meshes (0.0)
      - ``barrel_pitch_rad``: barrel pitch angle for quadruped plans
    """
    ps = plan_sliders or {}
    fore_scale = float(ps.get("plan.foreleg.length", 1.0))
    hind_scale = float(ps.get("plan.hindleg.length", 1.0))
    serpent_len = float(ps.get("serpent.length", 1.0))
    serpent_girth = float(ps.get("serpent.girth", 1.0))

    meshes: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    barrel_pitch_rad = 0.0
    torso_offset_y = 0.0
    head_mount_override: dict[str, Any] | None = None

    if body_plan == "plan.quadruped_taur":
        fore_drop = 0.96 * fore_scale
        hind_drop = 0.96 * hind_scale
        barrel_span = 0.86
        barrel_pitch_rad = float(np.arctan2(fore_drop - hind_drop, barrel_span))
        z_front = 0.14
        z_rear = z_front - barrel_span

        # Fitted barrel collar at the taur pelvis/barrel junction
        collar_c = np.array([
            [0.0, fore_drop + 0.12, 0.02],
            [0.0, fore_drop + 0.04, 0.01],
            [0.0, fore_drop - 0.05, -0.02],
        ])
        meshes["plan_collar"] = _closed_loft_tube(
            collar_c, np.array([0.19, 0.23, 0.24]), np.array([0.16, 0.21, 0.22]), sides=18
        )

        # Horizontal equine barrel (pitched between fore_drop and hind_drop)
        ts = np.linspace(0.0, 1.0, 7)
        barrel_c = np.stack([
            np.zeros_like(ts),
            fore_drop * (1.0 - ts) + hind_drop * ts - 0.02,
            (z_front + 0.08) * (1.0 - ts) + (z_rear - 0.08) * ts,
        ], axis=1)
        barrel_rx = np.array([0.21, 0.25, 0.24, 0.23, 0.24, 0.25, 0.20])
        barrel_ry = np.array([0.20, 0.26, 0.27, 0.25, 0.25, 0.26, 0.20])
        meshes["plan_barrel"] = _closed_loft_tube(barrel_c, barrel_rx, barrel_ry, sides=18)

        # Independent foreleg and hindleg pairs grounded at y = 0
        for side_name, sx in (("L", 0.17), ("R", -0.17)):
            f_y = np.array([fore_drop - 0.04, fore_drop * 0.62, fore_drop * 0.30, 0.05, 0.018])
            f_z = np.array([z_front, z_front + 0.02, z_front - 0.01, z_front + 0.02, z_front + 0.03])
            f_c = np.stack([np.full(5, sx), f_y, f_z], axis=1)
            f_r = np.array([0.085, 0.062, 0.046, 0.042, 0.050])
            meshes[f"plan_foreleg_{side_name}"] = _closed_loft_tube(f_c, f_r, f_r, sides=14)

            h_y = np.array([hind_drop - 0.04, hind_drop * 0.64, hind_drop * 0.34, 0.05, 0.018])
            h_z = np.array([z_rear, z_rear + 0.06, z_rear - 0.07, z_rear - 0.01, z_rear + 0.01])
            h_c = np.stack([np.full(5, sx), h_y, h_z], axis=1)
            h_r = np.array([0.095, 0.068, 0.048, 0.044, 0.052])
            meshes[f"plan_hindleg_{side_name}"] = _closed_loft_tube(h_c, h_r, h_r, sides=14)

        tail_c = np.array([
            [0.0, hind_drop + 0.02, z_rear - 0.08],
            [0.0, hind_drop - 0.12, z_rear - 0.26],
            [0.0, max(0.18, hind_drop - 0.38), z_rear - 0.36],
        ])
        meshes["plan_tail"] = _closed_loft_tube(
            tail_c, np.array([0.048, 0.056, 0.028]), np.array([0.048, 0.056, 0.028]), sides=12
        )
        torso_offset_y = fore_drop - 0.96

    elif body_plan == "plan.quadruped_feral":
        fore_drop = 0.78 * fore_scale
        hind_drop = 0.78 * hind_scale
        barrel_span = 0.84
        barrel_pitch_rad = float(np.arctan2(fore_drop - hind_drop, barrel_span))
        z_front = 0.42
        z_rear = z_front - barrel_span

        ts = np.linspace(0.0, 1.0, 7)
        barrel_c = np.stack([
            np.zeros_like(ts),
            fore_drop * (1.0 - ts) + hind_drop * ts,
            (z_front + 0.06) * (1.0 - ts) + (z_rear - 0.06) * ts,
        ], axis=1)
        barrel_rx = np.array([0.19, 0.22, 0.21, 0.18, 0.19, 0.20, 0.16])
        barrel_ry = np.array([0.19, 0.24, 0.23, 0.19, 0.19, 0.21, 0.16])
        meshes["plan_barrel"] = _closed_loft_tube(barrel_c, barrel_rx, barrel_ry, sides=18)

        # Horizontal neck collar at forequarters for species head mount
        neck_c = np.array([
            [0.0, fore_drop + 0.04, z_front + 0.02],
            [0.0, fore_drop + 0.14, z_front + 0.14],
            [0.0, fore_drop + 0.22, z_front + 0.26],
        ])
        meshes["plan_collar"] = _closed_loft_tube(
            neck_c, np.array([0.14, 0.12, 0.105]), np.array([0.15, 0.12, 0.105]), sides=16
        )

        is_digi = leg_style == "digitigrade"
        for side_name, sx in (("L", 0.15), ("R", -0.15)):
            f_y = np.array([fore_drop - 0.03, fore_drop * 0.58, fore_drop * 0.26, 0.055, 0.018])
            f_z = np.array([z_front, z_front - 0.03, z_front + (0.04 if is_digi else 0.01), z_front + 0.03, z_front + 0.035])
            f_c = np.stack([np.full(5, sx), f_y, f_z], axis=1)
            f_r = np.array([0.074, 0.054, 0.042, 0.040, 0.041])
            meshes[f"plan_foreleg_{side_name}"] = _closed_loft_tube(f_c, f_r, f_r, sides=14)

            h_y = np.array([hind_drop - 0.03, hind_drop * 0.62, hind_drop * 0.30, 0.04, 0.016])
            h_z = np.array([z_rear, z_rear + 0.07, z_rear - (0.08 if is_digi else 0.03), z_rear - 0.01, z_rear + 0.02])
            h_c = np.stack([np.full(5, sx), h_y, h_z], axis=1)
            h_r = np.array([0.084, 0.060, 0.044, 0.040, 0.048])
            meshes[f"plan_hindleg_{side_name}"] = _closed_loft_tube(h_c, h_r, h_r, sides=14)

        tail_c = np.array([
            [0.0, hind_drop + 0.02, z_rear - 0.05],
            [0.0, hind_drop - 0.06, z_rear - 0.30],
            [0.0, max(0.14, hind_drop - 0.16), z_rear - 0.55],
        ])
        meshes["plan_tail"] = _closed_loft_tube(
            tail_c, np.array([0.052, 0.062, 0.026]), np.array([0.052, 0.062, 0.026]), sides=12
        )
        head_mount_override = {"translation": [0.0, z_front + 0.30, fore_drop + 0.24]}

    elif body_plan == "plan.naga":
        base_rad = 0.165 * serpent_girth
        total_len = 2.8 * serpent_len
        pelvis_y = 0.94

        # Fitted pelvic girdle/collar bridging hm08 upper torso to serpent column
        collar_c = np.array([
            [0.0, pelvis_y + 0.10, 0.0],
            [0.0, pelvis_y, 0.0],
            [0.0, pelvis_y - 0.12, -0.02],
        ])
        meshes["plan_collar"] = _closed_loft_tube(
            collar_c,
            np.array([0.185, max(0.18, base_rad * 1.06), base_rad * 1.02]),
            np.array([0.145, max(0.15, base_rad * 0.96), base_rad * 0.96]),
            sides=20,
        )

        # Segmented serpent column descending smoothly to ventral ground contact at y = 0
        n_st = 24
        s_t = np.linspace(0.0, 1.0, n_st)
        radii = base_rad * (1.0 - 0.80 * (s_t ** 1.25))
        radii = np.maximum(radii, 0.024)
        # Smoothly ease from pelvis_y down to ventral ground contact (y = radii[k]),
        # then coil continuously backward along -Z without kinks or self-folds.
        y_vals = np.empty(n_st, dtype=np.float64)
        z_vals = np.empty(n_st, dtype=np.float64)
        x_vals = np.empty(n_st, dtype=np.float64)
        z_join = -0.58 * serpent_len
        for k, t_k in enumerate(s_t):
            if t_k <= 0.42:
                u = t_k / 0.42
                ease = u * u * (3.0 - 2.0 * u)
                y_vals[k] = pelvis_y * (1.0 - ease) + radii[k] * ease
                z_vals[k] = z_join * (u * u)
                x_vals[k] = 0.0
            else:
                u = (t_k - 0.42) / 0.58
                y_vals[k] = radii[k]
                z_vals[k] = z_join - 0.52 * total_len * u
                x_vals[k] = 0.24 * np.sin(u * 1.6 * np.pi) * (1.0 - 0.30 * u) * min(1.0, u * 2.5)
        serp_c = np.stack([x_vals, y_vals, z_vals], axis=1)
        meshes["plan_serpent"] = _closed_loft_tube(serp_c, radii, radii * 0.92, sides=20)

    # Shift all generated plan meshes so the lowest vertex sits at y = 0.0
    ground_y = 0.0
    if meshes:
        min_y = min(float(v[:, 1].min()) for v, _ in meshes.values())
        if abs(min_y) > 1e-6:
            shift = np.array([0.0, -min_y, 0.0], dtype=np.float64)
            meshes = {k: (v + shift, t) for k, (v, t) in meshes.items()}
            torso_offset_y -= min_y
            if head_mount_override is not None:
                head_mount_override["translation"][2] -= min_y
        ground_y = min(float(v[:, 1].min()) for v, _ in meshes.values())

    return {
        "meshes": meshes,
        "torso_offset_y": float(torso_offset_y),
        "head_mount_override": head_mount_override,
        "ground_y": float(ground_y),
        "barrel_pitch_rad": float(barrel_pitch_rad),
    }


def _pack_glb_prefix(gltf: dict[str, Any], bin_byte_length: int) -> bytes:
    """Build the 4-byte-aligned GLB v2 header, JSON chunk, and BIN chunk header."""
    raw_json = _json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_pad = b" " * (-len(raw_json) % 4)
    json_len = len(raw_json) + len(json_pad)
    total = 12 + 8 + json_len + 8 + bin_byte_length
    return b"".join((
        struct.pack("<4sII", b"glTF", 2, total),
        struct.pack("<I4s", json_len, b"JSON"),
        raw_json,
        json_pad,
        struct.pack("<I4s", bin_byte_length, b"BIN\x00"),
    ))


def pack_glb(gltf: dict[str, Any], bin_blob: bytes | bytearray | memoryview) -> bytes:
    """Pack a glTF 2.0 JSON dict and BIN payload into 4-byte-aligned GLB bytes."""
    bin_bytes = bytes(bin_blob)
    bin_pad = b"\x00" * (-len(bin_bytes) % 4)
    bin_len = len(bin_bytes) + len(bin_pad)
    return b"".join((_pack_glb_prefix(gltf, bin_len), bin_bytes, bin_pad))


def write_glb(
    path: str | Path,
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    face_normals: np.ndarray | None = None,
    normals: np.ndarray | None = None,
    material: dict[str, Any] | None = None,
    node_name: str | None = None,
    mesh_name: str = "body",
    generator: str = "AnthroForge core.geometry",
    uvs: np.ndarray | None = None,
    uv_triangles: np.ndarray | None = None,
    tangents: np.ndarray | None = None,
    materials: list[dict] | None = None,
    primitives: list[dict] | None = None,
    compute_missing_tangents: bool = True,
    head_meshes: dict[str, tuple[np.ndarray, ...]] | None = None,
    head_morph_targets: dict[str, list[Any]] | None = None,
    head_mount: dict[str, Any] | None = None,
    extra_meshes: dict[str, tuple[np.ndarray, np.ndarray]] | None = None,
    include_body: bool = True,
    export_scale: float = 1.0,
    include_skin: bool = False,
    materials_spec: dict[str, Any] | None = None,
    fur_profile: dict[str, Any] | None = None,
    part_meshes: list[dict[str, Any]] | None = None,
    fur_meshes: list[dict[str, Any]] | None = None,
    head_material_map: dict[str, int] | None = None,
    extras: dict[str, Any] | None = None,
    skin: dict[str, Any] | None = None,
    skin_joints: np.ndarray | None = None,
    skin_weights: np.ndarray | None = None,
    joint_positions: np.ndarray | None = None,
    joint_names: list[str] | tuple[str, ...] | None = None,
    joint_parents: list[int | None] | tuple[int | None, ...] | None = None,
    morph_targets: list[dict[str, Any]] | list[tuple[str, np.ndarray]] | dict[str, np.ndarray] | None = None,
    morph_weights: list[float] | None = None,
    extra_primitives: list[dict[str, Any]] | None = None,
    colors: np.ndarray | None = None,
    convert_frame1: bool = True,
    ground: bool = False,
) -> Path:
    """Write a self-contained binary glTF 2.0 (GLB) file.

    Backward-compatible with ``write_glb(path, positions, triangles)`` (writes
    ``POSITION``, ``NORMAL``, ``TEXCOORD_0`` via cylindrical fallback when
    ``uvs`` is ``None``, and ``uint32`` ``indices``). Supports UV seam
    splitting, MikkTSpace ``TANGENT`` (``VEC4``) attributes, embedded PNG PBR
    textures and ratified ``KHR_materials_*`` extensions (stripping
    ``KHR_materials_anisotropy`` when ``TANGENT`` or ``normalTexture`` is
    missing), single-armature 36-bone glTF ``skins`` (via ``skin`` dict or
    ``skin_joints``/``skin_weights``/``joint_positions``/``joint_names``/
    ``joint_parents``), float32
    ``morph_targets`` (either ``list[dict]`` in glTF Y-up axes or
    ``list[tuple[str, ndarray]]`` / ``dict[str, ndarray]`` in Frame-1 axes with
    solver residue ``<= 1e-7 m`` zeroed before float32 cast), attached modular
    ``extra_primitives`` / ``part_meshes`` / ``fur_meshes``, grounding
    (``ground=True``), uniform metric scaling (``export_scale``), multi-node
    ``head_meshes`` with optional glTF 2.0 named ``head_morph_targets``
    (``targets``, ``weights``, ``extras.targetNames``), modular body-plan
    ``extra_meshes`` (with optional ``include_body=False``), and optional
    ``asset.extras`` metadata (e.g. conformance and licence provenance).
    Optional keyword-only overrides ``normals``, ``material``,
    ``node_name``, ``mesh_name``, and ``generator`` customize primary
    mesh metadata without changing default output.
    """
    import copy
    import hashlib

    scale = float(export_scale)
    if not np.isfinite(scale) or scale <= 0.0:
        raise GeometryError(f"write_glb: export_scale must be finite and > 0, got {export_scale!r}")

    # Determine grounding offset before export (axis 2 for Frame-1, axis 1 for Y-up)
    y_ground_shift = 0.0
    if ground:
        src_root_pos = np.asarray(positions, dtype=np.float64)
        if src_root_pos.ndim == 2 and src_root_pos.shape[1] == 3 and len(src_root_pos):
            y_ground_shift = float(src_root_pos[:, 2 if convert_frame1 else 1].min())

    # Normalize legacy/prebaked joint_* kwargs into the unified `skin` dict when `skin` is omitted
    if (
        skin is None
        and joint_positions is not None
        and joint_names is not None
        and joint_parents is not None
        and (
            (skin_joints is not None and skin_weights is not None)
            or (
                primitives is not None
                and any(
                    (
                        p.get("skin_joints") is not None
                        and p.get("skin_weights") is not None
                    )
                    or (
                        p.get("joints_0") is not None
                        and p.get("weights_0") is not None
                    )
                    for p in primitives
                )
            )
        )
    ):
        jp_in = np.asarray(joint_positions, dtype=np.float64)
        n_joints = len(joint_names)
        if jp_in.shape != (n_joints, 3) or len(joint_parents) != n_joints:
            raise GeometryError(
                f"write_glb: joint_positions {jp_in.shape} and joint_parents ({len(joint_parents)}) "
                f"must match joint_names ({n_joints})"
            )
        if not np.isfinite(jp_in).all():
            raise GeometryError("write_glb: joint_positions contain non-finite values")
        jp_yup = export_positions(jp_in).astype(np.float64) if convert_frame1 else jp_in.copy()
        if ground:
            jp_yup[:, 1] -= y_ground_shift
        if scale != 1.0:
            jp_yup *= scale
        b_names = [str(n) for n in joint_names]
        b_parents = {
            b_names[j]: (None if joint_parents[j] is None else b_names[int(joint_parents[j])])
            for j in range(n_joints)
        }
        b_local = {}
        for j in range(n_joints):
            pj = joint_parents[j]
            lt = jp_yup[j] if pj is None else (jp_yup[j] - jp_yup[int(pj)])
            b_local[b_names[j]] = [float(lt[0]), float(lt[1]), float(lt[2])]
        ibms_arr = np.zeros((n_joints, 16), dtype=np.float32)
        ibms_arr[:, 0] = 1.0
        ibms_arr[:, 5] = 1.0
        ibms_arr[:, 10] = 1.0
        ibms_arr[:, 15] = 1.0
        ibms_arr[:, 12:15] = (-jp_yup).astype(np.float32)
        skin = {
            "bone_names": b_names,
            "parents": b_parents,
            "local_translations": b_local,
            "inverse_bind_matrices": ibms_arr,
            "joints_0": skin_joints,
            "weights_0": skin_weights,
        }

    from .rig import (
        build_pbr_materials,
        compute_body_skin_weights,
        compute_head_mesh_skin_weights,
        compute_rig_layout,
        material_index_for_head_mesh,
    )

    scale = float(export_scale)
    if not np.isfinite(scale) or scale <= 0.0:
        raise GeometryError(
            f"write_glb: export_scale must be a positive finite number, got {export_scale!r}"
        )

    use_rig_fallback = bool(include_skin) and skin is None
    has_skin = (skin is not None) or use_rig_fallback
    joint_world: np.ndarray | None = None
    skin_idx: int | None = 0 if has_skin else None
    bone_specs: list[dict[str, Any]] = []
    ibms_fallback: np.ndarray | None = None
    bone_node_indices: dict[str, int] = {}
    if use_rig_fallback:
        bone_specs, joint_world, ibms_fallback = compute_rig_layout(export_scale=scale)

    normalized_morph_targets: list[dict[str, Any]] | None
    if isinstance(morph_targets, dict):
        normalized_morph_targets = [
            {
                "name": str(tname),
                "positions": np.ascontiguousarray(
                    export_positions(tdelta) * scale if scale != 1.0 else export_positions(tdelta),
                    dtype=np.float32,
                ),
                "weight": 0.0,
            }
            for tname, tdelta in morph_targets.items()
        ]
    else:
        normalized_morph_targets = morph_targets

    def _validate_and_prepare_prim(p_dict: dict) -> dict:
        src_pos, src_tris = _validate_mesh_arrays(
            p_dict["positions"],
            p_dict["triangles"],
            prefix="write_glb: ",
            require_non_empty=True,
            require_integer_indices=True,
        )
        p_normals = p_dict.get("normals")
        p_uvs = p_dict.get("uvs")
        p_uv_tris = p_dict.get("uv_triangles")
        p_tangents = p_dict.get("tangents")
        auto_tan = bool(p_dict.get("compute_missing_tangents", compute_missing_tangents))
        p_convert = bool(p_dict.get("convert_frame1", convert_frame1))
        has_extra_arrays = (
            p_dict.get("colors") is not None
            or p_dict.get("joints_0") is not None
            or p_dict.get("weights_0") is not None
            or p_dict.get("vertex_map") is not None
            or bool(p_dict.get("morph_targets"))
        )

        src_pos_c = np.ascontiguousarray(src_pos)
        src_tris_c = np.ascontiguousarray(src_tris)
        prim_key = None
        if not has_extra_arrays:
            prim_key = (
                src_pos_c.shape,
                src_tris_c.shape,
                scale,
                bool(ground),
                y_ground_shift,
                p_convert,
                bool(use_rig_fallback),
                auto_tan,
                hashlib.blake2b(memoryview(src_pos_c), digest_size=16).digest(),
                hashlib.blake2b(memoryview(src_tris_c), digest_size=16).digest(),
                hashlib.blake2b(memoryview(np.ascontiguousarray(p_normals)), digest_size=16).digest()
                if p_normals is not None else None,
                hashlib.blake2b(memoryview(np.ascontiguousarray(p_uvs)), digest_size=16).digest()
                if p_uvs is not None else None,
                hashlib.blake2b(memoryview(np.ascontiguousarray(p_uv_tris)), digest_size=16).digest()
                if p_uv_tris is not None else None,
                hashlib.blake2b(memoryview(np.ascontiguousarray(p_tangents)), digest_size=16).digest()
                if p_tangents is not None else None,
            )
            with _CACHE_LOCK:
                cached_prim = _PRIM_EXPORT_CACHE.get(prim_key)
            if cached_prim is not None:
                return {**cached_prim, "material": p_dict.get("material")}

        # Convert Frame-1 [x, depth, height] -> glTF [x, height(+Y), depth(+Z)]
        # WITHOUT reversing triangle indices (restores outward right-handed winding).
        exp_pos = export_positions(src_pos_c) if p_convert else src_pos_c
        if ground or scale != 1.0:
            exp_pos = np.asarray(exp_pos, dtype=np.float64).copy()
            if ground:
                exp_pos[:, 1] -= y_ground_shift
            if scale != 1.0:
                exp_pos *= scale

        pos_f32 = np.ascontiguousarray(exp_pos, dtype=np.float32)
        if not np.isfinite(pos_f32).all():
            raise GeometryError(
                "write_glb: vertex positions contain non-finite values (NaN or infinity) — "
                "refusing to write an invalid GLB"
            )

        orig_n = len(pos_f32)
        p_normals = p_dict.get("normals")
        p_face_normals = p_dict.get("face_normals")
        p_uvs = p_dict.get("uvs")
        p_uv_tris = p_dict.get("uv_triangles")
        p_tangents = p_dict.get("tangents")
        p_vmap = p_dict.get("vertex_map")
        canon_v: np.ndarray | None = (
            np.asarray(p_vmap, dtype=np.int64) if p_vmap is not None else None
        )
        w_v: np.ndarray | None = None

        if p_normals is None and p_face_normals is not None:
            p_normals = _vertex_normals_from_face_normals(
                len(pos_f32),
                src_tris,
                p_face_normals,
                coord_mode="frame1",
                prefix="write_glb: ",
            )

        if p_uvs is not None and p_uv_tris is not None:
            pos_f32, vn_f32, uv_f32, idx_u32, w_v = split_uv_seams(
                exp_pos, src_tris_c, p_uvs, p_uv_tris, normals=p_normals, return_vertex_map=True
            )
            canon_v = canon_v[w_v] if canon_v is not None else w_v
        else:
            idx_u32 = np.ascontiguousarray(src_tris_c, dtype=np.uint32)
            if p_normals is not None:
                vn_f32 = np.ascontiguousarray(p_normals, dtype=np.float32)
                if vn_f32.shape != pos_f32.shape:
                    raise GeometryError(
                        f"write_glb: normals must have shape {pos_f32.shape}, got {vn_f32.shape}"
                    )
                if not np.isfinite(vn_f32).all():
                    raise GeometryError("write_glb: normals contain non-finite values")
            else:
                nrm = np.ascontiguousarray(globals()["face_normals"](pos_f32, idx_u32), dtype=np.float32)
                if not np.isfinite(nrm).all():
                    raise GeometryError("write_glb: computed normals contain non-finite values")
                vn = np.zeros_like(pos_f32)
                np.add.at(vn, idx_u32.ravel(), np.repeat(nrm, 3, axis=0))
                vn_f32 = _unit_rows(vn).astype(np.float32)

            if p_uvs is not None:
                uv_arr = np.asarray(p_uvs, dtype=np.float64)
                if uv_arr.ndim != 2 or uv_arr.shape != (len(pos_f32), 2):
                    raise GeometryError(
                        f"write_glb: per-vertex uvs must have shape ({len(pos_f32)}, 2), got {uv_arr.shape}"
                    )
                if not np.isfinite(uv_arr).all():
                    raise GeometryError(
                        "write_glb: per-vertex uvs contain non-finite values (NaN or infinity)"
                    )
                if uv_arr.min() < -1e-6 or uv_arr.max() > 1.0 + 1e-6:
                    raise GeometryError(
                        f"write_glb: UV coordinates must lie in single [0, 1] tile (no UDIMs); "
                        f"got range [{uv_arr.min():.4f}, {uv_arr.max():.4f}]"
                    )
                uv_f32 = np.ascontiguousarray(np.clip(uv_arr, 0.0, 1.0), dtype=np.float32)
            else:
                uv_f32 = generate_cylindrical_uvs(pos_f32)

        if p_tangents is not None:
            tan_f32 = np.ascontiguousarray(p_tangents, dtype=np.float32)
            if tan_f32.shape != (len(pos_f32), 4) or not np.isfinite(tan_f32).all():
                raise GeometryError(
                    f"write_glb: tangents must be finite with shape ({len(pos_f32)}, 4)"
                )
        elif uv_f32 is not None and auto_tan:
            tan_f32 = compute_tangents(pos_f32, vn_f32, uv_f32, idx_u32)
        else:
            tan_f32 = None

        # Remap optional per-vertex COLOR_0, JOINTS_0, WEIGHTS_0, and morph target deltas
        # across UV seam splits when w_v is present.
        p_colors = p_dict.get("colors")
        col_f32: np.ndarray | None = None
        if p_colors is not None:
            col_arr = np.ascontiguousarray(p_colors, dtype=np.float32)
            if w_v is not None and len(col_arr) == orig_n:
                col_arr = np.ascontiguousarray(col_arr[w_v], dtype=np.float32)
            if col_arr.shape != (len(pos_f32), 4):
                raise GeometryError(f"write_glb: COLOR_0 shape {col_arr.shape} != ({len(pos_f32)}, 4)")
            col_f32 = col_arr

        p_joints = p_dict.get("joints_0")
        if p_joints is None:
            p_joints = p_dict.get("skin_joints")
        p_weights = p_dict.get("weights_0")
        if p_weights is None:
            p_weights = p_dict.get("skin_weights")
        j_u16: np.ndarray | None = None
        w_f32: np.ndarray | None = None
        if p_joints is not None and p_weights is not None:
            can_cache_skin = (
                isinstance(p_joints, np.ndarray)
                and isinstance(p_weights, np.ndarray)
                and not p_joints.flags.writeable
                and not p_weights.flags.writeable
                and (w_v is None or not w_v.flags.writeable)
            )
            skin_seam_key = (id(p_joints), id(p_weights), id(w_v) if w_v is not None else 0)
            cached_seam_skin = None
            if can_cache_skin:
                with _CACHE_LOCK:
                    cached_seam_skin = _SKIN_SEAM_CACHE.get(skin_seam_key)
            if cached_seam_skin is not None and len(cached_seam_skin[0]) == len(pos_f32):
                j_u16, w_f32 = cached_seam_skin
            else:
                j_arr = np.ascontiguousarray(p_joints, dtype=np.uint16)
                w_arr = np.ascontiguousarray(p_weights, dtype=np.float32)
                if w_v is not None and len(j_arr) == orig_n and len(w_arr) == orig_n:
                    j_arr = np.ascontiguousarray(j_arr[w_v], dtype=np.uint16)
                    w_arr = np.ascontiguousarray(w_arr[w_v], dtype=np.float32)
                if j_arr.shape != (len(pos_f32), 4) or w_arr.shape != (len(pos_f32), 4):
                    raise GeometryError(
                        f"write_glb: JOINTS_0/WEIGHTS_0 must have shape ({len(pos_f32)}, 4)"
                    )
                if not np.isfinite(w_arr).all():
                    raise GeometryError("write_glb: WEIGHTS_0 contains non-finite values")
                if can_cache_skin:
                    j_arr.setflags(write=False)
                    w_arr.setflags(write=False)
                    with _CACHE_LOCK:
                        if len(_SKIN_SEAM_CACHE) > 64:
                            _SKIN_SEAM_CACHE.clear()
                        _SKIN_SEAM_CACHE[skin_seam_key] = (j_arr, w_arr)
                j_u16 = j_arr
                w_f32 = w_arr
        elif use_rig_fallback and joint_world is not None:
            j_u16, w_f32 = compute_body_skin_weights(
                pos_f32.astype(np.float64), joint_world, export_scale=scale
            )

        p_targets_in = p_dict.get("morph_targets")
        if isinstance(p_targets_in, dict):
            converted_targets: list[dict[str, Any]] = []
            for tname, tdelta in p_targets_in.items():
                d_arr = np.asarray(tdelta, dtype=np.float64)
                if d_arr.shape != (orig_n, 3) or not np.isfinite(d_arr).all():
                    raise GeometryError(
                        f"write_glb: morph target {tname!r} must be finite with shape ({orig_n}, 3)"
                    )
                d_yup = (export_positions(d_arr) if p_convert else d_arr) * scale
                converted_targets.append({
                    "name": str(tname),
                    "positions": np.ascontiguousarray(d_yup, dtype=np.float32),
                    "weight": 0.0,
                })
            p_targets_in = converted_targets

        p_targets_out: list[dict[str, Any]] | None = None
        if p_targets_in:
            p_targets_out = []
            wv_ro = w_v is not None and not w_v.flags.writeable
            wv_id = id(w_v) if wv_ro else 0
            for t in p_targets_in:
                t_raw = t["positions"]
                can_cache_t = (
                    scale == 1.0
                    and isinstance(t_raw, np.ndarray)
                    and t_raw.dtype == np.float32
                    and not t_raw.flags.writeable
                    and (w_v is None or wv_ro)
                )
                t_key = (id(t_raw), wv_id)
                cached_t = None
                if can_cache_t:
                    with _CACHE_LOCK:
                        cached_t = _MORPH_TARGET_CACHE.get(t_key)
                if cached_t is not None:
                    tdelta, raw_b, tmin, tmax = cached_t
                    if tdelta.shape != pos_f32.shape:
                        cached_t = None
                if cached_t is not None:
                    p_targets_out.append({
                        "name": t.get("name"),
                        "positions": tdelta,
                        "raw_bytes": raw_b,
                        "min": tmin,
                        "max": tmax,
                        "weight": t.get("weight", 0.0),
                    })
                    continue
                tdelta = np.ascontiguousarray(t_raw, dtype=np.float32)
                if w_v is not None and len(tdelta) == orig_n:
                    tdelta = np.ascontiguousarray(tdelta[w_v], dtype=np.float32)
                if tdelta.shape != pos_f32.shape:
                    raise GeometryError(
                        f"write_glb: morph target {t.get('name')!r} shape {tdelta.shape} "
                        f"does not match mesh vertex shape {pos_f32.shape}"
                    )
                if not np.isfinite(tdelta).all():
                    raise GeometryError(
                        f"write_glb: morph target {t.get('name')!r} has non-finite deltas"
                    )
                if can_cache_t:
                    raw_b = tdelta.tobytes()
                    tmin = tdelta.min(axis=0).tolist()
                    tmax = tdelta.max(axis=0).tolist()
                    with _CACHE_LOCK:
                        if len(_MORPH_TARGET_CACHE) > 256:
                            _MORPH_TARGET_CACHE.clear()
                        _MORPH_TARGET_CACHE[t_key] = (tdelta, raw_b, tmin, tmax)
                    p_targets_out.append({
                        "name": t.get("name"),
                        "positions": tdelta,
                        "raw_bytes": raw_b,
                        "min": tmin,
                        "max": tmax,
                        "weight": t.get("weight", 0.0),
                    })
                else:
                    p_targets_out.append({
                        "name": t.get("name"),
                        "positions": tdelta,
                        "weight": t.get("weight", 0.0),
                    })

        prepared = {
            "pos": pos_f32,
            "nrm": vn_f32,
            "uv": uv_f32,
            "tan": tan_f32,
            "col": col_f32,
            "joints": j_u16,
            "weights": w_f32,
            "targets": p_targets_out,
            "idx": idx_u32,
            "canon_v": canon_v,
        }
        if prim_key is not None:
            with _CACHE_LOCK:
                if len(_PRIM_EXPORT_CACHE) >= 32:
                    _PRIM_EXPORT_CACHE.clear()
                _PRIM_EXPORT_CACHE[prim_key] = prepared
        return {**prepared, "material": p_dict.get("material")}

    # Normalize Frame-1 (name, delta) / {name: delta} morph_targets into
    # glTF Y-up float32 dict entries with solver dust <= RESIDUE_EPS_M zeroed.
    norm_morph_dicts: list[dict[str, Any]] | None = None
    if morph_targets is not None:
        if isinstance(morph_targets, dict):
            raw_pairs = list(morph_targets.items())
            is_frame1_pairs = True
        elif isinstance(morph_targets, list) and morph_targets and not isinstance(morph_targets[0], dict):
            raw_pairs = list(morph_targets)
            is_frame1_pairs = True
        else:
            raw_pairs = None
            is_frame1_pairs = False

        if is_frame1_pairs and raw_pairs is not None:
            n_canon = int(np.asarray(positions).shape[0])
            norm_morph_dicts = []
            for tname, tdelta in raw_pairs:
                d_arr = np.asarray(tdelta, dtype=np.float64)
                if d_arr.shape != (n_canon, 3):
                    raise GeometryError(
                        f"write_glb (body): morph target {tname!r} shape {d_arr.shape} "
                        f"does not match vertex count {n_canon}"
                    )
                if not np.isfinite(d_arr).all():
                    raise GeometryError(
                        f"write_glb (body): morph target {tname!r} contains non-finite values"
                    )
                d_conv = export_positions(d_arr)
                if scale != 1.0:
                    d_conv = d_conv * scale
                # Zero solver dust <= 0.1 um before float32 cast for compact HTTP compression.
                d_clean = np.where(np.abs(d_conv) <= RESIDUE_EPS_M, 0.0, d_conv)
                d_f32 = np.ascontiguousarray(d_clean, dtype=np.float32)
                norm_morph_dicts.append({"name": str(tname), "positions": d_f32})
        else:
            norm_morph_dicts = morph_targets  # type: ignore[assignment]

    body_joints = skin.get("joints_0") if skin is not None else None
    body_weights = skin.get("weights_0") if skin is not None else None

    prepared_prims: list[dict[str, Any]] = []
    if include_body:
        if primitives is not None:
            if not primitives:
                raise GeometryError("write_glb: primitives list cannot be empty")
            for p in primitives:
                if norm_morph_dicts and not p.get("morph_targets"):
                    p_vmap = p.get("vertex_map")
                    p_with_morphs = dict(p)
                    if p_vmap is not None:
                        vmap_arr = np.asarray(p_vmap, dtype=np.int64)
                        p_with_morphs["morph_targets"] = [
                            {"name": mt["name"], "positions": mt["positions"][vmap_arr]}
                            for mt in norm_morph_dicts
                        ]
                    else:
                        p_with_morphs["morph_targets"] = norm_morph_dicts
                    prepared_prims.append(_validate_and_prepare_prim(p_with_morphs))
                else:
                    prepared_prims.append(_validate_and_prepare_prim(p))
        else:
            prepared_prims = [
                _validate_and_prepare_prim(
                    {
                        "positions": positions,
                        "triangles": triangles,
                        "face_normals": face_normals,
                        "normals": normals,
                        "uvs": uvs,
                        "uv_triangles": uv_triangles,
                        "tangents": tangents,
                        "colors": colors,
                        "joints_0": body_joints,
                        "weights_0": body_weights,
                        "morph_targets": norm_morph_dicts,
                        "material": 0 if materials else None,
                        "compute_missing_tangents": compute_missing_tangents,
                        "convert_frame1": convert_frame1,
                    }
                )
            ]

    bin_parts: list[bytes | memoryview] = []
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    offset = 0

    def _add_buffer_view(raw_bytes: bytes | memoryview, target: int | None = None) -> int:
        nonlocal offset
        nbytes = len(raw_bytes)
        pad = -nbytes % 4
        entry: dict[str, Any] = {
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": nbytes,
        }
        if target is not None:
            entry["target"] = target
        bv_idx = len(views)
        views.append(entry)
        bin_parts.append(raw_bytes)
        if pad:
            bin_parts.append(b"\x00" * pad)
        offset += nbytes + pad
        return bv_idx

    def _add_accessor(
        arr: np.ndarray,
        component_type: int,
        acc_type: str,
        target: int | None = None,
        *,
        with_minmax: bool = False,
        precomputed_minmax: tuple[list[float], list[float]] | None = None,
    ) -> int:
        contig = arr if arr.flags.c_contiguous else np.ascontiguousarray(arr)
        raw_bytes = memoryview(contig).cast("B")
        bv_idx = _add_buffer_view(raw_bytes, target=target)
        acc: dict[str, Any] = {
            "bufferView": bv_idx,
            "componentType": component_type,
            "count": int(contig.size if acc_type == "SCALAR" else len(contig)),
            "type": acc_type,
        }
        if precomputed_minmax is not None:
            acc["min"] = precomputed_minmax[0]
            acc["max"] = precomputed_minmax[1]
        elif with_minmax and len(contig):
            acc["min"] = contig.min(axis=0).tolist()
            acc["max"] = contig.max(axis=0).tolist()
        acc_idx = len(accessors)
        accessors.append(acc)
        return acc_idx

    def _cylindrical_uvs_and_tangents(
        pos_f32: np.ndarray, nrm_f32: np.ndarray, idx_u32: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        ax = np.abs(pos_f32[:, 0].astype(np.float64))
        up = pos_f32[:, 1].astype(np.float64)
        fwd = pos_f32[:, 2].astype(np.float64)
        c_fwd = 0.5 * (float(fwd.min()) + float(fwd.max()))
        theta = np.arctan2(ax, fwd - c_fwd) / np.pi
        v_span = max(float(up.max() - up.min()), 1e-8)
        uv_f32 = np.clip(
            np.stack([0.02 + 0.96 * theta, 0.02 + 0.96 * (up - up.min()) / v_span], axis=1),
            0.0,
            1.0,
        ).astype(np.float32)
        tan_f32 = compute_tangents(
            pos_f32.astype(np.float64),
            nrm_f32.astype(np.float64),
            uv_f32.astype(np.float64),
            idx_u32.reshape(-1, 3).astype(np.int64),
        )
        return uv_f32, tan_f32

    def _emit_prepared_prim(prep: dict[str, Any]) -> dict[str, Any]:
        n_verts = len(prep["pos"])
        pos_acc = _add_accessor(prep["pos"], 5126, "VEC3", 34962, with_minmax=True)
        nrm_acc = _add_accessor(prep["nrm"], 5126, "VEC3", 34962)
        flat_idx = prep["idx"].ravel()
        if n_verts <= 65535:
            idx_acc = _add_accessor(np.ascontiguousarray(flat_idx, dtype=np.uint16), 5123, "SCALAR", 34963)
        else:
            idx_acc = _add_accessor(flat_idx, 5125, "SCALAR", 34963)
        attrs: dict[str, int] = {"POSITION": pos_acc, "NORMAL": nrm_acc}
        if prep["uv"] is not None:
            attrs["TEXCOORD_0"] = _add_accessor(prep["uv"], 5126, "VEC2", 34962, with_minmax=True)
        if prep["tan"] is not None:
            attrs["TANGENT"] = _add_accessor(prep["tan"], 5126, "VEC4", 34962)
        if prep["col"] is not None:
            attrs["COLOR_0"] = _add_accessor(prep["col"], 5126, "VEC4", 34962)
        if prep["joints"] is not None and prep["weights"] is not None:
            joints_arr = prep["joints"]
            if joints_arr.size == 0 or int(joints_arr.max()) <= 255:
                attrs["JOINTS_0"] = _add_accessor(
                    np.ascontiguousarray(joints_arr, dtype=np.uint8), 5121, "VEC4", 34962
                )
            else:
                attrs["JOINTS_0"] = _add_accessor(joints_arr, 5123, "VEC4", 34962)
            attrs["WEIGHTS_0"] = _add_accessor(prep["weights"], 5126, "VEC4", 34962)
        prim_entry: dict[str, Any] = {"attributes": attrs, "indices": idx_acc, "mode": 4}
        if prep["material"] is not None:
            prim_entry["material"] = int(prep["material"])
        if prep["targets"]:
            target_entries: list[dict[str, int]] = []
            for t in prep["targets"]:
                tdelta = t["positions"]
                v_count = int(len(tdelta))
                nz_idx = np.flatnonzero(np.any(tdelta != 0.0, axis=1))
                nz_count = int(len(nz_idx))
                use_u16_sparse = v_count <= 65535
                sparse_entry_bytes = 14 if use_u16_sparse else 16
                if 0 < nz_count and (sparse_entry_bytes * nz_count < 12 * v_count):
                    sp_idx_arr = np.ascontiguousarray(
                        nz_idx, dtype=np.uint16 if use_u16_sparse else np.uint32
                    )
                    sp_val_arr = np.ascontiguousarray(tdelta[nz_idx], dtype=np.float32)
                    # Per glTF 2.0 §3.6.2, sparse bufferViews MUST NOT set bufferView.target
                    sp_idx_bv = _add_buffer_view(memoryview(sp_idx_arr).cast("B"), target=None)
                    sp_val_bv = _add_buffer_view(memoryview(sp_val_arr).cast("B"), target=None)
                    tmin = t["min"] if "min" in t else tdelta.min(axis=0).tolist()
                    tmax = t["max"] if "max" in t else tdelta.max(axis=0).tolist()
                    t_acc = len(accessors)
                    accessors.append({
                        "componentType": 5126,
                        "count": v_count,
                        "type": "VEC3",
                        "min": tmin,
                        "max": tmax,
                        "sparse": {
                            "count": nz_count,
                            "indices": {
                                "bufferView": sp_idx_bv,
                                "componentType": 5123 if use_u16_sparse else 5125,
                            },
                            "values": {
                                "bufferView": sp_val_bv,
                            },
                        },
                    })
                elif "raw_bytes" in t:
                    bv_idx = _add_buffer_view(t["raw_bytes"], target=34962)
                    t_acc = len(accessors)
                    accessors.append({
                        "bufferView": bv_idx,
                        "componentType": 5126,
                        "count": v_count,
                        "type": "VEC3",
                        "min": t["min"],
                        "max": t["max"],
                    })
                else:
                    t_acc = _add_accessor(tdelta, 5126, "VEC3", 34962, with_minmax=True)
                target_entries.append({"POSITION": t_acc})
            prim_entry["targets"] = target_entries
        return prim_entry

    gltf_prims: list[dict[str, Any]] = [_emit_prepared_prim(prep) for prep in prepared_prims]

    images: list[dict[str, Any]] = []
    textures: list[dict[str, Any]] = []
    png_to_tex_idx: dict[bytes, int] = {}

    def _embed_png_texture(png_bytes: bytes, label: str) -> int:
        if not isinstance(png_bytes, (bytes, bytearray)) or not bytes(png_bytes).startswith(
            b"\x89PNG\r\n\x1a\n"
        ):
            raise GeometryError(f"write_glb: texture {label!r} must be embedded PNG bytes")
        raw_png = bytes(png_bytes)
        digest = hashlib.sha256(raw_png).digest()
        if digest in png_to_tex_idx:
            return png_to_tex_idx[digest]
        # Per glTF 2.0 §3.6.2, image bufferViews MUST NOT set bufferView.target
        bv_idx = _add_buffer_view(raw_png, target=None)
        img_idx = len(images)
        images.append({"bufferView": bv_idx, "mimeType": "image/png", "name": label})
        tex_idx = len(textures)
        textures.append({"sampler": 0, "source": img_idx, "name": label})
        png_to_tex_idx[digest] = tex_idx
        return tex_idx

    gltf_materials: list[dict[str, Any]] = []
    mat_map: dict[str, int] = {"body": 0}
    resolved_body_base_color: list[float] | None = None
    if materials:
        for m_i, m_in in enumerate(materials):
            m_copy = copy.deepcopy(m_in)
            m_name = str(m_copy.get("name", f"material_{m_i}"))
            # Reject any external URI references inside caller-supplied materials
            if "uri" in m_copy:
                raise GeometryError("write_glb: external material/image URIs are forbidden")
            pbr_mr = dict(m_copy.get("pbrMetallicRoughness") or {})
            base_png = m_copy.pop("_base_color_png", None)
            mr_png = m_copy.pop("_metallic_roughness_png", None)
            nrm_png = m_copy.pop("_normal_png", None)
            nrm_scale = m_copy.pop("_normal_scale", 1.0)
            resolved_bcf = m_copy.pop("_resolved_base_color_factor", None)
            if m_i == 0 and resolved_bcf is not None:
                bcf_vals = [float(x) for x in resolved_bcf]
                if len(bcf_vals) == 3:
                    bcf_vals.append(1.0)
                if len(bcf_vals) >= 4:
                    resolved_body_base_color = bcf_vals[:4]

            if base_png is not None:
                t_idx = _embed_png_texture(base_png, f"{m_name}_baseColor")
                pbr_mr["baseColorTexture"] = {"index": t_idx}
            if mr_png is not None:
                t_idx = _embed_png_texture(mr_png, f"{m_name}_metallicRoughness")
                pbr_mr["metallicRoughnessTexture"] = {"index": t_idx}
            if nrm_png is not None:
                t_idx = _embed_png_texture(nrm_png, f"{m_name}_normal")
                m_copy["normalTexture"] = {"index": t_idx, "scale": float(nrm_scale)}

            m_copy["name"] = m_name
            m_copy["pbrMetallicRoughness"] = pbr_mr
            gltf_materials.append(m_copy)

        # FUR_SHADING.md:L113-L129 guardrail:
        # Strip KHR_materials_anisotropy if a primitive lacks BOTH TANGENT and normalTexture.
        mat_has_valid_prim: set[int] = set()
        for gp in gltf_prims:
            m_idx = gp.get("material")
            if m_idx is None:
                continue
            if not (0 <= m_idx < len(gltf_materials)):
                raise GeometryError(f"write_glb: primitive material index {m_idx} out of range")
            mat_obj = gltf_materials[m_idx]
            if "TANGENT" in gp["attributes"] or "normalTexture" in mat_obj:
                mat_has_valid_prim.add(m_idx)

        stripped_clone_map: dict[int, int] = {}
        for gp in gltf_prims:
            m_idx = gp.get("material")
            if m_idx is None:
                continue
            mat_obj = gltf_materials[m_idx]
            exts = mat_obj.get("extensions") or {}
            if (
                "KHR_materials_anisotropy" in exts
                and "TANGENT" not in gp["attributes"]
                and "normalTexture" not in mat_obj
            ):
                if m_idx not in mat_has_valid_prim:
                    exts.pop("KHR_materials_anisotropy", None)
                    if not exts:
                        mat_obj.pop("extensions", None)
                else:
                    if m_idx not in stripped_clone_map:
                        cloned = copy.deepcopy(mat_obj)
                        cloned["name"] = f"{mat_obj['name']}_no_aniso"
                        cloned_exts = cloned.get("extensions") or {}
                        cloned_exts.pop("KHR_materials_anisotropy", None)
                        if not cloned_exts:
                            cloned.pop("extensions", None)
                        stripped_clone_map[m_idx] = len(gltf_materials)
                        gltf_materials.append(cloned)
                    gp["material"] = stripped_clone_map[m_idx]

        # Append fallback material for socketed parts when present; fur layers
        # share the calibrated PBR skin/fur material (index 0) when supplied.
        if part_meshes:
            rig_mats, rig_map = build_pbr_materials(materials_spec, fur_profile)
            if "part_accent" in rig_map:
                mat_map["part_accent"] = len(gltf_materials)
                gltf_materials.append(rig_mats[rig_map["part_accent"]])
        if fur_meshes:
            mat_map["fur_coat"] = 0
    elif materials_spec or fur_profile or head_meshes or part_meshes or fur_meshes or include_skin:
        gltf_materials, mat_map = build_pbr_materials(materials_spec, fur_profile)

    if not gltf_materials:
        mat_def = material if material is not None else {
            "name": "body",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.62, 0.58, 0.55, 1.0],
                "metallicFactor": 0.0,
                "roughnessFactor": 0.85,
            },
            "doubleSided": False,
        }
        gltf_materials = [mat_def]
        mat_map = {"body": 0}

    for gp in gltf_prims:
        if "material" not in gp:
            gp["material"] = mat_map.get("body", 0)

    body_mesh_entry: dict[str, Any] = {"name": mesh_name, "primitives": gltf_prims}
    first_targets = next((p["targets"] for p in prepared_prims if p["targets"]), None)
    if first_targets:
        target_names = [str(t.get("name", f"target_{i}")) for i, t in enumerate(first_targets)]
        if morph_weights is not None:
            if len(morph_weights) != len(first_targets):
                raise GeometryError(
                    f"write_glb (body): morph_weights length {len(morph_weights)} "
                    f"does not match morph_targets count {len(first_targets)}"
                )
            weights_list = [float(w) for w in morph_weights]
        else:
            weights_list = [float(t.get("weight", 0.0)) for t in first_targets]
        body_mesh_entry["weights"] = weights_list
        body_mesh_entry["extras"] = {"targetNames": target_names}

    meshes: list[dict[str, Any]] = []
    body_mesh_idx: int | None = None
    if include_body:
        body_mesh_idx = 0
        meshes.append(body_mesh_entry)

    # Attached modular part meshes (each part primitive becomes a named skinned mesh object).
    # Resolve deduplicated per-material glTF entries so authored part PBR (baseColorFactor,
    # metallicFactor, roughnessFactor, doubleSided) is preserved, primitives without COLOR_0
    # or authored baseColorFactor fall back to the resolved body base color, and COLOR_0
    # primitives never receive KHR_materials_sheen (Blender 4.0.2 safety guardrail).
    if resolved_body_base_color is None:
        body_pbr = (gltf_materials[0].get("pbrMetallicRoughness") or {}) if gltf_materials else {}
        body_bcf = body_pbr.get("baseColorFactor")
        if (
            isinstance(body_bcf, (list, tuple))
            and len(body_bcf) >= 3
            and not (
                "baseColorTexture" in body_pbr
                and all(abs(float(c) - 1.0) < 1e-6 for c in body_bcf[:3])
            )
        ):
            resolved_body_base_color = [
                float(body_bcf[0]),
                float(body_bcf[1]),
                float(body_bcf[2]),
                float(body_bcf[3]) if len(body_bcf) >= 4 else 1.0,
            ]
        else:
            resolved_body_base_color = [0.62, 0.58, 0.55, 1.0]

    extra_mat_cache: dict[tuple[Any, ...], int] = {}

    def _resolve_extra_prim_material(ep: dict[str, Any]) -> int:
        ep_mat = ep.get("material")
        if isinstance(ep_mat, int) and not isinstance(ep_mat, bool):
            if not (0 <= ep_mat < len(gltf_materials)):
                raise GeometryError(f"write_glb: extra primitive material index {ep_mat} out of range")
            return ep_mat
        has_colors = ep.get("colors") is not None
        mat_dict = ep_mat if isinstance(ep_mat, dict) else {}
        pbr_in = mat_dict.get("pbrMetallicRoughness") or {}
        raw_bcf = pbr_in.get("baseColorFactor")
        if raw_bcf is not None and len(raw_bcf) >= 3:
            bcf = [
                float(raw_bcf[0]),
                float(raw_bcf[1]),
                float(raw_bcf[2]),
                float(raw_bcf[3]) if len(raw_bcf) >= 4 else 1.0,
            ]
        elif has_colors:
            bcf = [1.0, 1.0, 1.0, 1.0]
        else:
            bcf = list(resolved_body_base_color)
        metallic = float(pbr_in.get("metallicFactor", 0.0))
        roughness = float(pbr_in.get("roughnessFactor", 0.82))
        double_sided = bool(mat_dict.get("doubleSided", False))
        mat_name = str(
            mat_dict.get("name")
            or ("parts_vertex_color" if has_colors else "parts_body_fallback")
        )
        key = (
            mat_name,
            tuple(round(c, 6) for c in bcf),
            round(metallic, 6),
            round(roughness, 6),
            double_sided,
        )
        cached_idx = extra_mat_cache.get(key)
        if cached_idx is not None:
            return cached_idx
        new_idx = len(gltf_materials)
        gltf_materials.append({
            "name": mat_name,
            "pbrMetallicRoughness": {
                "baseColorFactor": bcf,
                "metallicFactor": metallic,
                "roughnessFactor": roughness,
            },
            "doubleSided": double_sided,
        })
        extra_mat_cache[key] = new_idx
        return new_idx

    extra_mesh_indices: list[tuple[str, int, bool]] = []
    for ep in extra_primitives or []:
        ep_skinned = (
            skin is not None
            and ep.get("joints_0") is not None
            and ep.get("weights_0") is not None
        )
        ep_mat = _resolve_extra_prim_material(ep)
        ep_mat_obj = gltf_materials[ep_mat]
        extra_mat_needs_tangents = (
            "normalTexture" in ep_mat_obj
            or "KHR_materials_anisotropy" in (ep_mat_obj.get("extensions") or {})
        )
        ep_compute_missing_tangents = ep.get(
            "compute_missing_tangents",
            compute_missing_tangents and extra_mat_needs_tangents,
        )
        ep_uvs = ep.get("uvs")
        if ep_uvs is None and (
            materials is not None or uvs is not None or ep_compute_missing_tangents
        ):
            ep_p = np.asarray(ep["positions"], dtype=np.float64)
            ax = np.abs(ep_p[:, 0])
            up = ep_p[:, 1]
            fwd = ep_p[:, 2]
            c_fwd = 0.5 * (float(fwd.min()) + float(fwd.max()))
            theta = np.arctan2(ax, fwd - c_fwd) / np.pi
            v_span = max(float(up.max() - up.min()), 1e-8)
            ep_uvs = np.clip(
                np.stack([0.02 + 0.96 * theta, 0.02 + 0.96 * (up - up.min()) / v_span], axis=1),
                0.0,
                1.0,
            ).astype(np.float32)
        ep_prep = _validate_and_prepare_prim(
            {
                "positions": ep["positions"],
                "triangles": ep["triangles"],
                "normals": ep.get("normals"),
                "uvs": ep_uvs,
                "tangents": ep.get("tangents"),
                "colors": ep.get("colors"),
                "joints_0": ep.get("joints_0") if ep_skinned else None,
                "weights_0": ep.get("weights_0") if ep_skinned else None,
                "morph_targets": ep.get("morph_targets"),
                "material": ep_mat,
                "convert_frame1": False,
                "compute_missing_tangents": ep_compute_missing_tangents,
            }
        )
        ep_prim = _emit_prepared_prim(ep_prep)
        # Enforce KHR_materials_anisotropy guardrail on extra primitives too.
        ep_exts = ep_mat_obj.get("extensions") or {}
        if (
            "KHR_materials_anisotropy" in ep_exts
            and "TANGENT" not in ep_prim["attributes"]
            and "normalTexture" not in ep_mat_obj
        ):
            cloned = copy.deepcopy(ep_mat_obj)
            cloned["name"] = f"{ep_mat_obj['name']}_no_aniso"
            cloned_exts = cloned.get("extensions") or {}
            cloned_exts.pop("KHR_materials_anisotropy", None)
            if not cloned_exts:
                cloned.pop("extensions", None)
            ep_prim["material"] = len(gltf_materials)
            gltf_materials.append(cloned)
        ep_name = str(ep.get("name", f"part_{len(meshes)}"))
        ep_mesh: dict[str, Any] = {"name": ep_name, "primitives": [ep_prim]}
        if ep_prep["targets"]:
            ep_t_names = [
                str(t.get("name", f"target_{i}")) for i, t in enumerate(ep_prep["targets"])
            ]
            ep_w = [float(t.get("weight", 0.0)) for t in ep_prep["targets"]]
            ep_mesh["weights"] = ep_w
            ep_mesh["extras"] = {"targetNames": ep_t_names}
        meshes.append(ep_mesh)
        extra_mesh_indices.append((ep_name, len(meshes) - 1, ep_skinned))

    nodes: list[dict[str, Any]] = []
    scene_roots: list[int] = []
    skins_json: list[dict[str, Any]] = []
    armature_node_idx: int | None = None

    resolved_node_name = mesh_name if node_name is None else node_name
    if skin is None:
        if body_mesh_idx is not None:
            body_node: dict[str, Any] = {"mesh": body_mesh_idx, "name": resolved_node_name}
            if skin_idx is not None:
                body_node["skin"] = skin_idx
            nodes.append(body_node)
            scene_roots.append(len(nodes) - 1)
        for ep_name, m_idx, _ in extra_mesh_indices:
            nodes.append({"mesh": m_idx, "name": ep_name})
            scene_roots.append(len(nodes) - 1)
    else:
        bone_names: list[str] = list(skin["bone_names"])
        parents: dict[str, str | None] = dict(skin["parents"])
        local_tr: dict[str, list[float]] = dict(skin["local_translations"])
        ibms = np.ascontiguousarray(
            skin["inverse_bind_matrices"], dtype=np.float32
        ).reshape(len(bone_names), 16)
        ibm_acc = _add_accessor(ibms, 5126, "MAT4")

        # Node 0 is the single Armature container node so Blender imports exactly 1 ARMATURE object
        armature_node_idx = 0
        nodes.append({"name": "AnthroForgeRig", "children": []})
        scene_roots.append(armature_node_idx)

        bone_node_idx: dict[str, int] = {}
        for bname in bone_names:
            ni = len(nodes)
            bone_node_idx[bname] = ni
            tr = [float(v) for v in local_tr.get(bname, [0.0, 0.0, 0.0])]
            nodes.append({"name": bname, "translation": tr})

        children_map: dict[int, list[int]] = {}
        root_joint_indices: list[int] = []
        for bname in bone_names:
            ni = bone_node_idx[bname]
            pname = parents.get(bname)
            if pname is None:
                root_joint_indices.append(ni)
            else:
                pni = bone_node_idx[pname]
                children_map.setdefault(pni, []).append(ni)

        for pni, ch in children_map.items():
            nodes[pni]["children"] = ch

        joint_indices = [bone_node_idx[bname] for bname in bone_names]
        skins_json.append({
            "name": "AnthroForgeRig",
            "skeleton": root_joint_indices[0],
            "joints": joint_indices,
            "inverseBindMatrices": ibm_acc,
        })

        # Parent skinned mesh nodes under the Armature container node (standard Blender glTF layout)
        armature_children = list(root_joint_indices)
        if body_mesh_idx is not None:
            body_node_idx = len(nodes)
            nodes.append({"name": resolved_node_name, "mesh": body_mesh_idx, "skin": 0})
            armature_children.append(body_node_idx)

        for ep_name, m_idx, ep_skinned in extra_mesh_indices:
            ep_node: dict[str, Any] = {"name": ep_name, "mesh": m_idx}
            if ep_skinned:
                ep_node["skin"] = 0
            ep_ni = len(nodes)
            nodes.append(ep_node)
            armature_children.append(ep_ni)

        nodes[armature_node_idx]["children"] = armature_children

    if extra_meshes:
        for ename, (epos, etris) in extra_meshes.items():
            e_pos, e_vn, e_idx = _validate_and_prepare_mesh(
                ename, epos, etris, coord_mode="gltf"
            )
            ax = np.abs(e_pos[:, 0].astype(np.float64))
            up = e_pos[:, 1].astype(np.float64)
            fwd = e_pos[:, 2].astype(np.float64)
            c_fwd = 0.5 * (float(fwd.min()) + float(fwd.max()))
            theta = np.arctan2(ax, fwd - c_fwd) / np.pi
            v_span = max(float(up.max() - up.min()), 1e-8)
            e_uv = np.clip(
                np.stack([0.02 + 0.96 * theta, 0.02 + 0.96 * (up - up.min()) / v_span], axis=1),
                0.0,
                1.0,
            ).astype(np.float32)
            e_tan = compute_tangents(
                e_pos.astype(np.float64),
                e_vn.astype(np.float64),
                e_uv.astype(np.float64),
                e_idx.reshape(-1, 3).astype(np.int64),
            )
            e_prim = {
                "attributes": {
                    "POSITION": _add_accessor(e_pos, 5126, "VEC3", 34962, with_minmax=True),
                    "NORMAL": _add_accessor(e_vn, 5126, "VEC3", 34962),
                    "TEXCOORD_0": _add_accessor(e_uv, 5126, "VEC2", 34962, with_minmax=True),
                    "TANGENT": _add_accessor(e_tan, 5126, "VEC4", 34962),
                },
                "indices": _add_accessor(e_idx.ravel(), 5125, "SCALAR", 34963),
                "mode": 4,
                "material": 0,
            }
            meshes.append({"name": ename, "primitives": [e_prim]})
            enode_idx = len(nodes)
            nodes.append({"mesh": len(meshes) - 1, "name": ename})
            scene_roots.append(enode_idx)
    if head_meshes:
        # Bake head_mount TRS directly into each head vertex buffer so skinned
        # head nodes sit directly under the identity Armature (glTF 2.0 §3.7.3.1).
        mount_scale = np.array([scale, scale, scale], dtype=np.float64)
        mount_trans = np.zeros(3, dtype=np.float64)
        mount_rot_mat: np.ndarray | None = None
        if head_mount:
            if "translation" in head_mount:
                # Convert Frame-1 [x, depth, height] -> grounded & scaled glTF [x, height(+Y), depth(+Z)]
                tx, ty_d, tz_h = (float(x) for x in head_mount["translation"])
                wy = (tz_h - y_ground_shift) * scale if ground else tz_h * scale
                mount_trans = np.array([tx * scale, wy, ty_d * scale], dtype=np.float64)
            if "rotation" in head_mount:
                qx, qy, qz, qw = (float(x) for x in head_mount["rotation"])
                qn = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
                if qn > 1e-12:
                    qx, qy, qz, qw = qx / qn, qy / qn, qz / qn, qw / qn
                rot_m = np.array(
                    [
                        [1.0 - 2.0 * (qy * qy + qz * qz), 2.0 * (qx * qy - qz * qw), 2.0 * (qx * qz + qy * qw)],
                        [2.0 * (qx * qy + qz * qw), 1.0 - 2.0 * (qx * qx + qz * qz), 2.0 * (qy * qz - qx * qw)],
                        [2.0 * (qx * qz - qy * qw), 2.0 * (qy * qz + qx * qw), 1.0 - 2.0 * (qx * qx + qy * qy)],
                    ],
                    dtype=np.float64,
                )
                if not np.allclose(rot_m, np.eye(3), atol=1e-9):
                    mount_rot_mat = rot_m
            if "scale" in head_mount:
                mount_scale = np.array([float(x) * scale for x in head_mount["scale"]], dtype=np.float64)

        has_nonuniform_scale = bool(
            np.max(np.abs(mount_scale - mount_scale[0])) > 1e-9
        )
        has_bake_xform = bool(
            mount_rot_mat is not None
            or np.any(np.abs(mount_scale - 1.0) > 1e-9)
            or np.any(np.abs(mount_trans) > 1e-12)
        )

        bone_idx_by_name = (
            {b: idx for idx, b in enumerate(skin["bone_names"])}
            if skin is not None
            else {}
        )
        seam_rig = None
        if skin is not None:
            from .rig import BODY_SOMATIC_BONES, CONTRACT_BONES, RigSpec, compute_seam_unified_weights

            if tuple(skin.get("bone_names") or ()) == CONTRACT_BONES and "inverse_bind_matrices" in skin:
                ibm_arr = np.asarray(skin["inverse_bind_matrices"], dtype=np.float64).reshape(-1, 16)
                if ibm_arr.shape == (len(CONTRACT_BONES), 16):
                    seam_rig = RigSpec.from_world_positions(-ibm_arr[:, 12:15])

        for mname, entry in head_meshes.items():
            if len(entry) == 3:
                hpos, htris, huvs = entry
            else:
                hpos, htris = entry
                huvs = None
            cached_h = None
            can_cache_head_id = (
                isinstance(hpos, np.ndarray)
                and isinstance(htris, np.ndarray)
                and not hpos.flags.writeable
                and not htris.flags.writeable
                and (huvs is None or (isinstance(huvs, np.ndarray) and not huvs.flags.writeable))
            )
            h_id_key = (mname, id(hpos), id(htris), id(huvs) if huvs is not None else 0)
            if can_cache_head_id:
                with _CACHE_LOCK:
                    id_entry = _HEAD_MESH_PREP_ID_CACHE.get(h_id_key)
                    if (
                        id_entry is not None
                        and id_entry[0] is hpos
                        and id_entry[1] is htris
                        and id_entry[2] is huvs
                    ):
                        _HEAD_MESH_PREP_ID_CACHE.move_to_end(h_id_key)
                        cached_h = id_entry[3]
            if cached_h is None:
                hpos_c = np.ascontiguousarray(hpos)
                htris_c = np.ascontiguousarray(htris)
                h_digest = hashlib.blake2b(
                    hpos_c.view(np.uint8), digest_size=16
                )
                h_digest.update(htris_c.view(np.uint8))
                huvs_shape: tuple[int, ...] = ()
                if huvs is not None:
                    huvs_c = np.ascontiguousarray(huvs)
                    h_digest.update(b"uv")
                    h_digest.update(huvs_c.view(np.uint8))
                    huvs_shape = huvs_c.shape
                h_key = (mname, hpos_c.shape, htris_c.shape, huvs_shape, h_digest.digest())
                with _CACHE_LOCK:
                    cached_h = _HEAD_MESH_PREP_CACHE.get(h_key)
                    if cached_h is not None:
                        _HEAD_MESH_PREP_CACHE.move_to_end(h_key)
                if cached_h is not None and can_cache_head_id:
                    with _CACHE_LOCK:
                        _HEAD_MESH_PREP_ID_CACHE[h_id_key] = (hpos, htris, huvs, cached_h)
                        _HEAD_MESH_PREP_ID_CACHE.move_to_end(h_id_key)
                        while len(_HEAD_MESH_PREP_ID_CACHE) > _MAX_HEAD_MESH_PREP_CACHE_ENTRIES:
                            _HEAD_MESH_PREP_ID_CACHE.popitem(last=False)
            if cached_h is not None:
                h_pos, h_vn, h_uv, h_tan, h_idx, h_pos_mm, h_uv_mm = cached_h
            else:
                h_pos, h_vn, h_uv_prepared, h_idx = _validate_and_prepare_mesh(
                    mname, hpos, htris, coord_mode="blender_zup", uvs=huvs,
                )
                if huvs is not None:
                    h_uv = np.clip(h_uv_prepared, 0.0, 1.0).astype(np.float32)
                else:
                    # Shared-texel cylindrical single-tile [0, 1] UVs + MikkTSpace tangents
                    ax = np.abs(h_pos[:, 0].astype(np.float64))
                    up = h_pos[:, 1].astype(np.float64)
                    fwd = h_pos[:, 2].astype(np.float64)
                    c_fwd = 0.5 * (float(fwd.min()) + float(fwd.max()))
                    theta = np.arctan2(ax, fwd - c_fwd) / np.pi
                    v_span = max(float(up.max() - up.min()), 1e-8)
                    h_uv = np.clip(
                        np.stack([0.02 + 0.96 * theta, 0.02 + 0.96 * (up - up.min()) / v_span], axis=1),
                        0.0,
                        1.0,
                    ).astype(np.float32)
                h_tan = compute_tangents(
                    h_pos.astype(np.float64),
                    h_vn.astype(np.float64),
                    h_uv.astype(np.float64),
                    h_idx.reshape(-1, 3).astype(np.int64),
                )
                h_pos = np.ascontiguousarray(h_pos)
                h_vn = np.ascontiguousarray(h_vn)
                h_uv = np.ascontiguousarray(h_uv)
                h_tan = np.ascontiguousarray(h_tan)
                h_idx = np.ascontiguousarray(h_idx.ravel())
                h_pos_mm = (h_pos.min(axis=0).tolist(), h_pos.max(axis=0).tolist())
                h_uv_mm = (h_uv.min(axis=0).tolist(), h_uv.max(axis=0).tolist())
                for _a in (h_pos, h_vn, h_uv, h_tan, h_idx):
                    _a.setflags(write=False)
                packed_h = (h_pos, h_vn, h_uv, h_tan, h_idx, h_pos_mm, h_uv_mm)
                with _CACHE_LOCK:
                    _HEAD_MESH_PREP_CACHE[h_key] = packed_h
                    _HEAD_MESH_PREP_CACHE.move_to_end(h_key)
                    while len(_HEAD_MESH_PREP_CACHE) > _MAX_HEAD_MESH_PREP_CACHE_ENTRIES:
                        _HEAD_MESH_PREP_CACHE.popitem(last=False)
                    if can_cache_head_id:
                        _HEAD_MESH_PREP_ID_CACHE[h_id_key] = (hpos, htris, huvs, packed_h)
                        _HEAD_MESH_PREP_ID_CACHE.move_to_end(h_id_key)
                        while len(_HEAD_MESH_PREP_ID_CACHE) > _MAX_HEAD_MESH_PREP_CACHE_ENTRIES:
                            _HEAD_MESH_PREP_ID_CACHE.popitem(last=False)

            if has_bake_xform:
                hp64 = h_pos.astype(np.float64) * mount_scale
                if mount_rot_mat is not None:
                    hp64 = hp64 @ mount_rot_mat.T
                hp64 = hp64 + mount_trans
                h_pos = np.ascontiguousarray(hp64, dtype=np.float32)
                h_pos_mm = (h_pos.min(axis=0).tolist(), h_pos.max(axis=0).tolist())
                if mount_rot_mat is not None or has_nonuniform_scale:
                    inv_s = np.where(np.abs(mount_scale) > 1e-12, 1.0 / mount_scale, 1.0)
                    hn64 = h_vn.astype(np.float64) * inv_s
                    if mount_rot_mat is not None:
                        hn64 = hn64 @ mount_rot_mat.T
                    hn64 = _unit_rows(hn64)
                    h_vn = np.ascontiguousarray(hn64, dtype=np.float32)

                    ht_xyz = h_tan[:, :3].astype(np.float64) * mount_scale
                    if mount_rot_mat is not None:
                        ht_xyz = ht_xyz @ mount_rot_mat.T
                    ht_xyz = _unit_rows(ht_xyz)
                    h_tan = np.ascontiguousarray(
                        np.column_stack([ht_xyz, h_tan[:, 3].astype(np.float64)]),
                        dtype=np.float32,
                    )

            h_attrs: dict[str, int] = {
                "POSITION": _add_accessor(h_pos, 5126, "VEC3", 34962, with_minmax=True, precomputed_minmax=h_pos_mm),
                "NORMAL": _add_accessor(h_vn, 5126, "VEC3", 34962),
                "TEXCOORD_0": _add_accessor(h_uv, 5126, "VEC2", 34962, with_minmax=True, precomputed_minmax=h_uv_mm),
                "TANGENT": _add_accessor(h_tan, 5126, "VEC4", 34962),
            }
            if skin is not None:
                if mname in ("TissueHead", "NeckSocket") and seam_rig is not None:
                    hj, hw = compute_seam_unified_weights(
                        h_pos.astype(np.float64),
                        seam_rig,
                        allowed_bones=BODY_SOMATIC_BONES,
                    )
                else:
                    if mname in ("Jaw", "TeethLower", "Tongue", "SkullMandible") and "Jaw" in bone_idx_by_name:
                        b_i = bone_idx_by_name["Jaw"]
                    elif mname == "Ear_L" and "Ear_L" in bone_idx_by_name:
                        b_i = bone_idx_by_name["Ear_L"]
                    elif mname == "Ear_R" and "Ear_R" in bone_idx_by_name:
                        b_i = bone_idx_by_name["Ear_R"]
                    else:
                        b_i = bone_idx_by_name.get("Head", 0)
                    skin_key = (len(h_pos), b_i)
                    with _CACHE_LOCK:
                        cached_skin = _HEAD_SKIN_CACHE.get(skin_key)
                    if cached_skin is not None:
                        hj, hw = cached_skin
                    else:
                        hj = np.zeros((len(h_pos), 4), dtype=np.uint16)
                        hj[:, 0] = b_i
                        hw = np.zeros((len(h_pos), 4), dtype=np.float32)
                        hw[:, 0] = 1.0
                        hj.setflags(write=False)
                        hw.setflags(write=False)
                        with _CACHE_LOCK:
                            if len(_HEAD_SKIN_CACHE) > 256:
                                _HEAD_SKIN_CACHE.clear()
                            _HEAD_SKIN_CACHE[skin_key] = (hj, hw)
                if hj.size == 0 or int(hj.max()) <= 255:
                    h_attrs["JOINTS_0"] = _add_accessor(
                        np.ascontiguousarray(hj, dtype=np.uint8), 5121, "VEC4", 34962
                    )
                else:
                    h_attrs["JOINTS_0"] = _add_accessor(hj, 5123, "VEC4", 34962)
                h_attrs["WEIGHTS_0"] = _add_accessor(hw, 5126, "VEC4", 34962)
            elif use_rig_fallback and joint_world is not None:
                hj, hw = compute_head_mesh_skin_weights(
                    mname, h_pos.astype(np.float64), joint_world, export_scale=scale
                )
                hj = np.ascontiguousarray(hj, dtype=np.uint16)
                hw = np.ascontiguousarray(hw, dtype=np.float32)
                h_attrs["JOINTS_0"] = _add_accessor(hj, 5123, "VEC4", 34962)
                h_attrs["WEIGHTS_0"] = _add_accessor(hw, 5126, "VEC4", 34962)
            if len(h_pos) <= 65535:
                h_idx_acc = _add_accessor(np.ascontiguousarray(h_idx, dtype=np.uint16), 5123, "SCALAR", 34963)
            else:
                h_idx_acc = _add_accessor(h_idx, 5125, "SCALAR", 34963)
            h_mat_idx = 0
            if head_material_map is not None and mname in head_material_map:
                cand_mat = int(head_material_map[mname])
                if 0 <= cand_mat < len(gltf_materials):
                    h_mat_idx = cand_mat
            elif not materials and len(gltf_materials) > 1:
                h_mat_idx = material_index_for_head_mesh(mname, mat_map)
            h_prim: dict[str, Any] = {
                "attributes": h_attrs,
                "indices": h_idx_acc,
                "mode": 4,
                "material": h_mat_idx,
            }
            h_mesh_entry: dict[str, Any] = {"name": mname, "primitives": [h_prim]}
            m_targets = head_morph_targets.get(mname) if head_morph_targets else None
            if m_targets:
                h_target_entries: list[dict[str, int]] = []
                h_target_names: list[str] = []
                h_target_weights: list[float] = []
                for t_idx, t in enumerate(m_targets):
                    if isinstance(t, (tuple, list)):
                        # (name, Blender Z-up delta) from build_head_morph_targets
                        t_name = str(t[0])
                        t_delta = np.ascontiguousarray(
                            export_head_positions(np.asarray(t[1], dtype=np.float64)),
                            dtype=np.float32,
                        )
                        if t_delta.shape != h_pos.shape or not np.isfinite(t_delta).all():
                            continue
                        t = {"name": t_name, "positions": t_delta, "weight": 0.0}
                    t_name = str(t.get("name", f"target_{t_idx}"))
                    t_delta = np.ascontiguousarray(t["positions"], dtype=np.float32)
                    if t_delta.shape != h_pos.shape:
                        raise GeometryError(
                            f"write_glb ({mname}): head morph target {t_name!r} shape "
                            f"{t_delta.shape} does not match mesh vertex shape {h_pos.shape}"
                        )
                    if not np.isfinite(t_delta).all():
                        raise GeometryError(
                            f"write_glb ({mname}): head morph target {t_name!r} has non-finite deltas"
                        )
                    if has_bake_xform:
                        td64 = t_delta.astype(np.float64) * mount_scale
                        if mount_rot_mat is not None:
                            td64 = td64 @ mount_rot_mat.T
                        t_delta = np.ascontiguousarray(td64, dtype=np.float32)
                    t_acc = _add_accessor(t_delta, 5126, "VEC3", 34962, with_minmax=True)
                    h_target_entries.append({"POSITION": t_acc})
                    h_target_names.append(t_name)
                    h_target_weights.append(float(t.get("weight", 0.0)))
                h_prim["targets"] = h_target_entries
                h_mesh_entry["weights"] = h_target_weights
                h_mesh_entry["extras"] = {"targetNames": h_target_names}
            meshes.append(h_mesh_entry)
            child_idx = len(nodes)
            child_node: dict[str, Any] = {"mesh": len(meshes) - 1, "name": mname}
            if skin_idx is not None:
                child_node["skin"] = skin_idx
            nodes.append(child_node)
            if armature_node_idx is not None:
                nodes[armature_node_idx]["children"].append(child_idx)
            else:
                scene_roots.append(child_idx)

    # 3. Socketed part meshes (already in glTF world space)
    for part in (part_meshes or ()):
        p_pos, p_vn, p_idx = _validate_and_prepare_mesh(
            part["name"], part["positions"], part["triangles"], coord_mode="gltf"
        )
        p_uv, p_tan = _cylindrical_uvs_and_tangents(p_pos, p_vn, p_idx)
        p_attrs: dict[str, int] = {
            "POSITION": _add_accessor(p_pos, 5126, "VEC3", 34962, with_minmax=True),
            "NORMAL": _add_accessor(p_vn, 5126, "VEC3", 34962),
            "TEXCOORD_0": _add_accessor(p_uv, 5126, "VEC2", 34962, with_minmax=True),
            "TANGENT": _add_accessor(p_tan, 5126, "VEC4", 34962),
        }
        if has_skin and part.get("joints") is not None and part.get("weights") is not None:
            p_attrs["JOINTS_0"] = _add_accessor(
                np.ascontiguousarray(part["joints"], dtype=np.uint16), 5123, "VEC4", 34962
            )
            p_attrs["WEIGHTS_0"] = _add_accessor(
                np.ascontiguousarray(part["weights"], dtype=np.float32), 5126, "VEC4", 34962
            )
        p_mat_i = mat_map.get(part.get("material", "part_accent"), 0)
        p_prim = {
            "attributes": p_attrs,
            "indices": _add_accessor(p_idx.ravel(), 5125, "SCALAR", 34963),
            "mode": 4,
            "material": p_mat_i,
        }
        meshes.append({"name": part["name"], "primitives": [p_prim]})
        pnode: dict[str, Any] = {"mesh": len(meshes) - 1, "name": part["name"]}
        if skin_idx is not None:
            pnode["skin"] = skin_idx
        p_idx_node = len(nodes)
        nodes.append(pnode)
        if armature_node_idx is not None:
            nodes[armature_node_idx]["children"].append(p_idx_node)
        else:
            scene_roots.append(p_idx_node)

    # 4. Fur layer meshes (already in glTF world space)
    for fur_m in (fur_meshes or ()):
        f_pos, f_vn, f_idx = _validate_and_prepare_mesh(
            fur_m["name"], fur_m["positions"], fur_m["triangles"], coord_mode="gltf"
        )
        f_uv, f_tan = _cylindrical_uvs_and_tangents(f_pos, f_vn, f_idx)
        f_attrs: dict[str, int] = {
            "POSITION": _add_accessor(f_pos, 5126, "VEC3", 34962, with_minmax=True),
            "NORMAL": _add_accessor(f_vn, 5126, "VEC3", 34962),
            "TEXCOORD_0": _add_accessor(f_uv, 5126, "VEC2", 34962, with_minmax=True),
            "TANGENT": _add_accessor(f_tan, 5126, "VEC4", 34962),
        }
        if has_skin and fur_m.get("joints") is not None and fur_m.get("weights") is not None:
            f_attrs["JOINTS_0"] = _add_accessor(
                np.ascontiguousarray(fur_m["joints"], dtype=np.uint16), 5123, "VEC4", 34962
            )
            f_attrs["WEIGHTS_0"] = _add_accessor(
                np.ascontiguousarray(fur_m["weights"], dtype=np.float32), 5126, "VEC4", 34962
            )
        f_mat_i = mat_map.get(fur_m.get("material", "fur_coat"), 0)
        f_prim = {
            "attributes": f_attrs,
            "indices": _add_accessor(f_idx.ravel(), 5125, "SCALAR", 34963),
            "mode": 4,
            "material": f_mat_i,
        }
        meshes.append({"name": fur_m["name"], "primitives": [f_prim]})
        fnode: dict[str, Any] = {"mesh": len(meshes) - 1, "name": fur_m["name"]}
        if skin_idx is not None:
            fnode["skin"] = skin_idx
        f_idx_node = len(nodes)
        nodes.append(fnode)
        if armature_node_idx is not None:
            nodes[armature_node_idx]["children"].append(f_idx_node)
        else:
            scene_roots.append(f_idx_node)

    # 5. Fallback 36-bone skeleton nodes and skin when include_skin=True without explicit skin dict
    if use_rig_fallback and ibms_fallback is not None:
        for spec in bone_specs:
            ni = len(nodes)
            bone_node_indices[spec["name"]] = ni
            nodes.append({
                "name": spec["name"],
                "translation": spec["translation"],
            })
        for spec in bone_specs:
            parent_name = spec["parent"]
            if parent_name is not None:
                p_ni = bone_node_indices[parent_name]
                nodes[p_ni].setdefault("children", []).append(bone_node_indices[spec["name"]])
            else:
                scene_roots.append(bone_node_indices[spec["name"]])
        ibm_acc = _add_accessor(ibms_fallback, 5126, "MAT4", None, with_minmax=False)
        skins_json.append({
            "name": "AnthroForgeRig36",
            "skeleton": bone_node_indices["Root"],
            "joints": [bone_node_indices[spec["name"]] for spec in bone_specs],
            "inverseBindMatrices": ibm_acc,
        })

    bin_byte_length = offset
    is_rigged = bool(skins_json)
    if is_rigged:
        joint_count = len(skins_json[0].get("joints") or [])
        rig_status = "skinned_36_bone" if joint_count == 36 else "skinned"
    else:
        rig_status = "unskinned_static_mesh"
    asset_extras: dict[str, Any] = {
        "rigged": is_rigged,
        "rig_status": rig_status,
    }
    if extras is not None:
        asset_extras.update(extras)
    asset: dict[str, Any] = {
        "version": "2.0",
        "generator": generator,
        "extras": asset_extras,
    }
    gltf: dict[str, Any] = {
        "asset": asset,
        "scene": 0,
        "scenes": [{"nodes": scene_roots}],
        "nodes": nodes,
        "meshes": meshes,
        "buffers": [{"byteLength": bin_byte_length}],
        "bufferViews": views,
        "accessors": accessors,
    }
    if skins_json:
        gltf["skins"] = skins_json
    if textures:
        gltf["samplers"] = [
            {"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}
        ]
        gltf["images"] = images
        gltf["textures"] = textures
    if gltf_materials:
        gltf["materials"] = gltf_materials
        exts_used: set[str] = set()
        for mat_obj in gltf_materials:
            exts_used.update((mat_obj.get("extensions") or {}).keys())
        if exts_used:
            gltf["extensionsUsed"] = sorted(exts_used)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    prefix = _pack_glb_prefix(gltf, bin_byte_length)
    with path.open("wb", buffering=2 * 1024 * 1024) as fh:
        fh.write(prefix)
        fh.writelines(bin_parts)
    return path


def export_web_morph_pack_glb(
    path: str | Path,
    base: BasePackage,
    slider_registry: Any,
    workspace_root: str | Path,
) -> tuple[Path, list[dict[str, Any]]]:
    """Emit a compact float32 GLB morph pack for ``base`` containing positions-only
    morph targets (LIN and, when gravity-coupled, SAG) for every instanced slider
    on that base (INTEGRATION.md §3.2)."""
    targets: dict[str, np.ndarray] = {}
    manifest: list[dict[str, Any]] = []
    for sid in slider_registry.ids():
        rec = slider_registry.get(sid)
        inst = (rec.instances or {}).get(base.id)
        if inst is None:
            continue
        fld = load_instance(
            sid, inst, base.id, base.n_verts, workspace_root,
            source_verts=base.source_n_verts,
        )
        lin_name = f"{sid}__LIN"
        targets[lin_name] = fld.linear
        entry: dict[str, Any] = {
            "slider_id": sid,
            "base_id": base.id,
            "linear_target": lin_name,
            "sag_target": None,
            "gamma": float(fld.gamma),
            "max_value": float(fld.max_value or 1.0),
        }
        if fld.sag is not None:
            sag_name = f"{sid}__SAG"
            targets[sag_name] = fld.sag
            entry["sag_target"] = sag_name
        manifest.append(entry)
    out = write_glb(
        path,
        base.positions,
        base.triangles,
        include_skin=True,
        morph_targets=targets,
    )
    return out, manifest
