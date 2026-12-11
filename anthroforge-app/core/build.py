"""The build service — a character, evaluated end to end.

Pipeline (the composition doctrine, MUSCLE_TISSUE_MODEL.md):

    character record
      -> validate against the slider registry (unknown ids are errors)
      -> couplings: raw vector -> effective vector + derived quantities
      -> geometry: every effective slider with an instance on the
         character's base contributes its field at its effective value
         (sliders without an instance are reported, never faked)
      -> fold gate over body faces (0 flips is the lineage's hard gate;
         flips are reported, and ``strict`` turns them into an error)
      -> GLB export (core.geometry.write_glb)
      -> QA gauntlet (anthroforge-v2/qa-gauntlet/validate_glb.py) when
         available: parse / NaN / degenerate / scale verdicts ride back
         on the report.

This module is the Core Service the MCP tools wrap (APP_BLUEPRINT §4:
the MCP server contains no implementation; it calls this).
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .bases import BasePackage, BaseRegistry
from .character import Character
from .errors import GeometryError
from .fur import FurLibrary
from .geometry import (
    build_gltf_material_spec,
    compute_vertex_normals,
    degenerate_face_mask,
    export_positions,
    face_normals,
    load_instance,
    signed_volume,
    write_glb,
)
from .markings import bake_character_surface_maps, generate_eye_texture_png
from .materials import MaterialRegistry, is_hex_color
from .sliders import CouplingRegistry, SliderRegistry

APP_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = APP_ROOT.parent
DEFAULT_LIBRARY = APP_ROOT / "library"
QA_GAUNTLET = WORKSPACE_ROOT / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py"


@dataclass
class Library:
    """The registries a build needs, loaded from one library."""

    sliders: SliderRegistry
    couplings: CouplingRegistry
    bases: BaseRegistry
    materials: MaterialRegistry | None = None
    fur: FurLibrary | None = None

    @classmethod
    def load(cls, library: str | Path = DEFAULT_LIBRARY) -> Library:
        library = Path(library)
        materials_dir = library / "materials"
        fur_dir = library / "fur"
        return cls(
            sliders=SliderRegistry.from_folder(library / "sliders"),
            couplings=CouplingRegistry.from_folder(library / "couplings"),
            bases=BaseRegistry(library / "bases"),
            materials=(
                MaterialRegistry.from_folder(materials_dir)
                if materials_dir.is_dir()
                else None
            ),
            fur=FurLibrary(fur_dir) if fur_dir.is_dir() else None,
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
    flips_body: int | None = None
    flips_all: int | None = None
    min_body_dot: float | None = None   # thinnest body fold-gate margin
    min_all_dot: float | None = None    # thinnest full-mesh fold-gate margin
    base_degenerate_faces: int | None = None
    degenerate_faces: int | None = None
    new_degenerate_faces: int | None = None
    body_volume_m3: float | None = None
    nonfinite_vertices: int = 0
    material_ids: list[str] = field(default_factory=list)
    marking_layers: list[str] = field(default_factory=list)
    embedded_textures: int = 0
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


def evaluate_character(character: Character, library: Library):
    """Vector half of the pipeline: validate + couple. Returns
    (ValidationReport, EffectiveVector)."""
    report = character.validate(
        library.sliders,
        materials=library.materials,
        fur=library.fur,
    )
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
            # QA never ran, so nothing about this GLB was verified:
            # the report must block, not silently pass (BuildReport.ok
            # keys off qa["blocked"]).
            return {"error": (proc.stderr or proc.stdout or "gauntlet produced no result")[-500:],
                    "blocked": True}
        data = json.loads(results[0].read_text(encoding="utf-8"))
    # Gauntlet report shape: flat fields + a `status` dict whose values
    # are ok / warn / fail per gate (parse, skin, contract, morphs,
    # textures, geometry, winding, scale, uvs, tangents, materials).
    # The block list (qa-gauntlet REPORT.md): parse failure, NaN/Inf verts,
    # external texture URIs, degenerate tris > 0.1%, invalid UVs/tangents/
    # materials, or negative-volume closed shells.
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


def _extract_group_submesh(
    positions: np.ndarray,
    normals: np.ndarray,
    triangles: np.ndarray,
    uv_triangles: np.ndarray,
    face_mask: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Extract a compact (positions, normals, local_tris, uv_tris) submesh for a face mask."""
    sub_tris_global = triangles[face_mask]
    sub_uv_tris = uv_triangles[face_mask]
    used_verts, inv = np.unique(sub_tris_global.ravel(), return_inverse=True)
    sub_pos = positions[used_verts]
    sub_nrm = normals[used_verts]
    sub_tris = inv.reshape(-1, 3)
    return sub_pos, sub_nrm, sub_tris, sub_uv_tris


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
) -> tuple[list[dict], list[dict], list[str], list[str], int]:
    """Assemble UV-split primitives, calibrated PBR material specs, and embedded PNG maps."""
    assert library.materials is not None
    assert base.uvs is not None and base.uv_triangles is not None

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

    if "body" in base.face_group_names:
        body_mask = base.face_group_mask("body")
        b_pos, b_nrm, b_tris, b_uv_tris = _extract_group_submesh(
            positions, canonical_normals, export_triangles, export_uv_triangles, body_mask
        )
        primitives.append(
            {
                "positions": b_pos,
                "normals": b_nrm,
                "triangles": b_tris,
                "uvs": base.uvs,
                "uv_triangles": b_uv_tris,
                "material": 0,
            }
        )

        # Eyes primitive (helper-l-eye + helper-r-eye)
        if "helper-l-eye" in base.face_group_names and "helper-r-eye" in base.face_group_names:
            eye_mask = base.face_group_mask("helper-l-eye") | base.face_group_mask("helper-r-eye")
            if np.any(eye_mask):
                e_pos, e_nrm, e_tris, e_uv_tris = _extract_group_submesh(
                    positions, canonical_normals, export_triangles, export_uv_triangles, eye_mask
                )
                used_uv_idx, uv_inv = np.unique(e_uv_tris.ravel(), return_inverse=True)
                raw_eye_uv = base.uvs[used_uv_idx].astype(np.float64)
                uv_lo = raw_eye_uv.min(axis=0)
                uv_span = np.maximum(raw_eye_uv.max(axis=0) - uv_lo, 1e-6)
                norm_eye_uv = (0.05 + 0.90 * (raw_eye_uv - uv_lo) / uv_span).astype(np.float32)
                local_e_uv_tris = uv_inv.reshape(-1, 3)

                corner_pos = e_pos[e_tris.ravel()]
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
                t_pos, t_nrm, t_tris, t_uv_tris = _extract_group_submesh(
                    positions, canonical_normals, export_triangles, export_uv_triangles, teeth_mask
                )
                primitives.append(
                    {
                        "positions": t_pos,
                        "normals": t_nrm,
                        "triangles": t_tris,
                        "uvs": base.uvs,
                        "uv_triangles": t_uv_tris,
                        "material": teeth_idx,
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
                m_pos, m_nrm, m_tris, m_uv_tris = _extract_group_submesh(
                    positions, canonical_normals, export_triangles, export_uv_triangles, tongue_mask
                )
                primitives.append(
                    {
                        "positions": m_pos,
                        "normals": m_nrm,
                        "triangles": m_tris,
                        "uvs": base.uvs,
                        "uv_triangles": m_uv_tris,
                        "material": mouth_idx,
                    }
                )
    else:
        primitives.append(
            {
                "positions": positions,
                "normals": canonical_normals,
                "triangles": export_triangles,
                "uvs": base.uvs,
                "uv_triangles": export_uv_triangles,
                "material": 0,
            }
        )

    return primitives, materials_out, material_ids, baked.layer_ids, embedded_tex_count


def build_character(
    character: Character,
    library: Library,
    *,
    out_path: str | Path,
    belly_variant: str | None = None,
    strict: bool = False,
    run_qa: bool = True,
    texture_size: int | None = None,
) -> BuildReport:
    """Evaluate a character onto its base and export a self-contained PBR GLB.

    Raises ValidationError (via the report) when the character names
    sliders, materials, or fur profiles the registries do not hold;
    GeometryError when an instance is malformed or (with ``strict``)
    when the fold gate fails.
    """
    report, effective = evaluate_character(character, library)
    report.raise_if_errors()

    base_id = BaseRegistry.resolve(character.base.get("body", ""))
    base = library.bases.load(base_id)
    positions = base.positions.copy()
    applied: list[str] = []
    unapplied: list[str] = []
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

    material_ids: list[str] = []
    marking_layers: list[str] = []
    embedded_textures = 0
    if base.has_uvs and base.uv_triangles is not None:
        # write_glb converts Frame-1 [x, depth, height] -> glTF [x, +Y, +Z]
        # without reversing triangle indices, restoring outward right-handed winding.
        canonical_normals = compute_vertex_normals(export_positions(positions), base.triangles)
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
                )
            )
            glb = write_glb(
                out_path,
                positions,
                base.triangles,
                primitives=prims,
                materials=gltf_mats,
            )
        else:
            glb = write_glb(
                out_path,
                positions,
                base.triangles,
                normals=canonical_normals,
                uvs=base.uvs,
                uv_triangles=base.uv_triangles,
            )
    else:
        glb = write_glb(out_path, positions, base.triangles)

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
        flips_body=flips_body,
        flips_all=flips_all,
        min_body_dot=min_body_dot,
        min_all_dot=min_all_dot,
        base_degenerate_faces=base_degenerate_faces,
        degenerate_faces=degenerate_faces,
        new_degenerate_faces=new_degenerate_faces,
        body_volume_m3=body_volume_m3,
        nonfinite_vertices=nonfinite_vertices,
        material_ids=material_ids,
        marking_layers=marking_layers,
        embedded_textures=embedded_textures,
        glb_path=str(glb),
        qa=qa,
    )
