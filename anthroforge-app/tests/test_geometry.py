"""Geometry layer: .target parsing (units/axes), instance loading,
the gravity-coupled decomposition, GLB writing, and the fold gate.

The navel assertions are grounded in the proof lineage's own QA
(first-proof GRAVITY_V5.md v5.1 addendum): at belly +1 the navel moves
forward 11.14 cm / down 6.99 cm (numpy) — the numbers that pin the
.target unit/axis convention.
"""

from pathlib import Path

import numpy as np
import pytest

from core.bases import BaseRegistry
from core.errors import GeometryError
from core.geometry import (
    count_degenerate_faces,
    count_flips,
    degenerate_face_mask,
    face_normals,
    face_normals_and_degeneracy,
    fmt,
    load_instance,
    parse_target,
    write_glb,
    write_target,
)
from core.sliders import SliderRegistry

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
LIB = APP / "library"


@pytest.fixture(scope="module")
def bases():
    return BaseRegistry(LIB / "bases")


@pytest.fixture(scope="module")
def registry():
    return SliderRegistry.from_folder(LIB / "sliders")


def test_target_units_and_axes_at_the_navel(bases, registry):
    base = bases.load("makehuman_hm08")
    rec = registry.get("body.belly.protrusion")
    fld = load_instance(rec.id, rec.instances["makehuman_hm08"],
                        base.id, base.n_verts, WS)
    disp = fld.at(1.0)[base.navel]
    # stored axes: [width, depth(+forward), height(+up)]
    assert disp[1] == pytest.approx(0.1114, abs=0.004)   # forward 11.14 cm
    assert disp[2] == pytest.approx(-0.0699, abs=0.004)  # down 6.99 cm
    assert abs(disp[0]) < 0.03                           # near the midline


def test_gravity_decomposition_is_not_linear(bases, registry):
    """shape(w) = w*LIN + sign(w)|w|^2 * SAG: at w=0.5 the sag term
    contributes a quarter of its +1 weight, so the field differs from
    a naive 0.5 * combined — by exactly the sag share."""
    base = bases.load("makehuman_hm08")
    rec = registry.get("body.belly.protrusion")
    fld = load_instance(rec.id, rec.instances["makehuman_hm08"],
                        base.id, base.n_verts, WS)
    assert fld.sag is not None and fld.gamma == 2.0
    half = fld.at(0.5)
    naive = 0.5 * fld.at(1.0)
    expect = naive - 0.25 * fld.sag  # 0.5*SAG linear share vs 0.25 actual
    assert np.allclose(half, expect)
    assert not np.allclose(half, naive)


def test_contact_variant_swaps_the_combined_field(bases, registry):
    base = bases.load("makehuman_hm08")
    rec = registry.get("body.belly.protrusion")
    plain = load_instance(rec.id, rec.instances["makehuman_hm08"],
                          base.id, base.n_verts, WS)
    contact = load_instance(rec.id, rec.instances["makehuman_hm08"],
                            base.id, base.n_verts, WS, variant="contact")
    assert not np.allclose(plain.at(1.0), contact.at(1.0))
    assert np.allclose(plain.sag, contact.sag)  # same v3 sag decomposition
    with pytest.raises(GeometryError, match="unknown instance variant"):
        load_instance(rec.id, rec.instances["makehuman_hm08"],
                      base.id, base.n_verts, WS, variant="nope")


def test_sag_applies_only_above_zero(bases, registry):
    base = bases.load("makehuman_hm08")
    rec = registry.get("body.belly.protrusion")
    fld = load_instance(rec.id, rec.instances["makehuman_hm08"],
                        base.id, base.n_verts, WS)
    neg = fld.at(-0.5)
    assert np.allclose(neg, -0.5 * fld.linear)
    assert not np.allclose(neg, -0.5 * fld.linear - 0.25 * fld.sag)


def test_hyper_segment_and_contact_keys_evaluate_fold_free(bases, registry):
    base = bases.load("makehuman_hm08")
    rec = registry.get("body.belly.protrusion")
    plain = load_instance(rec.id, rec.instances["makehuman_hm08"],
                          base.id, base.n_verts, WS)
    contact = load_instance(rec.id, rec.instances["makehuman_hm08"],
                            base.id, base.n_verts, WS, variant="contact")
    assert plain.max_value == 2.0 and contact.max_value == 2.0
    # Segment [1.0, 2.0] is piecewise-linear over the 1.0 state.
    assert np.allclose(plain.at(1.5), 0.5 * (plain.at(1.0) + plain.at(2.0)))
    # Contact keys {1.0, 1.5, 2.0} interpolate piecewise-linearly at quarter points.
    c10 = contact.at(1.0) - plain.at(1.0)
    c15 = contact.at(1.5) - plain.at(1.5)
    c20 = contact.at(2.0) - plain.at(2.0)
    assert np.allclose(contact.at(1.25) - plain.at(1.25), 0.5 * (c10 + c15))
    assert np.allclose(contact.at(1.75) - plain.at(1.75), 0.5 * (c15 + c20))
    for w in (1.0, 1.25, 1.5, 1.75, 2.0):
        assert count_flips(base.positions, base.positions + plain.at(w),
                           base.triangles, base.body_face_mask) == 0
        assert count_flips(base.positions, base.positions + contact.at(w),
                           base.triangles, base.body_face_mask) == 0
    nav2 = plain.at(2.0)[base.navel]
    assert nav2[1] == pytest.approx(0.1605, abs=0.006)
    assert nav2[2] == pytest.approx(-0.1009, abs=0.006)
    # Extrapolation past the last segment clamps hard at 2.0.
    clamped, warn = plain.clamp(2.5)
    assert clamped == 2.0 and warn is not None and "clamped to 2.0" in warn
    assert np.allclose(plain.at(2.5), plain.at(2.0))
    # Fallback .target components loader also wires segments + contact_keys.
    no_arrays = {k: v for k, v in rec.instances["makehuman_hm08"].items() if k != "arrays"}
    target_ct = load_instance(rec.id, no_arrays, base.id, base.n_verts, WS, variant="contact")
    assert target_ct.max_value == 2.0 and len(target_ct.contact_keys) == 3


def test_masculine_instance_clamps_above_one_without_folding(bases, registry):
    masc = bases.load("makehuman_hm08_masculine")
    rec = registry.get("body.belly.protrusion")
    fld = load_instance(rec.id, rec.instances[masc.id], masc.id, masc.n_verts, WS)
    assert fld.max_value == 1.0
    clamped, warn = fld.clamp(2.0)
    assert clamped == 1.0 and warn is not None and masc.id in warn
    assert np.allclose(fld.at(2.0), fld.at(1.0))
    assert count_flips(masc.positions, masc.positions + fld.at(2.0),
                       masc.triangles, masc.body_face_mask) == 0


