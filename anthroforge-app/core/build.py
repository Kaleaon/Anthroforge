"""The build service — a character, evaluated end to end across staged body
and layered species-head surface fields.

Pipeline (the composition doctrine, MUSCLE_TISSUE_MODEL.md & APP_BLUEPRINT.md):

    character record
      -> validate against the slider registry (unknown ids are errors)
         and anatomy part library (plan_fit, sockets, adult_content_enabled)
      -> couplings: raw vector -> effective vector + derived quantities
      -> body geometry: staged evaluation in ``muscle_tissue.composition``
         ``field_order`` (``base -> muscle_field -> tissue_field -> gravity_drape``)
         with ``distribution.*``, ``tissue.*``, ``wrap.factor.*``,
         ``power_belly.*``, and per-stage ``repair_inc`` fold repair
      -> head geometry: layered evaluation (``bone -> muscle -> tissue``) on
         ``character.base["head"]`` (``af_head_neutral_v2`` -> ``base-head-v5``)
         with forward ``Skull``/``Muscles`` -> ``TissueHead`` and
         ``SkullMandible`` -> ``Jaw`` offsets plus analytical eye/tooth/part
         re-seating
      -> fold & degenerate-face gates over body and head meshes (float64)
      -> skinned & PBR multi-node GLB export (core.geometry.write_glb):
         single-armature 36-bone CONTRACT_BONES skin, JOINTS_0, WEIGHTS_0,
         active morph targets, PBR materials/textures, and assembled
         character.parts primitives
      -> QA gauntlet (anthroforge-v2/qa-gauntlet/validate_glb.py) when requested

This module is the Core Service the MCP tools wrap (APP_BLUEPRINT §4:
the MCP server contains no implementation; it calls this).
"""

from __future__ import annotations

import importlib.util
import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np

from .anatomy import AnatomyLibrary, validate_character_anatomy
from .avatar_pipeline import (
    VALID_EXPORT_PROFILES,
    evaluate_export_package,
    export_avatar_package,
)
from .bases import BasePackage, BaseRegistry
from .character import Character
from .errors import EXPORT_VALIDATION, LICENCE_TIER, GeometryError, LicenceError
from .fur import FurLibrary
from .geometry import (
    build_gltf_material_spec,
    compute_vertex_normals,
    DEFAULT_FIELD_ORDER,
    DEFAULT_TISSUE_PROFILE,
    compose_body_fields,
    compose_head_fields,
    count_flips,
    degenerate_face_mask,
    export_positions,
    face_normals,
    face_normals_and_degenerate_mask,
    get_rest_mesh_metrics,
    load_instance,
    signed_volume,
    write_glb,
)
from .markings import bake_character_surface_maps, generate_eye_texture_png
from .materials import MaterialRegistry, is_hex_color
from .print_stl import build_print_stl, load_glb_meshes
from .rig import (
    RigSpec,
    assemble_part_primitives,
    clean_nondegenerate_triangles,
    compute_seam_unified_weights,
    frame1_delta_to_gltf_yup,
    frame1_to_gltf_yup,
)
from .sliders import (
    ClampWarning,
    CouplingRegistry,
    ProvenanceSummary,
    SliderRegistry,
    is_attributed_licence,
    resolve_slider_provenance,
)

SUPPORTED_EXPORT_FORMATS = frozenset({"glb", "stl"})

APP_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = APP_ROOT.parent
DEFAULT_LIBRARY = APP_ROOT / "library"
V2_PARTS_ROOT = WORKSPACE_ROOT / "anthroforge-v2"
QA_GAUNTLET = WORKSPACE_ROOT / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py"
_QA_VALIDATOR_LOCK = threading.Lock()
_QA_VALIDATOR_CACHE: dict[Path, ModuleType] = {}

# Maps PascalCase species-head-spec.md names in character.species_preset["head_sliders"]
# to canonical head.* slider IDs when not explicitly overridden in character.sliders.
SPEC_HEAD_SLIDER_MAP: dict[str, str] = {
    "MuzzleLength": "head.muzzle.length",
    "MuzzleWidth": "head.muzzle.width",
    "MuzzleTaper": "head.muzzle.taper",
    "MuzzleDepth": "head.muzzle.depth",
    "NoseSize": "head.nose.size",
    "CraniumWidth": "head.cranium.width",
    "CraniumHeight": "head.cranium.height",
    "CraniumLength": "head.cranium.length",
    "CraniumRise": "head.cranium.rise",
    "BraincaseRise": "head.cranium.rise",
    "StopAngle": "head.stop.angle",
    "StopDepth": "head.stop.depth",
    "ForeheadWidth": "head.forehead.width",
    "EarHeight": "head.ear.length",
    "EarLength": "head.ear.length",
    "EarWidth": "head.ear.width",
    "EarPlacementHeight": "head.ear.base_height",
    "EarBaseHeight": "head.ear.base_height",
    "EarSpread": "head.ear.spread",
    "EarTilt": "head.ear.tilt",
    "EarTipPoint": "head.ear.tip_point",
    "EarTipHeight": "head.ear.tip_height",
    "JawDepth": "head.jaw.depth",
    "JawLength": "head.jaw.length",
    "JawWidth": "head.jaw.width",
    "JawDepthProfile": "head.jaw.depth_profile",
    "CheekWidth": "head.cheek.width",
    "RuffVolume": "head.ruff.volume",
    "EyeSize": "head.eye.size",
    "EyeSpacing": "head.eye.spacing",
    "EyeForwardness": "head.eye.forwardness",
    "OrbitHeight": "head.orbit.height",
    "OrbitRise": "head.orbit.rise",
    "BrowProjection": "head.brow.projection",
    "BrowThickness": "head.brow.thickness",
    "BrowContinuity": "head.brow.continuity",
    "BrowShelf": "head.brow.shelf",
    "BrowPosition": "head.brow.position",
    "BrowPadding": "head.brow.padding",
    "BrowScowl": "head.brow.scowl",
}


@dataclass
class _CachedLibraryEntry:
    sliders_sig: tuple[tuple[str, int, int], ...]
    sliders: SliderRegistry
    couplings_sig: tuple[tuple[str, int, int], ...]
    couplings: CouplingRegistry
    bases_sig: tuple[tuple[str, int, int], ...]
    bases: BaseRegistry
    materials_sig: tuple[tuple[str, int, int], ...] | None
    materials: MaterialRegistry | None
    fur_sig: tuple[tuple[str, int, int], ...] | None
    fur: FurLibrary | None
    library: Library


_LIBRARY_CACHE_LOCK = threading.RLock()
_LIBRARY_CACHE: dict[str, _CachedLibraryEntry] = {}
_SKIN_WEIGHTS_CACHE: dict[tuple[int, float], tuple[RigSpec, dict[str, Any], np.ndarray, np.ndarray]] = {}
_SUBMESH_TOPO_CACHE: dict[
    tuple[int, int, str], tuple[np.ndarray, np.ndarray, np.ndarray]
] = {}
_MORPH_DELTA_YUP_CACHE: dict[int, np.ndarray] = {}
_MORPH_SLICE_CACHE: dict[tuple[int, int], np.ndarray] = {}


def _get_sliced_readonly(arr: np.ndarray, used_verts: np.ndarray) -> np.ndarray:
    if not arr.flags.writeable and not used_verts.flags.writeable:
        key = (id(arr), id(used_verts))
        with _LIBRARY_CACHE_LOCK:
            cached = _MORPH_SLICE_CACHE.get(key)
        if cached is not None:
            return cached
        sliced = np.ascontiguousarray(arr[used_verts])
        sliced.setflags(write=False)
        with _LIBRARY_CACHE_LOCK:
            if len(_MORPH_SLICE_CACHE) > 512:
                _MORPH_SLICE_CACHE.clear()
            _MORPH_SLICE_CACHE[key] = sliced
        return sliced
    return arr[used_verts]


