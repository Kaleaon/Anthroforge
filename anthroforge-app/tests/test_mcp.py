"""MCP surface: the catalogue is intact; validate_character, export_run,
and sliders_set are live and delegate to the Core; the rest stay stubs."""

from pathlib import Path

import pytest

from mcp import server

APP = Path(__file__).resolve().parent.parent


def test_catalogue_shape_unchanged():
    tools = server.describe_tools()
    assert len(tools) == 32  # 28 blueprint rows, some rows name several tools
    live = {t["name"] for t in tools if t["status"] == "live"}
    assert live == {"validate_character", "export_run", "sliders_set"}
    assert set(server.MVP_TOOL_NAMES) <= set(server.TOOL_NAMES)


def test_validate_character_live():
    out = server.call_tool("validate_character", {
        "path": str(APP / "library" / "presets" / "sen.afchar.json"),
    })
    assert out["ok"] is True
    assert out["errors"] == []
    assert out["derived"]["tissue.level"] > 0.5


def test_validate_character_merges_validation_and_coupling_warnings(tmp_path):
    char_dict = {
        "format": "anthroforge.character",
        "version": 1,
        "name": "Warning merge check",
        "sliders": {
            "head.brow.projection": 500.0,  # validation range clamp warning
            "body.muscle": 0.1,
            "body.belly.pot": 0.9,          # coupling bare-belly advisory
        },
    }
    validated = server.call_tool("validate_character", {"character": char_dict})
    assert validated["ok"] is True
    assert len(validated["warnings"]) >= 2
    assert "head.brow.projection: requested 500.0 is above range max 150.0" in validated["warnings"][0]
    assert any("tissue-only" in msg for msg in validated["warnings"][1:])
    exported = server.call_tool("export_run", {
        "character": char_dict,
        "out": str(tmp_path / "warn.glb"),
        "allow_study_tier": True,
        "run_qa": False,
    })
    assert exported["warnings"][:len(validated["warnings"])] == validated["warnings"]


def test_export_run_live(tmp_path):
    out_path = tmp_path / "pyn.glb"
    result = server.call_tool("export_run", {
        "character": {
            "format": "anthroforge.character", "version": 1,
            "name": "Export check",
            "sliders": {"body.belly.protrusion": 1.0},
        },
        "out": str(out_path),
        "allow_study_tier": True,
    })
    assert result["ok"] is True
    assert result["flips_body"] == 0
    assert result["flips_all"] == 0
    assert result["applied"] == ["body.belly.protrusion"]
    assert out_path.is_file() and out_path.stat().st_size > 100_000

    bara_out = tmp_path / "bara.glb"
    bara_res = server.call_tool("export_run", {
        "character": {
            "format": "anthroforge.character", "version": 1,
            "name": "Bara export check",
            "sliders": {"body.build.bara_strongman": 1.0},
        },
        "out": str(bara_out),
        "allow_study_tier": True,
    })
    assert bara_res["ok"] is True
    assert bara_res["flips_body"] == 0
    assert bara_res["flips_all"] == 0

    brand_out = tmp_path / "brand.glb"
    brand_res = server.call_tool("export_run", {
        "path": str(APP / "library" / "presets" / "brand.afchar.json"),
        "out": str(brand_out),
        "allow_study_tier": True,
    })
    assert brand_res["ok"] is True
    assert brand_res["flips_body"] == 0
    assert brand_res["flips_all"] == 0


def test_sliders_set_live_stateful():
    sid = "mcp-test-session-1"
    res1 = server.call_tool("sliders_set", {
        "session_id": sid,
        "character": {
            "format": "anthroforge.character",
            "version": 1,
            "name": "Stateful check",
            "sliders": {"body.build.muscle": 0.4},
        },
        "sliders": {"body.belly.protrusion": 0.5},
    })
    assert res1["ok"] is True
    assert res1["session_id"] == sid
    assert res1["flips_body"] == 0
    assert res1["flips_all"] == 0
    assert "body.belly.protrusion" in res1["applied"]
    assert res1["provenance"]["clean_stamp_eligible"] is False

    # Second call reuses the cached CharacterSession incrementally
    res2 = server.call_tool("sliders_set", {
        "session_id": sid,
        "sliders": {"body.definition.flat_abs": 0.7},
    })
    assert res2["ok"] is True
    assert res2["incremental"] is True
    assert res2["flips_body"] == 0
    assert "body.definition.flat_abs" in res2["applied"]
    assert "body.belly.protrusion" in res2["applied"]


