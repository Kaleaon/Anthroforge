"""Tests for base-head-v6 package (six-canon facial topology & occlusion),
forward anatomical underlayers, and all 37 float64 head.* slider instances.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from core.build import Library
from core.geometry import compose_head_fields

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
LIB = APP / "library"
HEAD_V6_DIR = WS / "anthroforge-v2" / "base-head-v6"


@pytest.fixture(scope="module")
def library() -> Library:
    return Library.load(LIB)


def test_base_head_v6_alias_and_meshes(library: Library) -> None:
    head = library.bases.load("af_head_neutral_v3")
    assert head.id == "base-head-v6"
    assert head.kind == "head"
    assert head.is_multi_mesh is True
    assert len(head.meshes) == 24
    for required in (
        "TissueHead",
        "Jaw",
        "Ear_L",
        "Ear_R",
        "Skull",
        "Muscles",
        "SkullMandible",
        "NoseLeather",
        "Eyelid_L",
        "Eyelid_R",
        "LidMargin_L",
        "LidMargin_R",
    ):
        assert required in head.meshes


def test_base_head_v6_forward_layer_calibration(library: Library) -> None:
    layers_path = HEAD_V6_DIR / "neutral_base_head_v6.layers.json"
    assert layers_path.is_file()
    layers_doc = json.loads(layers_path.read_text(encoding="utf-8"))
    assert layers_doc["format"] == "anthroforge.head_layers"

    head = library.bases.load("base-head-v6")
    sk_pos = head.meshes["Skull"].positions
    mu_pos = head.meshes["Muscles"].positions
    skm_pos = head.meshes["SkullMandible"].positions
    th_pos = head.meshes["TissueHead"].positions
    jw_pos = head.meshes["Jaw"].positions

    sk_vid = head.layer_maps["skull_to_tissue_vid"]
    mu_vid = head.layer_maps["muscles_to_tissue_vid"]
    cnt = np.bincount(sk_vid, minlength=len(th_pos)) + np.bincount(mu_vid, minlength=len(th_pos))
    assert (cnt >= 1).all()

    acc = np.zeros_like(th_pos)
    np.add.at(acc, sk_vid, sk_pos + head.layer_maps["skull_to_tissue_offset"])
    np.add.at(acc, mu_vid, mu_pos + head.layer_maps["muscles_to_tissue_offset"])
    assert np.allclose(acc / cnt[:, None], th_pos, atol=1e-7)
    assert np.allclose(skm_pos + head.layer_maps["mandible_to_jaw_offset"], jw_pos, atol=1e-7)


def test_base_head_v6_all_37_head_sliders_zero_flips(library: Library) -> None:
    head_ids = sorted(sid for sid in library.sliders.ids() if sid.startswith("head."))
    assert len(head_ids) == 37
    head_base = library.bases.load("base-head-v6")

    for sid in head_ids:
        hres = compose_head_fields(head_base, {sid: 25.0}, library.sliders, WS)
        assert hres.applied == [sid], f"{sid} not applied on base-head-v6"
        assert hres.unapplied == []
        assert hres.flips_surface == 0 and hres.flips_all == 0, f"{sid} flipped faces on v6"
        assert hres.new_degenerate_faces == 0
        max_disp = max(
            float(np.linalg.norm(hres.meshes[m] - head_base.meshes[m].positions, axis=1).max())
            for m in ("TissueHead", "Jaw", "Ear_L", "Ear_R")
        )
        assert max_disp > 4e-4, f"{sid} negligible displacement on v6: {max_disp}"
