"""Calibrated PBR material library, sRGB-to-linear conversion, and Studio
bundle parity tests."""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from core.errors import MaterialDataError
from core.materials import (
    MARKING_REGIONS,
    STARTER_AVATAR_SLOTS,
    UV_REGION_NAMES,
    MaterialLibrary,
    srgb_hex_to_linear,
    srgb_to_linear_channel,
)

APP = Path(__file__).resolve().parent.parent
REPO = APP.parent


@pytest.fixture(scope="module")
def materials() -> MaterialLibrary:
    return MaterialLibrary(APP / "library" / "materials")


def test_eight_starter_avatar_slots_and_fur_card(materials: MaterialLibrary) -> None:
    assert len(materials.starter_slot_ids()) == 8
    assert set(materials.starter_slot_ids()) == set(STARTER_AVATAR_SLOTS)
    assert materials.material_ids() == sorted([*STARTER_AVATAR_SLOTS, "fur_card"])


def test_biological_pbr_invariants(materials: MaterialLibrary) -> None:
    for mid in materials.material_ids():
        rec = materials.material(mid)
        if rec.get("category") == "composite":
            for layer in rec["layers"]:
                assert layer["pbr"]["metallic"] == 0.0
        else:
            assert rec["pbr"]["metallic"] == 0.0

    teeth = materials.material("teeth_enamel")
    assert teeth["pbr"]["base_color"]["srgb_default"].lower() == "#e9e1cd"
    assert teeth["pbr"]["coat"]["weight"] == pytest.approx(0.15)

    nose = materials.material("nose_leather")
    assert nose["pbr"]["base_color"]["srgb_default"].lower() == "#3a2a26"
    assert nose["pbr"]["coat"]["weight"] == pytest.approx(0.25)

    tongue = materials.material("tongue_mouth")
    assert tongue["pbr"]["base_color"]["srgb_default"].lower() == "#b85c68"

    eye = materials.material("eye")
    roles = {layer["role"]: layer for layer in eye["layers"]}
    assert roles["cornea_shell"]["pbr"]["ior"] == pytest.approx(1.376)
    assert roles["cornea_shell"]["pbr"]["transmission"]["weight"] == pytest.approx(1.0)
    assert roles["cornea_shell"]["pbr"]["roughness"]["default"] == pytest.approx(0.04)

    fur_base = materials.material("skin_furred_base")
    assert fur_base["pbr"]["sheen"]["weight"] > 0.0
    assert fur_base["pbr"]["anisotropy"] == pytest.approx(0.3)
    assert fur_base["gltf"]["KHR_materials_anisotropy"]["anisotropyStrength"] == pytest.approx(0.3)

    fur_card = materials.material("fur_card")
    assert fur_card["pbr"]["alpha"]["mode"] == "MASK"
    assert fur_card["pbr"]["alpha"]["cutoff"] == pytest.approx(0.45)


def test_srgb_to_linear_iec_61966_accuracy() -> None:
    mid = 128.0 / 255.0
    expected = ((mid + 0.055) / 1.055) ** 2.4
    assert srgb_to_linear_channel(mid) == pytest.approx(expected, abs=1e-9)
    assert srgb_to_linear_channel(0.0) == 0.0
    assert srgb_to_linear_channel(1.0) == 1.0
    assert srgb_to_linear_channel(-0.25) == 0.0
    assert srgb_to_linear_channel(1.5) == 1.0
    assert srgb_to_linear_channel(0.04) == pytest.approx(0.04 / 12.92, abs=1e-12)

    r, g, b = srgb_hex_to_linear("#808080")
    assert r == pytest.approx(expected, abs=1e-9)
    assert g == pytest.approx(expected, abs=1e-9)
    assert b == pytest.approx(expected, abs=1e-9)

    with pytest.raises(ValueError, match="invalid sRGB hex"):
        srgb_hex_to_linear("808080")


def test_canonical_region_vocabulary_parity() -> None:
    from core.surface_patterns import MARKING_REGIONS as SP_MARKING_REGIONS

    assert len(UV_REGION_NAMES) == 16
    assert MARKING_REGIONS == frozenset(UV_REGION_NAMES)
    assert SP_MARKING_REGIONS is MARKING_REGIONS


def test_validator_rejects_nonzero_organic_metallic_and_bad_cornea_ior(tmp_path: Path) -> None:
    src = json.loads((APP / "library" / "materials" / "materials.json").read_text(encoding="utf-8"))

    bad_metal = copy.deepcopy(src)
    for rec in bad_metal["materials"]:
        if rec["id"] == "nose_leather":
            rec["pbr"]["metallic"] = 0.2
    d1 = tmp_path / "bad_metal"
    d1.mkdir()
    (d1 / "materials.json").write_text(json.dumps(bad_metal), encoding="utf-8")
    with pytest.raises(MaterialDataError, match="metallic.*0.0"):
        MaterialLibrary(d1)

    bad_eye = copy.deepcopy(src)
    for rec in bad_eye["materials"]:
        if rec["id"] == "eye":
            for layer in rec["layers"]:
                if layer["role"] == "cornea_shell":
                    layer["pbr"]["ior"] = 1.5
    d2 = tmp_path / "bad_eye"
    d2.mkdir()
    (d2 / "materials.json").write_text(json.dumps(bad_eye), encoding="utf-8")
    with pytest.raises(MaterialDataError, match="1.376"):
        MaterialLibrary(d2)


def test_studio_pbr_bundle_sync_and_no_legacy_phong_or_cosine_fur() -> None:
    lib_js = (APP / "library" / "materials" / "studio_pbr.js").read_text(encoding="utf-8")
    mini_js = (APP / "telegram-miniapp" / "pbr-studio.js").read_text(encoding="utf-8")
    assert lib_js == mini_js, "pbr-studio.js must stay synced with library/materials/studio_pbr.js"

    for src_path in (
        APP / "telegram-miniapp" / "index.html",
        APP / "telegram-miniapp" / "studio-engine.js",
        REPO / "anthroforge-v2" / "anthroforge_3d_pro_v2.html",
    ):
        src = src_path.read_text(encoding="utf-8")
        assert "StandardMaterial" not in src, f"{src_path.name} still references StandardMaterial"
        assert not re.search(
            r"Math\.cos\(\s*theta\s*\*\s*[678]\b", src
        ), f"{src_path.name} still contains cosine-wave fur silhouette hack"


@pytest.mark.skipif(shutil.which("node") is None, reason="node runtime not installed")
def test_node_nullengine_studio_pbr_suite() -> None:
    res = subprocess.run(
        ["node", str(APP / "tests" / "test_studio_pbr_js.mjs")],
        cwd=str(APP),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Node Studio PBR suite failed:\n{res.stdout}\n{res.stderr}"
