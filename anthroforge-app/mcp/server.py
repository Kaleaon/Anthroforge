"""AnthroForge MCP server — live tool surface + stdlib JSON-RPC 2.0 stdio transport.

Per APP_BLUEPRINT §4, the MCP server contains no business logic of its own:
handlers only marshal arguments into Core Service calls (``core.build``) and
marshal results (or structured §4.6 error envelopes) back.

Tool discovery (``list_tools`` / ``describe_tools``) advertises only live,
working tools to connected agents and hides unimplemented blueprint stubs.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from core.errors import (
    AnthroForgeError,
    BaseRecordError,
    GeometryError,
    LICENCE_TIER,
    LicenceError,
    SchemaError,
    ValidationError,
)

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "anthroforge-mcp", "version": "0.1.0"}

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
    # Body plans (BODY_PLANS.md §3.1 / §3.6)
    (29, "plan_inspect", True),
    (30, "plan_switch", True),
]

TOOL_NAMES: list[str] = [name for _, name, _ in _TOOLS]
MVP_TOOL_NAMES: list[str] = [name for _, name, mvp in _TOOLS if mvp]

_LIVE_TOOLS = frozenset({
    "validate_character",
    "export_run",
    "sliders_set",
    "character_save",
    "undo",
    "redo",
    "plan_inspect",
    "plan_switch",
})
LIVE_TOOL_NAMES: list[str] = [name for _, name, _ in _TOOLS if name in _LIVE_TOOLS]
_SESSIONS: dict[str, object] = {}

_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "character_save": {
        "description": (
            "Atomically save a character record to a .afchar.json file and "
            "append a commit entry to its sidecar journal for persistent undo/redo."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Destination path for the .afchar.json character file.",
                },
                "character": {
                    "type": "object",
                    "description": "Inline anthroforge.character JSON object to save.",
                },
                "source_path": {
                    "type": "string",
                    "description": "Path to an existing .afchar.json file to load and save to 'path'.",
                },
                "label": {
                    "type": "string",
                    "default": "character_save",
                    "description": "Optional journal commit label.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    "undo": {
        "description": (
            "Walk backward in a character file's persistent sidecar journal "
            "and atomically restore the previous character state."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to the .afchar.json character file.",
                },
                "steps": {
                    "type": "integer",
                    "default": 1,
                    "minimum": 1,
                    "description": "Number of undo steps to walk backward.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    "redo": {
        "description": (
            "Walk forward in a character file's persistent sidecar journal "
            "and atomically restore the next character state."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to the .afchar.json character file.",
                },
                "steps": {
                    "type": "integer",
                    "default": 1,
                    "minimum": 1,
                    "description": "Number of redo steps to walk forward.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    "sliders_set": {
        "description": (
            "Incrementally update sliders in a stateful CharacterSession and "
            "return updated effective sliders, warnings, regional fold counts, "
            "and provenance summary."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "Session identifier to create or reuse.",
                },
                "character": {
                    "type": "object",
                    "description": "Inline anthroforge.character JSON object (used when starting a session).",
                },
                "path": {
                    "type": "string",
                    "description": "Path to a saved .afchar.json character file (used when starting a session).",
                },
                "sliders": {
                    "type": "object",
                    "description": "Mapping of slider_id to float values to update.",
                    "additionalProperties": {"type": "number"},
                },
                "belly_variant": {
                    "type": ["string", "null"],
                    "description": "Optional belly variant (e.g. 'contact').",
                },
                "include_anatomy_layers": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include head internal anatomy layers.",
                },
                "check_folds": {
                    "type": "boolean",
                    "default": True,
                    "description": "Run regional fold checks after applying updates.",
                },
            },
            "required": ["sliders"],
            "additionalProperties": False,
        },
    },
    "validate_character": {
        "description": (
            "Validate a character record (.afchar.json or inline object), "
            "automatically translating web-editor vocabularies, and return "
            "validation status, warnings, effective sliders, derived metrics, "
            "and preserved identity metadata."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "character": {
                    "type": "object",
                    "description": "Inline anthroforge.character JSON object.",
                },
                "path": {
                    "type": "string",
                    "description": "Path to a saved .afchar.json character file.",
                },
                "adult_content_enabled": {
                    "type": "boolean",
                    "default": False,
                    "description": "Opt-in to adult-only anatomy parts.",
                },
                "body_plan": {
                    "type": ["string", "null"],
                    "description": "Optional body plan override (e.g. 'plan.biped').",
                },
                "strict_parts": {
                    "type": "boolean",
                    "default": False,
                    "description": "Treat unknown anatomy parts as validation errors.",
                },
            },
            "additionalProperties": False,
        },
    },
    "export_run": {
        "description": (
            "Evaluate a character onto its body and head bases, export a "
            "verified GLB or Social-VR/VRM file, and optionally run the QA gauntlet. "
            "Unsupported export formats are rejected before any file is written."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "character": {
                    "type": "object",
                    "description": "Inline anthroforge.character JSON object.",
                },
                "path": {
                    "type": "string",
                    "description": (
                        "Path to a saved .afchar.json character file, or the "
                        "output GLB destination when 'character' is provided "
                        "without an explicit destination parameter."
                    ),
                },
                "out": {
                    "type": "string",
                    "description": "Destination .glb (or .vrm for profile='vrm') file path.",
                },
                "out_path": {
                    "type": "string",
                    "description": "Alias for 'out' destination file path.",
                },
                "output_path": {
                    "type": "string",
                    "description": "Alias for 'out' destination file path.",
                },
                "destination": {
                    "type": "string",
                    "description": "Alias for 'out' destination file path.",
                },
                "format": {
                    "type": "string",
                    "enum": ["glb", "stl", "vrm"],
                    "default": "glb",
                    "description": "Export format ('glb', 'stl', or 'vrm' when profile='vrm').",
                },
                "profile": {
                    "type": "string",
                    "enum": [
                        "glb",
                        "vrchat-pc",
                        "vrchat-mobile",
                        "vrm",
                        "miniature_30mm",
                        "miniature_34mm",
                        "wearable",
                    ],
                    "default": "glb",
                    "description": "Target export profile.",
                },
                "belly_variant": {
                    "type": ["string", "null"],
                    "description": "Optional belly variant (e.g. 'contact').",
                },
                "strict": {
                    "type": "boolean",
                    "default": True,
                    "description": "Fail the export if geometry fold/winding gates trigger.",
                },
                "allow_broken": {
                    "type": "boolean",
                    "default": False,
                    "description": "Diagnostic override allowing broken exports with conformance='broken'.",
                },
                "allow_study_tier": {
                    "type": "boolean",
                    "default": False,
                    "description": "Opt-in to export study-only morphs with conformance='study' and CREDITS.txt.",
                },
                "run_qa": {
                    "type": "boolean",
                    "default": True,
                    "description": "Run the GLB QA gauntlet after export.",
                },
                "adult_content_enabled": {
                    "type": "boolean",
                    "default": False,
                    "description": "Opt-in to adult-only anatomy parts.",
                },
                "body_plan": {
                    "type": ["string", "null"],
                    "description": "Optional body plan override.",
                },
                "include_anatomy_layers": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include head internal anatomy layers in the exported GLB.",
                },
                "include_morph_targets": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include unbaked active body slider morph targets in the exported GLB.",
                },
                "include_morphs": {
                    "type": ["boolean", "null"],
                    "description": "Include glTF morph targets in the exported GLB.",
                },
                "include_base": {
                    "type": ["boolean", "null"],
                    "description": "Include a pedestal base in STL export (defaults by print profile).",
                },
                "separate_base": {
                    "type": "boolean",
                    "default": False,
                    "description": "Export pedestal base as a separate watertight STL file.",
                },
                "base_out": {
                    "type": ["string", "null"],
                    "description": "Optional explicit path for the separate pedestal base STL.",
                },
                "base_diameter_mm": {
                    "type": ["number", "null"],
                    "description": "Optional pedestal base diameter in millimetres.",
                },
                "base_height_mm": {
                    "type": ["number", "null"],
                    "description": "Optional pedestal base height in millimetres.",
                },
                "strength_pass": {
                    "type": "boolean",
                    "default": False,
                    "description": "Explicit opt-in strength pass to thicken thin walls for STL printing.",
                },
                "min_wall_mm": {
                    "type": ["number", "null"],
                    "description": "Optional minimum wall thickness threshold in millimetres.",
                },
                "target_height_mm": {
                    "type": ["number", "null"],
                    "description": "Optional explicit target height in millimetres for STL export.",
                },
                "parts_root": {
                    "type": ["string", "null"],
                    "description": "Optional directory root for resolving socketed part manifests.",
                },
                "include_head": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include head meshes in STL export.",
                },
            },
            "additionalProperties": False,
        },
    },
    "plan_inspect": {
        "description": (
            "Inspect a body-plan contract record (plan.biped, plan.quadruped_taur, "
            "plan.quadruped_feral, plan.naga) or list all available body plans."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "plan_id": {
                    "type": "string",
                    "description": "Body-plan identifier to inspect (e.g. 'plan.quadruped_taur').",
                },
                "body_plan": {
                    "type": "string",
                    "description": "Alias for plan_id.",
                },
                "character": {
                    "type": "object",
                    "description": "Optional inline character record whose body_plan will be inspected.",
                },
                "path": {
                    "type": "string",
                    "description": "Optional path to a .afchar.json file whose body_plan will be inspected.",
                },
            },
            "additionalProperties": False,
        },
    },
    "plan_switch": {
        "description": (
            "Switch a character record's body_plan and/or leg_style per BODY_PLANS.md §3.6, "
            "saving/restoring per-plan sliders and moving incompatible parts to inventory."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "character": {
                    "type": "object",
                    "description": "Inline anthroforge.character JSON object.",
                },
                "path": {
                    "type": "string",
                    "description": "Path to a saved .afchar.json character file.",
                },
                "body_plan": {
                    "type": "string",
                    "description": "Target body plan (e.g. 'plan.quadruped_taur', 'plan.naga').",
                },
                "plan_id": {
                    "type": "string",
                    "description": "Alias for body_plan.",
                },
                "leg_style": {
                    "type": ["string", "null"],
                    "description": "Optional target leg style ('plantigrade' or 'digitigrade').",
                },
            },
            "additionalProperties": False,
        },
    },
}

_DESTINATION_KEYS = ("out", "out_path", "output_path", "destination")


def error_envelope(
    code: str,
    message: str,
    *,
    details: dict[str, Any] | None = None,
    retryable: bool = False,
    suggestion: str = "",
) -> dict[str, Any]:
    """Build an APP_BLUEPRINT §4.6 structured JSON error envelope."""
    return {
        "error": {
            "code": code,
            "message": message,
            "details": dict(details or {}),
            "retryable": bool(retryable),
            "suggestion": suggestion,
        }
    }


def list_tools() -> list[dict[str, Any]]:
    """Return MCP ``tools/list`` entries for live tools only."""
    tools: list[dict[str, Any]] = []
    for _, name, _ in _TOOLS:
        if name not in _LIVE_TOOLS:
            continue
        meta = _TOOL_SCHEMAS[name]
        tools.append({
            "name": name,
            "description": meta["description"],
            "inputSchema": meta["inputSchema"],
        })
    return tools


def describe_tools(*, include_stubs: bool = False) -> list[dict[str, Any]]:
    """Return tool descriptors.

    By default returns only live tools so connected agents never discover
    unimplemented stubs. Pass ``include_stubs=True`` for the full §4.3
    blueprint catalogue.
    """
    descriptors: list[dict[str, Any]] = []
    for row, name, mvp in _TOOLS:
        is_live = name in _LIVE_TOOLS
        if not include_stubs and not is_live:
            continue
        entry: dict[str, Any] = {
            "name": name,
            "blueprint_row": row,
            "mvp": mvp,
            "status": "live" if is_live else "stub",
        }
        if is_live:
            entry["description"] = _TOOL_SCHEMAS[name]["description"]
            entry["inputSchema"] = _TOOL_SCHEMAS[name]["inputSchema"]
        descriptors.append(entry)
    return descriptors


# ---------------------------------------------------------------------------
# Structured error envelopes (APP_BLUEPRINT §4.6 — no stack traces over wire)
# ---------------------------------------------------------------------------

def error_envelope(
    code: str,
    message: str,
    *,
    details: dict | None = None,
    retryable: bool = False,
    suggestion: str = "",
) -> dict[str, Any]:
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


_error_envelope = error_envelope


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

class _ToolInputError(ValueError):
    """Structured BAD_INPUT error raised during argument marshalling."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "BAD_INPUT",
        details: dict[str, Any] | None = None,
        suggestion: str = "",
    ):
        super().__init__(message)
        self.code = code
        self.details = details or {}
        self.suggestion = suggestion


