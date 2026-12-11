"""Base registry — the geometry packages characters are built on.

A base record (``library/bases/<id>.json``, format
``anthroforge.base``) names a package (``.npz`` beside it) holding:

- For single-mesh body bases (``makehuman_hm08``,
  ``makehuman_hm08_masculine``): vertex positions, triangle list, navel
  landmark, body-vertex count, smooth per-vertex macro-region and
  12-region regional-tissue weights, torso band coordinates, body edges,
  and canonical staged substrates (all in frame 1, float64).
- For multi-mesh head bases (``base-head-v5``): all 24 anatomical and
  surface meshes (``TissueHead``, ``Jaw``, ``Ear_L``, ``Ear_R``, eye and
  tooth parts, plus forward-calibrated ``Skull``, ``Muscles``, and
  ``SkullMandible`` underlayers), vertex group masks, and forward layer
  thickness maps.
"""

from __future__ import annotations

import os
import stat
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .errors import BaseRecordError
from .sliders import _load_json_folder

_BASE_CACHE_LOCK = threading.RLock()
# (resolved_pkg_path, base_id) -> ((st_mtime_ns, st_size), record_dict, BasePackage)
_BASE_PACKAGE_CACHE: dict[tuple[str, str], tuple[tuple[int, int], dict, "BasePackage"]] = {}


def _freeze_array(arr: np.ndarray | None) -> None:
    if arr is not None:
        arr.setflags(write=False)


def _freeze_base_package(pkg: "BasePackage") -> "BasePackage":
    """Mark all NumPy arrays owned by a cached BasePackage read-only."""
    _freeze_array(pkg.positions)
    _freeze_array(pkg.triangles)
    for attr in (
        "macro_weights",
        "region_weights",
        "torso_h",
        "torso_theta",
        "torso_axis_xy",
        "torso_mask",
        "body_edges",
        "muscle_substrate",
        "tissue_lin",
        "tissue_sag",
        "posture_tilt",
    ):
        _freeze_array(getattr(pkg, attr))
    for mp in pkg.meshes.values():
        _freeze_array(mp.positions)
        _freeze_array(mp.triangles)
        _freeze_array(mp.edges)
    for gmap in pkg.vertex_groups.values():
        for arr in gmap.values():
            _freeze_array(arr)
    for arr in pkg.layer_maps.values():
        _freeze_array(arr)
    _freeze_array(pkg._body_face_mask_cache)
    return pkg


def clear_base_package_cache() -> None:
    """Clear the shared BasePackage cache (primarily for tests)."""
    with _BASE_CACHE_LOCK:
        _BASE_PACKAGE_CACHE.clear()

# Blueprint §3.1 default body and head IDs resolve to canonical base packages.
BASE_ALIASES = {
    "af_body_neutral_v1": "makehuman_hm08",
    "af_head_neutral_v2": "base-head-v5",
}

MACRO_NAMES: tuple[str, ...] = ("chest", "waist", "hips_glutes", "thighs")

REGION_NAMES: tuple[str, ...] = (
    "abdomen",
    "back",
    "calf",
    "chest",
    "flanks",
    "foot",
    "forearm",
    "glutes",
    "hand",
    "neck",
    "thigh",
    "upper_arm",
)


@dataclass
class MeshPart:
    """One named mesh inside a multi-mesh base package (e.g. base-head-v5)."""

    name: str
    positions: np.ndarray      # (n_verts, 3) float64, metres
    triangles: np.ndarray      # (n_tris, 3) int64
    edges: np.ndarray          # (n_edges, 2) int32
    role: str = "surface"      # "surface" | "part" | "anatomy"

    @property
    def n_verts(self) -> int:
        return len(self.positions)


