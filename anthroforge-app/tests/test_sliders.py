"""Slider registry: seed records load, clamping behaves as specced."""

from pathlib import Path

import pytest

from core.character import Character
from core.errors import SliderRecordError, UnknownSliderError
from core.sliders import SliderRegistry

SLIDERS_DIR = Path(__file__).resolve().parent.parent / "library" / "sliders"


@pytest.fixture(scope="module")
def registry() -> SliderRegistry:
    return SliderRegistry.from_folder(SLIDERS_DIR)


SEED_IDS = [
    "body.arms.delts",
    "body.belly.pot",
    "body.belly.protrusion",
    "body.chest.broadness",
    "body.chubby",
    "body.definition.back",
    "body.definition.dial",
    "body.definition.flat_abs",
    "body.definition.pecs_crease",
    "body.definition.traps_valleys",
    "body.definition.vline",
    "body.distribution",
    "body.muscle",
    "body.neck.mass",
    "body.pecs.size",
    "body.tissue.level",
    "body.tissue.mass_smooth",
    "body.torso.lower",
    "body.torso.mass",
    "head.brow.projection",
]


def test_seed_registry_loads_nineteen_records(registry):
    # Seed set extended Nov 12, 2026: body.neck.mass (NeckMass) authored
    # per BARA_LESSONS section 6 A2; then the Muscle x Tissue set
    # (muscle/tissue/definition/distribution records) authored per
    # MUSCLE_TISSUE_MODEL.md; then body.chest.broadness (frame width)
    # per the Nov 12, 2026 chest-broadness amendment to that model.
    # Integration pass (Nov 12, 2026, INTEGRATION.md): + the bara
    # composed builds (body.build.*), + body.forearm.mass, + 49
    # generated HIMBO vocabulary records (body.himbo.*) so the spec'd
    # presets validate end to end.
    # Head pass (Nov 16, 2026): + 36 head records (head.*) authoring
    # the full species-head-spec.md set (sections 3.1 + 5.4) and the
    # brow-study.md brow vector, alongside the seed head.brow.projection
    # - all 37 specced head sliders are now canonical records.
    # Expression pass (Dec 2026): + 24 FACS fine sliders (expr.*) + 7 emotion
    # masters + Threat (defensive) variant (expr.master.*) = 32 records.
    # Modular body-plan pass: + 4 canonical plan/serpent sliders
    # (plan.foreleg.length, plan.hindleg.length, serpent.length, serpent.girth).
    assert len(registry) == 146
    for sid in ("plan.foreleg.length", "plan.hindleg.length",
                "serpent.length", "serpent.girth"):
        assert sid in registry
    for sid in SEED_IDS:
        assert sid in registry
    for sid in ("body.build.muscle", "body.build.chest_width",
                "body.build.tissue_strongman", "body.build.bara_strongman",
                "body.forearm.mass", "body.himbo.weight_0_to_1",
                "body.himbo.lean", "body.himbo.torso_waist_size"):
        assert sid in registry
    for sid in ("head.muzzle.length", "head.muzzle.width",
                "head.muzzle.taper", "head.muzzle.depth", "head.nose.size",
                "head.cranium.width", "head.cranium.height",
                "head.cranium.length", "head.cranium.rise",
                "head.stop.angle", "head.stop.depth", "head.forehead.width",
                "head.ear.length", "head.ear.width", "head.ear.base_height",
                "head.ear.spread", "head.ear.tilt", "head.ear.tip_point",
                "head.ear.tip_height", "head.jaw.depth", "head.jaw.length",
                "head.jaw.width", "head.jaw.depth_profile",
                "head.cheek.width", "head.ruff.volume", "head.eye.size",
                "head.eye.spacing", "head.eye.forwardness",
                "head.orbit.height", "head.orbit.rise",
                "head.brow.thickness", "head.brow.continuity",
                "head.brow.shelf", "head.brow.position",
                "head.brow.padding", "head.brow.scowl"):
        assert sid in registry


def test_chest_broadness_is_a_two_pole_frame_record(registry):
    """Broadness is a frame variable: two-pole [-1, 1] (the HIMBO
    ShoulderInc/Dec pair), study-only, with the decoded pair's QA —
    and asymmetric poles, because the source pair is (the widen field
    displaces further than the narrow field)."""
    rec = registry.get("body.chest.broadness")
    assert rec.range_min == -1.0 and rec.range_max == 1.0 and rec.default == 0.0
    assert rec.group == "body/chest"
    assert rec.licence_tier == "study-only (internal)"
    pair = rec.instances["skyrim_himbo"]["qa"]["primary_pair"]
    assert pair["positive_disp_max_m"] == pytest.approx(0.05973)
    assert pair["negative_disp_max_m"] == pytest.approx(0.03343)
    assert pair["positive_disp_max_m"] > pair["negative_disp_max_m"]
    applied, warnings = registry.clamp_value("body.chest.broadness", -1.4)
    assert applied == -1.0 and warnings[0].kind == "range"