def _character_from_args(arguments: dict[str, Any]):
    from core.character import Character

    if "character" in arguments:
        return Character.from_dict(arguments["character"])
    if "path" in arguments:
        raw_path = arguments["path"]
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise _ToolInputError(
                "Parameter 'path' must be a non-empty file path string.",
                details={"parameter": "path"},
                suggestion="Provide a valid path to an .afchar.json file or pass an inline 'character' object.",
            )
        return Character.load(raw_path)
    raise _ToolInputError(
        "Tool arguments require either a 'character' object or a 'path' to a saved .afchar.json file.",
        details={"required_one_of": ["character", "path"]},
        suggestion="Pass 'character' (inline JSON record) or 'path' (path to an .afchar.json file).",
    )


def _resolve_export_destination(arguments: dict[str, Any]) -> str:
    provided: dict[str, str] = {}
    for key in _DESTINATION_KEYS:
        if key in arguments and arguments[key] is not None:
            val = arguments[key]
            if not isinstance(val, str) or not val.strip():
                raise _ToolInputError(
                    f"Destination parameter {key!r} must be a non-empty path string.",
                    details={"parameter": key},
                    suggestion="Provide a valid destination path ending in '.glb'.",
                )
            provided[key] = val.strip()

    # Blueprint §4.3 uses 'path' for export destination when 'character' is inline.
    if not provided and "character" in arguments and "path" in arguments:
        val = arguments["path"]
        if not isinstance(val, str) or not val.strip():
            raise _ToolInputError(
                "Destination parameter 'path' must be a non-empty path string.",
                details={"parameter": "path"},
                suggestion="Provide a valid destination path ending in '.glb'.",
            )
        provided["path"] = val.strip()

    if not provided:
        raise _ToolInputError(
            "export_run requires a destination path via 'out' (or 'out_path', 'output_path', 'destination').",
            details={"accepted_parameters": list(_DESTINATION_KEYS)},
            suggestion="Pass 'out' with a target '.glb' file path.",
        )

    unique_paths = set(provided.values())
    if len(unique_paths) > 1:
        raise _ToolInputError(
            "Conflicting export destination parameters were provided.",
            details={"parameters": sorted(provided)},
            suggestion="Provide a single destination parameter (for example, 'out').",
        )
    return next(iter(unique_paths))


