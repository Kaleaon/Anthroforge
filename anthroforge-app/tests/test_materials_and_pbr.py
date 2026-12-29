"""End-to-end tests for base UVs, head v5 UVs/tangents, calibrated PBR
materials, L0-L3 procedural markings, morph-safe UVs, PBR GLB extensions,
anisotropy guardrails, MCP export_run, and QA gauntlet gates."""

from __future__ import annotations

import copy
import io
import json
import struct
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from core.bases import BaseRegistry
from core.build import Library, build_character, evaluate_character, run_qa_gauntlet
from core.character import Character
from core.errors import GeometryError, MaterialRecordError, ValidationError
from core.fur import FurLibrary
from core.geometry import (
    build_gltf_material_spec,
    compute_tangents,
    compute_vertex_normals,
    split_uv_seams,
    write_glb,
)
from core.markings import bake_character_surface_maps, gen_spots, gen_stripes
from core.materials import MaterialRegistry, load_material_record
from mcp import server

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
LIB = APP / "library"
HEAD_V5_GLB = WS / "anthroforge-v2" / "base-head-v5" / "neutral_base_head_v5.glb"
QA_DIR = WS / "anthroforge-v2" / "qa-gauntlet"

if str(QA_DIR) not in sys.path:
    sys.path.insert(0, str(QA_DIR))
import validate_glb  # noqa: E402


@pytest.fixture(scope="module")
def library() -> Library:
    return Library.load(LIB)


# ---------------------------------------------------------------------------
# 1. Base packages: hm08 & hm08_masculine UVs, regions, & >=90% symmetry
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("base_id", ["makehuman_hm08", "makehuman_hm08_masculine"])
def test_hm08_base_packages_carry_single_tile_symmetric_uvs_and_regions(
    base_id: str, library: Library
):
    pkg = library.bases.load(base_id)
    assert pkg.has_uvs is True
    assert pkg.uvs is not None and pkg.uv_triangles is not None
    assert pkg.uvs.shape == (21334, 2)
    assert pkg.uv_triangles.shape == pkg.triangles.shape == (26756, 3)
    assert np.isfinite(pkg.uvs).all()
    assert pkg.uvs.min() >= 0.0 and pkg.uvs.max() <= 1.0

    # Canonical 16-region masks
    assert len(pkg.region_names) == 16
    assert pkg.vertex_regions is not None
    assert pkg.vertex_regions.shape == (13380, 16)
    for reg in ("head.face", "torso.front", "torso.back", "arms", "legs", "hands", "feet"):
        m = pkg.region_vertex_mask(reg)
        assert m.any(), f"{base_id}: empty region {reg}"
    torso_any = pkg.region_vertex_mask("torso.*")
    assert int(torso_any.sum()) >= int(pkg.region_vertex_mask("torso.front").sum())

    # Shared-texel mirror symmetry >= 90% gate (UV.md U3)
    assert pkg.mirror_partners is not None
    vuv: dict[int, np.ndarray] = {}
    for tri_v, tri_uv in zip(pkg.triangles, pkg.uv_triangles):
        for vi, uvi in zip(tri_v, tri_uv):
            vi_i = int(vi)
            if vi_i not in vuv:
                vuv[vi_i] = pkg.uvs[int(uvi)]
    good = sum(
        1
        for vi, uv_i in vuv.items()
        if int(pkg.mirror_partners[vi]) in vuv
        and np.abs(uv_i - vuv[int(pkg.mirror_partners[vi])]).max() < 0.02
    )
    pct = 100.0 * good / len(vuv)
    assert pct >= 90.0, f"{base_id}: shared-texel symmetry {pct:.2f}% < 90%"


# ---------------------------------------------------------------------------
# 2. neutral_base_head_v5.glb: all 21 meshes have TEXCOORD_0, TANGENT, materials
# ---------------------------------------------------------------------------


