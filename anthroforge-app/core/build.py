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
import time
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
from .errors import EXPORT_VALIDATION, LICENCE_TIER, GeometryError, LicenceError, ProvenanceError
from .expressions import evaluate_expressions
from .fur import FurLibrary
from .fur_cards import generate_fur_cards
from .geometry import (
    _triangle_cross,
    build_gltf_material_spec,
    compute_vertex_normals,
    DEFAULT_FIELD_ORDER,
    DEFAULT_TISSUE_PROFILE,
    RESIDUE_EPS_M,
    InstanceField,
    _cross3,
    _gather_csr,
    _get_repair_topo,
    build_plan_lower_body,
    build_head_morph_targets,
    classify_body_slider_stage,
    compose_body_fields,
    compose_head_fields,
    count_flips,
    export_head_positions,
    export_positions,
    face_normals,
    face_normals_and_degeneracy,
    get_rest_mesh_metrics,
    load_head_instance,
    load_instance,
    signed_volume,
    write_glb,
)
from .markings import bake_character_surface_maps, generate_eye_texture_png
from .materials import MaterialRegistry, is_hex_color, srgb_hex_to_linear
from .plans import PlanRegistry
from .print_stl import build_print_stl, load_glb_meshes
from .rig import (
    CONTRACT_BONES,
    RIG_PARENTS,
    RigSpec,
    assemble_part_primitives,
    build_fur_layer_mesh,
    build_socketed_part_mesh,
    clean_nondegenerate_triangles,
    compute_rig_layout,
    compute_host_limb_trim_mask,
    compute_seam_unified_weights,
    frame1_delta_to_gltf_yup,
    frame1_to_gltf_yup,
    is_adult_part,
    reseat_joints,
    trim_body_for_anthro_head,
)
from .sliders import (
    ClampWarning,
    CouplingRegistry,
    ProvenanceSummary,
    SliderRegistry,
    is_attributed_licence,
    resolve_slider_provenance,
)
from .vocabulary import translate_record

@dataclass(frozen=True)
class TranslationWarning:
    """One web-to-Core vocabulary translation warning."""

    message: str
    kind: str = "translation"


SUPPORTED_EXPORT_FORMATS = frozenset({"glb", "stl"})

APP_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = APP_ROOT.parent
DEFAULT_LIBRARY = APP_ROOT / "library"
V2_PARTS_ROOT = WORKSPACE_ROOT / "anthroforge-v2"
QA_GAUNTLET = WORKSPACE_ROOT / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py"
_QA_VALIDATOR_LOCK = threading.Lock()
_HEAD_UNIT_MORPH_LOCK = threading.Lock()
_HEAD_UNIT_MORPH_CACHE: dict[tuple[str, str], dict[str, np.ndarray]] = {}
_HEAD_MORPH_PRUNE_EPS = 1e-6


def _cached_head_unit_morph_deltas(
    head_base: BasePackage,
    sid: str,
    slider_registry: SliderRegistry,
    workspace_root: Path,
) -> dict[str, np.ndarray]:
    """Return cached per-mesh glTF float32 deltas for one head slider at unit weight (+1.0)."""
    ckey = (head_base.id, sid)
    with _HEAD_UNIT_MORPH_LOCK:
        cached = _HEAD_UNIT_MORPH_CACHE.get(ckey)
    if cached is not None:
        return cached

    rec = slider_registry.find(sid)
    inst = (rec.instances or {}).get(head_base.id) if rec else None
    if inst is None:
        return {}
    hfld = load_head_instance(sid, inst, head_base, workspace_root)
    unit_res = compose_head_fields(
        head_base, {sid: hfld.unit_scale}, slider_registry, workspace_root
    )
    per_mesh: dict[str, np.ndarray] = {}
    for mname, def_pos in unit_res.meshes.items():
        d_zup = def_pos - head_base.meshes[mname].positions
        if float(np.max(np.abs(d_zup))) <= _HEAD_MORPH_PRUNE_EPS:
            continue
        d_gltf = export_head_positions(d_zup)
        d_clean = np.where(np.abs(d_gltf) <= RESIDUE_EPS_M, 0.0, d_gltf)
        d_f32 = np.ascontiguousarray(d_clean, dtype=np.float32)
        if float(np.max(np.abs(d_f32))) <= _HEAD_MORPH_PRUNE_EPS:
            continue
        d_f32.setflags(write=False)
        per_mesh[mname] = d_f32

    with _HEAD_UNIT_MORPH_LOCK:
        if len(_HEAD_UNIT_MORPH_CACHE) >= 128:
            _HEAD_UNIT_MORPH_CACHE.clear()
        _HEAD_UNIT_MORPH_CACHE[ckey] = per_mesh
    return per_mesh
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
    sliders_sig: dict[str, tuple[int, int]]
    sliders: SliderRegistry
    couplings_sig: dict[str, tuple[int, int]]
    couplings: CouplingRegistry
    bases_sig: dict[str, tuple[int, int]]
    bases: BaseRegistry
    materials_sig: dict[str, tuple[int, int]] | None
    materials: MaterialRegistry | None
    fur_sig: dict[str, tuple[int, int]] | None
    fur: FurLibrary | None
    sliders_dir_str: str
    couplings_dir_str: str
    bases_dir_str: str
    materials_dir_str: str
    fur_dir_str: str
    library: Library


_LIBRARY_CACHE_LOCK = threading.RLock()
_LIBRARY_CACHE: dict[str, _CachedLibraryEntry] = {}
_SURFACE_MAP_CACHE: dict[tuple, Any] = {}
_LIBRARY_PATH_CACHE: dict[str, str] = {}
_SKIN_WEIGHTS_CACHE: dict[tuple[int, float, float], tuple[RigSpec, dict[str, Any], np.ndarray, np.ndarray]] = {}
_SUBMESH_TOPO_CACHE: dict[
    tuple[int, int, str], tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]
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
    export_scale: float = 1.0,
) -> tuple[RigSpec, dict[str, Any], np.ndarray, np.ndarray]:
    scale_f = float(export_scale)
    key = (id(base_positions), round(float(z_floor), 6), round(scale_f, 6))
    with _LIBRARY_CACHE_LOCK:
        cached = _SKIN_WEIGHTS_CACHE.get(key)
        if cached is not None:
            return cached
    rig = RigSpec.canonical(height_scale=scale_f, y_offset=z_floor * scale_f)
    base_yup = (
        export_positions(base_positions) * scale_f
        if scale_f != 1.0
        else export_positions(base_positions)
    )
    joints_0, weights_0 = compute_seam_unified_weights(base_yup, rig)
    skin_dict = rig.to_skin_dict(joints_0, weights_0)
    entry = (rig, skin_dict, joints_0, weights_0)
    with _LIBRARY_CACHE_LOCK:
        if len(_SKIN_WEIGHTS_CACHE) > 32:
            _SKIN_WEIGHTS_CACHE.clear()
        _SKIN_WEIGHTS_CACHE[key] = entry
    return entry


