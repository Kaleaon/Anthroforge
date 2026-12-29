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

    def test_trimmed_hm08_web_pack_bodies_pass_and_catch_real_flips(self):
        packs_dir = V2_DIR.parent / "anthroforge-app" / "telegram-miniapp" / "packs"
        for fname in ("makehuman_hm08_body.glb", "makehuman_hm08_masculine_body.glb"):
            glb_path = packs_dir / fname
            with self.subTest(glb=fname):
                self.assertTrue(glb_path.exists(), f"Missing {glb_path}")
                rep = validate_glb.validate(str(glb_path), role="avatar")
                self.assertTrue(rep["parses"])
                self.assertEqual(rep["status"]["geometry"], "ok", rep)
                self.assertEqual(rep["welded_exterior_folds"], 0)
                self.assertEqual(rep["welded_non_manifold_edges"], 0)
                self.assertFalse(rep["vertex_bloat_flag"])

        # Verify a deliberately flipped face on trimmed makehuman_hm08__body still fails geometry
        ref = validate_glb._get_hm08_trimmed_reference()["makehuman_hm08__body"]
        self.assertTrue(ref)
        n_p0, f0_t = ref[0], ref[1]
        # Read positions from makehuman_hm08_body.glb and mirror Z to invert every face normal
        gltf, bin_chunk = validate_glb.parse_glb(str(packs_dir / "makehuman_hm08_body.glb"))
        prim = gltf["meshes"][0]["primitives"][0]
        pos = validate_glb.read_accessor(gltf, bin_chunk, prim["attributes"]["POSITION"]).astype(np.float64)
        self.assertEqual(len(pos), n_p0)
        flipped_pos = pos.copy()
        flipped_pos[:, 2] *= -1.0
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "flipped_hm08_body.glb"
            _write_minimal_glb(p, flipped_pos, f0_t.astype(np.uint32), mesh_name="makehuman_hm08__body")
            rep = validate_glb.validate(str(p), role="avatar")
            self.assertGreater(rep["welded_exterior_folds"], 0)
            self.assertEqual(rep["status"]["geometry"], "fail")

        # Flip a vertex through its triangle plane on makehuman_hm08__body -> must still fail
        gltf, binbuf = validate_glb.parse_glb(str(packs_dir / "makehuman_hm08_body.glb"))
        prim = gltf["meshes"][0]["primitives"][0]
        pos = validate_glb.read_accessor(gltf, binbuf, prim["attributes"]["POSITION"]).copy()
        tris = validate_glb.read_accessor(gltf, binbuf, prim["indices"]).reshape(-1, 3).copy()
        # Invert one triangle by pushing vertex 0 across the opposite edge
        t0 = tris[0]
        mid = 0.5 * (pos[t0[1]] + pos[t0[2]])
        pos[t0[0]] = 2.0 * mid - pos[t0[0]]
        with tempfile.TemporaryDirectory() as td:
            p_flip = Path(td) / "hm08_flipped.glb"
            _write_minimal_glb(p_flip, pos, tris, mesh_name="makehuman_hm08__body")
            rep_flip = validate_glb.validate(str(p_flip), role="avatar")
            self.assertGreater(rep_flip["welded_exterior_folds"], 0)
            self.assertEqual(rep_flip["status"]["geometry"], "fail")

    def test_modular_attached_parts_exempt_on_combined_body_avatar(self):
        # Smooth planar quad for primary 'body' + sharply folded mesh for modular part
        smooth_verts = np.array(
            [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]],
            dtype=np.float64,
        )
        smooth_tris = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.uint32)
        folded_verts = np.array(
            [[0.0, 0.0, 0.0], [0.5, 0.0, 0.0], [0.25, 0.4, 0.0], [0.25, 0.35, 0.05]],
            dtype=np.float64,
        )
        folded_tris = np.array([[0, 1, 2], [1, 0, 3]], dtype=np.uint32)

        def _write_multi_mesh_glb(path: Path, named_meshes):
            bin_bytes = b""
            buffer_views = []
            accessors = []
            nodes = []
            meshes = []
            for idx_m, (name, verts, tris) in enumerate(named_meshes):
                v_f32 = np.asarray(verts, dtype="<f4")
                v_bytes = v_f32.tobytes()
                bv_v = len(buffer_views)
                buffer_views.append(
                    {"buffer": 0, "byteOffset": len(bin_bytes), "byteLength": len(v_bytes), "target": 34962}
                )
                acc_v = len(accessors)
                accessors.append(
                    {
                        "bufferView": bv_v,
                        "componentType": 5126,
                        "count": int(len(v_f32)),
                        "type": "VEC3",
                        "min": v_f32.min(axis=0).astype(float).tolist(),
                        "max": v_f32.max(axis=0).astype(float).tolist(),
                    }
                )
                bin_bytes += v_bytes
                i_u32 = np.asarray(tris, dtype="<u4").ravel()
                i_bytes = i_u32.tobytes()
                bv_i = len(buffer_views)
                buffer_views.append(
                    {"buffer": 0, "byteOffset": len(bin_bytes), "byteLength": len(i_bytes), "target": 34963}
                )
                acc_i = len(accessors)
                accessors.append(
                    {"bufferView": bv_i, "componentType": 5125, "count": int(len(i_u32)), "type": "SCALAR"}
                )
                bin_bytes += i_bytes
                nodes.append({"name": name, "mesh": idx_m})
                meshes.append({"name": name, "primitives": [{"attributes": {"POSITION": acc_v}, "indices": acc_i}]})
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

        with tempfile.TemporaryDirectory() as td:
            # 1) Combined body avatar + folded modular part -> exempted, passes geometry
            p_ok = Path(td) / "body_with_part.glb"
            _write_multi_mesh_glb(
                p_ok,
                [("body", smooth_verts, smooth_tris), ("fur_chest_ruff__fur_chest_ruff", folded_verts, folded_tris)],
            )
            rep_ok = validate_glb.validate(str(p_ok), role="avatar")
            self.assertEqual(rep_ok["welded_exterior_folds"], 0)
            self.assertEqual(rep_ok["status"]["geometry"], "ok")

            # 2) Primary 'body' mesh with a fold MUST still fail even when modular parts are present
            p_bad_body = Path(td) / "body_with_bad_body.glb"
            _write_multi_mesh_glb(
                p_bad_body,
                [("body", folded_verts, folded_tris), ("ear_canine_upright__ear_L_outer", smooth_verts, smooth_tris)],
            )
            rep_bad_body = validate_glb.validate(str(p_bad_body), role="avatar")
            self.assertGreater(rep_bad_body["welded_exterior_folds"], 0)
            self.assertEqual(rep_bad_body["status"]["geometry"], "fail")

            # 3) Combined body avatar where primary TissueHead is folded -> still fails geometry
            p_bad_head = Path(td) / "body_with_bad_head.glb"
            _write_multi_mesh_glb(
                p_bad_head,
                [
                    ("body", smooth_verts, smooth_tris),
                    ("fur_chest_ruff__fur_chest_ruff", folded_verts, folded_tris),
                    ("TissueHead", folded_verts, folded_tris),
                ],
            )
            rep_bad_head = validate_glb.validate(str(p_bad_head), role="avatar")
            self.assertGreater(rep_bad_head["welded_exterior_folds"], 0)
            self.assertEqual(rep_bad_head["status"]["geometry"], "fail")

            # 4) Standalone mesh with '__' (no 'body' node) is NOT exempted -> fails geometry
            p_standalone = Path(td) / "standalone_double_underscore.glb"
            _write_minimal_glb(p_standalone, folded_verts, folded_tris, mesh_name="custom__mesh")
            rep_standalone = validate_glb.validate(str(p_standalone), role="avatar")
            self.assertGreater(rep_standalone["welded_exterior_folds"], 0)
            self.assertEqual(rep_standalone["status"]["geometry"], "fail")

    def test_read_accessor_sparse_zero_base_and_dense_override(self):
        # 1. Zero-base sparse VEC3 accessor (no bufferView) with uint16 indices
        sp_idx_u16 = np.array([1, 4], dtype="<u2")
        sp_val_f32 = np.array([[0.25, -0.5, 1.0], [2.0, 3.0, -4.0]], dtype="<f4")
        # 2. Dense-base sparse VEC3 accessor with uint32 indices overriding row 2
        dense_base = np.full((5, 3), 1.5, dtype="<f4")
        sp_idx_u32 = np.array([2], dtype="<u4")
        sp_val2_f32 = np.array([[-9.0, 0.0, 9.0]], dtype="<f4")

        bin_chunks = []
        bvs = []
        off = 0
        for arr in (sp_idx_u16, sp_val_f32, dense_base, sp_idx_u32, sp_val2_f32):
            raw = arr.tobytes()
            bvs.append({"buffer": 0, "byteOffset": off, "byteLength": len(raw)})
            pad = -len(raw) % 4
            bin_chunks.append(raw + b"\x00" * pad)
            off += len(raw) + pad
        binbuf = b"".join(bin_chunks)

        gltf = {
            "bufferViews": bvs,
            "accessors": [
                {
                    "componentType": 5126,
                    "count": 5,
                    "type": "VEC3",
                    "sparse": {
                        "count": 2,
                        "indices": {"bufferView": 0, "componentType": 5123},
                        "values": {"bufferView": 1},
                    },
                },
                {
                    "bufferView": 2,
                    "componentType": 5126,
                    "count": 5,
                    "type": "VEC3",
                    "sparse": {
                        "count": 1,
                        "indices": {"bufferView": 3, "componentType": 5125},
                        "values": {"bufferView": 4},
                    },
                },
                # Malformed: sparse index out of bounds
                {
                    "componentType": 5126,
                    "count": 3,
                    "type": "VEC3",
                    "sparse": {
                        "count": 2,
                        "indices": {"bufferView": 0, "componentType": 5123},
                        "values": {"bufferView": 1},
                    },
                },
            ],
        }

        decoded_zero = validate_glb.read_accessor(gltf, binbuf, 0)
        expected_zero = np.zeros((5, 3), dtype=np.float32)
        expected_zero[1] = [0.25, -0.5, 1.0]
        expected_zero[4] = [2.0, 3.0, -4.0]
        np.testing.assert_array_equal(decoded_zero, expected_zero)

        decoded_dense = validate_glb.read_accessor(gltf, binbuf, 1)
        expected_dense = np.full((5, 3), 1.5, dtype=np.float32)
        expected_dense[2] = [-9.0, 0.0, 9.0]
        np.testing.assert_array_equal(decoded_dense, expected_dense)

        with self.assertRaises(validate_glb.GLBError):
            validate_glb.read_accessor(gltf, binbuf, 2)

    def test_avatar_qa_blocks_skinned_ancestor_transform_mirrored_ears_and_single_material_face(self):
        """Requirement 7: validate_glb.py blocks avatar exports with scaled/translated
        head_root ancestors, mirrored Ear_L/Ear_R X centroids, or all-material-0 facial submeshes."""
        def _write_avatar_fixture(
            path: Path,
            *,
            head_root_scale=None,
            mirror_ears: bool = False,
            single_material_face: bool = False,
        ):
            def _quad_at(cx: float, cy: float, cz: float, size: float = 0.08):
                h = size * 0.5
                pos = np.array(
                    [
                        [cx - h, cy - h, cz],
                        [cx + h, cy - h, cz],
                        [cx + h, cy + h, cz],
                        [cx - h, cy + h, cz],
                    ],
                    dtype="<f4",
                )
                idx = np.array([0, 1, 2, 0, 2, 3], dtype="<u4")
                return pos, idx

            ear_l_x = -0.10 if mirror_ears else 0.10
            ear_r_x = 0.10 if mirror_ears else -0.10
            mesh_defs = [
                ("body", np.array([[-0.2, 0.0, 0.0], [0.2, 0.0, 0.0], [0.2, 1.4, 0.0], [-0.2, 1.4, 0.0]], dtype="<f4"), np.array([0, 1, 2, 0, 2, 3], dtype="<u4"), 0),
                ("Ear_L", *_quad_at(ear_l_x, 1.55, 0.04), 0),
                ("Ear_R", *_quad_at(ear_r_x, 1.55, 0.04), 0),
                ("Eyeball_L", *_quad_at(0.05, 1.52, 0.08), 0 if single_material_face else 1),
                ("TeethUpper", *_quad_at(0.0, 1.46, 0.09), 0 if single_material_face else 2),
                ("Tongue", *_quad_at(0.0, 1.45, 0.08), 0 if single_material_face else 3),
                ("NoseLeather", *_quad_at(0.0, 1.49, 0.12), 0 if single_material_face else 4),
            ]

            bvs, accs, meshes_json = [], [], []
            bin_bytes = b""

            def _add_buf(raw: bytes, target=None):
                nonlocal bin_bytes
                off = len(bin_bytes)
                bin_bytes += raw
                while len(bin_bytes) % 4:
                    bin_bytes += b"\x00"
                bv = {"buffer": 0, "byteOffset": off, "byteLength": len(raw)}
                if target is not None:
                    bv["target"] = target
                bvs.append(bv)
                return len(bvs) - 1

            for mname, pos, idx, mat_idx in mesh_defs:
                n = len(pos)
                j0 = np.zeros((n, 4), dtype="<u2")
                w0 = np.zeros((n, 4), dtype="<f4")
                w0[:, 0] = 1.0
                p_acc = len(accs)
                accs.append({
                    "bufferView": _add_buf(pos.tobytes(), 34962),
                    "componentType": 5126,
                    "count": n,
                    "type": "VEC3",
                    "min": pos.min(axis=0).astype(float).tolist(),
                    "max": pos.max(axis=0).astype(float).tolist(),
                })
                j_acc = len(accs)
                accs.append({
                    "bufferView": _add_buf(j0.tobytes(), 34962),
                    "componentType": 5123,
                    "count": n,
                    "type": "VEC4",
                })
                w_acc = len(accs)
                accs.append({
                    "bufferView": _add_buf(w0.tobytes(), 34962),
                    "componentType": 5126,
                    "count": n,
                    "type": "VEC4",
                })
                i_acc = len(accs)
                accs.append({
                    "bufferView": _add_buf(idx.tobytes(), 34963),
                    "componentType": 5125,
                    "count": len(idx),
                    "type": "SCALAR",
                })
                meshes_json.append({
                    "name": mname,
                    "primitives": [{
                        "attributes": {"POSITION": p_acc, "JOINTS_0": j_acc, "WEIGHTS_0": w_acc},
                        "indices": i_acc,
                        "material": mat_idx,
                    }],
                })

            # 36-bone contract joints with Ear_L at +0.068 and Ear_R at -0.068
            ibms = np.tile(np.eye(4, dtype="<f4"), (len(validate_glb.CONTRACT_BONES), 1, 1))
            ibm_acc = len(accs)
            accs.append({
                "bufferView": _add_buf(ibms.tobytes()),
                "componentType": 5126,
                "count": len(validate_glb.CONTRACT_BONES),
                "type": "MAT4",
            })

            nodes = [{"name": "AnthroForgeRig", "children": []}]
            joint_indices = []
            for bname in validate_glb.CONTRACT_BONES:
                ji = len(nodes)
                jnode = {"name": bname}
                if bname == "Ear_L":
                    jnode["translation"] = [0.068, 1.545, 0.045]
                elif bname == "Ear_R":
                    jnode["translation"] = [-0.068, 1.545, 0.045]
                nodes.append(jnode)
                joint_indices.append(ji)
            nodes[0]["children"].extend(joint_indices)

            # Body node under Armature
            body_ni = len(nodes)
            nodes.append({"name": "body", "mesh": 0, "skin": 0})
            nodes[0]["children"].append(body_ni)

            scene_roots = [0]
            if head_root_scale is not None:
                hr_ni = len(nodes)
                hr_children = []
                nodes.append({"name": "head_root", "scale": list(head_root_scale), "children": hr_children})
                scene_roots.append(hr_ni)
                for mi in range(1, len(mesh_defs)):
                    c_ni = len(nodes)
                    nodes.append({"name": mesh_defs[mi][0], "mesh": mi, "skin": 0})
                    hr_children.append(c_ni)
            else:
                for mi in range(1, len(mesh_defs)):
                    c_ni = len(nodes)
                    nodes.append({"name": mesh_defs[mi][0], "mesh": mi, "skin": 0})
                    nodes[0]["children"].append(c_ni)

            materials = [
                {"name": "skin_smooth"},
                {"name": "eye"},
                {"name": "teeth_enamel"},
                {"name": "tongue_mouth"},
                {"name": "nose_leather"},
            ] if not single_material_face else [{"name": "skin_smooth"}]

            gltf = {
                "asset": {"version": "2.0", "generator": "test_validate_glb"},
                "scene": 0,
                "scenes": [{"nodes": scene_roots}],
                "nodes": nodes,
                "meshes": meshes_json,
                "materials": materials,
                "skins": [{"joints": joint_indices, "inverseBindMatrices": ibm_acc}],
                "buffers": [{"byteLength": len(bin_bytes)}],
                "bufferViews": bvs,
                "accessors": accs,
            }
            json_bytes = json.dumps(gltf).encode("utf-8")
            while len(json_bytes) % 4:
                json_bytes += b" "
            total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
            path.write_bytes(
                struct.pack("<III", 0x46546C67, 2, total_len)
                + struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
                + struct.pack("<II", len(bin_bytes), 0x004E4942) + bin_bytes
            )

        with tempfile.TemporaryDirectory() as td:
            p_ok = Path(td) / "compliant_avatar.glb"
            _write_avatar_fixture(p_ok)
            rep_ok = validate_glb.validate(str(p_ok), role="avatar")
            self.assertFalse(rep_ok["blocked"], rep_ok)
            self.assertEqual(rep_ok["skinned_transform_violations"], [])
            self.assertEqual(rep_ok["ear_side_violations"], [])
            self.assertFalse(rep_ok["material_details"]["facial_single_material_zero"])

            p_hr = Path(td) / "scaled_head_root.glb"
            _write_avatar_fixture(p_hr, head_root_scale=[0.25, 0.25, 0.25])
            rep_hr = validate_glb.validate(str(p_hr), role="avatar")
            self.assertTrue(rep_hr["blocked"], rep_hr)
            self.assertEqual(rep_hr["status"]["skin"], "fail")
            self.assertTrue(rep_hr["skinned_transform_violations"])

            p_ear = Path(td) / "mirrored_ears.glb"
            _write_avatar_fixture(p_ear, mirror_ears=True)
            rep_ear = validate_glb.validate(str(p_ear), role="avatar")
            self.assertTrue(rep_ear["blocked"], rep_ear)
            self.assertEqual(rep_ear["status"]["ear_alignment"], "fail")
            self.assertEqual(len(rep_ear["ear_side_violations"]), 2)

            p_mat = Path(td) / "single_mat_face.glb"
            _write_avatar_fixture(p_mat, single_material_face=True)
            rep_mat = validate_glb.validate(str(p_mat), role="avatar")
            self.assertTrue(rep_mat["blocked"], rep_mat)
            self.assertEqual(rep_mat["status"]["materials"], "fail")
            self.assertTrue(rep_mat["material_details"]["facial_single_material_zero"])


