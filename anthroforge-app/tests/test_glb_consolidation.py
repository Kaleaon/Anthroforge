"""Regression tests for consolidated GLB readers, writers, and atlas remappers."""
from __future__ import annotations

import ast
import importlib.util
import os
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from core import glb_io
from core.geometry import GeometryError, _pack_glb_prefix, pack_glb, write_glb

APP_ROOT = Path(__file__).resolve().parents[1]
WS = APP_ROOT.parent
V2 = WS / "anthroforge-v2"
QA_DIR = V2 / "qa-gauntlet"

if str(QA_DIR) not in sys.path:
    sys.path.insert(0, str(QA_DIR))
import validate_glb as vglb  # noqa: E402


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_strided_glb_bytes(
    verts: np.ndarray,
    uvs: np.ndarray,
    indices: np.ndarray,
    *,
    node_name: str = "StridedPart",
    translation: list[float] | None = None,
    include_orphan_node: bool = False,
) -> bytes:
    """Build a valid GLB with an interleaved float32 vertex buffer (byteStride=24)."""
    verts = np.asarray(verts, dtype="<f4")
    uvs = np.asarray(uvs, dtype="<f4")
    indices = np.asarray(indices, dtype="<u2").reshape(-1)
    stride = 24  # 12 bytes POSITION + 8 bytes TEXCOORD_0 + 4 bytes pad
    vbuf = bytearray(len(verts) * stride)
    for i in range(len(verts)):
        off = i * stride
        vbuf[off:off + 12] = verts[i].tobytes()
        vbuf[off + 12:off + 20] = uvs[i].tobytes()
        vbuf[off + 20:off + 24] = b"\xaa\xbb\xcc\xdd"

    ibuf = indices.tobytes()
    vbuf_padded = bytes(vbuf) + b"\x00" * (-len(vbuf) % 4)
    idx_off = len(vbuf_padded)
    bin_blob = vbuf_padded + ibuf

    node0: dict = {"mesh": 0, "name": node_name}
    if translation is not None:
        node0["translation"] = translation
    nodes = [node0]
    if include_orphan_node:
        nodes.append({"mesh": 0, "name": "OrphanPart", "translation": [2.0, 0.0, 0.0]})

    gltf = {
        "asset": {"version": "2.0", "generator": "test_glb_consolidation"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": nodes,
        "meshes": [{
            "name": "StridedMesh",
            "primitives": [{
                "attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                "indices": 2,
                "material": 0,
            }],
        }],
        "materials": [{"name": "Mat0"}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(vbuf), "byteStride": stride, "target": 34962},
            {"buffer": 0, "byteOffset": idx_off, "byteLength": len(ibuf), "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "byteOffset": 0,
                "componentType": 5126,
                "count": len(verts),
                "type": "VEC3",
                "min": verts.min(axis=0).tolist(),
                "max": verts.max(axis=0).tolist(),
            },
            {
                "bufferView": 0,
                "byteOffset": 12,
                "componentType": 5126,
                "count": len(uvs),
                "type": "VEC2",
            },
            {
                "bufferView": 1,
                "byteOffset": 0,
                "componentType": 5123,
                "count": len(indices),
                "type": "SCALAR",
            },
        ],
        "buffers": [{"byteLength": len(bin_blob)}],
    }
    return pack_glb(gltf, bin_blob)


def test_parse_glb_bytes_and_read_buffer_view():
    verts = np.array([[0.1, 0.2, 0.3], [1.4, -0.5, 0.6], [0.0, 1.0, -0.2]], dtype=np.float32)
    uvs = np.array([[0.0, 0.0], [1.0, 0.0], [0.5, 1.0]], dtype=np.float32)
    tris = np.array([[0, 1, 2]], dtype=np.uint16)
    raw = _make_strided_glb_bytes(verts, uvs, tris)

    gltf, binbuf = vglb.parse_glb_bytes(raw)
    gltf2, binbuf2 = vglb.parse_glb_bytes(bytearray(raw))
    assert gltf == gltf2 and binbuf == binbuf2

    bv1 = vglb.read_buffer_view(gltf, binbuf, 1)
    assert np.array_equal(np.frombuffer(bv1, dtype="<u2"), tris.ravel())

    with pytest.raises(vglb.GLBError, match="too small"):
        vglb.parse_glb_bytes(b"short")
    with pytest.raises(vglb.GLBError, match="bad magic"):
        vglb.parse_glb_bytes(b"NOPE" + raw[4:])
    with pytest.raises(vglb.GLBError, match="index out of range"):
        vglb.read_buffer_view(gltf, binbuf, 99)
    with pytest.raises(vglb.GLBError, match="index out of range"):
        vglb.read_buffer_view(gltf, binbuf, True)
    with pytest.raises(vglb.GLBError, match="overruns BIN"):
        vglb.read_buffer_view(gltf, binbuf[:2], 1)