@dataclass
class BasePackage:
    """A loaded base geometry package (body or multi-mesh head)."""

    id: str
    record: dict
    positions: np.ndarray      # (n_verts, 3) float64, metres
    triangles: np.ndarray      # (n_tris, 3) int64
    navel: int
    body_end: int
    source_n_verts: int = 0

    def __post_init__(self) -> None:
        if not self.source_n_verts:
            self.source_n_verts = len(self.positions)

    # Smooth per-vertex weights & staged substrates on body bases
    macro_names: tuple[str, ...] = MACRO_NAMES
    region_names: tuple[str, ...] = REGION_NAMES
    macro_weights: np.ndarray | None = None          # (n_verts, 4) float64
    region_weights: np.ndarray | None = None         # (n_verts, 12) float64
    torso_h: np.ndarray | None = None                # (n_verts,) float64
    torso_theta: np.ndarray | None = None            # (n_verts,) float64
    torso_axis_xy: np.ndarray | None = None          # (n_verts, 2) float64
    torso_mask: np.ndarray | None = None             # (n_verts,) bool
    body_edges: np.ndarray | None = None             # (n_edges, 2) int32
    muscle_substrate: np.ndarray | None = None       # (n_verts, 3) float64
    tissue_lin: np.ndarray | None = None             # (n_verts, 3) float64
    tissue_sag: np.ndarray | None = None             # (n_verts, 3) float64
    posture_tilt: np.ndarray | None = None           # (n_verts, 3) float64

    # Multi-mesh head fields (populated for base-head-v5)
    kind: str = "body"                               # "body" | "head"
    meshes: dict[str, MeshPart] = field(default_factory=dict)
    vertex_groups: dict[str, dict[str, np.ndarray]] = field(default_factory=dict)
    layer_maps: dict[str, np.ndarray] = field(default_factory=dict)
    neck_mount: dict | None = None

    @property
    def n_verts(self) -> int:
        return len(self.positions)

    @property
    def is_multi_mesh(self) -> bool:
        return bool(self.meshes)

    _body_face_mask_cache: np.ndarray | None = field(default=None, init=False, repr=False)

    @property
    def body_face_mask(self) -> np.ndarray:
        """Faces whose three verts are all body verts (the fold gate's
        domain in the proof lineage: helpers/eyes/teeth excluded)."""
        if self._body_face_mask_cache is None:
            mask = (self.triangles < self.body_end).all(axis=1)
            mask.setflags(write=False)
            self._body_face_mask_cache = mask
        return self._body_face_mask_cache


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
        self._aliases: dict[str, str] = dict(BASE_ALIASES)
        for rec in records:
            for alias in rec.get("aliases", ()):
                self._aliases[str(alias)] = rec["id"]
        self._packages: dict[str, BasePackage] = {}
        self._package_sigs: dict[str, tuple[int, int]] = {}

    def ids(self) -> list[str]:
        return sorted(self._records)

    def __contains__(self, base_id: str) -> bool:
        return self._resolve_id(base_id) in self._records

    @staticmethod
    def resolve(base_id: str) -> str:
        return BASE_ALIASES.get(base_id, base_id)

    def _resolve_id(self, base_id: str) -> str:
        return self._aliases.get(base_id, BASE_ALIASES.get(base_id, base_id))

    def record(self, base_id: str) -> dict:
        rid = self._resolve_id(base_id)
        rec = self._records.get(rid)
        if rec is None:
            raise BaseRecordError(
                f"unknown base id: {base_id!r} (registry holds {self.ids()})"
            )
        return rec

    def load(self, base_id: str) -> BasePackage:
        """Load (and cache by .npz mtime+size) the geometry package for a base id."""
        rid = self._resolve_id(base_id)
        rec = self.record(base_id)
        pkg_path = self.folder / rec["package"]
        try:
            st = os.stat(pkg_path)
        except OSError:
            raise BaseRecordError(f"base {rid!r}: package not found: {pkg_path}") from None
        if not stat.S_ISREG(st.st_mode):
            raise BaseRecordError(f"base {rid!r}: package not found: {pkg_path}")
        sig = (st.st_mtime_ns, st.st_size)
        cache_key = (str(pkg_path.resolve()), rid)

        with _BASE_CACHE_LOCK:
            if rid in self._packages and self._package_sigs.get(rid) == sig:
                return self._packages[rid]
            shared = _BASE_PACKAGE_CACHE.get(cache_key)
            if shared is not None and shared[0] == sig and shared[1] == rec:
                self._packages[rid] = shared[2]
                self._package_sigs[rid] = sig
                return shared[2]

        kind = str(rec.get("kind", "body"))
        try:
            with np.load(pkg_path) as data:
                files = set(data.files)
                positions = data["positions"].astype(np.float64)
                triangles = data["triangles"].astype(np.int64)
                navel = int(data["navel"])
                body_end = int(data["body_end"])

                def opt_arr(key: str, dtype) -> np.ndarray | None:
                    return data[key].astype(dtype) if key in files else None

                macro_weights = opt_arr("macro_weights", np.float64)
                region_weights = opt_arr("region_weights", np.float64)
                torso_h = opt_arr("torso_h", np.float64)
                torso_theta = opt_arr("torso_theta", np.float64)
                torso_axis_xy = opt_arr("torso_axis_xy", np.float64)
                torso_mask = opt_arr("torso_mask", bool)
                body_edges = opt_arr("body_edges", np.int32)
                muscle_substrate = opt_arr("muscle_substrate", np.float64)
                tissue_lin = opt_arr("tissue_lin", np.float64)
                tissue_sag = opt_arr("tissue_sag", np.float64)
                posture_tilt = opt_arr("posture_tilt", np.float64)

                meshes: dict[str, MeshPart] = {}
                for mesh_meta in rec.get("meshes", ()):
                    mname = mesh_meta["name"]
                    mrole = mesh_meta.get("role", "surface")
                    mpos = data[f"mesh__{mname}__positions"].astype(np.float64)
                    mtris = data[f"mesh__{mname}__triangles"].astype(np.int64)
                    medges_key = f"mesh__{mname}__edges"
                    if medges_key in files:
                        medges = data[medges_key].astype(np.int32)
                    else:
                        medges = np.zeros((0, 2), dtype=np.int32)
                    meshes[mname] = MeshPart(
                        name=mname,
                        positions=mpos,
                        triangles=mtris,
                        edges=medges,
                        role=mrole,
                    )

                layer_maps: dict[str, np.ndarray] = {}
                for k in files:
                    if k.startswith("layer__"):
                        layer_maps[k[len("layer__"):]] = data[k].copy()
        except (OSError, KeyError, ValueError) as exc:
            raise BaseRecordError(
                f"base {rid!r}: unreadable package {pkg_path} ({exc})"
            ) from exc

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

        vertex_groups: dict[str, dict[str, np.ndarray]] = {}
        raw_groups = rec.get("vertex_groups", {})
        if isinstance(raw_groups, dict):
            for mname, gmap in raw_groups.items():
                if isinstance(gmap, dict):
                    vertex_groups[mname] = {
                        gname: np.asarray(idxs, dtype=np.int32)
                        for gname, idxs in gmap.items()
                    }

        pkg = BasePackage(
            id=rid,
            record=rec,
            positions=positions,
            triangles=triangles,
            navel=navel,
            body_end=body_end,
            source_n_verts=source_n_verts,
            macro_weights=macro_weights,
            region_weights=region_weights,
            torso_h=torso_h,
            torso_theta=torso_theta,
            torso_axis_xy=torso_axis_xy,
            torso_mask=torso_mask,
            body_edges=body_edges,
            muscle_substrate=muscle_substrate,
            tissue_lin=tissue_lin,
            tissue_sag=tissue_sag,
            posture_tilt=posture_tilt,
            kind=kind,
            meshes=meshes,
            vertex_groups=vertex_groups,
            layer_maps=layer_maps,
            neck_mount=rec.get("neck_mount"),
        )
        _freeze_base_package(pkg)
        with _BASE_CACHE_LOCK:
            self._packages[rid] = pkg
            self._package_sigs[rid] = sig
            _BASE_PACKAGE_CACHE[cache_key] = (sig, rec, pkg)
        return pkg
