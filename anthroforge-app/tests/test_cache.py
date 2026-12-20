"""Regression tests for mtime+size caching of Library, BasePackage,
InstanceField, HeadInstanceField, and AnatomyLibrary."""

from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import statistics
import time
from pathlib import Path

import numpy as np
import pytest

from core.anatomy import AnatomyLibrary, BODY_PLANS, GENITAL_CHAIN
from core.bases import BaseRegistry, clear_base_package_cache
from core.build import Library, build_character
from core.character import Character
from core.errors import GeometryError
from core.geometry import (
    clear_geometry_caches,
    get_rest_mesh_metrics,
    load_head_instance,
    load_instance,
)
from mcp import server

APP = Path(__file__).resolve().parent.parent
WS = APP.parent
LIB = APP / "library"

ALL_10_HM08_SLIDERS = {
    "body.belly.protrusion": 0.5,
    "body.build.chest_width": 0.5,
    "body.build.muscle": 0.5,
    "body.build.tissue_strongman": 0.5,
    "body.definition.back": 0.5,
    "body.definition.flat_abs": 0.5,
    "body.definition.pecs_crease": 0.5,
    "body.definition.traps_valleys": 0.5,
    "body.forearm.mass": 0.5,
    "body.neck.mass": 0.3,
}


def _bump_mtime(path: Path, delta_ns: int = 10_000_000) -> None:
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + delta_ns))


def test_warm_validate_character_opens_zero_library_jsons_and_is_fast(monkeypatch):
    sen_path = str(LIB / "presets" / "sen.afchar.json")
    # Warm call populates Library cache.
    first = server.call_tool("validate_character", {"path": sen_path})
    assert first["ok"] is True

    lib_root = LIB.resolve()
    opened_lib_jsons: list[str] = []
    orig_read_text = Path.read_text

    def spy_read_text(self: Path, *args, **kwargs):
        resolved = self.resolve()
        if resolved.suffix == ".json" and (
            resolved.is_relative_to(lib_root / "sliders")
            or resolved.is_relative_to(lib_root / "couplings")
            or resolved.is_relative_to(lib_root / "bases")
        ):
            opened_lib_jsons.append(str(resolved))
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy_read_text)
    warm = server.call_tool("validate_character", {"path": sen_path})
    assert warm == first
    assert opened_lib_jsons == []

    monkeypatch.undo()
    times_ms: list[float] = []
    for _ in range(25):
        t0 = time.perf_counter()
        res = server.call_tool("validate_character", {"path": sen_path})
        times_ms.append((time.perf_counter() - t0) * 1000.0)
        assert res["ok"] is True
    assert statistics.median(times_ms) < 2.0


def test_warm_export_run_opens_zero_library_or_npz_files_and_matches_uncached_glb(
    tmp_path, monkeypatch
):
    char_dict = {
        "format": "anthroforge.character",
        "version": 1,
        "id": "chr_warm_export_cache_test",
        "name": "Warm export 10 sliders",
        "sliders": dict(ALL_10_HM08_SLIDERS),
    }

    # Produce reference GLB from a completely cold, uncached Library.load().
    Library.clear_cache()
    clear_base_package_cache()
    clear_geometry_caches()
    uncached_glb = tmp_path / "uncached.glb"
    uncached_rep = build_character(
        Character.from_dict(char_dict),
        Library.load(LIB),
        out_path=uncached_glb,
        allow_study_tier=True,
        run_qa=False,
    )
    assert len(uncached_rep.applied) == 10

    # Warm up MCP export_run cache.
    warm_glb_1 = tmp_path / "warm1.glb"
    res1 = server.call_tool(
        "export_run",
        {
            "character": char_dict,
            "out": str(warm_glb_1),
            "allow_study_tier": True,
            "run_qa": False,
        },
    )
    assert len(res1["applied"]) == 10
    assert warm_glb_1.read_bytes() == uncached_glb.read_bytes()

    # Trace library JSON reads and np.load calls during warm export_run.
    lib_root = LIB.resolve()
    opened_lib_jsons: list[str] = []
    opened_npzs: list[str] = []
    orig_read_text = Path.read_text
    orig_np_load = np.load

    def spy_read_text(self: Path, *args, **kwargs):
        resolved = self.resolve()
        if resolved.suffix == ".json" and (
            resolved.is_relative_to(lib_root / "sliders")
            or resolved.is_relative_to(lib_root / "couplings")
            or resolved.is_relative_to(lib_root / "bases")
        ):
            opened_lib_jsons.append(str(resolved))
        return orig_read_text(self, *args, **kwargs)

    def spy_np_load(file, *args, **kwargs):
        opened_npzs.append(str(file))
        return orig_np_load(file, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy_read_text)
    monkeypatch.setattr(np, "load", spy_np_load)

    warm_glb_2 = tmp_path / "warm2.glb"
    res2 = server.call_tool(
        "export_run",
        {
            "character": char_dict,
            "out": str(warm_glb_2),
            "allow_study_tier": True,
            "run_qa": False,
        },
    )
    assert opened_lib_jsons == []
    assert opened_npzs == []
    assert res2["applied"] == res1["applied"]
    assert warm_glb_2.read_bytes() == uncached_glb.read_bytes()

    monkeypatch.undo()
    times_ms: list[float] = []
    for i in range(7):
        t0 = time.perf_counter()
        server.call_tool(
            "export_run",
            {
                "character": char_dict,
                "out": str(tmp_path / f"bench_{i}.glb"),
                "allow_study_tier": True,
                "run_qa": False,
            },
        )
        times_ms.append((time.perf_counter() - t0) * 1000.0)
    # Full PBR/UV/tangent export across body + 24 head meshes is ~130 ms warm vs ~550 ms cold.
    assert statistics.median(times_ms) < 350.0


