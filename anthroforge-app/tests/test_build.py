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
    rep = build_character(char, library, out_path=tmp_path / "belly.glb", allow_study_tier=True)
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
                          belly_variant="contact", allow_study_tier=True)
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
        allow_study_tier=True,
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
                          strict=True, allow_study_tier=True, run_qa=False)
    assert rep.base_id == "makehuman_hm08_masculine"
    assert rep.applied == ["body.belly.protrusion"]
    assert rep.flips_body == 0 and rep.flips_all == 0 and rep.ok is True
    assert any("makehuman_hm08_masculine" in w and "clamped to 1.0" in w
               for w in rep.warnings)


def test_bara_combined_build_holds_the_fold_gate(tmp_path, library):
    char = Character(name="Bara", sliders={"body.build.bara_strongman": 1.0})
    rep = build_character(char, library, out_path=tmp_path / "bara.glb", allow_study_tier=True)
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
    rep = build_character(char, library, out_path=tmp_path / "m.glb", allow_study_tier=True)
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
    rep = build_character(sen, library, out_path=tmp_path / "sen.glb", allow_study_tier=True)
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
                              allow_study_tier=True, run_qa=False)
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


def test_build_refuses_to_silently_drop_selected_parts(tmp_path, library):
    from core.errors import ValidationError

    char = Character(
        name="Part assembly guard",
        parts=[{"slot": "pelvis.genital", "part": "anatomy.example"}],
    )
    output = tmp_path / "incomplete.glb"
    with pytest.raises(ValidationError, match="anatomy.example"):
        build_character(char, library, out_path=output, run_qa=False)
    assert not output.exists()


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
        strict=False, allow_study_tier=True, run_qa=False,
    )
    assert non_strict.flips_body == 0
    assert non_strict.flips_all > 0
    assert non_strict.new_degenerate_faces == 0
    assert non_strict.ok is False
    assert any("Full-mesh fold gate:" in w for w in non_strict.warnings)
    with pytest.raises(GeometryError, match="full mesh"):
        build_character(char, library, out_path=tmp_path / "strict.glb",
                        strict=True, allow_study_tier=True, run_qa=False)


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


def test_all_18_presets_export_upright_outward_with_pbr_material(tmp_path, library):
    import sys

    sys.path.insert(0, str(APP.parent / "anthroforge-v2" / "qa-gauntlet"))
    import validate_glb as v1

    preset_files = sorted((LIB / "presets").glob("*.afchar.json"))
    assert len(preset_files) == 18
    for pf in preset_files:
        char = Character.load(pf)
        out = tmp_path / f"{pf.stem}.glb"
        rep = build_character(char, library, out_path=out, allow_study_tier=True, run_qa=True)
        assert rep.flips_body == 0
        assert rep.body_volume_m3 is not None and rep.body_volume_m3 > 0.05
        assert rep.qa is not None and rep.qa["blocked"] is False
        assert rep.qa["negative_volume_components"] == 0
        if char.body_plan == "plan.biped":
            assert rep.qa["up_axis"] == "Y" and rep.qa["upright_y"] is True

        base = library.bases.load(rep.base_id)
        gltf, binbuf = v1.parse_glb(str(out))
        if char.body_plan == "plan.biped":
            nrm = v1.read_accessor(gltf, binbuf, 1)
            # Remap canonical navel vertex index through rest-pose HM08 neck trim
            from core.geometry import export_positions
            from core.rig import trim_body_for_anthro_head
    
            base_yup = export_positions(base.positions).astype(np.float64, copy=True)
            base_yup[:, 1] -= float(base.positions[:, 2].min())
            used_v, _, _ = trim_body_for_anthro_head(base_yup, base.triangles, base.body_end)
            navel_idx = int(np.searchsorted(used_v, base.navel))
            assert used_v[navel_idx] == base.navel
            # Staged tissue/power-belly fields curve the abdomen, so navel normal
            # tilts upward while remaining strongly outward (+Z, never inverted -Z).
            assert float(nrm[navel_idx, 2]) > 0.70
        mats = gltf.get("materials", [])
        if (char.fur or {}).get("profile"):
            assert len(mats) >= 6
            fur_mats = [m for m in mats if m.get("name") == "fur_card"]
            non_fur_mats = [m for m in mats if m.get("name") != "fur_card"]
            assert len(fur_mats) == 1 and fur_mats[0].get("doubleSided") is True
            assert len(non_fur_mats) >= 5 and all(m.get("doubleSided") is False for m in non_fur_mats)
        else:
            assert len(mats) >= 5 and all(m.get("doubleSided") is False for m in mats)