def _cached_delta_yup_f32(delta: np.ndarray) -> np.ndarray:
    if not delta.flags.writeable:
        key = id(delta)
        with _LIBRARY_CACHE_LOCK:
            cached = _MORPH_DELTA_YUP_CACHE.get(key)
            if cached is not None:
                return cached
        arr = np.ascontiguousarray(frame1_delta_to_gltf_yup(delta), dtype=np.float32)
        arr.setflags(write=False)
        with _LIBRARY_CACHE_LOCK:
            if len(_MORPH_DELTA_YUP_CACHE) > 256:
                _MORPH_DELTA_YUP_CACHE.clear()
            _MORPH_DELTA_YUP_CACHE[key] = arr
        return arr
    return np.ascontiguousarray(frame1_delta_to_gltf_yup(delta), dtype=np.float32)


def _cached_rig_and_weights(
    base_positions: np.ndarray,
    z_floor: float,
) -> tuple[RigSpec, dict[str, Any], np.ndarray, np.ndarray]:
    key = (id(base_positions), round(float(z_floor), 6))
    with _LIBRARY_CACHE_LOCK:
        cached = _SKIN_WEIGHTS_CACHE.get(key)
        if cached is not None:
            return cached
    rig = RigSpec.canonical(y_offset=z_floor)
    base_yup = export_positions(base_positions)
    joints_0, weights_0 = compute_seam_unified_weights(base_yup, rig)
    skin_dict = rig.to_skin_dict(joints_0, weights_0)
    entry = (rig, skin_dict, joints_0, weights_0)
    with _LIBRARY_CACHE_LOCK:
        if len(_SKIN_WEIGHTS_CACHE) > 32:
            _SKIN_WEIGHTS_CACHE.clear()
        _SKIN_WEIGHTS_CACHE[key] = entry
    return entry


def _json_folder_signature(folder: str | Path) -> tuple[tuple[str, int, int], ...] | None:
    """Return sorted (name, st_mtime_ns, st_size) tuples for *.json files in folder."""
    try:
        with os.scandir(folder) as it:
            entries = [
                (entry.name, st.st_mtime_ns, st.st_size)
                for entry in it
                if entry.name.endswith(".json")
                for st in (entry.stat(),)
            ]
    except OSError:
        return None
    entries.sort()
    return tuple(entries)


@dataclass
class Library:
    """The registries a build needs, loaded from one library."""

    sliders: SliderRegistry
    couplings: CouplingRegistry
    bases: BaseRegistry
    anatomy: AnatomyLibrary = field(default_factory=AnatomyLibrary)
    materials: MaterialRegistry | None = None
    fur: FurLibrary | None = None

    @staticmethod
    def _part_folders_for(library: Path) -> list[Path]:
        part_folders: list[Path] = []
        if (library / "parts").is_dir():
            part_folders.append(library / "parts")
        if library.resolve() == DEFAULT_LIBRARY.resolve() and V2_PARTS_ROOT.is_dir():
            part_folders.append(V2_PARTS_ROOT)
        return part_folders

    @classmethod
    def load(cls, library: str | Path = DEFAULT_LIBRARY) -> Library:
        library = Path(library)
        part_folders = cls._part_folders_for(library)
        anatomy = (
            AnatomyLibrary.from_folders(part_folders, require_mesh_files=True)
            if part_folders
            else AnatomyLibrary()
        )
        materials_dir = library / "materials"
        fur_dir = library / "fur"
        return cls(
            sliders=SliderRegistry.from_folder(library / "sliders"),
            couplings=CouplingRegistry.from_folder(library / "couplings"),
            bases=BaseRegistry(library / "bases"),
            anatomy=anatomy,
            materials=(
                MaterialRegistry.from_folder(materials_dir)
                if materials_dir.is_dir()
                else None
            ),
            fur=FurLibrary(fur_dir) if fur_dir.is_dir() else None,
        )

    @classmethod
    def load_cached(cls, library: str | Path = DEFAULT_LIBRARY) -> Library:
        """Load the library registries, reusing cached registries while the
        JSON file timestamps and byte sizes in sliders/, couplings/, bases/,
        materials/, and fur/ are unchanged."""
        cache_key = os.path.realpath(os.fspath(library))
        lib_path = Path(cache_key)
        sliders_dir = os.path.join(cache_key, "sliders")
        couplings_dir = os.path.join(cache_key, "couplings")
        bases_dir = os.path.join(cache_key, "bases")
        materials_dir = os.path.join(cache_key, "materials")
        fur_dir = os.path.join(cache_key, "fur")

        with _LIBRARY_CACHE_LOCK:
            sliders_sig = _json_folder_signature(sliders_dir)
            couplings_sig = _json_folder_signature(couplings_dir)
            bases_sig = _json_folder_signature(bases_dir)
            materials_sig = _json_folder_signature(materials_dir)
            fur_sig = _json_folder_signature(fur_dir)

            entry = _LIBRARY_CACHE.get(cache_key)
            if (
                entry is not None
                and sliders_sig is not None
                and couplings_sig is not None
                and bases_sig is not None
                and entry.sliders_sig == sliders_sig
                and entry.couplings_sig == couplings_sig
                and entry.bases_sig == bases_sig
                and entry.materials_sig == materials_sig
                and entry.fur_sig == fur_sig
            ):
                return entry.library

            sliders = (
                entry.sliders
                if (entry is not None and sliders_sig is not None and entry.sliders_sig == sliders_sig)
                else SliderRegistry.from_folder(Path(sliders_dir))
            )
            couplings = (
                entry.couplings
                if (entry is not None and couplings_sig is not None and entry.couplings_sig == couplings_sig)
                else CouplingRegistry.from_folder(Path(couplings_dir))
            )
            bases = (
                entry.bases
                if (entry is not None and bases_sig is not None and entry.bases_sig == bases_sig)
                else BaseRegistry(Path(bases_dir))
            )
            if entry is not None and entry.materials_sig == materials_sig:
                materials = entry.materials
            else:
                materials_path = Path(materials_dir)
                materials = (
                    MaterialRegistry.from_folder(materials_path)
                    if materials_path.is_dir()
                    else None
                )
            if entry is not None and entry.fur_sig == fur_sig:
                fur = entry.fur
            else:
                fur_path = Path(fur_dir)
                fur = FurLibrary(fur_path) if fur_path.is_dir() else None
            # Re-stat after loading if any signature was None (impossible if load succeeded,
            # but keeps types crisp).
            sliders_sig = sliders_sig if sliders_sig is not None else (_json_folder_signature(sliders_dir) or ())
            couplings_sig = couplings_sig if couplings_sig is not None else (_json_folder_signature(couplings_dir) or ())
            bases_sig = bases_sig if bases_sig is not None else (_json_folder_signature(bases_dir) or ())

            part_folders = cls._part_folders_for(lib_path)
            anatomy = (
                AnatomyLibrary.from_folders_cached(part_folders, require_mesh_files=True)
                if part_folders
                else AnatomyLibrary()
            )
            lib = cls(
                sliders=sliders,
                couplings=couplings,
                bases=bases,
                anatomy=anatomy,
                materials=materials,
                fur=fur,
            )
            _LIBRARY_CACHE[cache_key] = _CachedLibraryEntry(
                sliders_sig=sliders_sig,
                sliders=sliders,
                couplings_sig=couplings_sig,
                couplings=couplings,
                bases_sig=bases_sig,
                bases=bases,
                materials_sig=materials_sig,
                materials=materials,
                fur_sig=fur_sig,
                fur=fur,
                library=lib,
            )
            return lib

    @classmethod
    def clear_cache(cls) -> None:
        """Clear the shared Library cache (primarily for tests)."""
        with _LIBRARY_CACHE_LOCK:
            _LIBRARY_CACHE.clear()
            _SUBMESH_TOPO_CACHE.clear()


