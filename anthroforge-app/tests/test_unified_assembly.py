"""Unified Core assembly, provenance, adult gating, offline bundle, and JS parity tests."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

APP = Path(__file__).resolve().parent.parent
REPO = APP.parent
LIB = APP / "library"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from core.build import Library, build_character
from core.character import Character
from core.errors import ProvenanceError
from core.sliders import evaluate_effective_vector
from scripts.build_web_bundle import publish_web_bundle

sys.path.insert(0, str(REPO / "anthroforge-v2" / "qa-gauntlet"))
import validate_glb as v1  # noqa: E402


@pytest.fixture(scope="module")
def library() -> Library:
    return Library.load(LIB)


def test_all_15_presets_both_bases_zero_flips_and_36_bone_skin(tmp_path, library):
    preset_files = sorted((LIB / "presets").glob("*.afchar.json"))
    assert len(preset_files) == 15

    extents = {}
    for base_id in ("makehuman_hm08", "makehuman_hm08_masculine"):
        for pf in preset_files:
            raw = json.loads(pf.read_text(encoding="utf-8"))
            raw["base"] = {"body": base_id, "head": "base-head-v5"}
            char = Character.from_dict(raw)
            out = tmp_path / f"{pf.stem}_{base_id}.glb"
            rep = build_character(char, library, out_path=out, allow_study_tier=True, run_qa=True)
            assert rep.flips_body == 0, f"{pf.stem} on {base_id} had {rep.flips_body} flips"
            assert rep.skinned is True
            assert rep.qa is not None
            assert rep.qa["blocked"] is False
            assert rep.qa["status"]["skin"] == "ok"
            assert rep.qa["status"]["contract"] == "ok"
            assert rep.qa["status"]["geometry"] == "ok"
            assert rep.qa["negative_volume_components"] == 0
            if base_id == "makehuman_hm08":
                extents[pf.stem] = rep.qa["max_extent_m"]

    # Physical height scaling: Sen (1.74x) must be substantially taller than Pyn (0.96x).
    assert extents["sen.afchar"] > 2.7
    assert extents["pyn.afchar"] < 1.9
    assert extents["sen.afchar"] > extents["pyn.afchar"] * 1.5


def test_composite_belly_fallback_deforms_when_protrusion_absent(tmp_path, library):
    for base_id in ("makehuman_hm08", "makehuman_hm08_masculine"):
        neutral = Character.from_dict({
            "format": "anthroforge.character",
            "version": 1,
            "id": "chr_test_neutral_belly",
            "name": "Neutral",
            "base": {"body": base_id, "head": "base-head-v5"},
            "sliders": {},
        })
        pot = Character.from_dict({
            "format": "anthroforge.character",
            "version": 1,
            "id": "chr_test_pot_belly",
            "name": "PotBelly",
            "base": {"body": base_id, "head": "base-head-v5"},
            "sliders": {"body.belly.pot": 0.9, "body.himbo.torso_belly": 0.8},
        })
        out_n = tmp_path / f"neutral_{base_id}.glb"
        out_p = tmp_path / f"pot_{base_id}.glb"
        rep_n = build_character(neutral, library, out_path=out_n)
        rep_p = build_character(pot, library, out_path=out_p, allow_study_tier=True)
        assert rep_n.flips_body == 0
        assert rep_p.flips_body == 0
        assert "body.belly.pot" in rep_p.applied

        g_n, b_n = v1.parse_glb(str(out_n))
        g_p, b_p = v1.parse_glb(str(out_p))
        pos_n = v1.read_accessor(g_n, b_n, 0)
        pos_p = v1.read_accessor(g_p, b_p, 0)
        max_disp = float(np.linalg.norm(pos_p - pos_n, axis=1).max())
        assert max_disp > 0.005, f"Expected belly displacement on {base_id}, got {max_disp}"


def test_assembled_parts_fur_and_materials_change_glb(tmp_path, library):
    base_char = Character.from_dict({
        "format": "anthroforge.character",
        "version": 1,
        "id": "chr_test_assembled",
        "name": "Assembled Wolf",
        "base": {"body": "makehuman_hm08", "head": "base-head-v5"},
        "sliders": {"body.build.muscle": 0.6},
        "species_preset": {"species": "wolf", "export_scale": 1.25},
        "parts": [
            {"slot": "tail", "part": "tail_wolf"},
            {"slot": "wings", "part": "wing_dragon"},
        ],
        "fur": {"profile": "species.wolf.coat"},
        "materials": {
            "colors": {
                "primary": "#5a6b7c",
                "secondary": "#e2e8f0",
                "accent": "#1e293b",
                "glow": "#00f2fe",
            }
        },
    })
    out = tmp_path / "assembled.glb"
    rep = build_character(base_char, library, out_path=out, allow_study_tier=True, run_qa=True)
    assert rep.flips_body == 0
    assert rep.skinned is True
    assert rep.export_scale == pytest.approx(1.25)
    assert rep.fur_profile == "species.wolf.coat"
    assert "tail:tail_wolf" in rep.parts_assembled
    assert "wings:wing_dragon" in rep.parts_assembled
    assert rep.qa is not None
    assert rep.qa["status"]["skin"] == "ok"
    assert rep.qa["status"]["contract"] == "ok"
    assert rep.qa["negative_volume_components"] == 0

    gltf, _ = v1.parse_glb(str(out))
    assert len(gltf["materials"]) > 1


def test_adult_anatomy_hidden_and_excluded_unless_enabled(tmp_path, library):
    rec = {
        "format": "anthroforge.character",
        "version": 1,
        "id": "chr_test_adult_gate",
        "name": "Adult Gate Test",
        "base": {"body": "makehuman_hm08", "head": "base-head-v5"},
        "sliders": {},
        "parts": [
            {"slot": "tail", "part": "tail_wolf"},
            {"slot": "pelvis", "part": "pelvis_canine"},
        ],
    }
    char = Character.from_dict(rec)
    out_sfw = tmp_path / "sfw.glb"
    out_adult = tmp_path / "adult.glb"

    rep_sfw = build_character(char, library, out_path=out_sfw, adult_content_enabled=False, run_qa=True)
    assert "pelvis:pelvis_canine" in rep_sfw.parts_excluded
    assert "pelvis:pelvis_canine" not in rep_sfw.parts_assembled
    assert "tail:tail_wolf" in rep_sfw.parts_assembled
    assert rep_sfw.qa["status"]["skin"] == "ok"

    rep_adult = build_character(char, library, out_path=out_adult, adult_content_enabled=True, run_qa=True)
    assert "pelvis:pelvis_canine" in rep_adult.parts_assembled
    assert "pelvis:pelvis_canine" not in rep_adult.parts_excluded
    assert rep_adult.qa["status"]["skin"] == "ok"
    assert out_adult.stat().st_size > out_sfw.stat().st_size


def test_clean_export_blocks_study_only_fields(tmp_path, library):
    char = Character.from_dict({
        "format": "anthroforge.character",
        "version": 1,
        "id": "chr_test_provenance",
        "name": "Study Only Test",
        "base": {"body": "makehuman_hm08", "head": "base-head-v5"},
        "sliders": {"body.build.bara_strongman": 0.5},
    })
    with pytest.raises(ProvenanceError):
        build_character(char, library, out_path=tmp_path / "blocked.glb", clean_export=True)

    # Non-clean (internal) export succeeds cleanly when study-tier is explicitly allowed.
    rep = build_character(
        char, library, out_path=tmp_path / "internal.glb", clean_export=False, allow_study_tier=True
    )
    assert rep.flips_body == 0


def test_offline_web_bundle_and_float32_morph_packs(tmp_path):
    out_web = tmp_path / "web"
    out_packs = tmp_path / "morph_packs"
    summary = publish_web_bundle(LIB, out_web, morph_packs_dir=out_packs)

    assert summary["presets"] == 15
    assert summary["sliders"] == 110
    assert summary["couplings"] == 8
    assert summary["fur_profiles"] == 8
    assert (out_web / "presets.js").is_file()
    assert (out_web / "library_bundle.js").is_file()

    hm08_glb = out_packs / "makehuman_hm08.morph_pack.glb"
    masc_glb = out_packs / "makehuman_hm08_masculine.morph_pack.glb"
    assert hm08_glb.is_file()
    assert masc_glb.is_file()

    gltf, _ = v1.parse_glb(str(hm08_glb))
    prim = gltf["meshes"][0]["primitives"][0]
    assert len(prim.get("targets", [])) >= 12
    # Every morph target POSITION accessor must be float32 (componentType 5126).
    for tgt in prim["targets"]:
        acc = gltf["accessors"][tgt["POSITION"]]
        assert acc["componentType"] == 5126
        assert acc["type"] == "VEC3"
    target_names = gltf["meshes"][0].get("extras", {}).get("targetNames", [])
    assert "body.belly.protrusion__LIN" in target_names
    assert "body.belly.protrusion__SAG" in target_names


def test_js_couplings_parity_with_python_across_all_15_presets(library):
    preset_files = sorted((LIB / "presets").glob("*.afchar.json"))
    assert len(preset_files) == 15

    script = r"""