def test_run_qa_gauntlet_blocks_synthetic_inside_out_core_glb(tmp_path, library, monkeypatch):
    import core.build as build
    from core.build import BuildReport, run_qa_gauntlet
    from core.errors import GeometryError
    from core.geometry import write_glb

    base = library.bases.load("makehuman_hm08")
    # Reversing mh_tris produces an inside-out closed body shell inside the same
    # primitive as hm08's open helper geometry (primitive boundary_edges > 0)
    # while still having 0 relative flips if base & target share the inversion.
    inverted_glb = write_glb(
        tmp_path / "inside_out_core.glb",
        base.positions,
        base.triangles[:, [0, 2, 1]],
    )
    qa = run_qa_gauntlet(inverted_glb)
    assert qa is not None
    assert qa["negative_volume_components"] > 0
    assert qa["status"]["winding"] == "fail"
    assert qa["blocked"] is True

    bad_report = BuildReport(
        character_id="inv", base_id=base.id, effective_sliders={},
        flips_body=0, flips_all=0, body_volume_m3=-0.0549, qa=qa,
    )
    assert bad_report.ok is False

    monkeypatch.setattr(build, "signed_volume", lambda *a, **kw: -0.0549)
    with pytest.raises(GeometryError, match="body signed volume"):
        build_character(
            Character(name="Strict inverted"),
            library,
            out_path=tmp_path / "strict_inv.glb",
            strict=True,
            run_qa=False,
        )


def _write_custom_glb(path: Path, gltf: dict, bin_blob: bytes) -> Path:
    import json
    import struct

    raw_json = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_blob = raw_json + b" " * (-len(raw_json) % 4)
    bin_padded = bin_blob + b"\x00" * (-len(bin_blob) % 4)
    total = 12 + 8 + len(json_blob) + 8 + len(bin_padded)
    with path.open("wb") as fh:
        fh.write(struct.pack("<4sII", b"glTF", 2, total))
        fh.write(struct.pack("<I4s", len(json_blob), b"JSON"))
        fh.write(json_blob)
        fh.write(struct.pack("<I4s", len(bin_padded), b"BIN\x00"))
        fh.write(bin_padded)
    return path