def test_components_variant_lookup_matches_arrays_branch(bases, registry):
    base = bases.load("makehuman_hm08")
    rec = registry.get("body.belly.protrusion")
    comps_only = {k: v for k, v in rec.instances["makehuman_hm08"].items() if k != "arrays"}
    plain = load_instance(rec.id, comps_only, base.id, base.n_verts, WS)
    contact = load_instance(rec.id, comps_only, base.id, base.n_verts, WS, variant="contact")
    assert not np.allclose(plain.at(1.0), contact.at(1.0))
    assert np.allclose(plain.sag, contact.sag)
    with pytest.raises(GeometryError, match=r"unknown instance variant 'nope' \(declared: \['contact'\]\)"):
        load_instance(rec.id, comps_only, base.id, base.n_verts, WS, variant="nope")
    no_variants = {"components": {k: v for k, v in comps_only["components"].items() if k != "variants"}}
    with pytest.raises(GeometryError, match=r"unknown instance variant 'contact' \(declared: none\)"):
        load_instance(rec.id, no_variants, base.id, base.n_verts, WS, variant="contact")


def test_parse_target_rejects_bad_index(tmp_path):
    bad = tmp_path / "bad.target"
    bad.write_text("# basemesh hm08\n999999 0.1 0.0 0.0\n")
    with pytest.raises(GeometryError, match="outside"):
        parse_target(bad, 19158)


def test_parse_target_source_verts_ignores_helpers_and_checks_bounds(tmp_path):
    target = tmp_path / "helper.target"
    target.write_text("# basemesh hm08\n4075 1.0 2.0 3.0\n19137 4.0 5.0 6.0\n")
    with pytest.raises(GeometryError, match="outside"):
        parse_target(target, 13380)
    field = parse_target(target, 13380, source_verts=19158)
    assert field.shape == (13380, 3)
    assert field[4075] == pytest.approx([0.1, 0.3, 0.2])
    assert np.count_nonzero(field) == 3

    # Real bara-proof target carries helper indices up to 19,137.
    real_target = WS / "anthroforge-v2" / "bara-proof" / "body.neck.mass.target"
    neck_field = parse_target(real_target, 13380, source_verts=19158)
    assert neck_field.shape == (13380, 3)

    for bad_line, match in (
        ("-1 0.1 0.0 0.0", "outside"),
        ("19158 0.1 0.0 0.0", "outside"),
        ("19159 0.1 0.0 0.0", "outside"),
        ("4075 0.1 0.0 0.0\n4075 0.2 0.0 0.0", "duplicate"),
        ("19137 0.1 0.0 0.0\n19137 0.2 0.0 0.0", "duplicate"),
    ):
        p = tmp_path / "edge.target"
        p.write_text(f"# basemesh hm08\n{bad_line}\n")
        with pytest.raises(GeometryError, match=match):
            parse_target(p, 13380, source_verts=19158)

    with pytest.raises(GeometryError, match="source_verts"):
        parse_target(target, 13380, source_verts=13379)


def test_load_instance_forwards_source_verts_to_target_files(bases):
    base = bases.load("makehuman_hm08")
    assert base.n_verts == 13380 and base.source_n_verts == 19158
    inst = {"file": "anthroforge-v2/bara-proof/body.neck.mass.target"}
    with pytest.raises(GeometryError, match="outside"):
        load_instance("body.neck.mass", inst, base.id, base.n_verts, WS)
    fld = load_instance("body.neck.mass", inst, base.id, base.n_verts, WS,
                        source_verts=base.source_n_verts)
    assert fld.linear.shape == (13380, 3)


@pytest.mark.parametrize("delta", ["nan", "inf", "-inf"])
def test_parse_target_rejects_non_finite_deltas(tmp_path, delta):
    target = tmp_path / "non_finite.target"
    target.write_text(f"# basemesh hm08\n5 {delta} 0.0 0.0\n")
    with pytest.raises(GeometryError, match="finite"):
        parse_target(target, 10)


@pytest.mark.parametrize("n_verts", [0, -1, True, 1.5])
def test_parse_target_requires_positive_integer_vertex_count(tmp_path, n_verts):
    target = tmp_path / "empty.target"
    target.write_text("# basemesh hm08\n")
    with pytest.raises(GeometryError, match="positive integer"):
        parse_target(target, n_verts)


def test_instance_field_rejects_mismatched_or_non_finite_fields():
    from core.geometry import InstanceField

    with pytest.raises(GeometryError, match="sag field shape"):
        InstanceField("test.slider", "test.base", np.zeros((3, 3)), np.zeros((2, 3)))
    with pytest.raises(GeometryError, match="linear field contains non-finite"):
        InstanceField("test.slider", "test.base", np.array([[np.nan, 0., 0.]]))


@pytest.mark.parametrize("gamma", [0, -1, float("nan"), float("inf")])
def test_instance_field_rejects_invalid_gamma(gamma):
    from core.geometry import InstanceField

    with pytest.raises(GeometryError, match="gamma"):
        InstanceField("test.slider", "test.base", np.zeros((1, 3)), gamma=gamma)


def test_instance_field_rejects_non_finite_slider_value():
    from core.geometry import InstanceField

    field = InstanceField("test.slider", "test.base", np.zeros((1, 3)))
    with pytest.raises(GeometryError, match="slider value must be finite"):
        field.at(float("nan"))


def test_parse_target_dm_to_stored_axes(tmp_path):
    t = tmp_path / "t.target"
    t.write_text("# basemesh hm08\n5 1.0 2.0 3.0\n")
    field = parse_target(t, 10)
    # file (dx, dy, dz) dm -> stored (dx, dz, dy) * 0.1 m
    assert field[5] == pytest.approx([0.1, 0.3, 0.2])
    assert not field[:5].any() and not field[6:].any()


def test_glb_roundtrip_through_the_gauntlet(tmp_path, bases):
    for bid in ("makehuman_hm08", "makehuman_hm08_masculine"):
        pkg = bases.load(bid)
        assert pkg.n_verts == 13380
        assert pkg.source_n_verts == 19158
        assert len(pkg.triangles) == 26756
        assert pkg.body_face_mask.all()
    base = bases.load("makehuman_hm08")
    out = write_glb(tmp_path / "base.glb", base.positions, base.triangles)
    from core.build import run_qa_gauntlet

    qa = run_qa_gauntlet(out)
    assert qa is not None, "qa-gauntlet/validate_glb.py expected on this machine"
    assert qa["parses"] is True
    assert qa["nan_vertices"] == 0
    assert qa["blocked"] is False
    assert qa["max_extent_m"] == pytest.approx(1.659, abs=0.01)


def test_run_qa_gauntlet_in_process_no_subprocess_or_tempdir_and_caches_once(
    tmp_path, bases, monkeypatch
):
    import importlib.util
    import subprocess
    import tempfile
    from concurrent.futures import ThreadPoolExecutor

    import core.build as build

    base = bases.load("makehuman_hm08")
    out = write_glb(tmp_path / "base.glb", base.positions, base.triangles)

    def _forbid(*_args, **_kwargs):
        raise AssertionError("run_qa_gauntlet must not spawn subprocesses or TemporaryDirectory")

    monkeypatch.setattr(subprocess, "run", _forbid)
    monkeypatch.setattr(subprocess, "Popen", _forbid)
    monkeypatch.setattr(tempfile, "TemporaryDirectory", _forbid)

    load_calls = 0
    real_spec_from_file = importlib.util.spec_from_file_location

    def _counting_spec(*args, **kwargs):
        nonlocal load_calls
        load_calls += 1
        return real_spec_from_file(*args, **kwargs)

    monkeypatch.setattr(build, "_QA_VALIDATOR_CACHE", {})
    monkeypatch.setattr(importlib.util, "spec_from_file_location", _counting_spec)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: build.run_qa_gauntlet(out), range(8)))

    assert load_calls == 1
    assert all(r is not None and r["parses"] is True and r["blocked"] is False for r in results)


