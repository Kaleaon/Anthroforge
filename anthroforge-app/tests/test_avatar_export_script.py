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


# ---------------------------------------------------------------------------
# End-to-end contract tests against validate_glb.py and export_unity_fbx.py
# ---------------------------------------------------------------------------

import json
import struct
from types import SimpleNamespace

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
VALIDATE_GLB_PATH = REPO_ROOT / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_skinned_contract_glb(path: Path, joint_names: list[str]) -> Path:
    """Write a minimal valid skinned glTF 2.0 GLB with the given joint names."""
    def pad4(b: bytes) -> bytes:
        return b + b"\x00" * (-len(b) % 4)

    # Closed outward-wound unit tetrahedron (extent ~1.0 m so scale check passes).
    pos = np.array([
        [0.0, 0.0, 0.0],
        [0.0, 1.2, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0],
    ], dtype=np.float32)
    nrm = np.array([
        [-0.57735, -0.57735, -0.57735],
        [0.0, 1.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0],
    ], dtype=np.float32)
    idx = np.array([
        0, 2, 1,
        0, 1, 3,
        0, 3, 2,
        1, 2, 3,
    ], dtype=np.uint32)
    joints_0 = np.zeros((len(pos), 4), dtype=np.uint16)
    weights_0 = np.zeros((len(pos), 4), dtype=np.float32)
    weights_0[:, 0] = 1.0
    ibms = np.repeat(np.eye(4, dtype=np.float32)[None, :, :], len(joint_names), axis=0)

    bin_parts: list[bytes] = []
    views: list[dict] = []
    offset = 0

    def add_view(arr: np.ndarray, target: int | None = None) -> int:
        nonlocal offset
        raw = arr.tobytes()
        padded = pad4(raw)
        bv_idx = len(views)
        entry = {"buffer": 0, "byteOffset": offset, "byteLength": len(raw)}
        if target is not None:
            entry["target"] = target
        views.append(entry)
        bin_parts.append(padded)
        offset += len(padded)
        return bv_idx

    bv_pos = add_view(pos, 34962)
    bv_nrm = add_view(nrm, 34962)
    bv_idx = add_view(idx, 34963)
    bv_jnt = add_view(joints_0, 34962)
    bv_wgt = add_view(weights_0, 34962)
    bv_ibm = add_view(ibms, None)

    accessors = [
        {
            "bufferView": bv_pos, "componentType": 5126, "count": len(pos), "type": "VEC3",
            "min": pos.min(axis=0).tolist(), "max": pos.max(axis=0).tolist(),
        },
        {"bufferView": bv_nrm, "componentType": 5126, "count": len(nrm), "type": "VEC3"},
        {"bufferView": bv_idx, "componentType": 5125, "count": int(idx.size), "type": "SCALAR"},
        {"bufferView": bv_jnt, "componentType": 5123, "count": len(pos), "type": "VEC4"},
        {"bufferView": bv_wgt, "componentType": 5126, "count": len(pos), "type": "VEC4"},
        {"bufferView": bv_ibm, "componentType": 5126, "count": len(joint_names), "type": "MAT4"},
    ]

    # Node 0 is the skinned mesh; nodes 1..N are the skeleton joints.
    nodes = [{"name": "avatar_body", "mesh": 0, "skin": 0}]
    joint_indices = []
    for name in joint_names:
        joint_indices.append(len(nodes))
        nodes.append({"name": name})

    bin_blob = b"".join(bin_parts)
    gltf = {
        "asset": {"version": "2.0", "generator": "AnthroForge test fixture"},
        "scene": 0,
        "scenes": [{"nodes": [0, joint_indices[0]]}],
        "nodes": nodes,
        "meshes": [{
            "name": "avatar_body",
            "primitives": [{
                "attributes": {
                    "POSITION": 0,
                    "NORMAL": 1,
                    "JOINTS_0": 3,
                    "WEIGHTS_0": 4,
                },
                "indices": 2,
                "mode": 4,
            }],
        }],
        "skins": [{
            "name": "anthroForgeSkeleton",
            "joints": joint_indices,
            "inverseBindMatrices": 5,
        }],
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": views,
        "accessors": accessors,
    }
    raw_json = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_blob = raw_json + b" " * (-len(raw_json) % 4)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(json_blob) + 8 + len(bin_blob)))
        fh.write(struct.pack("<I4s", len(json_blob), b"JSON"))
        fh.write(json_blob)
        fh.write(struct.pack("<I4s", len(bin_blob), b"BIN\x00"))
        fh.write(bin_blob)
    return path


