"""Static contract tests for the Blender Unity/VRChat FBX sidecar.

The script runs inside Blender's Python, so the normal pytest environment
checks its syntax and the mapping contract without importing bpy.
"""
import ast
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "blender" / "export_unity_fbx.py"


def _constants():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {
                    "BONE_RENAME", "REQUIRED_HUMANOID", "PROFILE_EXPORT_FLAGS"
                }:
                    found[target.id] = ast.literal_eval(node.value)
    return found


def test_blender_export_script_is_valid_python():
    ast.parse(SCRIPT.read_text(encoding="utf-8"))


def test_humanoid_required_bones_have_unique_source_bones():
    values = _constants()
    mapping = values["BONE_RENAME"]
    required = values["REQUIRED_HUMANOID"]
    assert set(required).issubset(set(mapping.values()))
    # Unity Humanoid requires a unique transform for each mapped body bone.
    required_sources = [source for source, target in mapping.items() if target in required]
    assert len(required_sources) == len(set(required_sources))


def test_profile_export_flags_are_distinct_across_vrchat_unity_and_unreal():
    values = _constants()
    profiles = values["PROFILE_EXPORT_FLAGS"]
    assert set(profiles) == {"vrchat", "unity", "unreal"}
    assert profiles["vrchat"] != profiles["unity"]
    assert profiles["vrchat"] != profiles["unreal"]
    assert profiles["unity"] != profiles["unreal"]
    # Unreal uses Z-up + ROOT armature node; Unity/VRChat use Y-up + NULL armature node
    assert profiles["unreal"]["axis_up"] == "Z"
    assert profiles["unreal"]["armature_nodetype"] == "ROOT"
    assert profiles["vrchat"]["axis_up"] == "Y"
    assert profiles["vrchat"]["embed_textures"] is True
    assert profiles["unity"]["axis_up"] == "Y"
    assert profiles["unity"]["apply_scale_options"] == "FBX_SCALE_UNITS"


def test_vrchat_export_does_not_claim_sdk_readiness():
    source = SCRIPT.read_text(encoding="utf-8")
    assert "fbx_written_unity_import_validation_required" in source
    assert "VRChat SDK build and performance validation" in source