def test_qa_roles_degenerate_threshold_multinode_and_repaired_assets(tmp_path):
    import sys

    v2_root = APP.parent / "anthroforge-v2"
    sys.path.insert(0, str(v2_root / "qa-gauntlet"))
    import validate_glb as v1

    # 1. Rebuilt offline character GLBs pass avatar-role QA upright on +Y
    for rel in (
        "characters/brand/brand_body.glb",
        "characters/jorge/jorge_body.glb",
        "characters/pyn/pyn_composed.glb",
    ):
        rep = v1.validate(str(v2_root / rel), role="avatar")
        assert rep["up_axis"] == "Y" and rep["upright_y"] is True
        assert rep["negative_volume_components"] == 0
        assert rep["winding_conflicts"] == 0
        assert rep["signed_volume_m3"] > 0.04
        assert all(v != "fail" for v in rep["status"].values()), rep

    # 2. Repaired modular part GLBs pass part-role QA
    for rel in (
        "parts-lab/kaleaon-anatomy/kaleaon_anatomy_parts.glb",
        "model-craft/b11-handsfeet/parts/paw_hand_r.glb",
        "model-craft/b11-handsfeet/parts/paw_foot_digi_r.glb",
        "model-craft/b13-digitigrade/parts/legs_digitigrade.R.glb",
        "model-craft/b13-digitigrade/parts/legs_digitigrade.L.glb",
        "model-craft/b13-digitigrade/parts/legs_digitigrade_pair.glb",
    ):
        rep = v1.validate(str(v2_root / rel), role="part")
        assert rep["negative_volume_components"] == 0
        assert rep["winding_conflicts"] == 0
        assert rep["degenerate_triangles"] == 0
        assert all(v != "fail" for v in rep["status"].values()), f"{rel}: {rep['status']}"

    # 3. Degenerate triangle 0.1% threshold: 1/1000 warns, 2/1000 fails
    for n_degen, expected in ((1, "warn"), (2, "fail")):
        n_good = 1000 - n_degen
        good = np.tile(
            np.array([[0.0, 0.0, 0.0], [0.2, 0.0, 0.0], [0.0, 0.2, 0.0]], dtype=np.float32),
            (n_good, 1),
        )
        deg = np.zeros((n_degen * 3, 3), dtype=np.float32)
        pos = np.vstack([good, deg])
        raw = pos.tobytes()
        gltf = {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "buffers": [{"byteLength": len(raw)}],
            "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(raw)}],
            "accessors": [{
                "bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3",
            }],
        }
        p = _write_custom_glb(tmp_path / f"degen_{n_degen}.glb", gltf, raw)
        r = v1.validate(str(p), role="part")
        assert r["status"]["geometry"] == expected

    # 4. Multi-node world transforms: second node mirrors a closed tetrahedron (det < 0)
    tet_pos = np.array([
        [0.0, 0.0, 0.0],
        [0.2, 0.0, 0.0],
        [0.0, 0.2, 0.0],
        [0.0, 0.0, 0.2],
    ], dtype=np.float32)
    tet_idx = np.array([
        [0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2],
    ], dtype=np.uint32)
    pos_b = tet_pos.tobytes()
    idx_b = tet_idx.tobytes()
    gltf_mn = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0, 1]}],
        "nodes": [
            {"mesh": 0, "translation": [0.0, 0.0, 0.0]},
            {"mesh": 0, "translation": [1.0, 0.0, 0.0], "scale": [-1.0, 1.0, 1.0]},
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [{"byteLength": len(pos_b) + len(idx_b)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_b)},
            {"buffer": 0, "byteOffset": len(pos_b), "byteLength": len(idx_b)},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5125, "count": 12, "type": "SCALAR"},
        ],
    }
    mn_path = _write_custom_glb(tmp_path / "multinode.glb", gltf_mn, pos_b + idx_b)
    r_mn = v1.validate(str(mn_path), role="part")
    assert r_mn["mesh_instances"] == 2
    assert r_mn["bbox_dims_m"][0] == pytest.approx(1.0, abs=1e-3)
    assert r_mn["closed_components"] == 2
    assert r_mn["negative_volume_components"] == 1
    assert r_mn["status"]["winding"] == "fail"

    # 5. Import role never fails contract on foreign skeletons (and reference VRMs if present)
    j0 = np.zeros((4, 4), dtype=np.uint8)
    w0 = np.array([[1.0, 0.0, 0.0, 0.0]] * 4, dtype=np.float32)
    ibm = np.eye(4, dtype=np.float32)
    blob = pos_b + idx_b + j0.tobytes() + w0.tobytes() + ibm.tobytes()
    off1 = len(pos_b)
    off2 = off1 + len(idx_b)
    off3 = off2 + len(j0.tobytes())
    off4 = off3 + len(w0.tobytes())
    gltf_imp = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0, 1]}],
        "nodes": [{"mesh": 0, "skin": 0}, {"name": "J_Bip_C_Hips"}],
        "skins": [{"joints": [1], "inverseBindMatrices": 4}],
        "meshes": [{"primitives": [{
            "attributes": {"POSITION": 0, "JOINTS_0": 2, "WEIGHTS_0": 3},
            "indices": 1,
        }]}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_b)},
            {"buffer": 0, "byteOffset": off1, "byteLength": len(idx_b)},
            {"buffer": 0, "byteOffset": off2, "byteLength": len(j0.tobytes())},
            {"buffer": 0, "byteOffset": off3, "byteLength": len(w0.tobytes())},
            {"buffer": 0, "byteOffset": off4, "byteLength": len(ibm.tobytes())},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5125, "count": 12, "type": "SCALAR"},
            {"bufferView": 2, "componentType": 5121, "count": 4, "type": "VEC4"},
            {"bufferView": 3, "componentType": 5126, "count": 4, "type": "VEC4"},
            {"bufferView": 4, "componentType": 5126, "count": 1, "type": "MAT4"},
        ],
    }
    imp_path = _write_custom_glb(tmp_path / "foreign_rig.vrm", gltf_imp, blob)
    assert v1.validate(str(imp_path), role="avatar")["status"]["contract"] == "fail"
    assert v1.validate(str(imp_path), role="import")["status"]["contract"] == "warn"

    models_dir = APP.parent.parent / "anthroforge-models"
    if models_dir.is_dir():
        vrms = sorted(models_dir.rglob("*.vrm"))
        assert len(vrms) >= 5
        for vp in vrms:
            rv = v1.validate(str(vp), role="import")
            assert rv["status"]["contract"] != "fail", f"{vp}: {rv['status']}"
            if vp.name == "maromage_01.vrm":
                assert all(v != "fail" for v in rv["status"].values())


