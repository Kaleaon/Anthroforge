"""Strict fold, licence-tier, composite-stacking, share-code provenance,
conformance stamping, CREDITS.txt, and reference-normal QA gate tests."""

from __future__ import annotations

import json
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from core import sharecode
from core.bases import BasePackage
from core.build import Library, build_character
from core.character import Character
from core.errors import (
    EXPORT_VALIDATION,
    LICENCE_TIER,
    SLIDER_RANGE,
    GeometryError,
    LicenceError,
    ValidationError,
)
from core.geometry import InstanceField, write_glb
from core.sliders import SliderRecord, SliderRegistry, resolve_slider_provenance
from mcp import server

APP = Path(__file__).resolve().parent.parent
LIB = APP / "library"
QA_GAUNTLET = APP.parent / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py"


@pytest.fixture(scope="module")
def library():
    return Library.load(LIB)


def _read_glb_json(glb_path: Path) -> dict:
    raw = glb_path.read_bytes()
    json_len, chunk_type = struct.unpack_from("<I4s", raw, 12)
    assert chunk_type == b"JSON"
    return json.loads(raw[20 : 20 + json_len].decode("utf-8"))


# ---------------------------------------------------------------------------
# Requirement 1 & Guardrail 3: Fail-closed fold gate & allow_broken override
# ---------------------------------------------------------------------------


def test_default_export_blocks_folded_mesh_and_writes_no_glb(tmp_path, library, monkeypatch):
    import core.build as build

    pos = np.array([
        [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0], [1.0, 0.0, 1.0], [0.0, 1.0, 1.0],
    ])
    tris = np.array([[0, 1, 2], [3, 4, 5]])
    synthetic = BasePackage(
        id="makehuman_hm08", record={}, positions=pos, triangles=tris, navel=0, body_end=3,
    )
    flip_delta = np.zeros_like(pos)
    flip_delta[:3, 0] = -2.0 * pos[:3, 0] - 0.5

    monkeypatch.setattr(library.bases, "load", lambda _bid: synthetic)
    monkeypatch.setattr(
        build,
        "load_instance",
        lambda sid, inst, bid, n_verts, ws, variant=None, source_verts=None: InstanceField(
            sid, bid, flip_delta
        ),
    )
    out_glb = tmp_path / "should_not_exist.glb"
    char = Character(name="Folded", sliders={"body.belly.protrusion": 1.0})

    with pytest.raises(GeometryError) as exc_info:
        build_character(char, library, out_path=out_glb, allow_study_tier=True, run_qa=False)

    err = exc_info.value
    assert err.code == EXPORT_VALIDATION
    assert err.recovery is not None and "allow_broken" in err.recovery
    assert "body.belly.protrusion" in str(err)
    assert not out_glb.exists()
    assert not (tmp_path / "CREDITS.txt").exists()


def test_allow_broken_override_writes_diagnostic_glb_stamped_broken(tmp_path, library, monkeypatch):
    import core.build as build

    pos = np.array([
        [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0], [1.0, 0.0, 1.0], [0.0, 1.0, 1.0],
    ])
    tris = np.array([[0, 1, 2], [3, 4, 5]])
    synthetic = BasePackage(
        id="makehuman_hm08", record={}, positions=pos, triangles=tris, navel=0, body_end=3,
    )
    flip_delta = np.zeros_like(pos)
    flip_delta[:3, 0] = -2.0 * pos[:3, 0] - 0.5

    monkeypatch.setattr(library.bases, "load", lambda _bid: synthetic)
    monkeypatch.setattr(
        build,
        "load_instance",
        lambda sid, inst, bid, n_verts, ws, variant=None, source_verts=None: InstanceField(
            sid, bid, flip_delta
        ),
    )

    out_glb = tmp_path / "diag_broken.glb"
    char = Character(name="Broken diag", sliders={"body.belly.protrusion": 1.0})
    rep = build_character(
        char,
        library,
        out_path=out_glb,
        allow_broken=True,
        allow_study_tier=True,
        run_qa=False,
    )
    assert out_glb.is_file()
    assert rep.ok is False
    assert rep.conformance == "broken"
    gltf = _read_glb_json(out_glb)
    assert gltf["asset"]["extras"]["conformance"] == "broken"