def _validate_character(arguments: dict[str, Any]) -> dict[str, Any]:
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
        "body_plan": character.body_plan,
        "leg_style": character.leg_style,
        "errors": report.errors,
        "warnings": _merge_warnings(report, effective),
        "effective_sliders": effective.sliders,
        "derived": effective.derived,
        "identity": dict(report.identity),
        "licence_tier": prov.tier if prov is not None else "build",
        "study_sliders": list(prov.study_sliders) if prov is not None else [],
        "resolved_parts": anat.resolved_parts,
        "unapplied_parts": anat.unapplied_parts,
    }


def _export_run(arguments: dict[str, Any]) -> dict[str, Any]:
    """#20: evaluate a character onto its base, assemble validated parts,
    route requested format (``glb``, ``stl``, or ``vrm``) and profile explicitly
    (exporting a 36-bone skinned GLB/VRM/VRChat avatar or print-ready STL),
    and run QA. Rejects unsupported formats before writing any file.
    Arguments: 'character' (record) or 'path' (.afchar.json), 'out' (or alias)
    destination path, optional 'format' ('glb'|'stl'|'vrm', default 'glb'),
    'profile' ('glb'|'vrchat-pc'|'vrchat-mobile'|'vrm' for glb, or
    'miniature_30mm'|'miniature_34mm'|'wearable' for stl), 'include_base',
    'separate_base', 'base_out', 'base_diameter_mm', 'base_height_mm',
    'strength_pass', 'min_wall_mm', 'target_height_mm', 'belly_variant',
    'strict' (default true for glb; fold gate raises), 'allow_broken'
    (default false; diagnostic override), 'allow_study_tier' (default false;
    opt-in for study-only morphs), 'run_qa' (default true),
    'adult_content_enabled', 'body_plan', 'include_anatomy_layers',
    'include_morphs'."""
    from core.build import (
        Library,
        SUPPORTED_EXPORT_FORMATS,
        build_character,
        export_character_stl,
        validate_export_format,
    )

    out = _resolve_export_destination(arguments)
    raw_profile = arguments.get("profile")
    profile = str(raw_profile) if raw_profile is not None else "glb"
    raw_format = arguments.get("format", "glb")
    try:
        export_format = validate_export_format(raw_format, out, profile=profile)
    except ValueError as exc:
        supported = sorted(SUPPORTED_EXPORT_FORMATS | ({"vrm"} if profile == "vrm" else set()))
        raise _ToolInputError(
            str(exc),
            code="BAD_INPUT",
            details={
                "format": raw_format,
                "out": out,
                "supported_formats": supported,
                "reason": "unsupported_format",
            },
            suggestion="Use format='glb' ('.glb'), format='stl' ('.stl'), or profile='vrm' ('.vrm').",
        ) from exc

    character = _character_from_args(arguments)
    library = Library.load_cached()
    adult_arg = arguments.get("adult_content_enabled")
    if export_format == "stl":
        report = export_character_stl(
            character,
            library,
            out_path=Path(out),
            profile=raw_profile,
            belly_variant=arguments.get("belly_variant"),
            strict=bool(arguments.get("strict", False)),
            include_base=arguments.get("include_base"),
            separate_base=bool(arguments.get("separate_base", False)),
            base_out_path=Path(arguments["base_out"]) if arguments.get("base_out") else None,
            base_diameter_mm=arguments.get("base_diameter_mm"),
            base_height_mm=arguments.get("base_height_mm"),
            strength_pass=bool(arguments.get("strength_pass", False)),
            min_wall_mm=arguments.get("min_wall_mm"),
            target_height_mm=arguments.get("target_height_mm"),
            parts_root=arguments.get("parts_root"),
            part_meshes=arguments.get("part_meshes"),
            include_head=bool(arguments.get("include_head", True)),
        )
    else:
        report = build_character(
            character,
            library,
            out_path=Path(out),
            export_format=export_format,
            belly_variant=arguments.get("belly_variant"),
            strict=bool(arguments.get("strict", True)),
            allow_broken=bool(arguments.get("allow_broken", False)),
            allow_study_tier=bool(arguments.get("allow_study_tier", False)),
            run_qa=bool(arguments.get("run_qa", True)),
            adult_content_enabled=bool(adult_arg) if adult_arg is not None else None,
            body_plan=arguments.get("body_plan"),
            strict_parts=bool(arguments.get("strict_parts", True)),
            include_anatomy_layers=bool(arguments.get("include_anatomy_layers", True)),
            include_morph_targets=bool(arguments.get("include_morph_targets", False)),
            include_morphs=(
                bool(arguments["include_morphs"])
                if "include_morphs" in arguments and arguments["include_morphs"] is not None
                else None
            ),
            profile=profile,
        )
    return {
        "ok": report.ok,
        "format": export_format,
        "profile": report.print_profile,
        "character_id": report.character_id,
        "body_plan": report.body_plan,
        "leg_style": report.leg_style,
        "base_id": report.base_id,
        "head_base_id": report.head_base_id,
        "export_scale": report.export_scale,
        "glb_path": report.glb_path,
        "stl_path": report.stl_path,
        "base_stl_path": report.base_stl_path,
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
        "print_qa": report.print_qa,
        "identity": dict(report.identity),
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


def _plan_inspect(arguments: dict) -> dict:
    """#29: inspect a body plan record (or list all available plans)."""
    from core.build import DEFAULT_LIBRARY
    from core.plans import PlanRegistry

    plans = PlanRegistry(DEFAULT_LIBRARY / "plans")
    plan_id = arguments.get("plan_id") or arguments.get("body_plan")
    if plan_id is None and ("character" in arguments or "path" in arguments):
        plan_id = _character_from_args(arguments).body_plan
    if plan_id is None:
        return {
            "ok": True,
            "plans": [plans.get(pid).raw for pid in plans.ids()],
        }
    rec = plans.get(plan_id)
    return {
        "ok": True,
        "plan": rec.raw,
    }


def _plan_switch(arguments: dict) -> dict:
    """#30: switch a character record's body plan and/or leg style per BODY_PLANS.md §3.6."""
    character = _character_from_args(arguments)
    new_plan = arguments.get("body_plan") or arguments.get("plan_id")
    if not new_plan:
        raise ValueError("plan_switch needs a target 'body_plan' (or 'plan_id')")
    leg_style = arguments.get("leg_style")
    switch_report = character.switch_plan(new_plan, leg_style=leg_style)
    return {
        "ok": True,
        "character": character.to_dict(),
        "report": switch_report,
    }


def _character_save(arguments: dict) -> dict:
    """#3: atomically save a character record and append to its sidecar journal."""
    from core.character import Character
    from core.journal import save_character_with_journal

    path = arguments.get("path")
    if not path:
        raise ValueError("character_save needs a 'path' to save the character record")
    if "character" in arguments:
        character = Character.from_dict(arguments["character"])
    elif "source_path" in arguments:
        character = Character.load(arguments["source_path"])
    else:
        raise ValueError("character_save needs a 'character' record or 'source_path'")
    label = str(arguments.get("label") or "character_save")
    return save_character_with_journal(character, Path(path), label=label)


def _undo(arguments: dict) -> dict:
    """#28: walk backward in a character's persistent sidecar journal."""
    from core.journal import undo_character

    path = arguments.get("path")
    if not path:
        raise ValueError("undo needs a 'path' to a character record")
    steps = arguments.get("steps", 1)
    return undo_character(Path(path), steps=steps)


def _redo(arguments: dict) -> dict:
    """#28: walk forward in a character's persistent sidecar journal."""
    from core.journal import redo_character

    path = arguments.get("path")
    if not path:
        raise ValueError("redo needs a 'path' to a character record")
    steps = arguments.get("steps", 1)
    return redo_character(Path(path), steps=steps)


_HANDLERS = {
    "validate_character": _validate_character,
    "export_run": _export_run,
    "plan_inspect": _plan_inspect,
    "plan_switch": _plan_switch,
    "sliders_set": _sliders_set,
    "character_save": _character_save,
    "undo": _undo,
    "redo": _redo,
}


def call_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch a live MCP tool call, returning structured JSON or an §4.6 error envelope."""
    if not isinstance(name, str) or name not in _HANDLERS:
        return error_envelope(
            "NOT_FOUND",
            f"Tool {name!r} is not available.",
            details={
                "tool": name,
                "available_tools": list(LIVE_TOOL_NAMES),
            },
            retryable=False,
            suggestion=f"Call tools/list and use one of the available tools: {', '.join(LIVE_TOOL_NAMES)}.",
        )
    if arguments is None:
        args: dict[str, Any] = {}
    elif isinstance(arguments, dict):
        args = arguments
    else:
        return error_envelope(
            "BAD_INPUT",
            "Tool arguments must be a JSON object.",
            details={"tool": name, "received_type": type(arguments).__name__},
            retryable=False,
            suggestion="Pass a JSON object of named parameters for this tool.",
        )

    handler = _HANDLERS[name]
    try:
        return handler(args)
    except _ToolInputError as exc:
        return error_envelope(
            exc.code,
            str(exc),
            details={"tool": name, **exc.details},
            retryable=False,
            suggestion=exc.suggestion,
        )
    except ValidationError as exc:
        return error_envelope(
            "EXPORT_VALIDATION",
            "Character validation failed.",
            details={"tool": name, "errors": list(exc.report.errors)},
            retryable=False,
            suggestion="Fix the reported character validation errors and retry.",
        )
    except LicenceError as exc:
        return error_envelope(
            getattr(exc, "code", None) or LICENCE_TIER,
            str(exc),
            details={"tool": name},
            retryable=False,
            suggestion=(
                getattr(exc, "recovery", None)
                or "Pass allow_study_tier=True for internal study exports or remove restricted sliders."
            ),
        )
    except GeometryError as exc:
        return error_envelope(
            "EXPORT_VALIDATION",
            str(exc),
            details={"tool": name},
            retryable=False,
            suggestion="Adjust extreme slider values or run with strict=false to inspect the mesh.",
        )
    except BaseRecordError as exc:
        return error_envelope(
            "NOT_FOUND",
            str(exc),
            details={"tool": name},
            retryable=False,
            suggestion="Use a supported base id or web body id (e.g. 'af_body_neutral_v1', 'max', 'bara').",
        )
    except FileNotFoundError:
        return error_envelope(
            "NOT_FOUND",
            "Requested character or library file was not found.",
            details={"tool": name},
            retryable=False,
            suggestion="Verify that the input file path exists and is readable.",
        )
    except SchemaError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return error_envelope(
                "NOT_FOUND",
                "Requested character file was not found.",
                details={"tool": name},
                retryable=False,
                suggestion="Verify that the 'path' argument points to an existing .afchar.json file.",
            )
        return error_envelope(
            "BAD_INPUT",
            str(exc),
            details={"tool": name},
            retryable=False,
            suggestion="Ensure the character record matches anthroforge.character v1 schema.",
        )
    except (ValueError, TypeError) as exc:
        return error_envelope(
            "BAD_INPUT",
            str(exc),
            details={"tool": name},
            retryable=False,
            suggestion="Check the tool input schema and correct invalid parameter values.",
        )
    except AnthroForgeError as exc:
        return error_envelope(
            "JOB_FAILED",
            str(exc),
            details={"tool": name},
            retryable=False,
            suggestion="Review the input record and library configuration before retrying.",
        )
    except Exception:
        return error_envelope(
            "JOB_FAILED",
            "An internal error occurred while executing the tool.",
            details={"tool": name},
            retryable=False,
            suggestion="Verify your inputs and retry.",
        )


# ---------------------------------------------------------------------------
# Pure-stdlib JSON-RPC 2.0 MCP stdio transport
# ---------------------------------------------------------------------------

def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def handle_jsonrpc_message(message: Any) -> dict[str, Any] | None:
    """Handle one decoded JSON-RPC 2.0 MCP message.

    Returns a response dict for requests, or ``None`` for notifications.
    """
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        req_id = message.get("id") if isinstance(message, dict) else None
        return _jsonrpc_error(req_id, -32600, "Invalid Request")

    method = message.get("method")
    req_id = message.get("id")
    is_notification = "id" not in message

    if not isinstance(method, str) or not method:
        if is_notification:
            return None
        return _jsonrpc_error(req_id, -32600, "Invalid Request: missing method")

    if method.startswith("notifications/"):
        return None

    params = message.get("params")
    if params is None:
        params = {}
    elif not isinstance(params, dict):
        if is_notification:
            return None
        return _jsonrpc_error(req_id, -32602, "Invalid params: expected JSON object")

    if method == "initialize":
        client_version = params.get("protocolVersion")
        protocol_version = (
            client_version
            if isinstance(client_version, str) and client_version.strip()
            else MCP_PROTOCOL_VERSION
        )
        result = {
            "protocolVersion": protocol_version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": dict(SERVER_INFO),
        }
        return None if is_notification else _jsonrpc_result(req_id, result)

    if method == "ping":
        return None if is_notification else _jsonrpc_result(req_id, {})

    if method == "tools/list":
        return None if is_notification else _jsonrpc_result(req_id, {"tools": list_tools()})

    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments")
        payload = call_tool(tool_name, arguments)
        result = {
            "content": [{"type": "text", "text": json.dumps(payload)}],
            "isError": "error" in payload,
        }
        return None if is_notification else _jsonrpc_result(req_id, result)

    if is_notification:
        return None
    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


def serve_stdio(
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Run the line-delimited JSON-RPC 2.0 MCP server over stdio."""
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            response = _jsonrpc_error(None, -32700, "Parse error")
        else:
            response = handle_jsonrpc_message(message)
        if response is not None:
            out_stream.write(json.dumps(response, separators=(",", ":")) + "\n")
            out_stream.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(serve_stdio())
