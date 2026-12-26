"""Tests for staged body surface-field composition (Requirements 1–4):
field_order execution, smooth per-vertex macro & 12-region weights,
distribution.muscle.* / tissue.* / wrap.factor.* scaling, power_belly
routing, float64 staged fold repair, and provenance guardrails.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from core.build import Library, build_character
from core.character import Character
from core.geometry import (
    compose_body_fields,
    enforce_circumferential_wrap,
    face_normals,
    get_rest_mesh_metrics,
)

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
LIB = APP / "library"


@pytest.fixture(scope="module")
def library() -> Library:
    return Library.load(LIB)


def _measure_body_girths(base, pos: np.ndarray) -> dict[str, float]:
    """Measure torso band circumferences (chest, waist, hips) and right-thigh
    circumference in metres on an HM08 body mesh."""
    body_p = pos[: base.body_end]
    h = base.torso_h[: base.body_end]
    torso = base.torso_mask[: base.body_end]
    ax = base.torso_axis_xy[: base.body_end]
    rel = body_p[:, :2] - ax
    r = np.linalg.norm(rel, axis=1)

    def band_circ(h_lo: float, h_hi: float) -> float:
        m = torso & (h >= h_lo) & (h < h_hi)
        th = np.arctan2(rel[m, 0], rel[m, 1])
        bins = np.linspace(-np.pi, np.pi, 37)
        r_sec = [
            float(np.percentile(r[m][(th >= a) & (th < b)], 90))
            for a, b in zip(bins[:-1], bins[1:])
            if np.any((th >= a) & (th < b))
        ]
        return float(2.0 * np.pi * np.mean(r_sec))

    crotch_z = float(body_p[torso & (np.abs(h) < 0.03), 2].mean())
    tm = (
        (body_p[:, 0] > 0.005)
        & (body_p[:, 2] >= crotch_z - 0.16)
        & (body_p[:, 2] <= crotch_z - 0.08)
        & (~torso)
    )
    tp = body_p[tm, :2]
    tr = np.linalg.norm(tp - tp.mean(axis=0), axis=1)
    return {
        "chest": band_circ(0.74, 0.86),
        "waist": band_circ(0.50, 0.62),
        "hips": band_circ(0.14, 0.30),
        "thigh": float(2.0 * np.pi * tr.mean()),
    }


def test_composition_field_order_matches_coupling_record(tmp_path, library):
    """Requirement 1: build_character executes muscle_tissue.composition.json
    field_order ['bone_cage', 'base', 'muscle_field', 'tissue_field', 'gravity_drape']."""
    comp = library.couplings.find_kind("composition_order")
    expected_order = ["bone_cage", "base", "muscle_field", "tissue_field", "gravity_drape"]
    assert comp is not None
    assert comp.params["field_order"] == expected_order

    char = Character(
        name="Staged strongman",
        sliders={
            "body.build.chest_width": 0.6,
            "body.build.muscle": 0.8,
            "body.tissue.level": 0.5,
            "body.belly.protrusion": 0.6,
        },
    )
    rep = build_character(char, library, out_path=tmp_path / "staged.glb", allow_study_tier=True, run_qa=False)
    assert rep.field_order == expected_order
    assert rep.ok is True
    assert rep.flips_body == 0


def test_body_packages_carry_smooth_macro_and_regional_weights(library):
    """Requirement 2: both body base packages carry smooth float64 partition-of-unity
    macro_weights (4) and region_weights (12) plus body_edges and substrates."""
    for base_id in ("makehuman_hm08", "makehuman_hm08_masculine"):
        pkg = library.bases.load(base_id)
        assert pkg.macro_weights is not None and pkg.macro_weights.dtype == np.float64
        assert pkg.region_weights is not None and pkg.region_weights.dtype == np.float64
        assert pkg.macro_weights.shape == (pkg.n_verts, 4)
        assert pkg.region_weights.shape == (pkg.n_verts, 12)

        # Partition of unity across all vertices
        assert np.allclose(pkg.macro_weights.sum(axis=1), 1.0, atol=1e-9)
        assert np.allclose(pkg.region_weights.sum(axis=1), 1.0, atol=1e-9)
        assert (pkg.macro_weights >= -1e-12).all() and (pkg.region_weights >= -1e-12).all()

        # Verify weights are genuinely smoothed (strictly interior blended boundary verts exist)
        blended_macro = ((pkg.macro_weights[: pkg.body_end] > 0.05) & (pkg.macro_weights[: pkg.body_end] < 0.95)).any(axis=1)
        blended_region = ((pkg.region_weights[: pkg.body_end] > 0.05) & (pkg.region_weights[: pkg.body_end] < 0.95)).any(axis=1)
        assert int(blended_macro.sum()) > 200
        assert int(blended_region.sum()) > 500
        assert pkg.body_edges is not None and len(pkg.body_edges) > 30_000
        assert pkg.muscle_substrate is not None and pkg.muscle_substrate.dtype == np.float64


def test_distribution_sweep_at_tissue_0_6_shifts_girths_oppositely(tmp_path, library):
    """Requirement 3 & Acceptance Criterion 1: sweeping body.distribution from
    -1.0 (pear) to +1.0 (big_chest) at body.tissue.level 0.6 produces non-zero
    deltas and opposite chest vs hip/thigh girth shifts."""
    base = library.bases.load("makehuman_hm08")
    girths = {}
    positions = {}
    for label, dist in (("pear", -1.0), ("neutral", 0.0), ("big_chest", 1.0)):
        ch = Character(
            name=label,
            sliders={"body.distribution": dist, "body.tissue.level": 0.6},
        )
        rep = build_character(ch, library, out_path=tmp_path / f"{label}.glb", run_qa=False)
        assert rep.ok is True
        assert rep.flips_body == 0
        if dist != 0.0:
            assert "body.distribution" in rep.applied
        assert "body.tissue.level" in rep.applied

        eff = ch.effective_sliders(library.sliders, library.couplings)
        bres = compose_body_fields(base, eff.sliders, eff.derived, library.sliders, WS)
        positions[label] = bres.positions
        girths[label] = _measure_body_girths(base, bres.positions)

    # Non-zero geometry delta between -1.0 and +1.0
    max_delta_m = float(np.linalg.norm(positions["big_chest"] - positions["pear"], axis=1).max())
    assert max_delta_m > 0.03

    # Opposite chest vs hip/thigh shifts per MUSCLE_TISSUE_MODEL.md
    assert girths["big_chest"]["chest"] > girths["neutral"]["chest"] > girths["pear"]["chest"]
    assert girths["pear"]["thigh"] > girths["neutral"]["thigh"] > girths["big_chest"]["thigh"]
    assert girths["pear"]["hips"] > girths["neutral"]["hips"] > girths["big_chest"]["hips"]


def test_distribution_scales_muscle_fields_and_enforces_wrap_floor(library):
    """Requirement 3: distribution.muscle.* scales muscle fields and
    enforce_circumferential_wrap enforces wrap.factor.{chest, waist} floors."""
    base = library.bases.load("makehuman_hm08")

    # 1. Muscle distribution scaling
    g_mus = {}
    for label, dist in (("pear", -1.0), ("big_chest", 1.0)):
        ch = Character(sliders={"body.build.muscle": 0.85, "body.distribution": dist})
        eff = ch.effective_sliders(library.sliders, library.couplings)
        bres = compose_body_fields(base, eff.sliders, eff.derived, library.sliders, WS)
        g_mus[label] = _measure_body_girths(base, bres.positions)
    assert g_mus["big_chest"]["chest"] > g_mus["pear"]["chest"]
    assert g_mus["pear"]["thigh"] > g_mus["big_chest"]["thigh"]

    # 2. Circumferential wrap floor enforcement on a stiff-sides increment
    h = base.torso_h
    th = base.torso_theta
    torso = base.torso_mask
    er_x, er_y = np.sin(th), np.cos(th)
    front_waist = torso & (h >= 0.44) & (h < 0.70) & (np.abs(th) <= 0.65)
    side_waist = torso & (h >= 0.44) & (h < 0.70) & (np.abs(th) >= 0.95) & (np.abs(th) <= 2.05)

    # Construct a front-only bulge with 0 flank expansion ("stiff sides")
    stiff_inc = np.zeros_like(base.positions)
    stiff_inc[front_waist, 0] = 0.04 * er_x[front_waist]
    stiff_inc[front_waist, 1] = 0.04 * er_y[front_waist]

    wrapped = enforce_circumferential_wrap(
        base,
        stiff_inc,
        {"tissue.abdomen": 0.65, "wrap.factor.waist": 0.60, "tissue.chest": 0.0},
        floor_ratio=0.40,
    )
    dr_before = float((stiff_inc[side_waist, 0] * er_x[side_waist] + stiff_inc[side_waist, 1] * er_y[side_waist]).mean())
    dr_after = float((wrapped[side_waist, 0] * er_x[side_waist] + wrapped[side_waist, 1] * er_y[side_waist]).mean())
    assert dr_before == pytest.approx(0.0, abs=1e-9)
    assert dr_after > 0.008  # Flanks boosted circumferentially


def test_power_belly_shifts_belly_with_muscle_and_preserves_fold_margin(tmp_path, library):
    """Requirement 4, Acceptance Criterion 2, & float64 guardrail:
    changing body.muscle from 0.0 to 0.8 at body.belly.protrusion 0.7 shifts
    belly vertices via power_belly.core_share, drape_share, and tilt_deg with 0 flips."""
    base = library.bases.load("makehuman_hm08")

    ch_soft = Character(sliders={"body.muscle": 0.0, "body.belly.protrusion": 0.7})
    ch_power = Character(sliders={"body.muscle": 0.8, "body.belly.protrusion": 0.7})

    eff_soft = ch_soft.effective_sliders(library.sliders, library.couplings)
    eff_power = ch_power.effective_sliders(library.sliders, library.couplings)

    assert eff_soft.derived["power_belly.core_share"] == pytest.approx(0.0)
    assert eff_power.derived["power_belly.core_share"] == pytest.approx(0.56)
    assert eff_power.derived["power_belly.drape_share"] == pytest.approx(0.44)
    assert eff_power.derived["power_belly.tilt_deg"] == pytest.approx(1.68)

    res_soft = compose_body_fields(base, eff_soft.sliders, eff_soft.derived, library.sliders, WS)
    res_power = compose_body_fields(base, eff_power.sliders, eff_power.derived, library.sliders, WS)

    assert "body.belly.protrusion" in res_power.applied
    assert "body.muscle" in res_power.applied

    # Power belly carries the navel higher (+Z) and firmer forward (+Y) than unmuscled sag
    nav_soft = res_soft.positions[base.navel] - base.positions[base.navel]
    nav_power = res_power.positions[base.navel] - base.positions[base.navel]
    assert nav_power[2] > nav_soft[2] + 0.015
    assert nav_power[1] > nav_soft[1] + 0.008

    rep = build_character(ch_power, library, out_path=tmp_path / "power_belly.glb", allow_study_tier=True, run_qa=False)
    assert rep.ok is True
    assert rep.flips_body == 0
    assert rep.flips_all == 0

    # Float64 guardrail: pure belly +1.0 retains the +0.0018 fold margin
    ch_full_belly = Character(sliders={"body.belly.protrusion": 1.0})
    rep_fb = build_character(ch_full_belly, library, out_path=tmp_path / "fb.glb", allow_study_tier=True, run_qa=False)
    assert rep_fb.flips_body == 0
    assert rep_fb.min_body_dot is not None and rep_fb.min_body_dot >= 0.0017


def test_provenance_tiers_preserved_across_study_and_head_sliders():
    """Guardrail: HIMBO and Fat Males records stay marked 'study-only (internal)'
    while all 37 craniometric head.* records stay marked 'build'."""
    for p in sorted((LIB / "sliders").glob("*.json")):
        data = json.loads(p.read_text(encoding="utf-8"))
        lic = data.get("provenance", {}).get("licence", "")
        src = data.get("provenance", {}).get("source", "")
        sid = data["id"]
        if sid.startswith("body.himbo.") or "Fat Males" in src:
            assert "study-only" in lic, f"{sid} lost study-only provenance: {lic!r}"
        if sid.startswith("head."):
            assert lic.startswith("build"), f"{sid} must carry build provenance: {lic!r}"
