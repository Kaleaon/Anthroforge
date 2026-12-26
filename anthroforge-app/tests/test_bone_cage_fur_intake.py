"""Regression and acceptance tests for:
1. Stage 0 parametric bone_cage proxy & hard minimum-tissue clearance floor.
2. Core fur-card / shell generator & FurLibrary.platform_budget() enforcement.
3. CLI intake compiler (scripts/ingest_models_pack.py) & compiled library/intake/ packs.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

APP_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = APP_ROOT.parent
LIBRARY_ROOT = APP_ROOT / "library"
INTAKE_ROOT = LIBRARY_ROOT / "intake"
PRESETS_ROOT = LIBRARY_ROOT / "presets"
INGEST_SCRIPT = APP_ROOT / "scripts" / "ingest_models_pack.py"

from core.anatomy import AnatomyLibrary, validate_part_manifest
from core.build import Library, build_character, evaluate_character
from core.character import Character
from core.fur_cards import generate_fur_cards, resolve_fur_budget
from core.geometry import (
    DEFAULT_FIELD_ORDER,
    build_parametric_bone_cage,
    compose_body_fields,
    compute_vertex_normals,
    count_flips,
    enforce_bone_cage_clearance,
    export_positions,
    face_normals_and_degeneracy,
    signed_distance_to_bone_cage,
)


def _load_ingest_module():
    spec = importlib.util.spec_from_file_location("_test_ingest_models_pack", INGEST_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _parse_glb_json(glb_path: Path) -> dict:
    raw = glb_path.read_bytes()
    magic, _ver, _total = struct.unpack_from("<III", raw, 0)
    assert magic == 0x46546C67
    json_len, json_type = struct.unpack_from("<II", raw, 12)
    assert json_type == 0x4E4F534A
    return json.loads(raw[20 : 20 + json_len].decode("utf-8"))


@pytest.fixture(scope="module")
def library() -> Library:
    return Library.load()


# ---------------------------------------------------------------------------
# 1. Stage 0 bone_cage & hard minimum-tissue clearance floor
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("base_id", ["makehuman_hm08", "makehuman_hm08_masculine"])
def test_bone_cage_derives_skeletal_proxies_and_enforces_clearance(library: Library, base_id: str) -> None:
    base = library.bases.load(base_id)
    cage = build_parametric_bone_cage(base)
    names = {p.name for p in cage.primitives}
    assert "ribcage" in names
    assert "pelvis" in names
    assert any(n.startswith("spine_") for n in names)
    assert any(n.startswith("femur_") for n in names)
    assert any(n.startswith("humerus_") for n in names)

    # Rest mesh must have zero bone-cage penetrations
    sd_rest = signed_distance_to_bone_cage(base.positions[: base.body_end], cage)
    assert int((sd_rest < 0.0).sum()) == 0

    # Synthetic inward push on the torso (ribcage/pelvis) must be clamped outward
    # along surface normals with zero remaining penetration and zero fold flips.
    from core.geometry import _outward_frame1_vertex_normals, repair_inc

    inward_nrm = -_outward_frame1_vertex_normals(
        base.positions, base.triangles, face_mask=base.body_face_mask
    )
    deep_inward = np.zeros_like(base.positions)
    torso_m = np.asarray(base.torso_mask, dtype=bool)
    deep_inward[torso_m] = 0.030 * inward_nrm[torso_m]

    clamped_inc, n_clamped = enforce_bone_cage_clearance(
        base.positions,
        np.zeros_like(base.positions),
        deep_inward,
        base.triangles,
        cage,
        body_end=base.body_end,
        body_face_mask=base.body_face_mask,
    )
    assert n_clamped > 0
    cand = base.positions + clamped_inc
    sd_after = signed_distance_to_bone_cage(cand[: base.body_end], cage)
    assert int((sd_after < -1e-6).sum()) == 0

    repaired_inc = repair_inc(
        base.positions,
        np.zeros_like(base.positions),
        clamped_inc,
        base.triangles,
        face_mask=base.body_face_mask,
        edges=base.body_edges,
    )
    final_pos = base.positions + repaired_inc
    flips = count_flips(base.positions, final_pos, base.triangles[base.body_face_mask])
    assert flips == 0
    _, base_degen = face_normals_and_degeneracy(base.positions, base.triangles[base.body_face_mask])
    _, final_degen = face_normals_and_degeneracy(final_pos, base.triangles[base.body_face_mask])
    assert int((final_degen & ~base_degen).sum()) == 0


@pytest.mark.parametrize("base_id", ["makehuman_hm08", "makehuman_hm08_masculine"])
def test_bone_cage_extreme_lean_and_heavy_sliders(library: Library, base_id: str) -> None:
    base = library.bases.load(base_id)
    cage = build_parametric_bone_cage(base)
    extreme_cases = [
        {"body.muscle": -0.5, "body.tissue.level": 0.0, "body.build.chest_width": -0.3},
        {"body.muscle": 1.0, "body.tissue.level": 1.0, "body.belly.protrusion": 1.0},
        {"body.build.muscle": 1.0, "body.tissue.level": 0.0, "body.distribution": -1.0},
    ]
    for sliders in extreme_cases:
        ch = Character(name=f"Extreme {base_id}", base={"body": base_id, "head": "af_head_neutral_v2"}, sliders=sliders)
        _, eff = evaluate_character(ch, library)
        res = compose_body_fields(
            base,
            eff.sliders,
            eff.derived,
            library.sliders,
            WORKSPACE_ROOT,
            field_order=DEFAULT_FIELD_ORDER,
        )
        assert res.stage_order_used[0] == "bone_cage"
        sd = signed_distance_to_bone_cage(res.positions[: base.body_end], cage)
        assert int((sd < -1e-6).sum()) == 0
        flips = count_flips(base.positions, res.positions, base.triangles[base.body_face_mask])
        assert flips == 0


def test_zero_fur_presets_bit_for_bit_regression_and_no_fur_cards(library: Library, tmp_path: Path) -> None:
    zero_fur_presets = [
        p for p in sorted(PRESETS_ROOT.glob("*.afchar.json"))
        if not (Character.load(p).fur or {}).get("profile")
    ]
    assert len(zero_fur_presets) == 4
    legacy_order = ("base", "muscle_field", "tissue_field", "gravity_drape")

    for p in zero_fur_presets:
        ch = Character.load(p)
        _, eff = evaluate_character(ch, library)
        base = library.bases.load(ch.base.get("body", "af_body_neutral_v1"))
        res_new = compose_body_fields(
            base, eff.sliders, eff.derived, library.sliders, WORKSPACE_ROOT,
            field_order=DEFAULT_FIELD_ORDER,
        )
        res_old = compose_body_fields(
            base, eff.sliders, eff.derived, library.sliders, WORKSPACE_ROOT,
            field_order=legacy_order,
        )
        assert res_new.bone_cage_clamped_verts == 0
        assert np.array_equal(res_new.positions, res_old.positions)

        rep = build_character(
            ch, library, out_path=tmp_path / f"{p.stem}.glb",
            allow_study_tier=True, run_qa=False,
        )
        assert rep.fur_report is None
        assert "fur_card" not in rep.material_ids


# ---------------------------------------------------------------------------
# 2. Core fur-card & shell generator + platform budget enforcement
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "platform,tier,expected_tris_cap,expected_dc_cap,expect_shells",
    [
        ("desktop_glb", "LOD0", 48000, 3, True),
        ("webgl_mobile", "high", 24000, 1, False),
        ("webgl_mobile", "low", 12000, 1, False),
        ("second_life", "High", 20000, 1, False),
        ("second_life", "Medium", 10000, 1, False),
        ("second_life", "Low", 5000, 1, False),
        ("second_life", "Lowest", 500, 1, False),
    ],
)
def test_fur_card_platform_budgets_enforced(
    library: Library,
    platform: str,
    tier: str,
    expected_tris_cap: int,
    expected_dc_cap: int,
    expect_shells: bool,
) -> None:
    assert library.fur is not None and library.materials is not None
    budget = resolve_fur_budget(library.fur, platform=platform, tier=tier)
    assert budget.fur_tris_max == expected_tris_cap
    assert budget.draw_calls_max == expected_dc_cap
    assert budget.shells_enabled is expect_shells

    base = library.bases.load("makehuman_hm08")
    pos_yup = export_positions(base.positions).astype(np.float64)
    pos_yup[:, 1] -= float(pos_yup[:, 1].min())
    nrm_yup = compute_vertex_normals(pos_yup, base.triangles)
    res = generate_fur_cards(
        {"profile": "species.wolf.coat"},
        library.fur,
        library.materials,
        base,
        pos_yup,
        nrm_yup,
        base.triangles[base.body_face_mask],
        joints_0=base.skin_joints,
        weights_0=base.skin_weights,
        platform=platform,
        tier=tier,
    )
    assert res is not None
    assert res.total_triangles > 0
    assert res.total_triangles <= expected_tris_cap
    assert res.draw_calls <= expected_dc_cap
    if not expect_shells:
        assert res.shell_layers == 0
        assert res.shell_triangles == 0

    # Verify material contract: MASK 0.45, doubleSided, sheen, anisotropy, no rim_fuzz
    mat = res.material_spec
    assert mat["alphaMode"] == "MASK"
    assert mat["alphaCutoff"] == pytest.approx(0.45)
    assert mat["doubleSided"] is True
    assert "KHR_materials_sheen" in mat["extensions"]
    assert "KHR_materials_anisotropy" in mat["extensions"]
    assert "rim_fuzz" not in mat

    # Verify card geometry attributes: UVs in [0,1], unit TANGENT VEC4, skinning
    card_prim = res.primitives[0]
    assert card_prim["uvs"].min() >= 0.0 and card_prim["uvs"].max() <= 1.0
    tans = card_prim["tangents"]
    assert tans.ndim == 2 and tans.shape[1] == 4
    assert np.allclose(np.linalg.norm(tans[:, :3], axis=1), 1.0, atol=1e-3)
    assert np.allclose(np.abs(tans[:, 3]), 1.0, atol=1e-3)
    assert card_prim["joints_0"].shape == (len(card_prim["positions"]), 4)
    assert card_prim["weights_0"].shape == (len(card_prim["positions"]), 4)


def test_all_eleven_furred_presets_export_valid_glb_fur_cards(library: Library, tmp_path: Path) -> None:
    furred_presets = [
        p for p in sorted(PRESETS_ROOT.glob("*.afchar.json"))
        if (Character.load(p).fur or {}).get("profile")
    ]
    assert len(furred_presets) == 11

    for p in furred_presets:
        ch = Character.load(p)
        out_glb = tmp_path / f"{p.stem}.glb"
        rep = build_character(
            ch, library, out_path=out_glb, allow_study_tier=True, run_qa=True
        )
        assert rep.ok is True, f"{p.stem} failed QA: {rep.qa}"
        assert rep.qa is not None and rep.qa["blocked"] is False
        assert rep.qa["status"]["tangents"] == "ok"
        assert rep.qa["status"]["materials"] == "ok"
        assert rep.qa["status"]["geometry"] == "ok"
        assert rep.qa["status"]["skin"] == "ok"
        assert rep.qa["status"]["contract"] == "ok"
        assert "fur_card" in rep.material_ids
        assert rep.fur_report is not None
        assert rep.fur_report["total_triangles"] <= 48000
        assert rep.fur_report["draw_calls"] <= 3

        gltf = _parse_glb_json(out_glb)
        mesh_by_name = {m["name"]: m for m in gltf["meshes"]}
        assert "FurCards" in mesh_by_name
        fc_prim = mesh_by_name["FurCards"]["primitives"][0]
        attrs = fc_prim["attributes"]
        assert {"POSITION", "NORMAL", "TEXCOORD_0", "TANGENT", "JOINTS_0", "WEIGHTS_0"} <= set(attrs)
        fc_mat = gltf["materials"][fc_prim["material"]]
        assert fc_mat["name"] == "fur_card"
        assert fc_mat["alphaMode"] == "MASK"
        assert fc_mat["alphaCutoff"] == pytest.approx(0.45)
        assert fc_mat["doubleSided"] is True
        assert "KHR_materials_sheen" in fc_mat["extensions"]
        assert "KHR_materials_anisotropy" in fc_mat["extensions"]
        assert "rim_fuzz" not in fc_mat


# ---------------------------------------------------------------------------
# 3. CLI intake compiler & compiled library/intake/ manifests
# ---------------------------------------------------------------------------


def test_chunk_reassembly_and_sha256_tamper_detection(tmp_path: Path) -> None:
    ingest = _load_ingest_module()
    pack_dir = tmp_path / "synthetic_pack"
    pack_dir.mkdir()

    payload = b"ANTHROFORGE_BINARY_PAYLOAD_" * 500
    c0, c1 = payload[:6000], payload[6000:]
    (pack_dir / "scene.bin.chunk000").write_bytes(c0)
    (pack_dir / "scene.bin.chunk001").write_bytes(c1)
    chunks_doc = {
        "original_name": "scene.bin",
        "original_size": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "chunk_size": 6000,
        "chunks": [
            {"name": "scene.bin.chunk000", "size": len(c0), "sha256": hashlib.sha256(c0).hexdigest()},
            {"name": "scene.bin.chunk001", "size": len(c1), "sha256": hashlib.sha256(c1).hexdigest()},
        ],
    }
    cj_path = pack_dir / "scene.bin.CHUNKS.json"
    cj_path.write_text(json.dumps(chunks_doc), encoding="utf-8")

    out_dir = tmp_path / "staged"
    res = ingest.reassemble_chunked_file(cj_path, pack_root=pack_dir, out_dir=out_dir)
    assert res.verified is True
    assert res.reassembled_path is not None
    assert res.reassembled_path.read_bytes() == payload

    # Tamper with chunk001 and ensure SHA-256 verification fails loudly
    (pack_dir / "scene.bin.chunk001").write_bytes(b"X" + c1[1:])
    with pytest.raises(ingest.IntakeError, match="SHA-256 mismatch"):
        ingest.reassemble_chunked_file(cj_path, pack_root=pack_dir, out_dir=out_dir)


def test_ingest_cli_dry_run_audit_writes_no_files(tmp_path: Path, capsys) -> None:
    ingest = _load_ingest_module()
    pack_dir = tmp_path / "mini_skull"
    pack_dir.mkdir()
    (pack_dir / "skull.obj").write_text(
        "v 0 0 0\nv 100 0 0\nv 0 100 0\nv 0 0 100\n"
        "f 1 2 3\nf 1 3 4\nf 1 4 2\nf 2 4 3\n",
        encoding="utf-8",
    )
    (pack_dir / "license.txt").write_text(
        "* title: Mini Skull\n* author: TestArtist\n* license type: CC-BY-4.0\n",
        encoding="utf-8",
    )
    intake_out = tmp_path / "intake_out"
    rc = ingest.main([str(pack_dir), "--intake-root", str(intake_out), "--dry-run", "--json"])
    assert rc == 0
    assert not intake_out.exists()
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 1
    assert rows[0]["original_triangles"] == 4
    assert rows[0]["license"]["license_type"] == "CC-BY-4.0"
    assert rows[0]["unit_normalization"]["detected_units"] == "millimetres"


def test_compiled_intake_packs_validate_with_core_anatomy(library: Library) -> None:
    expected_slugs = {
        "puma_concolor_msbmamm214485",
        "orc_skull",
        "dragon_model_base_zairiza",
        "kfm_g_a001_tiger_parts",
    }
    index_path = INTAKE_ROOT / "INDEX.json"
    assert index_path.is_file()
    index_doc = json.loads(index_path.read_text(encoding="utf-8"))
    assert index_doc["count"] >= 4
    indexed_slugs = {entry["slug"] for entry in index_doc["packs"]}
    assert expected_slugs <= indexed_slugs

    intake_lib = AnatomyLibrary.from_folder(INTAKE_ROOT, require_mesh_files=True)
    for slug in expected_slugs:
        pack_dir = INTAKE_ROOT / slug
        part_path = pack_dir / "part.json"
        manifest_path = pack_dir / "intake_manifest.json"
        glb_path = pack_dir / "lod0.glb"
        assert part_path.is_file() and manifest_path.is_file() and glb_path.is_file()

        part_doc = json.loads(part_path.read_text(encoding="utf-8"))
        errors = validate_part_manifest(part_doc, source=str(part_path), require_mesh_files=True)
        assert errors == []
        assert part_doc["id"] in intake_lib.parts
        assert part_doc["id"] in library.anatomy.parts

        # Verify compact size (< 512 KB) and SHA-256 provenance matches file on disk
        assert glb_path.stat().st_size < 512 * 1024
        disk_sha = hashlib.sha256(glb_path.read_bytes()).hexdigest()
        assert part_doc["provenance"]["lod0_sha256"] == disk_sha

        intake_doc = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert intake_doc["artifacts"]["lod0_sha256"] == disk_sha
        assert intake_doc["compiled_triangles"] > 0
        for cm in intake_doc["chunk_manifests"]:
            assert cm["verified"] is True
