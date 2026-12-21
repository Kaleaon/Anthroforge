"""Tests for species-mesh-lab -> Core boundary adapters."""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from core.anatomy import AnatomyLibrary, validate_character_anatomy
from core.fur import FurLibrary
from core.mesh_lab_adapter import (
    CANONICAL_AXES,
    CANONICAL_GENITAL_BONES,
    MeshLabAdapterError,
    adapt_anatomy_instance,
    adapt_mesh_lab_bones,
    adapt_species_surface,
    load_and_adapt_species_profiles,
    load_mesh_lab_anatomy_profiles,
    mesh_lab_to_canonical_xyz,
    package_anatomy_profile,
)

APP = Path(__file__).resolve().parent.parent
WORKSPACE = APP.parent
MESH_LAB = WORKSPACE / "anthroforge-v2" / "species-mesh-lab"
QA_GAUNTLET = WORKSPACE / "anthroforge-v2" / "qa-gauntlet" / "validate_glb.py"


def test_coordinate_conversion_is_proper_rotation():
    # +X (right) -> -X (character right in Y-up Z-forward), +Y (front) -> +Z, +Z (up) -> +Y
    basis = np.eye(3, dtype=np.float64)
    converted = mesh_lab_to_canonical_xyz(basis)
    assert np.allclose(converted[0], [-1.0, 0.0, 0.0])
    assert np.allclose(converted[1], [0.0, 0.0, 1.0])
    assert np.allclose(converted[2], [0.0, 1.0, 0.0])
    # Determinant +1 guarantees outward triangle winding and positive signed volume
    assert np.linalg.det(converted) == pytest.approx(1.0)


def test_single_member_rig_mapping_and_multi_member_rejection():
    mesh_lab_bones = [
        "Pelvis", "GenBase", "GenSac",
        "Gen01_01", "Gen01_02", "Gen01_03", "Gen01_04", "Gen01_05",
    ]
    canonical, mapping = adapt_mesh_lab_bones(mesh_lab_bones, member_count=1)
    assert canonical == list(CANONICAL_GENITAL_BONES)
    assert mapping["GenSac"] == "GenScrot"
    assert mapping["Gen01_01"] == "Gen01"
    assert mapping["Gen01_04"] == "Gen04"
    assert mapping["Gen01_05"] == "Gen04"

    with pytest.raises(MeshLabAdapterError, match="multi-member"):
        adapt_mesh_lab_bones(mesh_lab_bones, member_count=4)

    with pytest.raises(MeshLabAdapterError, match="multi-member"):
        adapt_mesh_lab_bones(["GenBase", "GenSac", "Gen02_01"], member_count=1)


def test_adult_content_disabled_by_default_and_multi_member_profile_rejected(tmp_path):
    profiles = load_mesh_lab_anatomy_profiles(MESH_LAB / "anatomy_profiles.v1.json")

    # Disabled by default
    with pytest.raises(MeshLabAdapterError, match="adult-only anatomy is disabled by default"):
        package_anatomy_profile(profiles["adult_feline_modular"], tmp_path)

    # Multi-member default (adult_quad_canid has default_member_count=4) is rejected
    with pytest.raises(MeshLabAdapterError, match="multi-member"):
        package_anatomy_profile(
            profiles["adult_quad_canid"],
            tmp_path,
            adult_content_enabled=True,
        )


def test_adapt_anatomy_instance_converts_schema_and_socket_offset():
    profiles = load_mesh_lab_anatomy_profiles(MESH_LAB / "anatomy_profiles.v1.json")
    instance = {
        "format": "anthroforge.anatomy-instance",
        "version": 1,
        "profile_id": "adult_equine_modular",
        "instance_id": "inst-eq-01",
        "enabled": True,
        "adult_only": True,
        "scale": 1.0,
        "member_count": 1,
        "socket_offset": {"x": 0.02, "y": 0.05, "z": -0.01},
    }

    with pytest.raises(MeshLabAdapterError, match="disabled by default"):
        adapt_anatomy_instance(instance, profiles, body_plan="plan.biped")

    manifest = adapt_anatomy_instance(
        instance,
        profiles,
        body_plan="plan.biped",
        adult_content_enabled=True,
    )
    assert manifest["format"] == "anthroforge.part"
    assert manifest["version"] == 1
    assert manifest["skin"]["bones"] == list(CANONICAL_GENITAL_BONES)
    assert manifest["provenance"]["canonical_socket_offset_m"] == {
        "x": pytest.approx(-0.02),
        "y": pytest.approx(-0.01),
        "z": pytest.approx(0.05),
    }