@dataclass
class BuildReport:
    """Everything a build established, in one inspectable object."""

    character_id: str
    base_id: str
    effective_sliders: dict[str, float]
    head_base_id: str | None = None
    field_order: list[str] = field(default_factory=list)
    derived: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    applied: list[str] = field(default_factory=list)       # slider ids with geometry
    unapplied: list[str] = field(default_factory=list)     # effective, no instance on base
    assembled_parts: list[dict[str, Any]] = field(default_factory=list)
    unapplied_parts: list[dict[str, Any]] = field(default_factory=list)
    flips_body: int | None = None
    flips_head: int | None = None
    flips_all: int | None = None
    min_body_dot: float | None = None   # thinnest body fold-gate margin
    min_all_dot: float | None = None    # thinnest full-mesh fold-gate margin
    base_degenerate_faces: int | None = None
    degenerate_faces: int | None = None
    new_degenerate_faces: int | None = None
    body_volume_m3: float | None = None
    nonfinite_vertices: int = 0
    export_format: str = "glb"
    print_profile: str | None = None
    material_ids: list[str] = field(default_factory=list)
    marking_layers: list[str] = field(default_factory=list)
    embedded_textures: int = 0
    glb_path: str | None = None
    stl_path: str | None = None
    base_stl_path: str | None = None
    conformance: str = "clean"
    licence_tier: str = "build"
    credits_path: str | None = None
    qa: dict | None = None                              # qa-gauntlet verdicts
    print_qa: dict | None = None                        # print STL QA verdicts
    export_profile: str = "glb"
    export_report: dict | None = None                   # rank & export gate verdict

    @property
    def ok(self) -> bool:
        return (
            self.flips_body in (0, None)
            and self.flips_head in (0, None)
            and self.flips_all in (0, None)
            and self.new_degenerate_faces in (0, None)
            and self.nonfinite_vertices == 0
            and (self.body_volume_m3 is None or self.body_volume_m3 > 0.0)
            and not (self.qa and self.qa.get("blocked"))
            and not (self.print_qa and self.print_qa.get("blocked"))
            and not (self.export_report and self.export_report.get("blocked"))
        )


def _character_body_plan(character: Character, body_plan: str | None = None) -> str:
    if body_plan is not None:
        return body_plan
    ident = character.identity or {}
    if isinstance(ident.get("body_plan"), str) and ident["body_plan"].strip():
        return ident["body_plan"].strip()
    return "plan.biped"


def evaluate_character(
    character: Character,
    library: Library,
    *,
    adult_content_enabled: bool = False,
    body_plan: str | None = None,
    strict_parts: bool = False,
):
    """Vector + anatomy validation half of the pipeline: validate + couple.
    Returns (ValidationReport, EffectiveVector)."""
    report = character.validate(
        library.sliders,
        materials=library.materials,
        fur=library.fur,
    )
    resolved_plan = _character_body_plan(character, body_plan)
    anat = validate_character_anatomy(
        character.parts,
        library.anatomy,
        body_plan=resolved_plan,
        adult_content_enabled=adult_content_enabled,
        strict_unknown=strict_parts,
    )
    report.errors.extend(anat.errors)
    for w in anat.warnings:
        report.warnings.append(ClampWarning("anatomy_part", 0.0, 0.0, "anatomy", w))
    effective = character.effective_sliders(library.sliders, library.couplings)
    return report, effective


def _merge_warnings(report, effective) -> list[str]:
    """Merge validation and coupling clamp/advisory warning messages."""
    return [w.message for w in (*report.warnings, *effective.warnings)]


