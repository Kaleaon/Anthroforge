"""Tests for bone-weight host limb trimming and modular part PBR preservation."""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import numpy as np
import pytest

from core.build import Library, build_character
from core.character import Character
from core.geometry import write_glb
from core.materials import srgb_hex_to_linear
from core.rig import (
    BONE_INDEX,
    RigSpec,
    assemble_part_primitives,
    compute_host_limb_trim_mask,
    load_glb_primitives,
    trimmed_bones_for_parts,
)

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
LIB = APP / "library"

sys.path.insert(0, str(WS / "anthroforge-v2" / "qa-gauntlet"))
import validate_glb as v1  # noqa: E402


@pytest.fixture(scope="module")
def library() -> Library:
    return Library.load(LIB)


def _body_prim_stats(glb_path: Path) -> tuple[dict, bytes, dict, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    gltf, binbuf = v1.parse_glb(str(glb_path))
    body_mesh = gltf["meshes"][0]
    body_prim = body_mesh["primitives"][0]
    pos = v1.read_accessor(gltf, binbuf, body_prim["attributes"]["POSITION"])
    j0 = v1.read_accessor(gltf, binbuf, body_prim["attributes"]["JOINTS_0"])
    w0 = v1.read_accessor(gltf, binbuf, body_prim["attributes"]["WEIGHTS_0"])
    idx = v1.read_accessor(gltf, binbuf, body_prim["indices"]).reshape(-1, 3)
    return gltf, binbuf, body_mesh, pos, j0, w0, idx


def test_trimmed_bones_for_parts_mapping_and_side_overrides():
    assert trimmed_bones_for_parts([]) == set()
    assert trimmed_bones_for_parts([{"part": "ear_canine_upright", "slot": "ear.L"}]) == set()
    assert trimmed_bones_for_parts([{"part": "legs_digitigrade_l", "slot": "leg.digi.L"}]) == {
        "Hip_L", "Knee_L", "Ankle_L", "Foot_L",
    }
    assert trimmed_bones_for_parts([{"part": "legs_digitigrade_r", "slot": "leg.digi.R"}]) == {
        "Hip_R", "Knee_R", "Ankle_R", "Foot_R",
    }
    assert trimmed_bones_for_parts([{"part": "paw_foot_digi_r", "slot": "leg.digi.R"}]) == {
        "Ankle_R", "Foot_R",
    }
    assert trimmed_bones_for_parts([{"part": "paw_foot_digi_r", "slot": "leg.digi.L"}]) == {
        "Ankle_L", "Foot_L",
    }
    assert trimmed_bones_for_parts([{"part": "paw_hand_r", "slot": "arm.R"}]) == {"Wrist_R"}
    assert trimmed_bones_for_parts([{"part": "paw_hand_r", "slot": "arm.L"}]) == {"Wrist_L"}


def test_compute_host_limb_trim_mask_respects_bone_weights(library):
    base = library.bases.load("makehuman_hm08")
    assert compute_host_limb_trim_mask(base.triangles, base.skin_joints, base.skin_weights, []) is None
    assert (
        compute_host_limb_trim_mask(
            base.triangles,
            base.skin_joints,
            base.skin_weights,
            [{"part": "horns_curved_pair", "slot": "head.top"}],
        )
        is None
    )

    mask_legs = compute_host_limb_trim_mask(
        base.triangles,
        base.skin_joints,
        base.skin_weights,
        [
            {"part": "legs_digitigrade_l", "slot": "leg.digi.L"},
            {"part": "legs_digitigrade_r", "slot": "leg.digi.R"},
            {"part": "paw_hand_r", "slot": "arm.R"},
        ],
    )
    assert mask_legs is not None
    assert mask_legs.shape == (len(base.triangles),)
    assert mask_legs.dtype == bool
    trimmed_count = int((~mask_legs).sum())
    assert trimmed_count > 8000  # Both legs (~6430 tris) + right hand (~2270 tris)
    assert int(mask_legs.sum()) > 15000  # Torso, head, left arm preserved


def test_load_glb_primitives_reads_authored_material_and_texcoord(tmp_path):
    pos = np.array(
        [[0.0, 0.0, 0.0], [0.2, 0.0, 0.0], [0.0, 0.2, 0.0]],
        dtype=np.float32,
    )
    tris = np.array([[0, 1, 2]], dtype=np.uint32)
    uvs = np.array([[0.1, 0.2], [0.9, 0.2], [0.1, 0.8]], dtype=np.float32)
    mat = {
        "name": "authored_claw",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.15, 0.12, 0.10, 1.0],
            "metallicFactor": 0.05,
            "roughnessFactor": 0.42,
        },
        "doubleSided": True,
    }
    glb_path = write_glb(
        tmp_path / "part_with_uv.glb",
        pos,
        tris,
        uvs=uvs,
        material=mat,
        convert_frame1=False,
    )
    prims = load_glb_primitives(glb_path)
    assert len(prims) == 1
    p = prims[0]
    assert p["uvs"] is not None
    assert np.allclose(p["uvs"], uvs, atol=1e-5)
    assert p["material"] is not None
    assert p["material"]["name"] == "authored_claw"
    assert p["material"]["doubleSided"] is True
    assert p["material"]["pbrMetallicRoughness"]["baseColorFactor"] == pytest.approx(
        [0.15, 0.12, 0.10, 1.0], abs=1e-5
    )
    assert p["material"]["pbrMetallicRoughness"]["metallicFactor"] == pytest.approx(0.05, abs=1e-5)
    assert p["material"]["pbrMetallicRoughness"]["roughnessFactor"] == pytest.approx(0.42, abs=1e-5)