def test_head_v5_all_21_meshes_have_uvs_tangents_materials_and_symmetry():
    rep = validate_glb.validate(str(HEAD_V5_GLB))
    assert rep["parses"] is True
    assert rep["meshes"] == 24  # 21 surface/part meshes + Skull/Muscles/SkullMandible anatomy layers
    assert rep["primitives"] == 24
    assert rep["nan_vertices"] == 0
    assert rep["degenerate_triangles"] == 0
    assert rep["status"]["uvs"] == "ok"
    assert rep["status"]["tangents"] == "ok"
    assert rep["status"]["materials"] == "ok"

    gltf, binbuf = validate_glb.parse_glb(str(HEAD_V5_GLB))
    mesh_by_name = {m["name"]: m for m in gltf["meshes"]}
    required_primary = (
        "TissueHead_v5",
        "Jaw_v5",
        "Ear_L",
        "Ear_R",
        "TeethUpper",
        "TeethLower",
    )
    for mname in required_primary:
        assert mname in mesh_by_name, f"missing mesh {mname}"
        prim = mesh_by_name[mname]["primitives"][0]
        attrs = prim["attributes"]
        assert "TEXCOORD_0" in attrs
        assert "TANGENT" in attrs
        assert prim.get("material") is not None

        uv = validate_glb.read_accessor(gltf, binbuf, attrs["TEXCOORD_0"])
        tan = validate_glb.read_accessor(gltf, binbuf, attrs["TANGENT"])
        nrm = validate_glb.read_accessor(gltf, binbuf, attrs["NORMAL"])
        assert uv.min() >= -1e-4 and uv.max() <= 1.0001
        assert np.allclose(np.linalg.norm(tan[:, :3], axis=1), 1.0, atol=1e-2)
        assert np.allclose(np.abs(tan[:, 3]), 1.0, atol=1e-3)
        # Orthonormal to normal
        dots = np.abs(np.einsum("ij,ij->i", nrm, tan[:, :3]))
        assert float(np.percentile(dots, 99)) < 0.05

    # Ear_L <-> Ear_R spatial sagittal mirror partner check (UV.md U3 >= 90%)
    ear_l_prim = mesh_by_name["Ear_L"]["primitives"][0]
    ear_r_prim = mesh_by_name["Ear_R"]["primitives"][0]
    ear_l_pos = validate_glb.read_accessor(gltf, binbuf, ear_l_prim["attributes"]["POSITION"])
    ear_r_pos = validate_glb.read_accessor(gltf, binbuf, ear_r_prim["attributes"]["POSITION"])
    ear_l_uv = validate_glb.read_accessor(gltf, binbuf, ear_l_prim["attributes"]["TEXCOORD_0"])
    ear_r_uv = validate_glb.read_accessor(gltf, binbuf, ear_r_prim["attributes"]["TEXCOORD_0"])
    assert ear_l_uv.shape == ear_r_uv.shape
    ear_r_mir = ear_r_pos.copy()
    ear_r_mir[:, 0] *= -1.0
    dists = np.linalg.norm(ear_l_pos[:, None, :] - ear_r_mir[None, :, :], axis=-1)
    partners = dists.argmin(axis=1)
    ear_sym_pct = 100.0 * float((np.abs(ear_l_uv - ear_r_uv[partners]).max(axis=1) < 0.02).mean())
    assert ear_sym_pct >= 90.0


# ---------------------------------------------------------------------------
# 3. Calibrated MaterialRegistry & Character validation
# ---------------------------------------------------------------------------


def test_material_registry_ships_all_9_calibrated_records(library: Library):
    assert library.materials is not None
    expected = [
        "claw_keratin",
        "eye",
        "fur_card",
        "nose_leather",
        "scar_tissue",
        "skin_furred_base",
        "skin_smooth",
        "teeth_enamel",
        "tongue_mouth",
    ]
    assert library.materials.ids() == expected
    fur_card = library.materials.get("fur_card")
    assert fur_card.alpha_mode() == "MASK"
    assert fur_card.alpha_cutoff() == pytest.approx(0.45)
    assert fur_card.double_sided() is True
    assert fur_card.sheen_weight() == pytest.approx(0.6)
    assert fur_card.anisotropy_strength() == pytest.approx(0.55)

    furred = library.materials.get("skin_furred_base")
    assert furred.sheen_weight() == pytest.approx(0.6)
    assert furred.anisotropy_strength() == pytest.approx(0.3)

    eye = library.materials.get("eye")
    assert eye.is_composite is True
    assert eye.coat_weight() == pytest.approx(0.6)
    assert eye.transmission_weight() == pytest.approx(0.0)
    assert eye.cornea_transmission_weight() == pytest.approx(1.0)
    assert eye.ior() == pytest.approx(1.376)


def test_material_and_fur_validation_catches_invalid_records(tmp_path: Path, library: Library):
    assert library.materials is not None and library.fur is not None

    # Reject non-zero metallic in library record
    bad_mat = json.loads((LIB / "materials" / "skin_smooth.json").read_text(encoding="utf-8"))
    bad_mat["pbr"]["metallic"] = 0.25
    bad_file = tmp_path / "skin_smooth.json"
    bad_file.write_text(json.dumps(bad_mat), encoding="utf-8")
    with pytest.raises(MaterialRecordError, match="metallic"):
        load_material_record(bad_file)

    # Reject unknown material id, tongue coat 0, bad layer stack order, and unknown fur profile
    bad_char = Character(
        name="Bad",
        fur={"profile": "species.dragon.coat"},
        materials={
            "skin": {"material": "nope_skin", "base": "not-a-hex"},
            "slots": {"mouth": {"material": "tongue_mouth", "coat_weight": 0.0}},
            "layers": [
                {"id": "w1", "stack": "wear", "kind": "preset", "preset": "wear.mud"},
                {"id": "m1", "stack": "markings", "kind": "preset", "preset": "marking.badger.eye_stripe"},
            ],
        },
    )
    rep, _ = evaluate_character(bad_char, library)
    assert not rep.ok
    joined = "\n".join(rep.errors)
    assert "nope_skin" in joined
    assert "coat 0" in joined
    assert "stack order violation" in joined
    assert "species.dragon.coat" in joined
    with pytest.raises(ValidationError):
        rep.raise_if_errors()


# ---------------------------------------------------------------------------
# 4. Procedural markings & morph-safe stripes/scars under extreme sliders
# ---------------------------------------------------------------------------


