#!/usr/bin/env python3
"""Convert an AnthroForge skinned GLB into a Unity/VRChat/Unreal-friendly FBX.

Run with Blender:
  blender --background --python export_unity_fbx.py -- --input avatar.glb --output avatar_vrchat.fbx --profile vrchat
  blender --background --python export_unity_fbx.py -- --input naga.glb --output naga_generic.fbx --profile generic

Supports both ``humanoid`` (biped Unity/VRChat Humanoid rename) and ``generic``
(non-biped centaur, feral quadruped, and naga rigs preserved without fabricating
fake humanoid limbs). In ``--rig-mode auto`` (the default), non-biped armatures
automatically select the ``generic`` rig profile.

This converts the existing skinned GLB; it does not fabricate missing
facial expressions, eye-look bones, PhysBones, colliders, or Unity SDK setup.
Those requirements are reported explicitly in the companion JSON.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

try:
    import bpy
except ImportError:  # pragma: no cover - allows static/unit tests outside Blender
    bpy = None

BONE_RENAME = {
    "Root": "Root", "Pelvis": "Hips", "Spine1": "Spine", "Chest": "Chest",
    "Neck": "Neck", "Head": "Head", "Jaw": "Jaw",
    "Shoulder_L": "LeftUpperArm", "Elbow_L": "LeftLowerArm", "Wrist_L": "LeftHand",
    "Shoulder_R": "RightUpperArm", "Elbow_R": "RightLowerArm", "Wrist_R": "RightHand",
    "Hip_L": "LeftUpperLeg", "Knee_L": "LeftLowerLeg", "Ankle_L": "LeftFoot", "Foot_L": "LeftToes",
    "Hip_R": "RightUpperLeg", "Knee_R": "RightLowerLeg", "Ankle_R": "RightFoot", "Foot_R": "RightToes",
}
REQUIRED_HUMANOID = (
    "Hips", "Spine", "Head", "LeftUpperArm", "LeftLowerArm", "LeftHand",
    "RightUpperArm", "RightLowerArm", "RightHand", "LeftUpperLeg", "LeftLowerLeg",
    "LeftFoot", "RightUpperLeg", "RightLowerLeg", "RightFoot",
)
NON_BIPED_MARKERS = {
    "plan.naga": ("Serpent_1", "Serpent_2"),
    "plan.quadruped_taur": ("BarrelRoot", "RearPelvis"),
    "plan.quadruped_feral": ("ForeHip_L", "HindHip_L"),
}


def detect_body_plan(bone_names: set[str]) -> str:
    """Infer the AnthroForge body plan from an armature's bone names."""
    if any(b in bone_names for b in NON_BIPED_MARKERS["plan.naga"]):
        return "plan.naga"
    if any(b in bone_names for b in NON_BIPED_MARKERS["plan.quadruped_taur"]):
        return "plan.quadruped_taur"
    if any(b in bone_names for b in NON_BIPED_MARKERS["plan.quadruped_feral"]):
        return "plan.quadruped_feral"
    if set(BONE_RENAME).issubset(bone_names):
        return "plan.biped"
    return "plan.generic"


def select_rig_mode(
    bone_names: set[str],
    *,
    profile: str = "vrchat",
    rig_mode: str = "auto",
) -> tuple[str, str]:
    """Resolve ``(effective_rig_mode, detected_body_plan)``.

    Non-biped skeletons (naga, feral quadruped, centaur taur) automatically
    select ``generic`` when ``rig_mode == 'auto'`` so they export cleanly
    without crashing on missing humanoid arms/legs.
    """
    detected_plan = detect_body_plan(bone_names)
    if profile == "generic" or rig_mode == "generic":
        return "generic", detected_plan
    if rig_mode == "humanoid":
        return "humanoid", detected_plan
    # auto mode: humanoid only when the full biped bone set is present and
    # no non-biped plan bones are present.
    if detected_plan == "plan.biped" and set(BONE_RENAME).issubset(bone_names):
        return "humanoid", detected_plan
    return "generic", detected_plan