def test_validate_glb2_open_plus_closed_winding_and_fur_card_memory(tmp_path):
    import sys
    import tracemalloc
    from core.geometry import write_glb

    v2_root = APP.parent / "anthroforge-v2"
    sys.path.insert(0, str(v2_root / "model-craft" / "b3-qa"))
    import validate_glb2 as v2

    # 1. Inside-out closed tetrahedron + disconnected open triangle in one primitive
    pos = np.array([
        [0.0, 0.0, 0.0],
        [0.2, 0.0, 0.0],
        [0.0, 0.2, 0.0],
        [0.0, 0.0, 0.2],
        [0.5, 0.0, 0.0],
        [0.6, 0.0, 0.0],
        [0.5, 0.1, 0.0],
    ], dtype=np.float64)
    # Note: write_glb swaps axes [0, 2, 1], so choose indices that invert after swap
    tris = np.array([
        [0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2],  # closed shell -> inverted after [0,2,1]
        [4, 5, 6],                                   # open card -> boundary_edges = 3
    ], dtype=np.int64)
    mixed = write_glb(tmp_path / "open_plus_closed.glb", pos, tris)
    rep_mix = v2.validate2(str(mixed))
    assert rep_mix["topology"]["boundary_edges"] == 3
    assert rep_mix["winding"]["closed_components"] == 1
    assert rep_mix["winding"]["negative_volume_components"] == 1
    assert rep_mix["status2"]["winding"] == "fail"

    # 2. Fur-card UV overlap runs with LITE=False in < 64 MiB
    assert v2.LITE is False
    for rel in (
        "characters/sen/fur_cards_sen_lod0.glb",
        "fur-prototype/fur_cards_lod0.glb",
    ):
        tracemalloc.start()
        rep = v2.validate2(str(v2_root / rel))
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert rep["parses"] is True and rep["lite"] is False
        assert peak < 64 * 1024 * 1024, f"{rel}: peak {peak / (1024 * 1024):.2f} MiB"
        assert (rep["uv"]["overlap_estimate_area_weighted"] or 0.0) > 0.99
        assert all(v != "fail" for v in rep["status2"].values())



def test_exported_glb_carries_single_body_shell_without_helpers(tmp_path, library):
    import json
    import struct

    glb_path = tmp_path / "body_only.glb"
    char = Character(name="Body only", sliders={"body.build.bara_strongman": 1.0})
    rep = build_character(char, library, out_path=glb_path, allow_study_tier=True, run_qa=False)
    assert rep.ok is True
    raw = glb_path.read_bytes()
    json_len, chunk_type = struct.unpack_from("<I4s", raw, 12)
    assert chunk_type == b"JSON"
    gltf = json.loads(raw[20:20 + json_len].decode("utf-8"))
    prims = gltf["meshes"][0]["primitives"]
    assert len(prims) == 1
    prim = prims[0]
    # Multi-mesh anthro head is active by default, so HM08 head vertices above
    # the neck cut and MakeHuman helper islands are both stripped (18,338 tris, 9,193 verts).
    assert gltf["accessors"][prim["indices"]]["count"] == 18338 * 3
    pos_acc = gltf["accessors"][prim["attributes"]["POSITION"]]
    bv = gltf["bufferViews"][pos_acc["bufferView"]]
    bin_blob = raw[20 + json_len + 8:]
    off = bv.get("byteOffset", 0) + pos_acc.get("byteOffset", 0)
    pos = np.frombuffer(bin_blob, dtype="<f4", count=pos_acc["count"] * 3, offset=off).reshape(-1, 3)
    # UV seam splitting duplicates seam wedges without reintroducing helper islands
    assert pos_acc["count"] >= 9193
    assert len(np.unique(np.round(pos, 5), axis=0)) == 9193


