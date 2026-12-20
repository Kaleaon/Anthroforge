"""MCP tool-surface catalogue (stub transport — handlers land here).

The 28 tools of APP_BLUEPRINT §4.3, named exactly as specced there.
Phase 1 (MVP, blueprint §15) ships tools #1–10, #18–21, #25 and #27
over stdio; the rest follow in their phases. Entries stay marked
``status: "stub"`` until their handler is wired to the Core Service —
this module deliberately contains no MCP SDK dependency and no
business logic, per the §4 design rule ("the MCP server contains no
implementation"): handlers only marshal arguments into Core Service
calls (core/build.py) and marshal results back.

Live since the Nov 12, 2026 integration pass (INTEGRATION.md):
``validate_character`` (#27) and ``export_run`` (#20).
"""

from __future__ import annotations

from pathlib import Path

# (blueprint §4.3 row, tool name, in Phase-1 MVP scope?)
_TOOLS: list[tuple[int, str, bool]] = [
    # Character lifecycle
    (1, "character_create", True),
    (2, "character_load", True),
    (3, "character_save", True),
    (4, "character_share_code", True),
    (5, "character_duplicate", True),
    (5, "character_delete", True),
    # Shaping
    (6, "sliders_list", True),
    (7, "sliders_get", True),
    (8, "sliders_set", True),
    (9, "preset_apply", True),
    (10, "blend_set", True),
    (11, "anatomy_inspect", False),
    # Parts & teeth
    (12, "parts_search", False),
    (13, "part_equip", False),
    (14, "part_remove", False),
    (15, "teeth_set", False),
    # Fur & materials
    (16, "fur_set", False),
    (17, "material_set", False),
    (18, "library_search", True),
    # Render, export, jobs
    (19, "render_preview", True),
    (20, "export_run", True),
    (21, "jobs_list", True),
    (21, "job_get", True),
    (21, "job_cancel", True),
    # Learning pipeline
    (22, "intake_import", False),
    (23, "intake_learn", False),
    (24, "intake_finalize", False),
    # System
    (25, "app_status", True),
    (26, "rig_get", False),
    (27, "validate_character", True),
    (28, "undo", False),
    (28, "redo", False),
]

TOOL_NAMES: list[str] = [name for _, name, _ in _TOOLS]
MVP_TOOL_NAMES: list[str] = [name for _, name, mvp in _TOOLS if mvp]

_LIVE_TOOLS = frozenset({
    "character_load",
    "character_share_code",
    "preset_apply",
    "blend_set",
    "validate_character",
    "export_run",
})


def describe_tools() -> list[dict]:
    """The full §4.3 surface as descriptors."""
    return [
        {"name": name, "blueprint_row": row, "mvp": mvp,
         "status": "live" if name in _LIVE_TOOLS else "stub"}
        for row, name, mvp in _TOOLS
    ]


# ---------------------------------------------------------------------------
# Live handlers — argument marshalling only; all logic is core.build.
# ---------------------------------------------------------------------------

def _presets_dir() -> Path:
    from core.build import DEFAULT_LIBRARY
    return DEFAULT_LIBRARY / "presets"


def _resolve_preset(preset_id: str) -> "Character":
    from core.character import Character

    if not isinstance(preset_id, str) or not preset_id.strip():
        raise ValueError("preset_id must be a non-empty string")
    raw = preset_id.strip()
    p = Path(raw)
    if p.is_file():
        return Character.load(p)
    presets_dir = _presets_dir()
    stem = raw.removeprefix("chr_preset_").removesuffix(".afchar.json")
    candidate = presets_dir / f"{stem}.afchar.json"
    if candidate.is_file():
        return Character.load(candidate)
    raise ValueError(f"unknown preset_id: {preset_id!r}")