def _json_folder_signature(folder: str | Path) -> dict[str, tuple[int, int]] | None:
    """Return {name: (st_mtime_ns, st_size)} mapping for *.json files in folder."""
    try:
        with os.scandir(folder) as it:
            sig: dict[str, tuple[int, int]] = {}
            for entry in it:
                name = entry.name
                if name.endswith(".json"):
                    st = entry.stat(follow_symlinks=False)
                    sig[name] = (st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    return sig


@dataclass
class Library:
    """The registries a build needs, loaded from one library.

    ``plans`` is strictly lazy (zero file opens on construction) so default
    ``plan.biped`` builds never pay extra I/O.
    """

    sliders: SliderRegistry
    couplings: CouplingRegistry
    bases: BaseRegistry
    plans: PlanRegistry = field(default_factory=lambda: PlanRegistry(DEFAULT_LIBRARY / "plans"))
    anatomy: AnatomyLibrary = field(default_factory=AnatomyLibrary)
    materials: MaterialRegistry | None = None
    fur: FurLibrary | None = None

    @staticmethod
    def _part_folders_for(library: Path) -> list[Path]:
        part_folders: list[Path] = []
        if (library / "parts").is_dir():
            part_folders.append(library / "parts")
        if (library / "intake").is_dir():
            part_folders.append(library / "intake")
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
            plans=PlanRegistry(library / "plans"),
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
        raw_key = str(library)

        with _LIBRARY_CACHE_LOCK:
            cache_key = _LIBRARY_PATH_CACHE.get(raw_key)
            if cache_key is None:
                cache_key = str(Path(library).resolve())
                if len(_LIBRARY_PATH_CACHE) >= 64:
                    _LIBRARY_PATH_CACHE.clear()
                _LIBRARY_PATH_CACHE[raw_key] = cache_key

            entry = _LIBRARY_CACHE.get(cache_key)
            if entry is not None:
                sliders_dir_s = entry.sliders_dir_str
                couplings_dir_s = entry.couplings_dir_str
                bases_dir_s = entry.bases_dir_str
                materials_dir_s = entry.materials_dir_str
                fur_dir_s = entry.fur_dir_str
            else:
                sliders_dir_s = os.path.join(cache_key, "sliders")
                couplings_dir_s = os.path.join(cache_key, "couplings")
                bases_dir_s = os.path.join(cache_key, "bases")
                materials_dir_s = os.path.join(cache_key, "materials")
                fur_dir_s = os.path.join(cache_key, "fur")

            sliders_sig = _json_folder_signature(sliders_dir_s)
            couplings_sig = _json_folder_signature(couplings_dir_s)
            bases_sig = _json_folder_signature(bases_dir_s)
            materials_sig = _json_folder_signature(materials_dir_s)
            fur_sig = _json_folder_signature(fur_dir_s)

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

            sliders_dir = Path(sliders_dir_s)
            couplings_dir = Path(couplings_dir_s)
            bases_dir = Path(bases_dir_s)
            materials_dir = Path(materials_dir_s)
            fur_dir = Path(fur_dir_s)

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
                materials = (
                    MaterialRegistry.from_folder(materials_dir)
                    if materials_dir.is_dir()
                    else None
                )
            if entry is not None and entry.fur_sig == fur_sig:
                fur = entry.fur
            else:
                fur = FurLibrary(fur_dir) if fur_dir.is_dir() else None
            # Re-stat after loading if any signature was None (impossible if load succeeded,
            # but keeps types crisp).
            sliders_sig = sliders_sig if sliders_sig is not None else (_json_folder_signature(sliders_dir_s) or {})
            couplings_sig = couplings_sig if couplings_sig is not None else (_json_folder_signature(couplings_dir_s) or {})
            bases_sig = bases_sig if bases_sig is not None else (_json_folder_signature(bases_dir_s) or {})

            part_folders = cls._part_folders_for(Path(cache_key))
            anatomy = (
                AnatomyLibrary.from_folders_cached(part_folders, require_mesh_files=True)
                if part_folders
                else AnatomyLibrary()
            )
            lib = cls(
                sliders=sliders,
                couplings=couplings,
                bases=bases,
                plans=PlanRegistry(lib_path / "plans"),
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
                sliders_dir_str=sliders_dir_s,
                couplings_dir_str=couplings_dir_s,
                bases_dir_str=bases_dir_s,
                materials_dir_str=materials_dir_s,
                fur_dir_str=fur_dir_s,
                library=lib,
            )
            return lib

    @classmethod
    def clear_cache(cls) -> None:
        """Clear the shared Library cache (primarily for tests)."""
        with _LIBRARY_CACHE_LOCK:
            _LIBRARY_CACHE.clear()
            _SURFACE_MAP_CACHE.clear()
            _LIBRARY_PATH_CACHE.clear()
            _SUBMESH_TOPO_CACHE.clear()
            _SKIN_WEIGHTS_CACHE.clear()
            _MORPH_DELTA_YUP_CACHE.clear()
            _MORPH_SLICE_CACHE.clear()


@dataclass
class BuildReport:
    """Everything a build established, in one inspectable object."""

    character_id: str
    base_id: str
    effective_sliders: dict[str, float]
    body_plan: str = "plan.biped"
    leg_style: str = "plantigrade"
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
    export_scale: float = 1.0
    fur_profile: str | None = None
    parts_assembled: list[str] = field(default_factory=list)
    parts_excluded: list[str] = field(default_factory=list)
    skinned: bool = False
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
    identity: dict = field(default_factory=dict)
    export_profile: str = "glb"
    export_report: dict | None = None                   # rank & export gate verdict
    fur_report: dict | None = None                      # fur card/shell budget summary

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


def normalize_character(character: Character) -> tuple[Character, list[str]]:
    """Translate a web-vocabulary character into canonical Core form.

    Already-canonical characters pass through with identical values and
    zero warnings. The input ``character`` is never mutated.
    """
    translated, warnings = translate_record(character.to_dict())
    return Character.from_dict(translated), warnings


def validate_export_format(
    export_format: str | None = "glb",
    out_path: str | Path | None = None,
    *,
    profile: str = "glb",
) -> str:
    """Validate and normalize an export format before any file is written."""
    allowed = SUPPORTED_EXPORT_FORMATS | ({"vrm"} if profile == "vrm" else set())
    if export_format is None:
        normalized = "glb"
    elif isinstance(export_format, str) and export_format.strip():
        normalized = export_format.strip().lower().lstrip(".")
    else:
        raise ValueError("export format must be a non-empty string")
    if normalized not in allowed:
        supported = ", ".join(sorted(allowed))
        raise ValueError(
            f"unsupported export format {export_format!r} (supported: {supported})"
        )
    if out_path is not None:
        suffix = Path(out_path).suffix.lower().lstrip(".")
        if suffix and suffix not in allowed:
            supported = ", ".join(sorted(allowed))
            raise ValueError(
                f"unsupported export file extension '.{suffix}' for {str(out_path)!r} "
                f"(supported: {supported})"
            )
    return normalized


def _character_body_plan(character: Character, body_plan: str | None = None) -> str:
    if body_plan is not None:
        return body_plan
    ident = character.identity or {}
    if isinstance(ident.get("body_plan"), str) and ident["body_plan"].strip():
        return ident["body_plan"].strip()
    return "plan.biped"


def _character_adult_enabled(
    character: Character, adult_content_enabled: bool | None = None
) -> bool:
    if adult_content_enabled is not None:
        return bool(adult_content_enabled)
    raw = (character.identity or {}).get("adult_content_enabled", False)
    return raw if isinstance(raw, bool) else False


def evaluate_character(
    character: Character,
    library: Library,
    *,
    adult_content_enabled: bool | None = None,
    body_plan: str | None = None,
    strict_parts: bool = True,
    anatomy_library: AnatomyLibrary | None = None,
):
    """Vector + anatomy validation half of the pipeline: translate web vocabulary + validate + couple.
    Returns (ValidationReport, EffectiveVector)."""
    normalized, translation_warnings = normalize_character(character)
    resolved_plan = _character_body_plan(normalized, body_plan)
    resolved_adult = _character_adult_enabled(normalized, adult_content_enabled)
    report = normalized.validate(
        library.sliders,
        anatomy_library=anatomy_library if anatomy_library is not None else library.anatomy,
        body_plan=resolved_plan,
        adult_content_enabled=resolved_adult,
        strict_parts=strict_parts,
        materials=library.materials,
        fur=library.fur,
    )
    report.identity = dict(normalized.identity)
    if translation_warnings:
        report.warnings.extend(TranslationWarning(message=msg) for msg in translation_warnings)
    effective = normalized.effective_sliders(library.sliders, library.couplings)
    return report, effective


def _merge_warnings(report, effective) -> list[str]:
    """Merge validation, translation, and coupling clamp/advisory warning messages, deduplicated in order."""
    return list(
        dict.fromkeys(
            w.message if hasattr(w, "message") else str(w)
            for w in (*report.warnings, *effective.warnings)
        )
    )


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
    strict_character: bool = False,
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
        kwargs: dict[str, Any] = {"role": role}
        if reference is not None:
            kwargs["reference"] = reference
        if strict_character:
            kwargs["strict_character"] = True
        data = validator.validate(str(glb_path), **kwargs)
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
        "primitives_with_texcoord0": data.get("primitives_with_texcoord0"),
        "primitives_with_nonzero_texcoord0": data.get("primitives_with_nonzero_texcoord0"),
        "texcoord0_present": data.get("texcoord0_present"),
        "texcoord0_nonzero": data.get("texcoord0_nonzero"),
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
            cand = _SUBMESH_TOPO_CACHE.get(key)
            if cand is not None and cand[0] is triangles and cand[1] is uv_triangles:
                cached = cand
    if cached is not None:
        _, _, sub_tris, sub_uv_tris, used_verts = cached
    else:
        sub_tris_global = triangles[face_mask]
        sub_uv_tris = np.ascontiguousarray(uv_triangles[face_mask])
        n_verts = len(positions)
        used = np.zeros(n_verts, dtype=bool)
        used[sub_tris_global] = True
        if used.all():
            used_verts = np.arange(n_verts, dtype=np.int64)
            sub_tris = np.ascontiguousarray(sub_tris_global)
        else:
            used_verts = np.flatnonzero(used)
            remap = np.empty(n_verts, dtype=np.int64)
            remap[used_verts] = np.arange(len(used_verts), dtype=np.int64)
            sub_tris = np.ascontiguousarray(remap[sub_tris_global])
        if can_cache:
            sub_tris.setflags(write=False)
            sub_uv_tris.setflags(write=False)
            used_verts.setflags(write=False)
            with _LIBRARY_CACHE_LOCK:
                if len(_SUBMESH_TOPO_CACHE) >= 64:
                    _SUBMESH_TOPO_CACHE.pop(next(iter(_SUBMESH_TOPO_CACHE)))
                _SUBMESH_TOPO_CACHE[key] = (triangles, uv_triangles, sub_tris, sub_uv_tris, used_verts)
    sub_pos = positions[used_verts]
    sub_nrm = normals[used_verts]
    return sub_pos, sub_nrm, sub_tris, sub_uv_tris, used_verts


_HEAD_EYE_SUBMESHES = frozenset({
    "Eyeball_L", "Eyeball_R", "Iris_L", "Iris_R", "Pupil_L", "Pupil_R",
})
_HEAD_TEETH_SUBMESHES = frozenset({"TeethUpper", "TeethLower"})
_HEAD_TONGUE_SUBMESHES = frozenset({"Tongue", "Throat"})
_HEAD_NOSE_SUBMESHES = frozenset({"NoseLeather"})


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
    body_face_mask_override: np.ndarray | None = None,
    head_mesh_names: Iterable[str] | None = None,
    skip_hm08_head_helpers: bool = False,
    host_trim_mask: np.ndarray | None = None,
) -> tuple[list[dict], list[dict], list[str], list[str], int, dict[str, int]]:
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

    smap_key = (
        base.id,
        id(library.materials),
        id(library.fur),
        texture_size,
        json.dumps(character.materials or {}, sort_keys=True, separators=(",", ":")),
        json.dumps(character.fur or {}, sort_keys=True, separators=(",", ":")),
    )
    with _LIBRARY_CACHE_LOCK:
        baked = _SURFACE_MAP_CACHE.get(smap_key)
    if baked is None:
        baked = bake_character_surface_maps(
            base,
            character.materials,
            character.fur,
            library.materials,
            library.fur,
            size=texture_size,
        )
        with _LIBRARY_CACHE_LOCK:
            if len(_SURFACE_MAP_CACHE) >= 32:
                _SURFACE_MAP_CACHE.clear()
            _SURFACE_MAP_CACHE[smap_key] = baked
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
    if is_hex_color(baked.base_color_srgb_hex):
        r_lin, g_lin, b_lin = srgb_hex_to_linear(baked.base_color_srgb_hex)
        skin_spec["_resolved_base_color_factor"] = [float(r_lin), float(g_lin), float(b_lin), 1.0]

    primitives: list[dict] = []
    materials_out: list[dict] = [skin_spec]
    material_ids: list[str] = [skin_rec.id]
    embedded_tex_count = 3  # baseColor + metallicRoughness + normal on body skin
    prim_positions = pos_yup if pos_yup is not None else positions
    eye_idx: int | None = None
    teeth_idx: int | None = None
    mouth_idx: int | None = None
    nose_idx: int | None = None

    if "body" in base.face_group_names or body_face_mask_override is not None:
        if body_face_mask_override is not None:
            body_mask = body_face_mask_override
            body_cache_tag: str | None = None
        else:
            body_mask = base.face_group_mask("body")
            body_cache_tag = "body"
        if host_trim_mask is not None:
            body_mask = body_mask & host_trim_mask
            body_cache_tag = None
        b_pos, b_nrm, b_tris, b_uv_tris, b_used = _extract_group_submesh(
            prim_positions, canonical_normals, export_triangles, export_uv_triangles, body_mask,
            cache_tag=body_cache_tag,
        )
        primitives.append(
            {
                "positions": b_pos,
                "normals": b_nrm,
                "triangles": b_tris,
                "uvs": base.uvs,
                "uv_triangles": b_uv_tris,
                "vertex_map": b_used,
                "material": 0,
                **_slice_prim_extras(b_used),
            }
        )

        # Eyes primitive (helper-l-eye + helper-r-eye)
        if not skip_hm08_head_helpers and "helper-l-eye" in base.face_group_names and "helper-r-eye" in base.face_group_names:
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
                        "vertex_map": e_used,
                        "material": eye_idx,
                        **_slice_prim_extras(e_used),
                    }
                )

        # Teeth primitive (helper-upper-teeth + helper-lower-teeth)
        if (
            not skip_hm08_head_helpers
            and "helper-upper-teeth" in base.face_group_names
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
                        "vertex_map": t_used,
                        "material": teeth_idx,
                        **_slice_prim_extras(t_used),
                    }
                )

        # Mouth / tongue primitive (helper-tongue)
        if not skip_hm08_head_helpers and "helper-tongue" in base.face_group_names:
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
                        "vertex_map": m_used,
                        "material": mouth_idx,
                        **_slice_prim_extras(m_used),
                    }
                )
    else:
        if host_trim_mask is not None:
            b_pos, b_nrm, b_tris, b_uv_tris, b_used = _extract_group_submesh(
                prim_positions, canonical_normals, export_triangles, export_uv_triangles, host_trim_mask,
                cache_tag=None,
            )
            primitives.append(
                {
                    "positions": b_pos,
                    "normals": b_nrm,
                    "triangles": b_tris,
                    "uvs": base.uvs,
                    "uv_triangles": b_uv_tris,
                    "vertex_map": b_used,
                    "material": 0,
                    **_slice_prim_extras(b_used),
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

    head_material_map: dict[str, int] = {}
    if head_mesh_names is not None:
        h_names = list(head_mesh_names)
        if any(n in _HEAD_EYE_SUBMESHES for n in h_names):
            if eye_idx is None:
                eye_cfg = slots_cfg.get("eyes") or {}
                eye_mat_id = str(eye_cfg.get("material") or "eye")
                eye_rec = library.materials.get(eye_mat_id)
                iris_hex = eye_cfg.get("iris_base") or eye_cfg.get("base") or eye_rec.default_base_color_hex()
                pupil = str(eye_cfg.get("pupil") or "round")
                eye_png = generate_eye_texture_png(
                    iris_hex=iris_hex,
                    pupil=pupil,
                    uv_center=(0.5, 0.5),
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
        if any(n in _HEAD_TEETH_SUBMESHES for n in h_names):
            if teeth_idx is None:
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
        if any(n in _HEAD_TONGUE_SUBMESHES for n in h_names):
            if mouth_idx is None:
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
        if any(n in _HEAD_NOSE_SUBMESHES for n in h_names):
            if nose_idx is None:
                nose_cfg = slots_cfg.get("nose") or slots_cfg.get("nose_leather") or {}
                nose_mat_id = str(nose_cfg.get("material") or "nose_leather")
                nose_rec = library.materials.get(nose_mat_id)
                nose_spec = build_gltf_material_spec(
                    nose_rec,
                    name=nose_rec.id,
                    base_color_hex=nose_cfg.get("base"),
                    roughness=nose_cfg.get("roughness"),
                    coat_weight=nose_cfg.get("coat_weight"),
                )
                nose_idx = len(materials_out)
                materials_out.append(nose_spec)
                material_ids.append(nose_rec.id)

        for mname in h_names:
            if mname in _HEAD_EYE_SUBMESHES and eye_idx is not None:
                head_material_map[mname] = eye_idx
            elif mname in _HEAD_TEETH_SUBMESHES and teeth_idx is not None:
                head_material_map[mname] = teeth_idx
            elif mname in _HEAD_TONGUE_SUBMESHES and mouth_idx is not None:
                head_material_map[mname] = mouth_idx
            elif mname in _HEAD_NOSE_SUBMESHES and nose_idx is not None:
                head_material_map[mname] = nose_idx
            else:
                head_material_map[mname] = 0

    return primitives, materials_out, material_ids, baked.layer_ids, embedded_tex_count, head_material_map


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


def _resolve_export_scale(character: Character) -> float:
    """Extract validated uniform export scale from ``character.species_preset``."""
    sp = character.species_preset
    if isinstance(sp, dict):
        if sp.get("export_scale") is not None:
            raw_scale = sp["export_scale"]
            if isinstance(raw_scale, bool):
                raise GeometryError(
                    f"character {character.id!r}: invalid export_scale {raw_scale!r}"
                )
            try:
                scale = float(raw_scale)
            except (TypeError, ValueError) as exc:
                raise GeometryError(
                    f"character {character.id!r}: invalid export_scale {raw_scale!r}"
                ) from exc
            if not np.isfinite(scale) or scale <= 0.0:
                raise GeometryError(
                    f"character {character.id!r}: export_scale must be finite and > 0, got {scale!r}"
                )
            return scale
        raw_h = sp.get("height_cm")
        if (
            isinstance(raw_h, (int, float))
            and not isinstance(raw_h, bool)
            and np.isfinite(raw_h)
            and raw_h > 0
        ):
            return float(raw_h) / 175.0
    return 1.0


def _check_clean_redistribution_provenance(
    applied_sliders: list[str],
    effective_sliders: dict[str, float],
    slider_registry: SliderRegistry,
) -> None:
    """Block study-only deformation fields when exporting for clean external redistribution."""
    blocked: list[str] = []
    for sid in applied_sliders:
        rec = slider_registry.find(sid)
        if rec is None:
            continue
        tier = (rec.licence_tier or "").lower()
        if "study-only" in tier:
            blocked.append(f"{sid} ({rec.licence_tier})")
    if blocked:
        raise ProvenanceError(
            "clean external redistribution export blocked: active deformation "
            f"slider(s) carry study-only provenance: {', '.join(blocked)}"
        )
def provenance_tier(provenance: dict[str, Any] | None) -> str:
    """Classify a slider record's provenance dict into a canonical tier:
    ``'study-only'``, ``'reference-only'``, ``'build'``, or ``'unknown'``."""
    if not isinstance(provenance, dict):
        return "unknown"
    raw = str(
        provenance.get("tier")
        or provenance.get("licence_tier")
        or provenance.get("licence")
        or ""
    ).lower()
    if "study" in raw:
        return "study-only"
    if "reference" in raw:
        return "reference-only"
    if "build" in raw:
        return "build"
    return "unknown"


def evaluate_provenance_summary(
    slider_registry: SliderRegistry,
    active_sliders: dict[str, float],
) -> dict[str, Any]:
    """Summarize provenance tiers across active sliders (|value| >= 1e-12) and
    refuse clean stamps whenever any ``study-only`` slider participates."""
    study_only: list[str] = []
    reference_only: list[str] = []
    build_tier: list[str] = []
    unknown_tier: list[str] = []
    for sid in sorted(active_sliders):
        if abs(float(active_sliders[sid])) < 1e-12:
            continue
        rec = slider_registry.find(sid)
        tier = provenance_tier(rec.provenance if rec else None)
        if tier == "study-only":
            study_only.append(sid)
        elif tier == "reference-only":
            reference_only.append(sid)
        elif tier == "build":
            build_tier.append(sid)
        else:
            unknown_tier.append(sid)
    clean_eligible = len(study_only) == 0 and len(reference_only) == 0
    return {
        "clean_stamp_eligible": clean_eligible,
        "study_only_sliders": study_only,
        "reference_only_sliders": reference_only,
        "build_sliders": build_tier,
        "unknown_sliders": unknown_tier,
    }


def _collect_base_morph_targets(
    base: BasePackage,
    library: Library,
    *,
    workspace_root: Path = WORKSPACE_ROOT,
    belly_variant: str | None = None,
) -> tuple[list[tuple[str, np.ndarray]], dict[str, dict[str, Any]]]:
    """Collect named morph target delta arrays for every slider instanced on ``base``.

    Gravity-coupled sliders export separate ``<sid>__linear`` and ``<sid>__sag``
    targets (plus ``<sid>__seg_<i>`` for any hyper segments). Linear sliders
    export a single ``<sid>`` target.
    """
    targets: list[tuple[str, np.ndarray]] = []
    spec_map: dict[str, dict[str, Any]] = {}
    for sid in library.sliders.ids():
        if sid.startswith("head."):
            continue
        rec = library.sliders.get(sid)
        inst = (rec.instances or {}).get(base.id)
        if inst is None:
            continue
        variant = belly_variant if sid == "body.belly.protrusion" else None
        fld = load_instance(
            sid, inst, base.id, base.n_verts, workspace_root,
            variant=variant, source_verts=base.source_n_verts,
        )
        if fld.has_sag and fld.sag is not None:
            lin_name = f"{sid}__linear"
            sag_name = f"{sid}__sag"
            targets.append((lin_name, fld.linear))
            targets.append((sag_name, fld.sag))
            seg_entries: list[dict[str, Any]] = []
            for idx_seg, (s0, s1, sdelta) in enumerate(fld.segments):
                seg_name = f"{sid}__seg_{idx_seg}"
                targets.append((seg_name, sdelta))
                seg_entries.append({"from": s0, "to": s1, "target": seg_name})
            spec_map[sid] = {
                "kind": "gravity_coupled",
                "linear_target": lin_name,
                "sag_target": sag_name,
                "gamma": fld.gamma,
                "max_value": fld.max_value,
                "segments": seg_entries,
            }
        else:
            targets.append((sid, fld.linear))
            seg_entries = []
            for idx_seg, (s0, s1, sdelta) in enumerate(fld.segments):
                seg_name = f"{sid}__seg_{idx_seg}"
                targets.append((seg_name, sdelta))
                seg_entries.append({"from": s0, "to": s1, "target": seg_name})
            spec_map[sid] = {
                "kind": "linear",
                "target": sid,
                "max_value": fld.max_value,
                "segments": seg_entries,
            }
    return targets, spec_map


def _morph_weights_for_effective(
    targets: list[tuple[str, np.ndarray]],
    spec_map: dict[str, dict[str, Any]],
    effective_sliders: dict[str, float],
) -> list[float]:
    weight_by_name: dict[str, float] = {}
    for sid, spec in spec_map.items():
        raw_w = float(effective_sliders.get(sid, 0.0))
        max_v = float(spec.get("max_value") or 1.0)
        w = min(raw_w, max_v)
        if spec["kind"] == "gravity_coupled":
            w_base = min(w, 1.0)
            weight_by_name[spec["linear_target"]] = w_base
            weight_by_name[spec["sag_target"]] = (
                (w_base ** float(spec.get("gamma", 2.0))) if w_base > 0.0 else 0.0
            )
        else:
            w_base = min(w, 1.0) if spec.get("segments") else w
            weight_by_name[spec["target"]] = w_base
        for seg in spec.get("segments", ()):
            s0, s1 = float(seg["from"]), float(seg["to"])
            t = min(1.0, max(0.0, (w - s0) / (s1 - s0))) if w > s0 else 0.0
            weight_by_name[seg["target"]] = t
    return [float(weight_by_name.get(name, 0.0)) for name, _ in targets]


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
    export_format: str = "glb",
    belly_variant: str | None = None,
    strict: bool = True,
    allow_broken: bool = False,
    allow_study_tier: bool = False,
    run_qa: bool = True,
    adult_content_enabled: bool | None = None,
    body_plan: str | None = None,
    strict_parts: bool = True,
    texture_size: int | None = None,
    include_anatomy_layers: bool = False,
    include_skin: bool = True,
    clean_export: bool = False,
    include_morph_targets: bool = False,
    include_morphs: bool | None = None,
    profile: str = "glb",
    fur_platform: str = "desktop_glb",
    fur_tier: str | None = None,
) -> BuildReport:
    """Evaluate a character onto its body and head bases, assemble parts/fur/materials/rig,
    and export a self-contained scaled, 36-bone skinned PBR GLB (or Social-VR/VRM package).

    Raises ValueError when the export format/extension or profile is unsupported;
    ValidationError (via the report) when the character names sliders,
    materials, fur profiles, or anatomy parts that fail validation;
    ProvenanceError / LicenceError when clean export encounters restricted licence tiers;
    GeometryError when an instance is malformed or (with ``strict``)
    when the fold/collapse/QA gate fails.

    Fail-closed defaults (APP_BLUEPRINT §11.0, §13):
    - ``strict=True`` blocks GLB creation whenever any face flips, collapses,
      or produces a non-positive body volume. Pass ``allow_broken=True`` for
      diagnostic exports (stamps ``asset.extras.conformance = "broken"``).
    - ``allow_study_tier=False`` (or ``clean_export=True``) blocks GLB creation
      whenever any active morph carries a ``study`` or ``reference`` licence tier.
      Pass ``allow_study_tier=True`` to opt into internal study exports (stamps
      ``conformance = "study"`` and writes ``CREDITS.txt``).
    """
    if profile not in VALID_EXPORT_PROFILES:
        raise ValueError(
            f"Unknown export profile {profile!r}; expected one of {VALID_EXPORT_PROFILES}"
        )
    validate_export_format(export_format, out_path, profile=profile)
    normalized, _ = normalize_character(character)
    resolved_plan = _character_body_plan(normalized, body_plan)
    resolved_adult = _character_adult_enabled(normalized, adult_content_enabled)
    report, effective = evaluate_character(
        character,
        library,
        adult_content_enabled=resolved_adult,
        body_plan=resolved_plan,
        strict_parts=strict_parts,
    )
    report.raise_if_errors()
    character = normalized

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
    if prov.tier == "study" and (clean_export or not allow_study_tier):
        offending = ", ".join(prov.study_sliders)
        err_cls = ProvenanceError if clean_export else LicenceError
        raise err_cls(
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
        adult_content_enabled=resolved_adult,
        strict_unknown=strict_parts,
    )

    # Fail closed (ported from the pre-assembly guard): a selected part
    # that cannot be assembled must not be silently dropped from export.
    if strict_parts and character.parts:
        unassemblable = list(anat.unapplied_parts) + [
            {"slot": r["slot"], "part": r["part"]}
            for r in anat.resolved_parts
            if library.anatomy.get(r["part"]) is None
            or not library.anatomy.resolve_mesh_paths(r["part"], slot=r["slot"])
        ]
        if anat.errors or unassemblable:
            raise GeometryError(
                f"build of character {character.id!r}: selected anatomy "
                f"part(s) cannot be assembled ({unassemblable or anat.errors}); "
                "refusing to export an incomplete character"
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

    # 2. Layered Head & FACS Expression Composition + Part Re-Seating
    head_base = None
    head_res = None
    expr_res = None
    if loaded_head is not None and loaded_head.is_multi_mesh:
        head_base = loaded_head
        expr_res = evaluate_expressions(
            effective.sliders,
            head_vals,
            library.sliders,
            character.species_preset,
        )
        preset_head_warnings.extend(expr_res.warnings)
        head_res = compose_head_fields(
            head_base,
            head_vals,
            library.sliders,
            WORKSPACE_ROOT,
            expr_slider_values=expr_res.fine_sliders,
        )

    applied_set = set(body_res.applied) | set(head_res.applied if head_res else ())
    if expr_res is not None:
        applied_set.update(expr_res.active_masters.keys())
    applied = sorted(applied_set)
    unapplied = sorted(
        (set(body_res.unapplied) | set(head_res.unapplied if head_res else ())) - applied_set
    )

    # 2b. Provenance gate for clean external redistribution
    if clean_export:
        _check_clean_redistribution_provenance(applied, effective.sliders, library.sliders)

    # 2b. Modular Body-Plan Lower Body & Per-Plan Slider Instance Lookup
    # Default plan.biped takes the fast path with zero extra file opens.
    body_plan = character.body_plan
    leg_style = character.leg_style
    extra_plan_meshes: dict[str, tuple[np.ndarray, np.ndarray]] | None = None
    plan_applied: set[str] = set()
    plan_info: dict | None = None
    if body_plan != "plan.biped":
        library.plans.get(body_plan)
        plan_slider_vals: dict[str, float] = {}
        for sid, val in effective.sliders.items():
            rec = library.sliders.find(sid)
            if rec is not None and rec.plan_instance_for(body_plan) is not None:
                plan_slider_vals[sid] = float(val)
                plan_applied.add(sid)
        plan_info = build_plan_lower_body(body_plan, leg_style, plan_slider_vals)
        extra_plan_meshes = plan_info["meshes"]
        if plan_applied:
            applied = sorted(set(applied) | plan_applied)
            unapplied = [sid for sid in unapplied if sid not in plan_applied]

    # 3. Finite, Fold, & Degenerate-Face Gates (body + head)
    nonfinite_vertices = int((~np.isfinite(positions).all(axis=1)).sum())
    if head_res is not None and head_res.applied:
        for hpos in head_res.meshes.values():
            nonfinite_vertices += int((~np.isfinite(hpos).all(axis=1)).sum())
    if nonfinite_vertices:
        raise GeometryError(
            f"[{EXPORT_VALIDATION}] build of character {character.id!r} on base {base.id!r}: "
            f"{nonfinite_vertices} vertices contain NaN or infinity",
            code=EXPORT_VALIDATION,
            recovery="Check slider values and target instances for non-finite coordinates.",
        )
    deformed_normals, body_def_dmask, body_def_cross = face_normals_and_degeneracy(
        positions, base.triangles, return_cross=True
    )
    base_degenerate_faces = base.degenerate_faces
    degenerate_faces = int(body_def_dmask.sum())
    new_degenerate_faces = int((body_def_dmask & ~base.degenerate_face_mask).sum())
    if head_res is not None:
        base_degenerate_faces += head_res.base_degenerate_faces
        degenerate_faces += head_res.degenerate_faces
        new_degenerate_faces += head_res.new_degenerate_faces

    dots = np.einsum("ij,ij->i", base.face_normals, deformed_normals)
    body_mask = base.body_face_mask
    body_dots = dots[body_mask]
    flips_body = count_flips(base.positions, positions, base.triangles, body_mask, dots=dots)
    flips_body_all = count_flips(base.positions, positions, base.triangles, dots=dots)
    flips_head = head_res.flips_surface if head_res is not None else 0
    flips_all = flips_body_all + (head_res.flips_all if head_res is not None else 0)
    min_body_dot = float(body_dots.min()) if len(body_dots) else None
    min_all_dot = float(dots.min()) if len(dots) else None
    if head_res is not None and min_all_dot is not None:
        min_all_dot = min(min_all_dot, head_res.min_surface_dot)
    pos_yup_unscaled = export_positions(positions)
    # export_positions permutes (x, y, z) -> (x, z, y) with det = -1, so
    # (P a) x (P b) = -P (a x b). Reuse body_def_cross for signed_volume & vertex normals.
    body_def_cross_yup = -body_def_cross[:, [0, 2, 1]]
    body_tris = base.triangles[body_mask]
    body_volume_m3 = (
        signed_volume(
            pos_yup_unscaled,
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

    # 4. Conformance Stamp, Credits File, & Skinned + PBR + Multi-Node Grounded & Scaled Y-Up GLB Export
    #    (resting deformed head + named blink/FACS morph targets)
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

    export_scale = _resolve_export_scale(character)
    y_ground_shift = float(positions[:, 2].min()) if len(positions) else 0.0
    pos_yup = pos_yup_unscaled.astype(np.float64, copy=True)
    pos_yup[:, 1] -= y_ground_shift
    if export_scale != 1.0:
        pos_yup *= export_scale

    # When include_morph_targets=True, emit exact unbaked active body slider fields (fld.at(1.0)).
    # Otherwise retain the default LIN/SAG morph targets scaled to export_scale.
    if include_morph_targets:
        morph_targets = []
        morph_weights = []
        for sid in sorted(effective.sliders):
            if sid.startswith("head.") or abs(float(effective.sliders[sid])) < 1e-12:
                continue
            rec = library.sliders.find(sid)
            inst = (rec.instances or {}).get(base.id) if rec else None
            if inst is None:
                continue
            variant = belly_variant if sid == "body.belly.protrusion" else None
            fld = _cached_build_load_instance(
                sid,
                inst,
                base.id,
                base.n_verts,
                WORKSPACE_ROOT,
                variant=variant,
                source_verts=base.source_n_verts,
            )
            delta_yup = frame1_delta_to_gltf_yup(fld.at(1.0)) * export_scale
            morph_targets.append({
                "name": sid,
                "positions": np.ascontiguousarray(delta_yup, dtype=np.float32),
            })
            morph_weights.append(0.0)
    elif export_scale != 1.0 and morph_targets:
        morph_targets = [
            {
                "name": mt["name"],
                "positions": np.ascontiguousarray(mt["positions"] * np.float32(export_scale), dtype=np.float32),
            }
            for mt in morph_targets
        ]

    has_prebaked_rig = (
        base.skin_joints is not None
        and base.skin_weights is not None
        and base.joint_landmark_indices is not None
        and base.joint_landmark_offsets is not None
    )
    if has_prebaked_rig:
        joint_positions_f1 = reseat_joints(
            positions,
            base.joint_landmark_indices,
            base.joint_landmark_offsets,
        )
        jp_yup_unscaled = export_positions(joint_positions_f1).astype(np.float64)
        jp_yup_unscaled[:, 1] -= y_ground_shift
        rig_unscaled = RigSpec.from_world_positions(jp_yup_unscaled, height_scale=1.0)
        if export_scale != 1.0:
            rig = RigSpec.from_world_positions(jp_yup_unscaled * export_scale, height_scale=export_scale)
        else:
            rig = rig_unscaled
        joints_0 = base.skin_joints.astype(np.uint16, copy=False)
        weights_0 = base.skin_weights.astype(np.float32, copy=False)
        skin_dict = rig.to_skin_dict(joints_0, weights_0)
    else:
        rig_unscaled, _, joints_0, weights_0 = _cached_rig_and_weights(base.positions, 0.0)
        rig = (
            RigSpec.canonical(height_scale=export_scale, y_offset=0.0)
            if export_scale != 1.0
            else rig_unscaled
        )
        skin_dict = rig.to_skin_dict(joints_0, weights_0)
    joint_world = np.array([rig.world_pos[b] for b in rig.names], dtype=np.float64)

    # Assemble validated character.parts onto the grounded 36-bone rig (and apply export_scale)
    extra_primitives: list[dict[str, Any]] = []
    assembled_parts: list[dict[str, Any]] = []
    resolved_part_keys: set[tuple[str, str]] = set()
    parts_assembled: list[str] = []
    for resolved in anat.resolved_parts:
        pid = resolved["part"]
        slot = resolved["slot"]
        manifest = library.anatomy.get(pid)
        mesh_paths = library.anatomy.resolve_mesh_paths(pid, slot=slot)
        if manifest is None or not mesh_paths:
            continue
        part_prims = assemble_part_primitives(pid, slot, manifest, mesh_paths, rig_unscaled)
        if export_scale != 1.0:
            for pp in part_prims:
                pp["positions"] = np.asarray(pp["positions"], dtype=np.float64) * export_scale
        extra_primitives.extend(part_prims)
        assembled_parts.append({
            "part": pid,
            "slot": slot,
            "kind": resolved.get("kind", "anatomy"),
            "primitives": len(part_prims),
            "mesh_files": [p.name for p in mesh_paths],
        })
        resolved_part_keys.add((slot, pid))
        parts_assembled.append(f"{slot}:{pid}")

    head_glb_meshes: dict[str, tuple[np.ndarray, ...]] | None = None
    head_glb_morph_targets: dict[str, list[dict[str, Any]]] | None = None
    head_mount = None
    if head_res is not None and head_base is not None:
        head_glb_meshes = {}
        head_is_neutral = not head_res.applied
        for mname, mp in head_base.meshes.items():
            if mname == "NeckSocketDisc":
                continue
            if mp.role == "anatomy" and not include_anatomy_layers:
                continue
            h_arr = mp.positions if head_is_neutral else head_res.meshes[mname]
            head_glb_meshes[mname] = (
                (h_arr, mp.triangles, mp.uvs)
                if mp.uvs is not None
                else (h_arr, mp.triangles)
            )
        if include_morphs is not False:
            target_head_sids = sorted(head_res.applied)
            if not target_head_sids:
                for fallback_hsid in ("head.muzzle.length",):
                    f_rec = library.sliders.find(fallback_hsid)
                    if f_rec is not None and (f_rec.instances or {}).get(head_base.id) is not None:
                        target_head_sids = [fallback_hsid]
                        break
                if not target_head_sids:
                    for cand_sid in library.sliders.ids():
                        if cand_sid.startswith("head."):
                            c_rec = library.sliders.get(cand_sid)
                            if (c_rec.instances or {}).get(head_base.id) is not None:
                                target_head_sids = [cand_sid]
                                break
            per_mesh_targets: dict[str, list[dict[str, Any]]] = {}
            for hsid in target_head_sids:
                mesh_deltas = _cached_head_unit_morph_deltas(
                    head_base, hsid, library.sliders, WORKSPACE_ROOT
                )
                for mname in head_glb_meshes:
                    delta_f32 = mesh_deltas.get(mname)
                    if delta_f32 is not None:
                        per_mesh_targets.setdefault(mname, []).append({
                            "name": hsid,
                            "positions": delta_f32,
                            "weight": 0.0,
                        })
            if per_mesh_targets:
                head_glb_morph_targets = per_mesh_targets

        if include_morphs is not False:
            expr_targets = build_head_morph_targets(
                head_base, library.sliders, WORKSPACE_ROOT
            )
            if expr_targets:
                merged_targets = dict(head_glb_morph_targets or {})
                for expr_mesh, expr_list in expr_targets.items():
                    merged_targets.setdefault(expr_mesh, []).extend(
                        {
                            "name": expr_sid,
                            "positions": np.ascontiguousarray(
                                export_head_positions(
                                    np.asarray(expr_delta, dtype=np.float64)
                                ),
                                dtype=np.float32,
                            ),
                            "weight": 0.0,
                        }
                        for expr_sid, expr_delta in expr_list
                    )
                head_glb_morph_targets = merged_targets
        if head_base.neck_mount is not None:
            hm = dict(head_base.neck_mount)
            if "translation" in hm:
                tx, ty_d, tz_h = (float(x) for x in hm["translation"])
                hm["translation"] = [
                    tx * export_scale,
                    ty_d * export_scale,
                    (tz_h - y_ground_shift) * export_scale,
                ]
            if "scale" in hm:
                hm["scale"] = [float(x) * export_scale for x in hm["scale"]]
            elif export_scale != 1.0:
                hm["scale"] = [export_scale, export_scale, export_scale]
            head_mount = hm

    assembly_warnings: list[str] = []
    part_meshes: list[dict] = []
    parts_excluded: list[str] = []
    procedural_entries: list[tuple[str, str]] = [
        (str(entry.get("slot", "")), str(entry.get("part", "")))
        for entry in character.parts
    ]
    equipped_map = character.identity.get("equipped") if isinstance(character.identity, dict) else None
    if isinstance(equipped_map, dict):
        for eq_slot, eq_part in equipped_map.items():
            if eq_part:
                pair = (str(eq_slot), str(eq_part))
                if pair not in procedural_entries:
                    procedural_entries.append(pair)
    for slot, part_id in procedural_entries:
        if (slot, part_id) in resolved_part_keys:
            continue
        if is_adult_part(slot, part_id) and not resolved_adult:
            parts_excluded.append(f"{slot}:{part_id}")
            assembly_warnings.append(
                f"adult anatomy part {part_id!r} on slot {slot!r} excluded "
                "(enable adult_content_enabled to include in export)"
            )
            continue
        pmesh = build_socketed_part_mesh(slot, part_id, joint_world, export_scale=export_scale)
        if pmesh is not None:
            part_meshes.append(pmesh)
            parts_assembled.append(f"{slot}:{part_id}")

    fur_profile_obj = None
    fur_profile_id: str | None = None
    fur_meshes: list[dict] = []
    if library.fur is not None and isinstance(character.fur, dict) and character.fur.get("profile"):
        fur_profile_obj = library.fur.profile_for(character.fur)
        if fur_profile_obj is not None:
            fur_profile_id = str(character.fur["profile"])
            fmesh = build_fur_layer_mesh(
                pos_yup,
                base.triangles,
                base.body_end,
                fur_profile_obj,
                joint_world,
                export_scale=export_scale,
            )
            if fmesh is not None:
                fur_meshes.append(fmesh)

    export_pos = positions
    export_body_triangles = base.triangles
    export_pos_yup = pos_yup
    body_face_filter: np.ndarray | None = None
    include_body = True
    plan_skin = skin_dict
    prim_morph_targets: list[dict[str, Any]] | None = morph_targets
    glb_morph_targets: list[dict[str, Any]] | list[tuple[str, np.ndarray]] | None = morph_targets
    glb_morph_weights: list[float] | None = morph_weights
    if include_morphs is True:
        m_targets, m_spec_map = _collect_base_morph_targets(
            base, library, workspace_root=WORKSPACE_ROOT, belly_variant=belly_variant
        )
        m_weights = _morph_weights_for_effective(m_targets, m_spec_map, effective.sliders)
        export_pos = base.positions
        base_y_ground = float(base.positions[:, 2].min()) if len(base.positions) else 0.0
        export_pos_yup = export_positions(base.positions).astype(np.float64, copy=True)
        export_pos_yup[:, 1] -= base_y_ground
        if export_scale != 1.0:
            export_pos_yup *= export_scale
            m_targets = [(name, delta * export_scale) for name, delta in m_targets]
        prim_morph_targets = None
        glb_morph_targets = m_targets
        glb_morph_weights = m_weights
    elif include_morphs is False:
        prim_morph_targets = None
        glb_morph_targets = None
        glb_morph_weights = None

    if plan_info is not None:
        plan_skin = None
        prim_morph_targets = None
        glb_morph_targets = None
        glb_morph_weights = None
        export_pos = positions
        export_pos_yup = pos_yup
        if body_plan == "plan.quadruped_feral":
            include_body = False
            if plan_info.get("head_mount_override") is not None:
                head_mount = plan_info["head_mount_override"]
        else:
            # Keep hm08 upper torso (above pelvis junction) seated onto the modular lower body
            upper_mask = positions[:, 2] >= 0.88
            upper_face_mask = upper_mask[base.triangles].all(axis=1)
            if upper_face_mask.any():
                body_face_filter = upper_face_mask
                export_body_triangles = base.triangles[upper_face_mask]
            offset_y = float(plan_info.get("torso_offset_y", 0.0))
            if abs(offset_y) > 1e-6:
                export_pos = positions.copy()
                export_pos[:, 2] += offset_y
                export_pos_yup = export_positions(export_pos)
                if isinstance(head_mount, dict) and "translation" in head_mount:
                    t = list(head_mount["translation"])
                    t[2] = float(t[2]) + offset_y
                    head_mount["translation"] = t
    # Trim untrimmed HM08 head vertices above the neck cut whenever a multi-mesh
    # anthro head is active so the human head never bleeds through the snout.
    # Evaluate the cut on rest-pose grounded base.positions so trimmed body
    # topology and TEXCOORD_0 remain bit-identical across slider deformations.
    trimmed_body_face_mask: np.ndarray | None = None
    trimmed_used_verts: np.ndarray | None = None
    if head_glb_meshes and profile == "glb" and base.body_end > 0:
        base_pos_yup = export_positions(base.positions).astype(np.float64, copy=True)
        if len(base_pos_yup):
            base_pos_yup[:, 1] -= float(base.positions[:, 2].min())
        t_used, _t_pos, _t_tris = trim_body_for_anthro_head(
            base_pos_yup, base.triangles, base.body_end
        )
        if len(t_used) > 0:
            kept_v = np.zeros(len(export_pos_yup), dtype=bool)
            kept_v[t_used] = True
            t_fmask = (
                kept_v[base.triangles[:, 0]]
                & kept_v[base.triangles[:, 1]]
                & kept_v[base.triangles[:, 2]]
            )
            if np.any(t_fmask):
                trimmed_body_face_mask = t_fmask
                trimmed_used_verts = t_used

    host_trim_mask = compute_host_limb_trim_mask(
        base.triangles, joints_0, weights_0, assembled_parts
    )

    export_report: dict | None = None
    fur_report: dict | None = None
    material_ids: list[str] = []
    marking_layers: list[str] = []
    embedded_textures = 0
    if profile == "glb":
        if include_body and base.has_uvs and base.uv_triangles is not None:
            canonical_normals = compute_vertex_normals(
                export_pos_yup,
                base.triangles,
                face_cross=body_def_cross_yup if export_pos_yup is pos_yup else None,
            )
            if library.materials is not None and body_face_filter is None:
                prims, gltf_mats, material_ids, marking_layers, embedded_textures, head_mat_map = (
                    _build_pbr_primitives_and_materials(
                        character,
                        base,
                        export_pos,
                        canonical_normals,
                        base.triangles,
                        base.uv_triangles,
                        library,
                        texture_size=texture_size,
                        pos_yup=export_pos_yup,
                        joints_0=joints_0,
                        weights_0=weights_0,
                        morph_targets=prim_morph_targets,
                        body_face_mask_override=trimmed_body_face_mask,
                        head_mesh_names=head_glb_meshes.keys() if head_glb_meshes else None,
                        skip_hm08_head_helpers=bool(head_glb_meshes),
                        host_trim_mask=host_trim_mask,
                    )
                )
                if library.fur is not None and (character.fur or {}).get("profile"):
                    fur_tris_src = base.triangles[base.body_face_mask]
                    fur_res = generate_fur_cards(
                        character.fur,
                        library.fur,
                        library.materials,
                        base,
                        export_pos_yup,
                        canonical_normals,
                        fur_tris_src,
                        joints_0=joints_0,
                        weights_0=weights_0,
                        platform=fur_platform,
                        tier=fur_tier,
                        export_scale=export_scale,
                    )
                    if fur_res is not None:
                        fur_mat_idx = len(gltf_mats)
                        gltf_mats.append(fur_res.material_spec)
                        material_ids.append("fur_card")
                        embedded_textures += 1
                        for fp in fur_res.primitives:
                            fp["material"] = fur_mat_idx
                            extra_primitives.append(fp)
                        fur_report = fur_res.summary_dict()
                glb = write_glb(
                    out_path,
                    export_pos_yup,
                    export_body_triangles,
                    primitives=prims,
                    materials=gltf_mats,
                    skin=(None if plan_info is not None else (skin_dict if include_skin else None)),
                    morph_targets=glb_morph_targets,
                    morph_weights=glb_morph_weights,
                    extra_primitives=extra_primitives,
                    head_meshes=head_glb_meshes,
                    head_morph_targets=head_glb_morph_targets,
                    head_mount=head_mount,
                    extra_meshes=extra_plan_meshes,
                    include_body=include_body,
                    head_material_map=head_mat_map if head_glb_meshes else None,
                    include_skin=include_skin,
                    materials_spec=character.materials,
                    fur_profile=fur_profile_obj,
                    part_meshes=part_meshes,
                    fur_meshes=fur_meshes,
                    extras=asset_extras,
                    convert_frame1=False,
                )
            else:
                if trimmed_body_face_mask is not None and trimmed_used_verts is not None:
                    eff_face_mask = (
                        trimmed_body_face_mask & host_trim_mask
                        if host_trim_mask is not None
                        else trimmed_body_face_mask
                    )
                    if body_face_filter is not None:
                        eff_face_mask = eff_face_mask & body_face_filter
                    b_pos, b_nrm, b_tris, b_uv_tris, b_used = _extract_group_submesh(
                        export_pos_yup,
                        canonical_normals,
                        base.triangles,
                        base.uv_triangles,
                        eff_face_mask,
                    )
                    sub_skin = rig.to_skin_dict(joints_0[b_used], weights_0[b_used])
                    sub_morphs = (
                        [
                            {"name": mt["name"], "positions": mt["positions"][b_used]}
                            if isinstance(mt, dict)
                            else (mt[0], mt[1][b_used])
                            for mt in glb_morph_targets
                        ]
                        if glb_morph_targets
                        else None
                    )
                    glb = write_glb(
                        out_path,
                        b_pos,
                        b_tris,
                        normals=b_nrm,
                        uvs=base.uvs,
                        uv_triangles=b_uv_tris,
                        skin=(None if plan_info is not None else (sub_skin if include_skin else None)),
                        morph_targets=sub_morphs,
                        morph_weights=glb_morph_weights,
                        extra_primitives=extra_primitives,
                        head_meshes=head_glb_meshes,
                        head_morph_targets=head_glb_morph_targets,
                        head_mount=head_mount,
                        include_skin=include_skin,
                        materials_spec=character.materials,
                        fur_profile=fur_profile_obj,
                        part_meshes=part_meshes,
                        fur_meshes=fur_meshes,
                        extra_meshes=extra_plan_meshes,
                        include_body=include_body,
                        extras=asset_extras,
                        convert_frame1=False,
                    )
                else:
                    plan_host_mask = host_trim_mask
                    if body_face_filter is not None:
                        plan_host_mask = (
                            body_face_filter
                            if plan_host_mask is None
                            else plan_host_mask & body_face_filter
                        )
                    trimmed_tris = (
                        base.triangles[plan_host_mask]
                        if plan_host_mask is not None
                        else base.triangles
                    )
                    trimmed_uv_tris = (
                        base.uv_triangles[plan_host_mask]
                        if plan_host_mask is not None
                        else base.uv_triangles
                    )
                    glb = write_glb(
                        out_path,
                        export_pos_yup,
                        trimmed_tris,
                        normals=canonical_normals,
                        uvs=base.uvs,
                        uv_triangles=trimmed_uv_tris,
                        skin=(None if plan_info is not None else (skin_dict if include_skin else None)),
                        morph_targets=glb_morph_targets,
                        morph_weights=glb_morph_weights,
                        extra_primitives=extra_primitives,
                        head_meshes=head_glb_meshes,
                        head_morph_targets=head_glb_morph_targets,
                        head_mount=head_mount,
                        include_skin=include_skin,
                        materials_spec=character.materials,
                        fur_profile=fur_profile_obj,
                        part_meshes=part_meshes,
                        fur_meshes=fur_meshes,
                        extra_meshes=extra_plan_meshes,
                        include_body=include_body,
                        extras=asset_extras,
                        convert_frame1=False,
                    )
        else:
            if not include_body:
                plan_gltf_mats: list[dict] | None = None
                if library.materials is not None and base.has_uvs and base.uv_triangles is not None:
                    _, plan_gltf_mats, material_ids, marking_layers, embedded_textures, _plan_head_mat_map = (
                        _build_pbr_primitives_and_materials(
                            character,
                            base,
                            export_pos,
                            compute_vertex_normals(
                                export_pos_yup,
                                base.triangles,
                                face_cross=body_def_cross_yup if export_pos_yup is pos_yup else None,
                            ),
                            base.triangles,
                            base.uv_triangles,
                            library,
                            texture_size=texture_size,
                            pos_yup=export_pos_yup,
                            body_face_mask_override=trimmed_body_face_mask,
                            head_mesh_names=head_glb_meshes.keys() if head_glb_meshes else None,
                            skip_hm08_head_helpers=bool(head_glb_meshes),
                            host_trim_mask=host_trim_mask,
                        )
                    )
                    plan_gltf_mats = plan_gltf_mats[:1]
                    material_ids = material_ids[:1]
                    embedded_textures = 3
                glb = write_glb(
                    out_path,
                    export_pos_yup,
                    export_body_triangles,
                    materials=plan_gltf_mats,
                    skin=None,
                    morph_targets=glb_morph_targets,
                    morph_weights=glb_morph_weights,
                    extra_primitives=extra_primitives,
                    head_meshes=head_glb_meshes,
                    head_morph_targets=head_glb_morph_targets,
                    head_mount=head_mount,
                    include_skin=include_skin,
                    materials_spec=character.materials,
                    fur_profile=fur_profile_obj,
                    part_meshes=part_meshes,
                    fur_meshes=fur_meshes,
                    extra_meshes=extra_plan_meshes,
                    include_body=include_body,
                    extras=asset_extras,
                    convert_frame1=False,
                )
            else:
                canonical_normals = compute_vertex_normals(
                    export_pos_yup,
                    base.triangles,
                    face_cross=body_def_cross_yup if export_pos_yup is pos_yup else None,
                )
                if trimmed_body_face_mask is not None and trimmed_used_verts is not None:
                    eff_face_mask = (
                        trimmed_body_face_mask & host_trim_mask
                        if host_trim_mask is not None
                        else trimmed_body_face_mask
                    )
                    sub_tris_g = base.triangles[eff_face_mask]
                    b_used = np.unique(sub_tris_g)
                    remap = np.full(len(export_pos_yup), -1, dtype=np.int64)
                    remap[b_used] = np.arange(len(b_used), dtype=np.int64)
                    b_pos = export_pos_yup[b_used]
                    b_nrm = canonical_normals[b_used]
                    b_tris = clean_nondegenerate_triangles(b_pos, remap[sub_tris_g])
                    sub_skin = rig.to_skin_dict(joints_0[b_used], weights_0[b_used])
                    sub_morphs = (
                        [
                            {"name": mt["name"], "positions": mt["positions"][b_used]}
                            if isinstance(mt, dict)
                            else (mt[0], mt[1][b_used])
                            for mt in glb_morph_targets
                        ]
                        if glb_morph_targets
                        else None
                    )
                    glb = write_glb(
                        out_path,
                        b_pos,
                        b_tris,
                        normals=b_nrm,
                        skin=(None if plan_info is not None else (sub_skin if include_skin else None)),
                        morph_targets=sub_morphs,
                        morph_weights=glb_morph_weights,
                        extra_primitives=extra_primitives,
                        head_meshes=head_glb_meshes,
                        head_morph_targets=head_glb_morph_targets,
                        head_mount=head_mount,
                        include_skin=include_skin,
                        materials_spec=character.materials,
                        fur_profile=fur_profile_obj,
                        part_meshes=part_meshes,
                        fur_meshes=fur_meshes,
                        extra_meshes=extra_plan_meshes,
                        include_body=include_body,
                        extras=asset_extras,
                        convert_frame1=False,
                    )
                else:
                    tris_in = (
                        base.triangles[host_trim_mask]
                        if host_trim_mask is not None
                        else base.triangles
                    )
                    export_tris = clean_nondegenerate_triangles(export_pos_yup, tris_in)
                    glb = write_glb(
                        out_path,
                        export_pos_yup,
                        export_tris,
                        normals=canonical_normals,
                        uvs=base.uvs,
                        uv_triangles=(
                            base.uv_triangles[host_trim_mask]
                            if base.uv_triangles is not None and host_trim_mask is not None
                            else base.uv_triangles
                        ),
                        skin=(None if plan_info is not None else (skin_dict if include_skin else None)),
                        morph_targets=glb_morph_targets,
                        morph_weights=glb_morph_weights,
                        extra_primitives=extra_primitives,
                        head_meshes=head_glb_meshes,
                        head_morph_targets=head_glb_morph_targets,
                        head_mount=head_mount,
                        include_skin=include_skin,
                        materials_spec=character.materials,
                        fur_profile=fur_profile_obj,
                        part_meshes=part_meshes,
                        fur_meshes=fur_meshes,
                        extra_meshes=extra_plan_meshes,
                        include_body=include_body,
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
        run_qa_gauntlet(glb, reference=ref_pkg, strict_character=(plan_info is None))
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
    warnings = list(dict.fromkeys(
        _merge_warnings(report, effective) + instance_warnings + preset_head_warnings + assembly_warnings
    ))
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
        body_plan=body_plan,
        leg_style=leg_style,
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
        export_scale=export_scale,
        fur_profile=fur_profile_id,
        parts_assembled=parts_assembled,
        parts_excluded=parts_excluded,
        skinned=include_skin,
        export_format="glb",
        material_ids=material_ids,
        marking_layers=marking_layers,
        embedded_textures=embedded_textures,
        glb_path=str(glb),
        conformance=conformance,
        licence_tier=prov.tier,
        credits_path=str(credits_file) if credits_file is not None else None,
        qa=qa,
        identity=dict(character.identity),
        export_profile=profile,
        export_report=export_report,
        fur_report=fur_report,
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
    eval_anatomy = library.anatomy
    if parts_root is not None and Path(parts_root).is_dir():
        extra_anat = AnatomyLibrary.from_folder(Path(parts_root))
        eval_anatomy = AnatomyLibrary(
            {**library.anatomy.parts, **extra_anat.parts},
            manifest_paths={**library.anatomy.manifest_paths, **extra_anat.manifest_paths},
        )
    report, effective = evaluate_character(character, library, anatomy_library=eval_anatomy)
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
        identity=dict(character.identity),
    )


@dataclass
class SessionUpdateReport:
    """Result of one stateful ``CharacterSession.set_sliders`` step."""

    character_id: str
    base_id: str
    effective_sliders: dict[str, float]
    derived: dict[str, float]
    warnings: list[str]
    applied: list[str]
    unapplied: list[str]
    flips_body: int | None
    flips_all: int | None
    min_body_dot: float | None
    elapsed_ms: float
    incremental: bool
    affected_faces: int
    provenance: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.flips_body in (0, None) and self.flips_all in (0, None)


class CharacterSession:
    """Stateful in-memory character editing session for sub-2 ms slider updates.

    Caches the loaded base package, CSR adjacency for regional fold checks,
    and sparse ``InstanceField`` objects per base. Applies only effective
    slider diffs in-place when global coupling substrates are unchanged, and
    automatically falls back to full staged ``compose_body_fields()`` when
    global couplings or local fold repair are needed.
    """

    def __init__(
        self,
        character: Character,
        library: Library | None = None,
        *,
        belly_variant: str | None = None,
        include_anatomy_layers: bool = False,
        workspace_root: Path = WORKSPACE_ROOT,
    ) -> None:
        self.character = Character.from_dict(character.to_dict(include_provenance=True))
        self.library = library if library is not None else Library.load()
        self.belly_variant = belly_variant
        self.include_anatomy_layers = include_anatomy_layers
        self.workspace_root = Path(workspace_root)

        comp_rec = self.library.couplings.find_kind("composition_order")
        self.field_order = (
            list(comp_rec.params["field_order"])
            if comp_rec and "field_order" in comp_rec.params
            else list(DEFAULT_FIELD_ORDER)
        )
        reg_rec = self.library.couplings.find_kind("regional_tissue")
        if reg_rec and "profiles" in reg_rec.params:
            prof_name = reg_rec.params.get("default_profile", "lifter")
            self.tissue_profile = {
                k: float(v) for k, v in reg_rec.params["profiles"][prof_name].items()
            }
        else:
            self.tissue_profile = dict(DEFAULT_TISSUE_PROFILE)
        wrap_rec = self.library.couplings.find_kind("tissue_wrap")
        self.wrap_floor = float(wrap_rec.params.get("floor_ratio", 0.40)) if wrap_rec else 0.40

        self.base_id = BaseRegistry.resolve(self.character.base.get("body", ""))
        self.base = self.library.bases.load(self.base_id)
        self._rest_metrics = get_rest_mesh_metrics(self.base.positions, self.base.triangles)
        self._body_topo = _get_repair_topo(
            self.base.positions,
            self.base.triangles,
            self.base.body_face_mask,
            self.base.body_edges,
        )
        self._instances: dict[tuple[str, str | None], InstanceField] = {}
        self._slider_face_cache: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, int]] = {}
        max_tris = int(self._body_topo["t0"].shape[0])
        self._fold_scratch: tuple[np.ndarray, ...] = tuple(
            np.empty(max_tris, dtype=np.float64) for _ in range(11)
        )
        self._px_buf = np.empty(self.base.n_verts, dtype=np.float64)
        self._py_buf = np.empty(self.base.n_verts, dtype=np.float64)
        self._pz_buf = np.empty(self.base.n_verts, dtype=np.float64)
        self._mfac_is_unit: bool = True
        self._rfac_is_unit: bool = True

        self.positions: np.ndarray = self.base.positions.copy()
        self.effective_sliders: dict[str, float] = {}
        self.derived: dict[str, float] = {}
        self.warnings: list[str] = []
        self.applied: list[str] = []
        self.unapplied: list[str] = []
        self.flips_body: int | None = 0
        self.flips_all: int | None = 0
        self.min_body_dot: float | None = 1.0
        self._global_sig: tuple | None = None
        self._mfac: np.ndarray | None = None
        self._rfac: np.ndarray | None = None
        self._chest_mf: float = 1.0
        self._applied_values: dict[str, float] = {}
        self._stage_by_sid: dict[str, str] = {}
        self._repair_active: bool = False
        self._instance_warnings: list[str] = []

        self._full_recompute(check_folds=True)

    def _get_instance(self, sid: str) -> InstanceField | None:
        variant = self.belly_variant if sid == "body.belly.protrusion" else None
        key = (sid, variant)
        cached = self._instances.get(key)
        if cached is not None:
            return cached
        rec = self.library.sliders.find(sid)
        inst = (rec.instances or {}).get(self.base.id) if rec else None
        if inst is None:
            return None
        fld = load_instance(
            sid,
            inst,
            self.base.id,
            self.base.n_verts,
            self.workspace_root,
            variant=variant,
            source_verts=self.base.source_n_verts,
        )
        self._instances[key] = fld
        return fld

    def _compute_factors(self, derived: dict[str, float]) -> tuple[np.ndarray, np.ndarray, float]:
        base = self.base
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
                    float(derived.get(f"tissue.{r}", t_level * self.tissue_profile.get(r, 0.5)))
                    / max(t_level * self.tissue_profile.get(r, 0.5), 1e-12)
                    for r in base.tissue_region_names
                ],
                dtype=np.float64,
            )
            rfac = base.region_weights @ r_vec
        else:
            rfac = tfac_macro.copy()

        if base.body_end < base.n_verts:
            mfac = mfac.copy()
            rfac = rfac.copy()
            mfac[base.body_end:] = 1.0
            rfac[base.body_end:] = 1.0
        chest_mf = float(derived.get("distribution.muscle.chest", 1.0))
        return mfac, rfac, chest_mf

    def _global_coupling_signature(
        self,
        eff_sliders: dict[str, float],
        derived: dict[str, float],
    ) -> tuple:
        has_muscle_core = any(
            abs(float(eff_sliders.get(s, 0.0))) >= 1e-12
            for s in ("body.build.muscle", "body.build.bara_strongman")
        )
        has_whole_tissue = any(
            abs(float(eff_sliders.get(s, 0.0))) >= 1e-12
            for s in ("body.build.tissue_strongman", "body.build.bara_strongman")
        )
        dist_vals = tuple(
            round(float(derived.get(f"distribution.muscle.{m}", 1.0)), 12)
            for m in self.base.macro_names
        ) + tuple(
            round(float(derived.get(f"distribution.tissue.{m}", 1.0)), 12)
            for m in self.base.macro_names
        )
        t_level = round(float(derived.get("tissue.level", 0.0)), 12)
        tissue_vals = tuple(
            round(float(derived.get(f"tissue.{r}", 0.0)), 12)
            for r in self.base.tissue_region_names
        )
        pb_vals = (
            round(float(derived.get("power_belly.core_share", 0.0)), 12),
            round(float(derived.get("power_belly.drape_share", 1.0)), 12),
            round(float(derived.get("power_belly.tilt_deg", 0.0)), 12),
        )
        wrap_vals = (
            round(float(derived.get("wrap.factor.chest", 0.0)), 12),
            round(float(derived.get("wrap.factor.waist", 0.0)), 12),
        )
        return (
            has_muscle_core,
            has_whole_tissue,
            round(float(eff_sliders.get("body.muscle", 0.0)), 12),
            round(float(eff_sliders.get("body.belly.pot", 0.0)), 12),
            round(float(eff_sliders.get("body.distribution", 0.0)), 12),
            t_level,
            dist_vals,
            tissue_vals,
            pb_vals,
            wrap_vals,
        )

    def _get_slider_faces(
        self, sid: str, fld: InstanceField
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, int]:
        cached = self._slider_face_cache.get(sid)
        if cached is not None:
            return cached
        topo = self._body_topo
        verts = fld.affected_vertices
        if len(verts) == 0:
            empty_i = np.empty(0, dtype=np.int32)
            empty_f = np.empty(0, dtype=np.float64)
            entry = (empty_i, empty_i, empty_i, empty_f, empty_f, empty_f, 0)
        else:
            dirty_raw = _gather_csr(topo["v_tri_off"], topo["v_tri_idx"], verts)
            dirty_tris = np.unique(dirty_raw) if len(dirty_raw) else np.empty(0, dtype=np.int32)
            entry = (
                np.ascontiguousarray(topo["t0"][dirty_tris]),
                np.ascontiguousarray(topo["t1"][dirty_tris]),
                np.ascontiguousarray(topo["t2"][dirty_tris]),
                np.ascontiguousarray(topo["bn0"][dirty_tris]),
                np.ascontiguousarray(topo["bn1"][dirty_tris]),
                np.ascontiguousarray(topo["bn2"][dirty_tris]),
                int(len(dirty_tris)),
            )
        self._slider_face_cache[sid] = entry
        return entry

    def _regional_fold_check_slices(
        self,
        slices: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, int]],
    ) -> tuple[int, float | None, int]:
        """Fast allocation-free SoA regional fold check over pre-cached incident triangles."""
        if not slices:
            return 0, self.min_body_dot, 0
        px = self._px_buf
        py = self._py_buf
        pz = self._pz_buf
        px[:] = self.positions[:, 0]
        py[:] = self.positions[:, 1]
        pz[:] = self.positions[:, 2]
        s0, s1, s2, s3, s4, s5, s6, s7, s8, s9, s10 = self._fold_scratch
        total_flips = 0
        total_faces = 0
        min_dot: float | None = None
        for t0, t1, t2, bn0, bn1, bn2, n_f in slices:
            if n_f == 0:
                continue
            total_faces += n_f
            x0 = s0[:n_f]; y0 = s1[:n_f]; z0 = s2[:n_f]
            e1x = s3[:n_f]; e1y = s4[:n_f]; e1z = s5[:n_f]
            e2x = s6[:n_f]; e2y = s7[:n_f]; e2z = s8[:n_f]
            cx = s9[:n_f]; tmp = s10[:n_f]

            np.take(px, t0, out=x0)
            np.take(py, t0, out=y0)
            np.take(pz, t0, out=z0)
            np.take(px, t1, out=e1x); e1x -= x0
            np.take(py, t1, out=e1y); e1y -= y0
            np.take(pz, t1, out=e1z); e1z -= z0
            np.take(px, t2, out=e2x); e2x -= x0
            np.take(py, t2, out=e2y); e2y -= y0
            np.take(pz, t2, out=e2z); e2z -= z0

            # cx = e1y*e2z - e1z*e2y, cy -> x0, cz -> y0, dot_raw -> z0
            np.multiply(e1y, e2z, out=cx)
            np.multiply(e1z, e2y, out=tmp); cx -= tmp

            cy = x0
            np.multiply(e1z, e2x, out=cy)
            np.multiply(e1x, e2z, out=tmp); cy -= tmp

            cz = y0
            np.multiply(e1x, e2y, out=cz)
            np.multiply(e1y, e2x, out=tmp); cz -= tmp

            dot_raw = z0
            np.multiply(bn0, cx, out=dot_raw)
            np.multiply(bn1, cy, out=tmp); dot_raw += tmp
            np.multiply(bn2, cz, out=tmp); dot_raw += tmp

            if float(dot_raw.min()) < 0.0:
                flips = int((dot_raw < 0.0).sum())
                total_flips += flips
                return total_flips, -1.0, total_faces

            # Normalized min dot: sqrt(min(dot_raw^2 / max(cx^2+cy^2+cz^2, 1e-30)))
            ln2 = e1x
            np.multiply(cx, cx, out=ln2)
            np.multiply(cy, cy, out=tmp); ln2 += tmp
            np.multiply(cz, cz, out=tmp); ln2 += tmp
            np.maximum(ln2, 1e-30, out=ln2)
            np.multiply(dot_raw, dot_raw, out=tmp)
            tmp /= ln2
            d_min = float(np.sqrt(float(tmp.min())))
            min_dot = d_min if min_dot is None else min(min_dot, d_min)
        return total_flips, min_dot, total_faces

    def _full_fold_check(self) -> tuple[int, int, float | None]:
        dots = np.einsum(
            "ij,ij->i",
            self._rest_metrics["normals"],
            face_normals(self.positions, self.base.triangles),
        )
        body_dots = dots[self.base.body_face_mask]
        flips_body = int((body_dots < 0.0).sum())
        flips_all = int((dots < 0.0).sum())
        min_body_dot = float(body_dots.min()) if len(body_dots) else None
        return flips_body, flips_all, min_body_dot

    def _full_recompute(self, *, check_folds: bool = True) -> tuple[int, bool]:
        report, effective = evaluate_character(self.character, self.library)
        report.raise_if_errors()

        body_res = compose_body_fields(
            self.base,
            effective.sliders,
            effective.derived,
            self.library.sliders,
            self.workspace_root,
            field_order=self.field_order,
            tissue_profile=self.tissue_profile,
            wrap_floor_ratio=self.wrap_floor,
            belly_variant=self.belly_variant,
            instance_loader=lambda sid, inst, bid, nv, wr, variant=None, source_verts=None: (
                self._get_instance(sid)
                or load_instance(sid, inst, bid, nv, wr, variant=variant, source_verts=source_verts)
            ),
        )
        self.positions = body_res.positions
        self.effective_sliders = dict(effective.sliders)
        self.derived = dict(effective.derived)
        self.applied = list(body_res.applied)
        self.unapplied = list(body_res.unapplied)
        self._instance_warnings = list(body_res.warnings)

        self._mfac, self._rfac, self._chest_mf = self._compute_factors(self.derived)
        self._mfac_is_unit = bool(np.allclose(self._mfac, 1.0, atol=1e-12))
        self._rfac_is_unit = bool(np.allclose(self._rfac, 1.0, atol=1e-12))
        self._global_sig = self._global_coupling_signature(self.effective_sliders, self.derived)
        self._applied_values = {}
        self._stage_by_sid = {}
        for sid in self.applied:
            if sid.startswith("head."):
                continue
            fld = self._get_instance(sid)
            if fld is not None:
                val, _ = fld.clamp(float(self.effective_sliders.get(sid, 0.0)))
                self._applied_values[sid] = val
                rec = self.library.sliders.find(sid)
                self._stage_by_sid[sid] = classify_body_slider_stage(sid, rec.group if rec else "")

        # Detect whether tissue_wrap or power_belly routing or multi-field repair could
        # make naive linear superposition inaccurate on the next incremental step.
        self._repair_active = (
            float(self.derived.get("power_belly.core_share", 0.0)) > 1e-12
            or float(self.derived.get("power_belly.tilt_deg", 0.0)) > 1e-12
            or float(self.derived.get("tissue.level", 0.0)) >= 0.05
        )

        if check_folds:
            self.flips_body, self.flips_all, self.min_body_dot = self._full_fold_check()
            affected_faces = int(self.base.body_face_mask.sum())
        else:
            self.flips_body = None
            self.flips_all = None
            self.min_body_dot = None
            affected_faces = 0

        warnings = _merge_warnings(report, effective) + self._instance_warnings
        if self.unapplied:
            warnings.append(
                f"{len(self.unapplied)} active slider(s) have no geometry instance on "
                f"base {self.base.id!r}; they were not applied"
            )
        if self.flips_all:
            warnings.append(f"Full-mesh fold gate: {self.flips_all} face(s) flipped")
        self.warnings = warnings
        return affected_faces, False

    def set_sliders(
        self,
        updates: dict[str, float],
        *,
        check_folds: bool = True,
    ) -> SessionUpdateReport:
        """Apply slider updates incrementally when safe, with regional fold checks."""
        t0 = time.perf_counter()
        for sid, val in updates.items():
            fval = float(val)
            if abs(fval) < 1e-12:
                self.character.sliders.pop(sid, None)
            else:
                self.character.sliders[sid] = fval

        report, effective = evaluate_character(self.character, self.library)
        report.raise_if_errors()

        new_eff = effective.sliders
        new_derived = effective.derived
        new_sig = self._global_coupling_signature(new_eff, new_derived)

        # Find changed effective sliders
        all_keys = set(self.effective_sliders) | set(new_eff)
        changed_sids: list[str] = []
        head_changed = False
        for sid in all_keys:
            old_v = float(self.effective_sliders.get(sid, 0.0))
            new_v = float(new_eff.get(sid, 0.0))
            if abs(new_v - old_v) >= 1e-12:
                if sid.startswith("head."):
                    head_changed = True
                else:
                    changed_sids.append(sid)

        can_incremental = (
            not head_changed
            and not self._repair_active
            and new_sig == self._global_sig
            and self._mfac is not None
            and self._rfac is not None
            and self.flips_body in (0, None)
        )

        # Also reject incremental if a changed slider is in tissue_field with active wrap
        if can_incremental:
            for sid in changed_sids:
                fld = self._get_instance(sid)
                if fld is not None:
                    rec = self.library.sliders.find(sid)
                    st = classify_body_slider_stage(sid, rec.group if rec else "")
                    if st == "tissue_field" and float(new_derived.get("tissue.level", 0.0)) >= 0.05:
                        can_incremental = False
                        break

        if can_incremental:
            affected_slices: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, int]] = []
            inst_warnings: list[str] = []
            applied_set = set(self.applied)
            unapplied_set = set(self.unapplied)

            for sid in changed_sids:
                fld = self._get_instance(sid)
                new_raw = float(new_eff.get(sid, 0.0))
                if fld is None:
                    if abs(new_raw) >= 1e-12:
                        unapplied_set.add(sid)
                    else:
                        unapplied_set.discard(sid)
                    continue

                old_val = self._applied_values.get(sid, 0.0)
                if abs(new_raw) >= 1e-12:
                    new_val, cap_w = fld.clamp(new_raw)
                    if cap_w is not None:
                        inst_warnings.append(cap_w)
                    applied_set.add(sid)
                    unapplied_set.discard(sid)
                else:
                    new_val = 0.0
                    applied_set.discard(sid)

                if abs(new_val - old_val) < 1e-12:
                    self._applied_values[sid] = new_val
                    continue

                rec = self.library.sliders.find(sid)
                st = classify_body_slider_stage(sid, rec.group if rec else "")
                if st == "base":
                    scale = self._chest_mf
                    pv_scale = None
                elif st == "muscle_field":
                    scale = 1.0
                    pv_scale = None if self._mfac_is_unit else self._mfac
                else:
                    scale = 1.0
                    pv_scale = None if self._rfac_is_unit else self._rfac

                fld.accumulate_diff_into(
                    self.positions, old_val, new_val, scale=scale, per_vertex_scale=pv_scale
                )
                if abs(new_val) >= 1e-12:
                    self._applied_values[sid] = new_val
                    self._stage_by_sid[sid] = st
                else:
                    self._applied_values.pop(sid, None)
                    self._stage_by_sid.pop(sid, None)

                affected_slices.append(self._get_slider_faces(sid, fld))

            if check_folds and affected_slices:
                reg_flips, reg_min_dot, affected_faces = self._regional_fold_check_slices(
                    affected_slices
                )
                if reg_flips > 0:
                    # Fall back to full staged recomputation from base.positions with repair_inc.
                    affected_faces, incremental = self._full_recompute(check_folds=True)
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    return SessionUpdateReport(
                        character_id=self.character.id,
                        base_id=self.base.id,
                        effective_sliders=dict(self.effective_sliders),
                        derived=dict(self.derived),
                        warnings=list(self.warnings),
                        applied=list(self.applied),
                        unapplied=list(self.unapplied),
                        flips_body=self.flips_body,
                        flips_all=self.flips_all,
                        min_body_dot=self.min_body_dot,
                        elapsed_ms=elapsed_ms,
                        incremental=incremental,
                        affected_faces=affected_faces,
                        provenance=evaluate_provenance_summary(
                            self.library.sliders, self.effective_sliders
                        ),
                    )
                self.flips_body = 0
                self.flips_all = 0
                self.min_body_dot = reg_min_dot
            else:
                affected_faces = 0

            self.effective_sliders = dict(new_eff)
            self.derived = dict(new_derived)
            self.applied = sorted(applied_set)
            self.unapplied = sorted(unapplied_set)
            warnings = _merge_warnings(report, effective) + inst_warnings
            if self.unapplied:
                warnings.append(
                    f"{len(self.unapplied)} active slider(s) have no geometry instance on "
                    f"base {self.base.id!r}; they were not applied"
                )
            self.warnings = warnings
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return SessionUpdateReport(
                character_id=self.character.id,
                base_id=self.base.id,
                effective_sliders=dict(self.effective_sliders),
                derived=dict(self.derived),
                warnings=list(self.warnings),
                applied=list(self.applied),
                unapplied=list(self.unapplied),
                flips_body=self.flips_body,
                flips_all=self.flips_all,
                min_body_dot=self.min_body_dot,
                elapsed_ms=elapsed_ms,
                incremental=True,
                affected_faces=affected_faces,
                provenance=evaluate_provenance_summary(
                    self.library.sliders, self.effective_sliders
                ),
            )

        affected_faces, incremental = self._full_recompute(check_folds=check_folds)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return SessionUpdateReport(
            character_id=self.character.id,
            base_id=self.base.id,
            effective_sliders=dict(self.effective_sliders),
            derived=dict(self.derived),
            warnings=list(self.warnings),
            applied=list(self.applied),
            unapplied=list(self.unapplied),
            flips_body=self.flips_body,
            flips_all=self.flips_all,
            min_body_dot=self.min_body_dot,
            elapsed_ms=elapsed_ms,
            incremental=incremental,
            affected_faces=affected_faces,
            provenance=evaluate_provenance_summary(
                self.library.sliders, self.effective_sliders
            ),
        )

    def export_glb(
        self,
        out_path: str | Path,
        *,
        include_morphs: bool = False,
        run_qa: bool = False,
        strict: bool = False,
    ) -> BuildReport:
        """Export the current session character as a baked or morph-target GLB."""
        return build_character(
            self.character,
            self.library,
            out_path=out_path,
            belly_variant=self.belly_variant,
            strict=strict,
            run_qa=run_qa,
            include_anatomy_layers=self.include_anatomy_layers,
            include_morphs=include_morphs,
        )