class AuditWeldedMeshVectorizedTests(unittest.TestCase):
    @staticmethod
    def _reference_generic_audit(pos, tris_idx, tol=1e-5, cset=None):
        """Pure-Python defaultdict reference implementation of the generic _audit_welded_mesh path."""
        from collections import defaultdict

        n_raw = len(pos)
        if n_raw == 0 or not np.isfinite(pos).all():
            return {
                "raw_vertices": int(n_raw),
                "welded_vertices": int(n_raw),
                "vertex_bloat_ratio": 1.0,
                "non_manifold_edges": 0,
                "exterior_pairs": 0,
                "min_exterior_dot": None,
                "exterior_folds_below_0.01": 0,
            }
        q = np.round(pos / tol).astype(np.int64)
        uniq, inv = np.unique(q, axis=0, return_inverse=True)
        n_weld = len(uniq)
        vw = np.zeros((n_weld, 3), dtype=np.float64)
        cnt = np.bincount(inv)
        for ax in range(3):
            vw[:, ax] = np.bincount(inv, weights=pos[:, ax]) / cnt
        if len(tris_idx) == 0:
            return {
                "raw_vertices": int(n_raw),
                "welded_vertices": int(n_weld),
                "vertex_bloat_ratio": float(n_raw / max(n_weld, 1)),
                "non_manifold_edges": 0,
                "exterior_pairs": 0,
                "min_exterior_dot": None,
                "exterior_folds_below_0.01": 0,
            }
        fw = inv[tris_idx]
        keep = (fw[:, 0] != fw[:, 1]) & (fw[:, 1] != fw[:, 2]) & (fw[:, 2] != fw[:, 0])
        fw = fw[keep]
        cset = set(cset or ())
        cface = [all(int(v) in cset for v in t) for t in fw] if cset else [False] * len(fw)
        a, b, c = vw[fw[:, 0]], vw[fw[:, 1]], vw[fw[:, 2]]
        nn = np.cross(b - a, c - a)
        ln = np.linalg.norm(nn, axis=1)
        nn = nn / np.maximum(ln[:, None], 1e-12)
        ef = defaultdict(list)
        for fi, (u0, u1, u2) in enumerate(fw):
            for u, v in ((u0, u1), (u1, u2), (u2, u0)):
                ef[(min(int(u), int(v)), max(int(u), int(v)))].append(fi)
        non_manifold = sum(1 for fs in ef.values() if len(fs) > 2)
        ext_dots = [
            float(nn[fs[0]] @ nn[fs[1]])
            for fs in ef.values()
            if len(fs) == 2
            and ln[fs[0]] > 1e-10
            and ln[fs[1]] > 1e-10
            and not (cface[fs[0]] or cface[fs[1]])
        ]
        ext_arr = np.array(ext_dots) if ext_dots else np.array([])
        return {
            "raw_vertices": int(n_raw),
            "welded_vertices": int(n_weld),
            "vertex_bloat_ratio": float(n_raw / max(n_weld, 1)),
            "non_manifold_edges": int(non_manifold),
            "exterior_pairs": int(len(ext_dots)),
            "min_exterior_dot": (float(ext_arr.min()) if len(ext_dots) else None),
            "exterior_folds_below_0.01": (
                int((ext_arr < validate_glb.EXTERIOR_FOLD_DOT_MIN).sum())
                if len(ext_dots) else 0
            ),
        }

    def test_empty_meshes_and_zero_triangles(self):
        empty_pos = np.empty((0, 3), dtype=np.float64)
        empty_tris = np.empty((0, 3), dtype=np.int64)
        rep_empty = validate_glb._audit_welded_mesh(empty_pos, empty_tris)
        self.assertEqual(rep_empty["raw_vertices"], 0)
        self.assertEqual(rep_empty["welded_vertices"], 0)
        self.assertEqual(rep_empty["non_manifold_edges"], 0)
        self.assertEqual(rep_empty["exterior_pairs"], 0)
        self.assertIsNone(rep_empty["min_exterior_dot"])
        self.assertEqual(rep_empty["exterior_folds_below_0.01"], 0)

        verts = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64)
        rep_no_tris = validate_glb._audit_welded_mesh(verts, empty_tris)
        self.assertEqual(rep_no_tris["raw_vertices"], 2)
        self.assertEqual(rep_no_tris["welded_vertices"], 2)
        self.assertEqual(rep_no_tris["non_manifold_edges"], 0)
        self.assertEqual(rep_no_tris["exterior_pairs"], 0)
        self.assertIsNone(rep_no_tris["min_exterior_dot"])
        self.assertEqual(validate_glb._count_non_manifold_edges(empty_tris, 2), 0)

    def test_all_degenerate_welded_triangles(self):
        # Distinct raw vertices that collapse to coincident welded positions
        pos = np.array(
            [
                [0.0, 0.0, 0.0],
                [1e-7, 0.0, 0.0],  # welds onto vertex 0
                [1.0, 0.0, 0.0],
            ],
            dtype=np.float64,
        )
        tris = np.array([[0, 1, 2], [2, 2, 0]], dtype=np.int64)
        rep = validate_glb._audit_welded_mesh(pos, tris)
        self.assertEqual(rep["raw_vertices"], 3)
        self.assertEqual(rep["welded_vertices"], 2)
        self.assertEqual(rep["non_manifold_edges"], 0)
        self.assertEqual(rep["exterior_pairs"], 0)
        self.assertIsNone(rep["min_exterior_dot"])
        self.assertEqual(rep["exterior_folds_below_0.01"], 0)
        self.assertEqual(validate_glb._count_non_manifold_edges(np.array([[0, 0, 1], [1, 2, 2]]), 3), 0)

    def test_open_boundary_edges_only(self):
        # Single triangle: 3 open boundary edges, 0 interior pairs
        pos = np.array(
            [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
            dtype=np.float64,
        )
        tris = np.array([[0, 1, 2]], dtype=np.int64)
        rep = validate_glb._audit_welded_mesh(pos, tris)
        self.assertEqual(rep["non_manifold_edges"], 0)
        self.assertEqual(rep["exterior_pairs"], 0)
        self.assertIsNone(rep["min_exterior_dot"])
        self.assertEqual(rep["exterior_folds_below_0.01"], 0)

    def test_non_manifold_edges_three_and_four_incident_triangles(self):
        # Edge (0, 1) shared by 3 triangles; edge (0, 2) shared by 4 triangles
        pos = np.array(
            [
                [0.0, 0.0, 0.0],
                [1.0, 0.0, 0.0],
                [0.0, 1.0, 0.0],
                [0.5, 0.5, 1.0],
                [0.5, 0.5, -1.0],
                [-1.0, 0.5, 0.5],
                [-1.0, 0.5, -0.5],
            ],
            dtype=np.float64,
        )
        tris = np.array(
            [
                [0, 1, 2],
                [0, 1, 3],
                [0, 1, 4],  # 3rd triangle on edge (0, 1)
                [0, 2, 5],
                [0, 2, 6],
                [0, 2, 3],  # 4th triangle on edge (0, 2)
            ],
            dtype=np.int64,
        )
        rep = validate_glb._audit_welded_mesh(pos, tris)
        ref = self._reference_generic_audit(pos, tris)
        self.assertEqual(rep["non_manifold_edges"], 2)
        self.assertEqual(rep, ref)
        self.assertEqual(validate_glb._count_non_manifold_edges(tris, len(pos)), 2)

    def test_exterior_fold_and_lipcage_face_exclusion(self):
        # Two triangles sharing edge (0, 1) with a sharp fold (dot < 0.01)
        pos = np.array(
            [
                [0.0, 0.0, 0.0],
                [0.5, 0.0, 0.0],
                [0.25, 0.4, 0.0],
                [0.25, 0.35, 0.05],
            ],
            dtype=np.float64,
        )
        tris = np.array([[0, 1, 2], [1, 0, 3]], dtype=np.int64)

        rep_plain = validate_glb._audit_welded_mesh(pos, tris, label="GenericMesh")
        self.assertEqual(rep_plain["non_manifold_edges"], 0)
        self.assertEqual(rep_plain["exterior_pairs"], 1)
        self.assertEqual(rep_plain["exterior_folds_below_0.01"], 1)
        self.assertLess(rep_plain["min_exterior_dot"], 0.01)

        # When _detect_lipcage_verts marks all 3 vertices of triangle 0 as lip-cage,
        # the shared edge pair must be excluded on TissueHead/Jaw.
        orig_detect = validate_glb._detect_lipcage_verts
        try:
            q = np.round(pos / 1e-5).astype(np.int64)
            _, inv = np.unique(q, axis=0, return_inverse=True)
            tri0_verts = {int(inv[0]), int(inv[1]), int(inv[2])}
            validate_glb._detect_lipcage_verts = lambda _fw: tri0_verts
            rep_lip = validate_glb._audit_welded_mesh(pos, tris, label="TissueHead")
            self.assertEqual(rep_lip["exterior_pairs"], 0)
            self.assertEqual(rep_lip["exterior_folds_below_0.01"], 0)
            self.assertIsNone(rep_lip["min_exterior_dot"])

            # Partial overlap (only 2 of 3 vertices in lip-cage) must NOT exclude the face.
            partial_verts = {int(inv[0]), int(inv[1])}
            validate_glb._detect_lipcage_verts = lambda _fw: partial_verts
            rep_partial = validate_glb._audit_welded_mesh(pos, tris, label="Jaw")
            self.assertEqual(rep_partial["exterior_pairs"], 1)
            self.assertEqual(rep_partial["exterior_folds_below_0.01"], 1)
        finally:
            validate_glb._detect_lipcage_verts = orig_detect

    def test_void_view_fallback_and_reference_equivalence(self):
        rng = np.random.default_rng(42)
        pos = rng.uniform(-1.0, 1.0, size=(80, 3))
        # Include some duplicate positions to exercise welding
        pos[5] = pos[0]
        pos[12] = pos[1] + np.array([1e-8, 0.0, 0.0])
        tris = rng.integers(0, len(pos), size=(140, 3), dtype=np.int64)
        # Force a known non-manifold edge and a known folded pair
        tris[0] = [0, 1, 2]
        tris[1] = [0, 1, 3]
        tris[2] = [0, 1, 4]
        tris[3] = [10, 10, 11]  # degenerate

        ref = self._reference_generic_audit(pos, tris)
        rep_packed = validate_glb._audit_welded_mesh(pos, tris)
        self.assertEqual(rep_packed["non_manifold_edges"], ref["non_manifold_edges"])
        self.assertEqual(rep_packed["exterior_pairs"], ref["exterior_pairs"])
        self.assertEqual(rep_packed["exterior_folds_below_0.01"], ref["exterior_folds_below_0.01"])
        if ref["min_exterior_dot"] is None:
            self.assertIsNone(rep_packed["min_exterior_dot"])
        else:
            self.assertAlmostEqual(rep_packed["min_exterior_dot"], ref["min_exterior_dot"], places=12)

        # Force the 2-column np.void fallback path by lowering _MAX_EDGE_KEY_BITS
        orig_bits = validate_glb._MAX_EDGE_KEY_BITS
        try:
            validate_glb._MAX_EDGE_KEY_BITS = 1
            rep_void = validate_glb._audit_welded_mesh(pos, tris)
            self.assertEqual(rep_void["non_manifold_edges"], rep_packed["non_manifold_edges"])
            self.assertEqual(rep_void["exterior_pairs"], rep_packed["exterior_pairs"])
            self.assertEqual(
                rep_void["exterior_folds_below_0.01"],
                rep_packed["exterior_folds_below_0.01"],
            )
            if rep_packed["min_exterior_dot"] is None:
                self.assertIsNone(rep_void["min_exterior_dot"])
            else:
                self.assertAlmostEqual(
                    rep_void["min_exterior_dot"], rep_packed["min_exterior_dot"], places=12
                )
            self.assertEqual(
                validate_glb._count_non_manifold_edges(tris, len(pos)),
                rep_packed["non_manifold_edges"],
            )
        finally:
            validate_glb._MAX_EDGE_KEY_BITS = orig_bits


if __name__ == "__main__":
    unittest.main()
