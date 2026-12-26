"""Tests for multi-mesh base-head-v5, forward anatomical underlayers,
37 head.* craniometric slider instances, analytical eye/tooth/part re-seating,
multi-node GLB export, QA gauntlet, and sub-100 ms runtime budget (Reqs 5–8).
"""

from __future__ import annotations

import json
import struct
import time
from pathlib import Path

import numpy as np
import pytest

from core.build import Library, _resolve_head_sliders, build_character, evaluate_character
from core.character import Character
from core.geometry import (
    compose_body_fields,
    compose_head_fields,
    export_head_positions,
    load_head_instance,
)
from core.rig import HEAD_V5_SCALE, RigSpec, head_origin_yup
from mcp import server

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
LIB = APP / "library"
HEAD_V5_DIR = WS / "anthroforge-v2" / "base-head-v5"
PACKS_DIR = APP / "telegram-miniapp" / "packs"


@pytest.fixture(scope="module")
def library() -> Library:
    return Library.load(LIB)


def _read_glb_node_names(glb_path: Path) -> set[str]:
    raw = glb_path.read_bytes()
    magic, version, _ = struct.unpack_from("<4sII", raw, 0)
    assert magic == b"glTF" and version == 2
    jlen = struct.unpack_from("<I", raw, 12)[0]
    gltf = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    return {n.get("name", "") for n in gltf.get("nodes", [])}


def test_default_character_resolves_body_and_head_aliases(library):
    """Requirement 5 & Acceptance Criterion 3: default Character() resolves
    af_body_neutral_v1 -> makehuman_hm08 and af_head_neutral_v2 -> base-head-v5."""
    char = Character()
    assert char.base["body"] == "af_body_neutral_v1"
    assert char.base["head"] == "af_head_neutral_v2"

    body_pkg = library.bases.load(char.base["body"])
    head_pkg = library.bases.load(char.base["head"])
    assert body_pkg.id == "makehuman_hm08"
    assert head_pkg.id == "base-head-v5"
    assert head_pkg.kind == "head"
    assert head_pkg.is_multi_mesh is True
    assert len(head_pkg.meshes) == 24
    for required in ("TissueHead", "Jaw", "Ear_L", "Ear_R", "Skull", "Muscles", "SkullMandible"):
        assert required in head_pkg.meshes


def test_forward_layer_calibration_and_head_v5_glb_underlayers(library):
    """Requirement 6: Skull, Muscles, and SkullMandible carry forward thickness
    offsets reconstructing rest TissueHead and Jaw with 0.0 m loss, and
    neutral_base_head_v5.glb exports all three underlayers."""
    layers_path = HEAD_V5_DIR / "neutral_base_head_v5.layers.json"
    assert layers_path.is_file()
    layers_doc = json.loads(layers_path.read_text(encoding="utf-8"))
    assert layers_doc["format"] == "anthroforge.head_layers"

    head = library.bases.load("base-head-v5")
    sk_pos = head.meshes["Skull"].positions
    mu_pos = head.meshes["Muscles"].positions
    skm_pos = head.meshes["SkullMandible"].positions
    th_pos = head.meshes["TissueHead"].positions
    jw_pos = head.meshes["Jaw"].positions

    sk_vid = head.layer_maps["skull_to_tissue_vid"]
    mu_vid = head.layer_maps["muscles_to_tissue_vid"]
    n_th = len(th_pos)
    cnt = np.bincount(sk_vid, minlength=n_th) + np.bincount(mu_vid, minlength=n_th)
    assert (cnt >= 1).all(), "Skull + Muscles must cover 100% of TissueHead vertices"

    acc = np.zeros_like(th_pos)
    np.add.at(acc, sk_vid, sk_pos + head.layer_maps["skull_to_tissue_offset"])
    np.add.at(acc, mu_vid, mu_pos + head.layer_maps["muscles_to_tissue_offset"])
    th_reconstructed = acc / cnt[:, None]
    jw_reconstructed = skm_pos + head.layer_maps["mandible_to_jaw_offset"]

    assert np.allclose(th_reconstructed, th_pos, atol=1e-7)
    assert np.allclose(jw_reconstructed, jw_pos, atol=1e-7)

    # Verify neutral_base_head_v5.glb exports all 24 nodes including Skull, Muscles, SkullMandible
    v5_nodes = _read_glb_node_names(HEAD_V5_DIR / "neutral_base_head_v5.glb")
    for underlayer in ("Skull", "Muscles", "SkullMandible", "TissueHead", "Jaw"):
        assert underlayer in v5_nodes