def test_package_anatomy_profile_passes_anatomy_library_and_qa_gauntlet(tmp_path):
    profiles = load_mesh_lab_anatomy_profiles(MESH_LAB / "anatomy_profiles.v1.json")
    part_dir, manifest = package_anatomy_profile(
        profiles["adult_equine_modular"],
        tmp_path,
        adult_content_enabled=True,
    )
    assert (part_dir / "part.json").is_file()
    assert (part_dir / "mesh.glb").is_file()

    lib = AnatomyLibrary.from_folder(tmp_path, require_mesh_files=True)
    assert manifest["id"] in lib.parts

    # Adult gate still enforced when equipping
    blocked = validate_character_anatomy(
        [{"slot": "pelvis.genital", "part": manifest["id"]}],
        lib,
        body_plan="plan.biped",
        adult_content_enabled=False,
    )
    assert blocked.ok is False

    allowed = validate_character_anatomy(
        [{"slot": "pelvis.genital", "part": manifest["id"]}],
        lib,
        body_plan="plan.biped",
        adult_content_enabled=True,
    )
    assert allowed.ok is True

    # QA gauntlet validates the packaged GLB as a part
    qa_out = tmp_path / "qa"
    proc = subprocess.run(
        [sys.executable, str(QA_GAUNTLET), str(part_dir / "mesh.glb"), "--role", "part", "--out", str(qa_out)],
        capture_output=True,
        text=True,
        check=True,
    )
    qa_files = list(qa_out.glob("*.qa.json"))
    assert len(qa_files) == 1, proc.stderr
    qa = json.loads(qa_files[0].read_text(encoding="utf-8"))
    assert qa["parses"] is True
    assert qa["status"]["parse"] == "ok"
    assert qa["status"]["skin"] == "ok"
    assert qa["status"]["contract"] == "ok"
    assert qa["status"]["geometry"] == "ok"
    assert qa["status"]["winding"] == "ok"
    assert qa["up_axis"] == "Y"
    assert qa["negative_volume_components"] == 0


def test_committed_library_parts_passes_anatomy_library_validation():
    parts_root = APP / "library" / "parts"
    lib = AnatomyLibrary.from_folder(parts_root, require_mesh_files=True)
    assert len(lib.parts) >= 1
    first_id = sorted(lib.parts)[0]
    res = validate_character_anatomy(
        [{"slot": "pelvis.genital", "part": first_id}],
        lib,
        body_plan="plan.biped",
        adult_content_enabled=True,
    )
    assert res.ok is True


def test_all_mesh_lab_species_profiles_resolve_to_fur_library_or_non_fur():
    fur_lib = FurLibrary(APP / "library" / "fur")
    adapted = load_and_adapt_species_profiles(
        MESH_LAB / "species_profiles.v1.json",
        fur_library=fur_lib,
    )
    assert len(adapted) == 6
    by_id = {p["id"]: p for p in adapted}

    # Furred species resolve to valid FurLibrary IDs
    for sid, expected_fur in (
        ("species.canid.wolf", "species.wolf.coat"),
        ("species.feline.big_cat", "species.lion.coat"),
        ("species.equine.horse", "species.clydesdale.coat"),
    ):
        prof = by_id[sid]
        assert prof["axes"] == CANONICAL_AXES
        assert prof["surface"]["is_fur"] is True
        assert prof["surface"]["fur_profile_id"] == expected_fur
        assert fur_lib.profile_for(prof["fur"]) is not None

    # Non-furred species resolve to explicit non-fur surface types
    for sid, expected_surface in (
        ("species.draconic.drake", "scales"),
        ("species.avian.gryphon", "feathers"),
        ("species.serpentine.naga", "scales"),
    ):
        prof = by_id[sid]
        assert prof["axes"] == CANONICAL_AXES
        assert prof["surface"]["is_fur"] is False
        assert prof["surface"]["fur_profile_id"] is None
        assert prof["surface"]["surface_type"] == expected_surface
        assert fur_lib.profile_for(prof["fur"]) is None

    with pytest.raises(MeshLabAdapterError, match="unknown mesh-lab coat label"):
        adapt_species_surface("unrecognized_coat_label", fur_library=fur_lib)
