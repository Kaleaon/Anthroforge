import json
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

import sys

GAUNTLET_DIR = Path(__file__).resolve().parent.parent
V2_DIR = GAUNTLET_DIR.parent
sys.path.insert(0, str(GAUNTLET_DIR))
import validate_glb  # noqa: E402


def _write_minimal_glb(path: Path, positions: np.ndarray, indices: np.ndarray | None, mesh_name: str = "TestMesh"):
    pos_f32 = np.asarray(positions, dtype="<f4")
    pos_bytes = pos_f32.tobytes()
    while len(pos_bytes) % 4:
        pos_bytes += b"\x00"

    buffer_views = [
        {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_f32) * 12, "target": 34962}
    ]
    accessors = [
        {
            "bufferView": 0,
            "componentType": 5126,
            "count": int(len(pos_f32)),
            "type": "VEC3",
            "min": pos_f32.min(axis=0).astype(float).tolist(),
            "max": pos_f32.max(axis=0).astype(float).tolist(),
        }
    ]
    prim = {"attributes": {"POSITION": 0}}
    bin_bytes = pos_bytes

    if indices is not None:
        idx_u32 = np.asarray(indices, dtype="<u4").ravel()
        idx_bytes = idx_u32.tobytes()
        buffer_views.append(
            {
                "buffer": 0,
                "byteOffset": len(bin_bytes),
                "byteLength": len(idx_bytes),
                "target": 34963,
            }
        )
        accessors.append(
            {
                "bufferView": 1,
                "componentType": 5125,
                "count": int(len(idx_u32)),
                "type": "SCALAR",
            }
        )
        prim["indices"] = 1
        bin_bytes += idx_bytes

    gltf = {
        "asset": {"version": "2.0", "generator": "test_validate_glb"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": mesh_name, "mesh": 0}],
        "meshes": [{"name": mesh_name, "primitives": [prim]}],
        "buffers": [{"byteLength": len(bin_bytes)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    json_bytes = json.dumps(gltf).encode("utf-8")
    while len(json_bytes) % 4:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    header = struct.pack("<III", 0x46546C67, 2, total_len)
    jchunk = struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
    bchunk = struct.pack("<II", len(bin_bytes), 0x004E4942) + bin_bytes
    path.write_bytes(header + jchunk + bchunk)


def _write_multi_mesh_glb(path: Path, mesh_specs: list[tuple[str, np.ndarray, np.ndarray]]):
    buffer_views = []
    accessors = []
    nodes = []
    meshes = []
    bin_bytes = b""

    for idx, (mesh_name, positions, indices) in enumerate(mesh_specs):
        pos_f32 = np.asarray(positions, dtype="<f4")
        pos_bytes = pos_f32.tobytes()
        while len(pos_bytes) % 4:
            pos_bytes += b"\x00"
        pos_bv = len(buffer_views)
        buffer_views.append(
            {
                "buffer": 0,
                "byteOffset": len(bin_bytes),
                "byteLength": len(pos_f32) * 12,
                "target": 34962,
            }
        )
        pos_acc = len(accessors)
        accessors.append(
            {
                "bufferView": pos_bv,
                "componentType": 5126,
                "count": int(len(pos_f32)),
                "type": "VEC3",
                "min": pos_f32.min(axis=0).astype(float).tolist(),
                "max": pos_f32.max(axis=0).astype(float).tolist(),
            }
        )
        bin_bytes += pos_bytes

        idx_u32 = np.asarray(indices, dtype="<u4").ravel()
        idx_bytes = idx_u32.tobytes()
        idx_bv = len(buffer_views)
        buffer_views.append(
            {
                "buffer": 0,
                "byteOffset": len(bin_bytes),
                "byteLength": len(idx_bytes),
                "target": 34963,
            }
        )
        idx_acc = len(accessors)
        accessors.append(
            {
                "bufferView": idx_bv,
                "componentType": 5125,
                "count": int(len(idx_u32)),
                "type": "SCALAR",
            }
        )
        bin_bytes += idx_bytes

        nodes.append({"name": mesh_name, "mesh": idx})
        meshes.append(
            {
                "name": mesh_name,
                "primitives": [{"attributes": {"POSITION": pos_acc}, "indices": idx_acc}],
            }
        )

    gltf = {
        "asset": {"version": "2.0", "generator": "test_validate_glb"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "buffers": [{"byteLength": len(bin_bytes)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    json_bytes = json.dumps(gltf).encode("utf-8")
    while len(json_bytes) % 4:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    header = struct.pack("<III", 0x46546C67, 2, total_len)
    jchunk = struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
    bchunk = struct.pack("<II", len(bin_bytes), 0x004E4942) + bin_bytes
    path.write_bytes(header + jchunk + bchunk)


class ValidateGlbFoldAndBloatTests(unittest.TestCase):
    def test_rebuilt_heads_pass_geometry_gate(self):
        head_glbs = [
            V2_DIR / "base-head-v5" / "neutral_base_head_v5.glb",
            V2_DIR / "characters" / "pyn" / "pyn_head.glb",
            V2_DIR / "characters" / "jorge" / "jorge_head.glb",
            V2_DIR / "characters" / "brand" / "brand_head.glb",
            V2_DIR / "characters" / "sen" / "sen_head.glb",
            V2_DIR / "characters" / "kaleaon-head" / "kaleaon_head.glb",
        ]
        for glb_path in head_glbs:
            with self.subTest(glb=glb_path.name):
                self.assertTrue(glb_path.exists(), f"Missing {glb_path}")
                rep = validate_glb.validate(str(glb_path))
                self.assertTrue(rep["parses"])
                self.assertEqual(rep["status"]["geometry"], "ok", rep)
                self.assertLess(rep["vertex_bloat_ratio"], 1.25)
                self.assertFalse(rep["vertex_bloat_flag"])
                self.assertEqual(rep["welded_exterior_folds"], 0)
                self.assertEqual(rep["welded_non_manifold_edges"], 0)

    def test_welded_exterior_fold_fails_geometry(self):
        # Two triangles sharing edge (0, 1) folded sharply back onto each other (dot < 0.01),
        # exported unwelded as 6 vertices OR welded as 4 vertices: welded gate catches both.
        verts_welded = np.array(
            [
                [0.0, 0.0, 0.0],
                [0.5, 0.0, 0.0],
                [0.25, 0.4, 0.0],
                [0.25, 0.35, 0.05],  # folds back over triangle 0 -> normals oppose (dot ~ -0.99)
            ],
            dtype=np.float64,
        )
        tris = np.array([[0, 1, 2], [1, 0, 3]], dtype=np.uint32)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "folded.glb"
            _write_minimal_glb(p, verts_welded, tris, mesh_name="TissueHead")
            rep = validate_glb.validate(str(p))
            self.assertEqual(rep["vertex_bloat_ratio"], 1.0)
            self.assertGreater(rep["welded_exterior_folds"], 0)
            self.assertEqual(rep["status"]["geometry"], "fail")

            # Also verify unwelded triangle soup with the same exterior fold is caught after welding
            soup = verts_welded[tris.ravel()]
            soup_idx = np.arange(6, dtype=np.uint32).reshape(-1, 3)
            p_unwelded = Path(td) / "folded_unwelded.glb"
            _write_minimal_glb(p_unwelded, soup, soup_idx, mesh_name="TissueHead")
            rep_u = validate_glb.validate(str(p_unwelded))
            self.assertGreater(rep_u["welded_exterior_folds"], 0)
            self.assertEqual(rep_u["status"]["geometry"], "fail")

    def test_flat_shaded_vertex_bloat_fails_geometry(self):
        # Smooth planar 3x3 quad patch (16 welded vertices, 18 triangles = 54 soup vertices -> 3.375x bloat)
        xs = np.linspace(0.0, 0.6, 4)
        ys = np.linspace(0.0, 0.6, 4)
        grid = np.array([[x, y, 0.0] for y in ys for x in xs], dtype=np.float64)
        soup = []
        for r in range(3):
            for c in range(3):
                v00 = r * 4 + c
                v10 = v00 + 1
                v01 = v00 + 4
                v11 = v01 + 1
                soup.extend([grid[v00], grid[v10], grid[v11]])
                soup.extend([grid[v00], grid[v11], grid[v01]])
        soup_arr = np.array(soup, dtype=np.float64)
        idx = np.arange(len(soup_arr), dtype=np.uint32).reshape(-1, 3)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bloated_flat.glb"
            _write_minimal_glb(p, soup_arr, idx, mesh_name="SmoothPatch")
            rep = validate_glb.validate(str(p))
            self.assertEqual(rep["welded_exterior_folds"], 0)
            self.assertGreaterEqual(rep["vertex_bloat_ratio"], 1.25)
            self.assertTrue(rep["vertex_bloat_flag"])
            self.assertEqual(rep["status"]["geometry"], "fail")

    def test_neck_trimmed_hm08_web_packs_pass_geometry_gate(self):
        packs_dir = V2_DIR.parent / "anthroforge-app" / "telegram-miniapp" / "packs"
        for name in ("makehuman_hm08_body.glb", "makehuman_hm08_masculine_body.glb"):
            glb_path = packs_dir / name
            with self.subTest(glb=name):
                self.assertTrue(glb_path.exists(), f"Missing {glb_path}")
                rep = validate_glb.validate(str(glb_path), role="avatar")
                self.assertTrue(rep["parses"])
                self.assertEqual(rep["welded_exterior_folds"], 0, rep)
                self.assertEqual(rep["welded_non_manifold_edges"], 0, rep)
                self.assertEqual(rep["status"]["geometry"], "ok", rep)

    def test_modular_attached_parts_exempted_on_combined_body_avatar_only(self):
        clean_verts = np.array(
            [
                [0.0, 0.0, 0.0],
                [0.5, 0.0, 0.0],
                [0.5, 0.5, 0.0],
                [0.0, 0.5, 0.0],
            ],
            dtype=np.float64,
        )
        clean_tris = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.uint32)
        folded_verts = np.array(
            [
                [0.0, 0.0, 0.0],
                [0.5, 0.0, 0.0],
                [0.25, 0.4, 0.0],
                [0.25, 0.35, 0.05],
            ],
            dtype=np.float64,
        )
        folded_tris = np.array([[0, 1, 2], [1, 0, 3]], dtype=np.uint32)

        with tempfile.TemporaryDirectory() as td:
            # Combined body avatar with folded modular part (<part_id>__<submesh>) passes
            p_combined = Path(td) / "combined_with_part.glb"
            _write_multi_mesh_glb(
                p_combined,
                [
                    ("body", clean_verts, clean_tris),
                    ("tail_canine_bushy__tail_core", folded_verts, folded_tris),
                ],
            )
            rep_ok = validate_glb.validate(str(p_combined), role="avatar")
            self.assertEqual(rep_ok["welded_exterior_folds"], 0)
            self.assertEqual(rep_ok["status"]["geometry"], "ok")

            # Primary head mesh (TissueHead) on the same combined body avatar is still strictly checked
            p_bad_head = Path(td) / "combined_with_bad_head.glb"
            _write_multi_mesh_glb(
                p_bad_head,
                [
                    ("body", clean_verts, clean_tris),
                    ("TissueHead", folded_verts, folded_tris),
                    ("tail_canine_bushy__tail_core", folded_verts, folded_tris),
                ],
            )
            rep_bad = validate_glb.validate(str(p_bad_head), role="avatar")
            self.assertGreater(rep_bad["welded_exterior_folds"], 0)
            self.assertEqual(rep_bad["status"]["geometry"], "fail")


if __name__ == "__main__":
    unittest.main()