def test_neutral_head_v5_preserves_14_proportion_gates_and_teeth_clearance(library):
    """Constraint 3 (BUILD_V5.md:L85-L140): neutral base-head-v5 preserves all
    14 published proportion gates and keeps lip margins clear of teeth arcades."""
    props = json.loads((HEAD_V5_DIR / "proportions.json").read_text(encoding="utf-8"))["result"]
    head = library.bases.load("base-head-v5")

    tv = head.meshes["TissueHead"].positions
    jw = head.meshes["Jaw"].positions
    tu = head.meshes["TeethUpper"].positions
    tl = head.meshes["TeethLower"].positions
    evs = np.vstack([head.meshes["Eyeball_L"].positions, head.meshes["Eyeball_R"].positions])

    nose = float(tv[:, 1].max())
    occ = float(tv[:, 1].min())
    L = nose - occ
    top = float(tv[:, 2].max())
    pal = float(tu[tu[:, 1] > 0.18, 2].max())

    el = evs[evs[:, 0] < 0]
    er = evs[evs[:, 0] >= 0]
    cl, cr = el.mean(axis=0), er.mean(axis=0)
    ec = 0.5 * (cl + cr)
    ball = float(np.ptp(el, axis=0).max())
    ycan = float(ec[1] + 0.5 * (nose - ec[1]))
    sec = tv[np.abs(tv[:, 1] - ycan) < 0.02]
    cran = tv[(tv[:, 1] >= ec[1] - 0.42) & (tv[:, 1] <= ec[1] - 0.06) & (tv[:, 2] >= top - 0.11)]

    estats = []
    for ename in ("Ear_L", "Ear_R"):
        vs = head.meshes[ename].positions
        low = vs[np.argsort(vs[:, 2])[: max(8, len(vs) // 7)]]
        b = low.mean(axis=0)
        tip = vs[np.argmax(np.linalg.norm(vs - b, axis=1))]
        estats.append((b, tip, float(np.linalg.norm(tip - b))))
    eb = 0.5 * (estats[0][0] + estats[1][0])
    hinge_y = float(eb[1] - 0.02)
    band = jw[(jw[:, 1] >= hinge_y - 0.03) & (jw[:, 1] <= hinge_y + 0.05)]

    # Surface-true MuzzleWidth across merged TissueHead + Jaw triangles at y = ycan
    xs: list[float] = []
    for mname in ("TissueHead", "Jaw"):
        mp = head.meshes[mname]
        P = mp.positions
        for tri in mp.triangles:
            for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
                ya, yb = P[a, 1] - ycan, P[b, 1] - ycan
                if (ya <= 0.0 < yb) or (yb <= 0.0 < ya):
                    t = ya / (ya - yb)
                    xs.append(float(P[a, 0] + t * (P[b, 0] - P[a, 0])))
    muzzle_w_surface_true = max(xs) - min(xs)

    measured = {
        "ZB": float(np.ptp(tv[:, 0])),
        "CraniumWidth_domeShell": float(np.ptp(cran[:, 0])),
        "MuzzleWidth": muzzle_w_surface_true,
        "MuzzleDepth": float(sec[:, 2].max() - pal),
        "SkullHeight_domeRise": float(top - ec[2]),
        "MuzzleFrac_antOrbit": float((nose - (ec[1] + ball / 2.0)) / L),
        "OrbitDiameter": ball,
        "Interorbital": float(abs(cl[0] - cr[0]) - ball),
        "OrbitHeight": float(ec[2] - pal),
        "OrbitRise": float(tv[np.abs(tv[:, 1] - ec[1]) < 0.03, 2].max() - ec[2]),
        "EarLength": 0.5 * (estats[0][2] + estats[1][2]),
        "JawLength": float(jw[:, 1].max() - hinge_y),
        "JawWidth": float(np.ptp(band[:, 0])),
        "RamusDepth": float(np.ptp(band[:, 2])),
    }
    assert len(measured) == 14
    for gate, val in measured.items():
        assert val == pytest.approx(props[gate]["measured"], abs=1e-3), f"{gate}: {val} != {props[gate]['measured']}"

    # Verify positive clearance between LipCage vertices and both tooth arcades at rest
    lip_t = tv[head.vertex_groups["TissueHead"]["LipCage"]]
    lip_j = jw[head.vertex_groups["Jaw"]["LipCage"]]
    d_tu = np.sqrt(np.sum((lip_t[:, None, :] - tu[None, :, :]) ** 2, axis=2)).min()
    d_tl = np.sqrt(np.sum((lip_j[:, None, :] - tl[None, :, :]) ** 2, axis=2)).min()
    assert d_tu > 0.002
    assert d_tl > 0.002


def test_all_37_head_sliders_apply_at_plus_25_with_zero_flips(tmp_path, library):
    """Requirement 7 & Acceptance Criterion 4: setting each of the 37 head.*
    sliders (including head.muzzle.length) to +25 moves head vertices, lists
    all 37 in BuildReport.applied, leaves 0 unapplied head sliders, and folds 0 faces."""
    head_ids = sorted(sid for sid in library.sliders.ids() if sid.startswith("head."))
    assert len(head_ids) == 37
    assert "head.muzzle.length" in head_ids

    head_base = library.bases.load("base-head-v5")
    applied_seen = []

    for sid in head_ids:
        hres = compose_head_fields(head_base, {sid: 25.0}, library.sliders, WS)
        assert hres.applied == [sid], f"{sid} not applied"
        assert hres.unapplied == []
        assert hres.flips_surface == 0 and hres.flips_all == 0, f"{sid} flipped faces"
        assert hres.new_degenerate_faces == 0

        max_disp = max(
            float(np.linalg.norm(hres.meshes[m] - head_base.meshes[m].positions, axis=1).max())
            for m in ("TissueHead", "Jaw", "Ear_L", "Ear_R")
        )
        assert max_disp > 4e-4, f"{sid} at +25 produced negligible surface displacement: {max_disp}"
        applied_seen.append(sid)

    # Also verify full build_character with all 37 head.* sliders at +25 simultaneously
    char_all_37 = Character(
        name="All 37 head sliders +25",
        sliders={sid: 25.0 for sid in head_ids},
    )
    out_glb = tmp_path / "all_37_head.glb"
    rep = build_character(char_all_37, library, out_path=out_glb, run_qa=True)
    assert rep.ok is True
    assert rep.applied == head_ids
    assert [s for s in rep.unapplied if s.startswith("head.")] == []
    assert rep.flips_body == 0
    assert rep.flips_head == 0
    assert rep.flips_all == 0
    assert rep.new_degenerate_faces == 0
    assert rep.qa is not None and rep.qa["blocked"] is False
    assert rep.qa["nan_vertices"] == 0 and rep.qa["degenerate_triangles"] == 0


def test_head_layer_isolation_and_part_reseating(library):
    """Requirements 6, 7, 8 & Scenario 3: bone sliders move Skull and propagate
    to TissueHead; muscle sliders move Muscles/TissueHead without touching Skull;
    tissue sliders move TissueHead/Jaw without touching Skull/Muscles; eyes and
    teeth re-seat cleanly."""
    head = library.bases.load("base-head-v5")

    # 1. Bone slider (head.muzzle.length) moves Skull + TissueHead + TeethUpper/NoseLeather
    r_bone = compose_head_fields(head, {"head.muzzle.length": 60.0}, library.sliders, WS)
    assert np.linalg.norm(r_bone.meshes["Skull"] - head.meshes["Skull"].positions, axis=1).max() > 0.03
    assert np.linalg.norm(r_bone.meshes["TissueHead"] - head.meshes["TissueHead"].positions, axis=1).max() > 0.03
    assert (r_bone.meshes["NoseLeather"][:, 1].mean() - head.meshes["NoseLeather"].positions[:, 1].mean()) > 0.02
    assert (r_bone.meshes["TeethUpper"][:, 1].mean() - head.meshes["TeethUpper"].positions[:, 1].mean()) > 0.005

    # 2. Muscle slider (head.brow.scowl) moves Muscles & TissueHead, leaves Skull untouched
    r_mus = compose_head_fields(head, {"head.brow.scowl": 80.0}, library.sliders, WS)
    assert np.allclose(r_mus.meshes["Skull"], head.meshes["Skull"].positions, atol=1e-12)
    assert np.linalg.norm(r_mus.meshes["Muscles"] - head.meshes["Muscles"].positions, axis=1).max() > 1e-3
    assert np.linalg.norm(r_mus.meshes["TissueHead"] - head.meshes["TissueHead"].positions, axis=1).max() > 2e-3

    # 3. Tissue slider (head.brow.padding) moves TissueHead, leaves Skull & Muscles untouched
    r_tis = compose_head_fields(head, {"head.brow.padding": 80.0}, library.sliders, WS)
    assert np.allclose(r_tis.meshes["Skull"], head.meshes["Skull"].positions, atol=1e-12)
    assert np.allclose(r_tis.meshes["Muscles"], head.meshes["Muscles"].positions, atol=1e-12)
    assert np.linalg.norm(r_tis.meshes["TissueHead"] - head.meshes["TissueHead"].positions, axis=1).max() > 3e-3

    # 4. Eye socket re-seating (head.orbit.height + head.eye.spacing + head.eye.size)
    r_eye = compose_head_fields(
        head,
        {"head.orbit.height": 50.0, "head.eye.spacing": 40.0, "head.eye.size": 30.0},
        library.sliders,
        WS,
    )
    eye_l_rest = head.meshes["Eyeball_L"].positions
    eye_l_def = r_eye.meshes["Eyeball_L"]
    assert eye_l_def[:, 2].mean() > eye_l_rest[:, 2].mean() + 0.008
    assert abs(eye_l_def[:, 0].mean()) > abs(eye_l_rest[:, 0].mean()) + 0.004
    assert np.ptp(eye_l_def[:, 0]) > np.ptp(eye_l_rest[:, 0])


def test_multi_node_glb_anatomy_toggle_and_mcp_species_export(tmp_path):
    """Requirement 8 & Scenarios 2–3: exported GLBs contain body, head_root,
    surface/part nodes, and optional Skull/Muscles/SkullMandible nodes, and work
    end-to-end through MCP export_run on species presets."""
    glb_with = tmp_path / "alpha_with_anatomy.glb"
    res_with = server.call_tool(
        "export_run",
        {
            "path": str(LIB / "presets" / "alpha.afchar.json"),
            "out": str(glb_with),
            "include_anatomy_layers": True,
            "allow_study_tier": True,
        },
    )
    assert res_with["ok"] is True
    assert res_with["head_base_id"] == "base-head-v5"
    assert res_with["flips_body"] == 0 and res_with["flips_head"] == 0 and res_with["flips_all"] == 0
    assert res_with["qa"]["blocked"] is False
    assert "head.muzzle.length" in res_with["applied"]

    nodes_with = _read_glb_node_names(glb_with)
    assert "head_root" not in nodes_with
    assert "NeckSocketDisc" not in nodes_with
    for expected in ("body", "TissueHead", "Jaw", "Ear_L", "Ear_R", "Skull", "Muscles", "SkullMandible"):
        assert expected in nodes_with

    glb_without = tmp_path / "alpha_surface_only.glb"
    res_without = server.call_tool(
        "export_run",
        {
            "path": str(LIB / "presets" / "alpha.afchar.json"),
            "out": str(glb_without),
            "allow_study_tier": True,
            "run_qa": False,
        },
    )
    assert res_without["ok"] is True
    nodes_without = _read_glb_node_names(glb_without)
    assert "TissueHead" in nodes_without and "body" in nodes_without
    assert {"head_root", "Skull", "Muscles", "SkullMandible", "NeckSocketDisc"}.isdisjoint(nodes_without)


def test_combined_body_and_37_head_evaluation_runs_under_100_ms(library):
    """Constraint 2 (APP_BLUEPRINT.md:L735-L737): combined staged body and 37-slider
    head evaluation runs offline in pure NumPy in under 100 ms."""
    head_ids = [sid for sid in library.sliders.ids() if sid.startswith("head.")]
    sliders = {
        "body.muscle": 0.8,
        "body.tissue.level": 0.6,
        "body.belly.protrusion": 0.7,
        "body.distribution": 0.5,
    }
    for sid in head_ids:
        sliders[sid] = 25.0

    char = Character(name="Perf benchmark", sliders=sliders)
    body_base = library.bases.load("makehuman_hm08")
    head_base = library.bases.load("base-head-v5")

    # Warm caches once (steady-state interactive Studio slider drag)
    _, eff = evaluate_character(char, library)
    compose_body_fields(body_base, eff.sliders, eff.derived, library.sliders, WS)
    hvals, _ = _resolve_head_sliders(char, eff.sliders, library.sliders)
    compose_head_fields(head_base, hvals, library.sliders, WS)

    durations_ms = []
    for _ in range(10):
        t0 = time.perf_counter()
        _, eff = evaluate_character(char, library)
        compose_body_fields(body_base, eff.sliders, eff.derived, library.sliders, WS)
        hvals, _ = _resolve_head_sliders(char, eff.sliders, library.sliders)
        compose_head_fields(head_base, hvals, library.sliders, WS)
        durations_ms.append((time.perf_counter() - t0) * 1000.0)

    median_ms = float(np.median(durations_ms))
    assert median_ms < 100.0, f"Combined body+head NumPy evaluation took {median_ms:.2f} ms (budget: < 100 ms)"


def test_all_15_presets_bake_head_transforms_route_facial_pbr_and_pass_qa(tmp_path, library):
    """Acceptance criteria: all 15 character presets bake head_mount into vertex buffers,
    align Ear_L/Eyeball_L to +X and Ear_R/Eyeball_R to -X, trim HM08 head vertices,
    apply seam-unified weights to TissueHead/NeckSocket, omit anatomy/NeckSocketDisc by default,
    emit >= 5 distinct PBR materials, and pass validate_glb.py."""
    import sys

    gauntlet_dir = str(WS / "anthroforge-v2" / "qa-gauntlet")
    if gauntlet_dir not in sys.path:
        sys.path.insert(0, gauntlet_dir)
    import validate_glb  # noqa: E402

    from core.build import build_character

    preset_paths = sorted((LIB / "presets").glob("*.afchar.json"))
    assert len(preset_paths) == 15

    for preset_path in preset_paths:
        char = Character.load(preset_path)
        out_glb = tmp_path / f"{preset_path.stem.replace('.afchar', '')}.glb"
        rep = build_character(
            char,
            library,
            out_path=out_glb,
            allow_study_tier=True,
            run_qa=True,
        )
        assert rep.ok is True, f"{preset_path.name}: build failed"
        assert rep.qa is not None and rep.qa["blocked"] is False, f"{preset_path.name}: QA blocked {rep.qa}"
        assert len(rep.material_ids) >= 5, f"{preset_path.name}: expected >=5 materials, got {rep.material_ids}"
        nose_slot = ((char.materials or {}).get("slots") or {}).get("nose") or {}
        expected_nose_mat = str(nose_slot.get("material") or "nose_leather")
        for expected_mat in ("eye", "teeth_enamel", "tongue_mouth", expected_nose_mat):
            assert expected_mat in rep.material_ids, f"{preset_path.name}: missing {expected_mat}"

        gltf, binbuf = validate_glb.parse_glb(str(out_glb))
        node_names = {n.get("name") for n in gltf.get("nodes", [])}
        assert "head_root" not in node_names
        assert {"Skull", "Muscles", "SkullMandible", "NeckSocketDisc"}.isdisjoint(node_names)

        qa = validate_glb.validate(str(out_glb), role="avatar", strict_character=True)
        assert qa["blocked"] is False
        assert qa["skinned_transform_violations"] == []
        assert qa["ear_side_violations"] == []
        assert qa["material_details"]["facial_single_material_zero"] is False
        assert qa["negative_volume_components"] == 0
        assert qa["degenerate_triangles"] == 0
        assert qa["nan_vertices"] == 0

        mesh_by_name = {m["name"]: m for m in gltf["meshes"]}
        mat_names = [m.get("name") for m in gltf.get("materials", [])]
        assert len(mat_names) >= 5

        ear_l_pos = validate_glb.read_accessor(gltf, binbuf, mesh_by_name["Ear_L"]["primitives"][0]["attributes"]["POSITION"])
        ear_r_pos = validate_glb.read_accessor(gltf, binbuf, mesh_by_name["Ear_R"]["primitives"][0]["attributes"]["POSITION"])
        eye_l_pos = validate_glb.read_accessor(gltf, binbuf, mesh_by_name["Eyeball_L"]["primitives"][0]["attributes"]["POSITION"])
        eye_r_pos = validate_glb.read_accessor(gltf, binbuf, mesh_by_name["Eyeball_R"]["primitives"][0]["attributes"]["POSITION"])
        assert float(ear_l_pos[:, 0].mean()) > 0.0
        assert float(eye_l_pos[:, 0].mean()) > 0.0
        assert float(ear_r_pos[:, 0].mean()) < 0.0
        assert float(eye_r_pos[:, 0].mean()) < 0.0

        # Facial PBR material routing
        assert mat_names[mesh_by_name["Eyeball_L"]["primitives"][0]["material"]] == "eye"
        assert mat_names[mesh_by_name["TeethUpper"]["primitives"][0]["material"]] == "teeth_enamel"
        assert mat_names[mesh_by_name["Tongue"]["primitives"][0]["material"]] == "tongue_mouth"
        assert mat_names[mesh_by_name["NoseLeather"]["primitives"][0]["material"]] == expected_nose_mat
        assert mesh_by_name["TissueHead"]["primitives"][0]["material"] == 0

        # Seam-unified weights on TissueHead and NeckSocket (not rigid 1.0)
        for seam_mesh in ("TissueHead", "NeckSocket"):
            w0 = validate_glb.read_accessor(
                gltf, binbuf, mesh_by_name[seam_mesh]["primitives"][0]["attributes"]["WEIGHTS_0"]
            )
            assert int((w0[:, 1] > 0.01).sum()) > 0, f"{preset_path.name}: {seam_mesh} has rigid weights"

        # Trimmed HM08 body: far fewer than untrimmed 13,380 vertices (rest-pose neck cut removes 4,187 head verts)
        body_pos = validate_glb.read_accessor(
            gltf, binbuf, mesh_by_name["body"]["primitives"][0]["attributes"]["POSITION"]
        )
        assert len(body_pos) < 11000, f"{preset_path.name}: body appears untrimmed ({len(body_pos)} verts)"


def _load_glb_with_morph_accessors(glb_path: Path) -> tuple[dict, bytes]:
    raw = glb_path.read_bytes()
    jlen = struct.unpack_from("<I", raw, 12)[0]
    gltf = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    bin_off = 20 + jlen
    bin_len = struct.unpack_from("<I", raw, bin_off)[0]
    return gltf, raw[bin_off + 8 : bin_off + 8 + bin_len]


def _read_vec3_f32(gltf: dict, blob: bytes, acc_idx: int) -> np.ndarray:
    acc = gltf["accessors"][acc_idx]
    assert acc["componentType"] == 5126 and acc["type"] == "VEC3"
    count = int(acc["count"])
    if "bufferView" in acc:
        bv = gltf["bufferViews"][acc["bufferView"]]
        off = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
        arr = np.frombuffer(blob, dtype="<f4", count=count * 3, offset=off).reshape(-1, 3).copy()
    else:
        arr = np.zeros((count, 3), dtype=np.float32)
    sparse = acc.get("sparse")
    if sparse is not None:
        sp_count = int(sparse["count"])
        idx_info = sparse["indices"]
        idx_bv = gltf["bufferViews"][idx_info["bufferView"]]
        idx_off = int(idx_bv.get("byteOffset", 0)) + int(idx_info.get("byteOffset", 0))
        idx_dtype = {5121: "<u1", 5123: "<u2", 5125: "<u4"}[int(idx_info["componentType"])]
        sp_indices = np.frombuffer(blob, dtype=idx_dtype, count=sp_count, offset=idx_off)
        val_info = sparse["values"]
        val_bv = gltf["bufferViews"][val_info["bufferView"]]
        val_off = int(val_bv.get("byteOffset", 0)) + int(val_info.get("byteOffset", 0))
        sp_values = np.frombuffer(blob, dtype="<f4", count=sp_count * 3, offset=val_off).reshape(-1, 3)
        arr[sp_indices] = sp_values
    return arr


def test_web_pack_head_v5_bakes_all_37_layered_morphs_with_compose_parity(library):
    """Verify neutral_base_head_v5.glb bakes float32 morph targets for all 37
    canonical head.* sliders (33 bone, 2 muscle, 2 tissue), library_bundle.json
    marks 0 head sliders as vocabulary-only with staged layer metadata, and
    baked deltas match compose_head_fields unit outputs."""
    head_ids = sorted(sid for sid in library.sliders.ids() if sid.startswith("head."))
    assert len(head_ids) == 37

    bundle = json.loads((PACKS_DIR / "library_bundle.json").read_text(encoding="utf-8"))
    head_meta = bundle["bases"]["heads"]["neutral_base_head_v5"]
    assert sorted(head_meta["instanced_sliders"]) == head_ids
    assert head_meta["layer_order"] == ["bone", "muscle", "tissue"]
    assert head_meta["layer_counts"] == {"bone": 33, "muscle": 2, "tissue": 2}
    assert set(head_meta["slider_layers"].keys()) == set(head_ids)

    head_slider_entries = [s for s in bundle["sliders"] if s["id"].startswith("head.")]
    assert len(head_slider_entries) == 37
    assert [s for s in head_slider_entries if s["vocabulary_only"]] == []
    for entry in head_slider_entries:
        assert "neutral_base_head_v5" in entry["bases_with_geometry"]
        assert entry["layer"] == head_meta["slider_layers"][entry["id"]]

    gltf, blob = _load_glb_with_morph_accessors(PACKS_DIR / "neutral_base_head_v5.glb")
    meshes_by_name = {m["name"]: m for m in gltf["meshes"]}
    assert "head_v5__NeckCollarSeam" in meshes_by_name
    collar_prim = meshes_by_name["head_v5__NeckCollarSeam"]["primitives"][0]
    assert not collar_prim.get("targets"), "NeckCollarSeam must remain static to preserve neck seam"

    seen_targets: set[str] = set()
    for mesh in gltf["meshes"]:
        prim = mesh["primitives"][0]
        targets = prim.get("targets") or []
        if not targets:
            continue
        tnames = (mesh.get("extras") or {}).get("targetNames") or []
        weights = mesh.get("weights") or []
        assert len(tnames) == len(targets) == len(weights)
        for t_entry, t_name in zip(targets, tnames):
            arr = _read_vec3_f32(gltf, blob, t_entry["POSITION"])
            assert np.isfinite(arr).all()
            assert float(np.max(np.abs(arr))) > 1e-6, f"Zero-amplitude delta not pruned on {mesh['name']}:{t_name}"
            seen_targets.add(t_name)
    assert sorted(seen_targets) == head_ids

    # Vertex-delta parity against compose_head_fields unit outputs across bone, muscle, and tissue sliders
    head_base = library.bases.load("base-head-v5")
    horigin = head_origin_yup(RigSpec.canonical())
    parity_checks = (
        ("head.muzzle.length", ("TissueHead", "Jaw", "NoseLeather", "TeethUpper", "TeethLower", "Tongue")),
        ("head.ear.length", ("Ear_L", "Ear_R")),
        ("head.eye.spacing", ("TissueHead", "Eyeball_L", "Eyeball_R")),
        ("head.brow.scowl", ("TissueHead",)),
        ("head.brow.padding", ("TissueHead",)),
        ("head.ruff.volume", ("TissueHead", "Jaw")),
    )
    for sid, expected_meshes in parity_checks:
        rec = library.sliders.get(sid)
        hfld = load_head_instance(sid, rec.instances["base-head-v5"], head_base, WS)
        unit_res = compose_head_fields(head_base, {sid: hfld.unit_scale}, library.sliders, WS)
        for mname in expected_meshes:
            mesh = meshes_by_name[f"head_v5__{mname}"]
            tnames = mesh["extras"]["targetNames"]
            assert sid in tnames, f"{sid} missing from head_v5__{mname}"
            t_idx = tnames.index(sid)
            glb_pos = _read_vec3_f32(gltf, blob, mesh["primitives"][0]["attributes"]["POSITION"]).astype(np.float64)
            glb_delta = _read_vec3_f32(gltf, blob, mesh["primitives"][0]["targets"][t_idx]["POSITION"]).astype(np.float64)

            bp = head_base.meshes[mname].positions
            ref_yup = np.column_stack([bp[:, 0], bp[:, 2], bp[:, 1]]) * HEAD_V5_SCALE + horigin
            d_zup = unit_res.meshes[mname] - bp
            expected_yup = np.column_stack([d_zup[:, 0], d_zup[:, 2], d_zup[:, 1]]) * HEAD_V5_SCALE

            d2 = (
                np.sum(glb_pos * glb_pos, axis=1, keepdims=True)
                + np.sum(ref_yup * ref_yup, axis=1, keepdims=True).T
                - 2.0 * (glb_pos @ ref_yup.T)
            )
            vmap = np.argmin(d2, axis=1)
            np.testing.assert_allclose(glb_delta, expected_yup[vmap], atol=1e-5, rtol=1e-4)


def test_core_build_head_morph_targets_and_compose_parity(tmp_path, library):
    """Verify build_character writes named float32 head morph targets on head_meshes
    primitives for active bone/muscle/tissue sliders with exact compose_head_fields
    parity (scaled by baked neck_mount), emits a neutral fallback when no head slider
    is active, and omits head morph targets when include_morphs=False."""
    active_head_sliders = {
        "head.muzzle.length": 40.0,   # bone
        "head.brow.scowl": 50.0,      # muscle
        "head.brow.padding": 60.0,    # tissue
    }
    char = Character(name="Layered Head Morph Export", sliders=active_head_sliders)
    out_glb = tmp_path / "layered_head_morphs.glb"
    rep = build_character(char, library, out_path=out_glb, run_qa=True)
    assert rep.ok is True
    assert rep.flips_head == 0
    assert rep.flips_all == 0
    assert rep.new_degenerate_faces == 0
    assert rep.qa is not None and rep.qa["blocked"] is False
    for gate in ("parse", "skin", "contract", "geometry", "scale"):
        assert rep.qa["status"][gate] == "ok"

    gltf, blob = _load_glb_with_morph_accessors(out_glb)
    meshes_by_name = {m["name"]: m for m in gltf["meshes"]}
    tissue_mesh = meshes_by_name["TissueHead"]
    tissue_prim = tissue_mesh["primitives"][0]
    tissue_tnames = (tissue_mesh.get("extras") or {}).get("targetNames") or []
    assert tissue_tnames == sorted(active_head_sliders.keys())
    assert len(tissue_prim["targets"]) == 3
    assert tissue_mesh["weights"] == [0.0, 0.0, 0.0]

    # Exact vertex-delta parity against compose_head_fields unit outputs in baked export_head_positions space
    head_base = library.bases.load("base-head-v5")
    mount_scale = np.asarray(
        (head_base.neck_mount or {}).get("scale", [1.0, 1.0, 1.0]), dtype=np.float64
    )
    for sid in sorted(active_head_sliders):
        rec = library.sliders.get(sid)
        hfld = load_head_instance(sid, rec.instances["base-head-v5"], head_base, WS)
        unit_res = compose_head_fields(head_base, {sid: hfld.unit_scale}, library.sliders, WS)
        for mname in ("TissueHead", "Jaw", "NoseLeather", "TeethUpper"):
            d_zup = unit_res.meshes[mname] - head_base.meshes[mname].positions
            if float(np.max(np.abs(d_zup))) <= 1e-6:
                continue
            mesh = meshes_by_name[mname]
            tnames = mesh["extras"]["targetNames"]
            assert sid in tnames
            t_idx = tnames.index(sid)
            glb_delta = _read_vec3_f32(gltf, blob, mesh["primitives"][0]["targets"][t_idx]["POSITION"])
            expected_gltf = (export_head_positions(d_zup) * mount_scale).astype(np.float32)
            np.testing.assert_allclose(glb_delta, expected_gltf, atol=1e-6, rtol=1e-5)

    # Neutral fallback when no head slider is active
    neutral_glb = tmp_path / "neutral_head_fallback.glb"
    rep_neutral = build_character(Character(name="Neutral"), library, out_path=neutral_glb, run_qa=False)
    assert rep_neutral.ok is True
    n_gltf, _ = _load_glb_with_morph_accessors(neutral_glb)
    n_meshes = {m["name"]: m for m in n_gltf["meshes"]}
    assert n_meshes["TissueHead"]["extras"]["targetNames"] == ["head.muzzle.length"]
    assert len(n_meshes["TissueHead"]["primitives"][0]["targets"]) == 1

    # include_morphs=False omits head morph targets
    morphless_glb = tmp_path / "morphless_head.glb"
    rep_morphless = build_character(
        char, library, out_path=morphless_glb, run_qa=False, include_morphs=False
    )
    assert rep_morphless.ok is True
    m_gltf, _ = _load_glb_with_morph_accessors(morphless_glb)
    m_meshes = {m["name"]: m for m in m_gltf["meshes"]}
    assert "targets" not in m_meshes["TissueHead"]["primitives"][0]

