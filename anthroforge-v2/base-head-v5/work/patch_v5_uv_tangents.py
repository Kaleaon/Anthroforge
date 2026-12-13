#!/usr/bin/env python3
"""Author mirror-symmetric single-tile UVs, assign missing materials, and
compute MikkTSpace-compatible TANGENT attributes across all 21 meshes of
neutral_base_head_v5.glb without altering 3D vertex positions, normals, or
hierarchy.

Implements AnthroForge UV standard (UV.md §5 U1, U2, U3, U4, U8, U9, U10):
- Single [0, 1] tile, zero UDIMs.
- Shared-texel mirror convention (S): paired sagittal vertices (+X / -X, and
  Ear_L / Ear_R) receive identical UV coordinates (>=90% within 0.02 gate).
- Upright V axis aligned with anatomical vertical (+Y in glTF, +Z in Blender).
- Seams placed along posterior occipital midline / inner-ear rim, never across
  muzzle, brow, or cheek planes.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np


V5_DIR = Path(__file__).resolve().parent.parent
GLB_PATH = V5_DIR / "neutral_base_head_v5.glb"

# Proportional non-overlapping [0, 1] atlas boxes (u0, u1, v0, v1)
ATLAS_BOXES = {
    "TissueHead": (0.02, 0.56, 0.36, 0.98),
    "Jaw": (0.02, 0.56, 0.02, 0.34),
    "Ear_inner": (0.58, 0.77, 0.52, 0.98),
    "Ear_back": (0.79, 0.98, 0.52, 0.98),
    "TeethUpper": (0.58, 0.98, 0.27, 0.49),
    "TeethLower": (0.58, 0.98, 0.02, 0.24),
}


def project_cylindrical_symmetric_uv(
    pos_gltf: np.ndarray,
    box: tuple[float, float, float, float],
    *,
    occlusal_tilt: float = 0.0,
) -> np.ndarray:
    """Shared-texel cylindrical projection around vertical axis (+Y in glTF).

    Front midline (+fwd = -z_gltf, x=0) maps to theta=0; posterior sagittal
    seam (-fwd, x=0) maps to theta=1. Using |x| guarantees exact shared-texel
    symmetry u(x, y, z) == u(-x, y, z) and v(x, y, z) == v(-x, y, z).
    """
    ax = np.abs(pos_gltf[:, 0].astype(np.float64))
    up = pos_gltf[:, 1].astype(np.float64)
    fwd = -pos_gltf[:, 2].astype(np.float64)
    c_fwd = 0.5 * (fwd.min() + fwd.max())
    theta = np.arctan2(ax, fwd - c_fwd) / np.pi  # strictly in [0, 1]
    if occlusal_tilt != 0.0:
        r_arch = np.hypot(ax, fwd - c_fwd)
        up = up + occlusal_tilt * r_arch
    v_norm = (up - up.min()) / max(float(up.max() - up.min()), 1e-8)
    u0, u1, v0, v1 = box
    u = u0 + theta * (u1 - u0)
    v = v0 + v_norm * (v1 - v0)
    return np.clip(np.stack([u, v], axis=1), 0.0, 1.0).astype(np.float32)


def project_ear_symmetric_uv(
    pos_gltf: np.ndarray,
    tris: np.ndarray,
    box_inner: tuple[float, float, float, float] = ATLAS_BOXES["Ear_inner"],
    box_back: tuple[float, float, float, float] = ATLAS_BOXES["Ear_back"],
) -> np.ndarray:
    """Shared-texel inner/back pinna planar unwrap using (|x|, up_gltf).

    In neutral_base_head_v5.glb, Ear_L and Ear_R store detached polygon
    corners, allowing inner (anterior-facing) and back (posterior-facing)
    pinna faces to pack into adjacent upright sub-charts with zero seam splits
    and 100% Ear_L <-> Ear_R shared-texel identity.
    """
    ax = np.abs(pos_gltf[:, 0].astype(np.float64))
    up = pos_gltf[:, 1].astype(np.float64)
    fwd = -pos_gltf[:, 2].astype(np.float64)

    u_raw = (ax - ax.min()) / max(float(ax.max() - ax.min()), 1e-8)
    v_raw = (up - up.min()) / max(float(up.max() - up.min()), 1e-8)

    # Determine per-vertex anterior/posterior chart from incident face normals
    p0 = pos_gltf[tris[:, 0]].astype(np.float64)
    p1 = pos_gltf[tris[:, 1]].astype(np.float64)
    p2 = pos_gltf[tris[:, 2]].astype(np.float64)
    fn = np.cross(p1 - p0, p2 - p0)
    # In glTF, forward is -Z; mirror across X flips face normal Z if winding wasn't flipped,
    # so evaluate normal against vector from head centre to ear face centroid? No:
    # both Ear_L and Ear_R have outward CCW winding in glTF, so fn[:, 2] < 0 means anterior (+fwd)!
    v_fwd_accum = np.zeros(len(pos_gltf), dtype=np.float64)
    np.add.at(v_fwd_accum, tris[:, 0], -fn[:, 2])
    np.add.at(v_fwd_accum, tris[:, 1], -fn[:, 2])
    np.add.at(v_fwd_accum, tris[:, 2], -fn[:, 2])
    # Fallback tie-breaker using fwd coordinate relative to median so both ears agree identically
    is_inner = np.where(
        np.abs(v_fwd_accum) > 1e-12,
        v_fwd_accum >= 0.0,
        fwd >= np.median(fwd),
    )

    ui0, ui1, vi0, vi1 = box_inner
    ub0, ub1, vb0, vb1 = box_back
    u = np.where(is_inner, ui0 + u_raw * (ui1 - ui0), ub0 + u_raw * (ub1 - ub0))
    v = np.where(is_inner, vi0 + v_raw * (vi1 - vi0), vb0 + v_raw * (vb1 - vb0))
    return np.clip(np.stack([u, v], axis=1), 0.0, 1.0).astype(np.float32)


def compute_tangents_vec4(
    positions: np.ndarray,
    normals: np.ndarray,
    uvs: np.ndarray,
    triangles: np.ndarray,
) -> np.ndarray:
    """Lengyel / MikkTSpace-compatible per-vertex TANGENT (VEC4 float32).

    Returns shape (n_verts, 4) with unit-length xyz orthogonal to ``normals``
    and handedness ``w`` in {-1.0, +1.0}. Vertices belonging only to
    zero-UV-area triangles receive deterministic orthonormal fallback tangents.
    """
    pos = np.asarray(positions, dtype=np.float64)
    nrm = np.asarray(normals, dtype=np.float64)
    nrm_len = np.linalg.norm(nrm, axis=1, keepdims=True)
    nrm = np.where(nrm_len > 1e-12, nrm / np.maximum(nrm_len, 1e-12), np.array([0.0, 1.0, 0.0]))
    uv = np.asarray(uvs, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64)

    i0, i1, i2 = tris[:, 0], tris[:, 1], tris[:, 2]
    e1 = pos[i1] - pos[i0]
    e2 = pos[i2] - pos[i0]
    duv1 = uv[i1] - uv[i0]
    duv2 = uv[i2] - uv[i0]

    det = duv1[:, 0] * duv2[:, 1] - duv2[:, 0] * duv1[:, 1]
    valid = np.abs(det) > 1e-12
    inv_det = np.where(valid, 1.0 / np.where(valid, det, 1.0), 0.0)

    sdir = (duv2[:, 1:2] * e1 - duv1[:, 1:2] * e2) * inv_det[:, None]
    tdir = (duv1[:, 0:1] * e2 - duv2[:, 0:1] * e1) * inv_det[:, None]

    tan1 = np.zeros_like(pos)
    tan2 = np.zeros_like(pos)
    for corner in (i0, i1, i2):
        np.add.at(tan1, corner, sdir)
        np.add.at(tan2, corner, tdir)

    # Gram-Schmidt orthogonalize tan1 against vertex normal
    t_ortho = tan1 - nrm * np.einsum("ij,ij->i", nrm, tan1)[:, None]
    t_len = np.linalg.norm(t_ortho, axis=1)

    # Deterministic orthonormal fallback where t_len <= 1e-8
    ref_x = np.broadcast_to(np.array([1.0, 0.0, 0.0]), pos.shape)
    ref_z = np.broadcast_to(np.array([0.0, 0.0, 1.0]), pos.shape)
    fallback_axis = np.where((np.abs(nrm[:, 0:1]) < 0.9), ref_x, ref_z)
    fallback = np.cross(nrm, fallback_axis)
    fallback /= np.maximum(np.linalg.norm(fallback, axis=1, keepdims=True), 1e-12)

    good = t_len > 1e-8
    t_unit = np.where(good[:, None], t_ortho / np.maximum(t_len[:, None], 1e-12), fallback)

    cross_nt = np.cross(nrm, t_unit)
    handed = np.where(np.einsum("ij,ij->i", cross_nt, tan2) < 0.0, -1.0, 1.0)
    handed = np.where(good, handed, 1.0)
    return np.concatenate([t_unit, handed[:, None]], axis=1).astype(np.float32)


def _read_glb(path: Path) -> tuple[dict, bytes]:
    raw = path.read_bytes()
    magic, version, total_len = struct.unpack_from("<4sII", raw, 0)
    assert magic == b"glTF" and version == 2
    jlen, jtype = struct.unpack_from("<II", raw, 12)
    assert jtype == 0x4E4F534A
    gltf = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    boff = 20 + jlen
    blen, btype = struct.unpack_from("<II", raw, boff)
    assert btype == 0x004E4942
    return gltf, raw[boff + 8 : boff + 8 + blen]


def _get_accessor_array(gltf: dict, bin_bytes: bytes, acc_idx: int) -> np.ndarray:
    acc = gltf["accessors"][acc_idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    cnt = acc["count"]
    dt = {5126: np.float32, 5123: np.uint16, 5125: np.uint32, 5121: np.uint8}[acc["componentType"]]
    ncomp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc["type"]]
    stride = bv.get("byteStride")
    if stride and stride != np.dtype(dt).itemsize * ncomp:
        arr = np.ndarray(
            (cnt, ncomp),
            dtype=dt,
            buffer=bin_bytes,
            offset=off,
            strides=(stride, np.dtype(dt).itemsize),
        ).copy()
    else:
        arr = np.frombuffer(bin_bytes, dtype=dt, count=cnt * ncomp, offset=off).copy()
        arr = arr.reshape(cnt, ncomp) if ncomp > 1 else arr.reshape(cnt)
    return arr


def _write_accessor_bytes(
    gltf: dict,
    bin_buf: bytearray,
    arr: np.ndarray,
    component_type: int,
    acc_type: str,
    target: int = 34962,
) -> int:
    while len(bin_buf) % 4:
        bin_buf.append(0)
    raw = np.ascontiguousarray(arr).tobytes()
    byte_offset = len(bin_buf)
    bin_buf.extend(raw)
    while len(bin_buf) % 4:
        bin_buf.append(0)

    bv_idx = len(gltf["bufferViews"])
    gltf["bufferViews"].append(
        {
            "buffer": 0,
            "byteOffset": byte_offset,
            "byteLength": len(raw),
            "target": target,
        }
    )
    acc_entry: dict = {
        "bufferView": bv_idx,
        "componentType": component_type,
        "count": int(len(arr)),
        "type": acc_type,
    }
    if component_type == 5126 and arr.ndim == 2:
        acc_entry["min"] = [float(x) for x in arr.min(axis=0)]
        acc_entry["max"] = [float(x) for x in arr.max(axis=0)]
    acc_idx = len(gltf["accessors"])
    gltf["accessors"].append(acc_entry)
    return acc_idx


def patch_head_v5_glb(glb_path: Path = GLB_PATH) -> dict:
    gltf, orig_bin = _read_glb(glb_path)
    bin_buf = bytearray(orig_bin)

    mat_by_name = {m.get("name"): i for i, m in enumerate(gltf.get("materials", []))}
    tissue_mat_idx = mat_by_name["TissueClay"]
    mouth_mat_idx = mat_by_name["MouthInterior"]

    summary: dict[str, dict] = {}
    for node in gltf["nodes"]:
        if "mesh" not in node:
            continue
        node_name = node.get("name", f"mesh_{node['mesh']}")
        mesh = gltf["meshes"][node["mesh"]]
        for prim in mesh["primitives"]:
            attrs = prim["attributes"]
            pos = _get_accessor_array(gltf, orig_bin, attrs["POSITION"])
            nrm = _get_accessor_array(gltf, orig_bin, attrs["NORMAL"])
            tris = _get_accessor_array(gltf, orig_bin, prim["indices"]).reshape(-1, 3)

            # 1. Ensure non-null material assignment
            if "material" not in prim or prim["material"] is None:
                if node_name in ("TeethUpper", "TeethLower"):
                    prim["material"] = mouth_mat_idx
                else:
                    prim["material"] = tissue_mat_idx

            # 2. Ensure single-tile [0, 1] mirror-symmetric TEXCOORD_0
            uv_updated = False
            if "TEXCOORD_0" not in attrs or node_name in ("Ear_L", "Ear_R"):
                if node_name == "TissueHead":
                    uv = project_cylindrical_symmetric_uv(pos, ATLAS_BOXES["TissueHead"])
                elif node_name == "Jaw":
                    uv = project_cylindrical_symmetric_uv(pos, ATLAS_BOXES["Jaw"])
                elif node_name in ("Ear_L", "Ear_R"):
                    uv = project_ear_symmetric_uv(pos, tris)
                elif node_name == "TeethUpper":
                    uv = project_cylindrical_symmetric_uv(
                        pos, ATLAS_BOXES["TeethUpper"], occlusal_tilt=0.18
                    )
                elif node_name == "TeethLower":
                    uv = project_cylindrical_symmetric_uv(
                        pos, ATLAS_BOXES["TeethLower"], occlusal_tilt=0.18
                    )
                else:
                    uv = project_cylindrical_symmetric_uv(pos, (0.02, 0.98, 0.02, 0.98))
                attrs["TEXCOORD_0"] = _write_accessor_bytes(
                    gltf, bin_buf, uv, 5126, "VEC2"
                )
                uv_updated = True
            else:
                uv = _get_accessor_array(gltf, orig_bin, attrs["TEXCOORD_0"]).astype(np.float32)
                if uv.min() < 0.0 or uv.max() > 1.0:
                    uv = np.clip(uv, 0.0, 1.0).astype(np.float32)
                    attrs["TEXCOORD_0"] = _write_accessor_bytes(
                        gltf, bin_buf, uv, 5126, "VEC2"
                    )
                    uv_updated = True

            # 3. Compute & serialize TANGENT (VEC4 float32) when missing or UVs changed
            if uv_updated or "TANGENT" not in attrs:
                tan = compute_tangents_vec4(pos, nrm, uv, tris)
                attrs["TANGENT"] = _write_accessor_bytes(
                    gltf, bin_buf, tan, 5126, "VEC4"
                )

            mat_name = gltf["materials"][prim["material"]].get("name")
            summary[node_name] = {
                "verts": int(len(pos)),
                "tris": int(len(tris)),
                "material": mat_name,
                "uv_min": [round(float(x), 4) for x in uv.min(axis=0)],
                "uv_max": [round(float(x), 4) for x in uv.max(axis=0)],
                "has_tangent": True,
            }

    gltf["buffers"][0]["byteLength"] = len(bin_buf)
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_buf)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    json_hdr = struct.pack("<II", len(json_bytes), 0x4E4F534A)
    bin_hdr = struct.pack("<II", len(bin_buf), 0x004E4942)
    glb_path.write_bytes(header + json_hdr + json_bytes + bin_hdr + bytes(bin_buf))
    return summary


if __name__ == "__main__":
    res = patch_head_v5_glb()
    print(f"Patched {len(res)} meshes in {GLB_PATH}:")
    for k, v in sorted(res.items()):
        print(f"  {k:16s}: {v}")