def test_mcp_export_run_defaults_strict_and_enforces_licence_gate(tmp_path):
    out_glb = tmp_path / "clean_reject.glb"
    with pytest.raises(LicenceError) as exc_info:
        server.call_tool(
            "export_run",
            {
                "character": {
                    "format": "anthroforge.character",
                    "version": 1,
                    "name": "Study reject",
                    "sliders": {"body.belly.protrusion": 1.0},
                },
                "out": str(out_glb),
            },
        )
    assert exc_info.value.code == LICENCE_TIER
    assert not out_glb.exists()

    # Clean build-tier export succeeds via MCP with conformance="clean"
    clean_glb = tmp_path / "clean_ok.glb"
    res = server.call_tool(
        "export_run",
        {
            "character": {
                "format": "anthroforge.character",
                "version": 1,
                "name": "Clean head",
                "sliders": {"head.muzzle.length": 20.0},
            },
            "out": str(clean_glb),
            "run_qa": False,
        },
    )
    assert res["ok"] is True
    assert res["conformance"] == "clean"
    assert res["licence_tier"] == "build"
    assert res["credits_path"] is None
    assert clean_glb.is_file()
    assert _read_glb_json(clean_glb)["asset"]["extras"]["conformance"] == "clean"


# ---------------------------------------------------------------------------
# Requirement 3: Safe lower bounds & structured SLIDER_RANGE warnings
# ---------------------------------------------------------------------------


def test_safe_lower_bounds_emit_structured_slider_range_warnings(library):
    belly = library.sliders.get("body.belly.protrusion")
    assert belly.range_min == 0.0 and belly.safe_min == 0.0
    applied, warns = belly.clamp(-0.5)
    assert applied == 0.0
    assert len(warns) == 1
    assert warns[0].kind == "range"
    assert warns[0].code == SLIDER_RANGE

    # Safe lower bound warning when range_min <= v < safe_min
    brow = library.sliders.get("head.brow.projection")
    applied_b, warns_b = brow.clamp(-48.0)
    assert applied_b == -48.0
    assert len(warns_b) == 1
    assert warns_b[0].kind == "safe"
    assert warns_b[0].code == SLIDER_RANGE


# ---------------------------------------------------------------------------
# Requirement 4: validate_glb.py reference-normal inversion detection
# ---------------------------------------------------------------------------


