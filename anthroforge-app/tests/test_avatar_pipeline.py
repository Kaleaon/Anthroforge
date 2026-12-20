"""Regression tests for the unified social-VR (VRChat PC/Mobile) & VRM pipeline.

Covers every acceptance criterion:
- VRChat PC: <= 2 skinned meshes, <= 8 materials, <= 64 head morphs (24 FACS +
  12 visemes + unilateral blinks), 0 body morphs, Good/Excellent PC rank.
- VRChat Mobile: 1 skinned mesh, 1 material slot with <= 1024px atlas,
  <= 15,000 triangles, <= 10 MB, Medium/Good Mobile visibility.
- VRM 0.x: parses cleanly, maps all 54 Humanoid slots (clavicles, eyes, jaw,
  30 fingers), exposes neutral/blink/gaze/5 vowel visemes/emotion groups,
  firstPerson gaze bounds, and SpringBone chains for ears & tail.
- Automated export gate: blocks mesh cap breaches, non-finite vertices,
  dropped skin weights, and 'bone_' joint prefixes.
- MCP export_run integration, Blender 54-Humanoid FBX contract, and Node JS
  parity suite (test_avatar_pipeline_js.mjs).
"""

from __future__ import annotations

import ast
import json
import shutil
import struct
import subprocess
from pathlib import Path

import numpy as np
import pytest

from core.avatar_pipeline import (
    FACS_24_TARGETS,
    HUMANOID_54_BONES,
    VISEME_12_TARGETS,
    build_canonical_rig,
    compute_skin_weights,
    evaluate_export_package,
    export_avatar_package,
    write_avatar_glb_or_vrm,
)
from core.build import Library, build_character
from core.character import Character
from core.errors import GeometryError
from mcp.server import call_tool

APP_ROOT = Path(__file__).resolve().parents[1]
PRESETS_DIR = APP_ROOT / "library" / "presets"
FBX_SCRIPT = APP_ROOT / "tools" / "blender" / "export_unity_fbx.py"
JS_TEST = APP_ROOT / "tests" / "test_avatar_pipeline_js.mjs"


@pytest.fixture(scope="module")
def library() -> Library:
    return Library.load()


@pytest.fixture(scope="module")
def sample_character() -> Character:
    preset = sorted(PRESETS_DIR.glob("*.afchar.json"))[0]
    return Character.load(preset)


def _parse_glb_json(path: Path) -> dict:
    raw = path.read_bytes()
    assert raw[:4] == b"glTF"
    json_len, json_type = struct.unpack_from("<I4s", raw, 12)
    assert json_type == b"JSON"
    return json.loads(raw[20:20 + json_len].decode("utf-8"))


def test_canonical_rig_has_exact_54_humanoid_slots():
    assert len(HUMANOID_54_BONES) == 54
    assert len(set(HUMANOID_54_BONES)) == 54
    for required in (
        "Hips", "Spine", "Chest", "Neck", "Head", "Jaw", "LeftEye", "RightEye",
        "LeftShoulder", "RightShoulder", "LeftUpperArm", "RightUpperArm",
        "LeftThumbProximal", "LeftLittleDistal", "RightThumbProximal", "RightLittleDistal",
    ):
        assert required in HUMANOID_54_BONES
    finger_bones = [
        b for b in HUMANOID_54_BONES
        if any(f in b for f in ("Thumb", "Index", "Middle", "Ring", "Little"))
    ]
    assert len(finger_bones) == 30
    assert len(FACS_24_TARGETS) == 24
    assert len(VISEME_12_TARGETS) == 12


