"""End-to-end tests for normalized v1.1 part manifests, skinned 36-bone Core
GLB exports, QA gauntlet validation, Blender FBX conversion, and static web packs."""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from core.anatomy import (
    BODY_PLANS,
    GENITAL_CHAIN,
    AnatomyLibrary,
    validate_character_anatomy,
    validate_part_manifest,
)
from core.build import Library, build_character
from core.character import Character
from core.errors import ValidationError
from core.rig import (
    BONE_INDEX,
    CONTRACT_BONES,
    RigSpec,
    evaluate_posed_lbs,
    posed_part_separation,
    seam_l1_divergence,
)
from mcp import server

APP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_ROOT.parent
V2_ROOT = REPO_ROOT / "anthroforge-v2"
PACKS_DIR = APP_ROOT / "telegram-miniapp" / "packs"
QA_GAUNTLET = V2_ROOT / "qa-gauntlet" / "validate_glb.py"
BLENDER_FBX_SCRIPT = APP_ROOT / "tools" / "blender" / "export_unity_fbx.py"
COUPLINGS_JS_TEST = APP_ROOT / "tests" / "test_couplings_js.mjs"
STUDIO_LOADER_JS_TEST = APP_ROOT / "tests" / "test_studio_loader_js.mjs"


def _parse_glb_json_and_bin(path: Path) -> tuple[dict, bytes]:
    raw = path.read_bytes()
    magic, version, total = struct.unpack_from("<III", raw, 0)
    assert magic == 0x46546C67 and version == 2 and total == len(raw)
    json_len, json_type = struct.unpack_from("<II", raw, 12)
    assert json_type == 0x4E4F534A
    gltf = json.loads(raw[20 : 20 + json_len].decode("utf-8"))
    bin_off = 20 + json_len
    bin_len, bin_type = struct.unpack_from("<II", raw, bin_off)
    assert bin_type == 0x004E4942
    return gltf, raw[bin_off + 8 : bin_off + 8 + bin_len]


def _read_glb_accessor(gltf: dict, blob: bytes, acc_idx: int) -> np.ndarray:
    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    offset = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    count = int(acc["count"])
    ncomp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[acc["type"]]
    dtype = {
        5121: np.uint8,
        5123: np.uint16,
        5125: np.uint32,
        5126: np.float32,
    }[acc["componentType"]]
    arr = np.frombuffer(blob, dtype=dtype, count=count * ncomp, offset=offset)
    return arr.reshape((count, ncomp)) if ncomp > 1 else arr


def _run_qa_gauntlet(target: Path, out_dir: Path, *, role: str | None = None) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(QA_GAUNTLET), str(target)]
    if role is not None:
        cmd.extend(["--role", role])
    cmd.extend(["--out", str(out_dir)])
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"validate_glb.py failed:\n{proc.stdout}\n{proc.stderr}"
    return [
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted(out_dir.glob("*.qa.json"))
    ]


# ---------------------------------------------------------------------------
# 1. Normalized v1.1 part manifests & AnatomyLibrary discovery
# ---------------------------------------------------------------------------


def test_v2_part_manifests_all_discover_and_pass_v1_1_contract():
    lib = AnatomyLibrary.from_folder(V2_ROOT, require_mesh_files=True)
    part_files = sorted(V2_ROOT.rglob("*.part.json"))
    assert len(part_files) == 11
    discovered = set(lib.ids())
    assert discovered == {
        "ear_canine_upright",
        "horns_curved_pair",
        "tail_canine_bushy",
        "paw_hand_r",
        "paw_foot_digi_r",
        "legs_digitigrade_l",
        "legs_digitigrade_r",
        "fur_cheek_tufts",
        "fur_chest_ruff",
        "fur_ear_tufts",
        "fur_tail_clumps",
    }

    # Check hair kind, study licence tier, and mirrored lod0_L / lod0_R support
    assert lib.get("fur_cheek_tufts")["kind"] == "hair"
    assert lib.get("fur_tail_clumps")["licence"]["tier"] == "study"
    ear_paths_l = lib.resolve_mesh_paths("ear_canine_upright", slot="ear.L")
    ear_paths_r = lib.resolve_mesh_paths("ear_canine_upright", slot="ear.R")
    assert len(ear_paths_l) == 1 and ear_paths_l[0].name == "ear_canine_upright_L.glb"
    assert len(ear_paths_r) == 1 and ear_paths_r[0].name == "ear_canine_upright_R.glb"
    assert ear_paths_l[0].is_file() and ear_paths_r[0].is_file()


