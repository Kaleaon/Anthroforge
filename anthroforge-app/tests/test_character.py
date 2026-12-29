"""Character record: file round-trip + structural validation."""

import pytest

from core.character import Character
from core.errors import SchemaError


def sample_character() -> Character:
    return Character(
        name="Test Orc",
        base={"body": "af_body_neutral_v1", "head": "af_head_neutral_v2"},
        sliders={"body.belly.protrusion": 0.62, "head.brow.projection": 135.0},
        species_preset={"id": "preset.orc_bara_strongman", "weight": 1.0,
                        "residual_edits": {}},
        parts=[{"slot": "teeth.arcade", "part": "teeth_arcade_universal",
                "params": {"canine": 80, "tusk_lower": 80}}],
        fur={"profile": None, "overrides": {}},
        materials={"skin": {"palette": "orc.classic_green", "base": "#6B8E3D"}},
        identity={"notes": "round-trip test subject", "family": None},
        provenance={"created_by": "pytest", "app_version": "0.1.0"},
        id="chr_00000000000000000000000001",
    )


def test_file_round_trip_is_lossless(tmp_path):
    char = sample_character()
    path = char.save(tmp_path / "test_orc.afchar.json")
    loaded = Character.load(path)
    assert loaded.to_dict() == char.to_dict()
    assert loaded.sliders == {"body.belly.protrusion": 0.62,
                              "head.brow.projection": 135.0}


def test_dict_round_trip():
    char = sample_character()
    assert Character.from_dict(char.to_dict()).to_dict() == char.to_dict()


def test_defaults_fill_absent_sections():
    char = Character.from_dict({"format": "anthroforge.character", "version": 1})
    assert char.name == "Unnamed"
    assert char.base == {"body": "af_body_neutral_v1", "head": "af_head_neutral_v2"}
    assert char.sliders == {}
    assert char.id.startswith("chr_")


def test_bad_format_rejected_by_name():
    with pytest.raises(SchemaError, match="'format'"):
        Character.from_dict({"format": "something.else", "version": 1})


def test_unsupported_version_rejected_by_name():
    with pytest.raises(SchemaError, match="'version'.*99"):
        Character.from_dict({"format": "anthroforge.character", "version": 99})


def test_unknown_top_level_field_rejected_by_name():
    with pytest.raises(SchemaError, match="bogus_field"):
        Character.from_dict({"format": "anthroforge.character", "version": 1,
                             "bogus_field": True})


def test_non_numeric_slider_value_rejected_by_name():
    with pytest.raises(SchemaError, match=r"sliders\.body\.belly\.protrusion"):
        Character.from_dict({"format": "anthroforge.character", "version": 1,
                             "sliders": {"body.belly.protrusion": "lots"}})


def test_part_entry_missing_slot_rejected():
    with pytest.raises(SchemaError, match=r"parts\[0\]\.slot"):
        Character.from_dict({"format": "anthroforge.character", "version": 1,
                             "parts": [{"part": "teeth_arcade_universal"}]})


def test_pose_round_trip_sparse_and_validation(tmp_path):
    char = sample_character()
    char.pose = {
        "stance": "combat",
        "joints": {
            "Shoulder_L": [15.0, -10.0, -20.0],
            "Shoulder_R": [15.0, 10.0, 20.0],
            "Index1_L": [45.0, 0.0, 0.0],
        },
    }
    path = char.save(tmp_path / "posed_orc.afchar.json")
    loaded = Character.load(path)
    assert loaded.pose == char.pose
    assert loaded.to_dict() == char.to_dict()

    # Zero-only joints are dropped on load so pose.joints stays sparse.
    sparse = Character.from_dict({
        "format": "anthroforge.character",
        "version": 1,
        "pose": {
            "stance": "stand",
            "joints": {"Chest": [0, 0, 0], "Head": [10, -5, 0]},
        },
    })
    assert sparse.pose == {"stance": "stand", "joints": {"Head": [10.0, -5.0, 0.0]}}

    with pytest.raises(SchemaError, match="pose"):
        Character.from_dict({"format": "anthroforge.character", "version": 1, "pose": "bad"})
    with pytest.raises(SchemaError, match="pose.joints.Head"):
        Character.from_dict({
            "format": "anthroforge.character",
            "version": 1,
            "pose": {"stance": "stand", "joints": {"Head": [10, 20]}},
        })
    with pytest.raises(SchemaError, match="pose.stance"):
        Character.from_dict({
            "format": "anthroforge.character",
            "version": 1,
            "pose": {"stance": ""},
        })