def test_validate_glb_detects_inverted_normals_against_reference(tmp_path, library):
    sys.path.insert(0, str(QA_GAUNTLET.parent))
    import validate_glb as v1

    base = library.bases.load("makehuman_hm08")
    ref_npz = LIB / "bases" / "makehuman_hm08.npz"

    # 1. Clean mesh passes reference normal check
    clean_glb = write_glb(tmp_path / "clean.glb", base.positions, base.triangles)
    rep_ok = v1.validate(str(clean_glb), role="avatar", reference=str(ref_npz))
    assert rep_ok["reference_checked_faces"] == len(base.triangles)
    assert rep_ok["reference_flipped_faces"] == 0
    assert rep_ok["status"]["geometry"] == "ok"
    assert rep_ok["blocked"] is False

    # 2. Partially inverted mesh (only 12 faces flipped, positive closed volume!)
    # must still fail geometry and set blocked=True when reference is given.
    bad_tris = base.triangles.copy()
    bad_tris[:12] = bad_tris[:12, [0, 2, 1]]
    inv_glb = write_glb(tmp_path / "partial_inv.glb", base.positions, bad_tris)
    rep_bad = v1.validate(str(inv_glb), role="avatar", reference=str(ref_npz))
    assert rep_bad["reference_flipped_faces"] == 12
    assert rep_bad["status"]["geometry"] == "fail"
    assert rep_bad["blocked"] is True

    # 3. CLI --reference writes report into --out directory with geometry: fail & blocked: true
    out_dir = tmp_path / "cli_qa"
    proc = subprocess.run(
        [
            sys.executable,
            str(QA_GAUNTLET),
            str(inv_glb),
            "--role",
            "avatar",
            "--reference",
            str(ref_npz),
            "--out",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.returncode == 0
    cli_rep = json.loads((out_dir / "partial_inv.qa.json").read_text(encoding="utf-8"))
    assert cli_rep["status"]["geometry"] == "fail"
    assert cli_rep["blocked"] is True
    assert cli_rep["reference_flipped_faces"] == 12


# ---------------------------------------------------------------------------
# Requirements 5 & 6: Licence gates, conformance stamps, and CREDITS.txt
# ---------------------------------------------------------------------------


def test_all_15_presets_fail_clean_mode_and_pass_study_opt_in_with_credits(tmp_path, library):
    preset_files = sorted((LIB / "presets").glob("*.afchar.json"))
    assert len(preset_files) == 15

    for pf in preset_files:
        char = Character.load(pf)
        clean_out = tmp_path / "clean" / f"{pf.stem}.glb"
        with pytest.raises(LicenceError) as exc_info:
            build_character(char, library, out_path=clean_out, run_qa=False)
        assert exc_info.value.code == LICENCE_TIER
        assert not clean_out.exists()

        study_dir = tmp_path / "study" / pf.stem
        study_out = study_dir / f"{pf.stem}.glb"
        rep = build_character(
            char, library, out_path=study_out, allow_study_tier=True, run_qa=False
        )
        assert rep.ok is True
        assert rep.flips_body == 0
        assert rep.conformance == "study"
        assert rep.licence_tier == "study"
        assert rep.credits_path is not None
        credits_file = Path(rep.credits_path)
        assert credits_file.name == "CREDITS.txt" and credits_file.is_file()
        credits_text = credits_file.read_text(encoding="utf-8")
        assert "Conformance: study" in credits_text
        assert "NOT FOR REDISTRIBUTION" in credits_text

        gltf = _read_glb_json(study_out)
        extras = gltf["asset"]["extras"]
        assert extras["conformance"] == "study"
        assert extras["licence_tier"] == "study"
        assert extras["credits_file"] == "CREDITS.txt"
        assert len(extras["study_sliders"]) > 0


def test_attributed_build_tier_export_writes_credits_in_clean_mode(tmp_path, library):
    attr_rec = SliderRecord.from_dict({
        "id": "body.test.attributed",
        "label": "Attributed CC BY-SA test slider",
        "group": "body/torso",
        "range": {"min": 0.0, "max": 1.0, "default": 0.0},
        "provenance": {
            "licence": "CC BY-SA 4.0",
            "source": "Community morph pack",
            "attribution": "Jane Creator (CC BY-SA 4.0)",
        },
    })
    custom_sliders = SliderRegistry([library.sliders.get(sid) for sid in library.sliders.ids()] + [attr_rec])
    custom_lib = Library(sliders=custom_sliders, couplings=library.couplings, bases=library.bases)

    out_glb = tmp_path / "attributed.glb"
    char = Character(name="Attributed", sliders={"body.test.attributed": 0.5})
    rep = build_character(char, custom_lib, out_path=out_glb, run_qa=False)
    assert rep.ok is True
    assert rep.conformance == "clean"
    assert rep.licence_tier == "build"
    assert rep.credits_path is not None
    credits_text = Path(rep.credits_path).read_text(encoding="utf-8")
    assert "Jane Creator (CC BY-SA 4.0)" in credits_text
    assert "Share-alike: YES" in credits_text
    extras = _read_glb_json(out_glb)["asset"]["extras"]
    assert extras["conformance"] == "clean"
    assert extras["share_alike"] is True
    assert extras["credits_file"] == "CREDITS.txt"


def test_reference_tier_slider_always_blocked_even_with_study_opt_in(tmp_path, library):
    ref_rec = SliderRecord.from_dict({
        "id": "body.test.reference",
        "label": "Reference only",
        "group": "body/torso",
        "range": {"min": 0.0, "max": 1.0, "default": 0.0},
        "provenance": {"licence": "reference (measure only)"},
    })
    custom_sliders = SliderRegistry([library.sliders.get(sid) for sid in library.sliders.ids()] + [ref_rec])
    custom_lib = Library(sliders=custom_sliders, couplings=library.couplings, bases=library.bases)

    out_glb = tmp_path / "ref.glb"
    char = Character(name="Ref", sliders={"body.test.reference": 0.5})
    with pytest.raises(LicenceError) as exc_info:
        build_character(char, custom_lib, out_path=out_glb, allow_study_tier=True, run_qa=False)
    assert exc_info.value.code == LICENCE_TIER
    assert not out_glb.exists()


# ---------------------------------------------------------------------------
# Requirement 7: Block stacking composite sliders over component sliders
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "component_id",
    ["body.build.muscle", "body.build.chest_width", "body.build.tissue_strongman"],
)
def test_composite_slider_stacking_blocked_by_validator_and_export(tmp_path, library, component_id):
    char = Character(
        name="Stacked",
        sliders={"body.build.bara_strongman": 0.8, component_id: 0.5},
    )
    vrep = char.validate(library.sliders)
    assert not vrep.ok
    assert any(
        SLIDER_RANGE in err and "body.build.bara_strongman" in err and component_id in err
        for err in vrep.errors
    )

    out_glb = tmp_path / "stacked.glb"
    with pytest.raises(ValidationError) as exc_info:
        build_character(char, library, out_path=out_glb, allow_study_tier=True, run_qa=False)
    assert exc_info.value.code == SLIDER_RANGE
    assert not out_glb.exists()


def test_composite_slider_with_zero_component_is_allowed(library):
    char = Character(
        name="Zero comp",
        sliders={"body.build.bara_strongman": 1.0, "body.build.muscle": 0.0},
    )
    assert char.validate(library.sliders).ok is True


# ---------------------------------------------------------------------------
# Requirement 8: Share-code decoding recomputes licence tiers before export
# ---------------------------------------------------------------------------


def test_sharecode_decode_recomputes_licence_tiers_and_enforces_export_gate(tmp_path, library):
    sen = Character.load(LIB / "presets" / "sen.afchar.json")
    code = sharecode.encode(sen)

    # 1. Explicit registry passed to decode() populates recomputed provenance
    decoded_with_reg = sharecode.decode(code, registry=library.sliders)
    assert decoded_with_reg.provenance["licence_tier"] == "study"
    assert decoded_with_reg.provenance["recomputed_from_registry"] is True
    assert len(decoded_with_reg.provenance["study_sliders"]) > 0

    # 2. Even decoded without registry (stripped provenance == {}), export still
    # recomputes from SliderRegistry and rejects clean mode!
    decoded_bare = sharecode.decode(code)
    assert decoded_bare.provenance == {}
    vrep = decoded_bare.validate(library.sliders)
    assert vrep.provenance_summary is not None
    assert vrep.provenance_summary.tier == "study"

    out_glb = tmp_path / "from_code.glb"
    with pytest.raises(LicenceError) as exc_info:
        build_character(decoded_bare, library, out_path=out_glb, run_qa=False)
    assert exc_info.value.code == LICENCE_TIER
    assert not out_glb.exists()

    # 3. Opting in exports with study conformance stamp + CREDITS.txt
    rep = build_character(
        decoded_bare, library, out_path=out_glb, allow_study_tier=True, run_qa=False
    )
    assert rep.ok is True
    assert rep.conformance == "study"
    assert (tmp_path / "CREDITS.txt").is_file()


# ---------------------------------------------------------------------------
# Constraint 2: Normal-dot + provenance checks under 50 ms on 36,972 tris
# ---------------------------------------------------------------------------


def test_normal_dot_and_provenance_checks_under_50ms_on_36972_tris(library):
    sys.path.insert(0, str(QA_GAUNTLET.parent))
    import validate_glb as v1

    rng = np.random.default_rng(42)
    n_tris = 36_972
    n_verts = 19_158
    pos = rng.standard_normal((n_verts, 3))
    tris = rng.integers(0, n_verts, size=(n_tris, 3), dtype=np.int64)
    ref_normals = v1._unit_face_normals(pos, tris)
    deformed = pos + 0.001 * rng.standard_normal((n_verts, 3))
    sen = Character.load(LIB / "presets" / "sen.afchar.json")

    # Warm-up
    _ = v1._unit_face_normals(deformed, tris)
    _ = resolve_slider_provenance(sen.sliders, library.sliders)

    t0 = time.perf_counter()
    cur_normals = v1._unit_face_normals(deformed, tris)
    dots = np.einsum("ij,ij->i", ref_normals, cur_normals)
    _ = int((dots < 0.0).sum())
    _ = resolve_slider_provenance(sen.sliders, library.sliders)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0, f"normal-dot + provenance took {elapsed_ms:.2f} ms (budget: 50 ms)"
