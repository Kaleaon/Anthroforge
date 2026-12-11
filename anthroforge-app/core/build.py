"""The build service — a character, evaluated end to end.

Pipeline (the composition doctrine, MUSCLE_TISSUE_MODEL.md):

    character record
      -> validate against the slider registry (unknown ids are errors)
         and anatomy part library (plan_fit, sockets, adult_content_enabled)
      -> couplings: raw vector -> effective vector + derived quantities
      -> geometry: every effective slider with an instance on the
         character's base contributes its field at its effective value
         (sliders without an instance are reported, never faked)
      -> fold gate over body faces in float64 (0 flips is the lineage's
         hard gate; flips are reported, and ``strict`` turns them into
         an error)
      -> skinned GLB export (core.geometry.write_glb): single-armature
         36-bone CONTRACT_BONES skin, JOINTS_0, WEIGHTS_0, active morph
         targets, and assembled character.parts primitives
      -> QA gauntlet (anthroforge-v2/qa-gauntlet/validate_glb.py) when
         available: parse / skin / contract / morphs / geometry / scale
         verdicts ride back on the report.

This module is the Core Service the MCP tools wrap (APP_BLUEPRINT §4:
the MCP server contains no implementation; it calls this).
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .anatomy import AnatomyLibrary, validate_character_anatomy
from .bases import BaseRegistry
from .character import Character
from .errors import GeometryError
from .geometry import (
    degenerate_face_mask,
    export_positions,
    face_normals,
    load_instance,
    signed_volume,
    write_glb,
)
from .rig import (
    RigSpec,
    assemble_part_primitives,
    clean_nondegenerate_triangles,
    compute_seam_unified_weights,
    frame1_delta_to_gltf_yup,
    frame1_to_gltf_yup,
)
from .sliders import ClampWarning, CouplingRegistry, SliderRegistry

APP_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = APP_ROOT.parent
DEFAULT_LIBRARY = APP_ROOT / "library"
V2_PARTS_ROOT = WORKSPACE_ROOT / "anthroforge-v2"
QA_GAUNTLET = WORKSPACE_ROOT / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py"


@dataclass
class Library:
    """The four registries a build needs, loaded from one library."""

    sliders: SliderRegistry
    couplings: CouplingRegistry
    bases: BaseRegistry
    anatomy: AnatomyLibrary = field(default_factory=AnatomyLibrary)

    @classmethod
    def load(cls, library: str | Path = DEFAULT_LIBRARY) -> Library:
        library = Path(library)
        part_folders: list[Path] = []
        if (library / "parts").is_dir():
            part_folders.append(library / "parts")
        if library.resolve() == DEFAULT_LIBRARY.resolve() and V2_PARTS_ROOT.is_dir():
            part_folders.append(V2_PARTS_ROOT)
        anatomy = (
            AnatomyLibrary.from_folders(part_folders, require_mesh_files=True)
            if part_folders
            else AnatomyLibrary()
        )
        return cls(
            sliders=SliderRegistry.from_folder(library / "sliders"),
            couplings=CouplingRegistry.from_folder(library / "couplings"),
            bases=BaseRegistry(library / "bases"),
            anatomy=anatomy,
        )


@dataclass
class BuildReport:
    """Everything a build established, in one inspectable object."""

    character_id: str
    base_id: str
    effective_sliders: dict[str, float]
    derived: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    applied: list[str] = field(default_factory=list)       # slider ids with geometry
    unapplied: list[str] = field(default_factory=list)     # effective, no instance on base
    assembled_parts: list[dict[str, Any]] = field(default_factory=list)
    unapplied_parts: list[dict[str, Any]] = field(default_factory=list)
    flips_body: int | None = None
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
            and self.flips_all in (0, None)
            and self.new_degenerate_faces in (0, None)
            and self.nonfinite_vertices == 0
            and (self.body_volume_m3 is None or self.body_volume_m3 > 0.0)
            and not (self.qa and self.qa.get("blocked"))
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
    report = character.validate(library.sliders)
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
        "skin": data.get("skin"),
        "morph_targets_total": data.get("morph_targets_total"),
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


def build_character(
    character: Character,
    library: Library,
    *,
    out_path: str | Path,
    belly_variant: str | None = None,
    strict: bool = False,
    run_qa: bool = True,
    adult_content_enabled: bool = False,
    body_plan: str | None = None,
) -> BuildReport:
    """Evaluate a character onto its base, assemble parts, and export a 36-bone skinned GLB.

    Raises ValidationError (via the report) when the character names
    sliders or anatomy parts that fail validation; GeometryError when
    an instance is malformed or (with ``strict``) when the fold gate fails.
    """
    resolved_plan = _character_body_plan(character, body_plan)
    report, effective = evaluate_character(
        character,
        library,
        adult_content_enabled=adult_content_enabled,
        body_plan=resolved_plan,
        strict_parts=strict,
    )
    report.raise_if_errors()

    anat = validate_character_anatomy(
        character.parts,
        library.anatomy,
        body_plan=resolved_plan,
        adult_content_enabled=adult_content_enabled,
        strict_unknown=strict,
    )

    base_id = BaseRegistry.resolve(character.base.get("body", ""))
    base = library.bases.load(base_id)

    # Keep full float64 precision for composed positions and fold-gate checks
    positions = base.positions.copy()
    applied: list[str] = []
    unapplied: list[str] = []
    morph_targets: list[dict[str, Any]] = []
    morph_weights: list[float] = []
    instance_warnings: list[str] = []
    for sid in sorted(effective.sliders):
        value = effective.sliders[sid]
        if abs(value) < 1e-12:
            continue
        rec = library.sliders.find(sid)
        instance = (rec.instances or {}).get(base.id) if rec else None
        if instance is None:
            unapplied.append(sid)
            continue
        variant = belly_variant if sid == "body.belly.protrusion" else None
        fld = load_instance(sid, instance, base.id, base.n_verts,
                            WORKSPACE_ROOT, variant=variant,
                            source_verts=base.source_n_verts)
        applied_value, cap_warning = fld.clamp(value)
        if cap_warning is not None:
            instance_warnings.append(cap_warning)
        positions = positions + fld.at(applied_value)
        applied.append(sid)

        # Export active float32 morph targets (LIN + SAG when gravity-coupled)
        # with weight=0.0 on the baked composed mesh so viewers/FBX import
        # the exact evaluated geometry AND retain the named BlendShapes.
        if fld.sag is not None:
            morph_targets.append({
                "name": f"{sid}__LIN",
                "positions": frame1_delta_to_gltf_yup(fld.linear).astype(np.float32),
            })
            morph_weights.append(0.0)
            morph_targets.append({
                "name": f"{sid}__SAG",
                "positions": frame1_delta_to_gltf_yup(fld.sag).astype(np.float32),
            })
            morph_weights.append(0.0)
        else:
            morph_targets.append({
                "name": sid,
                "positions": frame1_delta_to_gltf_yup(fld.linear).astype(np.float32),
            })
            morph_weights.append(0.0)

    # If no active slider geometry was applied, still expose the base's primary
    # morph target at weight 0.0 when available so exported GLBs carry a valid morph block.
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

    nonfinite_vertices = int((~np.isfinite(positions).all(axis=1)).sum())
    if nonfinite_vertices:
        raise GeometryError(
            f"build of character {character.id!r} on base {base.id!r}: "
            f"{nonfinite_vertices} vertices contain NaN or infinity"
        )
    base_normals = face_normals(base.positions, base.triangles)
    mesh_normals = face_normals(positions, base.triangles)
    base_degenerate = degenerate_face_mask(base.positions, base.triangles)
    mesh_degenerate = degenerate_face_mask(positions, base.triangles)
    dots = np.einsum("ij,ij->i", base_normals, mesh_normals)
    body_dots = dots[base.body_face_mask]
    flips_body = int((body_dots < 0).sum())
    flips_all = int((dots < 0).sum())
    min_body_dot = float(body_dots.min()) if len(body_dots) else None
    min_all_dot = float(dots.min()) if len(dots) else None
    base_degenerate_faces = int(base_degenerate.sum())
    degenerate_faces = int(mesh_degenerate.sum())
    new_degenerate_faces = int((mesh_degenerate & ~base_degenerate).sum())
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

    # Convert to glTF Y-up metres for rigged export (using neutral body floor as Y=0)
    z_slice = base.positions[:base.body_end, 2] if base.body_end > 0 else base.positions[:, 2]
    z_floor = float(z_slice.min()) if len(z_slice) else 0.0
    base_yup, _ = frame1_to_gltf_yup(base.positions, z_floor=z_floor)
    pos_yup, _ = frame1_to_gltf_yup(positions, z_floor=z_floor)
    export_tris = clean_nondegenerate_triangles(pos_yup, base.triangles)

    rig = RigSpec.canonical()
    # Evaluate skin weights on neutral Y-up bind coordinates so seam weights stay invariant
    joints_0, weights_0 = compute_seam_unified_weights(base_yup, rig)
    skin_dict = rig.to_skin_dict(joints_0, weights_0)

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

    glb = write_glb(
        out_path,
        pos_yup,
        export_tris,
        skin=skin_dict,
        morph_targets=morph_targets,
        morph_weights=morph_weights,
        extra_primitives=extra_primitives,
        convert_frame1=False,
    )
    qa = run_qa_gauntlet(glb) if run_qa else None
    warnings = _merge_warnings(report, effective) + instance_warnings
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
        effective_sliders=dict(effective.sliders),
        derived=dict(effective.derived),
        warnings=warnings,
        applied=applied,
        unapplied=unapplied,
        assembled_parts=assembled_parts,
        unapplied_parts=list(anat.unapplied_parts),
        flips_body=flips_body,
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