def test_build_character_accepts_mpfb_target_with_helper_rows(tmp_path, library, monkeypatch):
    """A .target-only instance indexing MPFB's 19,158-vert mesh (helper
    rows up to 19,137) loads cleanly against the 13,380-vert body base
    via base.source_n_verts."""
    rec = library.sliders.get("body.neck.mass")
    target_only = {k: v for k, v in rec.instances["makehuman_hm08"].items() if k != "arrays"}
    monkeypatch.setitem(rec.instances, "makehuman_hm08", target_only)
    char = Character(name="Target fallback", sliders={"body.neck.mass": 1.0})
    rep = build_character(char, library, out_path=tmp_path / "neck_target.glb",
                          allow_study_tier=True, run_qa=False)
    assert rep.applied == ["body.neck.mass"]
    assert rep.flips_body == 0
    assert rep.flips_all == 0
    assert rep.ok is True


def test_uncapped_neck_over_full_muscle_still_fails_throat_fold_gate(tmp_path, library):
    """BRAND_BUILD.md §3: raw uncapped body.neck.mass = 0.90 over the full
    muscle recipe folds 3 true body throat faces (proving helper-stripping
    did not hide them), while staged build_character with per-stage repair_inc
    and the build-layer cap (0.30) both hold the fold gate."""
    from core.build import WORKSPACE_ROOT
    from core.geometry import count_flips, load_instance

    brand = Character.load(LIB / "presets" / "brand.afchar.json")
    uncapped_sliders = dict(brand.sliders)
    uncapped_sliders.update({
        "body.build.muscle": 1.0,
        "body.build.chest_width": 1.0,
        "body.build.tissue_strongman": 0.45,
        "body.belly.protrusion": 0.30,
        "body.neck.mass": 0.90,
    })
    # Raw un-repaired summation still exhibits the 3 true body throat flips.
    base = library.bases.load("makehuman_hm08")
    _, eff = evaluate_character(Character(name="Brand raw", sliders=uncapped_sliders), library)
    raw_pos = base.positions.copy()
    for sid, val in sorted(eff.sliders.items()):
        if abs(val) < 1e-12:
            continue
        rec = library.sliders.find(sid)
        inst = (rec.instances or {}).get(base.id) if rec else None
        if inst is not None:
            fld = load_instance(sid, inst, base.id, base.n_verts, WORKSPACE_ROOT,
                                source_verts=base.source_n_verts)
            raw_pos = raw_pos + fld.at(val)
    assert count_flips(base.positions, raw_pos, base.triangles, base.body_face_mask) == 3

    # Staged composition with per-stage repair_inc repairs the throat crease cleanly.
    uncapped = Character(name="Brand uncapped", sliders=uncapped_sliders)
    rep_repaired = build_character(uncapped, library,
                                   out_path=tmp_path / "brand_uncapped.glb",
                                   strict=True, allow_study_tier=True, run_qa=False)
    assert rep_repaired.flips_body == 0
    assert rep_repaired.flips_all == 0
    assert rep_repaired.ok is True

    capped_sliders = dict(uncapped_sliders, **{"body.neck.mass": 0.30})
    capped = Character(name="Brand capped", sliders=capped_sliders)
    rep_ok = build_character(capped, library,
                             out_path=tmp_path / "brand_capped.glb",
                             allow_study_tier=True, run_qa=False)
    assert rep_ok.flips_body == 0
    assert rep_ok.flips_all == 0
    assert rep_ok.ok is True


