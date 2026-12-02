"""Export (and/or repair winding & normals on) kaleaon_anatomy_parts.glb.

Usage:
  blender -b --python export_glb.py          # export from .blend + verify/repair GLB
  python3 export_glb.py --repair-only        # repair shipped GLB in place without Blender
"""
import collections
import json
import struct
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PART_DIR = HERE.parent
BLEND_PATH = PART_DIR / "kaleaon_anatomy_parts.blend"
GLB_PATH = PART_DIR / "kaleaon_anatomy_parts.glb"

COMP = {
    5120: (np.int8, 1),
    5121: (np.uint8, 1),
    5122: (np.int16, 2),
    5123: (np.uint16, 2),
    5125: (np.uint32, 4),
    5126: (np.float32, 4),
}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def _quat_to_mat(q):
    x, y, z, w = q
    m = np.eye(4)
    m[0, 0] = 1 - 2 * (y * y + z * z)
    m[0, 1] = 2 * (x * y - z * w)
    m[0, 2] = 2 * (x * z + y * w)
    m[1, 0] = 2 * (x * y + z * w)
    m[1, 1] = 1 - 2 * (x * x + z * z)
    m[1, 2] = 2 * (y * z - x * w)
    m[2, 0] = 2 * (x * z - y * w)
    m[2, 1] = 2 * (y * z + x * w)
    m[2, 2] = 1 - 2 * (x * x + y * y)
    return m


def _world_matrices(gltf):
    nodes = gltf.get("nodes", [])
    world = {}

    def local(n):
        if "matrix" in n:
            return np.array(n["matrix"], dtype=np.float64).reshape(4, 4).T
        m = np.eye(4)
        rot = _quat_to_mat([float(v) for v in n.get("rotation", [0, 0, 0, 1])])
        rot[:3, :3] *= np.array(n.get("scale", [1, 1, 1]), dtype=np.float64)
        m[:3, :3] = rot[:3, :3]
        m[:3, 3] = n.get("translation", [0, 0, 0])
        return m

    def walk(idx, parent):
        if idx in world or not (0 <= idx < len(nodes)):
            return
        m = parent @ local(nodes[idx])
        world[idx] = m
        for c in nodes[idx].get("children", []):
            walk(c, m)

    scenes = gltf.get("scenes", [])
    roots = scenes[gltf.get("scene", 0)].get("nodes", []) if scenes else []
    for r in roots:
        walk(r, np.eye(4))
    for i in range(len(nodes)):
        if i not in world:
            world[i] = local(nodes[i])
    return world