def test_run_qa_gauntlet_returns_none_when_validator_absent(tmp_path, monkeypatch):
    import core.build as build
    from core.character import Character

    monkeypatch.setattr(build, "QA_GAUNTLET", tmp_path / "does_not_exist.py")
    assert build.run_qa_gauntlet(tmp_path / "any.glb") is None

    lib = build.Library.load(LIB)
    rep = build.build_character(
        Character(name="No gauntlet"),
        lib,
        out_path=tmp_path / "no_qa.glb",
        run_qa=True,
    )
    assert rep.qa is None
    assert rep.ok is True


def test_run_qa_gauntlet_matches_cli_for_valid_corrupt_and_missing_glbs(tmp_path, bases):
    import json
    import subprocess
    import sys

    import core.build as build

    base = bases.load("makehuman_hm08")
    valid_glb = write_glb(tmp_path / "valid.glb", base.positions, base.triangles)
    corrupt_glb = tmp_path / "corrupt.glb"
    corrupt_glb.write_bytes(b"not-a-valid-glb-payload")
    missing_glb = tmp_path / "missing.glb"

    def _cli_summary(glb_path: Path) -> dict:
        out_dir = tmp_path / f"cli_{glb_path.stem}"
        proc = subprocess.run(
            [sys.executable, str(build.QA_GAUNTLET), str(glb_path), "--out", str(out_dir)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        qa_files = sorted(out_dir.glob("*.qa.json")) if out_dir.is_dir() else []
        if not qa_files:
            return {"error": (proc.stderr or proc.stdout or "no result")[-500:], "blocked": True}
        data = json.loads(qa_files[0].read_text(encoding="utf-8"))
        status = data.get("status", {}) if isinstance(data, dict) else {}
        textures = data.get("textures", {}) if isinstance(data, dict) else {}
        neg_vol = int(data.get("negative_volume_components") or 0)
        blocked = (
            any(v == "fail" for v in status.values())
            or data.get("parses") is False
            or (data.get("nan_vertices") or 0) > 0
            or (textures.get("external") or 0) > 0
            or neg_vol > 0
        )
        return {
            "file": glb_path.name,
            "role": data.get("role", "avatar"),
            "status": status,
            "skin": data.get("skin"),
            "morph_targets_total": data.get("morph_targets_total"),
            "parses": data.get("parses"),
            "nan_vertices": data.get("nan_vertices"),
            "degenerate_triangles": data.get("degenerate_triangles"),
            "max_extent_m": data.get("max_extent_m"),
            "scale_flag": data.get("scale_flag"),
            "textures": textures,
            "materials": data.get("materials"),
            "uvs": data.get("uvs"),
            "tangents": data.get("tangents"),
            "extensions_used": data.get("extensions_used", []),
            "up_axis": data.get("up_axis"),
            "upright_y": data.get("upright_y"),
            "closed_components": data.get("closed_components"),
            "negative_volume_components": neg_vol,
            "winding_conflicts": data.get("winding_conflicts"),
            "signed_volume_m3": data.get("signed_volume_m3"),
            "primitives_with_texcoord0": data.get("primitives_with_texcoord0"),
            "primitives_with_nonzero_texcoord0": data.get("primitives_with_nonzero_texcoord0"),
            "texcoord0_present": data.get("texcoord0_present"),
            "texcoord0_nonzero": data.get("texcoord0_nonzero"),
            "blocked": blocked,
        }

    # Valid and corrupt GLBs must match CLI verdict dictionaries identically
    assert build.run_qa_gauntlet(valid_glb) == _cli_summary(valid_glb)
    corrupt_inproc = build.run_qa_gauntlet(corrupt_glb)
    corrupt_cli = _cli_summary(corrupt_glb)
    assert corrupt_inproc == corrupt_cli
    assert corrupt_inproc["parses"] is False
    assert corrupt_inproc["blocked"] is True

    # Missing GLB fails cleanly with error summary and blocked=True in both modes
    missing_inproc = build.run_qa_gauntlet(missing_glb)
    missing_cli = _cli_summary(missing_glb)
    assert missing_inproc is not None and missing_inproc["blocked"] is True
    assert "error" in missing_inproc and "FileNotFoundError" in missing_inproc["error"]
    assert missing_cli["blocked"] is True


def test_run_qa_gauntlet_handles_validator_exceptions_and_invalid_payloads(tmp_path, monkeypatch):
    import types

    import core.build as build

    dummy_glb = tmp_path / "dummy.glb"
    dummy_glb.write_bytes(b"placeholder")
    fake_script = tmp_path / "fake_validator.py"
    fake_script.write_text("# stub\n", encoding="utf-8")
    monkeypatch.setattr(build, "QA_GAUNTLET", fake_script)

    for payload_fn in (
        lambda _p, role="avatar": (_ for _ in ()).throw(RuntimeError("boom")),
        lambda _p, role="avatar": "not-a-dict",
        lambda _p, role="avatar": {"status": {}},
        lambda _p, role="avatar": {"parses": True, "status": ["bad"]},
        lambda _p, role="avatar": {"parses": True, "status": {}, "textures": "bad"},
    ):
        fake_mod = types.SimpleNamespace(validate=payload_fn)
        monkeypatch.setattr(build, "_load_qa_validator", lambda _p, m=fake_mod: m)
        res = build.run_qa_gauntlet(dummy_glb)
        assert res is not None
        assert res["blocked"] is True
        assert isinstance(res.get("error"), str) and res["error"]


def test_validate_glb_cli_directory_sweep_writes_per_file_and_summary_json(tmp_path, bases):
    import json
    import subprocess
    import sys

    import core.build as build

    base = bases.load("makehuman_hm08")
    sweep_dir = tmp_path / "sweep"
    sweep_dir.mkdir()
    write_glb(sweep_dir / "a.glb", base.positions, base.triangles)
    write_glb(sweep_dir / "b.glb", base.positions, base.triangles)

    out_dir = tmp_path / "cli_out"
    proc = subprocess.run(
        [sys.executable, str(build.QA_GAUNTLET), str(sweep_dir), "--out", str(out_dir)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert (out_dir / "a.qa.json").is_file()
    assert (out_dir / "b.qa.json").is_file()
    summary_path = out_dir / "_summary.json"
    assert summary_path.is_file()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert len(summary) == 2
    assert all(entry["parses"] is True for entry in summary)


@pytest.mark.parametrize(
    "positions,triangles,message",
    [
        (np.empty((0, 3)), np.array([[0, 1, 2]]), "positions"),
        (np.zeros((3, 2)), np.array([[0, 1, 2]]), "positions"),
        (np.zeros((3, 3)), np.empty((0, 3), dtype=int), "triangles"),
        (np.zeros((3, 3)), np.array([[0, 1, 3]]), "outside"),
        (np.zeros((3, 3)), np.array([[0.0, 1.0, 2.0]]), "integers"),
        (np.array([[0., 0., 0.], [1., 0., 0.], [np.inf, 1., 0.]]),
         np.array([[0, 1, 2]]), "non-finite"),
    ],
)
def test_glb_writer_rejects_invalid_geometry(tmp_path, positions, triangles, message):
    with pytest.raises(GeometryError, match=message):
        write_glb(tmp_path / "invalid.glb", positions, triangles)


def test_fold_gate_counts_a_known_flip():
    # A single triangle wound backwards vs the base = exactly 1 flip.
    pos = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]])
    tris = np.array([[0, 1, 2]])
    flipped = pos.copy()
    assert count_flips(pos, flipped, tris) == 0
    assert count_flips(pos, pos[[0, 2, 1]], tris[[0]]) == 1



def test_degenerate_face_gate_detects_collapsed_triangles():
    positions = np.array([[0., 0., 0.], [1., 0., 0.], [2., 0., 0.]])
    triangles = np.array([[0, 1, 2]])
    assert count_degenerate_faces(positions, triangles) == 1
    healthy = positions.copy()
    healthy[2] = [0., 1., 0.]
    assert count_degenerate_faces(healthy, triangles) == 0


def test_write_glb_exports_yup_zforward_outward_normals_and_single_sided_pbr(tmp_path, bases):
    import sys
    from core.geometry import export_positions, signed_volume

    sys.path.insert(0, str(WS / "anthroforge-v2" / "qa-gauntlet"))
    import validate_glb as v1

    expected_vol = {
        "makehuman_hm08": 0.0549,
        "makehuman_hm08_masculine": 0.0631,
    }
    for base_id, approx_vol in expected_vol.items():
        base = bases.load(base_id)
        out = write_glb(tmp_path / f"{base_id}.glb", base.positions, base.triangles)
        gltf, binbuf = v1.parse_glb(str(out))

        pos = v1.read_accessor(gltf, binbuf, 0)
        nrm = v1.read_accessor(gltf, binbuf, 1)
        dims = pos.max(axis=0) - pos.min(axis=0)
        # Upright on +Y, facing +Z
        assert dims[1] > 1.65 and dims[1] > dims[0] > dims[2]
        assert np.allclose(pos, export_positions(base.positions).astype(np.float32))
        assert float(nrm[base.navel, 2]) > 0.99

        body_vol = signed_volume(pos, base.triangles[base.body_face_mask])
        assert body_vol == pytest.approx(approx_vol, abs=0.001)

        mats = gltf.get("materials", [])
        assert len(mats) == 1
        assert mats[0].get("doubleSided") is False
        assert "pbrMetallicRoughness" in mats[0]
        assert gltf["meshes"][0]["primitives"][0]["material"] == 0


def test_base_and_instance_pack_volume_verifiers():
    import importlib.util

    def load_mod(name: str, path: Path):
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    base_mod = load_mod("build_base_packages", APP / "scripts" / "build_base_packages.py")
    inst_mod = load_mod("build_instance_packs", APP / "scripts" / "build_instance_packs.py")
    base_vols = base_mod.verify_existing_packages()
    inst_vols = inst_mod.verify_existing_packs()
    assert set(base_vols) == {"makehuman_hm08", "makehuman_hm08_masculine"}
    assert all(v > 0.05 for v in base_vols.values())
    assert len(inst_vols) == 11
    assert all(v > 0.05 for v in inst_vols.values())


@pytest.mark.parametrize(
    "value,expected",
    [
        (0.0, "0.0"),
        (-0.0, "0.0"),
        (0.0004, "0.0"),
        (-0.0004, "-0.0"),
        (1.0, "1.0"),
        (-2.0, "-2.0"),
        (0.1, "0.1"),
        (-0.25, "-0.25"),
        (0.1234, "0.123"),
        (-0.5678, "-0.568"),
    ],
)
def test_fmt_matches_canonical_maketarget_formatting(value, expected):
    assert fmt(value) == expected


def test_write_target_roundtrips_canonical_axes_and_threshold(tmp_path):
    # Canonical frame: (x, y=+forward, z=+up) in metres.
    # .target frame:   (x, z=+up, y=+forward) in decimetres, written when max(|d_obj|) > 0.001 dm (0.1 mm).
    delta = np.zeros((8, 3), dtype=np.float64)
    delta[1] = [0.00009, 0.0, 0.0]         # 0.0009 dm <= 0.001 dm -> omitted
    delta[3] = [0.012, -0.045, 0.078]      # d_obj = (0.12, 0.78, -0.45) dm
    delta[6] = [-0.1, 0.2, 0.0]            # d_obj = (-1.0, 0.0, 2.0) dm

    out = tmp_path / "out.target"
    written = write_target(out, delta, "unit test target\nsecond header line")
    assert written == 2

    lines = out.read_text(encoding="utf-8").splitlines()
    assert "# basemesh hm08" in lines
    assert "# unit test target" in lines
    assert "# second header line" in lines
    data_lines = [ln for ln in lines if ln and not ln.startswith("#")]
    assert data_lines == [
        "3 0.12 0.78 -0.45",
        "6 -1.0 0.0 2.0",
    ]

    parsed = parse_target(out, 8)
    assert not parsed[1].any()
    assert parsed[3] == pytest.approx(delta[3])
    assert parsed[6] == pytest.approx(delta[6])


@pytest.mark.parametrize(
    "bad_delta,match",
    [
        (np.zeros((0, 3)), "shape"),
        (np.zeros((4, 2)), "shape"),
        (np.array([[np.nan, 0.0, 0.0]]), "non-finite"),
        (np.array([[0.0, np.inf, 0.0]]), "non-finite"),
    ],
)
def test_write_target_rejects_invalid_deltas(tmp_path, bad_delta, match):
    with pytest.raises(GeometryError, match=match):
        write_target(tmp_path / "bad.target", bad_delta, "bad")


def test_degenerate_face_mask_accepts_empty_triangles_and_validates_shapes():
    positions = np.zeros((3, 3))
    empty_mask = degenerate_face_mask(positions, np.empty((0, 3), dtype=int))
    assert empty_mask.shape == (0,) and empty_mask.dtype == np.bool_
    assert face_normals(np.array([[0., 0., 0.], [1., 0., 0.], [2., 0., 0.]]),
                        np.array([[0, 1, 2]])).tolist() == [[0.0, 0.0, 0.0]]
    with pytest.raises(GeometryError, match=r"^positions must have shape"):
        degenerate_face_mask(np.zeros((3, 2)), np.empty((0, 3), dtype=int))
    with pytest.raises(GeometryError, match=r"^triangles must have shape"):
        degenerate_face_mask(positions, np.zeros((1, 2), dtype=int))
    with pytest.raises(GeometryError, match=r"^triangle index is outside"):
        degenerate_face_mask(positions, np.array([[0, 1, 3]]))


def test_base_package_invariants_are_cached_and_read_only(bases):
    for bid in ("makehuman_hm08", "makehuman_hm08_masculine"):
        base = bases.load(bid)
        assert base.positions.flags.writeable is False
        assert base.triangles.flags.writeable is False
        with pytest.raises(ValueError):
            base.positions[0, 0] = 0.0
        with pytest.raises(ValueError):
            base.triangles[0, 0] = 0

        mask1 = base.body_face_mask
        mask2 = base.body_face_mask
        assert mask1 is mask2 and mask1.flags.writeable is False

        n1 = base.face_normals
        n2 = base.face_normals
        assert n1 is n2 and n1.flags.writeable is False and n1.dtype == np.float64

        d1 = base.degenerate_face_mask
        d2 = base.degenerate_face_mask
        assert d1 is d2 and d1.flags.writeable is False and d1.dtype == np.bool_
        assert base.degenerate_faces == int(d1.sum())


def test_face_normals_and_degeneracy_matches_helpers_and_count_flips_dots(bases):
    for bid in ("makehuman_hm08", "makehuman_hm08_masculine"):
        base = bases.load(bid)
        normals, dmask = face_normals_and_degeneracy(base.positions, base.triangles)
        assert normals.dtype == np.float64
        assert np.array_equal(normals, face_normals(base.positions, base.triangles))
        assert np.array_equal(dmask, degenerate_face_mask(base.positions, base.triangles))
        assert np.array_equal(normals, base.face_normals)
        assert np.array_equal(dmask, base.degenerate_face_mask)

    # Verify count_flips with precomputed dots matches direct evaluation.
    pos = np.array([
        [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0], [1.0, 0.0, 1.0], [0.0, 1.0, 1.0],
    ])
    tris = np.array([[0, 1, 2], [3, 4, 5]])
    flipped = pos.copy()
    flipped[3:], = (pos[[3, 5, 4]],)
    base_n, _ = face_normals_and_degeneracy(pos, tris)
    def_n, _ = face_normals_and_degeneracy(flipped, tris)
    dots = np.einsum("ij,ij->i", base_n, def_n)
    mask = np.array([True, False])
    assert count_flips(pos, flipped, tris, dots=dots) == count_flips(pos, flipped, tris) == 1
    assert count_flips(pos, flipped, tris, mask, dots=dots) == count_flips(pos, flipped, tris, mask) == 0


def test_write_glb_reuses_face_normals_and_validates_inputs(tmp_path, bases, monkeypatch):
    import sys
    import core.geometry as geom

    sys.path.insert(0, str(WS / "anthroforge-v2" / "qa-gauntlet"))
    import validate_glb as v1

    base = bases.load("makehuman_hm08")
    precomputed = base.face_normals

    def _fail_cross3(*_args, **_kwargs):
        raise AssertionError("_cross3 should not be called when face_normals are provided")

    monkeypatch.setattr(geom, "_cross3", _fail_cross3)
    out = write_glb(tmp_path / "reused.glb", base.positions, base.triangles, face_normals=precomputed)
    gltf, binbuf = v1.parse_glb(str(out))
    nrm = v1.read_accessor(gltf, binbuf, 1)
    assert float(nrm[base.navel, 2]) > 0.99

    # Non-finite positions are still rejected even when face_normals are passed.
    bad_pos = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [np.nan, 1.0, 0.0]])
    tri = np.array([[0, 1, 2]])
    valid_fn = np.array([[0.0, 0.0, 1.0]])
    with pytest.raises(GeometryError, match="non-finite"):
        write_glb(tmp_path / "bad_pos.glb", bad_pos, tri, face_normals=valid_fn)

    # Invalid shape or non-finite face_normals are rejected.
    good_pos = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    with pytest.raises(GeometryError, match="face_normals must have shape"):
        write_glb(tmp_path / "bad_fn_shape.glb", good_pos, tri, face_normals=np.zeros((2, 3)))
    with pytest.raises(GeometryError, match="face_normals contain non-finite"):
        write_glb(tmp_path / "bad_fn_nan.glb", good_pos, tri, face_normals=np.array([[0.0, np.inf, 1.0]]))


