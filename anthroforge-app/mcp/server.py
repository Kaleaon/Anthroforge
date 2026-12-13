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
]

TOOL_NAMES: list[str] = [name for _, name, _ in _TOOLS]
MVP_TOOL_NAMES: list[str] = [name for _, name, mvp in _TOOLS if mvp]

_LIVE_TOOLS = frozenset({"validate_character", "export_run"})
LIVE_TOOL_NAMES: list[str] = [name for _, name, _ in _TOOLS if name in _LIVE_TOOLS]

_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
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
            },
            "additionalProperties": False,
        },
    },
    "export_run": {
        "description": (
            "Evaluate a character onto its body and head bases, export a "
            "verified GLB file, and optionally run the QA gauntlet. "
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
                    "description": "Destination .glb file path.",
                },
                "out_path": {
                    "type": "string",
                    "description": "Alias for 'out' destination .glb file path.",
                },
                "output_path": {
                    "type": "string",
                    "description": "Alias for 'out' destination .glb file path.",
                },
                "destination": {
                    "type": "string",
                    "description": "Alias for 'out' destination .glb file path.",
                },
                "format": {
                    "type": "string",
                    "enum": ["glb"],
                    "default": "glb",
                    "description": "Export format (currently only 'glb' is supported).",
                },
                "belly_variant": {
                    "type": ["string", "null"],
                    "description": "Optional belly variant (e.g. 'contact').",
                },
                "strict": {
                    "type": "boolean",
                    "default": False,
                    "description": "Fail the export if geometry fold/winding gates trigger.",
                },
                "run_qa": {
                    "type": "boolean",
                    "default": True,
                    "description": "Run the GLB QA gauntlet after export.",
                },
                "include_anatomy_layers": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include head internal anatomy layers in the exported GLB.",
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
        "identity": dict(report.identity),
        "resolved_parts": anat.resolved_parts,
        "unapplied_parts": anat.unapplied_parts,
    }


def _export_run(arguments: dict[str, Any]) -> dict[str, Any]:
    """#20: evaluate a character onto its base, assemble validated parts,
    export a 36-bone skinned GLB, and run the QA gauntlet. Rejects unsupported
    formats before writing any file."""
    from core.build import (
        Library,
        SUPPORTED_EXPORT_FORMATS,
        build_character,
        validate_export_format,
    )

    out = _resolve_export_destination(arguments)
    raw_format = arguments.get("format", "glb")
    try:
        export_format = validate_export_format(raw_format, out)
    except ValueError as exc:
        raise _ToolInputError(
            str(exc),
            code="BAD_INPUT",
            details={
                "format": raw_format,
                "out": out,
                "supported_formats": sorted(SUPPORTED_EXPORT_FORMATS),
                "reason": "unsupported_format",
            },
            suggestion="Use format='glb' with a '.glb' output path.",
        ) from exc

    character = _character_from_args(arguments)
    library = Library.load_cached()
    report = build_character(
        character,
        library,
        out_path=Path(out),
        export_format=export_format,
        belly_variant=arguments.get("belly_variant"),
        strict=bool(arguments.get("strict", False)),
        run_qa=bool(arguments.get("run_qa", True)),
        adult_content_enabled=bool(arguments.get("adult_content_enabled", False)),
        body_plan=arguments.get("body_plan"),
        include_anatomy_layers=bool(arguments.get("include_anatomy_layers", True)),
    )
    return {
        "ok": report.ok,
        "character_id": report.character_id,
        "base_id": report.base_id,
        "head_base_id": report.head_base_id,
        "format": export_format,
        "glb_path": report.glb_path,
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
        "identity": dict(report.identity),
    }


_HANDLERS = {
    "validate_character": _validate_character,
    "export_run": _export_run,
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