class _NamedCollection(list):
    def get(self, name: str):
        for item in self:
            if item.name == name:
                return item
        return None

    def new(self, name: str):
        item = SimpleNamespace(name=name, index=len(self), add=lambda *a, **kw: None)
        self.append(item)
        return item


class _FakeObject:
    def __init__(self, name: str, obj_type: str, *, bones: list[str] | None = None, vgroups: list[str] | None = None):
        self.name = name
        self.type = obj_type
        self.selected = False
        bone_coll = _NamedCollection([SimpleNamespace(name=b) for b in (bones or [])])
        self.data = SimpleNamespace(
            bones=bone_coll,
            edit_bones=bone_coll,
            vertices=[],
            materials=[],
            shape_keys=None,
            loop_triangles=[0, 1, 2, 3],
            calc_loop_triangles=lambda: None,
        )
        self.vertex_groups = _NamedCollection([
            SimpleNamespace(name=g, index=i, add=lambda *a, **kw: None)
            for i, g in enumerate(vgroups or [])
        ])

    def select_set(self, state: bool):
        self.selected = bool(state)


def _make_fake_bpy(export_mod):
    """Build a minimal GLB-backed bpy stub to execute export_unity_fbx.main()."""
    scene_objects: list[_FakeObject] = []
    view_layer = SimpleNamespace(objects=SimpleNamespace(active=None))
    exported_calls: list[dict] = []

    def select_all(action="SELECT"):
        for obj in scene_objects:
            obj.selected = (action == "SELECT")

    def delete(use_global=False):
        scene_objects.clear()

    def import_gltf(filepath: str):
        gltf = export_mod.read_glb_json(Path(filepath))
        assert gltf is not None, f"Fixture {filepath} is not a valid GLB"
        nodes = gltf.get("nodes", [])
        skins = gltf.get("skins", [])
        all_joint_names: list[str] = []
        for idx, skin in enumerate(skins):
            jnames = [nodes[j]["name"] for j in skin.get("joints", []) if j < len(nodes)]
            all_joint_names = jnames
            scene_objects.append(_FakeObject(skin.get("name", f"Armature_{idx}"), "ARMATURE", bones=jnames))
        for idx, mesh in enumerate(gltf.get("meshes", [])):
            scene_objects.append(_FakeObject(mesh.get("name", f"Mesh_{idx}"), "MESH", vgroups=list(all_joint_names)))

    def export_fbx(**kwargs):
        out_path = Path(kwargs["filepath"])
        out_path.write_bytes(b"Kaydara FBX Binary  \x00\x1a\x00")
        exported_calls.append(kwargs)

    fake_bpy = SimpleNamespace(
        context=SimpleNamespace(
            scene=SimpleNamespace(objects=scene_objects),
            view_layer=view_layer,
        ),
        ops=SimpleNamespace(
            object=SimpleNamespace(
                select_all=select_all,
                delete=delete,
                mode_set=lambda mode="OBJECT": None,
                vertex_group_limit_total=lambda **kwargs: None,
                vertex_group_normalize_all=lambda **kwargs: None,
            ),
            import_scene=SimpleNamespace(gltf=import_gltf),
            export_scene=SimpleNamespace(fbx=export_fbx),
        ),
    )
    return fake_bpy, scene_objects, exported_calls


