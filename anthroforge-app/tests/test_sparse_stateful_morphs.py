"""Tests for sparse float64 instance packs, stateful CharacterSession,
optional float32 GLB morph targets, provenance gating, web bundles,
and Node.js <-> Python couplings.js parity."""

from __future__ import annotations

import json
import statistics
import struct
import subprocess
import time
from pathlib import Path

import numpy as np
import pytest

from core.bases import BaseRegistry
from core.build import (
    CharacterSession,
    Library,
    build_character,
    build_web_bundle,
    evaluate_provenance_summary,
    provenance_tier,
)
from core.character import Character
from core.geometry import (
    InstanceField,
    count_flips,
    export_positions,
    face_normals,
    load_instance,
    write_glb,
)
from core.sliders import evaluate_effective_vector

APP = Path(__file__).resolve().parent.parent
WORKSPACE = APP.parent
QA_SCRIPT = WORKSPACE / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py"
INSTANCES_DIR = APP / "library" / "instances"
WEB_BUNDLES_DIR = APP / "telegram-miniapp" / "web-bundles"
NODE_PARITY_SCRIPT = APP / "tests" / "test_couplings_js.mjs"

CORE_PRESETS = [
    "orc_bara_strongman.afchar.json",
    "orc_bara_bodybuilder.afchar.json",
    "pyn.afchar.json",
    "sen.afchar.json",
    "sen_muscle_bear.afchar.json",
    "jorge.afchar.json",
]


def _read_glb_json(path: Path) -> dict:
    data = path.read_bytes()
    jlen = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20 : 20 + jlen].decode("utf-8"))


def _read_glb_body_positions(path: Path) -> np.ndarray:
    data = path.read_bytes()
    jlen = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(data[20 : 20 + jlen].decode("utf-8"))
    bin_off = 20 + jlen + 8
    acc_idx = gltf["meshes"][0]["primitives"][0]["attributes"]["POSITION"]
    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    start = bin_off + bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    return np.frombuffer(data, dtype="<f4", count=acc["count"] * 3, offset=start).reshape(-1, 3)