def test_validate_character_anatomy_conflicts_and_study_warning(tmp_path):
    v2_lib = AnatomyLibrary.from_folder(V2_ROOT, require_mesh_files=True)

    # Clearance conflict between ear_canine_upright and horns_curved_pair surfaces as warning
    clearance_report = validate_character_anatomy(
        [
            {"slot": "ear.L", "part": "ear_canine_upright"},
            {"slot": "head.top", "part": "horns_curved_pair"},
        ],
        v2_lib,
    )
    assert clearance_report.ok is True
    assert any("clearance conflict" in w for w in clearance_report.warnings)

    # Mutual-exclusion (kind='exclude') conflict blocks co-equip
    excl_dir = tmp_path / "excl_parts" / "mane"
    excl_dir.mkdir(parents=True)
    shutil.copyfile(PACKS_DIR / "parts" / "fur_chest_ruff.glb", excl_dir / "mane.glb")
    mane_manifest = {
        "format": "anthroforge.part",
        "version": 1,
        "id": "mane_lion",
        "label": "Lion Mane Shell",
        "kind": "hair",
        "sockets": ["neck.ruff"],
        "meshes": {"lod0": "mane.glb"},
        "skin": {"mode": "inherit", "bones": ["Neck", "Chest"]},
        "plan_fit": {"plans": ["plan.biped"]},
        "conflicts": [{"with": "fur_cheek_tufts", "kind": "exclude", "note": "full mane shell excludes cheek tufts"}],
    }
    (excl_dir / "mane_lion.part.json").write_text(json.dumps(mane_manifest), encoding="utf-8")
    merged_lib = AnatomyLibrary.from_folders([V2_ROOT, tmp_path / "excl_parts"], require_mesh_files=True)

    conflict_report = validate_character_anatomy(
        [
            {"slot": "hair", "part": "fur_cheek_tufts"},
            {"slot": "neck.ruff", "part": "mane_lion"},
        ],
        merged_lib,
    )
    assert conflict_report.ok is False
    assert any("exclude conflict" in err for err in conflict_report.errors)

    # Study-tier part surfaces an explicit warning while co-equipping on tail.base
    study_report = validate_character_anatomy(
        [
            {"slot": "tail.base", "part": "tail_canine_bushy"},
            {"slot": "tail.base", "part": "fur_tail_clumps"},
        ],
        v2_lib,
    )
    assert study_report.ok is True
    assert any("study" in w for w in study_report.warnings)


# ---------------------------------------------------------------------------
# 2. Skinned 36-bone Core exports, parts assembly, adult gate, and MCP wiring
# ---------------------------------------------------------------------------


def test_core_build_writes_36_bone_skinned_glb_with_morphs_and_parts(tmp_path):
    lib = Library.load()
    preset_path = APP_ROOT / "library" / "presets" / "sen_muscle_bear.afchar.json"
    rec_data = json.loads(preset_path.read_text(encoding="utf-8"))
    rec_data["sliders"]["body.belly.protrusion"] = 0.25
    rec_data["parts"] = [
        {"slot": "ear.L", "part": "ear_canine_upright"},
        {"slot": "ear.R", "part": "ear_canine_upright"},
        {"slot": "tail.base", "part": "tail_canine_bushy"},
        {"slot": "neck.ruff", "part": "fur_chest_ruff"},
        {"slot": "hair", "part": "fur_cheek_tufts"},
        {"slot": "leg.digi.L", "part": "legs_digitigrade_l"},
        {"slot": "leg.digi.R", "part": "legs_digitigrade_r"},
        {"slot": "arm.R", "part": "paw_hand_r"},
    ]
    rec = Character.from_dict(rec_data)
    out_glb = tmp_path / "sen_skinned_parts.glb"

    result = build_character(rec, lib, out_path=out_glb, allow_study_tier=True)
    assert result.ok is True
    assert result.flips_body == 0
    assert result.flips_all == 0
    assert out_glb.is_file()
    assert len(result.assembled_parts) == 8

    gltf, _ = _parse_glb_json_and_bin(out_glb)
    assert len(gltf["skins"]) == 1
    skin = gltf["skins"][0]
    joint_names = [gltf["nodes"][j]["name"] for j in skin["joints"]]
    assert tuple(joint_names) == CONTRACT_BONES
    assert "inverseBindMatrices" in skin

    # Body + attached modular part meshes are bound to skin 0 with JOINTS_0 + WEIGHTS_0
    skinned_mesh_nodes = [n for n in gltf["nodes"] if "mesh" in n and n.get("skin") == 0]
    assert len(skinned_mesh_nodes) >= 9
    for mesh in gltf["meshes"]:
        for prim in mesh["primitives"]:
            assert "JOINTS_0" in prim["attributes"]
            assert "WEIGHTS_0" in prim["attributes"]
    body_mesh = gltf["meshes"][0]
    body_prim = body_mesh["primitives"][0]
    assert len(body_prim.get("targets") or []) >= 2
    target_names = (body_mesh.get("extras") or {}).get("targetNames") or []
    assert any(n.endswith("__LIN") for n in target_names)
    assert any(n.endswith("__SAG") for n in target_names)

    # Pass qa-gauntlet/validate_glb.py across parse, skin, contract, geometry, scale
    qa_reports = _run_qa_gauntlet(out_glb, tmp_path / "qa")
    assert len(qa_reports) == 1
    rep = qa_reports[0]
    for check_key in ("parse", "skin", "contract", "geometry", "scale"):
        assert rep["status"][check_key] == "ok", f"{check_key} failed: {rep}"


