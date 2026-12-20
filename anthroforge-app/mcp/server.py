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

_LIVE_TOOLS = frozenset({"validate_character", "export_run", "sliders_set"})
_SESSIONS: dict[str, object] = {}


def describe_tools() -> list[dict]:
    """The full §4.3 surface as descriptors."""
    return [
        {"name": name, "blueprint_row": row, "mvp": mvp,
         "status": "live" if name in _LIVE_TOOLS else "stub"}
        for row, name, mvp in _TOOLS
    ]


# ---------------------------------------------------------------------------
# Structured error envelopes (APP_BLUEPRINT §4.6 — no stack traces over wire)
# ---------------------------------------------------------------------------

def _error_envelope(
    code: str,
    message: str,
    *,
    details: dict | None = None,
    retryable: bool = False,
    suggestion: str = "",
) -> dict:
    return {
        "ok": False,
        "error": {
            "code": code,
            "message": message,
            "details": dict(details) if details is not None else {},
            "retryable": bool(retryable),
            "suggestion": suggestion,
        },
    }


def _exception_to_envelope(tool_name: str, exc: Exception) -> dict:
    from core.errors import (
        LICENCE_TIER,
        AnthroForgeError,
        BaseRecordError,
        GeometryError,
        LicenceError,
        SchemaError,
        UnknownSliderError,
        ValidationError,
    )

    if isinstance(exc, LicenceError):
        return _error_envelope(
            exc.code or LICENCE_TIER,
            str(exc),
            details={"tool": tool_name, "error_type": "LicenceError"},
            retryable=False,
            suggestion=(
                exc.recovery
                or "Remove study/reference-tier sliders or set allow_study_tier=true to opt in."
            ),
        )

    if isinstance(exc, ValidationError):
        errors = list(exc.report.errors) if getattr(exc, "report", None) else [str(exc)]
        has_part_error = any(
            "parts[" in err or "anatomy" in err or "pelvis.genital" in err or "body plan" in err
            for err in errors
        )
        code = "EXPORT_VALIDATION" if tool_name == "export_run" else (
            "PART_CONFLICT" if has_part_error else "BAD_INPUT"
        )
        return _error_envelope(
            code,
            str(exc),
            details={"tool": tool_name, "errors": errors},
            retryable=False,
            suggestion="Fix the reported slider or anatomy part errors and re-run validate_character.",
        )

    if isinstance(exc, SchemaError):
        code = "NOT_FOUND" if isinstance(exc.__cause__, FileNotFoundError) else "BAD_INPUT"
        return _error_envelope(
            code,
            str(exc),
            details={"tool": tool_name, "error_type": "SchemaError"},
            retryable=False,
            suggestion="Check the character record schema (format='anthroforge.character', version=1) and file path.",
        )

    if isinstance(exc, UnknownSliderError):
        return _error_envelope(
            "BAD_INPUT",
            str(exc),
            details={"tool": tool_name, "error_type": "UnknownSliderError"},
            retryable=False,
            suggestion="Use canonical slider IDs registered in library/sliders/.",
        )

    if isinstance(exc, GeometryError):
        return _error_envelope(
            "EXPORT_VALIDATION",
            str(exc),
            details={"tool": tool_name, "error_type": "GeometryError"},
            retryable=False,
            suggestion="Adjust extreme sliders or set strict=false to inspect geometry warnings.",
        )

    if isinstance(exc, (BaseRecordError, FileNotFoundError)):
        return _error_envelope(
            "NOT_FOUND",
            str(exc),
            details={"tool": tool_name, "error_type": type(exc).__name__},
            retryable=False,
            suggestion="Verify that the requested base, preset, or file path exists.",
        )

    if isinstance(exc, AnthroForgeError):
        return _error_envelope(
            "BAD_INPUT",
            str(exc),
            details={"tool": tool_name, "error_type": type(exc).__name__},
            retryable=False,
            suggestion="Check the input record and library definitions for malformed values.",
        )

    if isinstance(exc, ValueError):
        suggestion = (
            "Provide 'character' or 'path' plus an 'out' GLB destination path."
            if tool_name == "export_run"
            else "Provide either a 'character' record object or a 'path' to an .afchar.json file."
        )
        return _error_envelope(
            "BAD_INPUT",
            str(exc),
            details={"tool": tool_name},
            retryable=False,
            suggestion=suggestion,
        )

    return _error_envelope(
        "JOB_FAILED",
        f"Tool {tool_name!r} failed: {exc}",
        details={"tool": tool_name, "error_type": type(exc).__name__},
        retryable=False,
        suggestion="Verify the tool arguments and retry.",
    )


# ---------------------------------------------------------------------------
# Live handlers — argument marshalling only; all logic is core.build.
# ---------------------------------------------------------------------------

def _character_from_args(arguments: dict):
    from core.character import Character

    if "character" in arguments:
        return Character.from_dict(arguments["character"])
    if "path" in arguments:
        return Character.load(arguments["path"])
    raise ValueError("tool arguments need a 'character' record or a 'path' to one")


