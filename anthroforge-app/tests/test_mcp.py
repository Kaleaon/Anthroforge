"""MCP surface: the catalogue is intact; validate_character and
export_run are live and delegate to the Core; the rest stay stubs."""

from pathlib import Path

import pytest

from mcp import server

APP = Path(__file__).resolve().parent.parent


def test_catalogue_shape_unchanged():
    tools = server.describe_tools()
    assert len(tools) == 32  # 28 blueprint rows, some rows name several tools
    live = {t["name"] for t in tools if t["status"] == "live"}
    assert live == {
        "validate_character",
        "export_run",
        "character_save",
        "undo",
        "redo",
    }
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
    })
    assert bara_res["ok"] is True
    assert bara_res["flips_body"] == 0
    assert bara_res["flips_all"] == 0

    brand_out = tmp_path / "brand.glb"
    brand_res = server.call_tool("export_run", {
        "path": str(APP / "library" / "presets" / "brand.afchar.json"),
        "out": str(brand_out),
    })
    assert brand_res["ok"] is True
    assert brand_res["flips_body"] == 0
    assert brand_res["flips_all"] == 0


def test_character_save_undo_and_redo_live(tmp_path):
    from core.character import Character
    from core.journal import journal_path_for

    char_path = tmp_path / "mcp_hero.afchar.json"
    v1 = {
        "format": "anthroforge.character",
        "version": 1,
        "id": "chr_00000000000000000000000042",
        "name": "Hero v1",
        "sliders": {"body.belly.protrusion": 0.2},
    }
    v2 = {
        "format": "anthroforge.character",
        "version": 1,
        "id": "chr_00000000000000000000000042",
        "name": "Hero v2",
        "sliders": {"body.belly.protrusion": 0.75},
    }

    s1 = server.call_tool("character_save", {"path": str(char_path), "character": v1, "label": "v1"})
    assert s1["ok"] is True
    assert s1["can_undo"] is False
    assert char_path.is_file()
    assert journal_path_for(char_path).is_file()

    s2 = server.call_tool("character_save", {"path": str(char_path), "character": v2, "label": "v2"})
    assert s2["ok"] is True
    assert s2["can_undo"] is True
    assert Character.load(char_path).name == "Hero v2"

    u1 = server.call_tool("undo", {"path": str(char_path)})
    assert u1["ok"] is True
    assert u1["changed"] is True
    assert u1["character"]["name"] == "Hero v1"
    assert Character.load(char_path).sliders["body.belly.protrusion"] == 0.2

    r1 = server.call_tool("redo", {"path": str(char_path)})
    assert r1["ok"] is True
    assert r1["changed"] is True
    assert r1["character"]["name"] == "Hero v2"
    assert Character.load(char_path).sliders["body.belly.protrusion"] == 0.75


def test_stub_tools_still_raise_loudly():
    with pytest.raises(NotImplementedError, match="stub"):
        server.call_tool("parts_search", {})
    with pytest.raises(KeyError, match="unknown MCP tool"):
        server.call_tool("not_a_tool", {})
