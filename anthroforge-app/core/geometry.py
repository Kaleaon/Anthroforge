"""Geometry layer — .target instances applied to a base mesh and GLB serialization.

The canonical slider record (core/sliders.py) is base-independent
semantics; the *instance* is the per-base vertex field. Instances on
disk are MakeHuman/MPFB ``.target`` files: sparse lines
``<vertex_index> <dx> <dy> <dz>`` under a ``# basemesh hm08`` header.

Units/axes (verified against the proof lineage's own QA numbers —
first-proof GRAVITY_V5.md v5.1 addendum: navel displacement at +1 is
forward 11.14 cm / down 6.99 cm, which only this mapping reproduces):

- .target deltas are in **decimetres**, in base.obj axis order.
- Base packages store positions as ``[obj.x, obj.z, obj.y] * 0.1 m``
  (frame 1, see core/bases.py), so a file delta ``(dx, dy, dz)`` maps
  to stored ``(dx, dz, dy) * 0.1`` metres.

Two instance shapes are supported, declared in the record's
``instances[<base_id>]`` entry:

- ``{"file": ...}`` — one linear field: ``pos = base + w * field``.
- ``{"components": {"combined": ..., "sag": ..., "gamma": g}}`` — a
  gravity-coupled field (the belly lineage): the combined file is
  ``LIN + SAG`` at +1, so ``LIN = combined - sag`` and
  ``pos = base + w * LIN + sign(w) * |w|**gamma * SAG``.
  This reproduces the authored shape function exactly, instead of
  linearly scaling a baked combined field.

A components entry may also carry ``"variants": {"contact": file}``:
an alternate combined field (the belly v5.2 thigh-contact build)
selectable per build; the sag decomposition is retained against the
variant, as the v5.2 record documents it.

An instance may instead (or additionally) declare ``"arrays"``: a
canonical-precision .npz pack under ``library/instances/`` with named
float64 fields (``linear``, optional ``sag``/``gamma``, optional
per-variant ``linear`` keys). When present, the arrays form wins —
the .target files remain the MPFB interchange form, but their 0.1 mm
rounding is coarser than the fold gate's thinnest margin in the
lineage (belly at +1: canonical min normal dot +0.0018).
"""

from __future__ import annotations

import json as _json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import GeometryError

DM_M = 0.1  # .target deltas are decimetres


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
    field = np.zeros((n_verts, 3), dtype=np.float64)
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
            field[idx] = (dx * DM_M, dz * DM_M, dy * DM_M)
    if not seen:
        raise GeometryError(f"target instance {path}: no vertex deltas found")
    return field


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