def test_procedural_generators_and_morph_safe_stripes_and_scars(
    tmp_path: Path, library: Library
):
    assert library.materials is not None
    s_mask = gen_stripes({"seed": 7, "count": 24, "branch_prob": 0.5}, size=256)
    r_mask = gen_spots({"seed": 7, "cols": 6}, size=256, rosettes=True)
    p_mask = gen_spots({"seed": 7, "cols": 6}, size=256, rosettes=False)
    for arr in (s_mask, r_mask, p_mask):
        assert arr.shape == (256, 256)
        assert 0.0 <= float(arr.min()) and float(arr.max()) <= 1.0
        assert float(arr.mean()) > 0.01

    tiger_materials = {
        "skin": {"material": "skin_furred_base", "base": "#C97A2B", "sheen_tint": "#F2C98A"},
        "layers": [
            {
                "id": "dorsal_stripes",
                "stack": "markings",
                "kind": "generator",
                "regions": ["torso.front", "torso.back", "arms", "legs"],
                "generator": {
                    "kind": "stripes",
                    "params": {"seed": 11, "count": 36, "colour": "#1B140E"},
                },
                "opacity": 0.92,
                "mirror": True,
            },
            {
                "id": "shoulder_scar",
                "stack": "decals",
                "kind": "decal",
                "material": "scar_tissue",
                "mirror": True,
                "decal": {
                    "texture": "decal.claw_scar",
                    "anchor_region": "torso.front",
                    "uv_transform": {"pos": [0.44, 0.70], "scale": [0.09, 0.05], "rot_deg": -28.0},
                },
                "opacity": 0.95,
            },
        ],
    }

    neutral_char = Character(name="Neutral Tiger", materials=copy.deepcopy(tiger_materials))
    deformed_char = Character(
        name="Extreme Belly+Muscle Tiger",
        sliders={"body.belly.protrusion": 0.85, "body.build.muscle": 1.0},
        materials=copy.deepcopy(tiger_materials),
    )

    rep_n = build_character(neutral_char, library, out_path=tmp_path / "neutral_tiger.glb", texture_size=256)
    rep_d = build_character(
        deformed_char,
        library,
        out_path=tmp_path / "deformed_tiger.glb",
        allow_study_tier=True,
        texture_size=256,
    )
    assert rep_n.ok
    assert rep_n.flips_body == 0 and rep_d.flips_body == 0
    assert rep_n.qa["blocked"] is False and rep_d.qa["blocked"] is False

    gltf_n, bin_n = validate_glb.parse_glb(rep_n.glb_path)
    gltf_d, bin_d = validate_glb.parse_glb(rep_d.glb_path)

    pos_n = validate_glb.read_accessor(gltf_n, bin_n, gltf_n["meshes"][0]["primitives"][0]["attributes"]["POSITION"])
    pos_d = validate_glb.read_accessor(gltf_d, bin_d, gltf_d["meshes"][0]["primitives"][0]["attributes"]["POSITION"])
    uv_n = validate_glb.read_accessor(gltf_n, bin_n, gltf_n["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"])
    uv_d = validate_glb.read_accessor(gltf_d, bin_d, gltf_d["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"])

    # Extreme belly+muscle morph moves body surface > 9 cm while TEXCOORD_0 stays bit-identical!
    assert float(np.linalg.norm(pos_d - pos_n, axis=1).max()) > 0.09
    assert np.array_equal(uv_n, uv_d)

    # Verify embedded PNG decodes cleanly with Pillow and carries non-uniform stripe/scar pixels
    bv0 = gltf_d["bufferViews"][gltf_d["images"][0]["bufferView"]]
    assert "target" not in bv0  # glTF 2.0 spec: image bufferViews never set target
    png_bytes = bin_d[bv0["byteOffset"] : bv0["byteOffset"] + bv0["byteLength"]]
    img = Image.open(io.BytesIO(png_bytes))
    assert img.size == (256, 256)
    arr = np.asarray(img)
    assert arr.std() > 8.0


# ---------------------------------------------------------------------------
# 5. Seam split, tangents, anisotropy stripping guardrail, & QA rejection
# ---------------------------------------------------------------------------


