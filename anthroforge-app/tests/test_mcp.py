"""MCP surface: live-only tool discovery (validate_character, export_run, sliders_set),
stdio JSON-RPC 2.0 transport, structured §4.6 error envelopes, web-vocabulary
translation, stateful CharacterSession updates, and format guards."""

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from core.build import Library, build_character, evaluate_character
from core.character import Character
from mcp import server

APP = Path(__file__).resolve().parent.parent


EXPECTED_LIVE_TOOLS = {
    "character_load",
    "character_share_code",
    "preset_apply",
    "blend_set",
    "validate_character",
    "export_run",
    "sliders_set",
    "character_save",
    "undo",
    "redo",
    "plan_inspect",
    "plan_switch",
    "pose_set",
}


def _web_character_dict(**overrides) -> dict:
    rec = {
        "format": "anthroforge.character",
        "version": 1,
        "id": "chr_mcpweb000000000000000001",
        "name": "Web Bara Character",
        "base": {"body": "bara", "head": "web_v2"},
        "sliders": {
            "bodyslide.samson": 50,
            "bodyslide.samuel": 30,
            "bodyslide.meaner": 20,
            "bodyslide.custom_unmapped": 7,
            "morph.height": 1.08,
            "sos.length": 1.1,
            "driver.jawOpen": 10,
        },
        "species_preset": None,
        "parts": [],
        "fur": {},
        "materials": {"colors": {"primary": "#4a3b2c"}},
        "identity": {"source": "web-editor"},
    }
    rec.update(overrides)
    return rec


def test_tool_discovery_exposes_only_live_tools():
    live_tools = server.list_tools()
    names = {t["name"] for t in live_tools}
    assert names == EXPECTED_LIVE_TOOLS
    for tool in live_tools:
        assert isinstance(tool["description"], str) and tool["description"]
        assert tool["inputSchema"]["type"] == "object"

    described = server.describe_tools()
    assert {t["name"] for t in described} == EXPECTED_LIVE_TOOLS
    assert all(t["status"] == "live" for t in described)

    full = server.describe_tools(include_stubs=True)
    assert len(full) == 35  # 32 blueprint rows + plan_inspect, plan_switch & pose_set
    assert {t["name"] for t in full if t["status"] == "live"} == EXPECTED_LIVE_TOOLS
    assert set(server.MVP_TOOL_NAMES) <= set(server.TOOL_NAMES)


def test_validate_character_live():
    out = server.call_tool("validate_character", {
        "path": str(APP / "library" / "presets" / "sen.afchar.json"),
    })
    assert "error" not in out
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
    assert result["format"] == "glb"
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


def test_pose_set_live_and_all_15_presets_round_trip():
    from core.character import Character
    from core.sharecode import decode as decode_share_code

    preset_files = sorted((APP / "library" / "presets").glob("*.afchar.json"))
    assert len(preset_files) == 15
    for pf in preset_files:
        res = server.call_tool("pose_set", {
            "path": str(pf),
            "stance": "crouch",
            "joints": {
                "Shoulder_L": [20, -15, -10],
                "Shoulder_R": [20, 15, 10],
                "Chest": [0, 0, 0],  # should be sparsified away
            },
        })
        assert res["ok"] is True
        assert res["pose"] == {
            "stance": "crouch",
            "joints": {
                "Shoulder_L": [20.0, -15.0, -10.0],
                "Shoulder_R": [20.0, 15.0, 10.0],
            },
        }
        code = res["share_code"]
        assert code.startswith("AF1-")
        assert len(code) <= 4096
        decoded = decode_share_code(code)
        assert decoded.pose == res["pose"]
        assert Character.from_dict(res["character"]).pose == res["pose"]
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


