#!/usr/bin/env python3
"""Convert an AnthroForge skinned GLB into a Unity/VRChat-friendly FBX.

Run with Blender:
  blender --background --python export_unity_fbx.py -- --input avatar.glb --output avatar_vrchat.fbx --profile vrchat

This converts the existing skinned GLB; it does not fabricate missing
facial expressions, eye-look bones, PhysBones, colliders, or Unity SDK setup.
Those requirements are reported explicitly in the companion JSON.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
import bpy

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
GENITAL_BONES = ("GenBase", "GenScrot", "Gen01", "Gen02", "Gen03", "Gen04")


def strip_genital_weights_on_mesh(
    obj,
    genital_names: tuple[str, ...] = GENITAL_BONES,
    fallback_group_name: str = "Pelvis",
) -> list[str]:
    """Transfer any genital vertex weights to Pelvis, remove genital groups, and normalize."""
    genital_set = set(genital_names)
    genital_groups = [vg for vg in list(obj.vertex_groups) if vg.name in genital_set]
    if not genital_groups:
        return []

    genital_indices = {vg.index for vg in genital_groups}
    fallback_group = obj.vertex_groups.get(fallback_group_name)
    if fallback_group is None:
        fallback_group = obj.vertex_groups.new(name=fallback_group_name)

    mesh_data = obj.data
    for vertex in mesh_data.vertices:
        transfer = 0.0
        for elem in vertex.groups:
            if elem.group in genital_indices:
                transfer += float(elem.weight)
        if transfer > 0.0:
            fallback_group.add([vertex.index], transfer, "ADD")

    removed_names = sorted(vg.name for vg in genital_groups)
    for vg in genital_groups:
        obj.vertex_groups.remove(vg)

    # Normalize remaining weights so smooth pelvis deformation stays unit-summed.
    for vertex in mesh_data.vertices:
        total = sum(float(elem.weight) for elem in vertex.groups)
        if total > 0.0:
            for elem in vertex.groups:
                elem.weight = float(elem.weight) / total
    return removed_names


def strip_genital_bones_from_armature(
    armature,
    meshes,
    *,
    bpy_mod=None,
    genital_names: tuple[str, ...] = GENITAL_BONES,
) -> list[str]:
    """Strip residual genital bones and vertex groups from SFW imports."""
    bpy_ref = bpy_mod if bpy_mod is not None else bpy
    genital_set = set(genital_names)
    for obj in meshes:
        strip_genital_weights_on_mesh(obj, genital_names=genital_names)

    present = sorted(b.name for b in armature.data.bones if b.name in genital_set)
    if not present:
        return []

    bpy_ref.ops.object.select_all(action="DESELECT")
    armature.select_set(True)
    bpy_ref.context.view_layer.objects.active = armature
    bpy_ref.ops.object.mode_set(mode="EDIT")
    try:
        edit_bones = armature.data.edit_bones
        for name in present:
            eb = edit_bones.get(name)
            if eb is not None:
                edit_bones.remove(eb)
    finally:
        bpy_ref.ops.object.mode_set(mode="OBJECT")
    return present


def parse_args(argv: list[str] | None = None):
    if argv is None:
        argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--profile", choices=("vrchat", "unity", "unreal"), default="vrchat")
    p.add_argument(
        "--adult-content",
        action="store_true",
        default=False,
        help="Retain optional adult genital bones (default strips them for SFW exports).",
    )
    return p.parse_args(argv)

def main():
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
    stripped_genital_bones: list[str] = []
    if not args.adult_content:
        stripped_genital_bones = strip_genital_bones_from_armature(armature, meshes, bpy_mod=bpy)
    source_names = {b.name for b in armature.data.bones}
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
    genital_present = sorted(final_names & set(GENITAL_BONES))
    if not args.adult_content and genital_present:
        raise RuntimeError("SFW FBX export retained genital bones: " + ", ".join(genital_present))
    missing_humanoid = sorted(set(REQUIRED_HUMANOID) - final_names)
    if missing_humanoid:
        raise RuntimeError("Unity Humanoid mapping incomplete: " + ", ".join(missing_humanoid))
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
    report = {
        "schema": "anthroforge.avatar-export/v1", "profile": args.profile,
        "source": str(source), "output": str(output), "format": "FBX",
        "mesh_objects": len(meshes), "armature": armature.name,
        "bone_count": len(final_names), "required_humanoid_bones": list(REQUIRED_HUMANOID),
        "missing_humanoid_bones": missing_humanoid, "mapped_bones": BONE_RENAME,
        "adult_content_enabled": bool(args.adult_content),
        "stripped_genital_bones": stripped_genital_bones,
        "genital_bones_present": genital_present,
        "status": "fbx_written_unity_import_validation_required",
        "not_provided": ([
            "eye-look bones and constraints", "viseme blendshapes and expression menu",
            "blink and facial expression blendshapes", "VRChat PhysBones and colliders",
            "Unity Humanoid Avatar configuration", "VRChat SDK build and performance validation",
        ] if args.profile == "vrchat" else ["target-engine import and retarget validation"]),
        "warning": "FBX generation succeeded; this is not proof of a VRChat-upload-ready avatar.",
    }
    report_path = output.with_suffix(output.suffix + ".avatar-report.json")
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), "report": str(report_path), "status": report["status"]}))

if __name__ == "__main__":
    main()