def _run_qa(glb_path: Path, tmp_dir: Path) -> dict:
    out_dir = tmp_dir / f"{glb_path.stem}_qa"
    subprocess.run(
        ["python3", str(QA_SCRIPT), str(glb_path), "--out", str(out_dir)],
        capture_output=True,
        text=True,
        check=True,
    )
    results = sorted(out_dir.glob("*.qa.json"))
    assert results, f"validate_glb.py produced no *.qa.json in {out_dir}"
    return json.loads(results[0].read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. Sparse float64 .npz instance packs
# ---------------------------------------------------------------------------

def test_sparse_instance_packs_size_format_and_fold_gate():
    """All 11 hm08 packs use sparse float64 format; the 4 body.definition.*
    packs total < 100 KB; all 11 pass +1.0 fold gate with 0 body flips;
    body.belly.protrusion retains >= +0.00175 min normal dot."""
    lib = Library.load()
    base = lib.bases.load("makehuman_hm08")

    def_packs = sorted(INSTANCES_DIR.glob("body.definition.*__makehuman_hm08.npz"))
    assert len(def_packs) == 4
    total_def_bytes = sum(p.stat().st_size for p in def_packs)
    assert total_def_bytes < 100_000, f"body.definition.* total {total_def_bytes} B >= 100 KB"

    checked = 0
    belly_min_dot = None
    for sid in lib.sliders.ids():
        rec = lib.sliders.find(sid)
        inst = (rec.instances or {}).get("makehuman_hm08")
        pack_path = INSTANCES_DIR / f"{sid}__makehuman_hm08.npz"
        if not inst or not pack_path.is_file():
            continue
        with np.load(pack_path) as data:
            assert "sparse_format" in data and int(data["sparse_format"]) == 1
            assert "linear__idx" in data and "linear__val" in data
            assert data["linear__idx"].dtype in (np.uint16, np.uint32)
            assert data["linear__val"].dtype == np.float64

        fld = load_instance(
            rec.id, inst, "makehuman_hm08", base.n_verts, WORKSPACE,
            source_verts=base.source_n_verts,
        )
        assert fld.is_sparse
        pos = base.positions.copy()
        fld.accumulate_into(pos, 1.0)
        flips_body = count_flips(base.positions, pos, base.triangles, base.body_face_mask)
        assert flips_body == 0, f"{rec.id} flipped {flips_body} body faces at +1.0"
        if rec.id == "body.belly.protrusion":
            dots = np.einsum(
                "ij,ij->i",
                face_normals(base.positions, base.triangles),
                face_normals(pos, base.triangles),
            )[base.body_face_mask]
            belly_min_dot = float(dots.min())
        checked += 1

    assert checked == 11
    assert belly_min_dot is not None and belly_min_dot >= 0.00175


def test_dense_npz_fallback_still_loads(tmp_path):
    """Legacy dense .npz packs remain loadable alongside sparse packs."""
    n_verts = 16
    lin = np.zeros((n_verts, 3), dtype=np.float64)
    lin[3] = [0.01, -0.02, 0.03]
    dense_path = tmp_path / "legacy_dense.npz"
    np.savez_compressed(dense_path, linear=lin)
    fld = load_instance(
        "body.test.dense",
        {"arrays": {"pack": str(dense_path.relative_to(tmp_path)), "linear": "linear"}},
        "makehuman_hm08",
        n_verts,
        tmp_path,
    )
    assert not fld.is_sparse
    np.testing.assert_allclose(fld.at(1.0), lin, atol=1e-12)


# ---------------------------------------------------------------------------
# 2. Stateful CharacterSession parity & performance
# ---------------------------------------------------------------------------

def test_character_session_matches_build_character_across_core_presets(tmp_path):
    """CharacterSession reproduces build_character() positions within 2e-7 m
    across all 6 core presets including sen.afchar.json (both direct and stepped)."""
    lib = Library.load()
    presets_dir = APP / "library" / "presets"

    for fname in CORE_PRESETS:
        char = Character.load(presets_dir / fname)
        glb = tmp_path / f"{char.id}.glb"
        rep = build_character(char, out_path=glb, library=lib, run_qa=False, allow_study_tier=True)
        sess = CharacterSession(char, library=lib)
        glb_pos = _read_glb_body_positions(glb).astype(np.float64)
        sess_pos = export_positions(sess.positions).astype(np.float64, copy=True)
        sess_pos[:, 1] -= float(sess.positions[:, 2].min())
        if rep.export_scale != 1.0:
            sess_pos *= rep.export_scale
        if sess.base.has_uvs and "body" in sess.base.face_group_names:
            if rep.head_base_id:
                from core.rig import trim_body_for_anthro_head

                base_yup = export_positions(sess.base.positions).astype(np.float64, copy=True)
                base_yup[:, 1] -= float(sess.base.positions[:, 2].min())
                used_v, _, _ = trim_body_for_anthro_head(base_yup, sess.base.triangles, sess.base.body_end)
            else:
                used_v = np.unique(sess.base.triangles[sess.base.face_group_mask("body")].ravel())
            err = float(np.max(np.abs(sess_pos[used_v] - glb_pos[:len(used_v)])))
        else:
            err = float(np.max(np.abs(sess_pos - glb_pos[:len(sess_pos)])))
        assert err < 2e-7, f"{fname}: max error {err:.3e} m >= 2e-7 m"
        assert sess.flips_body == rep.flips_body == 0

    # Also verify incremental stepping into sen.afchar.json
    sen = Character.load(presets_dir / "sen.afchar.json")
    sen_glb = tmp_path / "sen_ref.glb"
    rep_sen = build_character(sen, out_path=sen_glb, library=lib, run_qa=False, allow_study_tier=True)
    empty_sen = Character.from_dict({
        "format": "anthroforge.character",
        "version": 1,
        "name": "SenStepped",
        "base": dict(sen.base),
        "sliders": {},
    })
    sess = CharacterSession(empty_sen, library=lib)
    for sid, val in sen.sliders.items():
        sess.set_sliders({sid: val})
    sen_glb_pos = _read_glb_body_positions(sen_glb).astype(np.float64)
    sen_sess_pos = export_positions(sess.positions).astype(np.float64, copy=True)
    sen_sess_pos[:, 1] -= float(sess.positions[:, 2].min())
    if rep_sen.export_scale != 1.0:
        sen_sess_pos *= rep_sen.export_scale
    if sess.base.has_uvs and "body" in sess.base.face_group_names:
        if rep_sen.head_base_id:
            from core.rig import trim_body_for_anthro_head

            base_yup = export_positions(sess.base.positions).astype(np.float64, copy=True)
            base_yup[:, 1] -= float(sess.base.positions[:, 2].min())
            used_v, _, _ = trim_body_for_anthro_head(base_yup, sess.base.triangles, sess.base.body_end)
        else:
            used_v = np.unique(sess.base.triangles[sess.base.face_group_mask("body")].ravel())
        err = float(np.max(np.abs(sen_sess_pos[used_v] - sen_glb_pos[:len(used_v)])))
    else:
        err = float(np.max(np.abs(sen_sess_pos - sen_glb_pos[:len(sen_sess_pos)])))
    assert err < 2e-7, f"sen stepped max error {err:.3e} m >= 2e-7 m"


def test_character_session_single_slider_latency_under_2ms():
    """Single-slider steps in CharacterSession run in < 2.0 ms p50 with regional fold checks."""
    lib = Library.load()
    char = Character.from_dict({
        "format": "anthroforge.character",
        "version": 1,
        "name": "LatencyBench",
        "base": {"body": "makehuman_hm08"},
        "sliders": {"body.build.muscle": 0.4, "body.belly.protrusion": 0.3},
    })
    sess = CharacterSession(char, library=lib)
    # Warm caches
    for sid in ("body.belly.protrusion", "body.definition.flat_abs", "body.neck.mass"):
        sess.set_sliders({sid: 0.25})

    for sid in ("body.belly.protrusion", "body.definition.flat_abs", "body.neck.mass"):
        samples = []
        for i in range(40):
            v = (i % 10) / 9.0
            t0 = time.perf_counter()
            rep = sess.set_sliders({sid: v})
            samples.append((time.perf_counter() - t0) * 1000.0)
            assert rep.incremental is True
            assert rep.flips_body == 0
        p50 = statistics.median(samples)
        assert p50 < 2.0, f"{sid} p50={p50:.3f} ms >= 2.0 ms"


def test_sparse_200_sliders_45k_vertices_full_recompute_under_100ms():
    """Full recomputation across 200 active sparse sliders on 45,000 vertices < 100 ms p50."""
    rng = np.random.default_rng(12345)
    n_verts = 45_000
    base_pos = rng.standard_normal((n_verts, 3))
    fields = []
    for i in range(200):
        k = 1200
        idx = np.sort(rng.choice(n_verts, size=k, replace=False)).astype(np.uint32)
        val = rng.standard_normal((k, 3)) * 0.01
        fields.append(InstanceField.from_sparse(f"body.synth.{i}", "synth_45k", n_verts, idx, val))
    weights = rng.uniform(-1.0, 1.0, size=200)

    times = []
    for _ in range(10):
        t0 = time.perf_counter()
        pos = base_pos.copy()
        for fld, w in zip(fields, weights):
            fld.accumulate_into(pos, float(w))
        times.append((time.perf_counter() - t0) * 1000.0)
    p50 = statistics.median(times)
    assert p50 < 100.0, f"200 sliders x 45k verts p50={p50:.3f} ms >= 100 ms"


# ---------------------------------------------------------------------------
# 3. Optional float32 GLB morph targets & QA gauntlet validation
# ---------------------------------------------------------------------------

def test_glb_morph_targets_and_default_morphless_export(tmp_path):
    """Default write_glb/build_character stays morphless; include_morphs=True
    emits glTF 2.0 float32 morph targets (using accessor.sparse when it saves bytes),
    zeros solver dust <= 1e-7 m, and passes validate_glb.py."""
    import sys

    sys.path.insert(0, str(WORKSPACE / "anthroforge-v2" / "qa-gauntlet"))
    import validate_glb as vglb

    lib = Library.load()
    char = Character.from_dict({
        "format": "anthroforge.character",
        "version": 1,
        "name": "MorphCheck",
        "base": {"body": "makehuman_hm08"},
        "sliders": {"body.belly.protrusion": 0.6, "body.definition.flat_abs": 0.4},
    })

    baked_path = tmp_path / "baked.glb"
    build_character(
        char, out_path=baked_path, library=lib, run_qa=False, include_morphs=False, allow_study_tier=True
    )
    baked_gltf = _read_glb_json(baked_path)
    assert "targets" not in baked_gltf["meshes"][0]["primitives"][0]

    morph_path = tmp_path / "with_morphs.glb"
    rep = build_character(
        char, out_path=morph_path, library=lib, run_qa=True, include_morphs=True, allow_study_tier=True
    )
    assert rep.ok is True
    assert rep.qa is not None
    assert rep.qa["parses"] is True
    assert rep.qa["status"]["morphs"] == "ok"

    morph_gltf, morph_bin = vglb.parse_glb(str(morph_path))
    prim = morph_gltf["meshes"][0]["primitives"][0]
    assert "targets" in prim and len(prim["targets"]) == 13
    assert len(morph_gltf["meshes"][0]["weights"]) == 13
    assert len(morph_gltf["meshes"][0]["extras"]["targetNames"]) == 13
    sparse_targets = [
        t["POSITION"] for t in prim["targets"] if "sparse" in morph_gltf["accessors"][t["POSITION"]]
    ]
    assert len(sparse_targets) >= 1, "Zero-heavy morph targets should emit glTF 2.0 accessor.sparse"
    for t in prim["targets"]:
        arr_t = vglb.read_accessor(morph_gltf, morph_bin, t["POSITION"])
        assert np.isfinite(arr_t).all()

    # Solver dust <= 1e-7 m is zeroed before float32 cast in write_glb
    base = lib.bases.load("makehuman_hm08")
    dust = np.zeros_like(base.positions)
    dust[0] = [5e-8, -1e-7, 2e-8]
    dust[1] = [0.01, 0.0, 0.0]
    dust_path = tmp_path / "dust_morph.glb"
    write_glb(
        dust_path,
        export_positions(base.positions),
        base.triangles,
        morph_targets=[("dust_test", dust)],
        morph_weights=[0.5],
    )
    qa = _run_qa(dust_path, tmp_path)
    assert qa["parses"] is True and qa["status"]["morphs"] == "ok"
    gltf, binbuf = vglb.parse_glb(str(dust_path))
    t_acc_idx = gltf["meshes"][0]["primitives"][0]["targets"][0]["POSITION"]
    t_acc = gltf["accessors"][t_acc_idx]
    assert "sparse" in t_acc and t_acc["sparse"]["count"] == 1
    arr = vglb.read_accessor(gltf, binbuf, t_acc_idx)
    np.testing.assert_array_equal(arr[0], np.zeros(3, dtype=np.float32))
    assert abs(float(arr[1, 0]) - 0.01) < 1e-6


def test_web_bundles_pass_qa_and_carry_provenance(tmp_path):
    """Static web bundle for makehuman_hm08 passes validate_glb.py and carries
    provenance tiers into its manifest; study-only sliders refuse clean stamp."""
    glb_path = WEB_BUNDLES_DIR / "makehuman_hm08.morphs.glb"
    reg_path = WEB_BUNDLES_DIR / "makehuman_hm08.registry.json"
    assert glb_path.is_file() and reg_path.is_file()

    qa = _run_qa(glb_path, tmp_path)
    assert qa["parses"] is True
    assert qa["status"]["morphs"] == "ok"
    assert all(v != "fail" for v in qa["status"].values())

    manifest = json.loads(reg_path.read_text(encoding="utf-8"))
    assert manifest["base_id"] == "makehuman_hm08"
    assert len(manifest["target_names"]) == 13
    assert len(manifest["sliders"]) >= 110
    assert any(s["provenance"]["tier"] == "study-only" for s in manifest["sliders"])
    assert any(s["provenance"]["tier"] == "build" for s in manifest["sliders"])

    lib = Library.load()
    # Study-only slider refuses clean stamp
    study_summary = evaluate_provenance_summary(lib.sliders, {"body.belly.protrusion": 0.5})
    assert study_summary["clean_stamp_eligible"] is False
    assert "body.belly.protrusion" in study_summary["study_only_sliders"]

    # Build-tier slider allows clean stamp
    build_sids = [
        sid for sid in lib.sliders.ids()
        if provenance_tier(lib.sliders.find(sid).provenance) == "build"
    ]
    assert build_sids
    build_summary = evaluate_provenance_summary(lib.sliders, {build_sids[0]: 0.5})
    assert build_summary["clean_stamp_eligible"] is True
    assert build_summary["study_only_sliders"] == []


# ---------------------------------------------------------------------------
# 4. Node.js <-> Python couplings.js parity (< 1e-9)
# ---------------------------------------------------------------------------

def test_couplings_js_matches_python_within_1e9():
    """couplings.js matches core/sliders.py:evaluate_effective_vector() within
    1e-9 across all presets and coupling edge cases."""
    lib = Library.load()
    manifest = json.loads((WEB_BUNDLES_DIR / "makehuman_hm08.registry.json").read_text(encoding="utf-8"))

    raw_cases: list[tuple[str, dict[str, float]]] = [
        ("empty", {}),
        ("bare_belly", {"body.muscle": 0.1, "body.belly.pot": 0.9}),
        ("power_belly_lifter", {"body.muscle": 0.85, "body.belly.pot": 0.7, "body.tissue.fat": 0.5}),
        ("chest_gap_and_clamp", {"body.muscle": 0.9, "body.chest.pectoral_mass": 0.1, "head.brow.projection": 500.0}),
        ("tissue_wrap_stiff_sides", {"body.tissue.fat": 0.8, "body.belly.pot": 0.9, "body.flanks": 0.05}),
        ("definition_attenuated", {"body.muscle": 0.8, "body.tissue.fat": 0.75, "body.definition.flat_abs": 1.0}),
    ]
    presets_dir = APP / "library" / "presets"
    for p in sorted(presets_dir.glob("*.afchar.json")):
        c = Character.load(p)
        raw_cases.append((f"preset:{p.stem}", dict(c.sliders)))

    cases_payload = []
    for name, raw in raw_cases:
        eff = evaluate_effective_vector(lib.sliders, lib.couplings, raw)
        prov = evaluate_provenance_summary(lib.sliders, eff.sliders)
        cases_payload.append({
            "name": name,
            "raw": raw,
            "expected_sliders": eff.sliders,
            "expected_derived": eff.derived,
            "expected_warning_count": len(eff.warnings),
            "expected_clean_stamp": prov["clean_stamp_eligible"],
        })

    payload = {
        "sliders": manifest["sliders"],
        "couplings": manifest["couplings"],
        "bundle_registry": manifest,
        "cases": cases_payload,
    }
    proc = subprocess.run(
        ["node", str(NODE_PARITY_SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["ok"] is True
    assert out["global_max_err"] < 1e-9
    assert len(out["cases"]) == len(raw_cases)
