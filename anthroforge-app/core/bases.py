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
_BASE_PACKAGE_CACHE: dict[tuple[str, str], tuple[tuple[int, int], dict, BasePackage]] = {}


def _freeze_array(arr: np.ndarray | None) -> None:
    if arr is not None:
        arr.setflags(write=False)


def _freeze_base_package(pkg: BasePackage) -> BasePackage:
    """Mark all NumPy arrays owned by a cached BasePackage read-only."""
    _freeze_array(pkg.positions)
    _freeze_array(pkg.triangles)
    for attr in (
        "uvs",
        "uv_triangles",
        "uv_seam_map",
        "mirror_partners",
        "vertex_regions",
        "face_group_ids",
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
        "material_group_ids",
        "skin_joints",
        "skin_weights",
        "joint_landmark_indices",
        "joint_landmark_offsets",
        "joint_rest_positions",
    ):
        _freeze_array(getattr(pkg, attr, None))
    for mp in pkg.meshes.values():
        _freeze_array(mp.positions)
        _freeze_array(mp.triangles)
        _freeze_array(mp.edges)
        _freeze_array(mp.uvs)
    for gmap in pkg.vertex_groups.values():
        for arr in gmap.values():
            _freeze_array(arr)
    for arr in pkg.layer_maps.values():
        _freeze_array(arr)
    _freeze_array(pkg._body_face_mask_cache)
    _freeze_array(pkg._face_normals_cache)
    _freeze_array(pkg._degenerate_face_mask_cache)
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
    uvs: np.ndarray | None = None  # (n_verts, 2) float32, [0, 1]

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

    # Smooth per-vertex weights & staged substrates on body bases
    macro_names: tuple[str, ...] = MACRO_NAMES
    tissue_region_names: tuple[str, ...] = REGION_NAMES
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
    uv_seam_map: np.ndarray | None = None            # optional (n_seams, 2) int32

    # Prebaked 36-bone skin weights and joint re-seating landmarks
    skin_joints: np.ndarray | None = None            # (n_verts, 4) uint8
    skin_weights: np.ndarray | None = None           # (n_verts, 4) float32
    joint_landmark_indices: np.ndarray | None = None # (36, K) int32
    joint_landmark_offsets: np.ndarray | None = None # (36, 3) float64
    joint_rest_positions: np.ndarray | None = None   # (36, 3) float64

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
    def has_uvs(self) -> bool:
        return self.uvs is not None and self.uv_triangles is not None

    @property
    def mirror_convention(self) -> str:
        return str((self.record.get("uv") or {}).get("mirror_convention", "shared_texel"))

    @property
    def is_multi_mesh(self) -> bool:
        return bool(self.meshes)

    _body_face_mask_cache: np.ndarray | None = field(default=None, init=False, repr=False)
    _face_normals_cache: np.ndarray | None = field(default=None, init=False, repr=False)
    _degenerate_face_mask_cache: np.ndarray | None = field(default=None, init=False, repr=False)
    _degenerate_faces_cache: int | None = field(default=None, init=False, repr=False)

    @property
    def body_face_mask(self) -> np.ndarray:
        """Faces whose three verts are all body verts (the fold gate's
        domain in the proof lineage: helpers/eyes/teeth excluded)."""
        if self._body_face_mask_cache is None:
            mask = (self.triangles < self.body_end).all(axis=1)
            mask.setflags(write=False)
            self._body_face_mask_cache = mask
        return self._body_face_mask_cache

    def _ensure_face_invariants(self) -> None:
        if self._face_normals_cache is None or self._degenerate_face_mask_cache is None:
            from .geometry import face_normals_and_degeneracy

            normals, degen_mask = face_normals_and_degeneracy(self.positions, self.triangles)
            normals.setflags(write=False)
            degen_mask.setflags(write=False)
            self._face_normals_cache = normals
            self._degenerate_face_mask_cache = degen_mask
            self._degenerate_faces_cache = int(degen_mask.sum())

    @property
    def face_normals(self) -> np.ndarray:
        """Cached read-only float64 unit face normals for the rest base mesh."""
        self._ensure_face_invariants()
        assert self._face_normals_cache is not None
        return self._face_normals_cache

    @property
    def degenerate_face_mask(self) -> np.ndarray:
        """Cached read-only mask of collapsed/non-finite faces in the rest base mesh."""
        self._ensure_face_invariants()
        assert self._degenerate_face_mask_cache is not None
        return self._degenerate_face_mask_cache

    @property
    def degenerate_faces(self) -> int:
        """Cached count of degenerate faces in the rest base mesh."""
        self._ensure_face_invariants()
        assert self._degenerate_faces_cache is not None
        return self._degenerate_faces_cache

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
                uv_seam_map = opt_arr("uv_seam_map", np.int32)
                skin_joints = opt_arr("skin_joints", np.uint8)
                skin_weights = opt_arr("skin_weights", np.float32)
                joint_landmark_indices = opt_arr("joint_landmark_indices", np.int32)
                joint_landmark_offsets = opt_arr("joint_landmark_offsets", np.float64)
                joint_rest_positions = opt_arr("joint_rest_positions", np.float64)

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
                    muvs = opt_arr(f"mesh__{mname}__uvs", np.float32)
                    meshes[mname] = MeshPart(
                        name=mname,
                        positions=mpos,
                        triangles=mtris,
                        edges=medges,
                        role=mrole,
                        uvs=muvs,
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
        if uv_triangles is not None and uvs is None:
            raise BaseRecordError(
                f"base {rid!r}: uvs and uv_triangles must both be present or both absent"
            )
        if uvs is not None and uv_triangles is None:
            if (
                uvs.ndim != 2
                or uvs.shape != (len(positions), 2)
                or not np.isfinite(uvs).all()
            ):
                raise BaseRecordError(
                    f"base {rid!r}: uvs without uv_triangles must be finite with shape ({len(positions)}, 2)"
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
            uvs=uvs,
            uv_triangles=uv_triangles,
            mirror_partners=mirror_partners,
            region_names=region_names,
            vertex_regions=vertex_regions,
            face_group_names=face_group_names,
            face_group_ids=face_group_ids,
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
            uv_seam_map=uv_seam_map,
            skin_joints=skin_joints,
            skin_weights=skin_weights,
            joint_landmark_indices=joint_landmark_indices,
            joint_landmark_offsets=joint_landmark_offsets,
            joint_rest_positions=joint_rest_positions,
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