def test_core_and_mcp_enforce_adult_content_gate_for_pelvis_genital(tmp_path):
    adult_dir = tmp_path / "adult_parts" / "canid"
    adult_dir.mkdir(parents=True)
    shutil.copyfile(PACKS_DIR / "parts" / "fur_ear_tufts.glb", adult_dir / "mesh.glb")
    manifest = {
        "format": "anthroforge.part",
        "version": 1,
        "id": "anatomy.genital.canid.v1",
        "label": "Canid anatomy module",
        "kind": "anatomy",
        "tier": "build",
        "adult_only": True,
        "sockets": ["pelvis.genital"],
        "meshes": {"lod0": "mesh.glb"},
        "skin": {
            "mode": "own-weights",
            "bones": ["Pelvis", "GenBase", "GenScrot", *GENITAL_CHAIN[1:]],
        },
        "plan_fit": {
            "plans": sorted(BODY_PLANS),
            "socket_by_plan": {plan: "pelvis.genital" for plan in BODY_PLANS},
            "excluded_plans": [],
        },
        "function": {
            "genital": {
                "morph_channels": [
                    "length", "girth", "base_volume", "curve", "lift", "scrotal_volume"
                ],
                "motion": {
                    "chain": list(GENITAL_CHAIN),
                    "collision_profile": "pelvis.genital.clearance.v1",
                },
            }
        },
    }
    assert validate_part_manifest(manifest) == []
    (adult_dir / "canid.part.json").write_text(json.dumps(manifest), encoding="utf-8")

    base_lib = Library.load()
    lib = Library(
        sliders=base_lib.sliders,
        couplings=base_lib.couplings,
        bases=base_lib.bases,
        anatomy=AnatomyLibrary.from_folders([V2_ROOT, tmp_path / "adult_parts"], require_mesh_files=True),
        materials=base_lib.materials,
        fur=base_lib.fur,
    )
    char_dict = {
        "format": "anthroforge.character",
        "version": 1,
        "name": "GateCheck",
        "sliders": {"body.belly.protrusion": 0.25},
        "parts": [{"slot": "pelvis.genital", "part": "anatomy.genital.canid.v1"}],
    }

    # Blocked by default when adult_content_enabled is False
    with pytest.raises(ValidationError, match="adult-only"):
        build_character(
            Character.from_dict(char_dict),
            lib,
            out_path=tmp_path / "blocked.glb",
            adult_content_enabled=False,
        )

    # Allowed when adult_content_enabled is explicitly True
    res = build_character(
        Character.from_dict(char_dict),
        lib,
        out_path=tmp_path / "allowed.glb",
        adult_content_enabled=True,
        allow_study_tier=True,
    )
    assert res.ok is True
    assert Path(res.glb_path).is_file()
    assert any(p["part"] == "anatomy.genital.canid.v1" for p in res.assembled_parts)

    # MCP validate_character + export_run also assemble character.parts cleanly
    mcp_val = server.call_tool(
        "validate_character",
        {
            "character": {
                "format": "anthroforge.character",
                "version": 1,
                "name": "MCPPartsCheck",
                "parts": [{"slot": "tail.base", "part": "tail_canine_bushy"}],
            }
        },
    )
    assert mcp_val["ok"] is True
    assert mcp_val["errors"] == []
    assert any(p["part"] == "tail_canine_bushy" for p in mcp_val["resolved_parts"])

    mcp_out = tmp_path / "mcp_parts.glb"
    mcp_exp = server.call_tool(
        "export_run",
        {
            "character": {
                "format": "anthroforge.character",
                "version": 1,
                "name": "MCPPartsExport",
                "sliders": {"body.build.muscle": 0.4},
                "parts": [{"slot": "tail.base", "part": "tail_canine_bushy"}],
            },
            "out": str(mcp_out),
            "allow_study_tier": True,
        },
    )
    assert mcp_exp["ok"] is True
    assert mcp_exp["flips_body"] == 0
    assert mcp_out.is_file()