def test_write_glb_uint16_indices_uint8_joints_and_sparse_morph_roundtrip(tmp_path):
    import sys

    sys.path.insert(0, str(WS / "anthroforge-v2" / "qa-gauntlet"))
    import validate_glb as v1

    # 10-vertex quad strip (<= 65535 verts -> uint16 indices, <= 255 joints -> uint8 JOINTS_0)
    n_verts = 20
    xs = np.linspace(0.0, 1.0, n_verts // 2)
    pos = np.vstack([
        np.column_stack([xs, np.zeros_like(xs), np.zeros_like(xs)]),
        np.column_stack([xs, np.ones_like(xs), np.zeros_like(xs)]),
    ]).astype(np.float32)
    tris = []
    half = n_verts // 2
    for i in range(half - 1):
        tris.append([i, i + 1, half + i])
        tris.append([i + 1, half + i + 1, half + i])
    tris_arr = np.array(tris, dtype=np.uint32)

    j0 = np.zeros((n_verts, 4), dtype=np.uint16)
    j0[:, 0] = 1
    w0 = np.zeros((n_verts, 4), dtype=np.float32)
    w0[:, 0] = 1.0
    skin = {
        "bone_names": ["Root", "Spine1"],
        "parents": {"Root": None, "Spine1": "Root"},
        "local_translations": {"Root": [0.0, 0.0, 0.0], "Spine1": [0.0, 0.5, 0.0]},
        "inverse_bind_matrices": np.stack([np.eye(4, dtype=np.float32), np.eye(4, dtype=np.float32)]),
        "joints_0": j0,
        "weights_0": w0,
    }

    # Sparse target: 3 non-zero out of 20 (14*3=42 < 12*20=240 -> must emit accessor.sparse)
    sparse_delta = np.zeros((n_verts, 3), dtype=np.float32)
    sparse_delta[2] = [0.01, -0.02, 0.03]
    sparse_delta[9] = [0.04, 0.0, -0.01]
    sparse_delta[17] = [-0.05, 0.06, 0.07]

    # Dense target: 19 non-zero out of 20 (14*19=266 >= 12*20=240 -> must emit dense bufferView)
    dense_delta = np.full((n_verts, 3), 0.005, dtype=np.float32)
    dense_delta[0] = 0.0

    out = write_glb(
        tmp_path / "compact_morphs.glb",
        pos,
        tris_arr,
        skin=skin,
        morph_targets=[
            {"name": "sparse_t", "positions": sparse_delta, "weight": 0.0},
            {"name": "dense_t", "positions": dense_delta, "weight": 0.0},
        ],
        morph_weights=[0.0, 0.0],
        convert_frame1=False,
    )
    gltf, binbuf = v1.parse_glb(str(out))
    assert "extensionsRequired" not in gltf
    prim = gltf["meshes"][0]["primitives"][0]

    # uint16 indices & uint8 JOINTS_0
    idx_acc = gltf["accessors"][prim["indices"]]
    assert idx_acc["componentType"] == 5123
    j_acc = gltf["accessors"][prim["attributes"]["JOINTS_0"]]
    assert j_acc["componentType"] == 5121

    # Sparse target uses accessor.sparse with no bufferView and uint16 sparse indices
    sp_acc_idx = prim["targets"][0]["POSITION"]
    sp_acc = gltf["accessors"][sp_acc_idx]
    assert "bufferView" not in sp_acc
    assert "sparse" in sp_acc
    assert sp_acc["sparse"]["count"] == 3
    assert sp_acc["sparse"]["indices"]["componentType"] == 5123
    # Per glTF 2.0 §3.6.2, sparse bufferViews must omit target
    assert "target" not in gltf["bufferViews"][sp_acc["sparse"]["indices"]["bufferView"]]
    assert "target" not in gltf["bufferViews"][sp_acc["sparse"]["values"]["bufferView"]]
    # Full-array min/max includes implicit zeros
    np.testing.assert_allclose(sp_acc["min"], sparse_delta.min(axis=0).tolist(), atol=1e-7)
    np.testing.assert_allclose(sp_acc["max"], sparse_delta.max(axis=0).tolist(), atol=1e-7)
    # Exact bit-for-bit float32 round-trip via validate_glb.read_accessor
    decoded_sp = v1.read_accessor(gltf, binbuf, sp_acc_idx)
    np.testing.assert_array_equal(decoded_sp, sparse_delta)

    # Dense target stays dense bufferView with exact round-trip
    dn_acc_idx = prim["targets"][1]["POSITION"]
    dn_acc = gltf["accessors"][dn_acc_idx]
    assert "bufferView" in dn_acc and "sparse" not in dn_acc
    decoded_dn = v1.read_accessor(gltf, binbuf, dn_acc_idx)
    np.testing.assert_array_equal(decoded_dn, dense_delta)

    # Verify uint16 JOINTS_0 fallback when joint index > 255
    j0_big = j0.copy()
    j0_big[0, 0] = 300
    skin_big = dict(skin, joints_0=j0_big)
    out_big_j = write_glb(
        tmp_path / "big_joints.glb",
        pos,
        tris_arr,
        skin=skin_big,
        convert_frame1=False,
    )
    gltf_bj, _ = v1.parse_glb(str(out_big_j))
    assert gltf_bj["accessors"][gltf_bj["meshes"][0]["primitives"][0]["attributes"]["JOINTS_0"]]["componentType"] == 5123

    # Verify uint32 indices fallback when vertex count > 65535
    big_n = 65536
    big_pos = np.zeros((big_n, 3), dtype=np.float32)
    big_pos[:, 0] = np.arange(big_n, dtype=np.float32) * 1e-4
    big_pos[1, 1] = 0.01
    big_pos[2, 2] = 0.01
    big_tris = np.array([[0, 1, 2]], dtype=np.uint32)
    out_big_i = write_glb(tmp_path / "big_idx.glb", big_pos, big_tris, convert_frame1=False)
    gltf_bi, _ = v1.parse_glb(str(out_big_i))
    assert gltf_bi["accessors"][gltf_bi["meshes"][0]["primitives"][0]["indices"]]["componentType"] == 5125


def test_head_mesh_prep_cache_lru_eviction(tmp_path, monkeypatch):
    from collections import OrderedDict
    import core.geometry as geom

    geom.clear_geometry_caches()
    assert geom._MAX_HEAD_MESH_PREP_CACHE_ENTRIES == 512
    assert isinstance(geom._HEAD_MESH_PREP_CACHE, OrderedDict)
    assert isinstance(geom._HEAD_MESH_PREP_ID_CACHE, OrderedDict)

    body_pos = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    body_tri = np.array([[0, 1, 2]], dtype=np.int32)

    def _make_head_mesh(idx: int, *, readonly: bool = False):
        offset = float(idx) * 0.01
        pos = np.array(
            [[offset, 0.0, 0.0], [offset + 1.0, 0.0, 0.0], [offset, 1.0, 0.2]],
            dtype=np.float64,
        )
        tri = np.array([[0, 1, 2]], dtype=np.int32)
        if readonly:
            pos.setflags(write=False)
            tri.setflags(write=False)
        return pos, tri

    # 1. Writing more than 128 head meshes preserves earlier entries without wiping.
    meshes_144 = {f"m_{i}": _make_head_mesh(i) for i in range(144)}
    write_glb(tmp_path / "heads_144.glb", body_pos, body_tri, head_meshes=meshes_144, convert_frame1=False)
    assert len(geom._HEAD_MESH_PREP_CACHE) == 144

    prep_calls = 0
    orig_prep = geom._validate_and_prepare_mesh

    def _counting_prep(*args, **kwargs):
        nonlocal prep_calls
        prep_calls += 1
        return orig_prep(*args, **kwargs)

    monkeypatch.setattr(geom, "_validate_and_prepare_mesh", _counting_prep)
    first_24 = {f"m_{i}": meshes_144[f"m_{i}"] for i in range(24)}
    write_glb(tmp_path / "heads_first24.glb", body_pos, body_tri, head_meshes=first_24, convert_frame1=False)
    assert prep_calls == 0

    # 2. LRU eviction on writeable arrays (_HEAD_MESH_PREP_CACHE) preserves recently used entries.
    geom.clear_geometry_caches()
    monkeypatch.setattr(geom, "_MAX_HEAD_MESH_PREP_CACHE_ENTRIES", 4)
    prep_calls = 0

    w_meshes = [(_make_head_mesh(i, readonly=False)) for i in range(5)]
    write_glb(
        tmp_path / "lru_w_init.glb",
        body_pos,
        body_tri,
        head_meshes={f"w_{i}": w_meshes[i] for i in range(4)},
        convert_frame1=False,
    )
    assert prep_calls == 4
    assert len(geom._HEAD_MESH_PREP_CACHE) == 4

    # Touch w_0 so w_1 becomes least-recently-used.
    prep_calls = 0
    write_glb(tmp_path / "lru_w_touch0.glb", body_pos, body_tri, head_meshes={"w_0": w_meshes[0]}, convert_frame1=False)
    assert prep_calls == 0

    # Insert w_4: should evict only w_1 (not wipe the cache).
    write_glb(tmp_path / "lru_w_add4.glb", body_pos, body_tri, head_meshes={"w_4": w_meshes[4]}, convert_frame1=False)
    assert prep_calls == 1
    assert len(geom._HEAD_MESH_PREP_CACHE) == 4

    # w_0, w_2, w_3, w_4 must all still hit.
    prep_calls = 0
    write_glb(
        tmp_path / "lru_w_hits.glb",
        body_pos,
        body_tri,
        head_meshes={f"w_{i}": w_meshes[i] for i in (0, 2, 3, 4)},
        convert_frame1=False,
    )
    assert prep_calls == 0

    # w_1 was evicted, so requesting it must miss once.
    write_glb(tmp_path / "lru_w_miss1.glb", body_pos, body_tri, head_meshes={"w_1": w_meshes[1]}, convert_frame1=False)
    assert prep_calls == 1

    # 3. LRU eviction on read-only arrays (_HEAD_MESH_PREP_ID_CACHE) preserves recently used entries.
    geom.clear_geometry_caches()
    prep_calls = 0
    r_meshes = [(_make_head_mesh(i + 100, readonly=True)) for i in range(5)]
    write_glb(
        tmp_path / "lru_r_init.glb",
        body_pos,
        body_tri,
        head_meshes={f"r_{i}": r_meshes[i] for i in range(4)},
        convert_frame1=False,
    )
    assert prep_calls == 4
    assert len(geom._HEAD_MESH_PREP_ID_CACHE) == 4

    # Touch r_0, then insert r_4 -> r_1 should be evicted from ID cache while r_0 stays.
    prep_calls = 0
    write_glb(tmp_path / "lru_r_touch0.glb", body_pos, body_tri, head_meshes={"r_0": r_meshes[0]}, convert_frame1=False)
    assert prep_calls == 0
    write_glb(tmp_path / "lru_r_add4.glb", body_pos, body_tri, head_meshes={"r_4": r_meshes[4]}, convert_frame1=False)
    assert prep_calls == 1
    assert len(geom._HEAD_MESH_PREP_ID_CACHE) == 4
    id_names = [k[0] for k in geom._HEAD_MESH_PREP_ID_CACHE.keys()]
    assert id_names == ["r_2", "r_3", "r_0", "r_4"]

    geom.clear_geometry_caches()


def test_write_glb_extra_primitives_tangent_gating(tmp_path, monkeypatch):
    import sys
    import core.geometry as geom

    sys.path.insert(0, str(WS / "anthroforge-v2" / "qa-gauntlet"))
    import validate_glb as v1

    body_pos = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    body_tri = np.array([[0, 1, 2]], dtype=np.int32)
    part_pos = np.array([[0.1, 0.2, 0.0], [0.4, 0.2, 0.0], [0.1, 0.6, 0.1]], dtype=np.float64)
    part_tri = np.array([[0, 1, 2]], dtype=np.int32)

    tan_calls = 0
    orig_tan = geom.compute_tangents

    def _counting_tan(*args, **kwargs):
        nonlocal tan_calls
        tan_calls += 1
        return orig_tan(*args, **kwargs)

    monkeypatch.setattr(geom, "compute_tangents", _counting_tan)

    body_mats = [{
        "name": "body_skin",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.7, 0.6, 0.5, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.8,
        },
    }]

    # 1. Untextured parts_vertex_color extra_primitive skips compute_tangents and omits TANGENT.
    tan_calls = 0
    out_untex = write_glb(
        tmp_path / "part_untextured.glb",
        body_pos,
        body_tri,
        materials=body_mats,
        extra_primitives=[{
            "name": "part_untex",
            "positions": part_pos,
            "triangles": part_tri,
            "colors": np.ones((3, 4), dtype=np.float32),
        }],
        convert_frame1=False,
    )
    assert tan_calls == 0
    gltf, _ = v1.parse_glb(str(out_untex))
    part_prim = gltf["meshes"][1]["primitives"][0]
    assert gltf["materials"][part_prim["material"]]["name"] == "parts_vertex_color"
    assert "TEXCOORD_0" in part_prim["attributes"]
    assert "TANGENT" not in part_prim["attributes"]

    # 2. Extra primitive with normalTexture material computes and emits TANGENT.
    tan_calls = 0
    normal_mat = {
        "name": "part_normal",
        "pbrMetallicRoughness": {"baseColorFactor": [1.0, 1.0, 1.0, 1.0]},
        "normalTexture": {"index": 0},
    }
    out_nrm = write_glb(
        tmp_path / "part_normal.glb",
        body_pos,
        body_tri,
        material=normal_mat,
        extra_primitives=[{"name": "part_nrm", "positions": part_pos, "triangles": part_tri, "material": 0}],
        convert_frame1=False,
    )
    assert tan_calls == 1
    gltf_nrm, _ = v1.parse_glb(str(out_nrm))
    assert "TANGENT" in gltf_nrm["meshes"][1]["primitives"][0]["attributes"]

    # 3. Extra primitive with KHR_materials_anisotropy material computes and emits TANGENT.
    tan_calls = 0
    aniso_mat = {
        "name": "part_aniso",
        "pbrMetallicRoughness": {"baseColorFactor": [1.0, 1.0, 1.0, 1.0]},
        "extensions": {"KHR_materials_anisotropy": {"anisotropyStrength": 0.5}},
    }
    out_aniso = write_glb(
        tmp_path / "part_aniso.glb",
        body_pos,
        body_tri,
        material=aniso_mat,
        extra_primitives=[{"name": "part_aniso", "positions": part_pos, "triangles": part_tri, "material": 0}],
        convert_frame1=False,
    )
    assert tan_calls == 1
    gltf_aniso, _ = v1.parse_glb(str(out_aniso))
    assert "TANGENT" in gltf_aniso["meshes"][1]["primitives"][0]["attributes"]

    # 4. Explicit tangents on an untextured extra_primitive are preserved unchanged without recomputing.
    tan_calls = 0
    explicit_tan = np.array(
        [[1.0, 0.0, 0.0, 1.0], [0.0, 1.0, 0.0, -1.0], [0.0, 0.0, 1.0, 1.0]],
        dtype=np.float32,
    )
    out_explicit = write_glb(
        tmp_path / "part_explicit_tan.glb",
        body_pos,
        body_tri,
        materials=body_mats,
        extra_primitives=[{
            "name": "part_exp",
            "positions": part_pos,
            "triangles": part_tri,
            "tangents": explicit_tan,
        }],
        convert_frame1=False,
    )
    assert tan_calls == 0
    gltf_exp, bin_exp = v1.parse_glb(str(out_explicit))
    exp_attrs = gltf_exp["meshes"][1]["primitives"][0]["attributes"]
    assert "TANGENT" in exp_attrs
    got_tan = v1.read_accessor(gltf_exp, bin_exp, exp_attrs["TANGENT"])
    assert np.allclose(got_tan, explicit_tan)

    # 5. Per-primitive compute_missing_tangents=True overrides untextured material skip.
    tan_calls = 0
    out_opt_in = write_glb(
        tmp_path / "part_opt_in.glb",
        body_pos,
        body_tri,
        materials=body_mats,
        extra_primitives=[{
            "name": "part_opt_in",
            "positions": part_pos,
            "triangles": part_tri,
            "compute_missing_tangents": True,
        }],
        convert_frame1=False,
    )
    assert tan_calls == 1
    gltf_opt, _ = v1.parse_glb(str(out_opt_in))
    assert "TANGENT" in gltf_opt["meshes"][1]["primitives"][0]["attributes"]