def _validate_character(arguments: dict) -> dict:
    """#27: validate a character (sliders + anatomy parts) + return its effective vector."""
    from core.anatomy import validate_character_anatomy
    from core.build import (
        Library,
        _character_adult_enabled,
        _character_body_plan,
        _merge_warnings,
        evaluate_character,
    )

    character = _character_from_args(arguments)
    library = Library.load_cached()
    adult_arg = arguments.get("adult_content_enabled")
    adult_enabled = _character_adult_enabled(
        character, bool(adult_arg) if adult_arg is not None else None
    )
    body_plan = arguments.get("body_plan")
    strict_parts = bool(arguments.get("strict_parts", True))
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
    adult_arg = arguments.get("adult_content_enabled")
    report = build_character(
        character, library,
        out_path=Path(out),
        belly_variant=arguments.get("belly_variant"),
        strict=bool(arguments.get("strict", True)),
        allow_broken=bool(arguments.get("allow_broken", False)),
        allow_study_tier=bool(arguments.get("allow_study_tier", False)),
        run_qa=bool(arguments.get("run_qa", True)),
        adult_content_enabled=bool(adult_arg) if adult_arg is not None else None,
        body_plan=arguments.get("body_plan"),
        strict_parts=bool(arguments.get("strict_parts", True)),
        include_anatomy_layers=bool(arguments.get("include_anatomy_layers", True)),
        include_morphs=(
            bool(arguments["include_morphs"])
            if "include_morphs" in arguments and arguments["include_morphs"] is not None
            else None
        ),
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


def _sliders_set(arguments: dict) -> dict:
    """#8: incrementally update sliders in a stateful CharacterSession and
    return updated effective sliders, warnings, and regional fold counts."""
    from core.build import CharacterSession, Library

    updates = arguments.get("sliders")
    if not isinstance(updates, dict):
        raise ValueError("sliders_set needs a 'sliders' mapping of slider_id -> float")

    session_id = arguments.get("session_id")
    session = _SESSIONS.get(session_id) if session_id else None
    if session is None:
        character = _character_from_args(arguments)
        session = CharacterSession(
            character,
            Library.load_cached(),
            belly_variant=arguments.get("belly_variant"),
            include_anatomy_layers=bool(arguments.get("include_anatomy_layers", True)),
        )
        session_id = session_id or character.id
        _SESSIONS[session_id] = session

    res = session.set_sliders(
        updates,
        check_folds=bool(arguments.get("check_folds", True)),
    )
    return {
        "ok": res.ok,
        "session_id": session_id,
        "character_id": res.character_id,
        "base_id": res.base_id,
        "effective_sliders": res.effective_sliders,
        "derived": res.derived,
        "applied": res.applied,
        "unapplied": res.unapplied,
        "warnings": res.warnings,
        "flips_body": res.flips_body,
        "flips_all": res.flips_all,
        "min_body_dot": res.min_body_dot,
        "elapsed_ms": res.elapsed_ms,
        "incremental": res.incremental,
        "affected_faces": res.affected_faces,
        "provenance": res.provenance,
    }


_HANDLERS = {
    "validate_character": _validate_character,
    "export_run": _export_run,
    "sliders_set": _sliders_set,
}


def call_tool(name: str, arguments: dict | None = None) -> dict:
    """Dispatch. Live tools delegate to the Core Service; unknown tools,
    stubs, bad arguments, and Core errors return structured JSON error
    envelopes per APP_BLUEPRINT §4.6 without leaking stack traces."""
    if name not in TOOL_NAMES:
        return _error_envelope(
            "NOT_FOUND",
            f"unknown MCP tool: {name!r}",
            details={"tool": name, "live_tools": sorted(_LIVE_TOOLS)},
            retryable=False,
            suggestion="Call describe_tools() for valid tool names; live tools are validate_character and export_run.",
        )
    handler = _HANDLERS.get(name)
    if handler is None:
        return _error_envelope(
            "NOT_IMPLEMENTED",
            (
                f"MCP tool {name!r} is a stub: the stdio transport and Core Service "
                "handlers land in Phase 1 (APP_BLUEPRINT §15). The Core API it will "
                "wrap lives in the `core` package."
            ),
            details={"tool": name, "status": "stub", "live_tools": sorted(_LIVE_TOOLS)},
            retryable=False,
            suggestion="Use validate_character or export_run, or call the Python `core` package directly.",
        )
    if arguments is not None and not isinstance(arguments, dict):
        return _error_envelope(
            "BAD_INPUT",
            "tool arguments must be a JSON object",
            details={"tool": name, "received_type": type(arguments).__name__},
            retryable=False,
            suggestion="Pass a dictionary of named arguments for this tool.",
        )
    try:
        return handler(arguments or {})
    except Exception as exc:
        return _exception_to_envelope(name, exc)