def _load_qa_validator(script_path: Path) -> ModuleType | None:
    """Load and cache the QA gauntlet validator module once per process."""
    if not script_path.is_file():
        return None
    resolved = script_path.resolve()
    with _QA_VALIDATOR_LOCK:
        cached = _QA_VALIDATOR_CACHE.get(resolved)
        if cached is not None:
            return cached
        spec = importlib.util.spec_from_file_location(
            "_anthroforge_qa_validate_glb", resolved
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"unable to load QA validator from {resolved}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if not callable(getattr(module, "validate", None)):
            raise AttributeError(
                f"QA validator module {resolved} does not expose a callable validate()"
            )
        _QA_VALIDATOR_CACHE[resolved] = module
        return module


def run_qa_gauntlet(
    glb_path: str | Path,
    *,
    role: str = "avatar",
    reference: str | Path | None = None,
) -> dict | None:
    """Run the QA gauntlet on one GLB in process and return its verdict summary,
    or None when the gauntlet is not available on this machine."""
    qa_script = Path(QA_GAUNTLET)
    if not qa_script.is_file():
        return None

    glb_path = Path(glb_path)
    try:
        validator = _load_qa_validator(qa_script)
        if validator is None:
            return None
        if reference is not None:
            data = validator.validate(str(glb_path), role=role, reference=reference)
        else:
            data = validator.validate(str(glb_path), role=role)
    except Exception as exc:
        return {
            "error": f"{type(exc).__name__}: {exc}"[-500:],
            "blocked": True,
        }

    if not isinstance(data, dict) or not isinstance(data.get("parses"), bool):
        return {
            "error": "gauntlet returned an invalid verdict payload",
            "blocked": True,
        }
    # Gauntlet report shape: flat fields + a `status` dict whose values
    # are ok / warn / fail per gate (parse, skin, contract, morphs,
    # textures, geometry, winding, scale, uvs, tangents, materials).
    # The block list (qa-gauntlet REPORT.md): parse failure, NaN/Inf verts,
    # external texture URIs, degenerate tris > 0.1%, reference-normal flips,
    # invalid UVs/tangents/materials, or negative-volume closed shells.
    try:
        status = data.get("status", {})
        textures = data.get("textures", {})
        if not isinstance(status, dict) or not isinstance(textures, dict):
            return {
                "error": "gauntlet returned malformed status or textures payload",
                "blocked": True,
            }
        neg_vol_comps = int(data.get("negative_volume_components") or 0)
        ref_flipped = int(data.get("reference_flipped_faces") or 0)
        blocked = (
            bool(data.get("blocked"))
            or any(v == "fail" for v in status.values())
            or data.get("parses") is False
            or (data.get("nan_vertices") or 0) > 0
            or (textures.get("external") or 0) > 0
            or neg_vol_comps > 0
            or ref_flipped > 0
        )
    except Exception as exc:
        return {
            "error": f"{type(exc).__name__}: {exc}"[-500:],
            "blocked": True,
        }
    out = {
        "file": glb_path.name,
        "role": data.get("role", role),
        "status": status,
        "skin": data.get("skin"),
        "morph_targets_total": data.get("morph_targets_total"),
        "parses": data.get("parses"),
        "nan_vertices": data.get("nan_vertices"),
        "degenerate_triangles": data.get("degenerate_triangles"),
        "max_extent_m": data.get("max_extent_m"),
        "scale_flag": data.get("scale_flag"),
        "textures": textures,
        "materials": data.get("materials"),
        "uvs": data.get("uvs"),
        "tangents": data.get("tangents"),
        "extensions_used": data.get("extensions_used", []),
        "up_axis": data.get("up_axis"),
        "upright_y": data.get("upright_y"),
        "closed_components": data.get("closed_components"),
        "negative_volume_components": neg_vol_comps,
        "winding_conflicts": data.get("winding_conflicts"),
        "signed_volume_m3": data.get("signed_volume_m3"),
        "blocked": blocked,
    }
    if reference is not None:
        out["reference_checked_faces"] = data.get("reference_checked_faces")
        out["reference_flipped_faces"] = ref_flipped
        out["reference_min_normal_dot"] = data.get("reference_min_normal_dot")
    return out


def _extract_group_submesh(
    positions: np.ndarray,
    normals: np.ndarray,
    triangles: np.ndarray,
    uv_triangles: np.ndarray,
    face_mask: np.ndarray,
    *,
    cache_tag: str | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Extract a compact (positions, normals, local_tris, uv_tris, used_verts) submesh for a face mask."""
    can_cache = (
        cache_tag is not None
        and isinstance(triangles, np.ndarray)
        and isinstance(uv_triangles, np.ndarray)
        and not triangles.flags.writeable
        and not uv_triangles.flags.writeable
    )
    key = (id(triangles), id(uv_triangles), cache_tag or "")
    cached = None
    if can_cache:
        with _LIBRARY_CACHE_LOCK:
            cached = _SUBMESH_TOPO_CACHE.get(key)
    if cached is not None:
        sub_tris, sub_uv_tris, used_verts = cached
    else:
        sub_tris_global = triangles[face_mask]
        sub_uv_tris = np.ascontiguousarray(uv_triangles[face_mask])
        n_verts = len(positions)
        used = np.zeros(n_verts, dtype=bool)
        used[sub_tris_global] = True
        used_verts = np.flatnonzero(used)
        remap = np.empty(n_verts, dtype=np.int64)
        remap[used_verts] = np.arange(len(used_verts), dtype=np.int64)
        sub_tris = np.ascontiguousarray(remap[sub_tris_global])
        if can_cache:
            sub_tris.setflags(write=False)
            sub_uv_tris.setflags(write=False)
            used_verts.setflags(write=False)
            with _LIBRARY_CACHE_LOCK:
                if len(_SUBMESH_TOPO_CACHE) > 64:
                    _SUBMESH_TOPO_CACHE.clear()
                _SUBMESH_TOPO_CACHE[key] = (sub_tris, sub_uv_tris, used_verts)
    sub_pos = positions[used_verts]
    sub_nrm = normals[used_verts]
    return sub_pos, sub_nrm, sub_tris, sub_uv_tris, used_verts


def _build_pbr_primitives_and_materials(
    character: Character,
    base: BasePackage,
    positions: np.ndarray,
    canonical_normals: np.ndarray,
    export_triangles: np.ndarray,
    export_uv_triangles: np.ndarray,
    library: Library,
    *,
    texture_size: int | None = None,
    pos_yup: np.ndarray | None = None,
    joints_0: np.ndarray | None = None,
    weights_0: np.ndarray | None = None,
    morph_targets: list[dict[str, Any]] | None = None,
) -> tuple[list[dict], list[dict], list[str], list[str], int]:
    """Assemble UV-split primitives, calibrated PBR material specs, and embedded PNG maps."""
    assert library.materials is not None
    assert base.uvs is not None and base.uv_triangles is not None

    def _slice_prim_extras(used_verts: np.ndarray | None) -> dict[str, Any]:
        extras: dict[str, Any] = {}
        if pos_yup is not None:
            extras["convert_frame1"] = False
        if joints_0 is not None and weights_0 is not None:
            extras["joints_0"] = joints_0[used_verts] if used_verts is not None else joints_0
            extras["weights_0"] = weights_0[used_verts] if used_verts is not None else weights_0
        if morph_targets:
            extras["morph_targets"] = [
                {
                    "name": mt["name"],
                    "positions": _get_sliced_readonly(mt["positions"], used_verts) if used_verts is not None else mt["positions"],
                }
                for mt in morph_targets
            ]
        return extras

    baked = bake_character_surface_maps(
        base,
        character.materials,
        character.fur,
        library.materials,
        library.fur,
        size=texture_size,
    )
    skin_cfg = (character.materials or {}).get("skin") or {}
    slots_cfg = (character.materials or {}).get("slots") or {}
    skin_rec = library.materials.get(baked.material_id)

    # Resolve sheen highlight tint from character skin or fur coat guard-hair tip
    sheen_hex = skin_cfg.get("sheen_tint")
    if not is_hex_color(sheen_hex) and library.fur is not None and (character.fur or {}).get("profile"):
        fur_prof = library.fur.profile_for(character.fur)
        if fur_prof and str(skin_cfg.get("palette") or "") != "unsettled":
            for reg_params in fur_prof.get("regions", {}).values():
                tip = (reg_params.get("colour") or {}).get("tip")
                if is_hex_color(tip):
                    sheen_hex = tip
                    break

    skin_spec = build_gltf_material_spec(
        skin_rec,
        name=skin_rec.id,
        base_color_hex=baked.base_color_srgb_hex,
        roughness=skin_cfg.get("roughness"),
        coat_weight=skin_cfg.get("coat_weight"),
        sheen_tint_hex=sheen_hex,
        base_color_png=baked.base_color_png,
        metallic_roughness_png=baked.metallic_roughness_png,
        normal_png=baked.normal_png,
    )

    primitives: list[dict] = []
    materials_out: list[dict] = [skin_spec]
    material_ids: list[str] = [skin_rec.id]
    embedded_tex_count = 3  # baseColor + metallicRoughness + normal on body skin
    prim_positions = pos_yup if pos_yup is not None else positions

    if "body" in base.face_group_names:
        body_mask = base.face_group_mask("body")
        b_pos, b_nrm, b_tris, b_uv_tris, b_used = _extract_group_submesh(
            prim_positions, canonical_normals, export_triangles, export_uv_triangles, body_mask,
            cache_tag="body",
        )
        primitives.append(
            {
                "positions": b_pos,
                "normals": b_nrm,
                "triangles": b_tris,
                "uvs": base.uvs,
                "uv_triangles": b_uv_tris,
                "material": 0,
                **_slice_prim_extras(b_used),
            }
        )

        # Eyes primitive (helper-l-eye + helper-r-eye)
        if "helper-l-eye" in base.face_group_names and "helper-r-eye" in base.face_group_names:
            eye_mask = base.face_group_mask("helper-l-eye") | base.face_group_mask("helper-r-eye")
            if np.any(eye_mask):
                e_pos_f1, _, _, _, _ = _extract_group_submesh(
                    positions, canonical_normals, export_triangles, export_uv_triangles, eye_mask,
                    cache_tag="eyes",
                )
                e_pos, e_nrm, e_tris, e_uv_tris, e_used = _extract_group_submesh(
                    prim_positions, canonical_normals, export_triangles, export_uv_triangles, eye_mask,
                    cache_tag="eyes",
                )
                used_uv_idx, uv_inv = np.unique(e_uv_tris.ravel(), return_inverse=True)
                raw_eye_uv = base.uvs[used_uv_idx].astype(np.float64)
                uv_lo = raw_eye_uv.min(axis=0)
                uv_span = np.maximum(raw_eye_uv.max(axis=0) - uv_lo, 1e-6)
                norm_eye_uv = (0.05 + 0.90 * (raw_eye_uv - uv_lo) / uv_span).astype(np.float32)
                local_e_uv_tris = uv_inv.reshape(-1, 3)

                corner_pos = e_pos_f1[e_tris.ravel()]
                corner_uv = norm_eye_uv[local_e_uv_tris.ravel()]
                front_pole = corner_pos[:, 1] >= float(corner_pos[:, 1].max()) - 5e-4
                eye_uv_center = (
                    (float(corner_uv[front_pole, 0].mean()), float(corner_uv[front_pole, 1].mean()))
                    if np.any(front_pole)
                    else (0.5, 0.5)
                )

                eye_cfg = slots_cfg.get("eyes") or {}
                eye_mat_id = str(eye_cfg.get("material") or "eye")
                eye_rec = library.materials.get(eye_mat_id)
                iris_hex = eye_cfg.get("iris_base") or eye_cfg.get("base") or eye_rec.default_base_color_hex()
                pupil = str(eye_cfg.get("pupil") or "round")
                eye_png = generate_eye_texture_png(
                    iris_hex=iris_hex,
                    pupil=pupil,
                    uv_center=eye_uv_center,
                    uv_radius=0.25,
                )
                eye_spec = build_gltf_material_spec(
                    eye_rec,
                    name=eye_rec.id,
                    base_color_hex=iris_hex,
                    coat_weight=eye_cfg.get("coat_weight"),
                    base_color_png=eye_png,
                )
                eye_idx = len(materials_out)
                materials_out.append(eye_spec)
                material_ids.append(eye_rec.id)
                embedded_tex_count += 1
                primitives.append(
                    {
                        "positions": e_pos,
                        "normals": e_nrm,
                        "triangles": e_tris,
                        "uvs": norm_eye_uv,
                        "uv_triangles": local_e_uv_tris,
                        "material": eye_idx,
                        **_slice_prim_extras(e_used),
                    }
                )

        # Teeth primitive (helper-upper-teeth + helper-lower-teeth)
        if (
            "helper-upper-teeth" in base.face_group_names
            and "helper-lower-teeth" in base.face_group_names
        ):
            teeth_mask = base.face_group_mask("helper-upper-teeth") | base.face_group_mask(
                "helper-lower-teeth"
            )
            if np.any(teeth_mask):
                teeth_cfg = slots_cfg.get("teeth") or {}
                teeth_mat_id = str(teeth_cfg.get("material") or "teeth_enamel")
                teeth_rec = library.materials.get(teeth_mat_id)
                teeth_spec = build_gltf_material_spec(
                    teeth_rec,
                    name=teeth_rec.id,
                    base_color_hex=teeth_cfg.get("base"),
                    roughness=teeth_cfg.get("roughness"),
                    coat_weight=teeth_cfg.get("coat_weight"),
                )
                teeth_idx = len(materials_out)
                materials_out.append(teeth_spec)
                material_ids.append(teeth_rec.id)
                t_pos, t_nrm, t_tris, t_uv_tris, t_used = _extract_group_submesh(
                    prim_positions, canonical_normals, export_triangles, export_uv_triangles, teeth_mask,
                    cache_tag="teeth",
                )
                primitives.append(
                    {
                        "positions": t_pos,
                        "normals": t_nrm,
                        "triangles": t_tris,
                        "uvs": base.uvs,
                        "uv_triangles": t_uv_tris,
                        "material": teeth_idx,
                        **_slice_prim_extras(t_used),
                    }
                )

        # Mouth / tongue primitive (helper-tongue)
        if "helper-tongue" in base.face_group_names:
            tongue_mask = base.face_group_mask("helper-tongue")
            if np.any(tongue_mask):
                mouth_cfg = slots_cfg.get("mouth") or {}
                mouth_mat_id = str(mouth_cfg.get("material") or "tongue_mouth")
                mouth_rec = library.materials.get(mouth_mat_id)
                mouth_spec = build_gltf_material_spec(
                    mouth_rec,
                    name=mouth_rec.id,
                    base_color_hex=mouth_cfg.get("base"),
                    roughness=mouth_cfg.get("roughness"),
                    coat_weight=mouth_cfg.get("coat_weight"),
                )
                mouth_idx = len(materials_out)
                materials_out.append(mouth_spec)
                material_ids.append(mouth_rec.id)
                m_pos, m_nrm, m_tris, m_uv_tris, m_used = _extract_group_submesh(
                    prim_positions, canonical_normals, export_triangles, export_uv_triangles, tongue_mask,
                    cache_tag="tongue",
                )
                primitives.append(
                    {
                        "positions": m_pos,
                        "normals": m_nrm,
                        "triangles": m_tris,
                        "uvs": base.uvs,
                        "uv_triangles": m_uv_tris,
                        "material": mouth_idx,
                        **_slice_prim_extras(m_used),
                    }
                )
    else:
        primitives.append(
            {
                "positions": prim_positions,
                "normals": canonical_normals,
                "triangles": export_triangles,
                "uvs": base.uvs,
                "uv_triangles": export_uv_triangles,
                "material": 0,
                **_slice_prim_extras(None),
            }
        )

    return primitives, materials_out, material_ids, baked.layer_ids, embedded_tex_count


def _resolve_head_sliders(
    character: Character,
    effective_sliders: dict[str, float],
    slider_registry: SliderRegistry,
) -> tuple[dict[str, float], list[str]]:
    """Collect active canonical ``head.*`` slider values, merging any preset
    ``species_preset['head_sliders']`` values not explicitly overridden."""
    head_vals: dict[str, float] = {
        sid: float(val)
        for sid, val in effective_sliders.items()
        if sid.startswith("head.") and abs(float(val)) >= 1e-12
    }
    preset_warnings: list[str] = []
    sp = character.species_preset
    if isinstance(sp, dict) and isinstance(sp.get("head_sliders"), dict):
        weight = float(sp.get("weight", 1.0))
        for raw_key, raw_val in sp["head_sliders"].items():
            cid = SPEC_HEAD_SLIDER_MAP.get(raw_key)
            if cid is None or cid in effective_sliders:
                continue
            val = float(raw_val) * weight
            if abs(val) < 1e-12:
                continue
            clamped, warns = slider_registry.clamp_value(cid, val)
            preset_warnings.extend(w.message for w in warns)
            head_vals[cid] = clamped
    return head_vals, preset_warnings


def _write_credits_file(
    out_path: Path,
    character: Character,
    base_record: dict,
    head_record: dict | None,
    prov: ProvenanceSummary,
    conformance: str,
) -> Path:
    """Write ``CREDITS.txt`` beside ``out_path`` for study-tier or attributed exports."""
    credits_path = out_path.parent / "CREDITS.txt"
    credits_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "AnthroForge Export Credits & Provenance",
        "=======================================",
        f"Character: {character.name} ({character.id})",
        f"Export file: {out_path.name}",
        f"Conformance: {conformance}",
        f"Licence tier: {prov.tier}",
    ]
    if prov.share_alike:
        lines.append("Share-alike: YES (CC BY-SA terms apply to derivatives)")
    if prov.tier == "study":
        lines.append("NOTICE: Contains study-only (internal) morphs — NOT FOR REDISTRIBUTION.")
    lines.append("")
    lines.append("Base Meshes:")
    for rec in (base_record, head_record):
        if not isinstance(rec, dict) or not rec:
            continue
        bprov = rec.get("provenance") or {}
        bid = rec.get("id", "unknown")
        blic = bprov.get("licence", "unspecified")
        bsrc = bprov.get("source", "")
        lines.append(f"  - {bid}: {blic}" + (f" ({bsrc})" if bsrc else ""))
    if prov.entries:
        lines.append("")
        lines.append("Active Morph Provenance:")
        for entry in prov.entries:
            detail = f"  - {entry['slider_id']} [{entry['tier']}]: {entry['licence']}"
            if entry.get("attribution"):
                detail += f" — Attribution: {entry['attribution']}"
            elif entry.get("source"):
                detail += f" — Source: {entry['source']}"
            lines.append(detail)
    credits_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return credits_path


def build_character(
    character: Character,
    library: Library,
    *,
    out_path: str | Path,
    belly_variant: str | None = None,
    strict: bool = True,
    allow_broken: bool = False,
    allow_study_tier: bool = False,
    run_qa: bool = True,
    adult_content_enabled: bool = False,
    body_plan: str | None = None,
    texture_size: int | None = None,
    include_anatomy_layers: bool = True,
    profile: str = "glb",
) -> BuildReport:
    """Evaluate a character onto its body and head bases, assemble parts,
    and export a self-contained 36-bone skinned & PBR GLB (or Social-VR/VRM package).

    Raises ValidationError (via the report) when the character names
    sliders, materials, fur profiles, or anatomy parts that fail validation;
    LicenceError when clean export encounters restricted licence tiers;
    GeometryError when an instance is malformed or (with ``strict``)
    when the fold/collapse/QA gate fails.

    Fail-closed defaults (APP_BLUEPRINT §11.0, §13):
    - ``strict=True`` blocks GLB creation whenever any face flips, collapses,
      or produces a non-positive body volume. Pass ``allow_broken=True`` for
      diagnostic exports (stamps ``asset.extras.conformance = "broken"``).
    - ``allow_study_tier=False`` blocks GLB creation whenever any active morph
      carries a ``study`` or ``reference`` licence tier. Pass
      ``allow_study_tier=True`` to opt into internal study exports (stamps
      ``conformance = "study"`` and writes ``CREDITS.txt``).
    """
    if profile not in VALID_EXPORT_PROFILES:
        raise ValueError(
            f"Unknown export profile {profile!r}; expected one of {VALID_EXPORT_PROFILES}"
        )
    resolved_plan = _character_body_plan(character, body_plan)
    report, effective = evaluate_character(
        character,
        library,
        adult_content_enabled=adult_content_enabled,
        body_plan=resolved_plan,
        strict_parts=strict,
    )
    report.raise_if_errors()

    # 0. Resolve head sliders and enforce licence-tier gate BEFORE any file write
    head_id_raw = character.base.get("head", "")
    head_vals: dict[str, float] = {}
    preset_head_warnings: list[str] = []
    loaded_head = None
    if head_id_raw:
        loaded_head = library.bases.load(head_id_raw)
        if loaded_head.is_multi_mesh:
            head_vals, preset_head_warnings = _resolve_head_sliders(
                character, effective.sliders, library.sliders
            )

    prov = resolve_slider_provenance(
        effective.sliders, library.sliders, head_sliders=head_vals
    )
    if prov.reference_sliders:
        offending = ", ".join(prov.reference_sliders)
        raise LicenceError(
            f"[{LICENCE_TIER}] build of character {character.id!r}: reference-tier "
            f"slider(s) cannot be exported ({offending})",
            code=LICENCE_TIER,
            recovery="Remove reference-tier sliders from the character record before exporting.",
        )
    if prov.tier == "study" and not allow_study_tier:
        offending = ", ".join(prov.study_sliders)
        raise LicenceError(
            f"[{LICENCE_TIER}] build of character {character.id!r}: clean export "
            f"rejected because active morph(s) use study-only (internal) licences: "
            f"{offending}",
            code=LICENCE_TIER,
            recovery=(
                "Pass allow_study_tier=True to export a study-stamped GLB with CREDITS.txt, "
                "or remove the restricted study-tier sliders for a clean export."
            ),
        )

    anat = validate_character_anatomy(
        character.parts,
        library.anatomy,
        body_plan=resolved_plan,
        adult_content_enabled=adult_content_enabled,
        strict_unknown=strict,
    )

    # Read composition field_order & coupling parameters directly from library.couplings
    comp_rec = library.couplings.find_kind("composition_order")
    field_order = (
        list(comp_rec.params["field_order"])
        if comp_rec and "field_order" in comp_rec.params
        else list(DEFAULT_FIELD_ORDER)
    )
    reg_rec = library.couplings.find_kind("regional_tissue")
    if reg_rec and "profiles" in reg_rec.params:
        prof_name = reg_rec.params.get("default_profile", "lifter")
        tissue_profile = {k: float(v) for k, v in reg_rec.params["profiles"][prof_name].items()}
    else:
        tissue_profile = DEFAULT_TISSUE_PROFILE
    wrap_rec = library.couplings.find_kind("tissue_wrap")
    wrap_floor = float(wrap_rec.params.get("floor_ratio", 0.40)) if wrap_rec else 0.40

    # 1. Staged Body Composition
    base_id = BaseRegistry.resolve(character.base.get("body", ""))
    base = library.bases.load(base_id)
    _build_inst_cache: dict[tuple[str, str | None], Any] = {}

    def _cached_build_load_instance(
        sid: str,
        instance: Any,
        base_id_arg: str,
        n_verts: int,
        workspace_root: Path,
        *,
        variant: str | None = None,
        source_verts: int | None = None,
    ) -> Any:
        ckey = (sid, variant)
        cached_f = _build_inst_cache.get(ckey)
        if cached_f is not None:
            return cached_f
        fld = load_instance(
            sid, instance, base_id_arg, n_verts, workspace_root,
            variant=variant, source_verts=source_verts,
        )
        _build_inst_cache[ckey] = fld
        return fld

    body_res = compose_body_fields(
        base,
        effective.sliders,
        effective.derived,
        library.sliders,
        WORKSPACE_ROOT,
        field_order=field_order,
        tissue_profile=tissue_profile,
        wrap_floor_ratio=wrap_floor,
        belly_variant=belly_variant,
        instance_loader=_cached_build_load_instance,
    )
    positions = body_res.positions
    instance_warnings = list(body_res.warnings)

    # Collect float32 morph targets (LIN + SAG when gravity-coupled) at weight=0.0
    # so exported GLBs retain named BlendShapes on top of the evaluated geometry.
    morph_targets: list[dict[str, Any]] = []
    morph_weights: list[float] = []
    for sid in sorted(body_res.applied):
        rec = library.sliders.find(sid)
        instance = (rec.instances or {}).get(base.id) if rec else None
        if instance is None:
            continue
        variant = belly_variant if sid == "body.belly.protrusion" else None
        fld = _cached_build_load_instance(
            sid, instance, base.id, base.n_verts, WORKSPACE_ROOT,
            variant=variant, source_verts=base.source_n_verts,
        )
        if fld.sag is not None:
            morph_targets.append({
                "name": f"{sid}__LIN",
                "positions": _cached_delta_yup_f32(fld.linear),
            })
            morph_weights.append(0.0)
            morph_targets.append({
                "name": f"{sid}__SAG",
                "positions": _cached_delta_yup_f32(fld.sag),
            })
            morph_weights.append(0.0)
        else:
            morph_targets.append({
                "name": sid,
                "positions": _cached_delta_yup_f32(fld.linear),
            })
            morph_weights.append(0.0)

    if not morph_targets:
        for fallback_sid in ("body.build.muscle", "body.belly.protrusion"):
            rec = library.sliders.find(fallback_sid)
            inst = (rec.instances or {}).get(base.id) if rec else None
            if inst is not None:
                fld = load_instance(
                    fallback_sid, inst, base.id, base.n_verts, WORKSPACE_ROOT,
                    source_verts=base.source_n_verts,
                )
                morph_targets.append({
                    "name": f"{fallback_sid}__LIN" if fld.sag is not None else fallback_sid,
                    "positions": frame1_delta_to_gltf_yup(fld.linear).astype(np.float32),
                })
                morph_weights.append(0.0)
                if fld.sag is not None:
                    morph_targets.append({
                        "name": f"{fallback_sid}__SAG",
                        "positions": frame1_delta_to_gltf_yup(fld.sag).astype(np.float32),
                    })
                    morph_weights.append(0.0)
                break

    # 2. Layered Head Composition & Part Re-Seating
    head_base = None
    head_res = None
    if loaded_head is not None and loaded_head.is_multi_mesh:
        head_base = loaded_head
        head_res = compose_head_fields(
            head_base, head_vals, library.sliders, WORKSPACE_ROOT
        )

    applied = sorted(set(body_res.applied) | set(head_res.applied if head_res else ()))
    unapplied = sorted(set(body_res.unapplied) | set(head_res.unapplied if head_res else ()))

    # 3. Finite, Fold, & Degenerate-Face Gates (body + head)
    nonfinite_vertices = int((~np.isfinite(positions).all(axis=1)).sum())
    if head_res is not None:
        for hpos in head_res.meshes.values():
            nonfinite_vertices += int((~np.isfinite(hpos).all(axis=1)).sum())
    if nonfinite_vertices:
        raise GeometryError(
            f"[{EXPORT_VALIDATION}] build of character {character.id!r} on base {base.id!r}: "
            f"{nonfinite_vertices} vertices contain NaN or infinity",
            code=EXPORT_VALIDATION,
            recovery="Check slider values and target instances for non-finite coordinates.",
        )
    body_rest_m = get_rest_mesh_metrics(base.positions, base.triangles)
    body_def_normals, body_def_dmask, body_def_cross = face_normals_and_degenerate_mask(
        positions, base.triangles, return_cross=True
    )
    base_degenerate_faces = body_rest_m["degen_count"]
    degenerate_faces = int(body_def_dmask.sum())
    new_degenerate_faces = int((body_def_dmask & ~body_rest_m["degen_mask"]).sum())
    if head_res is not None:
        base_degenerate_faces += head_res.base_degenerate_faces
        degenerate_faces += head_res.degenerate_faces
        new_degenerate_faces += head_res.new_degenerate_faces

    dots = np.einsum(
        "ij,ij->i",
        body_rest_m["normals"],
        body_def_normals,
    )
    body_dots = dots[base.body_face_mask]
    flips_body = int((body_dots < 0).sum())
    flips_body_all = int((dots < 0).sum())
    flips_head = head_res.flips_surface if head_res is not None else 0
    flips_all = flips_body_all + (head_res.flips_all if head_res is not None else 0)
    min_body_dot = float(body_dots.min()) if len(body_dots) else None
    min_all_dot = float(dots.min()) if len(dots) else None
    if head_res is not None and min_all_dot is not None:
        min_all_dot = min(min_all_dot, head_res.min_surface_dot)
    pos_yup = export_positions(positions)
    body_def_cross_yup = -body_def_cross[:, [0, 2, 1]]
    body_tris = base.triangles[base.body_face_mask]
    body_volume_m3 = (
        signed_volume(
            pos_yup,
            body_tris,
            face_cross=body_def_cross_yup[base.body_face_mask],
        )
        if len(body_tris) else None
    )
    geometry_broken = bool(
        flips_body
        or flips_head
        or flips_all
        or new_degenerate_faces
        or (body_volume_m3 is not None and body_volume_m3 <= 0.0)
    )
    if strict and not allow_broken and geometry_broken:
        offending_str = (
            ", ".join(f"{sid}={effective.sliders.get(sid, head_vals.get(sid, 0.0)):.3g}" for sid in applied)
            if applied else "none"
        )
        raise GeometryError(
            f"[{EXPORT_VALIDATION}] build of character {character.id!r} on base {base.id!r}: "
            f"geometry gate failed — {flips_body} body flips, {flips_all} flipped faces across the full mesh, "
            f"{new_degenerate_faces} newly degenerate faces, "
            f"body signed volume {body_volume_m3!r} m^3; active sliders: {offending_str}",
            code=EXPORT_VALIDATION,
            recovery=(
                "Reduce or reset the active sliders into their safe range, or pass "
                "allow_broken=True to write a diagnostic GLB stamped conformance='broken'."
            ),
        )

    # 4. Conformance Stamp, Credits File, & Skinned + PBR + Multi-Node GLB Export
    conformance = "broken" if geometry_broken else ("study" if prov.tier == "study" else "clean")
    base_attr, base_sa = is_attributed_licence(base.record.get("provenance") if isinstance(base.record, dict) else None)
    head_attr, head_sa = is_attributed_licence(
        head_base.record.get("provenance") if (head_base is not None and isinstance(head_base.record, dict)) else None
    )
    needs_credits = prov.requires_credits or base_attr or head_attr
    share_alike = prov.share_alike or base_sa or head_sa

    out_path = Path(out_path)
    credits_file: Path | None = None
    if needs_credits:
        credits_file = _write_credits_file(
            out_path,
            character,
            base.record if isinstance(base.record, dict) else {},
            head_base.record if (head_base is not None and isinstance(head_base.record, dict)) else None,
            prov,
            conformance,
        )

    asset_extras = {
        "conformance": conformance,
        "licence_tier": prov.tier,
        "character_id": character.id,
        "base_id": base.id,
        "study_sliders": list(prov.study_sliders),
        "attributed_sliders": list(prov.attributed_sliders),
        "share_alike": share_alike,
        "credits_file": credits_file.name if credits_file is not None else None,
    }

    # Keep exact export_positions(positions) Y-up coordinates (pelvis near Y=0)
    # and anchor the 36-bone rig root at y_offset=z_floor so body, head_mount,
    # skeleton, and attached parts share one aligned coordinate frame.
    z_slice = base.positions[:base.body_end, 2] if base.body_end > 0 else base.positions[:, 2]
    z_floor = float(z_slice.min()) if len(z_slice) else 0.0

    rig, skin_dict, joints_0, weights_0 = _cached_rig_and_weights(base.positions, z_floor)

    # Assemble validated character.parts onto the 36-bone rig
    extra_primitives: list[dict[str, Any]] = []
    assembled_parts: list[dict[str, Any]] = []
    for resolved in anat.resolved_parts:
        pid = resolved["part"]
        slot = resolved["slot"]
        manifest = library.anatomy.get(pid)
        mesh_paths = library.anatomy.resolve_mesh_paths(pid, slot=slot)
        if manifest is None or not mesh_paths:
            continue
        part_prims = assemble_part_primitives(pid, slot, manifest, mesh_paths, rig)
        extra_primitives.extend(part_prims)
        assembled_parts.append({
            "part": pid,
            "slot": slot,
            "kind": resolved.get("kind", "anatomy"),
            "primitives": len(part_prims),
            "mesh_files": [p.name for p in mesh_paths],
        })

    head_glb_meshes: dict[str, tuple[np.ndarray, np.ndarray]] | None = None
    head_mount = None
    if head_res is not None and head_base is not None:
        head_glb_meshes = {}
        head_is_neutral = not head_res.applied
        for mname, mp in head_base.meshes.items():
            if mp.role == "anatomy" and not include_anatomy_layers:
                continue
            h_arr = mp.positions if head_is_neutral else head_res.meshes[mname]
            head_glb_meshes[mname] = (h_arr, mp.triangles)
        head_mount = head_base.neck_mount

    export_report: dict | None = None
    material_ids: list[str] = []
    marking_layers: list[str] = []
    embedded_textures = 0
    if profile == "glb":
        if base.has_uvs and base.uv_triangles is not None:
            canonical_normals = compute_vertex_normals(
                pos_yup,
                base.triangles,
                face_cross=body_def_cross_yup,
            )
            if library.materials is not None:
                prims, gltf_mats, material_ids, marking_layers, embedded_textures = (
                    _build_pbr_primitives_and_materials(
                        character,
                        base,
                        positions,
                        canonical_normals,
                        base.triangles,
                        base.uv_triangles,
                        library,
                        texture_size=texture_size,
                        pos_yup=pos_yup,
                        joints_0=joints_0,
                        weights_0=weights_0,
                        morph_targets=morph_targets,
                    )
                )
                glb = write_glb(
                    out_path,
                    pos_yup,
                    base.triangles,
                    primitives=prims,
                    materials=gltf_mats,
                    skin=skin_dict,
                    morph_targets=morph_targets,
                    morph_weights=morph_weights,
                    extra_primitives=extra_primitives,
                    head_meshes=head_glb_meshes,
                    head_mount=head_mount,
                    extras=asset_extras,
                    convert_frame1=False,
                )
            else:
                glb = write_glb(
                    out_path,
                    pos_yup,
                    base.triangles,
                    normals=canonical_normals,
                    uvs=base.uvs,
                    uv_triangles=base.uv_triangles,
                    skin=skin_dict,
                    morph_targets=morph_targets,
                    morph_weights=morph_weights,
                    extra_primitives=extra_primitives,
                    head_meshes=head_glb_meshes,
                    head_mount=head_mount,
                    extras=asset_extras,
                    convert_frame1=False,
                )
        else:
            export_tris = clean_nondegenerate_triangles(pos_yup, base.triangles)
            glb = write_glb(
                out_path,
                pos_yup,
                export_tris,
                skin=skin_dict,
                morph_targets=morph_targets,
                morph_weights=morph_weights,
                extra_primitives=extra_primitives,
                head_meshes=head_glb_meshes,
                head_mount=head_mount,
                extras=asset_extras,
                convert_frame1=False,
            )
    else:
        glb, export_report = export_avatar_package(
            out_path,
            positions,
            base.triangles,
            profile=profile,
            head_meshes_zup=head_glb_meshes,
            head_mount=head_mount,
            character_name=character.name or character.id,
            block_on_failure=True,
        )

    ref_pkg: Path | None = None
    if isinstance(base.record, dict) and base.record.get("package"):
        cand = library.bases.folder / str(base.record["package"])
        if cand.is_file():
            ref_pkg = cand
    qa = (
        run_qa_gauntlet(glb, reference=ref_pkg)
        if (run_qa and profile == "glb")
        else None
    )
    if strict and not allow_broken and qa and qa.get("blocked"):
        try:
            glb.unlink(missing_ok=True)
        except OSError:
            pass
        raise GeometryError(
            f"[{EXPORT_VALIDATION}] build of character {character.id!r} on base {base.id!r}: "
            f"post-export QA gauntlet blocked export ({qa.get('status')}); removed broken GLB",
            code=EXPORT_VALIDATION,
            recovery="Inspect QA status or pass allow_broken=True to keep diagnostic output.",
        )
    warnings = _merge_warnings(report, effective) + instance_warnings + preset_head_warnings
    if unapplied:
        warnings.append(
            f"{len(unapplied)} active slider(s) have no geometry instance on "
            f"base {base.id!r}; they were not applied"
        )
    if flips_all:
        warnings.append(f"Full-mesh fold gate: {flips_all} face(s) flipped")
    if new_degenerate_faces:
        warnings.append(f"Geometry gate: {new_degenerate_faces} newly degenerate face(s)")
    if body_volume_m3 is not None and body_volume_m3 <= 0.0:
        warnings.append(
            f"Winding gate: closed body shell has non-positive signed volume "
            f"({body_volume_m3:.6f} m^3)"
        )
    return BuildReport(
        character_id=character.id,
        base_id=base.id,
        head_base_id=head_base.id if head_base is not None else None,
        field_order=field_order,
        effective_sliders=dict(effective.sliders),
        derived=dict(effective.derived),
        warnings=warnings,
        applied=applied,
        unapplied=unapplied,
        assembled_parts=assembled_parts,
        unapplied_parts=list(anat.unapplied_parts),
        flips_body=flips_body,
        flips_head=flips_head if head_base is not None else None,
        flips_all=flips_all,
        min_body_dot=min_body_dot,
        min_all_dot=min_all_dot,
        base_degenerate_faces=base_degenerate_faces,
        degenerate_faces=degenerate_faces,
        new_degenerate_faces=new_degenerate_faces,
        body_volume_m3=body_volume_m3,
        nonfinite_vertices=nonfinite_vertices,
        export_format="glb",
        material_ids=material_ids,
        marking_layers=marking_layers,
        embedded_textures=embedded_textures,
        glb_path=str(glb),
        conformance=conformance,
        licence_tier=prov.tier,
        credits_path=str(credits_file) if credits_file is not None else None,
        qa=qa,
        export_profile=profile,
        export_report=export_report,
    )


def _load_equipped_part_meshes(
    character: Character,
    *,
    parts_root: str | Path | None = None,
    extra_part_meshes: list[tuple[str, np.ndarray, np.ndarray]] | None = None,
) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """Resolve meshes for equipped socketed parts from ``character.parts``
    manifests (via ``core.anatomy``) plus any explicitly provided part meshes."""
    resolved: list[tuple[str, np.ndarray, np.ndarray]] = []
    if character.parts:
        search_root = Path(parts_root) if parts_root else (DEFAULT_LIBRARY / "parts")
        if search_root.is_dir():
            manifest_by_id: dict[str, tuple[Path, dict]] = {}
            for mpath in sorted(search_root.rglob("part.json")):
                try:
                    mdata = json.loads(mpath.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(mdata, dict) and isinstance(mdata.get("id"), str):
                    manifest_by_id[mdata["id"]] = (mpath, mdata)
            for entry in character.parts:
                pid = entry.get("part")
                if not pid or pid not in manifest_by_id:
                    continue
                mpath, mdata = manifest_by_id[pid]
                lod0 = (mdata.get("meshes") or {}).get("lod0")
                if not lod0:
                    continue
                asset_path = (mpath.parent / Path(str(lod0).replace("\\", "/"))).resolve()
                if not asset_path.is_file():
                    continue
                tx = entry.get("transform") if isinstance(entry.get("transform"), dict) else {}
                t_vec = np.asarray(tx.get("translation", [0.0, 0.0, 0.0]), dtype=np.float64)
                s_raw = tx.get("scale", [1.0, 1.0, 1.0])
                s_vec = (
                    np.array([float(s_raw)] * 3, dtype=np.float64)
                    if isinstance(s_raw, (int, float))
                    else np.asarray(s_raw, dtype=np.float64)
                )
                for mname, pos, tris in load_glb_meshes(asset_path):
                    resolved.append((f"{pid}:{mname}", pos * s_vec + t_vec, tris))
    if extra_part_meshes:
        resolved.extend(extra_part_meshes)
    return resolved


def export_character_stl(
    character: Character,
    library: Library,
    *,
    out_path: str | Path,
    profile: str | None = None,
    belly_variant: str | None = None,
    strict: bool = False,
    include_base: bool | None = None,
    separate_base: bool = False,
    base_out_path: str | Path | None = None,
    base_diameter_mm: float | None = None,
    base_height_mm: float | None = None,
    strength_pass: bool = False,
    min_wall_mm: float | None = None,
    target_height_mm: float | None = None,
    parts_root: str | Path | None = None,
    part_meshes: list[tuple[str, np.ndarray, np.ndarray]] | None = None,
    include_head: bool = True,
) -> BuildReport:
    """Evaluate a character, fuse body + head + equipped parts + optional pedestal
    into a single manifold solid via Manifold CSG, and write a binary STL."""
    report, effective = evaluate_character(character, library)
    report.raise_if_errors()

    comp_rec = library.couplings.find_kind("composition_order")
    field_order = (
        list(comp_rec.params["field_order"])
        if comp_rec and "field_order" in comp_rec.params
        else list(DEFAULT_FIELD_ORDER)
    )
    reg_rec = library.couplings.find_kind("regional_tissue")
    if reg_rec and "profiles" in reg_rec.params:
        prof_name = reg_rec.params.get("default_profile", "lifter")
        tissue_profile = {k: float(v) for k, v in reg_rec.params["profiles"][prof_name].items()}
    else:
        tissue_profile = DEFAULT_TISSUE_PROFILE
    wrap_rec = library.couplings.find_kind("tissue_wrap")
    wrap_floor = float(wrap_rec.params.get("floor_ratio", 0.40)) if wrap_rec else 0.40

    base_id = BaseRegistry.resolve(character.base.get("body", ""))
    base = library.bases.load(base_id)
    body_res = compose_body_fields(
        base,
        effective.sliders,
        effective.derived,
        library.sliders,
        WORKSPACE_ROOT,
        field_order=field_order,
        tissue_profile=tissue_profile,
        wrap_floor_ratio=wrap_floor,
        belly_variant=belly_variant,
        instance_loader=load_instance,
    )
    positions = body_res.positions
    instance_warnings = list(body_res.warnings)

    head_id_raw = character.base.get("head", "") if include_head else ""
    head_base = None
    head_res = None
    preset_head_warnings: list[str] = []
    if head_id_raw:
        loaded_head = library.bases.load(head_id_raw)
        if loaded_head.is_multi_mesh:
            head_base = loaded_head
            head_vals, preset_head_warnings = _resolve_head_sliders(
                character, effective.sliders, library.sliders
            )
            head_res = compose_head_fields(
                head_base, head_vals, library.sliders, WORKSPACE_ROOT
            )

    applied = sorted(set(body_res.applied) | set(head_res.applied if head_res else ()))
    unapplied = sorted(set(body_res.unapplied) | set(head_res.unapplied if head_res else ()))

    nonfinite_vertices = int((~np.isfinite(positions).all(axis=1)).sum())
    if head_res is not None:
        for hpos in head_res.meshes.values():
            nonfinite_vertices += int((~np.isfinite(hpos).all(axis=1)).sum())
    if nonfinite_vertices:
        raise GeometryError(
            f"STL export of character {character.id!r} on base {base.id!r}: "
            f"{nonfinite_vertices} vertices contain NaN or infinity"
        )

    body_rest_m = get_rest_mesh_metrics(base.positions, base.triangles)
    dots = np.einsum(
        "ij,ij->i",
        body_rest_m["normals"],
        face_normals(positions, base.triangles),
    )
    body_dots = dots[base.body_face_mask]
    flips_body = int((body_dots < 0).sum())
    flips_head = head_res.flips_surface if head_res is not None else 0
    flips_all = int((dots < 0).sum()) + (head_res.flips_all if head_res is not None else 0)
    body_tris = base.triangles[base.body_face_mask]
    body_volume_m3 = (
        signed_volume(export_positions(positions), body_tris)
        if len(body_tris) else None
    )

    head_print_meshes: dict[str, tuple[np.ndarray, np.ndarray, str]] | None = None
    head_mount = None
    if head_res is not None and head_base is not None:
        head_print_meshes = {
            mname: (head_res.meshes[mname], mp.triangles, mp.role)
            for mname, mp in head_base.meshes.items()
        }
        head_mount = head_base.neck_mount

    resolved_parts = _load_equipped_part_meshes(
        character, parts_root=parts_root, extra_part_meshes=part_meshes
    )

    stl_res = build_print_stl(
        base=base,
        body_positions=positions,
        out_path=out_path,
        profile=profile,
        species_preset=character.species_preset,
        head_meshes=head_print_meshes,
        head_mount=head_mount,
        part_meshes=resolved_parts or None,
        include_base=include_base,
        separate_base=separate_base,
        base_out_path=base_out_path,
        base_diameter_mm=base_diameter_mm,
        base_height_mm=base_height_mm,
        strength_pass=strength_pass,
        min_wall_mm=min_wall_mm,
        target_height_mm=target_height_mm,
        strict=strict,
    )

    warnings = (
        _merge_warnings(report, effective)
        + instance_warnings
        + preset_head_warnings
        + stl_res.warnings
    )
    return BuildReport(
        character_id=character.id,
        base_id=base.id,
        head_base_id=head_base.id if head_base is not None else None,
        field_order=field_order,
        effective_sliders=dict(effective.sliders),
        derived=dict(effective.derived),
        warnings=warnings,
        applied=applied,
        unapplied=unapplied,
        flips_body=flips_body,
        flips_head=flips_head if head_base is not None else None,
        flips_all=flips_all,
        body_volume_m3=body_volume_m3,
        nonfinite_vertices=nonfinite_vertices,
        export_format="stl",
        print_profile=stl_res.profile,
        stl_path=stl_res.stl_path,
        base_stl_path=stl_res.base_stl_path,
        print_qa=stl_res.qa,
        qa=stl_res.qa,
    )