def test_udim_rejected_and_anisotropy_guardrail_enforced(tmp_path: Path, library: Library):
    assert library.materials is not None
    pos = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    tris = np.array([[0, 1, 2]], dtype=np.int32)
    udim_uv = np.array([[0.0, 0.0], [1.5, 0.0], [0.0, 1.0]], dtype=np.float64)
    with pytest.raises(GeometryError, match="UDIM"):
        split_uv_seams(pos, tris, udim_uv, tris)

    valid_uv = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float64)
    w_pos, w_nrm, w_uv, w_tris = split_uv_seams(pos, tris, valid_uv, tris)
    tan = compute_tangents(w_pos, w_nrm, w_uv, w_tris)
    assert tan.shape == (3, 4)
    assert np.allclose(np.linalg.norm(tan[:, :3], axis=1), 1.0)
    assert np.allclose(np.abs(tan[:, 3]), 1.0)

    # Guardrail: write_glb strips KHR_materials_anisotropy when primitive lacks TANGENT and normalTexture
    fur_card = library.materials.get("fur_card")
    aniso_spec = build_gltf_material_spec(fur_card, name="fur_card_test")
    assert "KHR_materials_anisotropy" in aniso_spec["extensions"]

    stripped_path = write_glb(
        tmp_path / "stripped.glb",
        pos,
        tris,
        uvs=valid_uv,
        materials=[aniso_spec],
        compute_missing_tangents=False,
    )
    gltf_s, _ = validate_glb.parse_glb(str(stripped_path))
    assert "TANGENT" not in gltf_s["meshes"][0]["primitives"][0]["attributes"]
    assert "KHR_materials_anisotropy" not in (gltf_s["materials"][0].get("extensions") or {})
    assert "KHR_materials_anisotropy" not in gltf_s.get("extensionsUsed", [])
    qa_s = run_qa_gauntlet(stripped_path)
    assert qa_s is not None and qa_s["blocked"] is False

    # QA rejection gate: manually inject KHR_materials_anisotropy onto a tangentless primitive -> MUST FAIL!
    gltf_bad = copy.deepcopy(gltf_s)
    gltf_bad["materials"][0].setdefault("extensions", {})["KHR_materials_anisotropy"] = {
        "anisotropyStrength": 0.55,
        "anisotropyRotation": 0.0,
    }
    gltf_bad["extensionsUsed"] = sorted(
        set(gltf_bad.get("extensionsUsed", [])) | {"KHR_materials_anisotropy"}
    )
    _, bin_s = validate_glb.parse_glb(str(stripped_path))
    raw_j = json.dumps(gltf_bad, separators=(",", ":")).encode("utf-8")
    raw_j += b" " * (-len(raw_j) % 4)
    bad_path = tmp_path / "unstripped_aniso.glb"
    bad_path.write_bytes(
        struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(raw_j) + 8 + len(bin_s))
        + struct.pack("<I4s", len(raw_j), b"JSON")
        + raw_j
        + struct.pack("<I4s", len(bin_s), b"BIN\x00")
        + bin_s
    )
    qa_bad = run_qa_gauntlet(bad_path)
    assert qa_bad is not None
    assert qa_bad["status"]["materials"] == "fail"
    assert qa_bad["blocked"] is True


# ---------------------------------------------------------------------------
# 6. MCP export_run & all 15 presets pass full PBR QA gauntlet
# ---------------------------------------------------------------------------


def test_mcp_export_run_produces_textured_pbr_glb_for_brand_and_sen(tmp_path: Path):
    out_glb = tmp_path / "brand_mcp.glb"
    res = server.call_tool(
        "export_run",
        {
            "path": str(LIB / "presets" / "brand.afchar.json"),
            "out": str(out_glb),
            "allow_study_tier": True,
        },
    )
    assert res["ok"] is True
    assert res["flips_body"] == 0
    assert res["flips_all"] == 0
    assert "skin_furred_base" in res["material_ids"]
    assert "badger_facial_eye_stripes" in res["marking_layers"]
    assert res["embedded_textures"] >= 3
    assert res["qa"]["blocked"] is False
    assert res["qa"]["status"]["uvs"] == "ok"
    assert res["qa"]["status"]["tangents"] == "ok"
    assert res["qa"]["status"]["materials"] == "ok"
    assert res["qa"]["status"]["textures"] == "ok"
    assert res["qa"]["textures"]["external"] == 0
    assert res["qa"]["textures"]["embedded"] >= 3
    exts = set(res["qa"]["extensions_used"])
    assert {"KHR_materials_sheen", "KHR_materials_anisotropy"} <= exts

    sen_glb = tmp_path / "sen_mcp.glb"
    res_sen = server.call_tool(
        "export_run",
        {
            "path": str(LIB / "presets" / "sen.afchar.json"),
            "out": str(sen_glb),
            "allow_study_tier": True,
        },
    )
    assert res_sen["ok"] is True
    assert res_sen["flips_body"] == 0
    assert res_sen["flips_all"] == 0
    assert res_sen["qa"]["blocked"] is False


@pytest.mark.parametrize(
    "preset_path",
    sorted((LIB / "presets").glob("*.afchar.json")),
    ids=lambda p: p.stem,
)
def test_all_15_presets_build_and_pass_qa_gauntlet(
    preset_path: Path, tmp_path: Path, library: Library
):
    char = Character.load(preset_path)
    out_glb = tmp_path / f"{preset_path.stem}.glb"
    rep = build_character(
        char,
        library,
        out_path=out_glb,
        allow_study_tier=True,
        run_qa=True,
        texture_size=256,
    )
    assert rep.flips_body == 0
    assert rep.nonfinite_vertices == 0
    assert rep.qa is not None
    assert rep.qa["blocked"] is False, f"{preset_path.stem} blocked: {rep.qa}"
    assert rep.qa["nan_vertices"] == 0
    assert rep.qa["textures"]["external"] == 0
    assert rep.qa["textures"]["embedded"] >= 3
    assert rep.qa["status"]["uvs"] == "ok"
    assert rep.qa["status"]["tangents"] == "ok"
    assert rep.qa["status"]["materials"] == "ok"
    assert rep.qa["status"]["textures"] == "ok"


