"""Geometry layer — .target instances applied to a base mesh.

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

from dataclasses import dataclass
from pathlib import Path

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


def compute_vertex_normals(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Compute unit per-vertex normals (float32) on welded canonical topology."""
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

    tri_pos = pos[tris]
    fn = np.cross(tri_pos[:, 1] - tri_pos[:, 0], tri_pos[:, 2] - tri_pos[:, 0])
    vn = np.zeros_like(pos, dtype=np.float64)
    np.add.at(vn, tris.ravel(), np.repeat(fn, 3, axis=0))
    ln = np.linalg.norm(vn, axis=1, keepdims=True)
    unit = np.where(ln > 1e-12, vn / np.maximum(ln, 1e-12), np.array([0.0, 1.0, 0.0]))
    return np.ascontiguousarray(unit, dtype=np.float32)


def split_uv_seams(
    positions: np.ndarray,
    triangles: np.ndarray,
    uvs: np.ndarray,
    uv_triangles: np.ndarray,
    normals: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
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

    tris_i64 = tris.astype(np.int64, copy=False)
    uv_tris_i64 = uv_tris.astype(np.int64, copy=False)

    # Determine per-triangle UV orientation sign (0 = positive/degenerate, 1 = mirrored negative)
    # so shared-texel mirror seams split cleanly for opposite tangent handedness.
    duv1 = uv[uv_tris_i64[:, 1]] - uv[uv_tris_i64[:, 0]]
    duv2 = uv[uv_tris_i64[:, 2]] - uv[uv_tris_i64[:, 0]]
    det = duv1[:, 0] * duv2[:, 1] - duv2[:, 0] * duv1[:, 1]
    mirrored_flag = (det < -1e-12).astype(np.int64)
    corner_mirror = np.repeat(mirrored_flag, 3)

    v_flat = tris_i64.ravel()
    uv_flat = uv_tris_i64.ravel()
    n_uv = np.int64(len(uv))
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

    wedge_pos = np.ascontiguousarray(pos[w_v], dtype=np.float32)
    wedge_nrm = np.ascontiguousarray(nrm[w_v], dtype=np.float32)
    wedge_uv = np.ascontiguousarray(uv[w_uv], dtype=np.float32)
    wedge_tris = np.ascontiguousarray(inverse.reshape(-1, 3), dtype=np.uint32)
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
    uv = np.asarray(uvs, dtype=np.float64)
    tris = np.asarray(triangles)

    if pos.ndim != 2 or pos.shape[1:] != (3,) or not len(pos):
        raise GeometryError(f"compute_tangents: positions must have shape (N, 3), got {pos.shape}")
    if nrm.shape != pos.shape:
        raise GeometryError(f"compute_tangents: normals shape {nrm.shape} != positions {pos.shape}")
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

    nrm_len = np.linalg.norm(nrm, axis=1, keepdims=True)
    nrm = np.where(nrm_len > 1e-12, nrm / np.maximum(nrm_len, 1e-12), np.array([0.0, 1.0, 0.0]))

    tris_i64 = tris.astype(np.int64, copy=False)
    i0, i1, i2 = tris_i64[:, 0], tris_i64[:, 1], tris_i64[:, 2]
    e1 = pos[i1] - pos[i0]
    e2 = pos[i2] - pos[i0]
    duv1 = uv[i1] - uv[i0]
    duv2 = uv[i2] - uv[i0]

    det = duv1[:, 0] * duv2[:, 1] - duv2[:, 0] * duv1[:, 1]
    valid = np.abs(det) > 1e-12
    inv_det = np.where(valid, 1.0 / np.where(valid, det, 1.0), 0.0)

    sdir = (duv2[:, 1:2] * e1 - duv1[:, 1:2] * e2) * inv_det[:, None]
    tdir = (duv1[:, 0:1] * e2 - duv2[:, 0:1] * e1) * inv_det[:, None]

    tan1 = np.zeros_like(pos)
    tan2 = np.zeros_like(pos)
    for corner in (i0, i1, i2):
        np.add.at(tan1, corner, sdir)
        np.add.at(tan2, corner, tdir)

    t_ortho = tan1 - nrm * np.einsum("ij,ij->i", nrm, tan1)[:, None]
    t_len = np.linalg.norm(t_ortho, axis=1)

    ref_x = np.broadcast_to(np.array([1.0, 0.0, 0.0]), pos.shape)
    ref_z = np.broadcast_to(np.array([0.0, 0.0, 1.0]), pos.shape)
    fallback_axis = np.where(np.abs(nrm[:, 0:1]) < 0.9, ref_x, ref_z)
    fallback = np.cross(nrm, fallback_axis)
    fallback /= np.maximum(np.linalg.norm(fallback, axis=1, keepdims=True), 1e-12)

    good = t_len > 1e-8
    t_unit = np.where(good[:, None], t_ortho / np.maximum(t_len[:, None], 1e-12), fallback)

    cross_nt = np.cross(nrm, t_unit)
    handed = np.where(np.einsum("ij,ij->i", cross_nt, tan2) < 0.0, -1.0, 1.0)
    handed = np.where(good, handed, 1.0)
    return np.ascontiguousarray(np.concatenate([t_unit, handed[:, None]], axis=1), dtype=np.float32)


def build_gltf_material_spec(
    record: "object",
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


def write_glb(
    path: str | Path,
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    normals: np.ndarray | None = None,
    uvs: np.ndarray | None = None,
    uv_triangles: np.ndarray | None = None,
    tangents: np.ndarray | None = None,
    materials: list[dict] | None = None,
    primitives: list[dict] | None = None,
    compute_missing_tangents: bool = True,
) -> Path:
    """Write a self-contained binary glTF 2.0 (GLB) file.

    Backward-compatible with ``write_glb(path, positions, triangles)`` (writes
    ``POSITION``, ``NORMAL``, and ``uint32`` ``indices``). When ``uvs`` /
    ``uv_triangles`` / ``materials`` / ``primitives`` are supplied, splits UV
    seam wedges as needed, computes ``TANGENT`` (``VEC4``) attributes, embeds
    PNG textures into ``BIN`` bufferViews with zero external URIs, serializes
    ratified ``KHR_materials_*`` extensions, and strips
    ``KHR_materials_anisotropy`` from any primitive lacking both ``TANGENT``
    and ``normalTexture`` (FUR_SHADING.md §2.3 / §5.4).
    """
    import copy
    import hashlib
    import json as _json
    import struct

    def _validate_and_prepare_prim(p_dict: dict) -> dict:
        src_pos, src_tris = _validate_mesh_arrays(
            p_dict["positions"],
            p_dict["triangles"],
            prefix="write_glb: ",
            require_non_empty=True,
            require_integer_indices=True,
        )
        # Convert Frame-1 [x, depth, height] -> glTF [x, height(+Y), depth(+Z)]
        # WITHOUT reversing triangle indices (restores outward right-handed winding).
        exp_pos = export_positions(src_pos)

        pos_f32 = np.ascontiguousarray(exp_pos, dtype=np.float32)
        if not np.isfinite(pos_f32).all():
            raise GeometryError(
                "write_glb: vertex positions contain non-finite values (NaN or infinity) — "
                "refusing to write an invalid GLB"
            )

        p_normals = p_dict.get("normals")
        p_uvs = p_dict.get("uvs")
        p_uv_tris = p_dict.get("uv_triangles")
        p_tangents = p_dict.get("tangents")
        auto_tan = bool(p_dict.get("compute_missing_tangents", compute_missing_tangents))

        if p_uvs is not None and p_uv_tris is not None:
            pos_f32, vn_f32, uv_f32, idx_u32 = split_uv_seams(
                exp_pos, src_tris, p_uvs, p_uv_tris, normals=p_normals
            )
        else:
            idx_u32 = np.ascontiguousarray(src_tris, dtype=np.uint32)
            if p_normals is not None:
                vn_f32 = np.ascontiguousarray(p_normals, dtype=np.float32)
                if vn_f32.shape != pos_f32.shape or not np.isfinite(vn_f32).all():
                    raise GeometryError("write_glb: normals must be finite with shape (N, 3)")
            else:
                nrm = np.ascontiguousarray(face_normals(pos_f32, idx_u32), dtype=np.float32)
                if not np.isfinite(nrm).all():
                    raise GeometryError("write_glb: computed normals contain non-finite values")
                vn = np.zeros_like(pos_f32)
                np.add.at(vn, idx_u32.ravel(), np.repeat(nrm, 3, axis=0))
                vn_f32 = _unit_rows(vn).astype(np.float32)

            if p_uvs is not None:
                uv_arr = np.asarray(p_uvs, dtype=np.float64)
                if uv_arr.shape != (len(pos_f32), 2) or not np.isfinite(uv_arr).all():
                    raise GeometryError(
                        f"write_glb: per-vertex uvs must be finite with shape ({len(pos_f32)}, 2)"
                    )
                if uv_arr.min() < -1e-6 or uv_arr.max() > 1.0 + 1e-6:
                    raise GeometryError(
                        f"write_glb: UV coordinates must lie in single [0, 1] tile (no UDIMs); "
                        f"got [{uv_arr.min():.4f}, {uv_arr.max():.4f}]"
                    )
                uv_f32 = np.ascontiguousarray(np.clip(uv_arr, 0.0, 1.0), dtype=np.float32)
            else:
                uv_f32 = None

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

        return {
            "pos": pos_f32,
            "nrm": vn_f32,
            "uv": uv_f32,
            "tan": tan_f32,
            "idx": idx_u32,
            "material": p_dict.get("material"),
        }

    if primitives is not None:
        if not primitives:
            raise GeometryError("write_glb: primitives list cannot be empty")
        prepared_prims = [_validate_and_prepare_prim(p) for p in primitives]
    else:
        prepared_prims = [
            _validate_and_prepare_prim(
                {
                    "positions": positions,
                    "triangles": triangles,
                    "normals": normals,
                    "uvs": uvs,
                    "uv_triangles": uv_triangles,
                    "tangents": tangents,
                    "material": 0 if materials else None,
                    "compute_missing_tangents": compute_missing_tangents,
                }
            )
        ]

    def pad4(b: bytes) -> bytes:
        return b + b"\x00" * (-len(b) % 4)

    bin_parts: list[bytes] = []
    views: list[dict] = []
    accessors: list[dict] = []
    offset = 0

    def _add_buffer_view(raw_bytes: bytes, target: int | None = None) -> int:
        nonlocal offset
        padded = pad4(raw_bytes)
        entry: dict = {
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": len(raw_bytes),
        }
        if target is not None:
            entry["target"] = target
        bv_idx = len(views)
        views.append(entry)
        bin_parts.append(padded)
        offset += len(padded)
        return bv_idx

    def _add_accessor(
        arr: np.ndarray,
        component_type: int,
        acc_type: str,
        target: int,
        *,
        with_minmax: bool = False,
    ) -> int:
        raw_bytes = arr.tobytes()
        bv_idx = _add_buffer_view(raw_bytes, target=target)
        acc: dict = {
            "bufferView": bv_idx,
            "componentType": component_type,
            "count": int(arr.size if acc_type == "SCALAR" else len(arr)),
            "type": acc_type,
        }
        if with_minmax:
            acc["min"] = arr.min(axis=0).tolist()
            acc["max"] = arr.max(axis=0).tolist()
        acc_idx = len(accessors)
        accessors.append(acc)
        return acc_idx

    gltf_prims: list[dict] = []
    for prep in prepared_prims:
        pos_acc = _add_accessor(prep["pos"], 5126, "VEC3", 34962, with_minmax=True)
        nrm_acc = _add_accessor(prep["nrm"], 5126, "VEC3", 34962)
        attrs: dict[str, int] = {"POSITION": pos_acc, "NORMAL": nrm_acc}
        if prep["uv"] is not None:
            attrs["TEXCOORD_0"] = _add_accessor(prep["uv"], 5126, "VEC2", 34962, with_minmax=True)
        if prep["tan"] is not None:
            attrs["TANGENT"] = _add_accessor(prep["tan"], 5126, "VEC4", 34962)
        idx_acc = _add_accessor(prep["idx"], 5125, "SCALAR", 34963)
        prim_entry: dict = {"attributes": attrs, "indices": idx_acc, "mode": 4}
        if prep["material"] is not None:
            prim_entry["material"] = int(prep["material"])
        gltf_prims.append(prim_entry)

    images: list[dict] = []
    textures: list[dict] = []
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

    gltf_materials: list[dict] = []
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

    if not gltf_materials:
        gltf_materials = [{
            "name": "body",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.62, 0.58, 0.55, 1.0],
                "metallicFactor": 0.0,
                "roughnessFactor": 0.85,
            },
            "doubleSided": False,
        }]
        for gp in gltf_prims:
            if "material" not in gp:
                gp["material"] = 0

    bin_blob = b"".join(bin_parts)
    gltf: dict = {
        "asset": {"version": "2.0", "generator": "AnthroForge core.geometry"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "body"}],
        "meshes": [{"name": "body", "primitives": gltf_prims}],
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": views,
        "accessors": accessors,
    }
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