def build_avatar_report(
    *,
    profile: str,
    rig_mode: str,
    detected_plan: str,
    source: Path,
    output: Path,
    mesh_count: int,
    armature_name: str,
    final_names: set[str],
    missing_humanoid: list[str],
) -> dict:
    """Build the honest companion ``.avatar-report.json`` payload."""
    if rig_mode == "generic":
        return {
            "schema": "anthroforge.avatar-export/v1",
            "profile": profile,
            "rig_profile": "generic",
            "detected_body_plan": detected_plan,
            "source": str(source),
            "output": str(output),
            "format": "FBX",
            "mesh_objects": mesh_count,
            "armature": armature_name,
            "bone_count": len(final_names),
            "bone_names": sorted(final_names),
            "required_humanoid_bones": [],
            "missing_humanoid_bones": [],
            "mapped_bones": {},
            "status": "fbx_written_generic_rig_import_validation_required",
            "not_provided": [
                "Unity Humanoid Avatar retargeting (non-biped Generic rig exported natively)",
                "ground-contact runtime IK solver (bind pose is baked)",
                "target-engine import and animation retarget validation",
            ],
            "warning": (
                "Generic FBX generation succeeded with native AnthroForge bones; "
                "import as a Generic rig in Unity or Skeletal Mesh in Unreal."
            ),
        }
    return {
        "schema": "anthroforge.avatar-export/v1",
        "profile": profile,
        "rig_profile": "humanoid",
        "detected_body_plan": detected_plan,
        "source": str(source),
        "output": str(output),
        "format": "FBX",
        "mesh_objects": mesh_count,
        "armature": armature_name,
        "bone_count": len(final_names),
        "required_humanoid_bones": list(REQUIRED_HUMANOID),
        "missing_humanoid_bones": missing_humanoid,
        "mapped_bones": BONE_RENAME,
        "status": "fbx_written_unity_import_validation_required",
        "not_provided": ([
            "eye-look bones and constraints", "viseme blendshapes and expression menu",
            "blink and facial expression blendshapes", "VRChat PhysBones and colliders",
            "Unity Humanoid Avatar configuration", "VRChat SDK build and performance validation",
        ] if profile == "vrchat" else ["target-engine import and retarget validation"]),
        "warning": "FBX generation succeeded; this is not proof of a VRChat-upload-ready avatar.",
    }


def parse_args(argv=None):
    if argv is None:
        argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--profile", choices=("vrchat", "unity", "unreal", "generic"), default="vrchat")
    p.add_argument("--rig-mode", choices=("auto", "humanoid", "generic"), default="auto")
    return p.parse_args(argv)


def main():
    if bpy is None:
        raise RuntimeError("export_unity_fbx.py must be executed inside Blender Python (bpy unavailable).")
    args = parse_args()
    source, output = args.input.expanduser().resolve(), args.output.expanduser().resolve()
    if not source.is_file():
        raise RuntimeError(f"Input GLB does not exist: {source}")
    if source == output:
        raise RuntimeError("Input and output paths must be different.")
    output.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.import_scene.gltf(filepath=str(source))
    imported = list(bpy.context.scene.objects)
    armatures = [o for o in imported if o.type == "ARMATURE"]
    meshes = [o for o in imported if o.type == "MESH"]
    if len(armatures) != 1:
        raise RuntimeError(f"Expected exactly one armature in GLB; found {len(armatures)}.")
    if not meshes:
        raise RuntimeError("GLB contains no mesh objects.")
    armature = armatures[0]
    source_names = {b.name for b in armature.data.bones}
    rig_mode, detected_plan = select_rig_mode(
        source_names, profile=args.profile, rig_mode=args.rig_mode
    )

    missing_humanoid: list[str] = []
    if rig_mode == "humanoid":
        missing = sorted(set(BONE_RENAME) - source_names)
        if missing:
            raise RuntimeError("GLB is missing expected AnthroForge rig bones: " + ", ".join(missing))
        # Rename matching vertex groups along with their deform bones.
        for obj in meshes:
            for old, new in BONE_RENAME.items():
                group = obj.vertex_groups.get(old)
                if group:
                    group.name = new
        # Temporary names prevent collisions during the rename pass.
        for bone in armature.data.bones:
            if bone.name in BONE_RENAME:
                bone.name = "__AF_TMP__" + bone.name
        for old, new in BONE_RENAME.items():
            bone = armature.data.bones.get("__AF_TMP__" + old)
            if bone:
                bone.name = new
        final_names = {b.name for b in armature.data.bones}
        missing_humanoid = sorted(set(REQUIRED_HUMANOID) - final_names)
        if missing_humanoid:
            raise RuntimeError("Unity Humanoid mapping incomplete: " + ", ".join(missing_humanoid))
    else:
        # Generic rig profile: preserve native non-biped hierarchy without fake limbs.
        final_names = set(source_names)

    bpy.ops.object.select_all(action="DESELECT")
    for obj in [armature, *meshes]:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = armature
    bpy.ops.export_scene.fbx(
        filepath=str(output), use_selection=True, object_types={"ARMATURE", "MESH"},
        apply_unit_scale=True, apply_scale_options="FBX_SCALE_ALL",
        axis_forward="-Z", axis_up="Y", use_space_transform=True,
        bake_space_transform=False, use_mesh_modifiers=True,
        mesh_smooth_type="FACE", use_tspace=True, add_leaf_bones=False,
        primary_bone_axis="Y", secondary_bone_axis="X",
        use_armature_deform_only=True, armature_nodetype="NULL",
        bake_anim=False, path_mode="COPY", embed_textures=True,
    )
    report = build_avatar_report(
        profile=args.profile,
        rig_mode=rig_mode,
        detected_plan=detected_plan,
        source=source,
        output=output,
        mesh_count=len(meshes),
        armature_name=armature.name,
        final_names=final_names,
        missing_humanoid=missing_humanoid,
    )
    report_path = output.with_suffix(output.suffix + ".avatar-report.json")
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), "report": str(report_path), "status": report["status"], "rig_profile": rig_mode}))


if __name__ == "__main__":
    main()