def _character_from_args(arguments: dict):
    from core import sharecode
    from core.character import Character

    if "character" in arguments:
        val = arguments["character"]
        if isinstance(val, dict):
            return Character.from_dict(val)
        if isinstance(val, str):
            s = val.strip()
            if s.startswith("AF1-"):
                return sharecode.decode(s)
            p = Path(s)
            if p.is_file():
                return Character.load(p)
            return _resolve_preset(s)
        raise ValueError("'character' must be a character dict, AF1- share code, preset id, or file path")
    if "share_code" in arguments:
        return sharecode.decode(arguments["share_code"])
    if "path" in arguments:
        return Character.load(arguments["path"])
    if "preset_id" in arguments:
        return _resolve_preset(arguments["preset_id"])
    raise ValueError("tool arguments need a 'character' record, 'share_code', 'preset_id', or 'path'")


def _character_load(arguments: dict) -> dict:
    """#2: load/decode a character from path, dict, preset id, or AF1- share code."""
    from core.build import Library, _merge_warnings, evaluate_character

    character = _character_from_args(arguments)
    library = Library.load()
    report, effective = evaluate_character(character, library)
    species = (character.species_preset or {}).get("preset") \
        or (character.species_preset or {}).get("preset_id") \
        or (character.species_preset or {}).get("species") \
        or character.identity.get("species")
    return {
        "ok": report.ok,
        "character": character.to_dict(),
        "summary": {
            "id": character.id,
            "name": character.name,
            "base": dict(character.base),
            "species": species,
            "sliders_count": len(character.sliders),
            "parts_count": len(character.parts),
        },
        "errors": report.errors,
        "warnings": _merge_warnings(report, effective),
    }


def _character_share_code(arguments: dict) -> dict:
    """#4: encode a character record into its portable AF1- share code."""
    from core import sharecode

    character = _character_from_args(arguments)
    code = sharecode.encode(character)
    return {
        "character_id": character.id,
        "share_code": code,
        "length": len(code),
    }


def _preset_apply(arguments: dict) -> dict:
    """#9: merge a preset into a character with optional weight (0..1) and sections."""
    from core.build import Library, _merge_warnings, evaluate_character

    character = _character_from_args(arguments)
    preset_id = arguments.get("preset_id")
    if not preset_id:
        raise ValueError("preset_apply needs a 'preset_id'")
    preset = _resolve_preset(preset_id)
    weight = arguments.get("weight", 1.0)
    sections = arguments.get("sections")
    diff = character.merge_sections(preset, sections=sections, weight=weight)
    library = Library.load()
    report, effective = evaluate_character(character, library)
    return {
        "ok": report.ok,
        "preset_id": preset.id,
        "character": character.to_dict(),
        "diff": diff,
        "errors": report.errors,
        "warnings": _merge_warnings(report, effective),
    }


def _blend_set(arguments: dict) -> dict:
    """#10: apply body_composition triangle or species_poles blend onto a character."""
    from core.build import Library, _merge_warnings, evaluate_character
    from core.character import blend_body_composition, blend_species_poles

    character = _character_from_args(arguments)
    space = arguments.get("space")
    if space == "body_composition":
        result = blend_body_composition(
            character,
            point=arguments.get("point"),
            weights=arguments.get("weights"),
        )
    elif space == "species_poles":
        weights = arguments.get("weights")
        if not isinstance(weights, dict) or not weights:
            raise ValueError("species_poles blend needs a non-empty 'weights' mapping")
        poles = {pid: _resolve_preset(pid) for pid in weights}
        result = blend_species_poles(character, weights=weights, poles=poles)
    else:
        raise ValueError(
            f"unsupported blend space {space!r} (expected 'body_composition' or 'species_poles')"
        )
    library = Library.load()
    report, effective = evaluate_character(character, library)
    return {
        "ok": report.ok,
        "space": space,
        "blend": result,
        "character": character.to_dict(),
        "sliders": dict(character.sliders),
        "effective_sliders": effective.sliders,
        "derived": effective.derived,
        "errors": report.errors,
        "warnings": _merge_warnings(report, effective),
    }


