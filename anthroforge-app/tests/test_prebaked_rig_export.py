"""Tests for prebaked rig packages, grounded/scaled Y-up skinned GLB export,
optional unbaked morph targets, and strict character QA mode.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

from core.build import BuildReport, Library, build_character, run_qa_gauntlet
from core.character import Character
from core.geometry import write_glb
from core.rig import (
    BONE_INDEX,
    CONTRACT_BONES,
    RIG_PARENTS,
    compute_bind_pose_deviation,
    evaluate_posed_lbs,
    posed_part_separation,
    reseat_joints,
)
from mcp import server

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
LIB = APP / "library"

sys.path.insert(0, str(WS / "anthroforge-v2" / "qa-gauntlet"))
import validate_glb as v1  # noqa: E402


@pytest.fixture(scope="module")
def library() -> Library:
    return Library.load(LIB)


@pytest.mark.parametrize("base_id", ["makehuman_hm08", "makehuman_hm08_masculine"])
def test_hm08_base_packages_embed_uvs_36_bone_weights_and_landmarks(library, base_id):
    base = library.bases.load(base_id)
    assert base.has_uvs is True
    assert base.uvs is not None and base.uv_triangles is not None
    assert base.uvs.ndim == 2 and base.uvs.shape[1] == 2 and len(base.uvs) >= base.n_verts
    assert base.uv_triangles.shape == base.triangles.shape
    assert np.isfinite(base.uvs).all()
    assert float(base.uvs.min()) >= 0.0 and float(base.uvs.max()) <= 1.0

    assert base.skin_joints is not None and base.skin_weights is not None
    assert base.skin_joints.shape == (base.n_verts, 4)
    assert base.skin_weights.shape == (base.n_verts, 4)
    assert int(base.skin_joints.max()) < len(CONTRACT_BONES)
    assert np.isfinite(base.skin_weights).all()
    assert float(base.skin_weights.min()) >= 0.0
    row_sums = base.skin_weights.sum(axis=1)
    assert np.allclose(row_sums, 1.0, atol=1e-5)

    assert base.joint_landmark_indices is not None
    assert base.joint_landmark_offsets is not None
    assert base.joint_rest_positions is not None
    assert base.joint_landmark_indices.shape[0] == 36
    assert base.joint_landmark_offsets.shape == (36, 3)
    assert base.joint_rest_positions.shape == (36, 3)

    # Re-seating on rest positions reproduces rest joints cleanly
    reseated = reseat_joints(
        base.positions, base.joint_landmark_indices, base.joint_landmark_offsets
    )
    assert np.allclose(reseated, base.joint_rest_positions, atol=1e-6)
    # Every child bone has non-zero length so Blender/Unity never collapse joints
    for j, parent in enumerate(RIG_PARENTS):
        if parent is not None:
            bone_len = float(np.linalg.norm(reseated[j] - reseated[parent]))
            assert bone_len > 0.01, f"{CONTRACT_BONES[j]} has near-zero length {bone_len}"


def test_sen_preset_exports_grounded_scaled_yup_glb_with_36_contract_joints(tmp_path, library):
    sen = Character.load(LIB / "presets" / "sen.afchar.json")
    out = tmp_path / "sen.glb"
    rep = build_character(sen, library, out_path=out, run_qa=True, allow_study_tier=True)
    assert rep.ok is True
    assert rep.export_scale == pytest.approx(1.74, abs=1e-6)
    assert rep.qa is not None
    assert rep.qa["blocked"] is False
    assert rep.qa["status"]["skin"] == "ok"
    assert rep.qa["status"]["contract"] == "ok"
    assert rep.qa["status"]["scale"] == "ok"

    full = v1.validate(str(out), role="avatar", strict_character=True)
    assert full["up_axis"] == "Y" and full["upright_y"] is True
    assert full["bbox_min"][1] == pytest.approx(0.0, abs=1e-3)
    # Sen's export_scale=1.74 scales hm08 (~1.66 m) to ~2.89–2.95 m
    assert 2.80 <= full["bbox_dims_m"][1] <= 3.10
    assert full["skin"]["present"] is True
    assert full["skin"]["joint_count"] == 36
    assert full["skin"]["contract_matched"] == 36
    assert full["skin"]["contract_full_match"] is True

    gltf, _ = v1.parse_glb(str(out))
    body_attrs = gltf["meshes"][0]["primitives"][0]["attributes"]
    for attr in ("POSITION", "NORMAL", "TEXCOORD_0", "JOINTS_0", "WEIGHTS_0"):
        assert attr in body_attrs


def test_all_15_presets_pass_strict_character_qa_and_bind_pose_deviation(tmp_path, library):
    preset_files = sorted((LIB / "presets").glob("*.afchar.json"))
    assert len(preset_files) == 18

    for pf in preset_files:
        char = Character.load(pf)
        out = tmp_path / f"{pf.stem}.glb"
        rep = build_character(char, library, out_path=out, run_qa=True, allow_study_tier=True)
        assert rep.ok is True, f"{pf.name}: build not ok"
        assert rep.qa is not None and rep.qa["blocked"] is False
        if char.body_plan != "plan.biped":
            continue
        assert rep.qa["status"]["skin"] == "ok"
        assert rep.qa["status"]["contract"] == "ok"
        assert rep.qa["status"]["scale"] == "ok"

        gltf, binbuf = v1.parse_glb(str(out))
        prim = gltf["meshes"][0]["primitives"][0]
        attrs = prim["attributes"]
        assert "TEXCOORD_0" in attrs and "JOINTS_0" in attrs and "WEIGHTS_0" in attrs

        pos = v1.read_accessor(gltf, binbuf, attrs["POSITION"])
        j0 = v1.read_accessor(gltf, binbuf, attrs["JOINTS_0"])
        w0 = v1.read_accessor(gltf, binbuf, attrs["WEIGHTS_0"])
        world = v1.world_matrices(gltf)
        joint_nodes = gltf["skins"][0]["joints"]
        assert len(joint_nodes) == 36
        jw = np.array([world[ni][:3, 3] for ni in joint_nodes], dtype=np.float64)

        dev = compute_bind_pose_deviation(pos, j0, w0, jw, RIG_PARENTS)
        assert dev <= 1e-4, f"{pf.name}: bind-pose deviation {dev:.6e} m > 1e-4 m"
        assert float(pos[:, 1].min()) == pytest.approx(0.0, abs=1e-4)


def test_sen_muscle_bear_with_paw_hand_r_posed_wrist_flexion_separation(tmp_path, library):
    base_data = Character.load(LIB / "presets" / "sen_muscle_bear.afchar.json").to_dict()
    base_data["parts"] = []
    ref_out = tmp_path / "sen_muscle_bear_ref.glb"
    ref_rep = build_character(
        Character.from_dict(base_data), library, out_path=ref_out, run_qa=False, allow_study_tier=True
    )
    assert ref_rep.ok is True
    ref_gltf, ref_bin = v1.parse_glb(str(ref_out))
    ref_prim = ref_gltf["meshes"][0]["primitives"][0]
    ref_attrs = ref_prim["attributes"]
    b_pos = v1.read_accessor(ref_gltf, ref_bin, ref_attrs["POSITION"]).astype(np.float64)
    b_j = v1.read_accessor(ref_gltf, ref_bin, ref_attrs["JOINTS_0"]).astype(np.int64)
    b_w = v1.read_accessor(ref_gltf, ref_bin, ref_attrs["WEIGHTS_0"]).astype(np.float64)

    char_data = dict(base_data)
    char_data["parts"] = [{"slot": "arm.R", "part": "paw_hand_r"}]
    char = Character.from_dict(char_data)
    out = tmp_path / "sen_muscle_bear_paw.glb"
    rep = build_character(char, library, out_path=out, run_qa=True, allow_study_tier=True)
    assert rep.ok is True
    assert rep.qa is not None and rep.qa["blocked"] is False

    gltf, binbuf = v1.parse_glb(str(out))
    world = v1.world_matrices(gltf)
    joint_nodes = gltf["skins"][0]["joints"]
    assert len(joint_nodes) == 36
    jw = np.array([world[ni][:3, 3] for ni in joint_nodes], dtype=np.float64)

    meshes: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    for mesh in gltf["meshes"]:
        prim = mesh["primitives"][0]
        attrs = prim["attributes"]
        meshes[mesh["name"]] = (
            v1.read_accessor(gltf, binbuf, attrs["POSITION"]).astype(np.float64),
            v1.read_accessor(gltf, binbuf, attrs["JOINTS_0"]).astype(np.int64),
            v1.read_accessor(gltf, binbuf, attrs["WEIGHTS_0"]).astype(np.float64),
        )

    # Host Wrist_R hand triangles are trimmed when paw_hand_r is equipped; compare posed
    # paw_hand_r flexion against the untrimmed host hand reference from the same rig.
    rot_wr = {"Wrist_R": ([0.0, 0.0, 1.0], 30.0)}
    b_flex = evaluate_posed_lbs(b_pos, b_j, b_w, jw, rot_wr, RIG_PARENTS)
    el_r = jw[BONE_INDEX["Elbow_R"]]
    wr_r = jw[BONE_INDEX["Wrist_R"]]
    u_r = (wr_r - el_r) / np.linalg.norm(wr_r - el_r)
    b_distal = (((b_pos - wr_r) @ u_r) >= 0.0) & (b_pos[:, 0] < -0.30) & (b_pos[:, 1] > 1.0)
    assert b_distal.sum() > 100

    paw_keys = [k for k in meshes if "paw_hand" in k]
    assert len(paw_keys) >= 1
    for k in paw_keys:
        p_pos, p_j, p_w = meshes[k]
        p_flex = evaluate_posed_lbs(p_pos, p_j, p_w, jw, rot_wr, RIG_PARENTS)
        p_distal = ((p_pos - wr_r) @ u_r) >= 0.0
        assert p_distal.any()
        sep = posed_part_separation(
            p_pos[p_distal], p_flex[p_distal], b_pos[b_distal], b_flex[b_distal]
        )
        assert sep < 1e-3, f"{k}: Wrist_R flexion separation {sep*1000:.3f} mm >= 1.0 mm"


def test_optional_unbaked_morph_targets_core_and_mcp(tmp_path, library):
    out_core = tmp_path / "belly_morphs.glb"
    char = Character(
        name="Morph check",
        sliders={"body.belly.protrusion": 0.75, "body.build.muscle": 0.5},
    )
    rep = build_character(
        char, library, out_path=out_core, run_qa=True, include_morph_targets=True, allow_study_tier=True
    )
    assert rep.ok is True
    assert rep.qa is not None and rep.qa["status"]["morphs"] == "ok"

    gltf, binbuf = v1.parse_glb(str(out_core))
    body_mesh = gltf["meshes"][0]
    prim = body_mesh["primitives"][0]
    targets = prim.get("targets", [])
    names = body_mesh.get("extras", {}).get("targetNames", [])
    assert names == ["body.belly.protrusion", "body.build.muscle"]
    assert len(targets) == 2
    assert len(body_mesh.get("weights", [])) == 2
    pos_count = gltf["accessors"][prim["attributes"]["POSITION"]]["count"]
    assert pos_count >= 9000
    for t in targets:
        acc_idx = t["POSITION"]
        acc = gltf["accessors"][acc_idx]
        assert "min" in acc and "max" in acc
        arr = v1.read_accessor(gltf, binbuf, acc_idx)
        assert arr.shape == (pos_count, 3) and np.isfinite(arr).all()
        assert float(np.linalg.norm(arr, axis=1).max()) > 1e-3

    # Also verify MCP export_run forwards include_morph_targets and returns export_scale
    out_mcp = tmp_path / "sen_morphs_mcp.glb"
    res = server.call_tool(
        "export_run",
        {
            "path": str(LIB / "presets" / "sen.afchar.json"),
            "out": str(out_mcp),
            "include_morph_targets": True,
            "allow_study_tier": True,
        },
    )
    assert res["ok"] is True
    assert res["export_scale"] == pytest.approx(1.74, abs=1e-6)
    assert res["qa"]["status"]["skin"] == "ok"
    assert res["qa"]["status"]["contract"] == "ok"
    assert res["qa"]["status"]["morphs"] == "ok"


def test_character_qa_mode_fails_unskinned_and_misscaled_glbs_while_static_stays_optional(
    tmp_path, library
):
    base = library.bases.load("makehuman_hm08")
    unskinned = write_glb(tmp_path / "unskinned.glb", base.positions, base.triangles)

    # Static mode (strict_character=False) keeps unskinned assets as warn / n/a
    static_rep = v1.validate(str(unskinned), role="avatar", strict_character=False)
    assert static_rep["status"]["skin"] == "warn"
    assert static_rep["status"]["contract"] == "n/a"

    # Character QA mode (strict_character=True) fails unskinned GLB & blocks BuildReport.ok
    char_rep = v1.validate(str(unskinned), role="avatar", strict_character=True)
    assert char_rep["status"]["skin"] == "fail"
    assert char_rep["status"]["contract"] == "fail"

    qa = run_qa_gauntlet(unskinned, strict_character=True)
    assert qa is not None
    assert qa["status"]["skin"] == "fail"
    assert qa["status"]["contract"] == "fail"
    assert qa["blocked"] is True
    report = BuildReport(
        character_id="unskinned",
        base_id=base.id,
        effective_sliders={},
        flips_body=0,
        flips_all=0,
        qa=qa,
    )
    assert report.ok is False

    # Out-of-bounds Y-up height fails scale in strict character mode
    tiny = write_glb(
        tmp_path / "tiny.glb",
        base.positions,
        base.triangles,
        uvs=base.uvs,
        uv_triangles=base.uv_triangles,
        skin_joints=base.skin_joints,
        skin_weights=base.skin_weights,
        joint_positions=base.joint_rest_positions,
        joint_names=CONTRACT_BONES,
        joint_parents=RIG_PARENTS,
        export_scale=0.1,
        ground=True,
    )
    tiny_rep = v1.validate(str(tiny), role="avatar", strict_character=True)
    assert tiny_rep["status"]["skin"] == "ok"
    assert tiny_rep["status"]["contract"] == "ok"
    assert tiny_rep["status"]["scale"] == "fail"