def test_cached_numpy_arrays_are_read_only():
    lib = Library.load_cached(LIB)
    base = lib.bases.load("makehuman_hm08")
    assert base.positions.dtype == np.float64
    with pytest.raises(ValueError):
        base.positions[0, 0] = 999.0
    with pytest.raises(ValueError):
        base.triangles[0, 0] = 0
    with pytest.raises(ValueError):
        base.body_face_mask[0] = False

    rec = lib.sliders.get("body.belly.protrusion")
    fld = load_instance(
        rec.id,
        rec.instances[base.id],
        base.id,
        base.n_verts,
        WS,
        variant="contact",
        source_verts=base.source_n_verts,
    )
    assert fld.linear.dtype == np.float64
    assert fld.sag is not None and fld.sag.dtype == np.float64
    with pytest.raises(ValueError):
        fld.linear[0, 0] = 1.0
    with pytest.raises(ValueError):
        fld.sag[0, 0] = 1.0
    if fld.segments:
        with pytest.raises(ValueError):
            fld.segments[0][2][0, 0] = 1.0
    if fld.contact_keys:
        with pytest.raises(ValueError):
            fld.contact_keys[0][1][0, 0] = 1.0

    head_base = lib.bases.load("af_head_neutral_v2")
    with pytest.raises(ValueError):
        head_base.meshes["TissueHead"].positions[0, 0] = 1.0
    head_rec = lib.sliders.get("head.muzzle.length")
    hfld = load_head_instance(
        head_rec.id, head_rec.instances[head_base.id], head_base, WS
    )
    first_mesh = next(iter(hfld.mesh_deltas.values()))
    assert first_mesh.dtype == np.float64
    with pytest.raises(ValueError):
        first_mesh[0, 0] = 1.0


def test_library_load_stays_uncached_while_load_cached_reloads_only_edited_subfolder(tmp_path):
    lib_copy = tmp_path / "library"
    for sub in ("sliders", "couplings", "bases"):
        shutil.copytree(LIB / sub, lib_copy / sub)

    fresh1 = Library.load(lib_copy)
    fresh2 = Library.load(lib_copy)
    assert fresh1 is not fresh2
    assert fresh1.sliders is not fresh2.sliders

    cached1 = Library.load_cached(lib_copy)
    cached2 = Library.load_cached(lib_copy)
    assert cached1 is cached2

    # Edit one slider JSON: sliders registry reloads, couplings and bases stay reused.
    slider_path = lib_copy / "sliders" / "body.belly.protrusion.json"
    data = json.loads(slider_path.read_text(encoding="utf-8"))
    data["label"] = "Edited Belly Protrusion"
    slider_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    _bump_mtime(slider_path)

    cached3 = Library.load_cached(lib_copy)
    assert cached3 is not cached1
    assert cached3.sliders is not cached1.sliders
    assert cached3.sliders.get("body.belly.protrusion").label == "Edited Belly Protrusion"
    assert cached3.couplings is cached1.couplings
    assert cached3.bases is cached1.bases