def test_strided_float32_reads_zero_error_in_validate_glb_and_fur_qa(tmp_path):
    verts = np.array([
        [0.125, -0.375, 1.25],
        [0.875, 0.500, -0.625],
        [-1.125, 0.250, 0.75],
    ], dtype=np.float32)
    uvs = np.array([[0.1, 0.9], [0.9, 0.9], [0.5, 0.1]], dtype=np.float32)
    tris = np.array([[0, 1, 2]], dtype=np.uint16)
    glb_path = tmp_path / "strided_fur.glb"
    glb_path.write_bytes(_make_strided_glb_bytes(verts, uvs, tris, translation=[0.5, -0.25, 0.1]))

    gltf, binbuf = vglb.parse_glb(str(glb_path))
    pos = vglb.read_accessor(gltf, binbuf, 0)
    assert float(np.max(np.abs(pos - verts))) == 0.0

    fur_qa = _load_module("fur_qa_test", V2 / "fur-craft" / "a20-furqa" / "fur_qa.py")
    res = fur_qa.load_fur_glb(str(glb_path))
    expected_world = verts.astype(np.float64) + np.array([0.5, -0.25, 0.1])
    assert float(np.max(np.abs(res["verts"] - expected_world))) == 0.0
    assert float(np.max(np.abs(res["uv"] - uvs.astype(np.float64)))) == 0.0
    assert np.array_equal(res["tris"], tris.astype(np.int64))
    assert set(res.keys()) == {"verts", "uv", "tris", "tri_mat", "material_names", "textures"}


def test_mask_tools_read_glb_contract_and_strided_support(tmp_path):
    pytest.importorskip("scipy")
    mask_tools = _load_module("mask_tools_test", V2 / "slider-lab" / "mask_tools.py")

    verts = np.array([[0.25, 0.5, -0.75], [1.0, 0.0, 0.5], [-0.5, 1.25, 0.0]], dtype=np.float32)
    uvs = np.zeros((3, 2), dtype=np.float32)
    tris = np.array([[0, 1, 2]], dtype=np.uint16)
    glb_path = tmp_path / "strided_head.glb"
    glb_path.write_bytes(_make_strided_glb_bytes(verts, uvs, tris, node_name="Head"))

    meshes = mask_tools.read_glb(str(glb_path))
    assert "Head" in meshes
    V, F = meshes["Head"]
    assert V.dtype == np.float64 and V.shape == (3, 3)
    assert F.dtype == np.int64 and F.shape == (1, 3)
    assert float(np.max(np.abs(V - verts.astype(np.float64)))) == 0.0
    assert np.array_equal(F, tris.astype(np.int64))

    bad_path = tmp_path / "not_a_glb.bin"
    bad_path.write_bytes(b"not a glb file at all")
    with pytest.raises(ValueError, match="not a GLB"):
        mask_tools.read_glb(str(bad_path))


def test_glb_lib_star_import_exports_and_scalar_1d(tmp_path):
    verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
    uvs = np.zeros((3, 2), dtype=np.float32)
    tris = np.array([[0, 1, 2]], dtype=np.uint16)
    glb_path = tmp_path / "face.glb"
    glb_path.write_bytes(_make_strided_glb_bytes(verts, uvs, tris, node_name="Face"))

    b12_work = str(V2 / "model-craft" / "b12-face" / "work")
    if b12_work not in sys.path:
        sys.path.insert(0, b12_work)
    ns: dict = {}
    exec("from glb_lib import *", ns)
    for name in ("np", "load_glb", "acc_data", "meshes", "edge_set"):
        assert name in ns, f"glb_lib missing star-import symbol {name!r}"

    gltf, bin_chunk = ns["load_glb"](str(glb_path))
    idx_1d = ns["acc_data"](gltf, bin_chunk, 2)
    assert idx_1d.ndim == 1 and idx_1d.shape == (3,)
    pos = ns["acc_data"](gltf, bin_chunk, 0)
    assert pos.shape == (3, 3) and float(np.max(np.abs(pos - verts))) == 0.0

    ms = ns["meshes"](gltf, bin_chunk)
    assert "Face" in ms and len(ns["edge_set"](ms["Face"][0][1])) == 3


