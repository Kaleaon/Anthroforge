"""Tests for Manifold CSG print-ready STL export, MCP routing, helper stripping,
socketed part fusion, separate pedestal bases, strength pass, and print QA."""

from __future__ import annotations

import json
from pathlib import Path

import manifold3d as m3d
import numpy as np
import pytest

from core.anatomy import validate_part_manifest
from core.bases import BasePackage
from core.build import Library, export_character_stl
from core.character import Character
from core.errors import GeometryError
from core.geometry import write_glb
from core.print_stl import (
    TRIANGLE_CAP,
    audit_stl_topology,
    build_print_stl,
    cap_open_boundary_loops,
    read_binary_stl,
    resolve_print_profile,
)
from mcp import server

APP = Path(__file__).resolve().parent.parent
SEN_PRESET = APP / "library" / "presets" / "sen.afchar.json"


# ---------------------------------------------------------------------------
# 1. MCP export_run format & profile routing
# ---------------------------------------------------------------------------

def test_mcp_export_run_rejects_unsupported_format_and_profile(tmp_path):
    fbx_out = tmp_path / "sen.fbx"
    res_fbx = server.call_tool("export_run", {
        "path": str(SEN_PRESET),
        "format": "fbx",
        "out": str(fbx_out),
    })
    assert "error" in res_fbx
    assert res_fbx["error"]["code"] == "BAD_INPUT"
    assert "unsupported export format" in res_fbx["error"]["message"].lower()
    assert not fbx_out.exists()

    stl_out = tmp_path / "sen.stl"
    res_prof = server.call_tool("export_run", {
        "path": str(SEN_PRESET),
        "format": "stl",
        "profile": "mega_99mm",
        "out": str(stl_out),
    })
    assert "error" in res_prof
    assert res_prof["error"]["code"] == "BAD_INPUT"
    assert "unsupported print profile" in res_prof["error"]["message"].lower()
    assert not stl_out.exists()


def test_mcp_export_run_stl_sen_30mm_34mm_wearable(tmp_path):
    # 30 mm miniature with fused 25.4 mm base
    out_30 = tmp_path / "sen_30mm.stl"
    res_30 = server.call_tool("export_run", {
        "path": str(SEN_PRESET),
        "format": "stl",
        "profile": "miniature_30mm",
        "out": str(out_30),
        "strict": True,
    })
    assert res_30["ok"] is True
    assert res_30["format"] == "stl"
    assert res_30["profile"] == "miniature_30mm"
    assert res_30["stl_path"] == str(out_30)
    assert out_30.is_file() and out_30.stat().st_size > 84

    qa30 = res_30["print_qa"]
    assert qa30["manifold"] is True
    assert qa30["components"] == 1
    assert qa30["open_boundary_edges"] == 0
    assert qa30["non_manifold_edges"] == 0
    assert qa30["volume_mm3"] > 0.0
    assert qa30["triangle_count"] <= TRIANGLE_CAP
    assert abs(qa30["character_height_mm"] - 30.0) <= 0.1
    assert qa30["include_base"] is True
    assert abs(qa30["dimensions_mm"][0] - 25.4) <= 0.1

    # Round-trip the actual binary STL bytes
    p30, t30 = read_binary_stl(out_30)
    rt30 = audit_stl_topology(p30, t30)
    assert rt30["manifold"] is True
    assert rt30["components"] == 1
    assert rt30["open_boundary_edges"] == 0
    assert rt30["non_manifold_edges"] == 0
    assert rt30["volume_mm3"] > 0.0

    # 34 mm miniature without base
    out_34 = tmp_path / "sen_34mm.stl"
    res_34 = server.call_tool("export_run", {
        "path": str(SEN_PRESET),
        "format": "stl",
        "profile": "miniature_34mm",
        "include_base": False,
        "out": str(out_34),
        "strict": True,
    })
    assert res_34["ok"] is True
    assert abs(res_34["print_qa"]["dimensions_mm"][2] - 34.0) <= 0.1

    # Life-size wearable scale from sen.afchar.json (height_cm = 305 -> 3050 mm)
    out_wear = tmp_path / "sen_wearable.stl"
    res_wear = server.call_tool("export_run", {
        "path": str(SEN_PRESET),
        "format": "stl",
        "profile": "wearable",
        "out": str(out_wear),
        "strict": True,
    })
    assert res_wear["ok"] is True
    assert abs(res_wear["print_qa"]["dimensions_mm"][2] - 3050.0) <= 0.1
    assert res_wear["print_qa"]["include_base"] is False


