"""Static contract tests for the Blender Unity/VRChat FBX sidecar.

The script runs inside Blender's Python, so the normal pytest environment
checks its syntax and the mapping contract without importing bpy.
"""
import ast
import importlib.util
import sys
import types
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "blender" / "export_unity_fbx.py"


def _constants():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {
                    "BONE_RENAME", "REQUIRED_HUMANOID", "PROFILE_EXPORT_FLAGS", "GENITAL_BONES",
                }:
                    found[target.id] = ast.literal_eval(node.value)
    return found


def _load_script_with_mock_bpy():
    fake_bpy = types.ModuleType("bpy")
    ops_obj = types.SimpleNamespace(
        select_all=lambda action="DESELECT": None,
        mode_set=lambda mode="OBJECT": None,
    )
    fake_bpy.ops = types.SimpleNamespace(object=ops_obj)
    fake_bpy.context = types.SimpleNamespace(
        view_layer=types.SimpleNamespace(objects=types.SimpleNamespace(active=None))
    )
    prev = sys.modules.get("bpy")
    sys.modules["bpy"] = fake_bpy
    try:
        spec = importlib.util.spec_from_file_location("export_unity_fbx_test", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod, fake_bpy
    finally:
        if prev is None:
            sys.modules.pop("bpy", None)
        else:
            sys.modules["bpy"] = prev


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


def test_adult_content_flag_defaults_to_false():
    mod, _ = _load_script_with_mock_bpy()
    args = mod.parse_args(["--input", "in.glb", "--output", "out.fbx"])
    assert args.adult_content is False
    adult_args = mod.parse_args(["--input", "in.glb", "--output", "out.fbx", "--adult-content"])
    assert adult_args.adult_content is True


def test_sfw_strip_removes_genital_bones_and_normalizes_pelvis_weights():
    mod, fake_bpy = _load_script_with_mock_bpy()

    class MockVG:
        def __init__(self, name, index, store):
            self.name = name
            self.index = index
            self._store = store

        def add(self, indices, weight, mode):
            assert mode == "ADD"
            for vi in indices:
                v = self._store[vi]
                for g in v.groups:
                    if g.group == self.index:
                        g.weight += weight
                        return
                v.groups.append(types.SimpleNamespace(group=self.index, weight=weight))

    class MockVGCollection(list):
        def __init__(self, verts):
            super().__init__()
            self._verts = verts

        def get(self, name):
            return next((g for g in self if g.name == name), None)

        def new(self, name):
            vg = MockVG(name, len(self), self._verts)
            self.append(vg)
            return vg

        def remove(self, vg):
            removed_idx = vg.index
            super().remove(vg)
            for v in self._verts:
                v.groups = [g for g in v.groups if g.group != removed_idx]

    v0 = types.SimpleNamespace(
        index=0,
        groups=[
            types.SimpleNamespace(group=0, weight=0.6),
            types.SimpleNamespace(group=1, weight=0.3),
            types.SimpleNamespace(group=2, weight=0.1),
        ],
    )
    vgs = MockVGCollection([v0])
    vgs.new("Pelvis")    # idx 0
    vgs.new("GenBase")   # idx 1
    vgs.new("GenScrot")  # idx 2
    mesh = types.SimpleNamespace(
        vertex_groups=vgs,
        data=types.SimpleNamespace(vertices=[v0]),
    )

    class MockBoneMap(list):
        def get(self, name):
            return next((b for b in self if b.name == name), None)

    bone_names = ["Root", "Pelvis", "Spine1", *mod.GENITAL_BONES]
    bones = MockBoneMap(types.SimpleNamespace(name=n) for n in bone_names)
    armature = types.SimpleNamespace(
        name="Armature",
        select_set=lambda _v: None,
        data=types.SimpleNamespace(bones=bones, edit_bones=bones),
    )

    stripped = mod.strip_genital_bones_from_armature(armature, [mesh], bpy_mod=fake_bpy)
    assert set(stripped) == set(mod.GENITAL_BONES)
    remaining_bones = {b.name for b in armature.data.bones}
    assert not (remaining_bones & set(mod.GENITAL_BONES))
    assert remaining_bones == {"Root", "Pelvis", "Spine1"}
    assert [g.name for g in mesh.vertex_groups] == ["Pelvis"]
    assert len(v0.groups) == 1
    assert abs(v0.groups[0].weight - 1.0) < 1e-9