def test_hm08_export_has_outward_normals_ccw_winding_and_anterior_markings(
    tmp_path: Path, library: Library
):
    """Frame-1 (x, z_obj, y_obj) bases must export outward CCW triangles (+Y at navel)
    and composite ventral markings (e.g. Sen's chest crescent) onto the anterior chest."""
    sen = Character.load(LIB / "presets" / "sen.afchar.json")
    out_glb = tmp_path / "sen_outward.glb"
    rep_sen = build_character(
        sen,
        library,
        out_path=out_glb,
        allow_study_tier=True,
        run_qa=False,
        texture_size=256,
    )

    raw = out_glb.read_bytes()
    json_len = struct.unpack_from("<I", raw, 12)[0]
    gltf = json.loads(raw[20 : 20 + json_len])
    bin_off = 20 + json_len + 8
    bin_blob = raw[bin_off:]

    def read_f32(acc_idx: int, cols: int) -> np.ndarray:
        acc = gltf["accessors"][acc_idx]
        bv = gltf["bufferViews"][acc["bufferView"]]
        off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        return np.frombuffer(
            bin_blob, dtype="<f4", count=acc["count"] * cols, offset=off
        ).reshape(acc["count"], cols)

    def read_indices(acc_idx: int) -> np.ndarray:
        acc = gltf["accessors"][acc_idx]
        bv = gltf["bufferViews"][acc["bufferView"]]
        off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        dt = {5121: "<u1", 5123: "<u2", 5125: "<u4"}[acc["componentType"]]
        return np.frombuffer(bin_blob, dtype=dt, count=acc["count"], offset=off).astype(np.int64)

    body_prim = gltf["meshes"][0]["primitives"][0]
    pos = read_f32(body_prim["attributes"]["POSITION"], 3)
    nrm = read_f32(body_prim["attributes"]["NORMAL"], 3)
    uv = read_f32(body_prim["attributes"]["TEXCOORD_0"], 2)
    tris = read_indices(body_prim["indices"]).reshape(-1, 3)

    # 1. Exported body triangles are wound CCW outward from centroid
    tri_pos = pos[tris]
    fn = np.cross(tri_pos[:, 1] - tri_pos[:, 0], tri_pos[:, 2] - tri_pos[:, 0])
    outward_dot = np.einsum("ij,ij->i", tri_pos.mean(axis=1) - pos.mean(axis=0), fn).sum()
    assert outward_dot > 0.0
    # Normalize grounded, export_scale-scaled positions back to full character height fraction
    y_min = float(pos[:, 1].min())
    all_y_max = max(
        float(read_f32(p["attributes"]["POSITION"], 3)[:, 1].max())
        for m in gltf["meshes"]
        for p in m["primitives"]
        if "POSITION" in p.get("attributes", {})
    )
    y_span = all_y_max - y_min
    assert y_min == pytest.approx(0.0, abs=1e-3)
    h_frac = (pos[:, 1] - y_min) / y_span
    scale = float(sen.species_preset.get("export_scale", 1.0))
    # Anterior belly near navel in glTF Y-up Z-forward space points +Z forward
    anterior_belly = (
        (np.abs(pos[:, 0]) < 0.03 * scale)
        & (pos[:, 2] > 0.12 * scale)
        & (h_frac > 0.60)
        & (h_frac < 0.70)
    )
    assert np.any(anterior_belly)
    assert float(nrm[anterior_belly, 2].mean()) > 0.7

    # 2. Sen's moon-bear chest crescent brightens the anterior pectoral chest (+Z), NOT the dorsal back (-Z)
    bv_img = gltf["bufferViews"][gltf["images"][0]["bufferView"]]
    img_bytes = bin_blob[bv_img.get("byteOffset", 0) : bv_img.get("byteOffset", 0) + bv_img["byteLength"]]
    tex = np.asarray(Image.open(io.BytesIO(img_bytes)).convert("RGB"), dtype=np.float32) / 255.0
    h, w, _ = tex.shape

    ant_pec = (
        (np.abs(pos[:, 0]) < 0.09 * scale)
        & (pos[:, 2] > 0.06 * scale)
        & (h_frac > 0.72)
        & (h_frac < 0.78)
    )
    dor_back = (
        (np.abs(pos[:, 0]) < 0.09 * scale)
        & (pos[:, 2] < -0.06 * scale)
        & (h_frac > 0.72)
        & (h_frac < 0.78)
    )
    assert np.any(ant_pec) and np.any(dor_back)

    def sample_luma(mask: np.ndarray) -> float:
        px = np.clip((uv[mask, 0] * (w - 1)).astype(int), 0, w - 1)
        py = np.clip((uv[mask, 1] * (h - 1)).astype(int), 0, h - 1)
        return float(tex[py, px].mean())

    assert sample_luma(ant_pec) > sample_luma(dor_back) + 0.15


# ---------------------------------------------------------------------------
# 7. Markings baker optimization & LRU cache unit tests
# ---------------------------------------------------------------------------


def test_region_mask_2d_memoizes_and_returns_readonly_arrays(
    library: Library, monkeypatch: pytest.MonkeyPatch
):
    from PIL import ImageFilter

    import core.markings as markings

    base = library.bases.load("makehuman_hm08")
    markings._ATLAS_CACHE.clear()
    atlas = markings.get_uv_atlas(base, size=256)

    blur_calls = 0
    orig_blur = ImageFilter.GaussianBlur

    def counting_blur(*args, **kwargs):
        nonlocal blur_calls
        blur_calls += 1
        return orig_blur(*args, **kwargs)

    monkeypatch.setattr(ImageFilter, "GaussianBlur", counting_blur)

    # First call for ("arms", "torso.front") computes and blurs once
    m1 = atlas.region_mask_2d(["torso.front", "arms"])
    assert blur_calls == 1
    assert m1.flags.writeable is False
    with pytest.raises(ValueError):
        m1[0, 0] = 0.5

    # Equivalent normalized inputs hit cache with zero additional GaussianBlur calls
    m2 = atlas.region_mask_2d(["arms", "torso.front", "arms"])
    assert blur_calls == 1
    assert m2 is m1

    # "all" and None share the same normalized "all" key
    m_all_1 = atlas.region_mask_2d(None)
    assert blur_calls == 2
    assert m_all_1.flags.writeable is False
    m_all_2 = atlas.region_mask_2d(["all"])
    assert blur_calls == 2
    assert m_all_2 is m_all_1

    # Wildcard resolving to same indices as explicit list shares cache key
    torso_cols = [nm for nm in atlas.region_names if nm.startswith("torso.")]
    m_wild = atlas.region_mask_2d(["torso.*"])
    assert blur_calls == 3
    m_explicit = atlas.region_mask_2d(list(reversed(torso_cols)))
    assert blur_calls == 3
    assert m_explicit is m_wild


