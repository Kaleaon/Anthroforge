"""End-to-end builds: character -> couplings -> geometry -> GLB -> QA.

Acceptance anchors are the proofs' own published numbers: the belly
system at +1 folds 0 body faces and moves the navel +11.27/-6.99 cm
(Blender); the bara combined build folds 0 faces at +1; the Sen
composition was built by the six-agent round from these same targets.
"""

from pathlib import Path

import numpy as np
import pytest

from core.build import Library, build_character, evaluate_character
from core.character import Character

APP = Path(__file__).resolve().parent.parent
LIB = APP / "library"


@pytest.fixture(scope="module")
def library():
    return Library.load(LIB)


def test_belly_build_holds_the_fold_gate(tmp_path, library):
    char = Character(name="Belly proof", sliders={"body.belly.protrusion": 1.0})
    rep = build_character(char, library, out_path=tmp_path / "belly.glb")
    assert rep.applied == ["body.belly.protrusion"]
    assert rep.flips_body == 0
    assert rep.flips_all == 0
    assert rep.ok is True
    assert rep.qa is not None and rep.qa["blocked"] is False
    base = library.bases.load(rep.base_id)
    import core.geometry as geom

    rec = library.sliders.get("body.belly.protrusion")
    fld = geom.load_instance(rec.id, rec.instances[base.id], base.id,
                             base.n_verts, APP.parent)
    navel = base.positions[base.navel] + fld.at(1.0)[base.navel]
    delta = navel - base.positions[base.navel]
    assert delta[1] == pytest.approx(0.1127, abs=0.006)
    assert delta[2] == pytest.approx(-0.0699, abs=0.006)


def test_belly_contact_variant_builds(tmp_path, library):
    char = Character(name="Contact", sliders={"body.belly.protrusion": 1.0})
    rep = build_character(char, library, out_path=tmp_path / "c.glb",
                          belly_variant="contact")
    assert rep.flips_body == 0
    assert rep.flips_all == 0
    assert rep.ok is True


def test_negative_belly_build_clamps_to_zero_with_warning(tmp_path, library):
    char = Character(name="Negative belly", sliders={"body.belly.protrusion": -0.5})
    rep = build_character(char, library, out_path=tmp_path / "neg.glb",
                          strict=True, run_qa=False)
    assert rep.effective_sliders["body.belly.protrusion"] == 0.0
    assert rep.applied == []
    assert rep.flips_body == 0 and rep.flips_all == 0 and rep.ok is True
    assert any("below range min 0.0; clamped to 0.0" in w for w in rep.warnings)


@pytest.mark.parametrize("belly_variant", [None, "contact"])
@pytest.mark.parametrize("weight", [1.25, 1.5, 1.75, 2.0])
def test_belly_hyper_builds_hold_the_fold_gate(tmp_path, library, belly_variant, weight):
    char = Character(name=f"Hyper {weight}", sliders={"body.belly.protrusion": weight})
    tag = belly_variant or "plain"
    rep = build_character(
        char, library,
        out_path=tmp_path / f"belly_{tag}_{weight}.glb",
        belly_variant=belly_variant,
        strict=True,
        run_qa=(weight == 2.0),
    )
    assert rep.applied == ["body.belly.protrusion"]
    assert rep.flips_body == 0 and rep.flips_all == 0
    assert rep.new_degenerate_faces == 0
    assert rep.ok is True


def test_masculine_base_clamps_hyper_belly_at_one_with_warning(tmp_path, library):
    char = Character(
        name="Masc hyper",
        base={"body": "makehuman_hm08_masculine", "head": "af_head_neutral_v2"},
        sliders={"body.belly.protrusion": 2.0},
    )
    rep = build_character(char, library, out_path=tmp_path / "masc_hyper.glb",
                          strict=True, run_qa=False)
    assert rep.base_id == "makehuman_hm08_masculine"
    assert rep.applied == ["body.belly.protrusion"]
    assert rep.flips_body == 0 and rep.flips_all == 0 and rep.ok is True
    assert any("makehuman_hm08_masculine" in w and "clamped to 1.0" in w
               for w in rep.warnings)


def test_bara_combined_build_holds_the_fold_gate(tmp_path, library):
    char = Character(name="Bara", sliders={"body.build.bara_strongman": 1.0})
    rep = build_character(char, library, out_path=tmp_path / "bara.glb")
    assert rep.applied == ["body.build.bara_strongman"]
    assert rep.flips_body == 0
    assert rep.flips_all == 0
    assert rep.ok is True