def test_compute_vertex_normals_parameter_modes():
    from core.geometry import compute_vertex_normals

    # 4 vertices: vertices 0,1,2 form a triangle in XY plane (+Z normal), vertex 3 is isolated.
    pos = np.array([
        [0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [5.0, 5.0, 5.0],
    ], dtype=np.float64)
    tris = np.array([[0, 1, 2]], dtype=np.int64)

    # Default mode: float32, [0, 1, 0] fallback for isolated vertex.
    n_def = compute_vertex_normals(pos, tris)
    assert n_def.dtype == np.float32
    assert np.allclose(n_def[:3], [[0.0, 0.0, 1.0]] * 3)
    assert np.allclose(n_def[3], [0.0, 1.0, 0.0])

    # Custom zero_fallback and float64 dtype.
    n_f64 = compute_vertex_normals(pos, tris, zero_fallback=(0.0, 0.0, 0.0), dtype=np.float64)
    assert n_f64.dtype == np.float64
    assert np.allclose(n_f64[:3], [[0.0, 0.0, 1.0]] * 3)
    assert np.allclose(n_f64[3], [0.0, 0.0, 0.0])

    # unit_face_normals=True vs area-weighted (False) on two unequal-area faces sharing a vertex.
    pos2 = np.array([
        [0.0, 0.0, 0.0],
        [10.0, 0.0, 0.0],
        [0.0, 10.0, 0.0],  # large face with +Z normal (area 50)
        [0.0, 0.0, 1.0],   # small face in XZ plane with -Y normal (area 0.5)
        [1.0, 0.0, 0.0],
    ], dtype=np.float64)
    tris2 = np.array([[0, 1, 2], [0, 4, 3]], dtype=np.int64)
    n_area = compute_vertex_normals(pos2, tris2, dtype=np.float64)
    n_unit = compute_vertex_normals(pos2, tris2, dtype=np.float64, unit_face_normals=True)
    # Vertex 0: area-weighted strongly favors +Z, whereas unit_face_normals equally blends +Z and -Y.
    assert n_area[0, 2] > 0.99
    assert n_unit[0, 2] == pytest.approx(1.0 / np.sqrt(2.0), abs=1e-6)
    assert n_unit[0, 1] == pytest.approx(-1.0 / np.sqrt(2.0), abs=1e-6)

    # ensure_outward=True flips normals on an inverted closed tetrahedron.
    tet_pos = np.array([
        [0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ], dtype=np.float64)
    tet_out = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]], dtype=np.int64)
    tet_inv = tet_out[:, [0, 2, 1]]
    n_out = compute_vertex_normals(tet_pos, tet_out, zero_fallback=(0.0, 0.0, 0.0), ensure_outward=True)
    n_inv_fixed = compute_vertex_normals(tet_pos, tet_inv, zero_fallback=(0.0, 0.0, 0.0), ensure_outward=True)
    n_inv_raw = compute_vertex_normals(tet_pos, tet_inv, zero_fallback=(0.0, 0.0, 0.0), ensure_outward=False)
    assert np.allclose(n_inv_fixed, n_out, atol=1e-6)
    assert np.allclose(n_inv_raw, -n_out, atol=1e-6)


