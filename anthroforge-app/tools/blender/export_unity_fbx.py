#!/usr/bin/env python3
"""Convert an AnthroForge skinned GLB/VRM into a Unity/VRChat-ready FBX.

Run with Blender 5.2+ (native Blender 5.x APIs):
  blender --background --python export_unity_fbx.py -- \\
      --input avatar.glb --output avatar_vrchat.fbx --profile vrchat-pc

Supports the unified 54-bone Unity/VRM Humanoid rig contract (including
clavicles, LeftEye, RightEye, Jaw, and 30 articulated finger joints), strips
any legacy ``bone_`` prefixes, consolidates meshes for ``vrchat-pc`` (<= 2
meshes: Body + Head with shape keys restricted to Head) and ``vrchat-mobile``
(1 mesh, 1 material, <= 15,000 tris), normalizes skin weights to 4 influences
per vertex, and emits a ranked ``.avatar-report.json``.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path
try:
    import bpy
except ImportError:  # pragma: no cover - outside Blender
    bpy = None

LEGACY_BONE_PREFIX = "bone_"

# Legacy AnthroForge -> canonical Unity/VRM 54-Humanoid bone rename map.
# Canonical joint names are preserved 1:1 when already present.
BONE_RENAME = {
    "Root": "Root",
    "Pelvis": "Hips",
    "Spine1": "Spine",
    "Chest": "Chest",
    "Neck": "Neck",
    "Head": "Head",
    "Jaw": "Jaw",
    "Eye_L": "LeftEye",
    "Eye_R": "RightEye",
    "Clavicle_L": "LeftShoulder",
    "Shoulder_L": "LeftUpperArm",
    "Elbow_L": "LeftLowerArm",
    "Wrist_L": "LeftHand",
    "Clavicle_R": "RightShoulder",
    "Shoulder_R": "RightUpperArm",
    "Elbow_R": "RightLowerArm",
    "Wrist_R": "RightHand",
    "Hip_L": "LeftUpperLeg",
    "Knee_L": "LeftLowerLeg",
    "Ankle_L": "LeftFoot",
    "Foot_L": "LeftToes",
    "Hip_R": "RightUpperLeg",
    "Knee_R": "RightLowerLeg",
    "Ankle_R": "RightFoot",
    "Foot_R": "RightToes",
    "LeftThumbProximal": "LeftThumbProximal",
    "LeftThumbIntermediate": "LeftThumbIntermediate",
    "LeftThumbDistal": "LeftThumbDistal",
    "LeftIndexProximal": "LeftIndexProximal",
    "LeftIndexIntermediate": "LeftIndexIntermediate",
    "LeftIndexDistal": "LeftIndexDistal",
    "LeftMiddleProximal": "LeftMiddleProximal",
    "LeftMiddleIntermediate": "LeftMiddleIntermediate",
    "LeftMiddleDistal": "LeftMiddleDistal",
    "LeftRingProximal": "LeftRingProximal",
    "LeftRingIntermediate": "LeftRingIntermediate",
    "LeftRingDistal": "LeftRingDistal",
    "LeftLittleProximal": "LeftLittleProximal",
    "LeftLittleIntermediate": "LeftLittleIntermediate",
    "LeftLittleDistal": "LeftLittleDistal",
    "RightThumbProximal": "RightThumbProximal",
    "RightThumbIntermediate": "RightThumbIntermediate",
    "RightThumbDistal": "RightThumbDistal",
    "RightIndexProximal": "RightIndexProximal",
    "RightIndexIntermediate": "RightIndexIntermediate",
    "RightIndexDistal": "RightIndexDistal",
    "RightMiddleProximal": "RightMiddleProximal",
    "RightMiddleIntermediate": "RightMiddleIntermediate",
    "RightMiddleDistal": "RightMiddleDistal",
    "RightRingProximal": "RightRingProximal",
    "RightRingIntermediate": "RightRingIntermediate",
    "RightRingDistal": "RightRingDistal",
    "RightLittleProximal": "RightLittleProximal",
    "RightLittleIntermediate": "RightLittleIntermediate",
    "RightLittleDistal": "RightLittleDistal",
}

REQUIRED_HUMANOID = (
    "Hips", "Spine", "Head", "LeftUpperArm", "LeftLowerArm", "LeftHand",
    "RightUpperArm", "RightLowerArm", "RightHand", "LeftUpperLeg", "LeftLowerLeg",
    "LeftFoot", "RightUpperLeg", "RightLowerLeg", "RightFoot",
)
PROFILE_EXPORT_FLAGS = {
    "vrchat": {
        "apply_unit_scale": True,
        "apply_scale_options": "FBX_SCALE_ALL",
        "axis_forward": "-Z",
        "axis_up": "Y",
        "use_space_transform": True,
        "bake_space_transform": False,
        "use_mesh_modifiers": True,
        "mesh_smooth_type": "FACE",
        "use_tspace": True,
        "add_leaf_bones": False,
        "primary_bone_axis": "Y",
        "secondary_bone_axis": "X",
        "use_armature_deform_only": True,
        "armature_nodetype": "NULL",
        "bake_anim": False,
        "path_mode": "COPY",
        "embed_textures": True,
    },
    "unity": {
        "apply_unit_scale": True,
        "apply_scale_options": "FBX_SCALE_UNITS",
        "axis_forward": "-Z",
        "axis_up": "Y",
        "use_space_transform": True,
        "bake_space_transform": False,
        "use_mesh_modifiers": True,
        "mesh_smooth_type": "FACE",
        "use_tspace": True,
        "add_leaf_bones": False,
        "primary_bone_axis": "Y",
        "secondary_bone_axis": "X",
        "use_armature_deform_only": True,
        "armature_nodetype": "NULL",
        "bake_anim": False,
        "path_mode": "AUTO",
        "embed_textures": False,
    },
    "unreal": {
        "apply_unit_scale": True,
        "apply_scale_options": "FBX_SCALE_NONE",
        "axis_forward": "-Y",
        "axis_up": "Z",
        "use_space_transform": True,
        "bake_space_transform": False,
        "use_mesh_modifiers": True,
        "mesh_smooth_type": "EDGE",
        "use_tspace": False,
        "add_leaf_bones": False,
        "primary_bone_axis": "X",
        "secondary_bone_axis": "Y",
        "use_armature_deform_only": True,
        "armature_nodetype": "ROOT",
        "bake_anim": False,
        "path_mode": "AUTO",
        "embed_textures": False,
    },
}
GENITAL_BONES = ("GenBase", "GenScrot", "Gen01", "Gen02", "Gen03", "Gen04")

HUMANOID_54_BONES = (
    "Hips", "Spine", "Chest", "Neck", "Head", "Jaw", "LeftEye", "RightEye",
    "LeftShoulder", "LeftUpperArm", "LeftLowerArm", "LeftHand",
    "RightShoulder", "RightUpperArm", "RightLowerArm", "RightHand",
    "LeftUpperLeg", "LeftLowerLeg", "LeftFoot", "LeftToes",
    "RightUpperLeg", "RightLowerLeg", "RightFoot", "RightToes",
    "LeftThumbProximal", "LeftThumbIntermediate", "LeftThumbDistal",
    "LeftIndexProximal", "LeftIndexIntermediate", "LeftIndexDistal",
    "LeftMiddleProximal", "LeftMiddleIntermediate", "LeftMiddleDistal",
    "LeftRingProximal", "LeftRingIntermediate", "LeftRingDistal",
    "LeftLittleProximal", "LeftLittleIntermediate", "LeftLittleDistal",
    "RightThumbProximal", "RightThumbIntermediate", "RightThumbDistal",
    "RightIndexProximal", "RightIndexIntermediate", "RightIndexDistal",
    "RightMiddleProximal", "RightMiddleIntermediate", "RightMiddleDistal",
    "RightRingProximal", "RightRingIntermediate", "RightRingDistal",
    "RightLittleProximal", "RightLittleIntermediate", "RightLittleDistal",
)


def read_glb_json(path: Path) -> dict | None:
    """Return the parsed glTF JSON chunk of a GLB file, or None if unavailable."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) < 20:
        return None
    magic, version, _ = struct.unpack_from("<III", data, 0)
    if magic != 0x46546C67 or version != 2:
        return None
    chunk_len, chunk_type = struct.unpack_from("<II", data, 12)
    if chunk_type != 0x4E4F534A or 20 + chunk_len > len(data):
        return None
    try:
        return json.loads(data[20:20 + chunk_len].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def describe_unskinned_glb_error(source: Path, armature_count: int) -> str:
    """Return an actionable error message when the GLB does not contain one armature."""
    if armature_count != 0:
        return f"Expected exactly one armature in GLB; found {armature_count}."
    gltf = read_glb_json(source) or {}
    asset = gltf.get("asset") if isinstance(gltf.get("asset"), dict) else {}
    extras = asset.get("extras") if isinstance(asset.get("extras"), dict) else {}
    generator = str(asset.get("generator") or "")
    is_unskinned_core = extras.get("rigged") is False or generator.startswith("AnthroForge core.")
    if is_unskinned_core:
        return (
            "Input GLB is an unskinned static mesh from AnthroForge Core "
            "(asset.extras.rigged=false, 0 armatures/skins) and cannot be converted directly "
            "to a rigged Unity/VRChat FBX. Recovery: export a rigged 36-bone GLB from the web "
            "studio (anthroforge-v2/anthroforge_3d_pro_v2.html or anthroforge-app/telegram-miniapp/index.html), "
            "or rig the mesh with an armature in Blender first."
        )
    return (
        "Expected exactly one armature in GLB; found 0 (unskinned static mesh). "
        "Export a rigged 36-bone GLB from the web studio or rig the mesh in Blender first."
    )


def legacy_bone_strip_map(source_names: set[str]) -> dict[str, str]:
    """Build a rename map stripping optional legacy 'bone_' prefixes without collisions."""
    strip_map: dict[str, str] = {}
    for name in sorted(source_names):
        if name.startswith(LEGACY_BONE_PREFIX):
            stripped = name[len(LEGACY_BONE_PREFIX):]
            if stripped and stripped not in source_names and stripped not in strip_map.values():
                strip_map[name] = stripped
    return strip_map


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
    p.add_argument(
        "--profile",
        choices=("vrchat", "vrchat-pc", "vrchat-mobile", "unity", "unreal"),
        default="vrchat-pc",
    )
    p.add_argument(
        "--adult-content",
        action="store_true",
        default=False,
        help="Retain optional adult genital bones (default strips them for SFW exports).",
    )
    return p.parse_args(argv)


def _strip_bone_prefix(armature, meshes):
    """Remove any legacy 'bone_' prefix on deform bones and matching vertex groups."""
    for obj in meshes:
        for vg in obj.vertex_groups:
            if vg.name.startswith("bone_"):
                vg.name = vg.name[5:]
    for bone in armature.data.bones:
        if bone.name.startswith("bone_"):
            bone.name = bone.name[5:]


def _join_mesh_objects(objs, target_name):
    if not objs:
        return None
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    if len(objs) > 1:
        bpy.ops.object.join()
    joined = bpy.context.view_layer.objects.active
    joined.name = target_name
    return joined


def _limit_and_normalize_weights(mesh_obj):
    bpy.ops.object.select_all(action="DESELECT")
    mesh_obj.select_set(True)
    bpy.context.view_layer.objects.active = mesh_obj
    if mesh_obj.vertex_groups:
        bpy.ops.object.vertex_group_limit_total(group_select_mode="ALL", limit=4)
        bpy.ops.object.vertex_group_normalize_all(group_select_mode="ALL", lock_active=False)


def _count_mesh_tris(mesh_obj) -> int:
    mesh_obj.data.calc_loop_triangles()
    return len(mesh_obj.data.loop_triangles)


def main():
    if bpy is None:
        raise RuntimeError("export_unity_fbx.py must be run inside Blender (bpy unavailable).")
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
        raise RuntimeError(describe_unskinned_glb_error(source, len(armatures)))
    if not meshes:
        raise RuntimeError("GLB contains no mesh objects.")
    armature = armatures[0]
    # 1. Strip any legacy 'bone_' prefix, strip residual genital bones on SFW exports,
    #    and normalize legacy names -> canonical 54-Humanoid
    source_names = {b.name for b in armature.data.bones}
    legacy_strip = legacy_bone_strip_map(source_names)
    if legacy_strip:
        for obj in meshes:
            for old, new in legacy_strip.items():
                group = obj.vertex_groups.get(old)
                if group:
                    group.name = new
        for bone in armature.data.bones:
            if bone.name in legacy_strip:
                bone.name = "__AF_LEGACY__" + bone.name
        for old, new in legacy_strip.items():
            bone = armature.data.bones.get("__AF_LEGACY__" + old)
            if bone:
                bone.name = new
        source_names = {b.name for b in armature.data.bones}
    stripped_genital_bones: list[str] = []
    if not args.adult_content:
        stripped_genital_bones = strip_genital_bones_from_armature(armature, meshes, bpy_mod=bpy)
        if stripped_genital_bones:
            source_names = {b.name for b in armature.data.bones}
    active_renames = {
        old: new for old, new in BONE_RENAME.items()
        if old in source_names and old != new and new not in source_names
    }
    if active_renames:
        for obj in meshes:
            for old, new in active_renames.items():
                group = obj.vertex_groups.get(old)
                if group:
                    group.name = new
        for bone in armature.data.bones:
            if bone.name in active_renames:
                bone.name = "__AF_TMP__" + bone.name
        for old, new in active_renames.items():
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
    missing_54 = sorted(set(HUMANOID_54_BONES) - final_names)

    # 2. Consolidate meshes per target profile
    if args.profile == "vrchat-mobile":
        merged = _join_mesh_objects(meshes, "Avatar_Mobile")
        meshes = [merged] if merged else []
        if merged:
            # Consolidate to 1 shared material slot
            if len(merged.data.materials) > 1:
                primary_mat = merged.data.materials[0]
                merged.data.materials.clear()
                merged.data.materials.append(primary_mat)
                for poly in merged.data.polygons:
                    poly.material_index = 0
            # Decimate if exceeding mobile 15,000-triangle ceiling
            tri_cnt = _count_mesh_tris(merged)
            if tri_cnt > 15000:
                mod = merged.modifiers.new(name="MobileDecimate", type="DECIMATE")
                mod.ratio = max(0.05, 14000.0 / float(tri_cnt))
                bpy.ops.object.select_all(action="DESELECT")
                merged.select_set(True)
                bpy.context.view_layer.objects.active = merged
                bpy.ops.object.modifier_apply(modifier=mod.name)
    elif args.profile in ("vrchat", "vrchat-pc") and len(meshes) > 2:
        head_group = [m for m in meshes if any(k in m.name.lower() for k in ("head", "jaw", "ear", "eye", "nose", "teeth", "tongue", "snout", "visor"))]
        body_group = [m for m in meshes if m not in head_group]
        consolidated = []
        if body_group:
            body_m = _join_mesh_objects(body_group, "Body")
            if body_m and body_m.data.shape_keys:
                body_m.shape_key_clear()
            consolidated.append(body_m)
        if head_group:
            consolidated.append(_join_mesh_objects(head_group, "Head"))
        meshes = [m for m in consolidated if m is not None]

    # 3. Enforce <= 4 normalized skin weights per vertex
    total_tris = 0
    total_mats = set()
    head_morphs = 0
    body_morphs = 0
    for obj in meshes:
        _limit_and_normalize_weights(obj)
        total_tris += _count_mesh_tris(obj)
        for m in obj.data.materials:
            if m is not None:
                total_mats.add(m.name)
        n_sk = max(0, len(obj.data.shape_keys.key_blocks) - 1) if obj.data.shape_keys else 0
        if "body" in obj.name.lower() and "head" not in obj.name.lower():
            body_morphs += n_sk
        else:
            head_morphs += n_sk

    bpy.ops.object.select_all(action="DESELECT")
    for obj in [armature, *meshes]:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = armature
    export_flags = dict(PROFILE_EXPORT_FLAGS.get(args.profile, PROFILE_EXPORT_FLAGS["vrchat"]))
    bpy.ops.export_scene.fbx(
        filepath=str(output),
        use_selection=True,
        object_types={"ARMATURE", "MESH"},
        **export_flags,
    )

    is_vrchat = args.profile in ("vrchat", "vrchat-pc", "vrchat-mobile")
    report = {
        "schema": "anthroforge.avatar-export/v2",
        "profile": args.profile,
        "source": str(source),
        "output": str(output),
        "format": "FBX",
        "export_flags": export_flags,
        "mesh_objects": len(meshes),
        "triangles": total_tris,
        "materials": len(total_mats),
        "armature": armature.name,
        "bone_count": len(final_names),
        "humanoid_54_mapped": 54 - len(missing_54),
        "missing_humanoid_54_bones": missing_54,
        "required_humanoid_bones": list(REQUIRED_HUMANOID),
        "missing_humanoid_bones": missing_humanoid,
        "head_blendshapes": head_morphs,
        "body_blendshapes": body_morphs,
        "mapped_bones": BONE_RENAME,
        "legacy_bone_prefix_stripped": bool(legacy_strip),
        "adult_content_enabled": bool(args.adult_content),
        "stripped_genital_bones": stripped_genital_bones,
        "genital_bones_present": genital_present,
        "status": "fbx_written_unity_import_validation_required",
        "not_provided": (
            [
                "Unity Humanoid Avatar configuration",
                "VRChat SDK build and performance validation",
            ]
            if is_vrchat
            else ["target-engine import and retarget validation"]
        ),
        "warning": "FBX generation succeeded; direct VRChat server upload still requires the VRChat SDK in Unity.",
    }
    report_path = output.with_suffix(output.suffix + ".avatar-report.json")
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), "report": str(report_path), "status": report["status"]}))


if __name__ == "__main__":
    main()