def test_bara_components_sum_to_the_combined_build(tmp_path, library):
    """The three component builds at +1 must reproduce the combined
    target's geometry (BARA_PROOF: max deviation 0.020 cm)."""
    import core.geometry as geom

    base = library.bases.load("makehuman_hm08")
    total = base.positions.copy()
    for sid in ("body.build.muscle", "body.build.chest_width",
                "body.build.tissue_strongman"):
        rec = library.sliders.get(sid)
        fld = geom.load_instance(sid, rec.instances[base.id], base.id,
                                 base.n_verts, APP.parent)
        total = total + fld.at(1.0)
    rec = library.sliders.get("body.build.bara_strongman")
    fld = geom.load_instance(rec.id, rec.instances[base.id], base.id,
                             base.n_verts, APP.parent)
    combined = base.positions + fld.at(1.0)
    dev_cm = np.abs(total - combined).max() * 100
    assert dev_cm <= 0.03


def test_masculine_base_belly_instance(tmp_path, library):
    char = Character(name="Masc", base={"body": "makehuman_hm08_masculine",
                                        "head": "af_head_neutral_v2"},
                     sliders={"body.belly.protrusion": 1.0})
    rep = build_character(char, library, out_path=tmp_path / "m.glb")
    assert rep.base_id == "makehuman_hm08_masculine"
    assert rep.applied == ["body.belly.protrusion"]
    assert rep.flips_body == 0
    assert rep.flips_all == 0
    assert rep.ok is True


def test_sen_preset_evaluates_and_builds(tmp_path, library):
    """The Sen preset: every slider validates, the coupling layer
    resolves his tissue regionally, and the sliders that carry hm08
    geometry today (his definition values at their attenuated
    effective values, the neck/forearm correctives absent — Sen's
    vector predates them) apply without folding."""
    sen = Character.load(LIB / "presets" / "sen.afchar.json")
    report, effective = evaluate_character(sen, library)
    assert report.ok, report.errors
    assert effective.derived["tissue.level"] > 0.5  # strongman tissue load
    assert effective.derived["tissue.abdomen"] > effective.derived["tissue.forearm"]
    rep = build_character(sen, library, out_path=tmp_path / "sen.glb")
    assert "body.definition.traps_valleys" in rep.applied
    assert rep.flips_body == 0
    assert rep.flips_all == 0
    assert rep.ok is True
    # The HIMBO vocabulary majority is record-only for now — reported,
    # never silently dropped.
    assert len(rep.unapplied) > 20


def test_every_hm08_instance_holds_the_fold_gate_at_full_value(tmp_path, library):
    """The instance sweep: each slider carrying hm08 geometry, alone
    at +1, folds zero body faces (the packs are verified the same way
    by scripts/build_instance_packs.py at build time)."""
    swept = []
    for sid in library.sliders.ids():
        rec = library.sliders.get(sid)
        if "makehuman_hm08" not in (rec.instances or {}):
            continue
        char = Character(name=sid, sliders={sid: 1.0})
        rep = build_character(char, library, out_path=tmp_path / f"{sid}.glb",
                              run_qa=False)
        assert rep.applied == [sid]
        assert rep.flips_body == 0, f"{sid}: {rep.flips_body} flips, " \
                                    f"min dot {rep.min_body_dot}"
        assert rep.flips_all == 0, f"{sid}: {rep.flips_all} full-mesh flips"
        assert rep.ok is True
        swept.append(sid)
    assert swept == [
        "body.belly.protrusion", "body.build.bara_strongman",
        "body.build.chest_width", "body.build.muscle",
        "body.build.tissue_strongman", "body.definition.back",
        "body.definition.flat_abs", "body.definition.pecs_crease",
        "body.definition.traps_valleys", "body.forearm.mass",
        "body.neck.mass",
    ]


def test_unknown_slider_character_refuses_to_build(tmp_path, library):
    char = Character(sliders={"body.nope": 1.0})
    with pytest.raises(Exception):
        build_character(char, library, out_path=tmp_path / "x.glb")



def test_strict_build_checks_the_entire_mesh_fold_gate(tmp_path, library, monkeypatch):
    import core.build as build
    from core.bases import BasePackage
    from core.errors import GeometryError
    from core.geometry import InstanceField

    pos = np.array([
        [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0], [1.0, 0.0, 1.0], [0.0, 1.0, 1.0],
    ])
    tris = np.array([[0, 1, 2], [3, 4, 5]])
    synthetic = BasePackage(
        id="makehuman_hm08", record={}, positions=pos, triangles=tris,
        navel=0, body_end=3,
    )
    linear = np.zeros_like(synthetic.positions)
    # Mirror only helper/non-body vertices across X so body faces stay
    # untouched (0 body flips, 0 new degenerates) while non-body faces flip.
    linear[synthetic.body_end:, 0] = -2.0 * synthetic.positions[synthetic.body_end:, 0]
    monkeypatch.setattr(library.bases, "load", lambda _bid: synthetic)
    monkeypatch.setattr(
        build,
        "load_instance",
        lambda sid, inst, bid, n_verts, ws, variant=None, source_verts=None: InstanceField(sid, bid, linear),
    )
    char = Character(name="Full mesh gate", sliders={"body.belly.protrusion": 1.0})
    non_strict = build_character(
        char, library, out_path=tmp_path / "non_strict.glb",
        strict=False, run_qa=False,
    )
    assert non_strict.flips_body == 0
    assert non_strict.flips_all > 0
    assert non_strict.new_degenerate_faces == 0
    assert non_strict.ok is False
    assert any("Full-mesh fold gate:" in w for w in non_strict.warnings)
    with pytest.raises(GeometryError, match="full mesh"):
        build_character(char, library, out_path=tmp_path / "strict.glb",
                        strict=True, run_qa=False)