@dataclass
class InstanceField:
    """A slider's field on one base, ready to evaluate at any value."""

    slider_id: str
    base_id: str
    linear: np.ndarray                       # (n_verts, 3) metres
    sag: np.ndarray | None = None            # gravity component, if coupled
    gamma: float = 2.0
    segments: tuple[tuple[float, float, np.ndarray], ...] = ()
    contact_keys: tuple[tuple[float, np.ndarray], ...] = ()
    max_value: float | None = None

    def __post_init__(self) -> None:
        self.linear = np.asarray(self.linear, dtype=np.float64)
        if self.linear.ndim != 2 or self.linear.shape[1:] != (3,):
            raise GeometryError(
                f"slider {self.slider_id!r}: linear field must have shape (N, 3), "
                f"got {self.linear.shape}"
            )
        if not np.isfinite(self.linear).all():
            raise GeometryError(f"slider {self.slider_id!r}: linear field contains non-finite values")
        if self.sag is not None:
            self.sag = np.asarray(self.sag, dtype=np.float64)
            if self.sag.shape != self.linear.shape:
                raise GeometryError(
                    f"slider {self.slider_id!r}: sag field shape {self.sag.shape} "
                    f"does not match linear field {self.linear.shape}"
                )
            if not np.isfinite(self.sag).all():
                raise GeometryError(f"slider {self.slider_id!r}: sag field contains non-finite values")
        try:
            self.gamma = float(self.gamma)
        except (TypeError, ValueError) as exc:
            raise GeometryError(f"slider {self.slider_id!r}: gamma must be a finite positive number") from exc
        if not np.isfinite(self.gamma) or self.gamma <= 0:
            raise GeometryError(f"slider {self.slider_id!r}: gamma must be a finite positive number")

        norm_segments: list[tuple[float, float, np.ndarray]] = []
        prev_to: float | None = None
        for seg_from, seg_to, seg_delta in self.segments:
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
            if arr.shape != self.linear.shape or not np.isfinite(arr).all():
                raise GeometryError(
                    f"slider {self.slider_id!r}: segment [{s0}, {s1}] field must be finite "
                    f"with shape {self.linear.shape}, got {arr.shape}"
                )
            norm_segments.append((s0, s1, arr))
            prev_to = s1
        self.segments = tuple(norm_segments)

        norm_keys: list[tuple[float, np.ndarray]] = []
        prev_key = 0.0
        for key_at, key_field in sorted(self.contact_keys, key=lambda item: float(item[0])):
            k = float(key_at)
            if not np.isfinite(k) or k <= prev_key:
                raise GeometryError(
                    f"slider {self.slider_id!r}: contact key_at must be strictly increasing "
                    f"positive finite numbers, got {key_at}"
                )
            arr = np.asarray(key_field, dtype=np.float64)
            if arr.shape != self.linear.shape or not np.isfinite(arr).all():
                raise GeometryError(
                    f"slider {self.slider_id!r}: contact key@{k} field must be finite "
                    f"with shape {self.linear.shape}, got {arr.shape}"
                )
            norm_keys.append((k, arr))
            prev_key = k
        self.contact_keys = tuple(norm_keys)

        if self.max_value is None:
            self.max_value = self.segments[-1][1] if self.segments else 1.0
        else:
            self.max_value = float(self.max_value)
            if not np.isfinite(self.max_value) or self.max_value <= 0:
                raise GeometryError(
                    f"slider {self.slider_id!r}: max_value must be a finite positive number"
                )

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

    def _contact_at(self, w: float) -> np.ndarray:
        """Piecewise-linear interpolation across total-field contact keys."""
        if not self.contact_keys or w <= 0.0:
            return np.zeros_like(self.linear)
        k0, f0 = self.contact_keys[0]
        if w <= k0:
            return (w / k0) * f0
        for (ka, fa), (kb, fb) in zip(self.contact_keys, self.contact_keys[1:]):
            if w <= kb:
                return fa + (fb - fa) * ((w - ka) / (kb - ka))
        return self.contact_keys[-1][1].copy()

    def at(self, value: float) -> np.ndarray:
        """The displacement field at slider value ``value``."""
        w, _ = self.clamp(value)
        w_base = min(w, 1.0)
        disp = w_base * self.linear
        if self.sag is not None and w_base > 0.0:
            disp = disp + (w_base ** self.gamma) * self.sag
        for seg_from, seg_to, seg_delta in self.segments:
            if w > seg_from:
                t = min(1.0, (w - seg_from) / (seg_to - seg_from))
                disp = disp + t * seg_delta
        if self.contact_keys and w > 0.0:
            disp = disp + self._contact_at(w)
        return disp