def test_export_run_include_morphs(tmp_path):
    out_path = tmp_path / "morphs.glb"
    res = server.call_tool("export_run", {
        "character": {
            "format": "anthroforge.character",
            "version": 1,
            "name": "Morph export check",
            "sliders": {"body.belly.protrusion": 0.6},
        },
        "out": str(out_path),
        "include_morphs": True,
        "allow_study_tier": True,
        "run_qa": True,
    })
    assert res["ok"] is True
    assert res["qa"]["parses"] is True
    assert res["qa"]["status"]["morphs"] == "ok"


def _assert_error_envelope(result: dict, expected_code: str):
    assert result["ok"] is False
    assert "error" in result and isinstance(result["error"], dict)
    err = result["error"]
    assert err["code"] == expected_code
    assert isinstance(err["message"], str) and err["message"]
    assert isinstance(err["details"], dict)
    assert isinstance(err["retryable"], bool)
    assert isinstance(err["suggestion"], str) and err["suggestion"]
    # Ensure no raw Python traceback leaked across the wire
    assert "Traceback (most recent call last)" not in err["message"]


def test_stub_and_unknown_tools_return_structured_error_envelopes():
    stub_res = server.call_tool("parts_search", {})
    _assert_error_envelope(stub_res, "NOT_IMPLEMENTED")
    assert "stub" in stub_res["error"]["message"]
    assert stub_res["error"]["details"]["tool"] == "parts_search"

    unknown_res = server.call_tool("not_a_tool", {})
    _assert_error_envelope(unknown_res, "NOT_FOUND")
    assert "unknown MCP tool" in unknown_res["error"]["message"]
    assert unknown_res["error"]["details"]["tool"] == "not_a_tool"


def test_missing_arguments_and_bad_records_return_structured_errors(tmp_path):
    # Missing character/path on validate_character
    res = server.call_tool("validate_character", {})
    _assert_error_envelope(res, "BAD_INPUT")
    assert "character" in res["error"]["message"]

    # Missing 'out' path on export_run
    res_out = server.call_tool("export_run", {
        "character": {"format": "anthroforge.character", "version": 1},
    })
    _assert_error_envelope(res_out, "BAD_INPUT")
    assert "out" in res_out["error"]["message"]

    # Malformed schema record
    res_schema = server.call_tool("validate_character", {
        "character": {"format": "wrong.format", "version": 1},
    })
    _assert_error_envelope(res_schema, "BAD_INPUT")
    assert "format" in res_schema["error"]["message"]

    # Missing file path
    res_missing = server.call_tool("validate_character", {
        "path": str(tmp_path / "does_not_exist.afchar.json"),
    })
    _assert_error_envelope(res_missing, "NOT_FOUND")

    # Unknown anatomy part fails validate_character and returns structured error on export_run
    bad_part_char = {
        "format": "anthroforge.character",
        "version": 1,
        "name": "Missing Horn",
        "parts": [{"slot": "head.horns", "part": "horns.missing.v1"}],
    }
    val_res = server.call_tool("validate_character", {"character": bad_part_char})
    assert val_res["ok"] is False
    assert any("horns.missing.v1" in e for e in val_res["errors"])

    exp_res = server.call_tool("export_run", {
        "character": bad_part_char,
        "out": str(tmp_path / "should_not_exist.glb"),
        "run_qa": False,
    })
    _assert_error_envelope(exp_res, "EXPORT_VALIDATION")
    assert any("horns.missing.v1" in e for e in exp_res["error"]["details"]["errors"])
    assert not (tmp_path / "should_not_exist.glb").exists()