def test_b20_inspect_handles_orphan_nodes(tmp_path):
    verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
    uvs = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
    tris = np.array([[0, 1, 2]], dtype=np.uint16)
    glb_path = tmp_path / "orphan.glb"
    glb_path.write_bytes(
        _make_strided_glb_bytes(verts, uvs, tris, include_orphan_node=True)
    )

    b20 = _load_module("b20_inspect_test", V2 / "model-craft" / "b20-critique" / "tools" / "b20_inspect.py")
    report = b20.inspect(str(glb_path))
    assert report["file"] == "orphan.glb"
    assert len(report["uv_shells"]) == 2


def test_reframe_panel_world_tris_handles_orphan_nodes(tmp_path):
    pytest.importorskip("matplotlib")
    verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
    uvs = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
    tris = np.array([[0, 1, 2]], dtype=np.uint16)
    glb_path = tmp_path / "orphan.glb"
    glb_path.write_bytes(
        _make_strided_glb_bytes(verts, uvs, tris, include_orphan_node=True)
    )

    reframe = _load_module("reframe_panel_test", V2 / "model-craft" / "b20-critique" / "tools" / "reframe_panel.py")
    wt = reframe.world_tris(str(glb_path))
    assert wt.shape == (2, 3, 3)
    assert np.allclose(wt[1] - wt[0], np.array([2.0, 0.0, 0.0]))


def test_pack_glb_4byte_padding_and_write_glb_options(tmp_path):
    # Unaligned JSON and 3-byte BIN payload must both pad to 4-byte multiples.
    gltf = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": 3}]}
    packed = pack_glb(gltf, b"\x01\x02\x03")
    magic, version, total = struct.unpack_from("<4sII", packed, 0)
    assert magic == b"glTF" and version == 2 and total == len(packed)
    jlen, jtype = struct.unpack_from("<I4s", packed, 12)
    assert jtype == b"JSON" and jlen % 4 == 0
    blen, btype = struct.unpack_from("<I4s", packed, 20 + jlen)
    assert btype == b"BIN\x00" and blen == 4
    assert packed[20 + jlen + 8:20 + jlen + 12] == b"\x01\x02\x03\x00"

    parsed_gltf, parsed_bin = vglb.parse_glb_bytes(packed)
    assert parsed_gltf["asset"]["version"] == "2.0"
    assert parsed_bin == b"\x01\x02\x03\x00"

    pos = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    tris = np.array([[0, 1, 2]], dtype=np.int64)
    custom_nrm = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 1.0], [0.0, 0.0, 1.0]], dtype=np.float32)
    custom_mat = {
        "name": "clay",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.5, 0.5, 0.5, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.9,
        },
        "doubleSided": False,
    }
    out = write_glb(
        tmp_path / "custom.glb",
        pos,
        tris,
        normals=custom_nrm,
        material=custom_mat,
        node_name="custom_node",
        mesh_name="custom_mesh",
        generator="custom-gen",
    )
    g, b = vglb.parse_glb(str(out))
    assert g["asset"]["generator"] == "custom-gen"
    assert g["nodes"][0]["name"] == "custom_node"
    assert g["meshes"][0]["name"] == "custom_mesh"
    assert g["materials"][0] == custom_mat
    assert np.allclose(vglb.read_accessor(g, b, 1), custom_nrm)

    with pytest.raises(GeometryError, match="normals"):
        write_glb(tmp_path / "bad_shape.glb", pos, tris, normals=np.zeros((2, 3)))
    bad_nrm = custom_nrm.copy()
    bad_nrm[0, 0] = np.nan
    with pytest.raises(GeometryError, match="non-finite"):
        write_glb(tmp_path / "bad_nan.glb", pos, tris, normals=bad_nrm)