def _resolve(workspace_root: Path, rel: str, slider_id: str) -> Path:
    # Confine the resolved path to the workspace: instance records
    # are library data, and a crafted "file"/"pack" entry must not be
    # able to walk out of the library (e.g. "../../etc/passwd").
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
    return p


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
    """Load one record instance entry as an :class:`InstanceField`.

    ``instance`` is the record's ``instances[base_id]`` dict. File
    paths inside it are workspace-relative (the library convention:
    instances live with their proof, e.g.
    ``anthroforge-v2/bara-proof/body.muscle.target``)."""
    root = Path(workspace_root)
    if not isinstance(instance, dict):
        raise GeometryError(f"slider {slider_id!r}: instance for base {base_id!r} "
                            "must be an object with 'file' or 'components'")
    arrays = instance.get("arrays")
    if arrays is not None:
        # Canonical-precision form (library/instances/*.npz): the
        # .target interchange files round deltas to 0.1 mm, which moves
        # the belly lineage's thinnest fold-gate face across zero — the
        # app builds from the proofs' full-precision fields instead.
        pack_path = _resolve(root, arrays["pack"], slider_id)
        try:
            # Read inside the context manager: the extracted arrays
            # are .astype(np.float64) copies, so they outlive the file.
            # (np.load without `with` leaked the NpzFile handle.)
            with np.load(pack_path) as data:
                linear_key = arrays["linear"]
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
                sag = (data[arrays["sag"]].astype(np.float64)
                       if arrays.get("sag") else None)
                segments: list[tuple[float, float, np.ndarray]] = []
                for sspec in arrays.get("segments") or ():
                    segments.append((
                        float(sspec["from"]),
                        float(sspec["to"]),
                        data[sspec["key"]].astype(np.float64),
                    ))
        except GeometryError:
            raise
        except (OSError, KeyError, ValueError) as exc:
            raise GeometryError(
                f"slider {slider_id!r}: unreadable instance pack {pack_path} ({exc})"
            ) from exc
        if linear.shape != (n_verts, 3):
            raise GeometryError(
                f"slider {slider_id!r}: instance pack field shape {linear.shape} "
                f"does not match base vertex count {n_verts}"
            )
        return InstanceField(
            slider_id=slider_id, base_id=base_id, linear=linear, sag=sag,
            gamma=float(arrays.get("gamma", 2.0)),
            segments=tuple(segments),
            contact_keys=tuple(contact_keys),
        )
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
                        parse_target(_resolve(root, kspec["target"], slider_id), n_verts),
                    ))
            else:
                combined_rel = vrel
        if not combined_rel or "sag" not in comps:
            raise GeometryError(
                f"slider {slider_id!r}: components instance needs 'combined' and 'sag'"
            )
        combined = parse_target(_resolve(root, combined_rel, slider_id), n_verts,
                                source_verts=source_verts)
        sag = parse_target(_resolve(root, comps["sag"], slider_id), n_verts,
                           source_verts=source_verts)
        segments = []
        for sspec in comps.get("segments") or ():
            segments.append((
                float(sspec["from"]),
                float(sspec["to"]),
                parse_target(_resolve(root, sspec["target"], slider_id), n_verts,
                             source_verts=source_verts),
            ))
        return InstanceField(
            slider_id=slider_id, base_id=base_id,
            linear=combined - sag, sag=sag,
            gamma=float(comps.get("gamma", 2.0)),
            segments=tuple(segments),
            contact_keys=tuple(contact_keys),
        )
    rel = instance.get("file")
    if not rel:
        raise GeometryError(
            f"slider {slider_id!r}: instance for base {base_id!r} declares "
            "neither 'file' nor 'components'"
        )
    return InstanceField(
        slider_id=slider_id, base_id=base_id,
        linear=parse_target(_resolve(root, rel, slider_id), n_verts,
                            source_verts=source_verts),
    )


def _triangle_cross(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    tris = positions[triangles]
    return np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])


def _unit_rows(vectors: np.ndarray) -> np.ndarray:
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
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