@pytest.mark.parametrize(
    "case_name,char_factory",
    [
        ("makehuman_hm08", lambda: Character(name="Neutral Digi", base={"body": "makehuman_hm08"})),
        (
            "makehuman_hm08_masculine",
            lambda: Character(name="Masc Digi", base={"body": "makehuman_hm08_masculine"}),
        ),
        (
            "orc_bara_strongman",
            lambda: Character.load(LIB / "presets" / "orc_bara_strongman.afchar.json"),
        ),
        (
            "sen_muscle_bear",
            lambda: Character.load(LIB / "presets" / "sen_muscle_bear.afchar.json"),
        ),
    ],
)
def test_equipping_digi_legs_and_paw_hand_trims_host_limbs_and_passes_strict_qa(
    tmp_path, library, case_name, char_factory
):
    char = copy.deepcopy(char_factory())
    char.parts = [
        {"slot": "leg.digi.L", "part": "legs_digitigrade_l"},
        {"slot": "leg.digi.R", "part": "legs_digitigrade_r"},
        {"slot": "arm.R", "part": "paw_hand_r"},
    ]
    out = tmp_path / f"{case_name}_digi_limbs.glb"
    rep = build_character(
        char,
        library,
        out_path=out,
        run_qa=True,
        strict=True,
        include_morph_targets=True,
        allow_study_tier=True,
    )
    assert rep.ok is True
    assert rep.qa is not None and rep.qa["blocked"] is False

    gltf, binbuf, body_mesh, pos, j0, w0, idx = _body_prim_stats(out)
    # Body primitive has both HM08 head (above neck cut) and leg + right hand triangles trimmed
    # (~18,338 head-trimmed body minus ~9,285 leg/hand tris -> ~8,600-9,100 tris)
    assert 7500 < len(idx) < 11000

    # No remaining body vertex has >= 0.5 combined weight on trimmed limb bones
    trimmed_bone_indices = np.array(
        [
            BONE_INDEX[b]
            for b in ("Hip_L", "Knee_L", "Ankle_L", "Foot_L", "Hip_R", "Knee_R", "Ankle_R", "Foot_R", "Wrist_R")
        ],
        dtype=np.int64,
    )
    rem_trim_w = np.where(np.isin(j0, trimmed_bone_indices), w0, 0.0).sum(axis=1)
    assert float(rem_trim_w.max()) < 0.5

    # Torso, spine, and left wrist vertices are still present (head is on TissueHead)
    for keep_bone in ("Chest", "Spine1", "Wrist_L"):
        bi = BONE_INDEX[keep_bone]
        keep_w = np.where(j0 == bi, w0, 0.0).sum(axis=1)
        assert int((keep_w >= 0.5).sum()) > 50, f"expected {keep_bone} vertices preserved"

    # Head, eye, and teeth meshes remain intact alongside the trimmed body primitive
    mesh_names = {m.get("name") for m in gltf["meshes"]}
    for expected_head_mesh in ("TissueHead", "Eyeball_L", "Eyeball_R", "TeethUpper", "TeethLower"):
        assert expected_head_mesh in mesh_names, f"missing {expected_head_mesh} in {sorted(mesh_names)}"

    # Morph targets (if any active body sliders) stay vertex-aligned with trimmed body primitive
    pos_count = len(pos)
    for t in body_mesh["primitives"][0].get("targets", []):
        arr = v1.read_accessor(gltf, binbuf, t["POSITION"])
        assert arr.shape == (pos_count, 3)