def test_build_character_deduplicates_safe_and_range_warnings(tmp_path, library):
    # head.brow.projection=-48.0 emits the same safe-band warning in both
    # Character.validate() and effective_sliders(); build_character must keep
    # each warning once in order.
    char = Character(
        name="Safe band dedup",
        sliders={
            "head.brow.projection": -48.0,
            "body.belly.protrusion": -0.5,
        },
    )
    rep = build_character(
        char, library, out_path=tmp_path / "dedup.glb", run_qa=False
    )
    safe_warns = [w for w in rep.warnings if "outside the safe range" in w]
    range_warns = [w for w in rep.warnings if "below range min 0.0; clamped to 0.0" in w]
    assert len(safe_warns) == 1
    assert len(range_warns) == 1
    assert len(rep.warnings) == len(set(rep.warnings))


@pytest.mark.parametrize(
    "base_id,variant,expected_margin",
    [
        ("makehuman_hm08", None, 0.00176862),
        ("makehuman_hm08", "contact", 0.0000311),
        ("makehuman_hm08_masculine", None, None),
    ],
)
def test_build_character_preserves_bit_exact_float64_belly_margins(
    tmp_path, library, base_id, variant, expected_margin
):
    from core.geometry import load_instance

    base = library.bases.load(base_id)
    rec = library.sliders.get("body.belly.protrusion")
    fld = load_instance(
        rec.id, rec.instances[base.id], base.id, base.n_verts, APP.parent, variant=variant
    )
    deformed = base.positions + fld.at(1.0)

    def _ref_normals(pos: np.ndarray, tris: np.ndarray) -> np.ndarray:
        v0 = pos[tris[:, 0]]
        cross = np.cross(pos[tris[:, 1]] - v0, pos[tris[:, 2]] - v0)
        ln = np.sqrt(np.einsum("ij,ij->i", cross, cross))[:, None]
        return np.divide(cross, ln, out=np.zeros_like(cross), where=ln > 0.0)

    ref_dots = np.einsum("ij,ij->i", _ref_normals(base.positions, base.triangles), _ref_normals(deformed, base.triangles))
    ref_min_body = float(ref_dots[base.body_face_mask].min())
    ref_min_all = float(ref_dots.min())

    char = Character(
        name=f"Margin {base_id} {variant}",
        base={"body": base_id, "head": "af_head_neutral_v2"},
        sliders={"body.belly.protrusion": 1.0},
    )
    rep = build_character(
        char,
        library,
        out_path=tmp_path / f"margin_{base_id}_{variant}.glb",
        belly_variant=variant,
        allow_study_tier=True,
        run_qa=False,
    )
    assert rep.flips_body == 0 and rep.flips_all == 0
    assert rep.min_body_dot == ref_min_body
    assert rep.min_all_dot == ref_min_all
    if expected_margin is not None:
        assert rep.min_body_dot == pytest.approx(expected_margin, abs=1e-6)


def test_build_character_executes_single_fused_normal_pass_and_preserves_count_flips_hook(
    tmp_path, library, monkeypatch
):
    import inspect
    import core.build as build
    import core.geometry as geom

    base = library.bases.load("makehuman_hm08")
    # Warm cached immutable base and neutral head invariants before measuring the build pass count.
    _ = base.face_normals
    _ = base.body_face_mask

    char = Character(
        name="Single pass",
        base={"body": "makehuman_hm08", "head": "af_head_neutral_v2"},
        sliders={"body.belly.protrusion": 1.0},
    )
    build_character(
        char,
        library,
        out_path=tmp_path / "warmup.glb",
        allow_study_tier=True,
        run_qa=False,
    )

    fused_calls = 0
    normal_cross_callers: list[str] = []
    orig_fused = build.face_normals_and_degeneracy
    orig_cross = geom._cross3

    def _spy_fused(*args, **kwargs):
        nonlocal fused_calls
        fused_calls += 1
        return orig_fused(*args, **kwargs)

    def _spy_cross(*args, **kwargs):
        caller = inspect.currentframe().f_back.f_code.co_name
        if caller not in ("signed_volume", "compute_tangents"):
            normal_cross_callers.append(caller)
        return orig_cross(*args, **kwargs)

    monkeypatch.setattr(build, "face_normals_and_degeneracy", _spy_fused)
    monkeypatch.setattr(geom, "_cross3", _spy_cross)

    rep = build_character(
        char,
        library,
        out_path=tmp_path / "single_pass.glb",
        allow_study_tier=True,
        run_qa=False,
    )
    assert rep.ok is True
    assert fused_calls == 1
    assert normal_cross_callers == ["face_normals_and_degeneracy"]

    # Verify the count_flips monkeypatch hook in core.build remains active.
    monkeypatch.setattr(build, "count_flips", lambda *args, **kwargs: 7)
    rep_hook = build_character(
        char,
        library,
        out_path=tmp_path / "hook.glb",
        allow_study_tier=True,
        allow_broken=True,
        run_qa=False,
    )
    assert rep_hook.flips_body == 7
    assert rep_hook.flips_all == 7
    assert rep_hook.ok is False


