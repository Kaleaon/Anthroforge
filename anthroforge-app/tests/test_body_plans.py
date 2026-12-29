"""Tests for modular body-plan contracts, lazy plan loading, plan switching,
Core procedural GLB builds, MCP plan tools, FBX generic rig export, and QA contracts.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent

from core.anatomy import BODY_PLANS, LEG_STYLES
from core.build import DEFAULT_LIBRARY, Library, build_character
from core.character import Character
from core.sharecode import decode, encode
from core.sliders import SliderRegistry
from core.vocabulary import translate_record
from mcp.server import call_tool


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _base_record(**overrides) -> dict:
    rec = {
        "format": "anthroforge.character",
        "version": 1,
        "id": "chr_testplan00000000000001",
        "name": "Plan Test",
        "base": {"body": "af_body_neutral_v1", "head": "af_head_neutral_v2"},
        "sliders": {"body.build.muscle": 0.5, "head.muzzle.length": 0.6},
        "species_preset": None,
        "parts": [],
    }
    rec.update(overrides)
    return rec


@pytest.mark.parametrize("body_plan", sorted(BODY_PLANS))
@pytest.mark.parametrize("leg_style", sorted(LEG_STYLES))
def test_character_and_sharecode_roundtrip_all_plans(body_plan: str, leg_style: str) -> None:
    sliders_reg = SliderRegistry.from_folder(DEFAULT_LIBRARY / "sliders")
    raw = _base_record(
        name=f"Test {body_plan} {leg_style}",
        body_plan=body_plan,
        leg_style=leg_style,
        plan_sliders={
            "plan.quadruped_taur": {"plan.foreleg.length": 0.65, "plan.hindleg.length": 0.40},
            "plan.naga": {"serpent.length": 0.75, "serpent.girth": 0.60},
        },
    )
    ch = Character.from_dict(raw)
    assert ch.body_plan == body_plan
    assert ch.leg_style == leg_style
    assert ch.validate(sliders_reg).errors == []

    # Character dict round-trip
    ch2 = Character.from_dict(ch.to_dict())
    assert ch2.body_plan == body_plan
    assert ch2.leg_style == leg_style
    assert ch2.plan_sliders == ch.plan_sliders

    # AF1- share code round-trip
    code = encode(ch)
    assert code.startswith("AF1-")
    ch3 = decode(code)
    assert ch3.body_plan == body_plan
    assert ch3.leg_style == leg_style
    assert ch3.plan_sliders == ch.plan_sliders


def test_legacy_v1_character_defaults_and_omits_defaults_on_export() -> None:
    legacy = _base_record(name="Legacy Wolf")
    ch = Character.from_dict(legacy)
    assert ch.body_plan == "plan.biped"
    assert ch.leg_style == "plantigrade"
    assert ch.plan_sliders == {}
    dumped = ch.to_dict()
    assert "body_plan" not in dumped
    assert "leg_style" not in dumped
    assert "plan_sliders" not in dumped


def test_switch_plan_preserves_head_restores_plan_sliders_and_uses_inventory() -> None:
    ch = Character.from_dict(_base_record(
        name="Shifter",
        body_plan="plan.biped",
        leg_style="digitigrade",
        sliders={"head.muzzle.length": 0.72, "body.build.muscle": 0.58},
        parts=[
            {"slot": "armL", "part": "arm_paw"},
            {"slot": "armR", "part": "arm_paw"},
            {"slot": "legL", "part": "leg_digitigrade"},
            {"slot": "legR", "part": "leg_digitigrade"},
            {"slot": "tail", "part": "tail_wolf"},
        ],
    ))

    # Biped -> Taur
    r1 = ch.switch_plan("plan.quadruped_taur")
    assert ch.body_plan == "plan.quadruped_taur"
    assert r1["unequipped_parts"] == []
    ch.sliders["plan.foreleg.length"] = 0.78
    ch.sliders["plan.hindleg.length"] = 0.35

    # Taur -> Naga (unequips legs + tail to inventory, never deletes)
    r2 = ch.switch_plan("plan.naga")
    assert ch.body_plan == "plan.naga"
    unequipped_slots = {p["slot"] for p in r2["unequipped_parts"]}
    assert unequipped_slots == {"legL", "legR", "tail"}
    active_slots = {p["slot"] for p in ch.parts}
    assert active_slots == {"armL", "armR"}
    assert "plan.foreleg.length" not in ch.sliders
    assert ch.plan_sliders["plan.quadruped_taur"]["plan.foreleg.length"] == pytest.approx(0.78)
    ch.sliders["serpent.length"] = 0.85
    assert ch.sliders["head.muzzle.length"] == pytest.approx(0.72)

    # Naga -> Feral (unequips arms to inventory, restores legs + tail from inventory)
    r3 = ch.switch_plan("plan.quadruped_feral")
    assert {p["slot"] for p in r3["unequipped_parts"]} == {"armL", "armR"}
    assert {p["slot"] for p in r3["restored_parts"]} == {"legL", "legR", "tail"}
    assert {p["slot"] for p in ch.parts} == {"legL", "legR", "tail"}

    # Feral -> Biped (restores arms from inventory)
    r4 = ch.switch_plan("plan.biped")
    assert {p["slot"] for p in r4["restored_parts"]} == {"armL", "armR"}
    assert {p["slot"] for p in ch.parts} == {"armL", "armR", "legL", "legR", "tail"}
    assert ch.sliders["head.muzzle.length"] == pytest.approx(0.72)

    # Back to Taur restores saved foreleg/hindleg sliders
    ch.switch_plan("plan.quadruped_taur")
    assert ch.sliders["plan.foreleg.length"] == pytest.approx(0.78)
    assert ch.sliders["plan.hindleg.length"] == pytest.approx(0.35)


def test_default_biped_build_opens_zero_plan_files_and_stays_fast(tmp_path: Path) -> None:
    lib = Library.load(DEFAULT_LIBRARY)
    assert len(lib.plans._cache) == 0

    ch = Character.from_dict(_base_record(name="Fast Biped"))
    # Warm base mesh cache, then verify default plan.biped still opens zero plan files
    build_character(ch, lib, out_path=tmp_path / "warm.glb", allow_study_tier=True, run_qa=False)
    assert len(lib.plans._cache) == 0

    out = tmp_path / "fast_biped.glb"
    t0 = time.perf_counter()
    report = build_character(ch, lib, out_path=out, allow_study_tier=True, run_qa=False)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert out.exists() and out.stat().st_size > 1000
    assert report.body_plan == "plan.biped"
    assert report.leg_style == "plantigrade"
    assert len(lib.plans._cache) == 0  # Zero extra plan JSON files opened!
    assert elapsed_ms < 500.0, f"default biped warm build took {elapsed_ms:.1f}ms"


@pytest.mark.parametrize(
    "preset_file,expected_plan",
    [
        ("alpha.afchar.json", "plan.biped"),
        ("centaur_taur.afchar.json", "plan.quadruped_taur"),
        ("wolf_feral.afchar.json", "plan.quadruped_feral"),
        ("wolf_naga.afchar.json", "plan.naga"),
    ],
)
def test_core_glb_builds_pass_qa_gauntlet(tmp_path: Path, preset_file: str, expected_plan: str) -> None:
    qa = _load_module("validate_glb_qa", REPO_ROOT / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py")
    lib = Library.load(DEFAULT_LIBRARY)
    preset_path = ROOT / "library" / "presets" / preset_file
    ch = Character.from_dict(json.loads(preset_path.read_text(encoding="utf-8")))
    assert ch.body_plan == expected_plan

    out = tmp_path / f"{preset_path.stem}.glb"
    report = build_character(ch, lib, out_path=out, allow_study_tier=True, run_qa=False)
    assert report.body_plan == expected_plan
    assert out.exists()

    qa_report = qa.validate(out)
    assert qa_report["parses"] is True, qa_report
    assert qa_report["nan_vertices"] == 0, qa_report
    assert qa_report["winding_conflicts"] == 0, qa_report
    assert qa_report["negative_volume_components"] == 0, qa_report
    assert qa_report["status"]["winding"] != "fail", qa_report
    assert qa_report["status"]["geometry"] != "fail", qa_report
    if expected_plan == "plan.quadruped_feral":
        assert abs(qa_report["bbox_min"][1]) < 0.01, qa_report


def test_mcp_plan_inspect_and_plan_switch_tools() -> None:
    insp = call_tool("plan_inspect", {"body_plan": "plan.quadruped_taur"})
    assert insp["ok"] is True
    assert insp["plan"]["id"] == "plan.quadruped_taur"
    assert insp["plan"]["leg_count"] == 4

    all_plans = call_tool("plan_inspect", {})
    assert all_plans["ok"] is True
    assert {p["id"] for p in all_plans["plans"]} == BODY_PLANS

    switched = call_tool("plan_switch", {
        "character": _base_record(
            name="Wolf",
            body_plan="plan.biped",
            parts=[
                {"slot": "legL", "part": "leg_digitigrade"},
                {"slot": "tail", "part": "tail_wolf"},
            ],
        ),
        "body_plan": "plan.naga",
    })
    assert switched["ok"] is True
    assert switched["character"]["body_plan"] == "plan.naga"
    assert {p["slot"] for p in switched["report"]["unequipped_parts"]} == {"legL", "tail"}


def test_unity_fbx_exporter_generic_rig_contract(tmp_path: Path) -> None:
    fbx = _load_module("export_unity_fbx", ROOT / "tools" / "blender" / "export_unity_fbx.py")

    naga_bones = ["Root", "Pelvis", "Spine1", "Chest", "Neck", "Head", "Serpent_1", "Serpent_2", "Serpent_3"]
    assert fbx.detect_body_plan(set(naga_bones)) == "plan.naga"
    assert fbx.select_rig_mode(set(naga_bones), rig_mode="auto", profile="vrchat")[0] == "generic"
    assert fbx.select_rig_mode(set(naga_bones), rig_mode="auto", profile="generic")[0] == "generic"
    report = fbx.build_avatar_report(
        profile="generic",
        rig_mode="generic",
        detected_plan="plan.naga",
        source=tmp_path / "wolf_naga.glb",
        output=tmp_path / "wolf_naga.fbx",
        mesh_count=1,
        armature_name="Armature",
        final_names=set(naga_bones),
        missing_humanoid=[],
    )
    assert report["rig_profile"] == "generic"
    assert report["detected_body_plan"] == "plan.naga"
    assert report["required_humanoid_bones"] == []

    feral_bones = ["Root", "Pelvis", "Spine1", "Chest", "ForeHip_L", "HindHip_L"]
    assert fbx.detect_body_plan(set(feral_bones)) == "plan.quadruped_feral"
    assert fbx.select_rig_mode(set(feral_bones), rig_mode="auto", profile="generic")[0] == "generic"

    biped_bones = set(fbx.BONE_RENAME.keys())
    assert fbx.detect_body_plan(biped_bones) == "plan.biped"
    assert fbx.select_rig_mode(biped_bones, rig_mode="auto", profile="vrchat")[0] == "humanoid"


def test_qa_gauntlet_plan_contract_detection() -> None:
    qa = _load_module("validate_glb_qa", REPO_ROOT / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py")
    assert set(qa.PLAN_CONTRACTS.keys()) == {
        "plan.biped",
        "plan.biped_digitigrade",
        "plan.quadruped_taur",
        "plan.quadruped_feral",
        "plan.naga",
    }
    assert qa.detect_plan_contract(["Root", "Pelvis", "Hock_L", "Hock_R"])[0] == "plan.biped_digitigrade"
    assert qa.detect_plan_contract(["Root", "BarrelRoot", "RearPelvis", "ForeHip_L"])[0] == "plan.quadruped_taur"
    assert qa.detect_plan_contract(["Root", "Pelvis", "ForeHip_L", "HindHip_L"])[0] == "plan.quadruped_feral"
    assert qa.detect_plan_contract(["Root", "Pelvis", "Serpent_1", "Serpent_2"])[0] == "plan.naga"
    assert qa.detect_plan_contract(["Root", "Pelvis", "Hip_L", "Foot_L"])[0] == "plan.biped"


def test_vocabulary_body_plan_and_plan_slider_passthrough() -> None:
    rec, _warnings = translate_record(_base_record(
        name="Centaur",
        body_plan="centaur",
        leg_style="digitigrade",
        sliders={"plan.foreleg.length": 1.15, "serpent.girth": 1.05, "bodyslide.samson": 60.0},
    ))
    assert rec["body_plan"] == "plan.quadruped_taur"
    assert rec["leg_style"] == "digitigrade"
    assert rec["sliders"]["plan.foreleg.length"] == pytest.approx(1.15)
    assert rec["sliders"]["serpent.girth"] == pytest.approx(1.05)
    assert rec["sliders"]["body.build.muscle"] == pytest.approx(0.60)