def test_paw_foot_digi_r_trims_only_distal_ankle_and_foot_not_thigh(tmp_path, library):
    char = Character(
        name="Paw Foot Only",
        base={"body": "makehuman_hm08"},
        parts=[{"slot": "leg.digi.R", "part": "paw_foot_digi_r"}],
    )
    out = tmp_path / "paw_foot_only.glb"
    rep = build_character(char, library, out_path=out, run_qa=True, strict=True)
    assert rep.ok is True
    assert rep.qa is not None and rep.qa["blocked"] is False

    _, _, _, _, j0, w0, idx = _body_prim_stats(out)
    # Roughly ~2,070 triangles trimmed from right foot/ankle on top of ~18,338 head-trimmed body
    assert 15000 < len(idx) < 17500

    # Distal Ankle_R + Foot_R trimmed
    foot_r_idx = np.array([BONE_INDEX["Ankle_R"], BONE_INDEX["Foot_R"]], dtype=np.int64)
    foot_r_w = np.where(np.isin(j0, foot_r_idx), w0, 0.0).sum(axis=1)
    assert float(foot_r_w.max()) < 0.5

    # Thigh (Hip_R) and knee (Knee_R) preserved
    for bone in ("Hip_R", "Knee_R", "Ankle_L", "Foot_L"):
        bi = BONE_INDEX[bone]
        bw = np.where(j0 == bi, w0, 0.0).sum(axis=1)
        assert int((bw > 0.25).sum()) > 100, f"expected {bone} preserved"