def test_remap_atlas_glb_pure_numpy_and_uv_bounds():
    remap_mod = _load_module(
        "remap_glb_test", V2 / "fur-craft" / "a13-atlas" / "scripts" / "remap_glb.py"
    )
    # Build a synthetic 2-primitive, 2-material, 2-image GLB.
    pos = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype="<f4")
    uv0 = np.array([[0.0, 0.0], [1.0, 0.5], [0.5, 1.0]], dtype="<f4")
    uv1 = np.array([[0.2, 0.1], [0.8, 0.4], [0.5, 0.9]], dtype="<f4")
    idx = np.array([0, 1, 2], dtype="<u2")
    img0 = b"\x89PNG\r\n\x1a\nfake0"
    img1 = b"\x89PNG\r\n\x1a\nfake1"

    chunks = [pos.tobytes(), uv0.tobytes(), uv1.tobytes(), idx.tobytes(), img0, img1]
    views = []
    blob = bytearray()
    for ch in chunks:
        blob.extend(b"\x00" * (-len(blob) % 4))
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(ch)})
        blob.extend(ch)

    src_gltf = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{
            "primitives": [
                {"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 3, "material": 0},
                {"attributes": {"POSITION": 0, "TEXCOORD_0": 2}, "indices": 3, "material": 1},
            ],
        }],
        "materials": [{"name": "FurCardA"}, {"name": "FurCardB"}],
        "textures": [{"sampler": 0, "source": 0}, {"sampler": 0, "source": 1}],
        "images": [
            {"bufferView": 4, "mimeType": "image/png"},
            {"bufferView": 5, "mimeType": "image/png"},
        ],
        "bufferViews": views,
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
             "min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 0.0]},
            {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC2"},
            {"bufferView": 2, "componentType": 5126, "count": 3, "type": "VEC2"},
            {"bufferView": 3, "componentType": 5123, "count": 3, "type": "SCALAR"},
        ],
        "buffers": [{"byteLength": len(blob)}],
    }
    src_bytes = pack_glb(src_gltf, bytes(blob))
    layout_slots = [
        {"slot": 0, "uv_gltf": [0.0078125, 0.5078125, 0.2421875, 0.9921875]},
        {"slot": 1, "uv_gltf": [0.2578125, 0.5078125, 0.4921875, 0.9921875]},
    ]
    fake_atlas = b"\x89PNG\r\n\x1a\natlas-payload"
    out_bytes = remap_mod.remap_atlas_glb(src_bytes, layout_slots, fake_atlas)

    g2, bin2 = vglb.parse_glb_bytes(out_bytes)
    assert len(g2["materials"]) == 1 and g2["materials"][0]["name"] == "FurCardAtlas"
    assert len(g2["images"]) == 1
    assert vglb.read_buffer_view(g2, bin2, g2["images"][0]["bufferView"]) == fake_atlas

    for pi, prim in enumerate(g2["meshes"][0]["primitives"]):
        assert prim["material"] == 0
        uv = vglb.read_accessor(g2, bin2, prim["attributes"]["TEXCOORD_0"])
        u0, v0, u1, v1 = layout_slots[pi]["uv_gltf"]
        assert float(uv[:, 0].min()) >= u0 - 1e-6
        assert float(uv[:, 0].max()) <= u1 + 1e-6
        assert float(uv[:, 1].min()) >= v0 - 1e-6
        assert float(uv[:, 1].max()) <= v1 + 1e-6


def test_no_hardcoded_workspace_paths_in_consolidated_scripts():
    targets = [
        V2 / "model-craft" / "b20-critique" / "tools" / "b20_inspect.py",
        V2 / "model-craft" / "b20-critique" / "tools" / "reframe_panel.py",
        V2 / "model-craft" / "b12-face" / "work" / "glb_dump.py",
        V2 / "fur-craft" / "a13-atlas" / "scripts" / "build_atlas.py",
        V2 / "fur-craft" / "a13-atlas" / "scripts" / "remap_glb.py",
        V2 / "fur-craft" / "a13-atlas" / "scripts" / "inspect_glb.py",
        V2 / "fur-craft" / "a13-atlas" / "scripts" / "provenance_check.py",
    ]
    for path in targets:
        text = path.read_text(encoding="utf-8")
        assert "/home/hatch/workspace" not in text, f"hardcoded path found in {path}"


# ---------------------------------------------------------------------------
# core.glb_io consolidation tests & inline parser/writer guard
# ---------------------------------------------------------------------------

_FORBIDDEN_GLB_CONSTANTS = (b"glTF", b"BIN\x00", 0x46546C67, 0x4E4F534A)


def _find_inline_glb_parsers(
    roots: list[Path] | tuple[Path, ...],
    *,
    allowed_files: set[Path] | None = None,
) -> list[tuple[Path, int, object]]:
    """Return ``(path, lineno, value)`` for any AST literal matching GLB magic/chunk tags."""
    allowed = {p.resolve() for p in (allowed_files or ())}
    hits: list[tuple[Path, int, object]] = []
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts or path.resolve() in allowed:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and node.value in _FORBIDDEN_GLB_CONSTANTS:
                    hits.append((path, getattr(node, "lineno", 0), node.value))
    return hits