def test_base_npz_edit_invalidates_base_registry_cache(tmp_path):
    bases_dir = tmp_path / "bases"
    bases_dir.mkdir()
    pos1 = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    tris = np.array([[0, 1, 2]], dtype=np.int64)
    pkg_path = bases_dir / "toy.npz"
    np.savez(pkg_path, positions=pos1, triangles=tris, navel=0, body_end=3)
    (bases_dir / "toy.json").write_text(
        json.dumps({
            "format": "anthroforge.base",
            "id": "toy",
            "package": "toy.npz",
            "topology": {"verts": 3, "triangles": 1},
        }),
        encoding="utf-8",
    )

    reg = BaseRegistry(bases_dir)
    pkg1 = reg.load("toy")
    pkg1_again = reg.load("toy")
    assert pkg1 is pkg1_again
    metrics1 = get_rest_mesh_metrics(pkg1.positions, pkg1.triangles)

    # Edit base .npz on disk (flip orientation & shift vertex).
    pos2 = np.array([[0.0, 0.0, 0.0], [0.0, 2.0, 0.0], [2.0, 0.0, 0.0]], dtype=np.float64)
    np.savez(pkg_path, positions=pos2, triangles=tris, navel=0, body_end=3)
    _bump_mtime(pkg_path)

    pkg2 = reg.load("toy")
    assert pkg2 is not pkg1
    assert np.allclose(pkg2.positions, pos2)
    metrics2 = get_rest_mesh_metrics(pkg2.positions, pkg2.triangles)
    assert not np.allclose(metrics2["normals"], metrics1["normals"])


def test_instance_cache_evicts_on_npz_and_target_edits(tmp_path):
    # 1. .npz instance pack invalidation
    pack_path = tmp_path / "slider_pack.npz"
    lin1 = np.array([[0.1, 0.0, 0.0], [0.0, 0.1, 0.0]], dtype=np.float64)
    np.savez(pack_path, lin=lin1)
    inst_npz = {"arrays": {"pack": "slider_pack.npz", "linear": "lin"}}

    fld1 = load_instance("test.npz", inst_npz, "toy", 2, tmp_path)
    fld1_cached = load_instance("test.npz", inst_npz, "toy", 2, tmp_path)
    assert fld1 is fld1_cached
    assert np.allclose(fld1.linear, lin1)

    lin2 = np.array([[0.5, 0.0, 0.0], [0.0, 0.5, 0.0]], dtype=np.float64)
    np.savez(pack_path, lin=lin2)
    _bump_mtime(pack_path)

    fld2 = load_instance("test.npz", inst_npz, "toy", 2, tmp_path)
    assert fld2 is not fld1
    assert np.allclose(fld2.linear, lin2)

    # 2. .target file invalidation
    target_path = tmp_path / "slider.target"
    target_path.write_text("# basemesh toy\n0 1.0 0.0 0.0\n", encoding="utf-8")
    inst_file = {"file": "slider.target"}

    tf1 = load_instance("test.file", inst_file, "toy", 2, tmp_path)
    tf1_cached = load_instance("test.file", inst_file, "toy", 2, tmp_path)
    assert tf1 is tf1_cached
    assert tf1.linear[0, 0] == pytest.approx(0.1)

    target_path.write_text("# basemesh toy\n0 2.5 0.0 0.0\n", encoding="utf-8")
    _bump_mtime(target_path)

    tf2 = load_instance("test.file", inst_file, "toy", 2, tmp_path)
    assert tf2 is not tf1
    assert tf2.linear[0, 0] == pytest.approx(0.25)

    # 3. Workspace escape check is enforced before reading or caching
    outside = tmp_path.parent / "escape_test.target"
    with pytest.raises(GeometryError, match="escapes the workspace"):
        load_instance("test.escape", {"file": f"../{outside.name}"}, "toy", 2, tmp_path)


