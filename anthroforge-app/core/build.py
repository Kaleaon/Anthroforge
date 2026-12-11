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
from .errors import EXPORT_VALIDATION, LICENCE_TIER, GeometryError, LicenceError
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
from .sliders import (
    CouplingRegistry,
    ProvenanceSummary,
    SliderRegistry,
    is_attributed_licence,
    resolve_slider_provenance,
)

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
    conformance: str = "clean"
    licence_tier: str = "build"
    credits_path: str | None = None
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


def run_qa_gauntlet(
    glb_path: str | Path,
    *,
    role: str = "avatar",
    reference: str | Path | None = None,
) -> dict | None:
    """Run the QA gauntlet on one GLB and return its verdict summary,
    or None when the gauntlet is not available on this machine."""
    if not QA_GAUNTLET.is_file():
        return None
    import tempfile

    glb_path = Path(glb_path)
    cmd = [
        sys.executable,
        str(QA_GAUNTLET),
        str(glb_path),
        "--role",
        role,
    ]
    with tempfile.TemporaryDirectory() as td:
        out_dir = Path(td) / "results"
        cmd.extend(["--out", str(out_dir)])
        if reference is not None:
            cmd.extend(["--reference", str(reference)])
        proc = subprocess.run(
            cmd,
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
    # degenerate tris > 0.1%, reference-normal flips, or negative-volume
    # closed shells.
    status = data.get("status", {}) if isinstance(data, dict) else {}
    textures = data.get("textures", {}) if isinstance(data, dict) else {}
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
    out = {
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
    if reference is not None:
        out["reference_checked_faces"] = data.get("reference_checked_faces")
        out["reference_flipped_faces"] = ref_flipped
        out["reference_min_normal_dot"] = data.get("reference_min_normal_dot")
    return out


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
    include_anatomy_layers: bool = True,
) -> BuildReport:
    """Evaluate a character onto its body and head bases and export a GLB.

    Fail-closed defaults (APP_BLUEPRINT §11.0, §13):
    - ``strict=True`` blocks GLB creation whenever any face flips, collapses,
      or produces a non-positive body volume. Pass ``allow_broken=True`` for
      diagnostic exports (stamps ``asset.extras.conformance = "broken"``).
    - ``allow_study_tier=False`` blocks GLB creation whenever any active morph
      carries a ``study`` or ``reference`` licence tier. Pass
      ``allow_study_tier=True`` to opt into internal study exports (stamps
      ``conformance = "study"`` and writes ``CREDITS.txt``).
    """
    report, effective = evaluate_character(character, library)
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

    # 4. Conformance Stamp, Credits File, & Multi-Node GLB Export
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
        extras=asset_extras,
    )
    ref_pkg: Path | None = None
    if isinstance(base.record, dict) and base.record.get("package"):
        cand = library.bases.folder / str(base.record["package"])
        if cand.is_file():
            ref_pkg = cand
    qa = run_qa_gauntlet(glb, reference=ref_pkg) if run_qa else None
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
        conformance=conformance,
        licence_tier=prov.tier,
        credits_path=str(credits_file) if credits_file is not None else None,
        qa=qa,
    )