def _validate_character(arguments: dict) -> dict:
    """#27: validate a character (sliders + anatomy parts) + return its effective vector."""
    from core.anatomy import validate_character_anatomy
    from core.build import Library, _character_body_plan, _merge_warnings, evaluate_character

    character = _character_from_args(arguments)
    library = Library.load_cached()
    adult_enabled = bool(arguments.get("adult_content_enabled", False))
    body_plan = arguments.get("body_plan")
    strict_parts = bool(arguments.get("strict_parts", False))
    report, effective = evaluate_character(
        character,
        library,
        adult_content_enabled=adult_enabled,
        body_plan=body_plan,
        strict_parts=strict_parts,
    )
    prov = report.provenance_summary
    anat = validate_character_anatomy(
        character.parts,
        library.anatomy,
        body_plan=_character_body_plan(character, body_plan),
        adult_content_enabled=adult_enabled,
        strict_unknown=strict_parts,
    )
    return {
        "ok": report.ok,
        "errors": report.errors,
        "warnings": _merge_warnings(report, effective),
        "effective_sliders": effective.sliders,
        "derived": effective.derived,
        "licence_tier": prov.tier if prov is not None else "build",
        "study_sliders": list(prov.study_sliders) if prov is not None else [],
        "resolved_parts": anat.resolved_parts,
        "unapplied_parts": anat.unapplied_parts,
    }


def _export_run(arguments: dict) -> dict:
    """#20: evaluate a character onto its base, assemble validated parts,
    export a 36-bone skinned GLB, and run the QA gauntlet. Arguments:
    'character' (record) or 'path' (.afchar.json), 'out' (GLB path),
    optional 'belly_variant' ('contact'), 'strict' (default true; fold gate
    raises), 'allow_broken' (default false; diagnostic override),
    'allow_study_tier' (default false; opt-in for study-only morphs),
    'run_qa' (default true)."""
    from core.build import Library, build_character

    character = _character_from_args(arguments)
    out = arguments.get("out")
    if not out:
        raise ValueError("export_run needs an 'out' GLB path")
    library = Library.load_cached()
    report = build_character(
        character, library,
        out_path=Path(out),
        belly_variant=arguments.get("belly_variant"),
        strict=bool(arguments.get("strict", True)),
        allow_broken=bool(arguments.get("allow_broken", False)),
        allow_study_tier=bool(arguments.get("allow_study_tier", False)),
        run_qa=bool(arguments.get("run_qa", True)),
        adult_content_enabled=bool(arguments.get("adult_content_enabled", False)),
        body_plan=arguments.get("body_plan"),
        include_anatomy_layers=bool(arguments.get("include_anatomy_layers", True)),
        profile=str(arguments.get("profile", "glb")),
    )
    return {
        "ok": report.ok,
        "character_id": report.character_id,
        "base_id": report.base_id,
        "head_base_id": report.head_base_id,
        "glb_path": report.glb_path,
        "conformance": report.conformance,
        "licence_tier": report.licence_tier,
        "credits_path": report.credits_path,
        "export_profile": report.export_profile,
        "export_report": report.export_report,
        "applied": report.applied,
        "unapplied": report.unapplied,
        "assembled_parts": report.assembled_parts,
        "unapplied_parts": report.unapplied_parts,
        "flips_body": report.flips_body,
        "flips_head": report.flips_head,
        "flips_all": report.flips_all,
        "material_ids": report.material_ids,
        "marking_layers": report.marking_layers,
        "embedded_textures": report.embedded_textures,
        "derived": report.derived,
        "warnings": report.warnings,
        "qa": report.qa,
    }


_HANDLERS = {
    "character_load": _character_load,
    "character_share_code": _character_share_code,
    "preset_apply": _preset_apply,
    "blend_set": _blend_set,
    "validate_character": _validate_character,
    "export_run": _export_run,
}


def call_tool(name: str, arguments: dict | None = None) -> dict:
    """Dispatch. Live tools delegate to the Core Service; the rest
    raise until their phase wires them — loudly, never silently."""
    if name not in TOOL_NAMES:
        raise KeyError(f"unknown MCP tool: {name!r}")
    handler = _HANDLERS.get(name)
    if handler is None:
        raise NotImplementedError(
            f"MCP tool {name!r} is a stub: the stdio transport and Core Service "
            "handlers land in Phase 1 (APP_BLUEPRINT §15). The Core API it will "
            "wrap lives in the `core` package."
        )
    return handler(arguments or {})