def test_analyze_primitive_components_shells_conflicts_nonmanifold_and_fallbacks(monkeypatch):
    import sys

    v2_root = APP.parent / "anthroforge-v2"
    qa_dir = str(v2_root / "qa-gauntlet")
    if qa_dir not in sys.path:
        sys.path.insert(0, qa_dir)
    import validate_glb as v1

    # Helper: outward-oriented tetrahedron with volume = (0.2^3)/6 = 1/750 m^3
    tet_pos = np.array([
        [0.0, 0.0, 0.0],
        [0.2, 0.0, 0.0],
        [0.0, 0.2, 0.0],
        [0.0, 0.0, 0.2],
    ], dtype=np.float64)
    tet_tris = np.array([
        [0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2],
    ], dtype=np.int64)
    tet_vol = (0.2 ** 3) / 6.0

    # 1. Empty, non-finite, and all-degenerate welded inputs
    zero_expected = {
        "components": 0,
        "closed_components": 0,
        "negative_volume_components": 0,
        "boundary_edges": 0,
        "nonmanifold_edges": 0,
        "winding_conflicts": 0,
        "signed_volume_m3": 0.0,
    }
    assert v1.analyze_primitive_components(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64)) == zero_expected
    nan_pos = tet_pos.copy()
    nan_pos[0, 0] = np.nan
    assert v1.analyze_primitive_components(nan_pos, tet_tris) == zero_expected
    degen_pos = np.array([[0.0, 0.0, 0.0], [1e-9, 0.0, 0.0], [0.0, 1e-9, 0.0]], dtype=np.float64)
    assert v1.analyze_primitive_components(degen_pos, np.array([[0, 1, 2]], dtype=np.int64)) == zero_expected

    # 2. Open-plus-closed shells including a mirrored (negative-volume) closed tetrahedron
    #    plus seam-split duplicate vertices on the positive shell
    pos_open = np.array([
        [3.0, 0.0, 0.0],
        [3.5, 0.0, 0.0],
        [3.0, 0.5, 0.0],
    ], dtype=np.float64)
    tris_open = np.array([[0, 1, 2]], dtype=np.int64)

    # Duplicate vertex 0 with sub-tolerance jitter to exercise stable mergesort representative welding
    pos_closed_pos = np.vstack([tet_pos, tet_pos[0:1] + 1e-9])
    tris_closed_pos = np.array([
        [0, 2, 1], [4, 1, 3], [1, 2, 3], [4, 3, 2],
    ], dtype=np.int64)

    # Mirrored tetrahedron (scale [-1, 1, 1] + translate [+1.5, 0, 0], scaled 2x so net volume != 0)
    pos_closed_neg = (tet_pos * np.array([-2.0, 2.0, 2.0])) + np.array([1.5, 0.0, 0.0])
    tris_closed_neg = tet_tris.copy()

    combined_pos = np.vstack([pos_closed_pos, pos_closed_neg, pos_open])
    off1 = len(pos_closed_pos)
    off2 = off1 + len(pos_closed_neg)
    combined_tris = np.vstack([tris_closed_pos, tris_closed_neg + off1, tris_open + off2])

    res_mixed = v1.analyze_primitive_components(combined_pos, combined_tris)
    assert res_mixed["components"] == 3
    assert res_mixed["closed_components"] == 2
    assert res_mixed["negative_volume_components"] == 1
    assert res_mixed["boundary_edges"] == 3
    assert res_mixed["nonmanifold_edges"] == 0
    assert res_mixed["winding_conflicts"] == 0
    # Signed volume includes only the two closed shells (+1*tet_vol - 8*tet_vol = -7*tet_vol)
    assert res_mixed["signed_volume_m3"] == pytest.approx(tet_vol - 8.0 * tet_vol, rel=1e-12)

    # 3. Open-only primitive skips volume math and returns 0.0 signed volume
    res_open_only = v1.analyze_primitive_components(pos_open, tris_open)
    assert res_open_only["components"] == 1
    assert res_open_only["closed_components"] == 0
    assert res_open_only["negative_volume_components"] == 0
    assert res_open_only["boundary_edges"] == 3
    assert res_open_only["signed_volume_m3"] == 0.0

    # 4. Winding conflicts (duplicate directed edge) and nonmanifold edge (3 tris on one edge)
    fan_pos = np.array([
        [0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, -1.0, 0.0],
        [0.0, 0.0, 1.0],
    ], dtype=np.float64)
    # All three triangles share undirected edge (0, 1) with the SAME directed edge (0 -> 1):
    # - 1 nonmanifold edge (count == 3 > 2)
    # - 1 distinct conflicting directed edge (0 -> 1 appears 3 times -> counts as 1 conflict)
    # - 6 boundary edges: (1,2),(2,0),(1,3),(3,0),(1,4),(4,0)
    fan_tris = np.array([
        [0, 1, 2],
        [0, 1, 3],
        [0, 1, 4],
    ], dtype=np.int64)
    res_fan = v1.analyze_primitive_components(fan_pos, fan_tris)
    assert res_fan["components"] == 1
    assert res_fan["closed_components"] == 0
    assert res_fan["nonmanifold_edges"] == 1
    assert res_fan["winding_conflicts"] == 1
    assert res_fan["boundary_edges"] == 6

    # 5. Integer-packing overflow fallbacks
    # 5a. Natural coordinate-span overflow: span_x * span_y * span_z >= 2**62
    #     At 2e4 m with weld_tol=1e-6, each axis span is ~2e10 so span_x*span_y*span_z ~8e30 >> 2**62
    far_offset = np.array([2e4, 2e4, 2e4], dtype=np.float64)
    far_pos = np.vstack([tet_pos, tet_pos + far_offset])
    far_tris = np.vstack([tet_tris, tet_tris + 4])
    res_far = v1.analyze_primitive_components(far_pos, far_tris)
    assert res_far["components"] == 2
    assert res_far["closed_components"] == 2
    assert res_far["negative_volume_components"] == 0
    assert res_far["boundary_edges"] == 0
    assert res_far["nonmanifold_edges"] == 0
    assert res_far["winding_conflicts"] == 0
    assert res_far["signed_volume_m3"] == pytest.approx(2.0 * tet_vol, rel=1e-9)

    # 5b. Force vertex-weld fallback, edge-key fallback, and both simultaneously on a
    #     complex primitive (mixed shells + nonmanifold + winding conflicts)
    all_pos = np.vstack([combined_pos, fan_pos + np.array([10.0, 0.0, 0.0])])
    all_tris = np.vstack([combined_tris, fan_tris + len(combined_pos)])
    res_packed = v1.analyze_primitive_components(all_pos, all_tris)

    with monkeypatch.context() as mp:
        mp.setattr(v1, "_MAX_WELD_SPAN_PRODUCT", 0)
        res_weld_fb = v1.analyze_primitive_components(all_pos, all_tris)
    with monkeypatch.context() as mp:
        mp.setattr(v1, "_MAX_EDGE_KEY_BITS", 0)
        res_edge_fb = v1.analyze_primitive_components(all_pos, all_tris)
    with monkeypatch.context() as mp:
        mp.setattr(v1, "_MAX_WELD_SPAN_PRODUCT", 0)
        mp.setattr(v1, "_MAX_EDGE_KEY_BITS", 0)
        res_both_fb = v1.analyze_primitive_components(all_pos, all_tris)

    for label, fb in [("weld_fb", res_weld_fb), ("edge_fb", res_edge_fb), ("both_fb", res_both_fb)]:
        for k in res_packed:
            if isinstance(res_packed[k], float):
                assert fb[k] == pytest.approx(res_packed[k], rel=1e-12, abs=1e-15), f"{label}.{k}"
            else:
                assert fb[k] == res_packed[k], f"{label}.{k}"