def test_smoothstep_ascending_descending_zero_width_and_dtypes():
    from core.geometry import smoothstep

    x = np.array([0.0, 0.25, 0.5, 0.75, 1.0], dtype=np.float64)
    asc = smoothstep(0.0, 1.0, x)
    assert np.allclose(asc, [0.0, 0.15625, 0.5, 0.84375, 1.0])

    # Descending edges (edge0 > edge1): used by surface_patterns.py bevel/edge masks.
    desc = smoothstep(1.0, 0.0, x)
    assert np.allclose(desc, [1.0, 0.84375, 0.5, 0.15625, 0.0])

    # Zero-width edges (scalar and array) must not produce NaN or raise.
    z_scalar = smoothstep(0.5, 0.5, x)
    assert np.isfinite(z_scalar).all()
    e0 = np.array([0.0, 0.5, 1.0])
    e1 = np.array([1.0, 0.5, 0.0])
    z_arr = smoothstep(e0, e1, np.array([0.5, 0.5, 0.5]))
    assert np.isfinite(z_arr).all()
    assert z_arr[0] == pytest.approx(0.5)
    assert z_arr[2] == pytest.approx(0.5)

    # Explicit output dtypes.
    f32 = smoothstep(1.0, 0.84, np.array([0.84, 0.92, 1.0], dtype=np.float64), dtype=np.float32)
    assert f32.dtype == np.float32
    assert np.allclose(f32, [1.0, 0.5, 0.0], atol=1e-6)

    f64 = smoothstep(0.0, 1.0, np.array([0.0, 0.5, 1.0], dtype=np.float32), dtype=np.float64)
    assert f64.dtype == np.float64
    assert np.allclose(f64, [0.0, 0.5, 1.0])


