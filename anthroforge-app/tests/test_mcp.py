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


def test_stub_tools_still_raise_loudly():
    with pytest.raises(NotImplementedError, match="stub"):
        server.call_tool("parts_search", {})
    with pytest.raises(KeyError, match="unknown MCP tool"):
        server.call_tool("not_a_tool", {})