def test_export_run_rejects_fbx_without_writing_file(tmp_path):
    fbx_path = tmp_path / "should_not_exist.fbx"
    result = server.call_tool("export_run", {
        "character": {
            "format": "anthroforge.character",
            "version": 1,
            "name": "FBX Rejection",
            "sliders": {"body.belly.protrusion": 0.5},
        },
        "out": str(fbx_path),
        "format": "fbx",
        "run_qa": False,
    })
    assert "error" in result
    err = result["error"]
    assert err["code"] == "BAD_INPUT"
    assert "fbx" in err["message"].lower()
    assert err["details"]["supported_formats"] == ["glb", "stl"]
    assert err["retryable"] is False
    assert err["suggestion"]
    assert not fbx_path.exists()


def test_export_run_rejects_unsupported_extension_even_when_format_omitted(tmp_path):
    fbx_path = tmp_path / "sneaky.fbx"
    result = server.call_tool("export_run", {
        "character": {
            "format": "anthroforge.character",
            "version": 1,
            "name": "Extension Rejection",
            "sliders": {},
        },
        "out": str(fbx_path),
        "run_qa": False,
    })
    assert "error" in result
    assert result["error"]["code"] == "BAD_INPUT"
    assert not fbx_path.exists()


@pytest.mark.parametrize("dest_key", ["out", "out_path", "output_path", "destination", "path"])
def test_export_run_accepts_consistent_destination_parameters(tmp_path, dest_key):
    target = tmp_path / f"dest_{dest_key}.glb"
    res = server.call_tool("export_run", {
        "character": {
            "format": "anthroforge.character",
            "version": 1,
            "name": "Dest alias",
            "sliders": {"body.belly.protrusion": 0.25},
        },
        dest_key: str(target),
        "allow_study_tier": True,
        "run_qa": False,
    })
    assert "error" not in res
    assert res["ok"] is True
    assert target.is_file()


def test_export_run_rejects_conflicting_destination_parameters(tmp_path):
    res = server.call_tool("export_run", {
        "character": {"format": "anthroforge.character", "version": 1, "sliders": {}},
        "out": str(tmp_path / "a.glb"),
        "output_path": str(tmp_path / "b.glb"),
        "run_qa": False,
    })
    assert "error" in res
    assert res["error"]["code"] == "BAD_INPUT"
    assert not (tmp_path / "a.glb").exists()
    assert not (tmp_path / "b.glb").exists()


def test_unknown_stub_and_bad_input_return_structured_error_envelopes():
    for tool_name in ("parts_search", "not_a_tool"):
        res = server.call_tool(tool_name, {})
        _assert_error_envelope(res, "NOT_FOUND")
        assert res["error"]["details"]["tool"] == tool_name

    missing_args = server.call_tool("validate_character", {})
    _assert_error_envelope(missing_args, "BAD_INPUT")

    bad_type = server.call_tool("validate_character", "not-a-dict")  # type: ignore[arg-type]
    _assert_error_envelope(bad_type, "BAD_INPUT")

    missing_file = server.call_tool("validate_character", {"path": "/nonexistent/char.afchar.json"})
    _assert_error_envelope(missing_file, "NOT_FOUND")


