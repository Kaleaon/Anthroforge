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
        "character_load",
        "character_share_code",
        "preset_apply",
        "blend_set",
        "validate_character",
        "export_run",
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


def test_stub_tools_still_raise_loudly():
    with pytest.raises(NotImplementedError, match="stub"):
        server.call_tool("parts_search", {})
    with pytest.raises(KeyError, match="unknown MCP tool"):
        server.call_tool("not_a_tool", {})


def test_phase1_character_load_and_share_code():
    loaded = server.call_tool("character_load", {
        "path": str(APP / "library" / "presets" / "brand.afchar.json"),
    })
    assert loaded["ok"] is True
    assert loaded["summary"]["id"] == "chr_preset_brand"
    assert loaded["summary"]["name"] == "Brand"
    assert loaded["summary"]["sliders_count"] == 48

    encoded = server.call_tool("character_share_code", {
        "character": loaded["character"],
    })
    assert encoded["character_id"] == "chr_preset_brand"
    assert encoded["share_code"].startswith("AF1-")
    assert encoded["length"] < 4096

    reloaded = server.call_tool("character_load", {
        "character": encoded["share_code"],
    })
    assert reloaded["ok"] is True
    assert reloaded["summary"]["id"] == "chr_preset_brand"
    assert reloaded["character"]["sliders"] == loaded["character"]["sliders"]


def test_phase1_preset_apply_and_blend_set():
    base_char = {
        "format": "anthroforge.character",
        "version": 1,
        "name": "Remix Subject",
        "sliders": {"body.muscle": 0.2, "head.brow.projection": 10.0},
        "materials": {"colors": {"primary": "#112233"}},
        "identity": {"pose": {"manualBoneOffsets": {"Chest": {"rx": 15.0, "ry": 0.0, "rz": 0.0}}}},
    }
    # Apply only Sen's body layer at weight 0.5 — leaves pose, colors, and head untouched.
    applied = server.call_tool("preset_apply", {
        "character": base_char,
        "preset_id": "sen",
        "weight": 0.5,
        "sections": ["body"],
    })
    assert applied["ok"] is True
    assert applied["preset_id"] == "chr_preset_sen"
    assert applied["character"]["sliders"]["head.brow.projection"] == pytest.approx(10.0)
    assert applied["character"]["materials"] == {"colors": {"primary": "#112233"}}
    assert applied["character"]["identity"]["pose"]["manualBoneOffsets"]["Chest"]["rx"] == pytest.approx(15.0)
    assert applied["character"]["sliders"]["body.muscle"] == pytest.approx(0.425)

    # Body composition triangle blend
    tri = server.call_tool("blend_set", {
        "character": base_char,
        "space": "body_composition",
        "point": [0.6, 0.2],
    })
    assert tri["ok"] is True
    assert tri["sliders"]["body.muscle"] == pytest.approx(0.6)
    assert tri["sliders"]["body.chubby"] == pytest.approx(0.2)
    assert tri["sliders"]["body.himbo.lean"] == pytest.approx(0.0)

    # Species poles blend between Sen and Pyn
    poles = server.call_tool("blend_set", {
        "character": base_char,
        "space": "species_poles",
        "weights": {"sen": 0.5, "pyn": 0.5},
    })
    assert poles["ok"] is True
    assert "body.muscle" in poles["sliders"]
    assert poles["character"]["species_preset"]["blend_poles"] == {"sen": 0.5, "pyn": 0.5}