def test_all_12_anatomy_parts_preserve_authored_pbr_and_no_flat_white_or_color0_sheen(
    tmp_path, library
):
    # Equip a combined character with vertex-colored + untextured modular parts on a colored preset
    orc = Character.load(LIB / "presets" / "orc_bara_strongman.afchar.json")
    orc_copy = copy.deepcopy(orc)
    orc_copy.parts = [
        {"slot": "ear.L", "part": "ear_canine_upright"},
        {"slot": "ear.R", "part": "ear_canine_upright"},
        {"slot": "head.top", "part": "horns_curved_pair"},
        {"slot": "tail.base", "part": "tail_canine_bushy"},
        {"slot": "hair", "part": "fur_cheek_tufts"},
        {"slot": "neck.ruff", "part": "fur_chest_ruff"},
        {"slot": "leg.digi.L", "part": "legs_digitigrade_l"},
        {"slot": "leg.digi.R", "part": "legs_digitigrade_r"},
        {"slot": "arm.R", "part": "paw_hand_r"},
        {"slot": "pelvis.genital", "part": "anatomy.genital.feline.v1"},
    ]
    out = tmp_path / "orc_all_parts.glb"
    rep = build_character(
        orc_copy,
        library,
        out_path=out,
        run_qa=True,
        strict=True,
        adult_content_enabled=True,
        allow_study_tier=True,
    )
    assert rep.ok is True
    assert rep.qa is not None and rep.qa["blocked"] is False

    gltf, _ = v1.parse_glb(str(out))
    mats = gltf["materials"]

    # Check every modular extra_primitive mesh in the exported GLB (exclude head_meshes)
    part_meshes = [m for m in gltf["meshes"][1:] if "__" in str(m.get("name", ""))]
    assert len(part_meshes) == 16

    part_mat_by_mesh: dict[str, dict] = {}
    for m in part_meshes:
        prim = m["primitives"][0]
        attrs = prim["attributes"]
        mat = mats[prim["material"]]
        part_mat_by_mesh[m["name"]] = mat
        pbr = mat["pbrMetallicRoughness"]
        bcf = pbr["baseColorFactor"]

        if "COLOR_0" in attrs:
            # Blender 4.0.2 safety guardrail: never attach KHR_materials_sheen to COLOR_0 meshes
            assert "KHR_materials_sheen" not in (mat.get("extensions") or {})
        else:
            # Zero non-COLOR_0 extra primitives may render flat white [1, 1, 1, 1]
            assert not all(abs(c - 1.0) < 1e-4 for c in bcf[:3]), (
                f"{m['name']} rendered flat white {bcf} without COLOR_0"
            )

    # tail_canine_bushy__tail_core lacks COLOR_0 and authored baseColorFactor -> resolved body color
    tail_core_mat = part_mat_by_mesh["tail_canine_bushy__tail_core"]
    expected_orc_rgb = srgb_hex_to_linear("#6B8E3D")
    assert tail_core_mat["pbrMetallicRoughness"]["baseColorFactor"][:3] == pytest.approx(
        list(expected_orc_rgb), abs=1e-4
    )
    assert tail_core_mat["pbrMetallicRoughness"]["roughnessFactor"] == pytest.approx(0.90, abs=1e-3)
    assert tail_core_mat["doubleSided"] is True

    # Authored PBR roughnessFactor and doubleSided preserved on representative parts
    assert part_mat_by_mesh["paw_hand_r__paw_hand_claws"]["pbrMetallicRoughness"]["roughnessFactor"] == pytest.approx(0.45, abs=1e-3)
    assert part_mat_by_mesh["paw_hand_r__paw_hand_claws"]["doubleSided"] is False
    assert part_mat_by_mesh["fur_cheek_tufts__fur_cheek_tufts"]["pbrMetallicRoughness"]["roughnessFactor"] == pytest.approx(0.92, abs=1e-3)
    assert part_mat_by_mesh["fur_cheek_tufts__fur_cheek_tufts"]["doubleSided"] is True
    assert part_mat_by_mesh["horns_curved_pair__horn_L"]["pbrMetallicRoughness"]["roughnessFactor"] == pytest.approx(0.55, abs=1e-3)
    assert part_mat_by_mesh["horns_curved_pair__horn_L"]["doubleSided"] is True

    # Deduplication: identical authored materials share one glTF material index
    leg_l_mi = next(m["primitives"][0]["material"] for m in part_meshes if m["name"] == "legs_digitigrade_l__leg_digitigrade_L")
    leg_r_mi = next(m["primitives"][0]["material"] for m in part_meshes if m["name"] == "legs_digitigrade_r__leg_digitigrade_R")
    assert leg_l_mi == leg_r_mi

    cheek_mi = next(m["primitives"][0]["material"] for m in part_meshes if m["name"] == "fur_cheek_tufts__fur_cheek_tufts")
    ruff_mi = next(m["primitives"][0]["material"] for m in part_meshes if m["name"] == "fur_chest_ruff__fur_chest_ruff")
    assert cheek_mi == ruff_mi

    # Verify the remaining 3 anatomy parts not in the single-slot combo above also load & export cleanly
    extra_parts = [
        ("fur_ear_tufts", "ear.L"),
        ("fur_tail_clumps", "tail.base"),
        ("paw_foot_digi_r", "leg.digi.R"),
    ]
    rig = RigSpec.canonical()
    for pid, slot in extra_parts:
        manifest = library.anatomy.get(pid)
        mpaths = library.anatomy.resolve_mesh_paths(pid, slot=slot)
        prims = assemble_part_primitives(pid, slot, manifest, mpaths, rig)
        assert prims
        for p in prims:
            assert p["material"] is not None
            bcf = p["material"]["pbrMetallicRoughness"].get("baseColorFactor")
            assert bcf is not None and not all(abs(c - 1.0) < 1e-4 for c in bcf[:3])


def test_non_pbr_write_glb_fallback_still_trims_host_limbs(tmp_path, library):
    no_mat_lib = Library(
        sliders=library.sliders,
        bases=library.bases,
        couplings=library.couplings,
        anatomy=library.anatomy,
        materials=None,
        fur=None,
    )
    char = Character(
        name="Non-PBR Digi",
        base={"body": "makehuman_hm08"},
        parts=[{"slot": "leg.digi.L", "part": "legs_digitigrade_l"}],
    )
    out = tmp_path / "non_pbr_digi.glb"
    rep = build_character(char, no_mat_lib, out_path=out, run_qa=False)
    assert rep.ok is True

    _, _, _, _, j0, w0, idx = _body_prim_stats(out)
    assert len(idx) < 24500
    leg_l_idx = np.array(
        [BONE_INDEX[b] for b in ("Hip_L", "Knee_L", "Ankle_L", "Foot_L")],
        dtype=np.int64,
    )
    rem_w = np.where(np.isin(j0, leg_l_idx), w0, 0.0).sum(axis=1)
    assert float(rem_w.max()) < 0.5
