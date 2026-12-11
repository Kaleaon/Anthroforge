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
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .bases import BasePackage, BaseRegistry
from .character import Character
from .errors import GeometryError
from .geometry import (
    DEFAULT_FIELD_ORDER,
    DEFAULT_TISSUE_PROFILE,
    InstanceField,
    _cross3,
    _gather_csr,
    _get_repair_topo,
    classify_body_slider_stage,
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
from .sliders import CouplingRegistry, SliderRegistry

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
    glb_path: str | None = None
    qa: dict | None = None                              # qa-gauntlet verdicts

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


def build_character(
    character: Character,
    library: Library,
    *,
    out_path: str | Path,
    belly_variant: str | None = None,
    strict: bool = False,
    run_qa: bool = True,
    include_anatomy_layers: bool = True,
    include_morphs: bool = False,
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

    if include_morphs:
        m_targets, m_spec_map = _collect_base_morph_targets(
            base, library, workspace_root=WORKSPACE_ROOT, belly_variant=belly_variant
        )
        m_weights = _morph_weights_for_effective(m_targets, m_spec_map, effective.sliders)
        glb = write_glb(
            out_path,
            base.positions,
            base.triangles,
            head_meshes=head_glb_meshes,
            head_mount=head_mount,
            morph_targets=m_targets,
            morph_weights=m_weights,
        )
    else:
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
        glb_path=str(glb),
        qa=qa,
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
        include_anatomy_layers: bool = True,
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
                    for r in base.region_names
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
            for r in self.base.region_names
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
