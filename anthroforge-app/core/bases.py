"""Base registry — the geometry packages characters are built on.

A base record (``library/bases/<id>.json``, format
``anthroforge.base``) names a package (``.npz`` beside it) holding the
base's vertex positions, triangle list, navel landmark and body-vertex
count, all in frame 1 (base.obj canonical — see
``scripts/build_base_packages.py`` for how the packages are built and
the frame discipline they follow).

Canonical slider records carry per-base instances keyed by base id
(``instances.makehuman_hm08`` …). Targets are per-base by nature: a
field authored on hm08 says nothing about another base until it is
re-derived there (the masculine package's belly instance is exactly
such a re-derivation). The registry therefore never guesses: a slider
with no instance on the character's base is reported, not applied.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .errors import BaseRecordError
from .sliders import _load_json_folder

# Blueprint §3.1's default body id denotes the hm08 package (recorded
# as an alias in library/bases/makehuman_hm08.json).
BASE_ALIASES = {"af_body_neutral_v1": "makehuman_hm08"}


@dataclass
class BasePackage:
    """A loaded base geometry package."""

    id: str
    record: dict
    positions: np.ndarray      # (n_verts, 3) float64, metres, frame 1
    triangles: np.ndarray      # (n_tris, 3) int64
    navel: int
    body_end: int
    uvs: np.ndarray | None = None               # (n_uvs, 2) float64 in [0, 1]
    uv_triangles: np.ndarray | None = None      # (n_tris, 3) int64 into uvs
    mirror_partners: np.ndarray | None = None   # (n_verts,) int64 sagittal partner
    region_names: tuple[str, ...] = ()
    vertex_regions: np.ndarray | None = None    # (n_verts, n_regions) bool
    face_group_names: tuple[str, ...] = ()
    face_group_ids: np.ndarray | None = None    # (n_tris,) int16
    source_n_verts: int = 0

    def __post_init__(self) -> None:
        if not self.source_n_verts:
            self.source_n_verts = len(self.positions)

    @property
    def n_verts(self) -> int:
        return len(self.positions)

    @property
    def has_uvs(self) -> bool:
        return self.uvs is not None and self.uv_triangles is not None

    @property
    def mirror_convention(self) -> str:
        return str((self.record.get("uv") or {}).get("mirror_convention", "shared_texel"))

    @property
    def body_face_mask(self) -> np.ndarray:
        """Faces whose three verts are all body verts (the fold gate's
        domain in the proof lineage: helpers/eyes/teeth excluded)."""
        return (self.triangles < self.body_end).all(axis=1)

    def region_vertex_mask(self, region: str) -> np.ndarray:
        """Boolean vertex mask (n_verts,) for a canonical region name.

        Supports wildcard prefixes such as ``torso.*`` or ``ears.*`` used
        in MARKINGS.md §4.
        """
        if self.vertex_regions is None or not self.region_names:
            raise BaseRecordError(f"base {self.id!r}: package carries no region masks")
        if region == "all":
            mask = np.zeros(self.n_verts, dtype=bool)
            mask[: self.body_end] = True
            return mask
        if region.endswith(".*"):
            prefix = region[:-1]
            cols = [i for i, nm in enumerate(self.region_names) if nm.startswith(prefix)]
            if not cols:
                raise BaseRecordError(
                    f"base {self.id!r}: unknown region wildcard {region!r} "
                    f"(known: {list(self.region_names)})"
                )
            return self.vertex_regions[:, cols].any(axis=1)
        if region not in self.region_names:
            raise BaseRecordError(
                f"base {self.id!r}: unknown region {region!r} "
                f"(known: {list(self.region_names)})"
            )
        col = self.region_names.index(region)
        return self.vertex_regions[:, col].copy()

    def face_group_mask(self, group: str) -> np.ndarray:
        """Boolean face mask (n_tris,) for an OBJ face group name."""
        if self.face_group_ids is None or not self.face_group_names:
            raise BaseRecordError(f"base {self.id!r}: package carries no face group masks")
        if group not in self.face_group_names:
            raise BaseRecordError(
                f"base {self.id!r}: unknown face group {group!r} "
                f"(known: {list(self.face_group_names)})"
            )
        gid = self.face_group_names.index(group)
        return self.face_group_ids == gid


class BaseRegistry:
    """All base records + packages loaded from one folder."""

    def __init__(self, folder: str | Path):
        self.folder = Path(folder)

        def parse_base(data: dict, path: Path) -> dict:
            if data.get("format") != "anthroforge.base":
                raise BaseRecordError(
                    f"{path}: field 'format': expected 'anthroforge.base', "
                    f"got {data.get('format')!r}"
                )
            return data

        records = _load_json_folder(
            self.folder, "base", BaseRecordError, parse_base,
            record_id=lambda data: data.get("id"),
        )
        self._records: dict[str, dict] = {rec["id"]: rec for rec in records}
        self._packages: dict[str, BasePackage] = {}

    def ids(self) -> list[str]:
        return sorted(self._records)

    def __contains__(self, base_id: str) -> bool:
        return self.resolve(base_id) in self._records

    @staticmethod
    def resolve(base_id: str) -> str:
        return BASE_ALIASES.get(base_id, base_id)

    def record(self, base_id: str) -> dict:
        rid = self.resolve(base_id)
        rec = self._records.get(rid)
        if rec is None:
            raise BaseRecordError(
                f"unknown base id: {base_id!r} (registry holds {self.ids()})"
            )
        return rec

    def load(self, base_id: str) -> BasePackage:
        """Load (and cache) the geometry package for a base id."""
        rid = self.resolve(base_id)
        if rid in self._packages:
            return self._packages[rid]
        rec = self.record(base_id)
        pkg_path = self.folder / rec["package"]
        if not pkg_path.is_file():
            raise BaseRecordError(f"base {rid!r}: package not found: {pkg_path}")
        try:
            # Read inside the context manager: every extraction below
            # is a copy (.astype / int()), so the arrays outlive the
            # file. (np.load without `with` leaked the NpzFile handle.)
            with np.load(pkg_path) as data:
                positions = data["positions"].astype(np.float64)
                triangles = data["triangles"].astype(np.int64)
                navel = int(data["navel"])
                body_end = int(data["body_end"])
                uvs = data["uvs"].astype(np.float64) if "uvs" in data else None
                uv_triangles = (
                    data["uv_triangles"].astype(np.int64)
                    if "uv_triangles" in data
                    else None
                )
                mirror_partners = (
                    data["mirror_partners"].astype(np.int64)
                    if "mirror_partners" in data
                    else None
                )
                region_names = (
                    tuple(str(x) for x in data["region_names"])
                    if "region_names" in data
                    else ()
                )
                vertex_regions = (
                    data["vertex_regions"].astype(bool)
                    if "vertex_regions" in data
                    else None
                )
                face_group_names = (
                    tuple(str(x) for x in data["face_group_names"])
                    if "face_group_names" in data
                    else ()
                )
                face_group_ids = (
                    data["face_group_ids"].astype(np.int16)
                    if "face_group_ids" in data
                    else None
                )
        except (OSError, KeyError, ValueError) as exc:
            raise BaseRecordError(f"base {rid!r}: unreadable package {pkg_path} ({exc})") from exc
        topo = rec.get("topology", {})
        if "verts" in topo and len(positions) != topo["verts"]:
            raise BaseRecordError(
                f"base {rid!r}: package holds {len(positions)} verts, record "
                f"declares {topo['verts']} — package and record disagree"
            )
        if "triangles" in topo and len(triangles) != topo["triangles"]:
            raise BaseRecordError(
                f"base {rid!r}: package holds {len(triangles)} triangles, record "
                f"declares {topo['triangles']} — package and record disagree"
            )
        source_n_verts = int(topo.get("source_verts", len(positions)))
        if source_n_verts < len(positions):
            raise BaseRecordError(
                f"base {rid!r}: source_verts ({source_n_verts}) cannot be smaller "
                f"than package vertex count ({len(positions)})"
            )
        if (uvs is None) != (uv_triangles is None):
            raise BaseRecordError(
                f"base {rid!r}: uvs and uv_triangles must both be present or both absent"
            )
        if uvs is not None and uv_triangles is not None:
            if uvs.ndim != 2 or uvs.shape[1] != 2 or not np.isfinite(uvs).all():
                raise BaseRecordError(f"base {rid!r}: invalid uvs array shape/finiteness")
            if uv_triangles.shape != triangles.shape:
                raise BaseRecordError(
                    f"base {rid!r}: uv_triangles shape {uv_triangles.shape} "
                    f"disagrees with triangles shape {triangles.shape}"
                )
            if len(uv_triangles) and (uv_triangles.min() < 0 or uv_triangles.max() >= len(uvs)):
                raise BaseRecordError(f"base {rid!r}: uv_triangles indices out of bounds")
            if (uvs.min() < 0.0) or (uvs.max() > 1.0):
                raise BaseRecordError(
                    f"base {rid!r}: UV coordinates must lie in single [0, 1] tile (got [{uvs.min():.4f}, {uvs.max():.4f}])"
                )
        if vertex_regions is not None:
            if vertex_regions.shape != (len(positions), len(region_names)):
                raise BaseRecordError(
                    f"base {rid!r}: vertex_regions shape {vertex_regions.shape} "
                    f"disagrees with ({len(positions)}, {len(region_names)})"
                )
        pkg = BasePackage(
            id=rid,
            record=rec,
            positions=positions,
            triangles=triangles,
            navel=navel,
            body_end=body_end,
            uvs=uvs,
            uv_triangles=uv_triangles,
            mirror_partners=mirror_partners,
            region_names=region_names,
            vertex_regions=vertex_regions,
            face_group_names=face_group_names,
            face_group_ids=face_group_ids,
            source_n_verts=source_n_verts,
        )
        self._packages[rid] = pkg
        return pkg