def test_merge_sections_per_layer_and_weighted():
    from core.character import blend_body_composition, blend_species_poles

    base = sample_character()
    base.identity["pose"] = {"manualBoneOffsets": {"Chest": {"rx": 10.0, "ry": 0.0, "rz": 0.0}}}
    donor = Character(
        name="Donor",
        sliders={"body.belly.protrusion": 0.0, "body.muscle": 0.8, "head.brow.projection": -20.0},
        species_preset={"preset_id": "sen", "head_sliders": {"EarTipPoint": -80.0}},
        parts=[{"slot": "tail", "part": "tail_bear"}],
        fur={"profile": "species.bear.coat"},
        materials={"colors": {"primary": "#443322"}},
        identity={"pose": {"manualBoneOffsets": {"Chest": {"rx": 30.0, "ry": 10.0, "rz": 0.0}}}},
    )

    # Merge only pose + colors at weight 0.5 -> leaves body, head, parts, fur untouched.
    diff = base.merge_sections(donor, sections=["pose", "colors"], weight=0.5)
    assert diff["sections"] == ["pose", "materials"]
    assert base.sliders["body.belly.protrusion"] == pytest.approx(0.62)
    assert base.sliders["head.brow.projection"] == pytest.approx(135.0)
    assert base.parts == [{"slot": "teeth.arcade", "part": "teeth_arcade_universal",
                           "params": {"canine": 80, "tusk_lower": 80}}]
    assert base.materials == {"colors": {"primary": "#443322"}}
    assert base.identity["pose"]["manualBoneOffsets"]["Chest"]["rx"] == pytest.approx(20.0)
    assert base.identity["pose"]["manualBoneOffsets"]["Chest"]["ry"] == pytest.approx(5.0)

    # Weighted body merge interpolates body sliders without touching head sliders.
    body_diff = base.merge_sections(donor, sections=["body"], weight=0.5)
    assert "body" in body_diff["changed_sections"]
    assert base.sliders["body.belly.protrusion"] == pytest.approx(0.31)
    assert base.sliders["body.muscle"] == pytest.approx(0.4)
    assert base.sliders["head.brow.projection"] == pytest.approx(135.0)

    with pytest.raises(ValueError, match="weight"):
        base.merge_sections(donor, weight=1.5)
    with pytest.raises(ValueError, match="unknown section"):
        base.merge_sections(donor, sections=["invalid_section"])

    # Body composition triangle blend
    comp = blend_body_composition(base, point=[0.5, 0.25])
    assert comp["weights"] == {"mass": 0.25, "muscle": 0.5, "lean": 0.25}
    assert base.sliders["body.muscle"] == pytest.approx(0.5)
    assert base.sliders["body.chubby"] == pytest.approx(0.25)
    assert base.sliders["body.himbo.lean"] == pytest.approx(0.0)

    # Species poles blend
    pole_a = Character(sliders={"body.muscle": 0.2}, species_preset={"head_sliders": {"MuzzleLength": 20.0}})
    pole_b = Character(sliders={"body.muscle": 0.8}, species_preset={"head_sliders": {"MuzzleLength": 80.0}})
    blended = blend_species_poles(base, weights={"a": 1.0, "b": 3.0}, poles={"a": pole_a, "b": pole_b})
    assert blended["sliders"]["body.muscle"] == pytest.approx(0.65)
    assert blended["head_sliders"]["MuzzleLength"] == pytest.approx(65.0)


def test_character_validate_checks_anatomy_parts_on_all_sockets(tmp_path):
    from pathlib import Path
    from core.anatomy import AnatomyLibrary
    from core.build import Library, build_character, evaluate_character
    from core.errors import ValidationError

    app_root = Path(__file__).resolve().parent.parent
    lib = Library.load(app_root / "library")

    # Unknown non-genital part fails Character.validate, evaluate_character, and build_character
    char = sample_character()
    report = char.validate(lib.sliders, anatomy_library=lib.anatomy)
    assert report.ok is False
    assert any("teeth_arcade_universal" in err for err in report.errors)

    eval_report, _ = evaluate_character(char, lib)
    assert eval_report.ok is False
    assert any("teeth_arcade_universal" in err for err in eval_report.errors)

    with pytest.raises(ValidationError, match="teeth_arcade_universal"):
        build_character(char, lib, out_path=tmp_path / "blocked.glb", run_qa=False)

    # Providing a valid manifest for the non-genital socket makes validation pass
    valid_manifest = {
        "format": "anthroforge.part",
        "version": 1,
        "id": "teeth_arcade_universal",
        "kind": "anatomy",
        "sockets": ["teeth.arcade"],
        "meshes": {"lod0": "teeth.glb"},
        "skin": {"mode": "rigid", "bones": ["Head"]},
        "plan_fit": {
            "plans": ["plan.biped"],
            "socket_by_plan": {"plan.biped": "teeth.arcade"},
        },
    }
    anatomy_lib = AnatomyLibrary({"teeth_arcade_universal": valid_manifest})
    ok_report = char.validate(lib.sliders, anatomy_library=anatomy_lib)
    assert ok_report.ok is True
    assert ok_report.errors == []


def test_all_15_canonical_presets_pass_evaluate_character():
    from pathlib import Path
    from core.build import Library, evaluate_character

    app_root = Path(__file__).resolve().parent.parent
    lib = Library.load(app_root / "library")
    presets = sorted((app_root / "library" / "presets").glob("*.afchar.json"))
    assert len(presets) == 18
    for path in presets:
        char = Character.load(path)
        report, _ = evaluate_character(char, lib)
        assert report.ok is True, f"{path.name}: {report.errors}"


def test_save_is_atomic_and_preserves_prior_file_on_interrupted_write(tmp_path, monkeypatch):
    import os

    target = tmp_path / "hero.afchar.json"
    original = sample_character()
    original.save(target)
    original_bytes = target.read_bytes()

    updated = sample_character()
    updated.name = "Modified Orc"
    updated.sliders["body.belly.protrusion"] = 0.95

    def fail_replace(src, dst):
        raise OSError("simulated power loss during os.replace")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated power loss"):
        updated.save(target)

    # Prior file is byte-for-byte intact and no leftover .tmp files remain.
    assert target.read_bytes() == original_bytes
    assert Character.load(target).name == "Test Orc"
    assert list(tmp_path.glob("*.tmp")) == []