@pytest.mark.skipif(shutil.which("blender") is None, reason="Blender CLI not installed in environment")
def test_blender_export_unity_fbx_converts_core_skinned_glb(tmp_path):
    lib = Library.load()
    rec_data = json.loads((APP_ROOT / "library" / "presets" / "sen.afchar.json").read_text(encoding="utf-8"))
    rec_data["parts"] = [
        {"slot": "ear.L", "part": "ear_canine_upright"},
        {"slot": "ear.R", "part": "ear_canine_upright"},
        {"slot": "tail.base", "part": "tail_canine_bushy"},
        {"slot": "neck.ruff", "part": "fur_chest_ruff"},
    ]
    rec = Character.from_dict(rec_data)
    glb_path = tmp_path / "sen_for_fbx.glb"
    fbx_path = tmp_path / "sen_vrchat.fbx"
    build_character(rec, lib, out_path=glb_path, allow_study_tier=True)

    env = dict(os.environ, HOME=str(tmp_path / "blender_home"))
    env.pop("PYENV_VERSION", None)
    env["PATH"] = ":".join(p for p in env.get("PATH", "").split(":") if "pyenv" not in p)

    cmd = [
        "blender",
        "--background",
        "--python",
        str(BLENDER_FBX_SCRIPT),
        "--",
        "--input",
        str(glb_path),
        "--output",
        str(fbx_path),
        "--profile",
        "vrchat",
    ]
    if shutil.which("xvfb-run") is not None:
        cmd = ["xvfb-run", "-a", *cmd]

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=120, env=env)
    assert proc.returncode == 0, f"Blender FBX conversion failed:\n{proc.stdout}\n{proc.stderr}"
    assert fbx_path.is_file() and fbx_path.stat().st_size > 50_000
    report_path = fbx_path.with_suffix(".fbx.avatar-report.json")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["status"] == "fbx_written_unity_import_validation_required"
    assert report["bone_count"] == len(CONTRACT_BONES)
    assert report["missing_humanoid_bones"] == []


# ---------------------------------------------------------------------------
# 3. Static web packs, zero L1 neck-seam divergence, and JS coupling parity
# ---------------------------------------------------------------------------