# ---------------------------------------------------------------------------
# 2. Helper geometry stripping via BasePackage.body_face_mask
# ---------------------------------------------------------------------------

def test_strips_5778_helper_vertices_and_10216_helper_triangles(tmp_path):
    """Verify body_face_mask strips all 5,778 helper verts and 10,216 helper
    triangles from an hm08-shaped package into 1 closed manifold solid."""
    lib = Library.load()
    base = lib.bases.load("makehuman_hm08")
    assert base.body_end == 13380

    # Append 5,778 helper vertices and 10,216 disconnected/open helper triangles
    n_helper_verts = 5778
    n_helper_tris = 10216
    rng = np.random.default_rng(42)
    helper_pos = rng.uniform(-0.2, 0.2, size=(n_helper_verts, 3))
    full_pos = np.vstack([base.positions, helper_pos])

    # Build 10,216 helper triangles referencing helper vertices (>= body_end)
    h_idx0 = base.body_end + (np.arange(n_helper_tris) % (n_helper_verts - 2))
    helper_tris = np.stack([h_idx0, h_idx0 + 1, h_idx0 + 2], axis=1).astype(np.int64)
    full_tris = np.vstack([base.triangles, helper_tris])

    pkg_with_helpers = BasePackage(
        id="makehuman_hm08_with_helpers",
        record=base.record,
        positions=full_pos,
        triangles=full_tris,
        navel=base.navel,
        body_end=base.body_end,
    )
    assert len(pkg_with_helpers.positions) == 13380 + 5778
    assert int((~pkg_with_helpers.body_face_mask).sum()) == 10216

    out = tmp_path / "stripped.stl"
    res = build_print_stl(
        base=pkg_with_helpers,
        body_positions=full_pos,
        out_path=out,
        profile="miniature_30mm",
        include_base=False,
        strict=True,
    )
    assert res.blocked is False
    assert res.qa["stripped_helper_vertices"] == 5778
    assert res.qa["stripped_helper_triangles"] == 10216
    assert res.qa["manifold"] is True
    assert res.qa["components"] == 1
    assert res.qa["open_boundary_edges"] == 0
    assert res.qa["non_manifold_edges"] == 0

    p, t = read_binary_stl(out)
    rt = audit_stl_topology(p, t)
    assert rt["manifold"] is True
    assert rt["components"] == 1


# ---------------------------------------------------------------------------
# 3. Socketed anatomy part boolean union (0 internal walls)
# ---------------------------------------------------------------------------