def test_decal_layer_calls_region_mask_2d_once(library: Library, monkeypatch: pytest.MonkeyPatch):
    import core.markings as markings

    base = library.bases.load("makehuman_hm08")
    markings._ATLAS_CACHE.clear()
    markings._SURFACE_CACHE.clear()
    atlas = markings.get_uv_atlas(base, size=256)

    calls: list[list[str] | None] = []
    orig_rm = atlas.region_mask_2d

    def spy_region_mask_2d(regions: list[str] | None):
        calls.append(regions)
        return orig_rm(regions)

    monkeypatch.setattr(atlas, "region_mask_2d", spy_region_mask_2d)

    mats = {
        "skin": {"material": "skin_smooth", "base": "#C97A2B"},
        "layers": [
            {
                "id": "shoulder_scar",
                "stack": "decals",
                "kind": "decal",
                "material": "scar_tissue",
                "mirror": False,
                "decal": {
                    "texture": "decal.claw_scar",
                    "anchor_region": "torso.front",
                    "uv_transform": {"pos": [0.44, 0.70], "scale": [0.09, 0.05], "rot_deg": -28.0},
                },
                "opacity": 0.95,
            }
        ],
    }
    assert library.materials is not None
    bake_character_surface_maps(base, mats, {}, library.materials, library.fur, size=256)
    assert calls == [["torso.front"]]


def test_markings_lru_caches_are_bounded_and_evict_lru(library: Library):
    from collections import OrderedDict

    import core.markings as markings

    assert isinstance(markings._ATLAS_CACHE, OrderedDict)
    assert isinstance(markings._EYE_CACHE, OrderedDict)
    assert isinstance(markings._SURFACE_CACHE, OrderedDict)
    assert isinstance(markings._NORMAL_CACHE, OrderedDict)
    assert library.materials is not None

    base = library.bases.load("makehuman_hm08")
    markings._SURFACE_CACHE.clear()
    markings._EYE_CACHE.clear()

    def make_mats(idx: int) -> dict:
        return {"skin": {"material": "skin_smooth", "base": f"#{idx:02X}6633"}}

    # Insert 26 distinct base-color edits (> _SURFACE_CACHE_MAX)
    first_key = None
    second_key = None
    for i in range(26):
        mats = make_mats(i)
        bake_character_surface_maps(base, mats, {}, library.materials, library.fur, size=128)
        if i == 0:
            first_key = next(iter(markings._SURFACE_CACHE.keys()))
        elif i == 1:
            second_key = list(markings._SURFACE_CACHE.keys())[-1]
        elif i == 2:
            # Touch entry 0 so entry 1 becomes least-recently-used before eviction starts
            bake_character_surface_maps(base, make_mats(0), {}, library.materials, library.fur, size=128)

        assert len(markings._SURFACE_CACHE) <= markings._SURFACE_CACHE_MAX

    assert first_key is not None and second_key is not None
    # Both early entries were evicted after 26 > _SURFACE_CACHE_MAX unique edits,
    # and cache stays strictly capped.
    assert len(markings._SURFACE_CACHE) == markings._SURFACE_CACHE_MAX
    assert second_key not in markings._SURFACE_CACHE

    # Explicit LRU promotion check at exact cap boundary
    markings._SURFACE_CACHE.clear()
    cap = markings._SURFACE_CACHE_MAX
    for i in range(cap):
        bake_character_surface_maps(base, make_mats(i), {}, library.materials, library.fur, size=128)
    keys_before = list(markings._SURFACE_CACHE.keys())
    # Access oldest entry (index 0) -> promotes it to MRU, so index 1 becomes LRU
    bake_character_surface_maps(base, make_mats(0), {}, library.materials, library.fur, size=128)
    # Insert one more entry -> must evict index 1, keeping index 0
    bake_character_surface_maps(base, make_mats(cap + 10), {}, library.materials, library.fur, size=128)
    assert len(markings._SURFACE_CACHE) == cap
    assert keys_before[0] in markings._SURFACE_CACHE
    assert keys_before[1] not in markings._SURFACE_CACHE

    # Eye cache cap check
    for i in range(markings._EYE_CACHE_MAX + 5):
        markings.generate_eye_texture_png(iris_hex=f"#{i:02X}8A2D", size=64)
        assert len(markings._EYE_CACHE) <= markings._EYE_CACHE_MAX
    assert len(markings._EYE_CACHE) == markings._EYE_CACHE_MAX