def test_base_packages_carry_finite_nonzero_uvs(bases):
    for bid in ("makehuman_hm08", "makehuman_hm08_masculine"):
        pkg = bases.load(bid)
        assert pkg.uvs is not None
        assert pkg.uv_triangles is not None
        assert pkg.uvs.ndim == 2 and pkg.uvs.shape[1] == 2
        assert pkg.uv_triangles.shape == pkg.triangles.shape
        assert np.isfinite(pkg.uvs).all()
        assert float(np.ptp(pkg.uvs, axis=0).max()) > 0.5

    head = bases.load("base-head-v5")
    assert head.uvs is not None
    assert head.uvs.shape == (head.n_verts, 2)
    for mp in head.meshes.values():
        assert mp.uvs is not None
        assert mp.uvs.shape == (mp.n_verts, 2)
        assert np.isfinite(mp.uvs).all()


def test_write_glb_emits_texcoord0_explicit_and_cylindrical_fallback(tmp_path, bases):
    import sys

    sys.path.insert(0, str(WS / "anthroforge-v2" / "qa-gauntlet"))
    import validate_glb as v1

    base = bases.load("makehuman_hm08")
    # 1. Legacy caller with uvs=None gets cylindrical fallback TEXCOORD_0
    out_fb = write_glb(tmp_path / "fallback_uv.glb", base.positions, base.triangles)
    rep_fb = v1.validate(str(out_fb), role="avatar", require_uvs=True)
    assert rep_fb["texcoord0_present"] is True
    assert rep_fb["texcoord0_nonzero"] is True
    assert rep_fb["status"]["uvs"] == "ok"
    assert rep_fb["degenerate_triangles"] == 0

    gltf_fb, bin_fb = v1.parse_glb(str(out_fb))
    prim_fb = gltf_fb["meshes"][0]["primitives"][0]
    assert "TEXCOORD_0" in prim_fb["attributes"]
    uv_fb = v1.read_accessor(gltf_fb, bin_fb, prim_fb["attributes"]["TEXCOORD_0"])
    assert uv_fb.shape == (base.n_verts, 2)
    assert np.isfinite(uv_fb).all()
    assert float(uv_fb.min()) >= -1e-6 and float(uv_fb.max()) <= 1.0 + 1e-6

    # 2. Explicit custom UVs survive bit-exact in float32
    custom_uvs = np.stack([
        np.linspace(0.05, 0.95, base.n_verts, dtype=np.float32),
        np.linspace(0.10, 0.90, base.n_verts, dtype=np.float32),
    ], axis=1)
    out_exp = write_glb(tmp_path / "explicit_uv.glb", base.positions, base.triangles, uvs=custom_uvs)
    gltf_exp, bin_exp = v1.parse_glb(str(out_exp))
    uv_exp = v1.read_accessor(
        gltf_exp, bin_exp, gltf_exp["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"]
    )
    assert np.allclose(uv_exp, custom_uvs, atol=1e-6)

    # 3. Invalid UV shape or non-finite values raise GeometryError
    with pytest.raises(GeometryError, match="uvs must have shape"):
        write_glb(tmp_path / "bad_uv_shape.glb", base.positions, base.triangles, uvs=np.zeros((10, 2)))
    bad_uv = custom_uvs.copy()
    bad_uv[0, 0] = np.nan
    with pytest.raises(GeometryError, match="non-finite"):
        write_glb(tmp_path / "bad_uv_nan.glb", base.positions, base.triangles, uvs=bad_uv)


def test_validate_glb_enforces_uv_gate_with_require_uvs(tmp_path):
    import sys

    sys.path.insert(0, str(WS / "anthroforge-v2" / "qa-gauntlet"))
    import validate_glb as v1

    # Zero-UV mesh warns by default, fails under require_uvs=True for avatar, warns for import
    pos = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    tris = np.array([[0, 1, 2]], dtype=np.int64)
    zero_uv = np.zeros((3, 2), dtype=np.float32)
    out = write_glb(tmp_path / "zero_uv.glb", pos, tris, uvs=zero_uv)

    rep_default = v1.validate(str(out), role="avatar")
    assert rep_default["texcoord0_present"] is True
    assert rep_default["texcoord0_nonzero"] is False
    assert rep_default["status"]["uvs"] == "warn"

    rep_strict = v1.validate(str(out), role="avatar", require_uvs=True)
    assert rep_strict["status"]["uvs"] == "fail"

    rep_import = v1.validate(str(out), role="import", require_uvs=True)
    assert rep_import["status"]["uvs"] == "warn"