def test_web_saved_character_validates_and_exports_preserving_identity(tmp_path):
    web_rec = _web_character_dict()
    char = Character.from_dict(web_rec)
    lib = Library.load(APP / "library")

    # Direct core.build.evaluate_character
    report, effective = evaluate_character(char, lib)
    assert report.ok is True
    assert report.errors == []
    assert effective.sliders["body.build.muscle"] == pytest.approx(0.5)
    assert report.identity["base_body"] == "bara"
    assert report.identity["base_head"] == "web_v2"
    assert report.identity["morphs"] == {"height": 1.08}
    assert "sos" not in report.identity
    assert report.identity["drivers"] == {"jawOpen": 10}
    assert report.identity["unmapped_sliders"] == {"bodyslide.custom_unmapped": 7}

    # Direct core.build.build_character
    glb_path = tmp_path / "web_bara.glb"
    build_rep = build_character(char, lib, out_path=glb_path, allow_study_tier=True, run_qa=False)
    assert build_rep.ok is True
    assert build_rep.base_id == "makehuman_hm08"
    assert build_rep.head_base_id == "base-head-v5"
    assert build_rep.identity["base_body"] == "bara"
    assert build_rep.identity["unmapped_sliders"] == {"bodyslide.custom_unmapped": 7}
    assert glb_path.is_file() and glb_path.stat().st_size > 100_000

    # Through MCP validate_character & export_run
    mcp_val = server.call_tool("validate_character", {"character": web_rec})
    assert mcp_val["ok"] is True
    assert mcp_val["identity"]["base_body"] == "bara"
    assert mcp_val["identity"]["morphs"] == {"height": 1.08}
    assert mcp_val["identity"]["unmapped_sliders"] == {"bodyslide.custom_unmapped": 7}

    mcp_glb = tmp_path / "mcp_web_bara.glb"
    mcp_exp = server.call_tool("export_run", {
        "character": web_rec,
        "out": str(mcp_glb),
        "allow_study_tier": True,
        "run_qa": False,
    })
    assert mcp_exp["ok"] is True
    assert mcp_exp["identity"]["unmapped_sliders"] == {"bodyslide.custom_unmapped": 7}
    assert mcp_glb.is_file()


def test_stdio_transport_lists_and_calls_every_live_tool(tmp_path):
    out_glb = tmp_path / "stdio_export.glb"
    out_fbx = tmp_path / "stdio_export.fbx"
    web_rec = _web_character_dict()

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "validate_character", "arguments": {"character": web_rec}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "export_run",
                "arguments": {
                    "character": web_rec,
                    "out": str(out_glb),
                    "allow_study_tier": True,
                    "run_qa": False,
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "export_run",
                "arguments": {"character": web_rec, "out": str(out_fbx), "format": "fbx", "run_qa": False},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "parts_search", "arguments": {}},
        },
    ]

    stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"
    proc = subprocess.run(
        [sys.executable, "-m", "mcp"],
        cwd=str(APP),
        input=stdin_payload,
        capture_output=True,
        text=True,
        check=True,
    )
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(responses) == 6  # notification produces no response

    # 1. initialize
    assert responses[0]["id"] == 1
    assert responses[0]["result"]["protocolVersion"] == "2024-11-05"
    assert "tools" in responses[0]["result"]["capabilities"]

    # 2. tools/list — only live tools advertised
    listed = responses[1]["result"]["tools"]
    assert {t["name"] for t in listed} == EXPECTED_LIVE_TOOLS

    # 3. validate_character over stdio
    val_res = responses[2]["result"]
    assert val_res["isError"] is False
    val_payload = json.loads(val_res["content"][0]["text"])
    assert val_payload["ok"] is True
    assert val_payload["identity"]["base_body"] == "bara"

    # 4. export_run GLB over stdio
    exp_res = responses[3]["result"]
    assert exp_res["isError"] is False
    exp_payload = json.loads(exp_res["content"][0]["text"])
    assert exp_payload["ok"] is True
    assert out_glb.is_file()

    # 5. export_run FBX over stdio -> structured error, no file written
    fbx_res = responses[4]["result"]
    assert fbx_res["isError"] is True
    fbx_payload = json.loads(fbx_res["content"][0]["text"])
    assert fbx_payload["error"]["code"] == "BAD_INPUT"
    assert not out_fbx.exists()

    # 6. hidden stub tool -> structured NOT_FOUND, zero NotImplementedError
    stub_res = responses[5]["result"]
    assert stub_res["isError"] is True
    stub_payload = json.loads(stub_res["content"][0]["text"])
    assert stub_payload["error"]["code"] == "NOT_FOUND"


def test_stdio_handles_malformed_json_gracefully():
    stdin = io.StringIO("{not json\n" + json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}) + "\n")
    stdout = io.StringIO()
    rc = server.serve_stdio(stdin=stdin, stdout=stdout)
    assert rc == 0
    lines = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
    assert lines[0]["error"]["code"] == -32700
    assert lines[1] == {"jsonrpc": "2.0", "id": 9, "result": {}}