def vertex_normals(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Smooth per-vertex unit normals averaged over incident faces."""
    fn = np.ascontiguousarray(face_normals(positions, triangles), dtype=np.float32)
    if not np.isfinite(fn).all():
        raise GeometryError("write_glb: computed normals contain non-finite values")
    vn = np.zeros_like(positions, dtype=np.float32)
    flat = triangles.ravel()
    np.add.at(vn, flat, np.repeat(fn, 3, axis=0))
    ln = np.linalg.norm(vn, axis=1, keepdims=True)
    return np.divide(vn, ln, out=np.zeros_like(vn), where=ln > 0).astype(np.float32)


def count_flips(
    base_positions: np.ndarray,
    positions: np.ndarray,
    triangles: np.ndarray,
    face_mask: np.ndarray | None = None,
) -> int:
    """Fold gate: faces whose normal flipped vs the base pose — the
    hard QA gate every proof in the lineage ships against (0 flips at
    +1). ``face_mask`` restricts the count (e.g. body faces only)."""
    nb = face_normals(base_positions, triangles)
    nn = face_normals(positions, triangles)
    dots = np.einsum("ij,ij->i", nb, nn)
    if face_mask is not None:
        dots = dots[face_mask]
    return int((dots < 0).sum())


def degenerate_face_mask(positions: np.ndarray, triangles: np.ndarray, *, area_epsilon: float = 1e-12) -> np.ndarray:
    """Return a per-face mask for collapsed or non-finite triangles."""
    pos, tris = _validate_mesh_arrays(positions, triangles)
    magnitude = np.linalg.norm(_triangle_cross(pos, tris), axis=1)
    return ~np.isfinite(magnitude) | (magnitude <= area_epsilon)


def count_degenerate_faces(positions: np.ndarray, triangles: np.ndarray, *, area_epsilon: float = 1e-12) -> int:
    """Count faces with cross-product magnitude at or below epsilon (m^2)."""
    return int(degenerate_face_mask(positions, triangles, area_epsilon=area_epsilon).sum())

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


def _prepare_glb_mesh_arrays(
    positions: np.ndarray,
    triangles: np.ndarray,
    label: str = "write_glb",
    *,
    convert_frame1: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    source_positions, source_triangles = _validate_mesh_arrays(
        positions,
        triangles,
        prefix=f"{label}: ",
        require_non_empty=True,
        require_integer_indices=True,
    )
    # Convert Frame-1 [x, depth, height] -> glTF [x, height(+Y), depth(+Z)]
    # WITHOUT reversing triangle indices (restores outward right-handed winding).
    if convert_frame1:
        source_positions = export_positions(source_positions)
    pos = np.ascontiguousarray(source_positions, dtype=np.float32)
    tris = np.ascontiguousarray(source_triangles, dtype=np.uint32)
    # A non-finite vertex would serialise as an invalid NaN/Infinity
    # token in the glTF JSON chunk (accessor min/max) — refuse the
    # export instead of writing a file no strict parser accepts.
    if not np.isfinite(pos).all():
        raise GeometryError(
            f"{label}: vertex positions contain non-finite values (NaN or infinity) — "
            "refusing to write an invalid GLB"
        )
    return pos, tris


def write_glb(
    path: str | Path,
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    skin: dict[str, Any] | None = None,
    morph_targets: list[dict[str, Any]] | None = None,
    morph_weights: list[float] | None = None,
    extra_primitives: list[dict[str, Any]] | None = None,
    colors: np.ndarray | None = None,
    mesh_name: str = "body",
    convert_frame1: bool = True,
) -> Path:
    """Write a valid right-handed Y-up, Z-forward GLB 2.0 binary file.

    When ``convert_frame1=True`` (the default), converts stored Frame-1
    coordinates ``[x, depth, height]`` into glTF Y-up ``[x, height, depth]``.
    Callers passing pre-converted Y-up coordinates (e.g. rigged builds and
    web packs) pass ``convert_frame1=False``.

    When ``skin`` is omitted, writes a minimal geometry-only GLB with a
    single-sided PBR material. When ``skin`` is provided, serializes the
    single-armature 36-bone glTF ``skins`` hierarchy (CONTRACT_BONES +
    inverseBindMatrices), ``JOINTS_0``, ``WEIGHTS_0``, optional
    ``morph_targets`` (POSITION deltas + targetNames + weights), and
    ``extra_primitives`` (attached modular anatomy/hair meshes bound to
    the same armature).
    """
    pos, tris = _prepare_glb_mesh_arrays(
        positions, triangles, "write_glb", convert_frame1=convert_frame1
    )
    vn = vertex_normals(pos, tris)

    bin_parts: list[bytes] = []
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    offset = 0

    def add_buffer_accessor(
        arr: np.ndarray,
        component_type: int,
        acc_type: str,
        *,
        target: int | None = None,
        with_minmax: bool = False,
    ) -> int:
        nonlocal offset
        contig = np.ascontiguousarray(arr)
        raw_bytes = contig.tobytes()
        padded = raw_bytes + b"\x00" * (-len(raw_bytes) % 4)
        bv_entry: dict[str, Any] = {
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": len(raw_bytes),
        }
        if target is not None:
            bv_entry["target"] = target
        bv_idx = len(views)
        views.append(bv_entry)
        bin_parts.append(padded)
        offset += len(padded)

        acc_entry: dict[str, Any] = {
            "bufferView": bv_idx,
            "componentType": component_type,
            "count": int(len(contig)) if acc_type != "SCALAR" else int(contig.size),
            "type": acc_type,
        }
        if with_minmax:
            acc_entry["min"] = contig.min(axis=0).tolist()
            acc_entry["max"] = contig.max(axis=0).tolist()
        acc_idx = len(accessors)
        accessors.append(acc_entry)
        return acc_idx

    def build_primitive_json(
        p_pos: np.ndarray,
        p_vn: np.ndarray,
        p_tris: np.ndarray,
        *,
        p_colors: np.ndarray | None = None,
        p_joints: np.ndarray | None = None,
        p_weights: np.ndarray | None = None,
        p_targets: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        pos_acc = add_buffer_accessor(p_pos, 5126, "VEC3", target=34962, with_minmax=True)
        nrm_acc = add_buffer_accessor(p_vn, 5126, "VEC3", target=34962)
        idx_acc = add_buffer_accessor(p_tris.ravel(), 5125, "SCALAR", target=34963)
        attrs: dict[str, int] = {"POSITION": pos_acc, "NORMAL": nrm_acc}
        if p_colors is not None:
            col = np.ascontiguousarray(p_colors, dtype=np.float32)
            if col.shape != (len(p_pos), 4):
                raise GeometryError(f"write_glb: COLOR_0 shape {col.shape} != ({len(p_pos)}, 4)")
            attrs["COLOR_0"] = add_buffer_accessor(col, 5126, "VEC4", target=34962)
        if p_joints is not None and p_weights is not None:
            j_arr = np.ascontiguousarray(p_joints, dtype=np.uint16)
            w_arr = np.ascontiguousarray(p_weights, dtype=np.float32)
            if j_arr.shape != (len(p_pos), 4) or w_arr.shape != (len(p_pos), 4):
                raise GeometryError(
                    f"write_glb: JOINTS_0/WEIGHTS_0 must have shape ({len(p_pos)}, 4)"
                )
            if not np.isfinite(w_arr).all():
                raise GeometryError("write_glb: WEIGHTS_0 contains non-finite values")
            attrs["JOINTS_0"] = add_buffer_accessor(j_arr, 5123, "VEC4", target=34962)
            attrs["WEIGHTS_0"] = add_buffer_accessor(w_arr, 5126, "VEC4", target=34962)

        prim_json: dict[str, Any] = {
            "attributes": attrs,
            "indices": idx_acc,
            "mode": 4,
            "material": 0,
        }
        if p_targets:
            target_entries: list[dict[str, int]] = []
            for t in p_targets:
                tdelta = np.ascontiguousarray(t["positions"], dtype=np.float32)
                if tdelta.shape != p_pos.shape:
                    raise GeometryError(
                        f"write_glb: morph target {t.get('name')!r} shape {tdelta.shape} "
                        f"does not match mesh vertex shape {p_pos.shape}"
                    )
                if not np.isfinite(tdelta).all():
                    raise GeometryError(f"write_glb: morph target {t.get('name')!r} has non-finite deltas")
                t_acc = add_buffer_accessor(tdelta, 5126, "VEC3", target=34962, with_minmax=True)
                target_entries.append({"POSITION": t_acc})
            prim_json["targets"] = target_entries
        return prim_json

    body_joints = skin["joints_0"] if skin is not None else None
    body_weights = skin["weights_0"] if skin is not None else None
    body_prim = build_primitive_json(
        pos,
        vn,
        tris,
        p_colors=colors,
        p_joints=body_joints,
        p_weights=body_weights,
        p_targets=morph_targets,
    )

    body_mesh_entry: dict[str, Any] = {
        "name": mesh_name,
        "primitives": [body_prim],
    }
    if morph_targets:
        target_names = [str(t.get("name", f"target_{i}")) for i, t in enumerate(morph_targets)]
        weights_list = (
            [float(w) for w in morph_weights]
            if morph_weights is not None
            else [float(t.get("weight", 0.0)) for t in morph_targets]
        )
        body_mesh_entry["weights"] = weights_list
        body_mesh_entry["extras"] = {"targetNames": target_names}

    meshes: list[dict[str, Any]] = [body_mesh_entry]

    # Attached modular part meshes (each part primitive becomes a named skinned mesh object)
    extra_mesh_indices: list[tuple[str, int, bool]] = []
    for ep in extra_primitives or []:
        ep_pos, ep_tris = _prepare_glb_mesh_arrays(ep["positions"], ep["triangles"], f"write_glb({ep.get('name', 'part')})")
        ep_vn = vertex_normals(ep_pos, ep_tris)
        ep_skinned = skin is not None and ep.get("joints_0") is not None and ep.get("weights_0") is not None
        ep_prim = build_primitive_json(
            ep_pos,
            ep_vn,
            ep_tris,
            p_colors=ep.get("colors"),
            p_joints=ep.get("joints_0") if ep_skinned else None,
            p_weights=ep.get("weights_0") if ep_skinned else None,
            p_targets=ep.get("morph_targets"),
        )
        ep_name = str(ep.get("name", f"part_{len(meshes)}"))
        ep_mesh: dict[str, Any] = {"name": ep_name, "primitives": [ep_prim]}
        if ep.get("morph_targets"):
            ep_t_names = [str(t.get("name", f"target_{i}")) for i, t in enumerate(ep["morph_targets"])]
            ep_w = [float(t.get("weight", 0.0)) for t in ep["morph_targets"]]
            ep_mesh["weights"] = ep_w
            ep_mesh["extras"] = {"targetNames": ep_t_names}
        meshes.append(ep_mesh)
        extra_mesh_indices.append((ep_name, len(meshes) - 1, ep_skinned))

    nodes: list[dict[str, Any]] = []
    scene_roots: list[int] = []
    skins_json: list[dict[str, Any]] = []

    if skin is None:
        nodes.append({"mesh": 0, "name": mesh_name})
        scene_roots.append(0)
        for ep_name, m_idx, _ in extra_mesh_indices:
            nodes.append({"mesh": m_idx, "name": ep_name})
            scene_roots.append(len(nodes) - 1)
    else:
        bone_names: list[str] = list(skin["bone_names"])
        parents: dict[str, str | None] = dict(skin["parents"])
        local_tr: dict[str, list[float]] = dict(skin["local_translations"])
        ibms = np.ascontiguousarray(skin["inverse_bind_matrices"], dtype=np.float32).reshape(len(bone_names), 16)
        ibm_acc = add_buffer_accessor(ibms, 5126, "MAT4")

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
        body_node_idx = len(nodes)
        nodes.append({"name": mesh_name, "mesh": 0, "skin": 0})
        armature_children.append(body_node_idx)

        for ep_name, m_idx, ep_skinned in extra_mesh_indices:
            ep_node: dict[str, Any] = {"name": ep_name, "mesh": m_idx}
            if ep_skinned:
                ep_node["skin"] = 0
            ep_ni = len(nodes)
            nodes.append(ep_node)
            armature_children.append(ep_ni)

        nodes[armature_node_idx]["children"] = armature_children

    bin_blob = b"".join(bin_parts)
    gltf: dict[str, Any] = {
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
    if skins_json:
        gltf["skins"] = skins_json

    # glTF: the JSON chunk is padded with spaces (0x20), the BIN chunk
    # with zeros — strict parsers reject NUL-padded JSON.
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