def test_static_web_packs_bundle_qa_gauntlet_and_seam_weights(tmp_path):
    bundle_json = PACKS_DIR / "library_bundle.json"
    bundle_js = PACKS_DIR / "library_bundle.js"
    assert bundle_json.is_file() and bundle_js.is_file()

    bundle = json.loads(bundle_json.read_text(encoding="utf-8"))
    assert bundle["format"] == "anthroforge.web_library_bundle"
    assert set(bundle["bases"]["bodies"].keys()) == {"makehuman_hm08", "makehuman_hm08_masculine"}
    assert "neutral_base_head_v5" in bundle["bases"]["heads"]
    assert tuple(bundle["rig"]["bone_names"]) == CONTRACT_BONES

    # Verify compact AFSB binary substrate packs and unchanged GLB morph target counts
    expected_morph_counts = {"makehuman_hm08": 13, "makehuman_hm08_masculine": 1}
    bundle_js_text = bundle_js.read_text(encoding="utf-8")
    for base_id, exp_morphs in expected_morph_counts.items():
        body_meta = bundle["bases"]["bodies"][base_id]
        assert body_meta["morph_target_count"] == exp_morphs
        sub_meta = body_meta.get("substrates")
        assert isinstance(sub_meta, dict), f"{base_id} missing substrates metadata"
        assert sub_meta["format"] == "AFSB"
        assert sub_meta["version"] == 1
        assert sub_meta["vertex_count"] == body_meta["vertex_count"]
        assert len(sub_meta["macro_names"]) == 4
        assert len(sub_meta["tissue_region_names"]) == 12
        sub_path = APP_ROOT / "telegram-miniapp" / sub_meta["bin"]
        assert sub_path.is_file(), f"missing substrate pack {sub_path}"
        raw_sub = sub_path.read_bytes()
        assert len(raw_sub) == sub_meta["byte_length"]
        assert len(raw_sub) < 750_000, f"{sub_path.name} exceeds 750 KB budget ({len(raw_sub)} bytes)"
        magic, ver, v_cnt, m_cnt, r_cnt, flags = struct.unpack_from("<4sIIIII", raw_sub, 0)
        assert magic == b"AFSB" and ver == 1
        assert v_cnt == body_meta["vertex_count"]
        assert m_cnt == 4 and r_cnt == 12
        assert flags == 0x1FF
        assert sub_meta["bin"] in bundle_js_text

    # Verify both instanced geometric sliders and vocabulary-only sliders are explicitly flagged
    geom_sliders = [s for s in bundle["sliders"] if not s["vocabulary_only"]]
    vocab_only_sliders = [s for s in bundle["sliders"] if s["vocabulary_only"]]
    assert len(geom_sliders) >= 12
    assert len(vocab_only_sliders) >= 20

    # Verify all 16 generated GLBs exist and pass role-aware qa-gauntlet/validate_glb.py
    glb_files = sorted(PACKS_DIR.rglob("*.glb"))
    assert len(glb_files) >= 16
    qa_reports = []
    for idx, glb_path in enumerate(glb_files):
        role = "avatar" if glb_path.name.endswith("_body.glb") else "part"
        qa_reports.extend(_run_qa_gauntlet(glb_path, tmp_path / "packs_qa" / f"r_{idx}", role=role))
    assert len(qa_reports) == len(glb_files)
    for rep in qa_reports:
        for check_key in ("parse", "skin", "contract", "geometry", "scale", "uvs", "tangents"):
            assert rep["status"][check_key] == "ok", (
                f"{rep['file']} failed {check_key}: {rep['status']}"
            )

    # Verify both static web-bundle morph GLBs pass QA with valid UVs and tangents
    web_bundles_dir = APP_ROOT / "telegram-miniapp" / "web-bundles"
    bundle_glbs = sorted(web_bundles_dir.glob("*.morphs.glb"))
    assert len(bundle_glbs) >= 2
    for idx, bglb in enumerate(bundle_glbs):
        breps = _run_qa_gauntlet(bglb, tmp_path / "bundles_qa" / f"b_{idx}")
        assert len(breps) == 1
        for check_key in ("parse", "geometry", "scale", "morphs", "uvs", "tangents"):
            assert breps[0]["status"][check_key] == "ok", (
                f"{bglb.name} failed {check_key}: {breps[0]['status']}"
            )

    # Verify 0.0 L1 weight divergence across the shared neck seam between body and head packs
    body_gltf, body_bin = _parse_glb_json_and_bin(PACKS_DIR / "makehuman_hm08_body.glb")
    head_gltf, head_bin = _parse_glb_json_and_bin(PACKS_DIR / "neutral_base_head_v5.glb")

    b_prim = body_gltf["meshes"][0]["primitives"][0]
    b_pos = _read_glb_accessor(body_gltf, body_bin, b_prim["attributes"]["POSITION"])
    b_j0 = _read_glb_accessor(body_gltf, body_bin, b_prim["attributes"]["JOINTS_0"])
    b_w0 = _read_glb_accessor(body_gltf, body_bin, b_prim["attributes"]["WEIGHTS_0"])

    h_pos_list, h_j0_list, h_w0_list = [], [], []
    for mesh in head_gltf["meshes"]:
        for prim in mesh["primitives"]:
            h_pos_list.append(_read_glb_accessor(head_gltf, head_bin, prim["attributes"]["POSITION"]))
            h_j0_list.append(_read_glb_accessor(head_gltf, head_bin, prim["attributes"]["JOINTS_0"]))
            h_w0_list.append(_read_glb_accessor(head_gltf, head_bin, prim["attributes"]["WEIGHTS_0"]))
    h_pos = np.vstack(h_pos_list)
    h_j0 = np.vstack(h_j0_list)
    h_w0 = np.vstack(h_w0_list)

    matched_pairs, max_l1 = seam_l1_divergence(b_pos, b_j0, b_w0, h_pos, h_j0, h_w0)
    assert matched_pairs >= 40
    assert max_l1 <= 1e-6

    # Verify posed LBS rigid-versus-skin separation stays < 1.0 mm on Studio head & body packs
    rig = RigSpec.canonical()
    jw = np.array([rig.world_pos[b] for b in CONTRACT_BONES], dtype=np.float64)

    head_meshes: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    for mesh in head_gltf["meshes"]:
        prim = mesh["primitives"][0]
        attrs = prim["attributes"]
        head_meshes[mesh["name"]] = (
            _read_glb_accessor(head_gltf, head_bin, attrs["POSITION"]).astype(np.float64),
            _read_glb_accessor(head_gltf, head_bin, attrs["JOINTS_0"]).astype(np.int64),
            _read_glb_accessor(head_gltf, head_bin, attrs["WEIGHTS_0"]).astype(np.float64),
        )

    th_pos, th_j, th_w = head_meshes["head_v5__TissueHead"]
    nl_pos, nl_j, nl_w = head_meshes["head_v5__NoseLeather"]
    eb_pos, eb_j, eb_w = head_meshes["head_v5__Eyeball_L"]
    jaw_pos, jaw_j, jaw_w = head_meshes["head_v5__Jaw"]
    tl_pos, tl_j, tl_w = head_meshes["head_v5__TeethLower"]

    rot_head_yaw = {"Head": ([0.0, 1.0, 0.0], 30.0)}
    th_yaw = evaluate_posed_lbs(th_pos, th_j, th_w, jw, rot_head_yaw)
    nl_yaw = evaluate_posed_lbs(nl_pos, nl_j, nl_w, jw, rot_head_yaw)
    eb_yaw = evaluate_posed_lbs(eb_pos, eb_j, eb_w, jw, rot_head_yaw)
    assert posed_part_separation(nl_pos, nl_yaw, th_pos, th_yaw) < 1e-3
    assert posed_part_separation(eb_pos, eb_yaw, th_pos, th_yaw) < 1e-3

    rot_jaw_open = {"Jaw": ([1.0, 0.0, 0.0], 25.0)}
    th_jaw = evaluate_posed_lbs(th_pos, th_j, th_w, jw, rot_jaw_open)
    jaw_open = evaluate_posed_lbs(jaw_pos, jaw_j, jaw_w, jw, rot_jaw_open)
    tl_open = evaluate_posed_lbs(tl_pos, tl_j, tl_w, jw, rot_jaw_open)
    assert float(np.linalg.norm(th_jaw - th_pos, axis=1).max()) < 1e-3
    assert posed_part_separation(tl_pos, tl_open, jaw_pos, jaw_open) < 1e-3

    paw_gltf, paw_bin = _parse_glb_json_and_bin(PACKS_DIR / "parts" / "paw_hand_L.glb")
    paw_pos = np.vstack([
        _read_glb_accessor(paw_gltf, paw_bin, m["primitives"][0]["attributes"]["POSITION"]).astype(np.float64)
        for m in paw_gltf["meshes"]
    ])
    paw_j0 = np.vstack([
        _read_glb_accessor(paw_gltf, paw_bin, m["primitives"][0]["attributes"]["JOINTS_0"]).astype(np.int64)
        for m in paw_gltf["meshes"]
    ])
    paw_w0 = np.vstack([
        _read_glb_accessor(paw_gltf, paw_bin, m["primitives"][0]["attributes"]["WEIGHTS_0"]).astype(np.float64)
        for m in paw_gltf["meshes"]
    ])
    rot_wrist_l = {"Wrist_L": ([0.0, 0.0, 1.0], 30.0)}
    paw_flex = evaluate_posed_lbs(paw_pos, paw_j0, paw_w0, jw, rot_wrist_l)
    el_l, wr_l = jw[BONE_INDEX["Elbow_L"]], jw[BONE_INDEX["Wrist_L"]]
    u_l = (wr_l - el_l) / np.linalg.norm(wr_l - el_l)
    paw_distal = ((paw_pos - wr_l) @ u_l) >= 0.0

    for body_glb_name in ("makehuman_hm08_body.glb", "makehuman_hm08_masculine_body.glb"):
        bg, bb = _parse_glb_json_and_bin(PACKS_DIR / body_glb_name)
        bp = bg["meshes"][0]["primitives"][0]
        pos_b = _read_glb_accessor(bg, bb, bp["attributes"]["POSITION"]).astype(np.float64)
        j0_b = _read_glb_accessor(bg, bb, bp["attributes"]["JOINTS_0"]).astype(np.int64)
        w0_b = _read_glb_accessor(bg, bb, bp["attributes"]["WEIGHTS_0"]).astype(np.float64)
        b_flex = evaluate_posed_lbs(pos_b, j0_b, w0_b, jw, rot_wrist_l)
        b_distal = (((pos_b - wr_l) @ u_l) >= 0.0) & (pos_b[:, 0] > 0.30)
        assert b_distal.sum() > 100
        sep_w = posed_part_separation(
            paw_pos[paw_distal], paw_flex[paw_distal], pos_b[b_distal], b_flex[b_distal]
        )
        assert sep_w < 1e-3, f"{body_glb_name}: Wrist_L flexion separation {sep_w*1000:.3f} mm >= 1.0 mm"