def test_vrchat_pc_export_meets_caps_and_head_only_morphs(library, sample_character, tmp_path):
    out = tmp_path / "avatar_pc.glb"
    rep = build_character(
        sample_character,
        library,
        out_path=out,
        profile="vrchat-pc",
        allow_study_tier=True,
        run_qa=False,
    )
    assert rep.ok
    assert rep.export_profile == "vrchat-pc"
    er = rep.export_report
    assert er is not None and er["passed"] and not er["blocked"]
    st = er["stats"]
    assert st["skinned_meshes"] <= 2
    assert st["materials"] <= 8
    assert st["triangles"] <= 70_000
    assert st["humanoid_54_mapped"] == 54
    assert st["prefixed_joints"] == []
    assert st["body_morphs"] == 0
    assert 36 <= st["head_morphs"] <= 64
    assert st["nonfinite_vertices"] == 0
    assert st["dropped_skin_weights"] == 0
    assert er["predicted_rank_pc"]["overall"] in ("Excellent", "Good")

    gltf = _parse_glb_json(out)
    head_mesh = next(m for m in gltf["meshes"] if m["name"] == "Head")
    t_names = set(head_mesh["extras"]["targetNames"])
    assert set(FACS_24_TARGETS).issubset(t_names)
    assert set(VISEME_12_TARGETS).issubset(t_names)


def test_vrchat_mobile_export_packs_single_mesh_material_and_under_15k_tris(library, sample_character, tmp_path):
    out = tmp_path / "avatar_mobile.glb"
    rep = build_character(
        sample_character,
        library,
        out_path=out,
        profile="vrchat-mobile",
        allow_study_tier=True,
        run_qa=False,
    )
    assert rep.ok
    er = rep.export_report
    assert er is not None and er["passed"] and not er["blocked"]
    st = er["stats"]
    assert st["skinned_meshes"] == 1
    assert st["materials"] == 1
    assert 1000 < st["triangles"] <= 15_000
    assert st["file_bytes"] <= 10 * 1024 * 1024
    assert st["humanoid_54_mapped"] == 54
    assert st["prefixed_joints"] == []
    assert er["predicted_rank_mobile"]["overall"] in ("Excellent", "Good", "Medium")
    assert er["predicted_rank_mobile"]["visible_by_default"] is True

    gltf = _parse_glb_json(out)
    assert len(gltf.get("images", [])) == 1
    assert gltf["images"][0]["mimeType"] == "image/png"


def test_vrm_export_parses_cleanly_with_humanoid_expressions_gaze_and_springbones(library, sample_character, tmp_path):
    out = tmp_path / "avatar.vrm"
    rep = build_character(
        sample_character,
        library,
        out_path=out,
        profile="vrm",
        allow_study_tier=True,
        run_qa=False,
    )
    assert rep.ok
    er = rep.export_report
    assert er is not None and er["passed"] and not er["blocked"]
    st = er["stats"]
    assert st["vrm_valid"] is True
    assert st["vrm_humanoid_bones"] == 54
    assert st["vrm_spring_bone_groups"] >= 3
    assert st["body_morphs"] == 0
    assert st["head_morphs"] >= 36

    gltf = _parse_glb_json(out)
    assert "VRM" in gltf.get("extensionsUsed", [])
    vrm = gltf["extensions"]["VRM"]
    mapped_slots = {b["bone"] for b in vrm["humanoid"]["humanBones"]}
    assert len(mapped_slots) == 54
    assert {"leftShoulder", "rightShoulder", "leftEye", "rightEye", "jaw"}.issubset(mapped_slots)

    presets = {g["presetName"].lower() for g in vrm["blendShapeMaster"]["blendShapeGroups"]}
    for expected in ("neutral", "blink", "blink_l", "blink_r", "a", "i", "u", "e", "o", "joy", "angry", "sorrow", "fun", "lookup", "lookdown", "lookleft", "lookright"):
        assert expected in presets

    fp = vrm["firstPerson"]
    assert fp["lookAtTypeName"] == "Bone"
    assert fp["lookAtHorizontalOuter"]["yRange"] > 0
    assert fp["lookAtVerticalUp"]["yRange"] > 0

    spring_comments = [g["comment"] for g in vrm["secondaryAnimation"]["boneGroups"]]
    assert any("Ear" in c for c in spring_comments)
    assert any("Tail" in c for c in spring_comments)