def _read_acc(gltf, bin_arr, idx):
    acc = gltf["accessors"][idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    dtype, dsize = COMP[acc["componentType"]]
    ncomp = NCOMP[acc["type"]]
    count = acc["count"]
    start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    end = start + count * ncomp * dsize
    return np.frombuffer(bin_arr[start:end], dtype=dtype).reshape(count, ncomp).copy()


def _write_acc(gltf, bin_arr, idx, arr):
    acc = gltf["accessors"][idx]
    bv = gltf["bufferViews"][acc["bufferView"]]
    dtype, dsize = COMP[acc["componentType"]]
    ncomp = NCOMP[acc["type"]]
    count = acc["count"]
    raw = np.ascontiguousarray(arr.reshape(count, ncomp), dtype=dtype).tobytes()
    start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    bin_arr[start:start + len(raw)] = raw
    if "min" in acc:
        acc["min"] = arr.reshape(count, ncomp).min(axis=0).astype(float).tolist()
    if "max" in acc:
        acc["max"] = arr.reshape(count, ncomp).max(axis=0).astype(float).tolist()


def _smooth_welded_normals(pos, tris, weld_tol=1e-6):
    q = np.ascontiguousarray(np.round(pos / weld_tol).astype(np.int64))
    rv = q.view(np.dtype((np.void, q.dtype.itemsize * 3))).ravel()
    _, _, weld_id = np.unique(rv, return_index=True, return_inverse=True)
    nw = int(weld_id.max()) + 1
    fn = np.cross(pos[tris[:, 1]] - pos[tris[:, 0]], pos[tris[:, 2]] - pos[tris[:, 0]])
    wn = np.zeros((nw, 3), dtype=np.float64)
    for c in range(3):
        np.add.at(wn, weld_id[tris[:, c]], fn)
    vn = wn[weld_id]
    ln = np.linalg.norm(vn, axis=1, keepdims=True)
    return np.divide(vn, ln, out=np.zeros_like(vn), where=ln > 0).astype(np.float32)


def _orient_triangles_outward(wpos, tris, weld_tol=1e-6):
    q = np.ascontiguousarray(np.round(wpos / weld_tol).astype(np.int64))
    rv = q.view(np.dtype((np.void, q.dtype.itemsize * 3))).ravel()
    _, rep_idx, weld_id = np.unique(rv, return_index=True, return_inverse=True)
    pw = wpos[rep_idx]
    tw = weld_id[tris]

    edge_to_tris = collections.defaultdict(list)
    for ti, (a, b, c) in enumerate(tw):
        for u, v in ((a, b), (b, c), (c, a)):
            if u != v:
                edge_to_tris[(min(u, v), max(u, v))].append((ti, u < v))

    visited = [False] * len(tris)
    flip = np.zeros(len(tris), dtype=bool)
    for start in range(len(tris)):
        if visited[start]:
            continue
        comp_tris = []
        visited[start] = True
        dq = collections.deque([start])
        while dq:
            ti = dq.popleft()
            comp_tris.append(ti)
            a, b, c = tw[ti]
            for u, v in ((a, b), (b, c), (c, a)):
                if u == v:
                    continue
                dir_ti = bool(u < v) ^ bool(flip[ti])
                for tj, dir_tj_orig in edge_to_tris[(min(u, v), max(u, v))]:
                    if tj == ti or len(edge_to_tris[(min(u, v), max(u, v))]) != 2:
                        continue
                    want_flip = bool(dir_tj_orig) == dir_ti
                    if not visited[tj]:
                        visited[tj] = True
                        flip[tj] = want_flip
                        dq.append(tj)

        comp_idx = np.array(comp_tris, dtype=np.int64)
        sub = tw[comp_idx].copy()
        loc_flip = flip[comp_idx]
        sub[loc_flip] = sub[loc_flip][:, [0, 2, 1]]

        # Check whether this connected component is closed or open
        u = np.concatenate([sub[:, 0], sub[:, 1], sub[:, 2]])
        v = np.concatenate([sub[:, 1], sub[:, 2], sub[:, 0]])
        nw = len(pw)
        _, ucounts = np.unique(np.minimum(u, v) * nw + np.maximum(u, v), return_counts=True)
        is_closed = bool(np.all(ucounts == 2))

        cent = pw[np.unique(sub)].mean(axis=0)
        a3, b3, c3 = pw[sub[:, 0]] - cent, pw[sub[:, 1]] - cent, pw[sub[:, 2]] - cent
        if is_closed:
            vol6 = float(np.einsum("ij,ij->i", a3, np.cross(b3, c3)).sum())
            invert_comp = vol6 < 0.0
        else:
            fn = np.cross(b3 - a3, c3 - a3)
            fc = (a3 + b3 + c3) / 3.0
            invert_comp = float(np.einsum("ij,ij->i", fn, fc).sum()) < 0.0

        if invert_comp:
            flip[comp_idx] = ~flip[comp_idx]

    out = tris.copy()
    out[flip] = out[flip][:, [0, 2, 1]]
    return out


def repair_glb(glb_path: Path = GLB_PATH) -> None:
    data = glb_path.read_bytes()
    magic, version, _ = struct.unpack_from("<III", data, 0)
    assert magic == 0x46546C67 and version == 2
    off = 12
    gltf = None
    bin_bytes = b""
    while off + 8 <= len(data):
        clen, ctype = struct.unpack_from("<II", data, off)
        off += 8
        chunk = data[off:off + clen]
        if ctype == 0x4E4F534A:
            gltf = json.loads(chunk.decode("utf-8"))
        elif ctype == 0x004E4942:
            bin_bytes = chunk
        off += clen

    bin_arr = bytearray(bin_bytes)
    world = _world_matrices(gltf)
    mesh_mat = {}
    for ni, n in enumerate(gltf.get("nodes", [])):
        if "mesh" in n and n["mesh"] not in mesh_mat:
            mesh_mat[n["mesh"]] = world[ni]

    for mat in gltf.get("materials", []):
        mat["doubleSided"] = False

    repaired_idx_acc = {}
    for mi, mesh in enumerate(gltf.get("meshes", [])):
        wmat = mesh_mat.get(mi, np.eye(4))
        for prim in mesh.get("primitives", []):
            if prim.get("material") is None and gltf.get("materials"):
                prim["material"] = 0
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs or "indices" not in prim:
                continue
            pos = _read_acc(gltf, bin_arr, attrs["POSITION"]).astype(np.float64)
            wpos = pos @ wmat[:3, :3].T + wmat[:3, 3]
            idx_ai = prim["indices"]
            if idx_ai not in repaired_idx_acc:
                tris = _read_acc(gltf, bin_arr, idx_ai).reshape(-1, 3).astype(np.int64)
                tris_out = _orient_triangles_outward(wpos, tris)
                _write_acc(gltf, bin_arr, idx_ai, tris_out.reshape(-1, 1))
                repaired_idx_acc[idx_ai] = tris_out
            else:
                tris_out = repaired_idx_acc[idx_ai]

            basis_nrm = _smooth_welded_normals(pos, tris_out)
            if "NORMAL" in attrs:
                _write_acc(gltf, bin_arr, attrs["NORMAL"], basis_nrm)

            for tgt in prim.get("targets", []) or []:
                if "POSITION" in tgt and "NORMAL" in tgt:
                    dpos = _read_acc(gltf, bin_arr, tgt["POSITION"]).astype(np.float64)
                    mnrm = _smooth_welded_normals(pos + dpos, tris_out)
                    _write_acc(gltf, bin_arr, tgt["NORMAL"], (mnrm - basis_nrm).astype(np.float32))

    raw_json = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_blob = raw_json + b" " * (-len(raw_json) % 4)
    bin_blob = bytes(bin_arr) + b"\x00" * (-len(bin_arr) % 4)
    total = 12 + 8 + len(json_blob) + 8 + len(bin_blob)
    with glb_path.open("wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, total))
        fh.write(struct.pack("<II", len(json_blob), 0x4E4F534A))
        fh.write(json_blob)
        fh.write(struct.pack("<II", len(bin_blob), 0x004E4942))
        fh.write(bin_blob)
    print(f"GLB REPAIRED: {glb_path}")


if __name__ == "__main__":
    if "--repair-only" not in sys.argv:
        import bpy  # type: ignore

        bpy.ops.wm.open_mainfile(filepath=str(BLEND_PATH))
        keep = (
            {"KaleaonRig"}
            | {f"Part_Shaft_{n}" for n in (1, 2, 3, 4)}
            | {"Part_SacUdder"}
            | {f"Part_SacUdder_Teat_{i}" for i in (1, 2, 3, 4)}
        )
        bpy.ops.object.select_all(action="DESELECT")
        for ob in bpy.data.objects:
            ob.select_set(ob.name in keep)
        bpy.ops.export_scene.gltf(
            filepath=str(GLB_PATH),
            use_selection=True,
            export_apply=False,
            export_skins=True,
            export_morph=True,
            export_yup=True,
        )
        print("GLB EXPORTED")
    repair_glb(GLB_PATH)