def test_web_packs_welded_uint16_uint8_and_sparse_morphs():
    """All static web packs emit uint16 indices, uint8 JOINTS_0, core glTF 2.0
    only, sparse morph targets when sparse saves bytes, and < 1.25x vertex bloat
    on neutral_base_head_v5.glb and all 7 previously unwelded part packs."""
    sys.path.insert(0, str(V2_ROOT / "qa-gauntlet"))
    import validate_glb as vglb

    unwelded_targets = {
        "neutral_base_head_v5.glb",
        "ear_canine_upright_L.glb",
        "ear_canine_upright_R.glb",
        "fur_cheek_tufts.glb",
        "fur_chest_ruff.glb",
        "fur_ear_tufts.glb",
        "horns_curved_pair.glb",
        "tail_canine_bushy.glb",
    }

    glb_files = sorted(PACKS_DIR.rglob("*.glb"))
    assert len(glb_files) >= 16
    sparse_morphs_seen = 0

    for glb_path in glb_files:
        gltf, blob = vglb.parse_glb(str(glb_path))
        assert not gltf.get("extensionsRequired"), f"{glb_path.name} must stay within core glTF 2.0"

        for mesh in gltf.get("meshes", []):
            for prim in mesh.get("primitives", []):
                v_count = gltf["accessors"][prim["attributes"]["POSITION"]]["count"]
                idx_acc = gltf["accessors"][prim["indices"]]
                if v_count <= 65535:
                    assert idx_acc["componentType"] == 5123, (
                        f"{glb_path.name}:{mesh.get('name')} expected uint16 (5123) indices, got {idx_acc['componentType']}"
                    )
                if "JOINTS_0" in prim["attributes"]:
                    j_acc = gltf["accessors"][prim["attributes"]["JOINTS_0"]]
                    assert j_acc["componentType"] == 5121, (
                        f"{glb_path.name}:{mesh.get('name')} expected uint8 (5121) JOINTS_0, got {j_acc['componentType']}"
                    )
                for targ in prim.get("targets", []):
                    t_idx = targ["POSITION"]
                    t_acc = gltf["accessors"][t_idx]
                    decoded = vglb.read_accessor(gltf, blob, t_idx)
                    assert decoded.shape == (v_count, 3)
                    assert np.isfinite(decoded).all()
                    nz = int(np.count_nonzero(np.any(decoded != 0.0, axis=1)))
                    if 0 < nz and 14 * nz < 12 * v_count:
                        assert "sparse" in t_acc and "bufferView" not in t_acc, (
                            f"{glb_path.name}:{mesh.get('name')} target should use zero-base accessor.sparse"
                        )
                        sparse_morphs_seen += 1
                    np.testing.assert_allclose(t_acc["min"], decoded.min(axis=0).tolist(), atol=1e-6)
                    np.testing.assert_allclose(t_acc["max"], decoded.max(axis=0).tolist(), atol=1e-6)

        if glb_path.name in unwelded_targets:
            rep = vglb.validate(str(glb_path), role="part")
            assert rep["vertex_bloat_ratio"] < 1.25, (
                f"{glb_path.name} vertex bloat {rep['vertex_bloat_ratio']:.3f}x >= 1.25x"
            )

    assert sparse_morphs_seen >= 15