def test_canonical_36_bone_glb_passes_validate_glb_and_unity_fbx(tmp_path, monkeypatch):
    validate_glb = _load_module("validate_glb", VALIDATE_GLB_PATH)
    export_mod = _load_module("export_unity_fbx", SCRIPT)

    glb_path = _write_skinned_contract_glb(tmp_path / "canonical.glb", list(validate_glb.CONTRACT_BONES))
    qa = validate_glb.validate(str(glb_path), role="avatar")
    assert qa["parses"] is True
    assert qa["status"]["skin"] == "ok"
    assert qa["status"]["contract"] == "ok"
    assert qa["skin"]["contract_full_match"] is True
    assert qa["skin"]["contract_matched"] == 36
    assert qa["skin"]["contract_missing"] == []
    assert qa["skin"]["contract_extra"] == []

    fake_bpy, scene_objects, exported_calls = _make_fake_bpy(export_mod)
    out_fbx = tmp_path / "canonical_vrchat.fbx"
    monkeypatch.setattr(export_mod, "bpy", fake_bpy)
    monkeypatch.setattr(
        sys, "argv",
        ["blender", "--", "--input", str(glb_path), "--output", str(out_fbx), "--profile", "vrchat"],
    )
    export_mod.main()

    assert out_fbx.is_file()
    assert len(exported_calls) == 1
    report = json.loads(out_fbx.with_suffix(".fbx.avatar-report.json").read_text(encoding="utf-8"))
    assert report["missing_humanoid_bones"] == []
    assert report["legacy_bone_prefix_stripped"] is False
    assert report["adult_content_enabled"] is False
    assert set(report["stripped_genital_bones"]) == set(export_mod.GENITAL_BONES)
    assert report["genital_bones_present"] == []
    assert report["bone_count"] == 36 - len(export_mod.GENITAL_BONES)

    armature = next(o for o in scene_objects if o.type == "ARMATURE")
    mesh = next(o for o in scene_objects if o.type == "MESH")
    bone_names = {b.name for b in armature.data.bones}
    vgroup_names = {g.name for g in mesh.vertex_groups}
    assert set(export_mod.REQUIRED_HUMANOID).issubset(bone_names)
    assert set(export_mod.REQUIRED_HUMANOID).issubset(vgroup_names)
    assert "Tail_1" in bone_names and "Ear_L" in bone_names


def test_legacy_bone_prefixed_glb_rejected_by_qa_but_normalized_by_fbx_sidecar(tmp_path, monkeypatch):
    validate_glb = _load_module("validate_glb", VALIDATE_GLB_PATH)
    export_mod = _load_module("export_unity_fbx", SCRIPT)

    legacy_joints = [f"bone_{name}" for name in validate_glb.CONTRACT_BONES]
    glb_path = _write_skinned_contract_glb(tmp_path / "legacy_bone_prefix.glb", legacy_joints)
    qa = validate_glb.validate(str(glb_path), role="avatar")
    assert qa["parses"] is True
    assert qa["status"]["contract"] == "fail"
    assert qa["skin"]["contract_matched"] == 0

    fake_bpy, scene_objects, exported_calls = _make_fake_bpy(export_mod)
    out_fbx = tmp_path / "legacy_vrchat.fbx"
    monkeypatch.setattr(export_mod, "bpy", fake_bpy)
    monkeypatch.setattr(
        sys, "argv",
        [
            "blender", "--", "--input", str(glb_path), "--output", str(out_fbx),
            "--profile", "vrchat", "--adult-content",
        ],
    )
    export_mod.main()

    assert out_fbx.is_file()
    assert len(exported_calls) == 1
    report = json.loads(out_fbx.with_suffix(".fbx.avatar-report.json").read_text(encoding="utf-8"))
    assert report["missing_humanoid_bones"] == []
    assert report["legacy_bone_prefix_stripped"] is True
    assert report["adult_content_enabled"] is True
    assert report["bone_count"] == 36

    armature = next(o for o in scene_objects if o.type == "ARMATURE")
    mesh = next(o for o in scene_objects if o.type == "MESH")
    bone_names = {b.name for b in armature.data.bones}
    vgroup_names = {g.name for g in mesh.vertex_groups}
    assert not any(n.startswith("bone_") for n in bone_names)
    assert not any(n.startswith("bone_") for n in vgroup_names)
    assert set(export_mod.REQUIRED_HUMANOID).issubset(bone_names)
    assert "Tail_1" in bone_names


def test_unskinned_core_glb_marks_rigged_false_and_fails_fbx_with_recovery_guidance(tmp_path, monkeypatch):
    from core.geometry import write_glb

    validate_glb = _load_module("validate_glb", VALIDATE_GLB_PATH)
    export_mod = _load_module("export_unity_fbx", SCRIPT)

    pos = np.array([
        [0.0, 0.0, 0.0],
        [0.0, 0.0, 1.2],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
    ], dtype=np.float64)
    tris = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]], dtype=np.int32)
    core_glb = write_glb(tmp_path / "core_static.glb", pos, tris)

    gltf_json = export_mod.read_glb_json(core_glb)
    assert gltf_json is not None
    assert gltf_json["asset"]["extras"]["rigged"] is False

    qa = validate_glb.validate(str(core_glb), role="avatar")
    assert qa["parses"] is True
    assert qa["status"]["skin"] == "warn"
    assert qa["status"]["contract"] == "n/a"

    fake_bpy, _, _ = _make_fake_bpy(export_mod)
    out_fbx = tmp_path / "core_static_vrchat.fbx"
    monkeypatch.setattr(export_mod, "bpy", fake_bpy)
    monkeypatch.setattr(
        sys, "argv",
        ["blender", "--", "--input", str(core_glb), "--output", str(out_fbx), "--profile", "vrchat"],
    )
    with pytest.raises(RuntimeError, match="unskinned static mesh from AnthroForge Core.*rigged=false"):
        export_mod.main()