def test_belly_record_carries_learned_qa(registry):
    rec = registry.get("body.belly.protrusion")
    # Negative weights clamped at 0.0; hyper segment extends range + safe_max
    # to 2.0 with H8 hyper_qa (HYPER_RANGES.md §5-6).
    assert rec.range_min == 0.0 and rec.range_max == 2.0 and rec.safe_max == 2.0
    assert len(rec.segments) == 2
    assert rec.segments[0]["from"] == 0.0 and rec.segments[0]["to"] == 1.0
    assert rec.segments[1]["from"] == 1.0 and rec.segments[1]["to"] == 2.0
    assert rec.segments[1]["target"].endswith("body.belly.protrusion.hyper2.target")
    assert [c["id"] for c in rec.correctives] == [
        "contact_v52", "contact_hyper15", "contact_hyper2",
    ]
    assert rec.hyper_qa is not None
    assert rec.hyper_qa["fold_onset_base_segment"] == pytest.approx(1.5)
    assert rec.hyper_qa["penetrations_at_max"] == 0
    assert rec.hyper_qa["relief_to_mass_at_max"] == pytest.approx(0.02)
    qa = rec.instances["skyrim_fatmales"]["qa"]
    assert qa["disp_max_m"] == pytest.approx(0.156057)
    assert rec.licence_tier == "study-only (internal)"
    # The hm08 instance is the gravity-coupled components form, with
    # the v5.2 contact variant registered and a per-base masculine
    # re-derivation alongside.
    comps = rec.instances["makehuman_hm08"]["components"]
    assert comps["combined"].endswith("body.belly.protrusion_v5.1.target")
    assert comps["sag"].endswith("body.belly.protrusion_sag_v3.target")
    assert comps["gamma"] == 2.0
    assert comps["variants"]["contact"].endswith(
        "body.belly.protrusion_contact_v52.target")
    assert rec.instances["makehuman_hm08"]["qa"]["flips_at_+1_body_faces"] == 0
    assert rec.instances["makehuman_hm08_masculine"]["file"].endswith(
        "masculine-base/body.belly.protrusion.target")


def test_range_clamp_above_max_warns_and_clamps(registry):
    # 1.7 sits inside the gated [1.0, 2.0] hyper segment; values > 2.0 clamp.
    in_hyper, hyper_warnings = registry.clamp_value("body.belly.protrusion", 1.7)
    assert in_hyper == 1.7 and hyper_warnings == []
    applied, warnings = registry.clamp_value("body.belly.protrusion", 2.5)
    assert applied == 2.0
    assert len(warnings) == 1
    assert warnings[0].kind == "range"
    assert warnings[0].requested == 2.5 and warnings[0].applied == 2.0


def test_range_clamp_below_min_warns_and_clamps(registry):
    for neg in (-0.5, -2.5):
        applied, warnings = registry.clamp_value("body.belly.protrusion", neg)
        assert applied == 0.0
        assert len(warnings) == 1 and warnings[0].kind == "range"
        assert warnings[0].requested == neg and warnings[0].applied == 0.0


def test_hyper_range_without_hyper_qa_caps_at_one():
    from core.sliders import SliderRecord

    rec = SliderRecord.from_dict({
        "id": "test.unproven_hyper", "label": "Unproven hyper", "group": "body/torso",
        "range": {
            "min": 0.0, "max": 2.0, "default": 0.0, "safe_max": 2.0,
            "segments": [
                {"from": 0.0, "to": 1.0, "target": "seg1.target"},
                {"from": 1.0, "to": 2.0, "target": "seg2.target"},
            ],
        },
    })
    assert rec.range_max == 1.0 and rec.safe_max == 1.0
    applied, warnings = rec.clamp(1.6)
    assert applied == 1.0 and len(warnings) == 1 and warnings[0].kind == "range"


@pytest.mark.parametrize("bad_record,match", [
    ({
        "id": "test.bad_seg", "label": "Bad seg", "group": "body/torso",
        "range": {
            "min": 0.0, "max": 2.0, "default": 0.0,
            "segments": [
                {"from": 0.0, "to": 1.0, "target": "s1.target"},
                {"from": 1.2, "to": 2.0, "target": "s2.target"},
            ],
        },
    }, "previous segment"),
    ({
        "id": "test.bad_hqa", "label": "Bad hyper QA", "group": "body/torso",
        "range": {"min": 0.0, "max": 2.0, "default": 0.0},
        "hyper_qa": {"fold_onset": 1.5, "penetrations_at_max": 0},
    }, "relief_to_mass_at_max"),
])
def test_invalid_segments_or_hyper_qa_rejected(bad_record, match):
    from core.sliders import SliderRecord

    with pytest.raises(SliderRecordError, match=match):
        SliderRecord.from_dict(bad_record)


