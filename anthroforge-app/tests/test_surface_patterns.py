"""Unit tests for procedural surface patterns and calibrated scales/feathers materials."""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pytest

from core import surface_patterns as sp
from core.surface_patterns import (
    FEATHER_KINDS,
    MARKING_KINDS,
    NORMAL_CAPABLE_KINDS,
    PATTERN_KINDS,
    SCALE_KINDS,
    SurfacePatternLayer,
    composite_color,
    composite_roughness,
    composite_stack,
    generate_pattern,
    height_to_normal_gl,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MATERIALS_JSON = REPO_ROOT / "anthroforge-v2" / "materials-lab" / "materials.json"

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


# ---------------------------------------------------------------------------
# Determinism, seed sensitivity, bounds & dimensions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", PATTERN_KINDS)
def test_deterministic_for_same_seed(kind: str):
    a = generate_pattern(kind, seed=1337, size=64)
    b = generate_pattern(kind, seed=1337, size=64)
    assert np.array_equal(a.mask, b.mask)
    if a.height is not None:
        assert b.height is not None
        assert np.array_equal(a.height, b.height)
    if a.normal is not None:
        assert b.normal is not None
        assert np.array_equal(a.normal, b.normal)


@pytest.mark.parametrize("kind", PATTERN_KINDS)
def test_distinct_for_different_seeds(kind: str):
    a = generate_pattern(kind, seed=101, size=64)
    b = generate_pattern(kind, seed=202, size=64)
    assert not np.array_equal(a.mask, b.mask)
    diff = float(np.abs(a.mask - b.mask).mean())
    assert diff > 1e-4, f"{kind}: different seeds produced nearly identical masks ({diff})"


@pytest.mark.parametrize("kind", PATTERN_KINDS)
def test_uv_bounds_and_dimensions(kind: str):
    # Square resolution
    sq = generate_pattern(kind, seed=7, size=64)
    assert sq.size == (64, 64)
    assert sq.mask.shape == (64, 64)
    assert sq.mask.dtype == np.float32
    assert np.all(np.isfinite(sq.mask))
    assert float(sq.mask.min()) >= 0.0
    assert float(sq.mask.max()) <= 1.0
    assert float(sq.mask.std()) > 0.01, f"{kind} produced a flat mask"

    # Non-square (width, height) resolution
    rect = generate_pattern(kind, seed=7, size=(96, 48))
    assert rect.size == (96, 48)
    assert rect.mask.shape == (48, 96)
    if rect.normal is not None:
        assert rect.normal.shape == (48, 96, 3)


def test_invalid_kind_or_size_raises():
    with pytest.raises(ValueError, match="unknown pattern kind"):
        generate_pattern("nonexistent_pattern", seed=1, size=32)
    with pytest.raises(ValueError, match="size"):
        generate_pattern("spots", seed=1, size=1)


# ---------------------------------------------------------------------------
# OpenGL (+Y) tangent-space normal maps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(NORMAL_CAPABLE_KINDS))
def test_opengl_unit_normal_maps(kind: str):
    res = generate_pattern(kind, seed=42, size=96)
    assert res.height is not None
    assert res.normal is not None
    assert res.normal.shape == (96, 96, 3)
    assert res.normal.dtype == np.float32
    assert np.all(np.isfinite(res.normal))

    # Strict +Z hemisphere and unit length
    assert float(res.normal[..., 2].min()) > 0.0
    norms = np.linalg.norm(res.normal, axis=-1)
    assert np.allclose(norms, 1.0, atol=1e-5)

    # Not a flat (0, 0, 1) normal map — real relief is present
    xy_mag = np.hypot(res.normal[..., 0], res.normal[..., 1])
    assert float(xy_mag.max()) > 0.15

    # uint8 encoding keeps blue channel >= 128 (+Z)
    u8 = res.normal_u8()
    assert u8 is not None
    assert u8.shape == (96, 96, 3)
    assert u8.dtype == np.uint8
    assert int(u8[..., 2].min()) >= 128


def test_height_to_normal_gl_axis_signs():
    # Ramp increasing rightward (+X): surface tilts toward -X => nx < 0
    x_ramp = np.broadcast_to(np.linspace(0.0, 1.0, 32, dtype=np.float32)[None, :], (32, 32))
    n_x = height_to_normal_gl(x_ramp, strength=4.0, wrap=False)
    assert float(n_x[16, 16, 0]) < -0.05
    assert abs(float(n_x[16, 16, 1])) < 1e-6
    assert float(n_x[16, 16, 2]) > 0.0

    # Ramp increasing downward (increasing row = -Y in OpenGL UV): surface tilts toward +Y => ny > 0
    y_ramp = np.broadcast_to(np.linspace(0.0, 1.0, 32, dtype=np.float32)[:, None], (32, 32))
    n_y = height_to_normal_gl(y_ramp, strength=4.0, wrap=False)
    assert abs(float(n_y[16, 16, 0])) < 1e-6
    assert float(n_y[16, 16, 1]) > 0.05
    assert float(n_y[16, 16, 2]) > 0.0


# ---------------------------------------------------------------------------
# Mirror symmetry (scalar masks + tangent-space normals)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", PATTERN_KINDS)
def test_mirror_symmetry_even_width(kind: str):
    res = generate_pattern(kind, seed=77, size=64, mirror=True)
    assert res.mirror is True
    assert np.allclose(res.mask, res.mask[:, ::-1], atol=1e-6)
    if res.height is not None:
        assert np.allclose(res.height, res.height[:, ::-1], atol=1e-6)
    if res.normal is not None:
        # Tangent X flips sign across mirror plane; Y and Z remain equal
        assert np.allclose(res.normal[..., 0], -res.normal[:, ::-1, 0], atol=1e-6)
        assert np.allclose(res.normal[..., 1], res.normal[:, ::-1, 1], atol=1e-6)
        assert np.allclose(res.normal[..., 2], res.normal[:, ::-1, 2], atol=1e-6)
        norms = np.linalg.norm(res.normal, axis=-1)
        assert np.allclose(norms, 1.0, atol=1e-5)


def test_mirror_symmetry_odd_width_center_column():
    res = generate_pattern("scales_hex", seed=19, size=(65, 64), mirror=True)
    assert res.normal is not None
    assert np.allclose(res.mask, res.mask[:, ::-1], atol=1e-6)
    assert np.allclose(res.normal[:, 32, 0], 0.0, atol=1e-6)
    assert np.allclose(np.linalg.norm(res.normal, axis=-1), 1.0, atol=1e-5)


# ---------------------------------------------------------------------------
# Compositing, MARKINGS.md layer records, and PNG export
# ---------------------------------------------------------------------------


def test_color_and_roughness_compositing():
    mask = np.array([[0.0, 0.5], [1.0, 0.25]], dtype=np.float32)
    rgb = composite_color("#000000", mask, "#ffffff", opacity=1.0)
    assert rgb.shape == (2, 2, 3)
    assert rgb.dtype == np.uint8
    assert tuple(rgb[0, 0]) == (0, 0, 0)
    assert tuple(rgb[1, 0]) == (255, 255, 255)
    assert 126 <= int(rgb[0, 1, 0]) <= 129

    rough = composite_roughness(0.4, mask, 0.8, opacity=0.5)
    assert rough.shape == (2, 2)
    assert rough.dtype == np.float32
    assert np.isclose(rough[0, 0], 0.4)
    assert np.isclose(rough[1, 0], 0.6)  # 0.4 * 0.5 + 0.8 * 0.5


def test_layer_record_json_roundtrip_and_stack_composite():
    layer = SurfacePatternLayer(
        id="lyr_dragon_scales",
        generator_kind="scales_hex",
        seed=4177,
        params={"cols": 12, "colour": "#4a5d3b", "roughness": 0.44},
        stack="markings",
        regions=["torso.back", "tail"],
        opacity=0.9,
        mirror=True,
    )
    payload = layer.to_dict()
    assert payload["kind"] == "generator"
    assert payload["stack"] == "markings"
    assert payload["generator"]["kind"] == "scales_hex"
    assert payload["generator"]["seed"] == 4177
    assert payload["mirror"] is True

    roundtripped = SurfacePatternLayer.from_dict(json.loads(json.dumps(payload)))
    assert roundtripped.to_dict() == payload

    wear_layer = SurfacePatternLayer(
        id="lyr_dust",
        generator_kind="piebald",
        seed=88,
        params={"coverage": 0.3, "colour": "#8b7765", "roughness": 0.85},
        stack="wear",
        regions=["legs", "feet"],
        opacity=0.4,
    )
    # Pass wear before markings to verify semantic stack ordering sorts them
    albedo, rough, normal = composite_stack(
        "#232a21",
        [wear_layer, layer],
        size=64,
        base_roughness=0.55,
    )
    assert albedo.shape == (64, 64, 3)
    assert albedo.dtype == np.uint8
    assert rough.shape == (64, 64)
    assert float(rough.min()) >= 0.0 and float(rough.max()) <= 1.0
    assert normal is not None
    assert normal.shape == (64, 64, 3)
    assert np.allclose(np.linalg.norm(normal, axis=-1), 1.0, atol=1e-5)


def test_save_pngs_with_and_without_pillow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    res = generate_pattern("feathers_layered", seed=9, size=32)

    # Default path (uses Pillow if installed)
    out_default = res.save_pngs(tmp_path / "default")
    assert set(out_default) == {"mask", "height", "normal"}
    for p in out_default.values():
        assert p.exists()
        assert p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    # Pure-stdlib fallback (simulating CI without Pillow)
    monkeypatch.setattr(sp, "_PILImage", None)
    out_stdlib = res.save_pngs(tmp_path / "stdlib")
    assert set(out_stdlib) == {"mask", "height", "normal"}
    for p in out_stdlib.values():
        assert p.exists()
        assert p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------------
# Calibrated materials.json validation
# ---------------------------------------------------------------------------


def test_materials_json_scales_feathers_and_physical_invariants():
    doc = json.loads(MATERIALS_JSON.read_text(encoding="utf-8"))
    assert doc["format"] == "anthroforge.materials"
    assert doc["format_version"] == 1

    by_id = {m["id"]: m for m in doc["materials"]}
    assert len(by_id) == len(doc["materials"]), "duplicate material ids in materials.json"

    # All 8 original records must remain intact
    expected_existing = {
        "skin_smooth",
        "skin_furred_base",
        "nose_leather",
        "teeth_enamel",
        "claw_keratin",
        "eye",
        "tongue_mouth",
        "scar_tissue",
    }
    assert expected_existing.issubset(by_id.keys())

    # New calibrated records must exist
    for new_id in ("scales_reptile", "scales_ventral", "feathers_plumage"):
        assert new_id in by_id, f"missing material record {new_id!r}"

    # Physical invariants across every material (and composite sub-layers)
    def check_pbr(mat_id: str, pbr: dict):
        assert pbr["metallic"] == 0.0, f"{mat_id}: metallic must be 0.0 for organics"
        assert 1.0 <= pbr["ior"] <= 2.5, f"{mat_id}: implausible IOR {pbr['ior']}"
        r = pbr["roughness"]
        assert 0.0 <= r["low"] <= r["default"] <= r["high"] <= 1.0, f"{mat_id}: bad roughness band"
        bc = pbr.get("base_color", {})
        for key in ("srgb_low", "srgb_default", "srgb_high"):
            if key in bc:
                assert HEX_RE.match(bc[key]), f"{mat_id}: invalid hex {bc[key]!r}"

    for mat_id, mat in by_id.items():
        if "pbr" in mat:
            check_pbr(mat_id, mat["pbr"])
        for layer in mat.get("layers", []):
            check_pbr(f"{mat_id}.{layer['role']}", layer["pbr"])

    # Calibration checks for scales_reptile
    sr = by_id["scales_reptile"]
    assert sr["pbr"]["metallic"] == 0.0
    assert 1.50 <= sr["pbr"]["ior"] <= 1.58
    assert 0.35 <= sr["pbr"]["roughness"]["low"] <= sr["pbr"]["roughness"]["high"] <= 0.55
    assert sr["pbr"]["coat"]["weight"] > 0.0
    assert sr["pbr"]["sheen"]["weight"] > 0.0
    assert sr["normal"]["source"] == "procedural"
    assert sr["normal"]["generator"] in SCALE_KINDS

    # Calibration checks for scales_ventral
    sv = by_id["scales_ventral"]
    assert sv["pbr"]["metallic"] == 0.0
    assert 1.50 <= sv["pbr"]["ior"] <= 1.58
    assert sv["normal"]["source"] == "procedural"
    assert sv["normal"]["generator"] == "ventral_scutes"

    # Calibration checks for feathers_plumage
    fp = by_id["feathers_plumage"]
    assert fp["pbr"]["metallic"] == 0.0
    assert fp["pbr"]["anisotropy"] > 0.0
    assert fp["pbr"]["sheen"]["weight"] >= 0.5
    assert fp["normal"]["source"] == "procedural"
    assert fp["normal"]["generator"] in FEATHER_KINDS

    # All required pattern taxonomy groups are populated
    assert set(SCALE_KINDS) == {"scales_hex", "scales_diamond", "ventral_scutes"}
    assert set(FEATHER_KINDS) == {"feathers_layered"}
    assert set(MARKING_KINDS) == {"stripes", "rosettes", "spots", "piebald", "countershade", "saddle"}


# ---------------------------------------------------------------------------
# Core markings.py + build.py integration (scales & feathers in GLB export)
# ---------------------------------------------------------------------------


def test_build_character_scales_and_feathers_invokes_surface_patterns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import io
    from PIL import Image
    from core import markings as markings_mod
    from core.build import Library, build_character
    from core.character import Character

    calls: list[tuple[str, list[str]]] = []
    orig_composite_stack = markings_mod.composite_stack

    def spy_composite_stack(base_color, layers, **kwargs):
        kinds = [
            lyr.generator_kind if isinstance(lyr, SurfacePatternLayer) else lyr["generator"]["kind"]
            for lyr in layers
        ]
        calls.append((str(base_color), kinds))
        return orig_composite_stack(base_color, layers, **kwargs)

    monkeypatch.setattr(markings_mod, "composite_stack", spy_composite_stack)
    markings_mod._SURFACE_CACHE.clear()

    lib = Library.load(REPO_ROOT / "anthroforge-app" / "library")
    char = Character.from_dict(
        {
            "format": "anthroforge.character",
            "version": 1,
            "id": "test_scales_feathers_wiring",
            "name": "Scaled & Feathered Test",
            "base": {"body": "makehuman_hm08", "head": "af_head_neutral_v2"},
            "sliders": {},
            "materials": {
                "skin": {"material": "skin_smooth", "base": "#4a6b52"},
                "layers": [
                    {
                        "id": "dorsal_hex_scales",
                        "stack": "markings",
                        "kind": "generator",
                        "generator": {
                            "kind": "scales_hex",
                            "seed": 17,
                            "params": {"colour": "#2d4c39", "roughness": 0.32, "scale": 14},
                        },
                        "opacity": 0.9,
                        "mirror": True,
                    },
                    {
                        "id": "shoulder_feathers",
                        "stack": "markings",
                        "kind": "generator",
                        "generator": {
                            "kind": "feathers_layered",
                            "seed": 23,
                            "params": {"colour": "#c28b42", "roughness": 0.45, "rows": 12},
                        },
                        "regions": ["torso.back", "arms"],
                        "opacity": 0.85,
                        "mirror": True,
                    },
                ],
            },
        }
    )

    out_glb = tmp_path / "scaled_feathered.glb"
    res = build_character(
        char,
        lib,
        out_path=out_glb,
        texture_size=128,
        run_qa=False,
    )
    assert out_glb.exists() and out_glb.stat().st_size > 0
    assert Path(res.glb_path) == out_glb

    # Verify core/surface_patterns.py:composite_stack was invoked for both layers
    invoked_kinds = [k for _, ks in calls for k in ks]
    assert "scales_hex" in invoked_kinds
    assert "feathers_layered" in invoked_kinds

    # Verify baked surface maps carry non-flat normal and roughness channels
    markings_mod._SURFACE_CACHE.clear()
    baked = markings_mod.bake_character_surface_maps(
        lib.bases.load("makehuman_hm08"),
        char.materials,
        char.fur,
        lib.materials,
        lib.fur,
        size=128,
    )
    assert "dorsal_hex_scales" in baked.layer_ids
    assert "shoulder_feathers" in baked.layer_ids

    nrm_arr = np.asarray(Image.open(io.BytesIO(baked.normal_png)).convert("RGB"), dtype=np.float32)
    mr_arr = np.asarray(Image.open(io.BytesIO(baked.metallic_roughness_png)).convert("RGB"), dtype=np.float32)
    alb_arr = np.asarray(Image.open(io.BytesIO(baked.base_color_png)).convert("RGB"), dtype=np.float32)

    # Non-flat OpenGL normal map with +Z hemisphere
    assert float(nrm_arr[..., 0].std()) > 5.0, "normal X channel must show real scale/feather relief"
    assert float(nrm_arr[..., 1].std()) > 5.0, "normal Y channel must show real scale/feather relief"
    assert float(nrm_arr[..., 2].min()) >= 127.0, "normal Z channel must stay in +Z hemisphere"

    # Non-flat roughness in G channel, dielectric metallic == 0 in B channel
    assert float(mr_arr[..., 1].std()) > 2.0, "roughness channel must be non-flat"
    assert float(mr_arr[..., 2].max()) == 0.0, "metallic channel must remain 0 for dielectric surfaces"

    # Non-flat albedo
    assert float(alb_arr.std()) > 2.0, "albedo map must reflect composited scale/feather colours"


# ---------------------------------------------------------------------------
# Consolidated generator extensions & cross-module parity
# ---------------------------------------------------------------------------


def test_marking_regions_reexported_from_materials():
    from core import materials

    assert sp.MARKING_REGIONS is materials.MARKING_REGIONS
    assert len(sp.MARKING_REGIONS) == 16


@pytest.mark.parametrize("size,expected_shape", [(64, (64, 64)), ((96, 48), (48, 96))])
def test_horizontal_barring_stripes(
    size: int | tuple[int, int],
    expected_shape: tuple[int, int],
    monkeypatch: pytest.MonkeyPatch,
):
    # Must work without Pillow installed
    monkeypatch.setattr(sp, "_PILImage", None)

    params = {
        "orientation": "horizontal",
        "freq": 18.0,
        "duty": 0.35,
        "warp_amp": 0.12,
        "softness": 0.25,
    }
    a = generate_pattern("stripes", params, seed=71, size=size)
    b = generate_pattern("stripes", params, seed=71, size=size)
    c = generate_pattern("stripes", params, seed=72, size=size)

    assert a.mask.shape == expected_shape
    assert a.mask.dtype == np.float32
    assert np.all(np.isfinite(a.mask))
    assert float(a.mask.min()) >= 0.0 and float(a.mask.max()) <= 1.0
    assert float(a.mask.std()) > 0.05
    assert np.array_equal(a.mask, b.mask)
    assert not np.array_equal(a.mask, c.mask)

    # Higher duty produces higher mean coverage
    wider = generate_pattern("stripes", {**params, "duty": 0.75}, seed=71, size=size)
    assert float(wider.mask.mean()) > float(a.mask.mean())


@pytest.mark.parametrize("kind", ("spots", "rosettes"))
@pytest.mark.parametrize("size,expected_shape", [(64, (64, 64)), ((96, 48), (48, 96))])
def test_spots_and_rosettes_cells_radius_and_jitter(
    kind: str,
    size: int | tuple[int, int],
    expected_shape: tuple[int, int],
):
    # `cells` is an exact alias for `cols`
    by_cols = generate_pattern(kind, {"cols": 6, "radius": 0.28, "jitter": 0.4}, seed=17, size=size)
    by_cells = generate_pattern(kind, {"cells": 6, "radius": 0.28, "jitter": 0.4}, seed=17, size=size)
    assert by_cells.mask.shape == expected_shape
    assert by_cells.mask.dtype == np.float32
    assert np.array_equal(by_cols.mask, by_cells.mask)

    # Larger fractional `radius` increases coverage
    small_r = generate_pattern(kind, {"cells": 6, "radius": 0.18, "jitter": 0.0}, seed=17, size=size)
    large_r = generate_pattern(kind, {"cells": 6, "radius": 0.36, "jitter": 0.0}, seed=17, size=size)
    assert float(large_r.mask.mean()) > float(small_r.mask.mean())

    # Different `jitter` values shift spot placement
    no_jitter = generate_pattern(kind, {"cells": 6, "radius": 0.25, "jitter": 0.0}, seed=17, size=size)
    high_jitter = generate_pattern(kind, {"cells": 6, "radius": 0.25, "jitter": 0.8}, seed=17, size=size)
    assert not np.array_equal(no_jitter.mask, high_jitter.mask)


def test_generate_markings_pil_matches_core_markings_quantized():
    import importlib.util

    from PIL import Image
    from core.markings import gen_spots as core_gen_spots
    from core.markings import gen_stripes as core_gen_stripes

    script_path = REPO_ROOT / "anthroforge-v2" / "markings-lab" / "generate_markings.py"
    spec = importlib.util.spec_from_file_location("generate_markings_under_test", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    stripe_params = {
        "seed": 4177,
        "count": 30,
        "width_px": 11,
        "branch_prob": 0.35,
        "softness": 0.3,
    }
    pil_stripes = mod.gen_stripes(stripe_params, size=128)
    assert isinstance(pil_stripes, Image.Image)
    assert pil_stripes.mode == "L"
    assert pil_stripes.size == (128, 128)

    core_stripes = core_gen_stripes(stripe_params, size=128)
    assert core_stripes.dtype == np.float32
    expected_u8 = np.clip(np.rint(core_stripes * 255.0), 0.0, 255.0).astype(np.uint8)
    assert np.array_equal(np.asarray(pil_stripes), expected_u8)

    # Also verify horizontal barring and spots/rosettes parity
    horiz_params = {"seed": 71, "orientation": "horizontal", "freq": 18.0, "duty": 0.35}
    pil_horiz = mod.gen_stripes(horiz_params, size=128)
    core_horiz = core_gen_stripes(horiz_params, size=128)
    assert np.array_equal(
        np.asarray(pil_horiz),
        np.clip(np.rint(core_horiz * 255.0), 0.0, 255.0).astype(np.uint8),
    )

    spot_params = {"seed": 51, "cells": 7, "radius": 0.25, "jitter": 0.4}
    pil_spots = mod.gen_spots(spot_params, size=128, rosettes=False)
    core_spots = core_gen_spots(spot_params, size=128, rosettes=False)
    assert isinstance(pil_spots, Image.Image) and pil_spots.mode == "L"
    assert np.array_equal(
        np.asarray(pil_spots),
        np.clip(np.rint(core_spots * 255.0), 0.0, 255.0).astype(np.uint8),
    )