def test_equipped_socketed_part_fuses_with_zero_internal_walls(tmp_path):
    """Equip a manifest-validated socketed part from core/anatomy.py and verify
    CSG union fuses overlapping shells into 1 manifold solid with 0 internal walls."""
    parts_dir = tmp_path / "parts" / "horn_crest"
    parts_dir.mkdir(parents=True)

    # Create a watertight overlapping part GLB (a box protruding from the torso)
    part_mf = m3d.Manifold.cube((0.18, 0.18, 0.25), True).translate((0.0, 0.35, 0.12))
    part_mesh = part_mf.to_mesh()
    part_pos_gltf = np.asarray(part_mesh.vert_properties[:, :3], dtype=np.float64)
    part_tris = np.asarray(part_mesh.tri_verts, dtype=np.int64)
    # write_glb converts frame1 [x, depth, height] -> glTF [x, height, depth], so pass frame1
    part_pos_f1 = part_pos_gltf[:, [0, 2, 1]]
    lod0_path = parts_dir / "horn_crest_lod0.glb"
    write_glb(lod0_path, part_pos_f1, part_tris)

    manifest = {
        "format": "anthroforge.part",
        "version": 1,
        "id": "part.torso.crest_test",
        "kind": "anatomy",
        "sockets": ["torso.front"],
        "meshes": {"lod0": "horn_crest_lod0.glb"},
        "skin": {"mode": "rigid", "bones": ["Chest"]},
        "plan_fit": {"plans": ["plan.biped"]},
    }
    manifest_path = parts_dir / "part.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert validate_part_manifest(manifest, source=str(manifest_path), require_mesh_files=True) == []

    lib = Library.load()
    base_char = Character(
        name="Socketed Part Test",
        base={"body": "af_body_neutral_v1"},
        parts=[],
    )
    equipped_char = Character(
        name="Socketed Part Test",
        base={"body": "af_body_neutral_v1"},
        parts=[{"slot": "torso.front", "part": "part.torso.crest_test"}],
    )

    out_body = tmp_path / "body_only.stl"
    out_fused = tmp_path / "body_plus_part.stl"

    rep_body = export_character_stl(
        base_char, lib, out_path=out_body, profile="miniature_30mm",
        include_base=False, include_head=False, strict=True,
    )
    rep_fused = export_character_stl(
        equipped_char, lib, out_path=out_fused, profile="miniature_30mm",
        include_base=False, include_head=False, parts_root=tmp_path / "parts", strict=True,
    )

    assert rep_fused.ok is True
    assert any("part.torso.crest_test" in p for p in rep_fused.print_qa["fused_parts"])
    assert rep_fused.print_qa["manifold"] is True
    assert rep_fused.print_qa["components"] == 1
    assert rep_fused.print_qa["open_boundary_edges"] == 0
    assert rep_fused.print_qa["non_manifold_edges"] == 0
    # Fused volume is strictly greater than body alone (protruding part added)
    assert rep_fused.print_qa["volume_mm3"] > rep_body.print_qa["volume_mm3"]

    p_f, t_f = read_binary_stl(out_fused)
    rt_f = audit_stl_topology(p_f, t_f)
    assert rt_f["manifold"] is True
    assert rt_f["components"] == 1


# ---------------------------------------------------------------------------
# 4. Separate pedestal base STL export
# ---------------------------------------------------------------------------

def test_separate_pedestal_base_exports_two_watertight_stls(tmp_path):
    char_out = tmp_path / "hero.stl"
    base_out = tmp_path / "hero_pedestal.stl"
    res = server.call_tool("export_run", {
        "path": str(SEN_PRESET),
        "format": "stl",
        "profile": "miniature_30mm",
        "separate_base": True,
        "out": str(char_out),
        "base_out": str(base_out),
        "strict": True,
    })
    assert res["ok"] is True
    assert res["stl_path"] == str(char_out)
    assert res["base_stl_path"] == str(base_out)
    assert char_out.is_file() and base_out.is_file()

    # Character STL is 30.0 mm tall without base fused
    p_c, t_c = read_binary_stl(char_out)
    rt_c = audit_stl_topology(p_c, t_c)
    assert rt_c["manifold"] is True
    assert rt_c["components"] == 1
    assert abs(rt_c["dimensions_mm"][2] - 30.0) <= 0.1

    # Pedestal STL is watertight 25.4 mm x 3.0 mm solid
    p_b, t_b = read_binary_stl(base_out)
    rt_b = audit_stl_topology(p_b, t_b)
    assert rt_b["manifold"] is True
    assert rt_b["components"] == 1
    assert rt_b["open_boundary_edges"] == 0
    assert rt_b["non_manifold_edges"] == 0
    assert abs(rt_b["dimensions_mm"][0] - 25.4) <= 0.1
    assert abs(rt_b["dimensions_mm"][2] - 3.0) <= 0.1


# ---------------------------------------------------------------------------
# 5. Thin-wall warnings, explicit strength pass (HF7), and strict blocking
# ---------------------------------------------------------------------------