def test_anatomy_from_folder_cached_reuses_until_manifest_or_lod0_changes(tmp_path, monkeypatch):
    part_dir = tmp_path / "canid"
    part_dir.mkdir()
    lod0 = part_dir / "mesh.glb"
    lod0.write_bytes(b"mesh v1")
    manifest_path = part_dir / "part.json"
    manifest = {
        "format": "anthroforge.part",
        "version": 1,
        "id": "anatomy.genital.canid.v1",
        "label": "Canid v1",
        "kind": "anatomy",
        "adult_only": True,
        "sockets": ["pelvis.genital"],
        "meshes": {"lod0": "mesh.glb"},
        "skin": {
            "mode": "own-weights",
            "bones": ["Pelvis", "GenBase", "GenScrot", *GENITAL_CHAIN[1:]],
        },
        "plan_fit": {
            "plans": sorted(BODY_PLANS),
            "socket_by_plan": {plan: "pelvis.genital" for plan in BODY_PLANS},
            "excluded_plans": [],
        },
        "function": {
            "genital": {
                "morph_channels": ["length", "girth"],
                "motion": {
                    "chain": list(GENITAL_CHAIN),
                    "collision_profile": "pelvis.genital.clearance.v1",
                },
            }
        },
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    lib1 = AnatomyLibrary.from_folder_cached(tmp_path)

    # Warm call must not reopen part.json.
    read_manifests: list[str] = []
    orig_read_text = Path.read_text

    def spy_read_text(self: Path, *args, **kwargs):
        if self.name == "part.json":
            read_manifests.append(str(self))
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy_read_text)
    lib2 = AnatomyLibrary.from_folder_cached(tmp_path)
    assert lib2 is lib1
    assert read_manifests == []
    monkeypatch.undo()

    # Editing part.json invalidates and reloads.
    manifest["label"] = "Canid v2"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    _bump_mtime(manifest_path)
    lib3 = AnatomyLibrary.from_folder_cached(tmp_path)
    assert lib3 is not lib1
    assert lib3.get("anatomy.genital.canid.v1")["label"] == "Canid v2"

    # Modifying lod0 invalidates and reloads.
    lod0.write_bytes(b"mesh v2 updated bytes")
    _bump_mtime(lod0)
    lib4 = AnatomyLibrary.from_folder_cached(tmp_path)
    assert lib4 is not lib3

    # Emptying lod0 invalidates and raises validation error.
    lod0.write_bytes(b"")
    _bump_mtime(lod0)
    with pytest.raises(ValueError, match="asset is empty"):
        AnatomyLibrary.from_folder_cached(tmp_path)


def test_concurrent_cached_mcp_and_core_calls_are_thread_safe():
    sen_path = str(LIB / "presets" / "sen.afchar.json")

    def worker(idx: int):
        res = server.call_tool("validate_character", {"path": sen_path})
        lib = Library.load_cached(LIB)
        base = lib.bases.load("makehuman_hm08")
        rec = lib.sliders.get("body.belly.protrusion")
        fld = load_instance(
            rec.id,
            rec.instances[base.id],
            base.id,
            base.n_verts,
            WS,
            source_verts=base.source_n_verts,
        )
        return res["ok"], base.n_verts, fld.linear.shape

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker, range(24)))

    assert all(ok is True and nv == 13380 and shp == (13380, 3) for ok, nv, shp in results)


def test_library_load_cached_loads_caches_and_invalidates_materials_and_fur(tmp_path):
    lib_copy = tmp_path / "library"
    for sub in ("sliders", "couplings", "bases", "materials", "fur"):
        shutil.copytree(LIB / sub, lib_copy / sub)

    Library.clear_cache()
    lib1 = Library.load_cached(lib_copy)
    assert lib1.materials is not None
    assert "skin_furred_base" in lib1.materials
    assert lib1.fur is not None
    assert lib1.fur.profile_ids()

    # Second call returns the exact cached instance.
    lib2 = Library.load_cached(lib_copy)
    assert lib2 is lib1
    assert lib2.materials is lib1.materials
    assert lib2.fur is lib1.fur

    # Bumping a material JSON invalidates only materials (reusing sliders/couplings/bases/fur).
    mat_file = lib_copy / "materials" / "skin_furred_base.json"
    _bump_mtime(mat_file)
    lib3 = Library.load_cached(lib_copy)
    assert lib3 is not lib1
    assert lib3.materials is not lib1.materials
    assert lib3.sliders is lib1.sliders
    assert lib3.fur is lib1.fur

    # Bumping a fur JSON invalidates only fur.
    fur_file = lib_copy / "fur" / "budgets.json"
    _bump_mtime(fur_file)
    lib4 = Library.load_cached(lib_copy)
    assert lib4 is not lib3
    assert lib4.fur is not lib3.fur
    assert lib4.materials is lib3.materials

    # Removing optional materials/ and fur/ directories yields None cleanly.
    shutil.rmtree(lib_copy / "materials")
    shutil.rmtree(lib_copy / "fur")
    lib5 = Library.load_cached(lib_copy)
    assert lib5.materials is None
    assert lib5.fur is None