def build_web_bundle(
    base_id: str,
    library: Library,
    out_dir: str | Path,
    *,
    workspace_root: Path = WORKSPACE_ROOT,
    presets_index_path: Path | None = None,
) -> dict[str, Any]:
    """Emit a static web bundle for ``base_id`` into ``out_dir``:

    - ``<base_id>.morphs.glb``: float32 glTF 2.0 morph-target GLB with
      separate ``__linear`` and ``__sag`` targets for gravity-coupled sliders.
    - ``<base_id>.registry.json``: canonical sliders (ranges, safe ranges,
      provenance tiers, base geometry availability, target bindings),
      coupling records, presets + share codes, and provenance summary.
    """
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    resolved_base_id = BaseRegistry.resolve(base_id)
    base = library.bases.load(resolved_base_id)

    m_targets, spec_map = _collect_base_morph_targets(
        base, library, workspace_root=workspace_root
    )
    glb_name = f"{base.id}.morphs.glb"
    glb_path = write_glb(
        out_path / glb_name,
        base.positions,
        base.triangles,
        uvs=base.uvs if (base.uvs is not None and base.uv_triangles is not None) else None,
        uv_triangles=base.uv_triangles if (base.uvs is not None and base.uv_triangles is not None) else None,
        morph_targets=m_targets,
        morph_weights=[0.0] * len(m_targets),
    )

    sliders_payload: list[dict[str, Any]] = []
    instanced_study_only: list[str] = []
    for sid in library.sliders.ids():
        rec = library.sliders.get(sid)
        tier = provenance_tier(rec.provenance)
        has_geom = sid in spec_map
        if has_geom and tier == "study-only":
            instanced_study_only.append(sid)
        sliders_payload.append({
            "id": rec.id,
            "label": rec.label,
            "group": rec.group,
            "range": {
                "min": rec.range_min,
                "max": rec.range_max,
                "default": rec.default,
                "safe_min": rec.safe_min,
                "safe_max": rec.safe_max,
                "units": rec.units,
            },
            "provenance": {
                "tier": tier,
                "licence": rec.provenance.get("licence", ""),
            },
            "has_geometry": has_geom,
            "targets": spec_map.get(sid),
        })

    couplings_payload = [
        library.couplings._records[cid].raw for cid in library.couplings.ids()
    ]

    presets_payload: list[dict[str, Any]] = []
    idx_path = presets_index_path or (DEFAULT_LIBRARY / "presets" / "INDEX.json")
    if idx_path.is_file():
        idx_data = json.loads(idx_path.read_text(encoding="utf-8"))
        for entry in idx_data.get("presets", []):
            presets_payload.append({
                "id": entry.get("id"),
                "name": entry.get("name"),
                "file": entry.get("file"),
                "share_code": entry.get("share_code"),
            })

    registry = {
        "format": "anthroforge.web_bundle",
        "version": 1,
        "base_id": base.id,
        "glb": glb_name,
        "n_verts": base.n_verts,
        "target_names": [name for name, _ in m_targets],
        "instanced_sliders": sorted(spec_map),
        "sliders": sliders_payload,
        "couplings": couplings_payload,
        "presets": presets_payload,
        "provenance_summary": {
            "clean_stamp_eligible": len(instanced_study_only) == 0,
            "study_only_instanced_sliders": sorted(instanced_study_only),
        },
    }
    reg_name = f"{base.id}.registry.json"
    reg_path = out_path / reg_name
    reg_path.write_text(
        json.dumps(registry, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return {
        "base_id": base.id,
        "glb_path": str(glb_path),
        "registry_path": str(reg_path),
        "target_count": len(m_targets),
        "instanced_slider_count": len(spec_map),
    }