def test_safe_range_excursion_warns_but_keeps_value():
    # Safe-band semantics, exercised on a synthetic record: the
    # production belly record's safe band became its full range in the
    # v5.1 refresh (safe_max 1.0), so it no longer demonstrates this.
    from core.sliders import SliderRecord

    rec = SliderRecord.from_dict({
        "id": "test.safe_band", "label": "Safe band", "group": "test",
        "range": {"min": -1.0, "max": 1.0, "default": 0.0,
                  "safe_min": -0.5, "safe_max": 0.85},
    })
    applied, warnings = rec.clamp(0.9)
    assert applied == 0.9
    assert len(warnings) == 1 and warnings[0].kind == "safe"


def test_belly_value_inside_v51_safe_band_is_silent(registry):
    applied, warnings = registry.clamp_value("body.belly.protrusion", 0.9)
    assert applied == 0.9 and warnings == []


def test_in_range_value_is_silent(registry):
    applied, warnings = registry.clamp_value("body.belly.protrusion", 0.5)
    assert applied == 0.5 and warnings == []


def test_brow_index_scale_clamps_at_150(registry):
    applied, warnings = registry.clamp_value("head.brow.projection", 500.0)
    assert applied == 150.0 and warnings[0].kind == "range"


def test_head_spec_scale_clamps_at_100(registry):
    # The species-head-spec sliders ride the spec's -100..+100 index
    # scale (0 = neutral base), unlike the 0..1 body records.
    applied, warnings = registry.clamp_value("head.muzzle.length", 145.0)
    assert applied == 100.0 and warnings[0].kind == "range"
    applied, warnings = registry.clamp_value("head.ear.length", -250.0)
    assert applied == -100.0 and warnings[0].kind == "range"
    rec = registry.get("head.cheek.width")
    assert rec.default == 0.0 and rec.units == "index points"
    assert rec.group == "head/jaw" and "base-head-v5" in rec.instances


def test_unknown_slider_lookup_raises_named_error(registry):
    with pytest.raises(UnknownSliderError, match="body.nope"):
        registry.get("body.nope")


def test_character_validate_reports_unknown_and_clamps(registry):
    char = Character(sliders={"body.belly.protrusion": 5.0, "body.nope": 1.0})
    report = char.validate(registry)
    assert not report.ok
    assert any("body.nope" in e for e in report.errors)
    # Validation is a read, not an edit: the record is left exactly
    # as loaded (the clamp is reported, not applied in place).
    assert char.sliders["body.belly.protrusion"] == 5.0
    assert any(w.kind == "range" for w in report.warnings)
    # The unknown id is NOT silently dropped.
    assert char.sliders["body.nope"] == 1.0


def test_character_validate_clean_character(registry):
    char = Character(sliders={"body.chubby": 0.4, "head.brow.projection": 100.0})
    report = char.validate(registry)
    assert report.ok and report.warnings == []


def test_filename_id_mismatch_rejected(tmp_path):
    bad = tmp_path / "wrong.name.json"
    bad.write_text((SLIDERS_DIR / "body.chubby.json").read_text())
    with pytest.raises(SliderRecordError, match="does not match"):
        SliderRegistry.from_folder(tmp_path)


@pytest.mark.parametrize("payload", ["[]", '"not-an-object"', "42", "null"])
def test_registry_loaders_reject_non_object_json_with_domain_errors(tmp_path, payload):
    from core.bases import BaseRegistry
    from core.errors import BaseRecordError, CouplingRecordError
    from core.sliders import CouplingRegistry

    (tmp_path / "bad.json").write_text(payload, encoding="utf-8")
    with pytest.raises(SliderRecordError, match="slider record must be a JSON object"):
        SliderRegistry.from_folder(tmp_path)
    with pytest.raises(CouplingRecordError, match="coupling record must be a JSON object"):
        CouplingRegistry.from_folder(tmp_path)
    with pytest.raises(BaseRecordError, match="base record must be a JSON object"):
        BaseRegistry(tmp_path)


def test_belly_record_declares_safe_min_zero(registry):
    rec = registry.get("body.belly.protrusion")
    assert rec.safe_min == 0.0
    assert rec.safe_max == 2.0


def test_negative_canonical_preset_and_safe_min_warning(registry):
    sen_path = SLIDERS_DIR.parent / "presets" / "sen.afchar.json"
    sen = Character.load(sen_path)
    assert sen.sliders["body.himbo.lean"] == -1.0
    assert sen.sliders["head.brow.projection"] == -20.0
    report = sen.validate(registry)
    assert report.ok and report.warnings == []

    # head.brow.projection has min=-50.0, safe_min=-45.0; -48.0 keeps the value with a safe warning.
    applied, warnings = registry.clamp_value("head.brow.projection", -48.0)
    assert applied == -48.0
    assert len(warnings) == 1
    assert warnings[0].kind == "safe"
    assert "[-45.0, 150.0]" in warnings[0].message


