"""The build service — a character, evaluated end to end across staged body
and layered species-head surface fields.

Pipeline (the composition doctrine, MUSCLE_TISSUE_MODEL.md & APP_BLUEPRINT.md):

    character record
      -> validate against the slider registry (unknown ids are errors)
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
      -> multi-node GLB export (core.geometry.write_glb)
      -> QA gauntlet (anthroforge-v2/qa-gauntlet/validate_glb.py) when requested
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .bases import BaseRegistry
from .character import Character
from .errors import GeometryError
from .geometry import (
    DEFAULT_FIELD_ORDER,
    DEFAULT_TISSUE_PROFILE,
    compose_body_fields,
    compose_head_fields,
    count_flips,
    degenerate_face_mask,
    export_positions,
    face_normals,
    get_rest_mesh_metrics,
    load_instance,
    signed_volume,
    write_glb,
)
from .print_stl import build_print_stl, load_glb_meshes
from .sliders import CouplingRegistry, SliderRegistry

SUPPORTED_EXPORT_FORMATS = frozenset({"glb", "stl"})

APP_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = APP_ROOT.parent
DEFAULT_LIBRARY = APP_ROOT / "library"
QA_GAUNTLET = WORKSPACE_ROOT / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py"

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
class Library:
    """The three registries a build needs, loaded from one library."""

    sliders: SliderRegistry
    couplings: CouplingRegistry
    bases: BaseRegistry

    @classmethod
    def load(cls, library: str | Path = DEFAULT_LIBRARY) -> Library:
        library = Path(library)
        return cls(
            sliders=SliderRegistry.from_folder(library / "sliders"),
            couplings=CouplingRegistry.from_folder(library / "couplings"),
            bases=BaseRegistry(library / "bases"),
        )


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
    glb_path: str | None = None
    stl_path: str | None = None
    base_stl_path: str | None = None
    qa: dict | None = None                              # qa-gauntlet verdicts
    print_qa: dict | None = None                        # print STL QA verdicts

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
        )


def evaluate_character(character: Character, library: Library):
    """Vector half of the pipeline: validate + couple. Returns
    (ValidationReport, EffectiveVector)."""
    report = character.validate(library.sliders)
    effective = character.effective_sliders(library.sliders, library.couplings)
    return report, effective


def _merge_warnings(report, effective) -> list[str]:
    """Merge validation and coupling clamp/advisory warning messages."""
    return [w.message for w in (*report.warnings, *effective.warnings)]


def run_qa_gauntlet(glb_path: str | Path, *, role: str = "avatar") -> dict | None:
    """Run the QA gauntlet on one GLB and return its verdict summary,
    or None when the gauntlet is not available on this machine."""
    if not QA_GAUNTLET.is_file():
        return None
    import tempfile

    glb_path = Path(glb_path)
    with tempfile.TemporaryDirectory() as td:
        out_dir = Path(td) / "results"
        proc = subprocess.run(
            [
                sys.executable,
                str(QA_GAUNTLET),
                str(glb_path),
                "--role",
                role,
                "--out",
                str(out_dir),
            ],
            capture_output=True, text=True, timeout=300,
        )
        results = sorted(out_dir.glob("*.qa.json")) if out_dir.is_dir() else []
        if not results:
            return {"error": (proc.stderr or proc.stdout or "gauntlet produced no result")[-500:],
                    "blocked": True}
        data = json.loads(results[0].read_text(encoding="utf-8"))
    # Gauntlet report shape: flat fields + a `status` dict whose values
    # are ok / warn / fail per gate (parse, skin, contract, morphs,
    # textures, geometry, winding, scale). The block list (qa-gauntlet
    # REPORT.md): parse failure, NaN/Inf verts, external texture URIs,
    # degenerate tris > 0.1%, or negative-volume closed shells.
    status = data.get("status", {}) if isinstance(data, dict) else {}
    textures = data.get("textures", {}) if isinstance(data, dict) else {}
    neg_vol_comps = int(data.get("negative_volume_components") or 0)
    blocked = (
        any(v == "fail" for v in status.values())
        or data.get("parses") is False
        or (data.get("nan_vertices") or 0) > 0
        or (textures.get("external") or 0) > 0
        or neg_vol_comps > 0
    )
    return {
        "file": glb_path.name,
        "role": data.get("role", role),
        "status": status,
        "parses": data.get("parses"),
        "nan_vertices": data.get("nan_vertices"),
        "degenerate_triangles": data.get("degenerate_triangles"),
        "max_extent_m": data.get("max_extent_m"),
        "scale_flag": data.get("scale_flag"),
        "up_axis": data.get("up_axis"),
        "upright_y": data.get("upright_y"),
        "closed_components": data.get("closed_components"),
        "negative_volume_components": neg_vol_comps,
        "winding_conflicts": data.get("winding_conflicts"),
        "signed_volume_m3": data.get("signed_volume_m3"),
        "blocked": blocked,
    }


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


def build_character(
    character: Character,
    library: Library,
    *,
    out_path: str | Path,
    belly_variant: str | None = None,
    strict: bool = False,
    run_qa: bool = True,
    include_anatomy_layers: bool = True,
) -> BuildReport:
    """Evaluate a character onto its body and head bases and export a GLB."""
    report, effective = evaluate_character(character, library)
    report.raise_if_errors()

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

    # 2. Layered Head Composition & Part Re-Seating
    head_id_raw = character.base.get("head", "")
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

    # 3. Finite, Fold, & Degenerate-Face Gates (body + head)
    nonfinite_vertices = int((~np.isfinite(positions).all(axis=1)).sum())
    if head_res is not None:
        for hpos in head_res.meshes.values():
            nonfinite_vertices += int((~np.isfinite(hpos).all(axis=1)).sum())
    if nonfinite_vertices:
        raise GeometryError(
            f"build of character {character.id!r} on base {base.id!r}: "
            f"{nonfinite_vertices} vertices contain NaN or infinity"
        )
    body_rest_m = get_rest_mesh_metrics(base.positions, base.triangles)
    body_def_dmask = degenerate_face_mask(positions, base.triangles)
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
        face_normals(positions, base.triangles),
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
    body_tris = base.triangles[base.body_face_mask]
    body_volume_m3 = (
        signed_volume(export_positions(positions), body_tris)
        if len(body_tris) else None
    )
    if strict and (
        flips_all
        or new_degenerate_faces
        or (body_volume_m3 is not None and body_volume_m3 <= 0.0)
    ):
        raise GeometryError(
            f"build of character {character.id!r} on base {base.id!r}: "
            f"geometry gate failed — {flips_all} flipped faces across the full mesh, "
            f"{new_degenerate_faces} newly degenerate faces, "
            f"body signed volume {body_volume_m3!r} m^3"
        )

    # 4. Multi-Node GLB Export
    head_glb_meshes: dict[str, tuple[np.ndarray, np.ndarray]] | None = None
    head_mount = None
    if head_res is not None and head_base is not None:
        head_glb_meshes = {}
        for mname, mp in head_base.meshes.items():
            if mp.role == "anatomy" and not include_anatomy_layers:
                continue
            head_glb_meshes[mname] = (head_res.meshes[mname], mp.triangles)
        head_mount = head_base.neck_mount

    glb = write_glb(
        out_path,
        positions,
        base.triangles,
        head_meshes=head_glb_meshes,
        head_mount=head_mount,
    )
    qa = run_qa_gauntlet(glb) if run_qa else None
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
        glb_path=str(glb),
        qa=qa,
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
