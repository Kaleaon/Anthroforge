"""Comprehensive tests for unified canonical head morphs, 24 FACS fine sliders,
7 emotion masters (+ Threat defensive), species expression_gains, couplings,
baseline clamps, 15 migrated presets, and GLB morph target export.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np
import pytest

from core.build import Library, build_character
from core.character import Character
from core.expressions import (
    FINE_EXPRESSION_IDS,
    MASTER_EXPRESSION_IDS,
    evaluate_expressions,
)
from core.geometry import compose_head_fields

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
LIB = APP / "library"
PRESETS_DIR = LIB / "presets"


@pytest.fixture(scope="module")
def library() -> Library:
    return Library.load(LIB)


def _read_glb_json(glb_path: Path) -> dict:
    raw = glb_path.read_bytes()
    magic, version, _ = struct.unpack_from("<4sII", raw, 0)
    assert magic == b"glTF" and version == 2
    jlen = struct.unpack_from("<I", raw, 12)[0]
    return json.loads(raw[20 : 20 + jlen].decode("utf-8"))


def test_all_37_head_24_expr_and_8_masters_loaded(library):
    head_ids = [sid for sid in library.sliders.ids() if sid.startswith("head.")]
    fine_ids = [sid for sid in library.sliders.ids() if sid.startswith("expr.") and not sid.startswith("expr.master.")]
    master_ids = [sid for sid in library.sliders.ids() if sid.startswith("expr.master.")]

    assert len(head_ids) == 37
    assert len(fine_ids) == 24
    assert set(fine_ids) == set(FINE_EXPRESSION_IDS)
    assert len(master_ids) == 8
    assert set(master_ids) == set(MASTER_EXPRESSION_IDS)

    # Every head.* and fine expr.* record has a base-head-v5 instance
    for sid in head_ids + fine_ids:
        rec = library.sliders.get(sid)
        assert "base-head-v5" in rec.instances, f"{sid} missing base-head-v5 instance"

    # Blink carries animation drive
    blink = library.sliders.get("expr.lid.blink")
    assert blink.drive == "animation"

    # Every master is a pure weight vector
    for mid in master_ids:
        mrec = library.sliders.get(mid)
        assert mrec.kind == "vector"
        assert len(mrec.weights) >= 6


def test_all_24_facs_fine_sliders_move_geometry_with_zero_flips_and_skull_untouched(library):
    head_base = library.bases.load("base-head-v5")
    skull_rest = head_base.meshes["Skull"].positions

    for sid in FINE_EXPRESSION_IDS:
        test_vals = (-100.0, -50.0, 25.0, 50.0, 100.0) if sid == "expr.jaw.shift" else (25.0, 50.0, 100.0)
        for v in test_vals:
            hres = compose_head_fields(
                head_base, {}, library.sliders, WS, expr_slider_values={sid: v}
            )
            assert hres.applied == [sid]
            assert hres.unapplied == []
            assert hres.flips_surface == 0 and hres.flips_all == 0, f"{sid}={v} flipped faces"
            assert hres.new_degenerate_faces == 0
            # Principle 1: No expression slider deforms the Skull layer
            assert np.allclose(hres.meshes["Skull"], skull_rest, atol=1e-12), f"{sid} deformed Skull"

        # Full engagement moves at least one surface or lid mesh measurably
        hres_full = compose_head_fields(
            head_base, {}, library.sliders, WS, expr_slider_values={sid: 100.0}
        )
        max_disp = max(
            float(np.linalg.norm(hres_full.meshes[m] - head_base.meshes[m].positions, axis=1).max())
            for m in ("TissueHead", "Jaw", "Ear_L", "Ear_R", "Eyelid_L")
        )
        assert max_disp > 1e-3, f"{sid} at 100 produced negligible displacement: {max_disp}"


def test_normative_composition_gains_couplings_and_clamps(library):
    # 1. Wolf E1 exception (0.5 vs brow channel 0.7)
    res_wolf = evaluate_expressions(
        {"expr.master.sad": 100.0}, {}, library.sliders, "wolf"
    )
    assert res_wolf.fine_sliders["expr.brow.inner_raise"] == pytest.approx(65.0 * 0.5)

    # 2. Orc whisker channel = 0.0, brow channel = 1.3 + brow.scowl baseline clamp
    res_orc = evaluate_expressions(
        {"expr.master.angry": 100.0, "expr.master.happy": 50.0},
        {"head.brow.scowl": 35.0},
        library.sliders,
        "orc",
    )
    assert "expr.muzzle.whisker_pad" not in res_orc.fine_sliders
    # Angry brow.lower = 90 * 1.3 = 117 -> clamped to 100 - 35 = 65
    assert res_orc.fine_sliders["expr.brow.lower"] == pytest.approx(65.0)
    assert any("expr.brow.lower" in w for w in res_orc.warnings)

    # 3. Jaw-open lip-tighten fade coupling: at jaw.open=100, lip.tighten fades to 0
    res_jaw = evaluate_expressions(
        {"expr.jaw.open": 100.0, "expr.lip.tighten": 80.0}, {}, library.sliders, "neutral"
    )
    assert "expr.lip.tighten" not in res_jaw.fine_sliders
    res_jaw_mid = evaluate_expressions(
        {"expr.jaw.open": 70.0, "expr.lip.tighten": 80.0}, {}, library.sliders, "neutral"
    )
    assert res_jaw_mid.fine_sliders["expr.lip.tighten"] == pytest.approx(40.0)

    # 4. Felid flehmen remap when cat lip.lift > 60
    res_cat = evaluate_expressions(
        {"expr.lip.lift": 100.0}, {}, library.sliders, "cat"
    )
    assert res_cat.flehmen_blend == pytest.approx(1.0)
    assert res_cat.fine_sliders["expr.jaw.open"] == pytest.approx(15.0)
    assert res_cat.fine_sliders["expr.lid.tighten"] == pytest.approx(10.0)

    # 5. Fennec E23 ear.flatten ceiling = 70
    res_fennec = evaluate_expressions(
        {"expr.master.fearful": 100.0}, {}, library.sliders, "fennec"
    )
    assert res_fennec.fine_sliders["expr.ear.flatten"] == pytest.approx(70.0)


@pytest.mark.parametrize("species", ("wolf", "cat", "dog", "orc"))
@pytest.mark.parametrize("master_id", MASTER_EXPRESSION_IDS)
@pytest.mark.parametrize("intensity", (25.0, 50.0, 100.0))
def test_every_master_at_25_50_100_passes_fold_tests_across_species(
    library, species, master_id, intensity
):
    """Acceptance Criterion 4: Every master emotion at 25, 50, and 100 passes
    fold tests across wolf, cat, dog, and orc profiles."""
    head_base = library.bases.load("base-head-v5")
    head_baseline = {"head.brow.scowl": 35.0} if species == "orc" else {}
    ev = evaluate_expressions({master_id: intensity}, head_baseline, library.sliders, species)
    hres = compose_head_fields(
        head_base, head_baseline, library.sliders, WS, expr_slider_values=ev.fine_sliders
    )
    assert hres.flips_surface == 0, f"{species} {master_id}={intensity} flipped surface faces"
    assert hres.flips_all == 0, f"{species} {master_id}={intensity} flipped faces"
    assert hres.new_degenerate_faces == 0


def test_all_15_presets_have_expression_gains_and_pass_glb_gauntlet(tmp_path, library):
    """Acceptance Criterion 2: All 15 regenerated presets carry expression_gains,
    apply all canonical head/expr sliders with zero head/expr unapplied warnings,
    and pass the GLB QA gauntlet."""
    preset_files = sorted(PRESETS_DIR.glob("*.afchar.json"))
    assert len(preset_files) == 15

    for p in preset_files:
        ch = Character.load(p)
        assert isinstance(ch.species_preset, dict)
        assert "expression_gains" in ch.species_preset, f"{p.name} missing expression_gains"
        gains = ch.species_preset["expression_gains"]
        assert "channels" in gains and set(gains["channels"]) == {
            "brow", "lids", "snarl", "lips", "jaw", "ears", "whisker"
        }

        rep = build_character(
            ch, library, out_path=tmp_path / f"{p.stem}.glb", run_qa=True, allow_study_tier=True
        )
        assert rep.ok is True, f"{p.name} build failed: {rep.warnings}"
        assert rep.flips_body == 0 and rep.flips_head == 0 and rep.flips_all == 0
        assert [s for s in rep.unapplied if s.startswith(("head.", "expr."))] == []
        assert rep.qa is not None and rep.qa["blocked"] is False


def test_glb_export_includes_resting_head_and_named_blink_expression_morph_targets(tmp_path, library):
    """Requirement 6: Exported GLB contains deformed resting head geometry plus
    named morph targets for blink and FACS expressions, passing QA gauntlet."""
    ch = Character(
        name="Expressive Orc",
        sliders={
            "head.brow.projection": 135.0,
            "head.brow.scowl": 35.0,
            "expr.master.angry": 75.0,
            "expr.master.threat": 50.0,
        },
        species_preset={"species": "orc"},
    )
    out_glb = tmp_path / "expressive_orc.glb"
    rep = build_character(ch, library, out_path=out_glb, run_qa=True)
    assert rep.ok is True
    assert rep.flips_head == 0 and rep.flips_all == 0
    assert "expr.master.angry" in rep.applied
    assert "expr.master.threat" in rep.applied
    assert [s for s in rep.unapplied if s.startswith(("head.", "expr."))] == []
    assert rep.qa is not None and rep.qa["blocked"] is False

    gltf = _read_glb_json(out_glb)
    meshes_by_name = {m["name"]: m for m in gltf["meshes"]}
    assert "TissueHead" in meshes_by_name
    th_mesh = meshes_by_name["TissueHead"]
    target_names = th_mesh.get("extras", {}).get("targetNames", [])
    assert "expr.lid.blink" in target_names
    assert "expr.brow.lower" in target_names
    assert "expr.lip.lift" in target_names
    assert len(th_mesh["primitives"][0]["targets"]) == len(target_names)
    assert len(th_mesh["weights"]) == len(target_names)


def test_js_head_expressions_parity_suite():
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node runtime not installed")
    res = subprocess.run(
        [node, str(APP / "tests" / "test_expressions_js.mjs")],
        cwd=str(APP),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"