def test_build_character_returns_none_body_margin_when_body_mask_is_empty(tmp_path, library, monkeypatch):
    from core.bases import BasePackage

    pos = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]])
    tris = np.array([[0, 1, 2]])
    synthetic = BasePackage(
        id="synthetic", record={}, positions=pos, triangles=tris, navel=0, body_end=0
    )
    monkeypatch.setattr(library.bases, "load", lambda _bid: synthetic)
    rep = build_character(
        Character(name="No body faces"), library,
        out_path=tmp_path / "synthetic.glb", run_qa=False,
    )
    assert rep.flips_body == 0 and rep.flips_all == 0
    assert rep.min_body_dot is None
    assert rep.min_all_dot == pytest.approx(1.0)


def test_build_report_is_not_ok_when_non_body_faces_flip():
    from core.build import BuildReport

    report = BuildReport(character_id="test", base_id="base",
                         effective_sliders={}, flips_body=0, flips_all=1)
    assert report.ok is False


def test_build_report_is_not_ok_when_new_faces_collapse():
    from core.build import BuildReport

    report = BuildReport(character_id="test", base_id="base",
                         effective_sliders={}, flips_body=0, flips_all=0,
                         new_degenerate_faces=2)
    assert report.ok is False


def test_exported_glb_carries_single_body_shell_without_helpers(tmp_path, library):
    import json
    import struct

    glb_path = tmp_path / "body_only.glb"
    char = Character(name="Body only", sliders={"body.build.bara_strongman": 1.0})
    rep = build_character(char, library, out_path=glb_path, run_qa=False)
    assert rep.ok is True
    raw = glb_path.read_bytes()
    json_len, chunk_type = struct.unpack_from("<I4s", raw, 12)
    assert chunk_type == b"JSON"
    gltf = json.loads(raw[20:20 + json_len].decode("utf-8"))
    assert gltf["accessors"][0]["count"] == 13380
    assert gltf["accessors"][2]["count"] == 26756 * 3


def test_build_character_accepts_mpfb_target_with_helper_rows(tmp_path, library, monkeypatch):
    """A .target-only instance indexing MPFB's 19,158-vert mesh (helper
    rows up to 19,137) loads cleanly against the 13,380-vert body base
    via base.source_n_verts."""
    rec = library.sliders.get("body.neck.mass")
    target_only = {k: v for k, v in rec.instances["makehuman_hm08"].items() if k != "arrays"}
    monkeypatch.setitem(rec.instances, "makehuman_hm08", target_only)
    char = Character(name="Target fallback", sliders={"body.neck.mass": 1.0})
    rep = build_character(char, library, out_path=tmp_path / "neck_target.glb",
                          run_qa=False)
    assert rep.applied == ["body.neck.mass"]
    assert rep.flips_body == 0
    assert rep.flips_all == 0
    assert rep.ok is True


def test_uncapped_neck_over_full_muscle_still_fails_throat_fold_gate(tmp_path, library):
    """BRAND_BUILD.md §3: uncapped body.neck.mass = 0.90 over the full
    muscle recipe folds 3 true body throat faces and must fail BuildReport.ok,
    while the build-layer cap (0.30) holds the gate."""
    from core.errors import GeometryError

    brand = Character.load(LIB / "presets" / "brand.afchar.json")
    uncapped_sliders = dict(brand.sliders)
    uncapped_sliders.update({
        "body.build.muscle": 1.0,
        "body.build.chest_width": 1.0,
        "body.build.tissue_strongman": 0.45,
        "body.belly.protrusion": 0.30,
        "body.neck.mass": 0.90,
    })
    uncapped = Character(name="Brand uncapped", sliders=uncapped_sliders)
    rep_bad = build_character(uncapped, library,
                              out_path=tmp_path / "brand_uncapped.glb",
                              run_qa=False)
    assert rep_bad.flips_body == 3
    assert rep_bad.flips_all == 3
    assert rep_bad.ok is False
    with pytest.raises(GeometryError, match="full mesh"):
        build_character(uncapped, library,
                        out_path=tmp_path / "brand_strict.glb",
                        strict=True, run_qa=False)

    capped_sliders = dict(uncapped_sliders, **{"body.neck.mass": 0.30})
    capped = Character(name="Brand capped", sliders=capped_sliders)
    rep_ok = build_character(capped, library,
                             out_path=tmp_path / "brand_capped.glb",
                             run_qa=False)
    assert rep_ok.flips_body == 0
    assert rep_ok.flips_all == 0
    assert rep_ok.ok is True