def test_weld_primitive_vertices_preserves_attribute_seams_and_drops_degenerate():
    from core.rig import weld_primitive_vertices

    # Two triangles sharing an edge with duplicate vertices, plus a degenerate triangle
    pos = np.array([
        [0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [1.0, 0.0, 0.0],  # duplicate of 1
        [1.0, 1.0, 0.0],
        [0.0, 1.0, 0.0],  # duplicate of 2
        [0.0, 0.0, 0.0],  # duplicate of 0 (used in degenerate tri)
    ], dtype=np.float32)
    tris = np.array([[0, 1, 2], [3, 4, 5], [0, 6, 1]], dtype=np.uint32)

    # Identical attributes -> welds 7 -> 4 verts, drops degenerate tri (3 -> 2 tris)
    w_plain = weld_primitive_vertices(pos, tris)
    assert len(w_plain["positions"]) == 4
    assert len(w_plain["triangles"]) == 2

    # Distinct UV seam on vertex 3 vs vertex 1 -> keeps vertex 3 split (5 verts)
    uvs = np.array([
        [0.0, 0.0],
        [1.0, 0.0],
        [0.0, 1.0],
        [0.5, 0.0],  # distinct UV at same position as vertex 1
        [1.0, 1.0],
        [0.0, 1.0],
        [0.0, 0.0],
    ], dtype=np.float32)
    w_uv = weld_primitive_vertices(pos, tris, uvs=uvs)
    assert len(w_uv["positions"]) == 5

    # Distinct color seam on vertex 5 vs vertex 2 -> keeps vertex 5 split (5 verts)
    cols = np.ones((7, 4), dtype=np.float32)
    cols[5] = [0.2, 0.2, 0.2, 1.0]
    w_col = weld_primitive_vertices(pos, tris, colors=cols)
    assert len(w_col["positions"]) == 5

    # Distinct skin-weight seam on vertex 3 vs vertex 1 -> keeps vertex 3 split (5 verts)
    j0 = np.zeros((7, 4), dtype=np.uint16)
    w0 = np.zeros((7, 4), dtype=np.float32)
    w0[:, 0] = 1.0
    j0[3, 0] = 5
    w_skin = weld_primitive_vertices(pos, tris, joints_0=j0, weights_0=w0)
    assert len(w_skin["positions"]) == 5


def test_head_v5_web_pack_includes_skinned_underlayers_and_shared_js_parity():
    head_gltf, head_bin = _parse_glb_json_and_bin(PACKS_DIR / "neutral_base_head_v5.glb")
    meshes = head_gltf["meshes"]
    names = [m["name"] for m in meshes]
    assert len(meshes) == 24, f"Expected 24 head primitives, got {len(meshes)}: {names}"
    for req in ("head_v5__Skull", "head_v5__SkullMandible", "head_v5__Muscles"):
        assert req in names, f"Missing underlayer primitive {req} in neutral_base_head_v5.glb"

    head_idx = CONTRACT_BONES.index("Head")
    jaw_idx = CONTRACT_BONES.index("Jaw")
    by_name = {m["name"]: m for m in meshes}

    for mesh_name, expected_joint in (
        ("head_v5__Skull", head_idx),
        ("head_v5__Muscles", head_idx),
        ("head_v5__SkullMandible", jaw_idx),
    ):
        prim = by_name[mesh_name]["primitives"][0]
        j0 = _read_glb_accessor(head_gltf, head_bin, prim["attributes"]["JOINTS_0"])
        w0 = _read_glb_accessor(head_gltf, head_bin, prim["attributes"]["WEIGHTS_0"])
        assert np.all(j0[:, 0] == expected_joint), f"{mesh_name} primary joint must be {expected_joint}"
        assert np.allclose(w0[:, 0], 1.0, atol=1e-5), f"{mesh_name} must be rigidly weighted to {expected_joint}"

    # Verify both copies of pbr_studio.js and shellfur.js remain byte-for-byte identical
    pbr_mini = (REPO_ROOT / "anthroforge-app" / "telegram-miniapp" / "pbr_studio.js").read_bytes()
    pbr_v2 = (REPO_ROOT / "anthroforge-v2" / "lib" / "pbr_studio.js").read_bytes()
    assert pbr_mini == pbr_v2, "pbr_studio.js copies diverged"

    fur_mini = (REPO_ROOT / "anthroforge-app" / "telegram-miniapp" / "shellfur.js").read_bytes()
    fur_v2 = (REPO_ROOT / "anthroforge-v2" / "fur-craft" / "a10-shellshader" / "shellfur.js").read_bytes()
    assert fur_mini == fur_v2, "shellfur.js copies diverged"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js CLI not installed in environment")
def test_js_coupling_evaluator_matches_python_couplings():
    proc = subprocess.run(
        ["node", str(COUPLINGS_JS_TEST)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"test_couplings_js.mjs failed:\n{proc.stdout}\n{proc.stderr}"
    assert "PASS test_couplings_js.mjs" in proc.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js CLI not installed in environment")
def test_studio_loader_js_presets_badges_masks_and_export():
    proc = subprocess.run(
        ["node", str(STUDIO_LOADER_JS_TEST)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"test_studio_loader_js.mjs failed:\n{proc.stdout}\n{proc.stderr}"
    assert "PASS test_studio_loader_js.mjs" in proc.stdout