def test_scar_free_normal_map_cache_reused_across_color_edits(
    library: Library, monkeypatch: pytest.MonkeyPatch
):
    import core.markings as markings

    assert library.materials is not None
    base = library.bases.load("makehuman_hm08")
    markings._SURFACE_CACHE.clear()
    markings._NORMAL_CACHE.clear()

    normal_calls = 0
    orig_normal = markings._procedural_normal_rgb

    def counting_normal(*args, **kwargs):
        nonlocal normal_calls
        normal_calls += 1
        return orig_normal(*args, **kwargs)

    monkeypatch.setattr(markings, "_procedural_normal_rgb", counting_normal)

    baked1 = bake_character_surface_maps(
        base,
        {"skin": {"material": "skin_furred_base", "base": "#8F8A7C"}},
        {},
        library.materials,
        library.fur,
        size=128,
    )
    assert normal_calls == 1

    # Different base color without scars -> reuses cached scar-free normal PNG
    baked2 = bake_character_surface_maps(
        base,
        {"skin": {"material": "skin_furred_base", "base": "#334455"}},
        {},
        library.materials,
        library.fur,
        size=128,
    )
    assert normal_calls == 1
    assert baked2.normal_png == baked1.normal_png

    # Adding a scar decal bypasses the scar-free cache and computes scar relief
    baked_scar = bake_character_surface_maps(
        base,
        {
            "skin": {"material": "skin_furred_base", "base": "#334455"},
            "layers": [
                {
                    "id": "scar",
                    "stack": "decals",
                    "kind": "decal",
                    "material": "scar_tissue",
                    "decal": {
                        "texture": "decal.claw_scar",
                        "anchor_region": "torso.front",
                        "uv_transform": {"pos": [0.44, 0.70], "scale": [0.09, 0.05], "rot_deg": -28.0},
                    },
                    "opacity": 0.95,
                }
            ],
        },
        {},
        library.materials,
        library.fur,
        size=128,
    )
    assert normal_calls == 2
    assert baked_scar.normal_png != baked1.normal_png