def test_thin_wall_warnings_and_explicit_strength_pass_hf7(tmp_path):
    """Rule HF7: never thicken silently; when strength_pass=False, warn without
    modifying geometry; when strength_pass=True, thicken and log regions."""
    # Build a thin rectangular plate (0.3 mm thick when scaled to 30 mm height)
    # In metres: 0.01 m x 0.0005 m x 0.03 m -> at 30 mm height, Y thickness = 0.5 mm < 0.8 mm
    thin_box = m3d.Manifold.cube((0.012, 0.0004, 0.030), True).refine(4)
    mesh = thin_box.to_mesh()
    pos_gltf = np.asarray(mesh.vert_properties[:, :3], dtype=np.float64)
    pos_f1 = pos_gltf[:, [0, 2, 1]]
    tris = np.asarray(mesh.tri_verts, dtype=np.int64)

    pkg = BasePackage(
        id="thin_plate_test",
        record={"id": "thin_plate_test"},
        positions=pos_f1,
        triangles=tris,
        navel=0,
        body_end=len(pos_f1),
    )

    out_off = tmp_path / "thin_off.stl"
    res_off = build_print_stl(
        base=pkg, body_positions=pos_f1, out_path=out_off,
        profile="miniature_30mm", include_base=False, strength_pass=False,
    )
    assert res_off.qa["strength_pass_applied"] is False
    assert res_off.qa["strength_pass_log"] == []
    assert len(res_off.qa["thin_wall_warnings"]) >= 1
    assert res_off.qa["measured_min_wall_mm"] < 0.8

    out_on = tmp_path / "thin_on.stl"
    res_on = build_print_stl(
        base=pkg, body_positions=pos_f1, out_path=out_on,
        profile="miniature_30mm", include_base=False, strength_pass=True,
    )
    assert res_on.qa["strength_pass_applied"] is True
    assert len(res_on.qa["strength_pass_log"]) >= 1
    assert all("region" in entry and entry["vertices_modified"] > 0 for entry in res_on.qa["strength_pass_log"])
    assert res_on.qa["volume_mm3"] > res_off.qa["volume_mm3"]
    assert res_on.qa["manifold"] is True
    assert res_on.qa["components"] == 1


def test_open_tube_boundary_capping_and_strict_blocks_non_manifold(tmp_path):
    # Open cylinder (missing both top and bottom caps) -> cap_open_boundary_loops closes it
    steps = 16
    angles = np.linspace(0, 2 * np.pi, steps, endpoint=False)
    r0 = np.stack([np.cos(angles), np.sin(angles), np.zeros(steps)], axis=1)
    r1 = np.stack([np.cos(angles), np.sin(angles), np.ones(steps)], axis=1)
    pos = np.vstack([r0, r1])
    tris = []
    for i in range(steps):
        j = (i + 1) % steps
        tris.append((i, j, steps + j))
        tris.append((i, steps + j, steps + i))
    tris = np.asarray(tris, dtype=np.int64)
    assert audit_stl_topology(pos, tris)["open_boundary_edges"] == 32

    cpos, ctris, n_loops = cap_open_boundary_loops(pos, tris)
    assert n_loops == 2
    capped_audit = audit_stl_topology(cpos, ctris)
    assert capped_audit["open_boundary_edges"] == 0
    assert capped_audit["non_manifold_edges"] == 0
    assert capped_audit["manifold"] is True

    # Non-manifold broken geometry (3 triangles sharing 1 edge) raises GeometryError in strict mode
    bad_pos = np.array([
        [0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.5, 1.0, 0.0],
        [0.5, -1.0, 0.0],
        [0.5, 0.0, 1.0],
    ], dtype=np.float64)
    bad_tris = np.array([
        [0, 1, 2],
        [0, 1, 3],
        [0, 1, 4],
    ], dtype=np.int64)
    bad_pkg = BasePackage(
        id="bad_nonmanifold",
        record={"id": "bad_nonmanifold"},
        positions=bad_pos,
        triangles=bad_tris,
        navel=0,
        body_end=len(bad_pos),
    )
    with pytest.raises(GeometryError):
        build_print_stl(
            base=bad_pkg,
            body_positions=bad_pos,
            out_path=tmp_path / "bad.stl",
            profile="miniature_30mm",
            strict=True,
        )