def test_core_glb_io_reexports_and_parity(tmp_path):
    assert pack_glb is glb_io.pack_glb
    assert _pack_glb_prefix is glb_io._pack_glb_prefix

    verts = np.array([[0.1, 0.2, 0.3], [1.4, -0.5, 0.6], [0.0, 1.0, -0.2]], dtype=np.float32)
    uvs = np.array([[0.0, 0.0], [1.0, 0.0], [0.5, 1.0]], dtype=np.float32)
    tris = np.array([[0, 1, 2]], dtype=np.uint16)
    raw = _make_strided_glb_bytes(
        verts, uvs, tris, translation=[0.5, -0.25, 0.1], include_orphan_node=True
    )
    glb_path = tmp_path / "parity.glb"
    glb_path.write_bytes(raw)

    gltf_b, bin_b = glb_io.parse_glb_bytes(raw)
    gltf_p, bin_p = glb_io.parse_glb(glb_path)
    gltf_j = glb_io.read_glb_json(glb_path)
    assert gltf_b == gltf_p == gltf_j
    assert bin_b == bin_p

    # Strided accessor parity
    pos = glb_io.read_glb_accessor(gltf_p, bin_p, 0)
    uv = glb_io.read_glb_accessor(gltf_p, bin_p, 1)
    idx = glb_io.read_glb_accessor(gltf_p, bin_p, 2)
    assert np.allclose(pos, verts)
    assert np.allclose(uv, uvs)
    assert np.array_equal(idx, tris.ravel())

    # Quaternion, local matrix, and world matrix hierarchy
    q90y = [0.0, np.sin(np.pi / 4.0), 0.0, np.cos(np.pi / 4.0)]
    rot = glb_io.quat_to_mat3(q90y)
    assert np.allclose(rot @ np.array([1.0, 0.0, 0.0]), np.array([0.0, 0.0, -1.0]), atol=1e-6)

    child_gltf = {
        "scenes": [{"nodes": [0]}],
        "nodes": [
            {"translation": [1.0, 2.0, 3.0], "children": [1]},
            {"rotation": q90y, "scale": [2.0, 2.0, 2.0]},
            {"matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 4, 5, 6, 1]},
        ],
    }
    world = glb_io.compute_world_matrices(child_gltf)
    assert np.allclose(world[0][:3, 3], [1.0, 2.0, 3.0])
    assert np.allclose(world[1][:3, 3], [1.0, 2.0, 3.0])
    assert np.allclose(world[1][:3, :3] @ np.array([1.0, 0.0, 0.0]), [0.0, 0.0, -2.0], atol=1e-6)
    assert np.allclose(world[2][:3, 3], [4.0, 5.0, 6.0])


def test_core_glb_io_negative_det_winding_and_caller_contracts(tmp_path):
    from core.avatar_pipeline import evaluate_export_package
    from core.print_stl import load_glb_meshes
    from core.rig import load_glb_primitives
    from mcp.server import _glb_is_rigged

    verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
    uvs = np.zeros((3, 2), dtype=np.float32)
    tris = np.array([[0, 1, 2]], dtype=np.uint16)
    raw = _make_strided_glb_bytes(verts, uvs, tris, node_name="Mirrored")
    gltf, binbuf = glb_io.parse_glb_bytes(raw)
    gltf["nodes"][0]["scale"] = [-1.0, 1.0, 1.0]
    mirrored_path = tmp_path / "mirrored.glb"
    mirrored_path.write_bytes(glb_io.pack_glb(gltf, binbuf))

    prims = load_glb_primitives(mirrored_path)
    meshes = load_glb_meshes(mirrored_path)
    assert len(prims) == 1 and len(meshes) == 1
    assert np.array_equal(prims[0]["triangles"], np.array([[0, 2, 1]], dtype=np.uint32))
    assert np.array_equal(meshes[0][2], np.array([[0, 2, 1]], dtype=np.int64))
    assert np.allclose(prims[0]["positions"], meshes[0][1])

    # Invalid GLB error contracts per caller
    bad_path = tmp_path / "bad.glb"
    bad_path.write_bytes(b"NOT_A_GLB_FILE_AT_ALL")
    with pytest.raises(GeometryError):
        load_glb_primitives(bad_path)
    with pytest.raises(GeometryError):
        load_glb_meshes(bad_path)

    ev = evaluate_export_package(bad_path)
    assert ev["passed"] is False and ev["blocked"] is True
    assert ev["blocking_errors"] and ev["stats"] == {}

    assert _glb_is_rigged(bad_path) is False
    assert _glb_is_rigged(mirrored_path) is False

    gltf_rigged = dict(gltf)
    gltf_rigged["asset"] = {"version": "2.0", "extras": {"rigged": True}}
    rigged_path = tmp_path / "rigged.glb"
    rigged_path.write_bytes(glb_io.pack_glb(gltf_rigged, binbuf))
    assert _glb_is_rigged(rigged_path) is True


def test_read_glb_json_header_only_and_stdlib_lightweight(tmp_path):
    # Verify read_glb_json does not read the BIN chunk (even if BIN is huge/truncated after JSON).
    gltf = {"asset": {"version": "2.0", "extras": {"rigged": False}}}
    prefix = glb_io._pack_glb_prefix(gltf, 1024 * 1024)
    # Write only the header + JSON chunk + BIN header without the 1 MiB BIN payload.
    header_only = tmp_path / "header_only.glb"
    header_only.write_bytes(prefix)
    assert glb_io.read_glb_json(header_only) == gltf

    # Verify core/glb_io.py has no top-level numpy import (only inside array helpers / TYPE_CHECKING).
    glb_io_src = (APP_ROOT / "core" / "glb_io.py").read_text(encoding="utf-8")
    tree = ast.parse(glb_io_src)
    for node in tree.body:
        if isinstance(node, ast.Import):
            assert all(alias.name != "numpy" for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.module != "numpy"

    # Verify stdlib-only helpers execute even when numpy is unavailable.
    code = (
        "import importlib.util, sys, types; "
        "from pathlib import Path; "
        "sys.modules['numpy'] = None; "
        "pkg = types.ModuleType('core'); "
        f"pkg.__path__ = [{str(APP_ROOT / 'core')!r}]; "
        "sys.modules['core'] = pkg; "
        "from core.glb_io import read_glb_json, parse_glb_bytes, parse_glb, pack_glb; "
        "raw = pack_glb({'asset': {'version': '2.0'}}, b'\\x01\\x02\\x03'); "
        "g, b = parse_glb_bytes(raw); "
        "assert g['asset']['version'] == '2.0' and b == b'\\x01\\x02\\x03\\x00'; "
        f"assert read_glb_json(Path({str(header_only)!r}))['asset']['version'] == '2.0'"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_export_unity_fbx_standalone_import_without_package_context(tmp_path):
    gltf = {"asset": {"version": "2.0", "generator": "AnthroForge core.geometry"}}
    glb_path = tmp_path / "sample.glb"
    glb_path.write_bytes(glb_io.pack_glb(gltf, b"\x00\x00\x00\x00"))
    bad_path = tmp_path / "missing.glb"
    corrupt_path = tmp_path / "corrupt.glb"
    corrupt_path.write_bytes(b"NOT_GLB")

    script_dir = APP_ROOT / "tools" / "blender"
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(script_dir)!r}); "
        "import export_unity_fbx as mod; "
        "from pathlib import Path; "
        f"res = mod.read_glb_json(Path({str(glb_path)!r})); "
        "assert res is not None and res['asset']['version'] == '2.0'; "
        f"assert mod.read_glb_json(Path({str(bad_path)!r})) is None; "
        f"assert mod.read_glb_json(Path({str(corrupt_path)!r})) is None"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_no_inline_glb_parsers_or_writers_outside_core_glb_io(tmp_path):
    scan_roots = (APP_ROOT / "core", APP_ROOT / "mcp", APP_ROOT / "tools")
    hits = _find_inline_glb_parsers(
        scan_roots,
        allowed_files={APP_ROOT / "core" / "glb_io.py"},
    )
    assert not hits, (
        "Inline GLB magic/chunk constants found outside core/glb_io.py: "
        + ", ".join(f"{p.relative_to(APP_ROOT)}:{ln} ({val!r})" for p, ln, val in hits)
    )

    # Negative check: guard must reject any newly added inline parser or writer.
    offender = tmp_path / "inline_glb.py"
    offender.write_text(
        'import struct\n'
        'def parse(raw):\n'
        '    return raw[:4] == b"glTF" and b"BIN\\x00" in raw\n',
        encoding="utf-8",
    )
    bad_hits = _find_inline_glb_parsers([tmp_path])
    assert len(bad_hits) == 2