def test_baked_surface_maps_pixel_equivalence_brand_and_sen(library: Library):
    """Vectorized UVAtlas rasterization and frontier gutter bleed must stay within
    strict visual tolerance of the reference ImageDraw.polygon rasterizer."""
    from PIL import ImageDraw

    import core.markings as markings

    assert library.materials is not None
    base = library.bases.load("makehuman_hm08")
    size = 256

    # Build reference atlas using the original ImageDraw.polygon rasterizer
    fmask = base.face_group_mask("body")
    tris = base.triangles[fmask]
    uv_tris = base.uv_triangles[fmask]
    uv_px = (base.uvs * float(size - 1)).astype(np.float32)
    tri_uv = uv_px[uv_tris]
    id_img = Image.new("RGB", (size, size), (255, 255, 255))
    dr = ImageDraw.Draw(id_img)
    for fi in range(len(tris)):
        p = tri_uv[fi]
        dr.polygon(
            [(float(p[0, 0]), float(p[0, 1])), (float(p[1, 0]), float(p[1, 1])), (float(p[2, 0]), float(p[2, 1]))],
            fill=(fi & 255, (fi >> 8) & 255, (fi >> 16) & 255),
        )
    raw = np.asarray(id_img, dtype=np.int32)
    ref_fidx = raw[..., 0] | (raw[..., 1] << 8) | (raw[..., 2] << 16)
    ref_valid = ref_fidx < len(tris)

    markings._ATLAS_CACHE.clear()
    markings._SURFACE_CACHE.clear()
    new_atlas = markings.get_uv_atlas(base, size=size)

    # UV validity coverage must closely match reference (>97% IoU at 256x256)
    iou = float((ref_valid & new_atlas.valid_mask).sum()) / float((ref_valid | new_atlas.valid_mask).sum())
    assert iou > 0.97

    # Frontier gutter expansion must match 4-pass full-image expansion bit-for-bit on the same valid_mask
    src_y = np.full((size, size), -1, dtype=np.int32)
    src_x = np.full((size, size), -1, dtype=np.int32)
    src_y[new_atlas.valid_ys, new_atlas.valid_xs] = new_atlas.valid_ys
    src_x[new_atlas.valid_ys, new_atlas.valid_xs] = new_atlas.valid_xs
    filled = new_atlas.valid_mask.copy()
    offsets = ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1))
    for _ in range(4):
        cur_filled = filled.copy()
        for dy, dx in offsets:
            y_dst = slice(max(0, dy), size + min(0, dy))
            x_dst = slice(max(0, dx), size + min(0, dx))
            y_src = slice(max(0, -dy), size + min(0, -dy))
            x_src = slice(max(0, -dx), size + min(0, -dx))
            take = (~filled[y_dst, x_dst]) & cur_filled[y_src, x_src]
            if np.any(take):
                src_y[y_dst, x_dst] = np.where(take, src_y[y_src, x_src], src_y[y_dst, x_dst])
                src_x[y_dst, x_dst] = np.where(take, src_x[y_src, x_src], src_x[y_dst, x_dst])
                filled[y_dst, x_dst] |= take
    ref_g_ys, ref_g_xs = np.nonzero(filled & (~new_atlas.valid_mask))
    assert np.array_equal(new_atlas.gutter_ys, ref_g_ys)
    assert np.array_equal(new_atlas.gutter_xs, ref_g_xs)
    assert np.array_equal(new_atlas.gutter_src_ys, src_y[ref_g_ys, ref_g_xs])
    assert np.array_equal(new_atlas.gutter_src_xs, src_x[ref_g_ys, ref_g_xs])

    # Build reference UVAtlas from ref_valid and compare baked PNGs for brand & sen
    v_normals = markings.compute_vertex_normals(
        base.positions, tris, zero_fallback=(0.0, 0.0, 0.0), ensure_outward=True
    )
    ref_ys, ref_xs = np.nonzero(ref_valid)
    f_hit = ref_fidx[ref_ys, ref_xs]
    p0, p1, p2 = tri_uv[f_hit, 0], tri_uv[f_hit, 1], tri_uv[f_hit, 2]
    px = np.stack([ref_xs.astype(np.float32), ref_ys.astype(np.float32)], axis=1)
    v0, v1, v2 = p1 - p0, p2 - p0, px - p0
    d00, d01, d11 = (v0 * v0).sum(axis=1), (v0 * v1).sum(axis=1), (v1 * v1).sum(axis=1)
    d20, d21 = (v2 * v0).sum(axis=1), (v2 * v1).sum(axis=1)
    det = d00 * d11 - d01 * d01
    denom = np.where(np.abs(det) > 1e-8, det, 1.0)
    w1 = np.clip((d11 * d20 - d01 * d21) / denom, 0.0, 1.0)
    w2 = np.clip((d00 * d21 - d01 * d20) / denom, 0.0, 1.0)
    w0 = np.clip(1.0 - w1 - w2, 0.0, 1.0)
    wsum = np.maximum(w0 + w1 + w2, 1e-8)
    w0, w1, w2 = w0 / wsum, w1 / wsum, w2 / wsum
    v_hit = tris[f_hit]
    pos3d = (
        w0[:, None] * base.positions[v_hit[:, 0]]
        + w1[:, None] * base.positions[v_hit[:, 1]]
        + w2[:, None] * base.positions[v_hit[:, 2]]
    ).astype(np.float32)
    nrm3d = (
        w0[:, None] * v_normals[v_hit[:, 0]]
        + w1[:, None] * v_normals[v_hit[:, 1]]
        + w2[:, None] * v_normals[v_hit[:, 2]]
    ).astype(np.float32)
    nlen = np.linalg.norm(nrm3d, axis=1, keepdims=True)
    nrm3d = np.divide(nrm3d, nlen, out=np.zeros_like(nrm3d), where=nlen > 1e-8)
    vr = base.vertex_regions.astype(np.float32)
    reg_w = (
        w0[:, None] * vr[v_hit[:, 0]]
        + w1[:, None] * vr[v_hit[:, 1]]
        + w2[:, None] * vr[v_hit[:, 2]]
    ).astype(np.float32)
    rg_ys, rg_xs, rg_sy, rg_sx = markings._compute_gutter_frontier(ref_valid, ref_ys, ref_xs, steps=4)
    ref_atlas = markings.UVAtlas(
        base_id=base.id,
        size=size,
        valid_mask=ref_valid,
        valid_ys=ref_ys,
        valid_xs=ref_xs,
        pos3d=pos3d,
        nrm3d=nrm3d,
        region_names=base.region_names,
        region_weights=reg_w,
        gutter_ys=rg_ys,
        gutter_xs=rg_xs,
        gutter_src_ys=rg_sy,
        gutter_src_xs=rg_sx,
    )

    for preset_name in ("brand", "sen"):
        ch = Character.load(LIB / "presets" / f"{preset_name}.afchar.json")
        markings._SURFACE_CACHE.clear()
        markings._ATLAS_CACHE[(base.id, size)] = new_atlas
        new_baked = bake_character_surface_maps(
            base, ch.materials, ch.fur, library.materials, library.fur, size=size
        )

        markings._SURFACE_CACHE.clear()
        markings._ATLAS_CACHE[(base.id, size)] = ref_atlas
        ref_baked = bake_character_surface_maps(
            base, ch.materials, ch.fur, library.materials, library.fur, size=size
        )

        # Metallic-roughness and normal maps must be bit-identical
        mr_new = np.asarray(Image.open(io.BytesIO(new_baked.metallic_roughness_png)), dtype=np.int16)
        mr_ref = np.asarray(Image.open(io.BytesIO(ref_baked.metallic_roughness_png)), dtype=np.int16)
        assert int(np.abs(mr_new - mr_ref).max()) == 0

        nrm_new = np.asarray(Image.open(io.BytesIO(new_baked.normal_png)), dtype=np.int16)
        nrm_ref = np.asarray(Image.open(io.BytesIO(ref_baked.normal_png)), dtype=np.int16)
        assert int(np.abs(nrm_new - nrm_ref).max()) == 0

        # Base color must stay within strict visual tolerance (<1.5/255 mean abs diff)
        bc_new = np.asarray(Image.open(io.BytesIO(new_baked.base_color_png)), dtype=np.int16)
        bc_ref = np.asarray(Image.open(io.BytesIO(ref_baked.base_color_png)), dtype=np.int16)
        diff = np.abs(bc_new - bc_ref)
        assert float(diff.mean()) < 1.5, f"{preset_name}: mean base_color diff {diff.mean():.3f} >= 1.5"