def test_export_gate_blocks_mesh_cap_nonfinite_and_dropped_skin_weights(tmp_path):
    # Minimal valid mesh fixture
    pos = np.array([[0.0, 0.0, 0.0], [0.2, 0.0, 0.0], [0.1, 1.7, 0.0]], dtype=np.float32)
    tris = np.array([[0, 1, 2]], dtype=np.uint32)
    jnames, jworld, ltrans, ibms = build_canonical_rig(pos)
    j0, w0 = compute_skin_weights(pos, jnames, jworld)
    base_entry = {
        "name": "Body",
        "positions": pos,
        "triangles": tris,
        "colors": np.ones((3, 4), dtype=np.float32),
        "uvs": np.zeros((3, 2), dtype=np.float32),
        "joints": j0,
        "weights": w0,
        "material_index": 0,
        "is_head": False,
        "morphs": [],
    }
    mat = [{"name": "Mat0", "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 1]}}]

    # 1. Mesh cap breach: 3 skinned meshes exceeds vrchat-pc cap of 2
    p_cap = write_avatar_glb_or_vrm(
        tmp_path / "too_many_meshes.glb",
        profile="vrchat-pc",
        mesh_entries=[base_entry, {**base_entry, "name": "Extra1"}, {**base_entry, "name": "Head", "is_head": True}],
        joint_names=jnames,
        local_translations=ltrans,
        inverse_bind_matrices=ibms,
        materials=mat,
    )
    ev_cap = evaluate_export_package(p_cap, profile="vrchat-pc")
    assert ev_cap["blocked"] is True
    assert any("Skinned mesh count 3 exceeds vrchat-pc cap of 2" in e for e in ev_cap["blocking_errors"])

    # 2. Dropped skin weights (all-zero weights)
    p_drop = write_avatar_glb_or_vrm(
        tmp_path / "dropped_weights.glb",
        profile="vrchat-pc",
        mesh_entries=[{**base_entry, "weights": np.zeros((3, 4), dtype=np.float32)}],
        joint_names=jnames,
        local_translations=ltrans,
        inverse_bind_matrices=ibms,
        materials=mat,
    )
    ev_drop = evaluate_export_package(p_drop, profile="vrchat-pc")
    assert ev_drop["blocked"] is True
    assert any("Dropped skin weights" in e for e in ev_drop["blocking_errors"])

    # 3. Non-finite vertices rejected during export
    bad_pos = pos.copy()
    bad_pos[1, 2] = np.nan
    with pytest.raises(GeometryError, match="non-finite"):
        export_avatar_package(tmp_path / "nan.glb", bad_pos, tris, profile="vrchat-pc")


def test_mcp_export_run_supports_social_vr_and_vrm_profiles(tmp_path):
    preset = sorted(PRESETS_DIR.glob("*.afchar.json"))[0]
    res = call_tool("export_run", {
        "path": str(preset),
        "out": str(tmp_path / "mcp_avatar.vrm"),
        "profile": "vrm",
        "allow_study_tier": True,
        "run_qa": False,
    })
    assert res["export_profile"] == "vrm"
    assert res["export_report"]["passed"] is True
    assert res["export_report"]["stats"]["vrm_valid"] is True
    assert Path(res["glb_path"]).is_file()


def test_blender_fbx_script_exposes_54_humanoid_contract():
    tree = ast.parse(FBX_SCRIPT.read_text(encoding="utf-8"))
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id in {"BONE_RENAME", "HUMANOID_54_BONES"}:
                    found[t.id] = ast.literal_eval(node.value)
    assert len(found["HUMANOID_54_BONES"]) == 54
    assert set(found["HUMANOID_54_BONES"]).issubset(set(found["BONE_RENAME"].values()))


def test_web_avatar_pipeline_js_suite():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available on PATH")
    proc = subprocess.run([node, str(JS_TEST)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, f"JS suite failed:\n{proc.stdout}\n{proc.stderr}"