def test_mcp_export_run_reports_rigged_and_warns_if_unskinned(tmp_path, monkeypatch):
    from core import build as core_build
    from core.geometry import write_glb
    from mcp import server

    # Default Core export_run now emits a 36-bone skinned GLB.
    skinned_out = tmp_path / "mcp_core_skinned.glb"
    res = server.call_tool("export_run", {
        "character": {
            "format": "anthroforge.character", "version": 1,
            "name": "Skinned status check",
            "sliders": {"body.belly.protrusion": 0.5},
        },
        "out": str(skinned_out),
        "allow_study_tier": True,
        "run_qa": False,
    })
    assert res["ok"] is True
    assert res["rigged"] is True
    assert not any("unskinned static geometry" in w for w in res["warnings"])

    # If a Core export ever writes an unskinned GLB, MCP still flags rigged=False and warns.
    unskinned_out = tmp_path / "mcp_core_unskinned.glb"
    pos = np.array([
        [0.0, 0.0, 0.0],
        [0.0, 0.0, 1.2],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
    ], dtype=np.float64)
    tris = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]], dtype=np.int32)
    write_glb(unskinned_out, pos, tris)

    def _fake_unskinned_build(*args, **kwargs):
        return SimpleNamespace(
            ok=True,
            character_id="unskinned_test",
            base_id="test_base",
            head_base_id="test_head",
            export_scale=1.0,
            glb_path=str(unskinned_out),
            stl_path=None,
            base_stl_path=None,
            print_profile=None,
            print_qa=None,
            conformance="clean",
            licence_tier="clean",
            credits_path=None,
            export_profile="glb",
            export_report=None,
            applied=[],
            unapplied=[],
            assembled_parts=[],
            unapplied_parts=[],
            flips_body=0,
            flips_head=0,
            flips_all=0,
            material_ids=[],
            marking_layers=[],
            embedded_textures=0,
            derived={},
            warnings=[],
            qa=None,
            identity={},
        )

    monkeypatch.setattr(core_build, "build_character", _fake_unskinned_build)
    res_unskinned = server.call_tool("export_run", {
        "character": {
            "format": "anthroforge.character", "version": 1,
            "name": "Unskinned warning check",
        },
        "out": str(unskinned_out),
        "run_qa": False,
    })
    assert res_unskinned["ok"] is True
    assert res_unskinned["rigged"] is False
    assert any("unskinned static geometry" in w and "rigged=false" in w for w in res_unskinned["warnings"])


def test_web_exporters_emit_canonical_transform_nodes_and_preserve_joint_markers():
    for rel in (
        "anthroforge-v2/anthroforge_3d_pro_v2.html",
        "anthroforge-app/telegram-miniapp/index.html",
    ):
        html = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "studio-engine.js" in html
        assert "new BABYLON.TransformNode('bone_' + def.name, scene)" not in html
    studio_engine_js = (REPO_ROOT / "anthroforge-app" / "telegram-miniapp" / "studio-engine.js").read_text(encoding="utf-8")
    assert "new BABYLON.TransformNode(def.name, scene)" in studio_engine_js
    assert "new BABYLON.TransformNode('bone_' + def.name, scene)" not in studio_engine_js
    assert "'joint_' + def.name" in studio_engine_js
    assert "AFAvatarPipeline.compileAvatarBinary" in studio_engine_js
    assert "0 bone_ prefixes" in studio_engine_js
    pipeline_js = (REPO_ROOT / "anthroforge-app" / "telegram-miniapp" / "avatar_pipeline.js").read_text(encoding="utf-8")
    assert "Joints carry forbidden bone_ prefix" in pipeline_js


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