const fs = require('fs');
const path = require('path');
const bundle = require('./telegram-miniapp/library_bundle.js');
const couplings = require('./telegram-miniapp/couplings.js');
const dir = path.join('library', 'presets');
const out = {};
for (const f of fs.readdirSync(dir).filter(x => x.endsWith('.afchar.json')).sort()) {
  const data = JSON.parse(fs.readFileSync(path.join(dir, f), 'utf8'));
  const res = couplings.evaluateEffectiveVector(data.sliders || {}, bundle);
  out[f] = { sliders: res.sliders, derived: res.derived };
}
process.stdout.write(JSON.stringify(out));
"""
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(APP),
        capture_output=True,
        text=True,
        check=True,
    )
    js_results = json.loads(proc.stdout)
    assert len(js_results) == 15

    for pf in preset_files:
        data = json.loads(pf.read_text(encoding="utf-8"))
        py_eff = evaluate_effective_vector(library.sliders, library.couplings, data.get("sliders") or {})
        js_eff = js_results[pf.name]
        assert set(js_eff["sliders"].keys()) == set(py_eff.sliders.keys())
        for sid, py_val in py_eff.sliders.items():
            assert js_eff["sliders"][sid] == pytest.approx(py_val, abs=1e-9), f"{pf.name}:{sid}"
        assert set(js_eff["derived"].keys()) == set(py_eff.derived.keys())
        for dk, py_val in py_eff.derived.items():
            assert js_eff["derived"][dk] == pytest.approx(py_val, abs=1e-9), f"{pf.name}:derived:{dk}"


def test_both_web_editors_load_bundle_couplings_and_bidirectional_bounds():
    targets = [
        APP / "telegram-miniapp" / "index.html",
        REPO / "anthroforge-v2" / "anthroforge_3d_pro_v2.html",
    ]
    for html_path in targets:
        text = html_path.read_text(encoding="utf-8")
        assert "library_bundle.js" in text
        assert "couplings.js" in text
        assert 'id="sel-canonical-preset"' in text
        assert 'id="chk-adult-content"' in text
        assert 'id="canonical-sliders-panel"' in text
        assert "Non-geometric" in text
        assert 'id="rng-bsd-samael" type="range" min="-100" max="100"' in text
        assert 'id="rng-bsd-meaner" type="range" min="-50" max="150"' in text
        assert 'id="rng-morph-height" type="range" min="0.75" max="1.85"' in text
