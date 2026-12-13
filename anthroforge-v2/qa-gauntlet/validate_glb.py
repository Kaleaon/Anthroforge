#!/usr/bin/env python3
"""
AnthroForge GLB QA harness — zero-install (stdlib struct/json + numpy).

Validates one GLB (or a directory of them) against the checks AnthroForge's
export gate cares about:

  * parses cleanly (GLB header/chunks, JSON, accessor bounds)
  * skin present: JOINTS_0 + WEIGHTS_0 on skinned primitives, joints list,
    inverse bind matrices
  * joint contract: joint names/count vs the AnthroForge 36-bone rig
  * morph targets: present / total count / max per primitive
  * geometry totals: meshes, primitives, vertices, triangles
  * textures: embedded (bufferView / data-URI) vs external (file URI)
  * degenerate triangles (zero-area), NaN/Inf vertices
  * scale sanity: world-space bounding box (node transforms applied);
    flag max extent < 0.1 m or > 10 m

Usage:
  validate_glb.py FILE.glb [--out DIR]
  validate_glb.py DIR [--out DIR] [--max N]

Writes <name>.qa.json per file into --out (default ./results) and prints a
one-line human summary per file. Exit code 0 unless a file fails to parse.
"""

import argparse
import json
import os
import struct
import sys

import numpy as np

# ---------------------------------------------------------------- contract
# The AnthroForge 36-bone rig, verbatim from anthroforge_3d_pro_v2.html
# (BONE_HIERARCHY). Order matters for the app; the check compares as a set
# and also reports extras.
CONTRACT_BONES = [
    "Root", "Pelvis", "Spine1", "Chest", "Neck", "Head", "Jaw",
    "Ear_L", "Ear_R",
    "Shoulder_L", "Elbow_L", "Wrist_L",
    "Shoulder_R", "Elbow_R", "Wrist_R",
    "Hip_L", "Knee_L", "Ankle_L", "Foot_L",
    "Hip_R", "Knee_R", "Ankle_R", "Foot_R",
    "Wing_L1", "Wing_L2", "Wing_R1", "Wing_R2",
    "Tail_1", "Tail_2", "Tail_3",
    "GenBase", "GenScrot", "Gen01", "Gen02", "Gen03", "Gen04",
]
assert len(CONTRACT_BONES) == 36

VALID_ROLES = ("avatar", "part", "import")
DEGEN_FAIL_RATIO = 0.001  # > 0.1% degenerate triangles = fail; <= 0.1% = warn

# Recognised socket anchor & module bone prefixes for modular parts (PARTS_STANDARD.md).
PART_BONE_PREFIXES = (
    "Root", "Pelvis", "Spine", "Chest", "Neck", "Head", "Jaw",
    "Ear", "Horn", "Antler", "Snout", "Muzzle", "Tongue", "Eye",
    "Shoulder", "Arm", "Elbow", "Forearm", "Wrist", "Hand",
    "Thumb", "Index", "Middle", "Ring", "Pinky",
    "Hip", "Thigh", "Knee", "Shin", "Ankle", "Hock", "Metatarsus",
    "Foot", "Toe", "Dewclaw", "Claw",
    "Wing", "Tail", "Shaft", "Sac", "Teat", "Gen", "Sheath", "Pouch",
    "Udder", "Breast", "Fin", "Tentacle", "Crest", "Mane", "CC_Base_",
)

# ---------------------------------------------------------------- glTF maps
COMP = {  # componentType -> (numpy dtype, size bytes)
    5120: (np.int8, 1), 5121: (np.uint8, 1),
    5122: (np.int16, 2), 5123: (np.uint16, 2),
    5125: (np.uint32, 4), 5126: (np.float32, 4),
}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4,
         "MAT2": 4, "MAT3": 9, "MAT4": 16}


class GLBError(Exception):
    pass


def parse_glb(path):
    """Return (gltf_json_dict, bin_bytes). Raises GLBError on bad structure."""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 20:
        raise GLBError("file too small for GLB header")
    magic, version, length = struct.unpack_from("<III", data, 0)
    if magic != 0x46546C67:  # 'glTF'
        raise GLBError("bad magic (not a GLB)")
    if version != 2:
        raise GLBError(f"unsupported GLB version {version}")
    if length != len(data):
        # Tolerate trailing padding but note it.
        pass
    off = 12
    gltf = None
    binbuf = b""
    while off + 8 <= len(data):
        clen, ctype = struct.unpack_from("<II", data, off)
        off += 8
        chunk = data[off:off + clen]
        if len(chunk) < clen:
            raise GLBError("chunk overruns file")
        if ctype == 0x4E4F534A:  # JSON
            try:
                gltf = json.loads(chunk.decode("utf-8"))
            except Exception as e:
                raise GLBError(f"JSON chunk undecodable: {e}")
        elif ctype == 0x004E4942:  # BIN\0
            binbuf = chunk
        off += clen
    if gltf is None:
        raise GLBError("no JSON chunk")
    return gltf, binbuf


def read_accessor(gltf, binbuf, idx):
    """Read an accessor into a numpy array shaped (count, ncomp)."""
    acc = gltf["accessors"][idx]
    if "sparse" in acc:
        raise GLBError(f"accessor {idx}: sparse accessors unsupported")
    bv_idx = acc.get("bufferView")
    if bv_idx is None:
        # Draco-compressed or all-zeros accessor.
        raise GLBError(f"accessor {idx}: no bufferView (draco?)")
    bv = gltf["bufferViews"][bv_idx]
    if bv.get("buffer", 0) != 0:
        raise GLBError(f"accessor {idx}: external buffer (not a self-contained GLB)")
    dtype, dsize = COMP[acc["componentType"]]
    ncomp = NCOMP[acc["type"]]
    count = acc["count"]
    start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = bv.get("byteStride")
    elem = dsize * ncomp
    if stride is None or stride == elem:
        end = start + elem * count
        if end > len(binbuf):
            raise GLBError(f"accessor {idx}: overruns BIN chunk")
        arr = np.frombuffer(binbuf, dtype=dtype, count=count * ncomp,
                            offset=start)
    else:
        # Interleaved: gather element by element via strided view.
        need = start + stride * (count - 1) + elem
        if need > len(binbuf):
            raise GLBError(f"accessor {idx}: overruns BIN chunk (strided)")
        base = np.frombuffer(binbuf, dtype=np.uint8,
                             count=stride * count, offset=start)
        arr = np.lib.stride_tricks.as_strided(
            base, shape=(count, stride), strides=(stride, 1))
        arr = arr[:, :elem].copy().view(dtype).reshape(count * ncomp)
    arr = arr.reshape(count, ncomp)
    if acc.get("normalized"):
        info = np.iinfo(dtype) if np.issubdtype(dtype, np.integer) else None
        if info is not None:
            arr = arr.astype(np.float32) / float(info.max)
    return arr


# ------------------------------------------------------------ node matrices
def quat_to_mat(q):
    x, y, z, w = q
    m = np.eye(4)
    m[0, 0] = 1 - 2 * (y * y + z * z); m[0, 1] = 2 * (x * y - z * w); m[0, 2] = 2 * (x * z + y * w)
    m[1, 0] = 2 * (x * y + z * w);     m[1, 1] = 1 - 2 * (x * x + z * z); m[1, 2] = 2 * (y * z - x * w)
    m[2, 0] = 2 * (x * z - y * w);     m[2, 1] = 2 * (y * z + x * w);     m[2, 2] = 1 - 2 * (x * x + y * y)
    return m


def node_local_matrix(node):
    if "matrix" in node:
        return np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T
    m = np.eye(4)
    t = node.get("translation", [0, 0, 0])
    r = node.get("rotation", [0, 0, 0, 1])
    s = node.get("scale", [1, 1, 1])
    rot = quat_to_mat([float(v) for v in r])
    rot[:3, :3] *= np.array(s, dtype=np.float64)
    m[:3, :3] = rot[:3, :3]
    m[:3, 3] = t
    return m


def world_matrices(gltf):
    """node index -> 4x4 world matrix, via scene roots + children walk."""
    nodes = gltf.get("nodes", [])
    world = {}

    def walk(idx, parent):
        if idx in world or not (0 <= idx < len(nodes)):
            return
        m = parent @ node_local_matrix(nodes[idx])
        world[idx] = m
        for c in nodes[idx].get("children", []):
            walk(c, m)

    scenes = gltf.get("scenes", [])
    roots = []
    if scenes:
        sc_idx = gltf.get("scene", 0)
        if 0 <= sc_idx < len(scenes):
            roots = scenes[sc_idx].get("nodes", [])
    for r in roots:
        walk(r, np.eye(4))
    # Any node unreachable from the scene still gets its local matrix.
    for i in range(len(nodes)):
        if i not in world:
            world[i] = node_local_matrix(nodes[i])
    return world


def scene_mesh_instances(gltf, world=None):
    """Return mesh_index -> list of (node_index, 4x4 world matrix) for EVERY
    scene node referencing each mesh (falls back to unreachable nodes or
    identity when unreferenced)."""
    if world is None:
        world = world_matrices(gltf)
    nodes = gltf.get("nodes", [])
    scenes = gltf.get("scenes", [])
    reachable = set()
    if scenes:
        sc_idx = gltf.get("scene", 0)
        if 0 <= sc_idx < len(scenes):
            stack = list(scenes[sc_idx].get("nodes", []))
            while stack:
                ni = stack.pop()
                if ni in reachable or not (0 <= ni < len(nodes)):
                    continue
                reachable.add(ni)
                stack.extend(nodes[ni].get("children", []))
    by_mesh = {mi: [] for mi in range(len(gltf.get("meshes", [])))}
    for ni, n in enumerate(nodes):
        mi = n.get("mesh")
        if mi is not None and mi in by_mesh:
            if not reachable or ni in reachable:
                by_mesh[mi].append((ni, world.get(ni, np.eye(4))))
    for ni, n in enumerate(nodes):
        mi = n.get("mesh")
        if mi is not None and mi in by_mesh and not by_mesh[mi]:
            by_mesh[mi].append((ni, world.get(ni, np.eye(4))))
    for mi in by_mesh:
        if not by_mesh[mi]:
            by_mesh[mi].append((None, np.eye(4)))
    return by_mesh


_MAX_WELD_SPAN_PRODUCT = 1 << 62
_MAX_EDGE_KEY_BITS = 63


def analyze_primitive_components(wpos, tris, weld_tol=1e-6, vol_eps=1e-12):
    """Split a triangle primitive into position-welded, edge-connected
    components and compute per-component manifoldness and centroid-shifted
    signed world volume.

    Welding by spatial position (1e-6 m) joins UV/normal seam splits and
    flat-shaded quads into true geometric shells, while splitting combined
    body + open-helper primitives so a closed inside-out shell cannot hide
    behind open helper cards in the same primitive.
    """
    empty = {
        "components": 0,
        "closed_components": 0,
        "negative_volume_components": 0,
        "boundary_edges": 0,
        "nonmanifold_edges": 0,
        "winding_conflicts": 0,
        "signed_volume_m3": 0.0,
    }
    if len(wpos) == 0 or len(tris) == 0 or not np.isfinite(wpos).all():
        return empty

    q = np.round(wpos / weld_tol).astype(np.int64)
    q0 = q.min(axis=0)
    q1 = q.max(axis=0)
    span_x = int(q1[0]) - int(q0[0]) + 1
    span_y = int(q1[1]) - int(q0[1]) + 1
    span_z = int(q1[2]) - int(q0[2]) + 1
    if span_x * span_y * span_z < _MAX_WELD_SPAN_PRODUCT:
        sy = np.int64(span_y)
        sz = np.int64(span_z)
        qkey = ((q[:, 0] - q0[0]) * sy + (q[:, 1] - q0[1])) * sz + (q[:, 2] - q0[2])
        order = np.argsort(qkey, kind="mergesort")
        skey = qkey[order]
        is_first = np.empty(len(skey), dtype=np.bool_)
        is_first[0] = True
        is_first[1:] = skey[1:] != skey[:-1]
        rep_idx = order[is_first]
        weld_id = np.empty(len(skey), dtype=np.int64)
        weld_id[order] = np.cumsum(is_first, dtype=np.int64) - 1
    else:
        q = np.ascontiguousarray(q)
        row_view = q.view(np.dtype((np.void, q.dtype.itemsize * 3))).ravel()
        _, rep_idx, weld_id = np.unique(row_view, return_index=True, return_inverse=True)
    pw = wpos[rep_idx]
    nw = len(pw)

    tw = weld_id[tris]
    nondeg = (tw[:, 0] != tw[:, 1]) & (tw[:, 1] != tw[:, 2]) & (tw[:, 2] != tw[:, 0])
    tw = tw[nondeg]
    if len(tw) == 0:
        return empty

    # Shiloach-Vishkin parallel connected components on welded vertices (O(log N) passes)
    parent = np.arange(nw, dtype=np.int64)
    u = np.concatenate([tw[:, 0], tw[:, 1], tw[:, 2]])
    v = np.concatenate([tw[:, 1], tw[:, 2], tw[:, 0]])
    au = u
    av = v
    for _ in range(nw.bit_length() + 4):
        ru = parent[au]
        rv = parent[av]
        diff = ru != rv
        if not np.any(diff):
            break
        ru = ru[diff]
        rv = rv[diff]
        au = ru
        av = rv
        hi = np.maximum(ru, rv)
        lo = np.minimum(ru, rv)
        np.minimum.at(parent, hi, lo)
        while True:
            nxt = parent[parent]
            if np.array_equal(nxt, parent):
                break
            parent = nxt

    tri_roots = parent[tw[:, 0]]
    used = np.zeros(nw, dtype=np.bool_)
    used[tri_roots] = True
    n_comp = int(used.sum())
    root_to_comp = np.full(nw, -1, dtype=np.int64)
    root_to_comp[used] = np.arange(n_comp, dtype=np.int64)
    vert_comp = root_to_comp[parent]
    comp_id = vert_comp[tw[:, 0]]
    tri_counts = np.bincount(comp_id, minlength=n_comp)

    shift = nw.bit_length()
    if 2 * shift + 1 < _MAX_EDGE_KEY_BITS:
        lo_e = np.minimum(u, v)
        hi_e = np.maximum(u, v)
        ekey = (((lo_e << shift) | hi_e) << 1) | (u > v).astype(np.int64)
        ekey.sort()

        same_prev = ekey[1:] == ekey[:-1]
        winding_conflicts = int(same_prev[0]) + int(
            np.count_nonzero(same_prev[1:] & ~same_prev[:-1])
        )

        ukey = ekey >> 1
        change = np.flatnonzero(ukey[1:] != ukey[:-1]) + 1
        starts = np.empty(len(change) + 1, dtype=np.int64)
        starts[0] = 0
        starts[1:] = change
        ucounts = np.empty(len(starts), dtype=np.int64)
        ucounts[:-1] = starts[1:] - starts[:-1]
        ucounts[-1] = len(ukey) - starts[-1]

        bnd_idx = np.flatnonzero(ucounts == 1)
        if len(bnd_idx):
            comp_bnd = np.bincount(
                vert_comp[ukey[starts[bnd_idx]] >> shift], minlength=n_comp
            )
        else:
            comp_bnd = np.zeros(n_comp, dtype=np.int64)

        nm_idx = np.flatnonzero(ucounts > 2)
        if len(nm_idx):
            comp_nm = np.bincount(
                vert_comp[ukey[starts[nm_idx]] >> shift], minlength=n_comp
            )
        else:
            comp_nm = np.zeros(n_comp, dtype=np.int64)
    else:
        e_comp = vert_comp[u]
        upairs = np.ascontiguousarray(
            np.column_stack([np.minimum(u, v), np.maximum(u, v)])
        )
        uview = upairs.view(np.dtype((np.void, upairs.dtype.itemsize * 2))).ravel()
        _, u_first, ucounts = np.unique(uview, return_index=True, return_counts=True)
        u_comp = e_comp[u_first]
        comp_bnd = np.bincount(u_comp, weights=(ucounts == 1), minlength=n_comp)
        comp_nm = np.bincount(u_comp, weights=(ucounts > 2), minlength=n_comp)

        dpairs = np.ascontiguousarray(np.column_stack([u, v]))
        dview = dpairs.view(np.dtype((np.void, dpairs.dtype.itemsize * 2))).ravel()
        _, dcounts = np.unique(dview, return_counts=True)
        winding_conflicts = int((dcounts >= 2).sum())

    closed = (tri_counts >= 4) & (comp_bnd == 0) & (comp_nm == 0)
    n_closed = int(closed.sum())
    neg_closed_count = 0
    closed_vol_sum = 0.0
    if n_closed > 0:
        # Centroid-shifted signed volume only for closed components (avoids float cancellation)
        if n_closed == n_comp:
            ctw = tw
            c_comp = comp_id
        else:
            tri_closed = closed[comp_id]
            ctw = tw[tri_closed]
            c_comp = comp_id[tri_closed]

        p0 = pw[ctw[:, 0]]
        denom = np.maximum(tri_counts, 1)
        cx = np.bincount(c_comp, weights=p0[:, 0], minlength=n_comp) / denom
        cy = np.bincount(c_comp, weights=p0[:, 1], minlength=n_comp) / denom
        cz = np.bincount(c_comp, weights=p0[:, 2], minlength=n_comp) / denom

        c0x = cx[c_comp]
        c0y = cy[c_comp]
        c0z = cz[c_comp]

        ax = p0[:, 0] - c0x
        ay = p0[:, 1] - c0y
        az = p0[:, 2] - c0z
        p1 = pw[ctw[:, 1]]
        bx = p1[:, 0] - c0x
        by = p1[:, 1] - c0y
        bz = p1[:, 2] - c0z
        p2 = pw[ctw[:, 2]]
        cx_ = p2[:, 0] - c0x
        cy_ = p2[:, 1] - c0y
        cz_ = p2[:, 2] - c0z

        tri_vol6 = (
            ax * (by * cz_ - bz * cy_)
            + ay * (bz * cx_ - bx * cz_)
            + az * (bx * cy_ - by * cx_)
        )
        comp_vol = np.bincount(c_comp, weights=tri_vol6, minlength=n_comp) / 6.0
        neg_closed_count = int((closed & (comp_vol < -vol_eps)).sum())
        closed_vol_sum = float(comp_vol[closed].sum())

    return {
        "components": n_comp,
        "closed_components": n_closed,
        "negative_volume_components": neg_closed_count,
        "boundary_edges": int(comp_bnd.sum()),
        "nonmanifold_edges": int(comp_nm.sum()),
        "winding_conflicts": int(winding_conflicts),
        "signed_volume_m3": closed_vol_sum,
    }


def _is_recognized_part_bone(name):
    if not name:
        return False
    if name in CONTRACT_BONES:
        return True
    return any(name.startswith(pref) for pref in PART_BONE_PREFIXES)


def _unit_face_normals(pos, tris):
    """Compute unit face normals for triangles ``tris`` over ``pos``."""
    v0 = pos[tris[:, 0]]
    cross = np.cross(pos[tris[:, 1]] - v0, pos[tris[:, 2]] - v0)
    lengths = np.sqrt(np.einsum("ij,ij->i", cross, cross))[:, None]
    return np.divide(cross, lengths, out=np.zeros_like(cross), where=lengths > 0)


def _load_reference_normals(reference):
    """Load reference unit face normals from a numpy array, ``.npz`` base
    package, or ``.glb``/``.vrm`` file."""
    if isinstance(reference, np.ndarray):
        arr = np.asarray(reference, dtype=np.float64)
        if arr.ndim != 2 or arr.shape[1] != 3:
            raise GLBError(f"reference normals must have shape (M, 3), got {arr.shape}")
        lengths = np.sqrt(np.einsum("ij,ij->i", arr, arr))[:, None]
        return np.divide(arr, lengths, out=np.zeros_like(arr), where=lengths > 0)

    ref_path = os.fspath(reference)
    if ref_path.lower().endswith(".npz"):
        with np.load(ref_path) as data:
            pos = data["positions"].astype(np.float64)
            tris = data["triangles"].astype(np.int64)
        # Frame-1 [x, depth, height] -> glTF [x, height(+Y), depth(+Z)]
        pos_gltf = pos[:, [0, 2, 1]]
        return _unit_face_normals(pos_gltf, tris)

    ref_gltf, ref_bin = parse_glb(ref_path)
    ref_world = world_matrices(ref_gltf)
    ref_insts = scene_mesh_instances(ref_gltf, ref_world)
    ref_meshes = ref_gltf.get("meshes", [])
    # Prefer mesh named "body" if present, else first mesh with triangles.
    ordered = sorted(
        enumerate(ref_meshes),
        key=lambda item: (0 if item[1].get("name") == "body" else 1, item[0]),
    )
    for mi, mesh in ordered:
        mat = ref_insts.get(mi, [(None, np.eye(4))])[0][1]
        for prim in mesh.get("primitives", []):
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs or prim.get("mode", 4) != 4:
                continue
            pos = read_accessor(ref_gltf, ref_bin, attrs["POSITION"]).astype(np.float64)
            wp = pos @ mat[:3, :3].T + mat[:3, 3]
            if "indices" in prim:
                idx = read_accessor(ref_gltf, ref_bin, prim["indices"]).reshape(-1).astype(np.int64)
                n_tri = len(idx) // 3
                tris = idx[:n_tri * 3].reshape(-1, 3)
            else:
                n_tri = len(pos) // 3
                tris = np.arange(n_tri * 3, dtype=np.int64).reshape(-1, 3)
            if len(tris):
                return _unit_face_normals(wp, tris)
    raise GLBError(f"reference file {ref_path!r} contains no triangle mesh")


# ------------------------------------------------------------------ checks
def validate(path, role="avatar", reference=None):
    if role not in VALID_ROLES:
        raise ValueError(f"unknown QA role {role!r}; expected one of {VALID_ROLES}")
    rep = {
        "file": os.path.basename(path),
        "path": os.path.abspath(path),
        "role": role,
        "size_bytes": os.path.getsize(path),
        "parses": False,
        "blocked": True,
        "error": None,
    }
    try:
        gltf, binbuf = parse_glb(path)
    except GLBError as e:
        rep["error"] = str(e)
        return rep
    except Exception as e:  # unreadable file etc.
        rep["error"] = f"{type(e).__name__}: {e}"
        return rep
    rep["parses"] = True
    rep["generator"] = gltf.get("asset", {}).get("generator")
    rep["extensions_used"] = gltf.get("extensionsUsed", [])

    nodes = gltf.get("nodes", [])
    node_names = [n.get("name") for n in nodes]
    meshes = gltf.get("meshes", [])
    skins = gltf.get("skins", [])

    # ---- geometry totals, degenerate tris, NaN, world bbox, component winding
    total_verts = 0
    total_tris = 0
    degen = 0
    nan_verts = 0
    prim_count = 0
    morph_total = 0
    morph_max = 0
    prims_with_joints = 0
    prims_with_weights = 0
    prims_with_uvs = 0
    prims_with_tangents = 0
    prims_with_materials = 0
    nan_uvs = 0
    udim_prims = 0
    textured_prims_missing_uvs = 0
    invalid_tangents = 0
    anisotropy_missing_tangents = []
    invalid_material_refs = 0
    bbox_min = np.array([np.inf] * 3)
    bbox_max = np.array([-np.inf] * 3)
    draco = "KHR_draco_mesh_compression" in rep["extensions_used"]
    accessor_errors = []
    gltf_materials = gltf.get("materials", [])

    def _mat_uses_textures(mat_dict):
        pbr = mat_dict.get("pbrMetallicRoughness") or {}
        if any(k in pbr for k in ("baseColorTexture", "metallicRoughnessTexture")):
            return True
        if any(k in mat_dict for k in ("normalTexture", "occlusionTexture", "emissiveTexture")):
            return True
        for ext_val in (mat_dict.get("extensions") or {}).values():
            if isinstance(ext_val, dict) and any(k.endswith("Texture") for k in ext_val):
                return True
        return False

    components_total = 0
    closed_components = 0
    neg_vol_components = 0
    signed_volume_m3 = 0.0
    winding_conflicts = 0
    normal_checked = 0
    normal_inverted = 0
    ref_normals = None
    ref_checked = 0
    ref_flipped = 0
    ref_min_dot = None
    if reference is not None:
        try:
            ref_normals = _load_reference_normals(reference)
        except Exception as e:
            accessor_errors.append(f"reference normal load failed: {e}")

    world = world_matrices(gltf)
    mesh_instances = scene_mesh_instances(gltf, world)
    total_instances = sum(len(v) for v in mesh_instances.values())

    for mi, mesh in enumerate(meshes):
        instances = mesh_instances.get(mi, [(None, np.eye(4))])
        mname = mesh.get("name", f"mesh_{mi}")
        for pi, prim in enumerate(mesh.get("primitives", [])):
            prim_count += 1
            attrs = prim.get("attributes", {})
            targets = prim.get("targets", [])
            morph_total += len(targets)
            morph_max = max(morph_max, len(targets))
            if "JOINTS_0" in attrs:
                prims_with_joints += 1
            if "WEIGHTS_0" in attrs:
                prims_with_weights += 1

            mat_idx = prim.get("material")
            mat_dict = None
            if mat_idx is not None:
                if isinstance(mat_idx, int) and 0 <= mat_idx < len(gltf_materials):
                    prims_with_materials += 1
                    mat_dict = gltf_materials[mat_idx]
                else:
                    invalid_material_refs += 1

            has_uv = "TEXCOORD_0" in attrs
            if has_uv:
                prims_with_uvs += 1
                try:
                    uv_arr = read_accessor(gltf, binbuf, attrs["TEXCOORD_0"]).astype(np.float64)
                    if uv_arr.ndim != 2 or uv_arr.shape[1] != 2:
                        accessor_errors.append(f"{mname}[{pi}]: TEXCOORD_0 not VEC2")
                    else:
                        uv_finite = np.isfinite(uv_arr).all(axis=1)
                        nan_uvs += int((~uv_finite).sum())
                        if len(uv_arr) and np.all(uv_finite):
                            if uv_arr.min() < -1e-4 or uv_arr.max() > 1.0001:
                                udim_prims += 1
                except GLBError as e:
                    accessor_errors.append(str(e))
            elif mat_dict is not None and _mat_uses_textures(mat_dict):
                textured_prims_missing_uvs += 1

            has_tan = "TANGENT" in attrs
            if has_tan:
                prims_with_tangents += 1
                try:
                    tan_arr = read_accessor(gltf, binbuf, attrs["TANGENT"]).astype(np.float64)
                    if tan_arr.ndim != 2 or tan_arr.shape[1] != 4:
                        invalid_tangents += max(1, len(tan_arr))
                    elif len(tan_arr):
                        tan_finite = np.isfinite(tan_arr).all(axis=1)
                        t_norm = np.linalg.norm(tan_arr[:, :3], axis=1)
                        w_ok = np.abs(np.abs(tan_arr[:, 3]) - 1.0) <= 0.02
                        xyz_ok = np.abs(t_norm - 1.0) <= 0.02
                        bad_t = (~tan_finite) | (~w_ok) | (~xyz_ok)
                        invalid_tangents += int(bad_t.sum())
                except GLBError as e:
                    accessor_errors.append(str(e))
                    invalid_tangents += 1

            if mat_dict is not None:
                exts = mat_dict.get("extensions") or {}
                if "KHR_materials_anisotropy" in exts:
                    has_normal_tex = "normalTexture" in mat_dict
                    if not has_tan and not has_normal_tex:
                        anisotropy_missing_tangents.append(
                            f"{mname}[{pi}] ({mat_dict.get('name', f'mat_{mat_idx}')})"
                        )

            if "POSITION" not in attrs:
                continue
            try:
                pos = read_accessor(gltf, binbuf, attrs["POSITION"]).astype(np.float64)
            except GLBError as e:
                accessor_errors.append(str(e))
                continue
            total_verts += len(pos)
            finite = np.isfinite(pos).all(axis=1)
            nan_verts += int((~finite).sum())
            if len(pos) and finite.any():
                fpos = pos[finite]
                for _ni, mat in instances:
                    wp = fpos @ mat[:3, :3].T + mat[:3, 3]
                    bbox_min = np.minimum(bbox_min, wp.min(axis=0))
                    bbox_max = np.maximum(bbox_max, wp.max(axis=0))

            # triangles (mode 4 = TRIANGLES default)
            mode = prim.get("mode", 4)
            if mode != 4:
                continue
            tris = None
            if "indices" in prim:
                try:
                    idx = read_accessor(gltf, binbuf, prim["indices"]).reshape(-1).astype(np.int64)
                except GLBError as e:
                    accessor_errors.append(str(e))
                    continue
                n_tri = len(idx) // 3
                total_tris += n_tri
                if n_tri:
                    tris = idx[:n_tri * 3].reshape(-1, 3)
                    if tris.min() < 0 or tris.max() >= len(pos):
                        accessor_errors.append("triangle index out of range")
                        continue
            else:
                n_tri = len(pos) // 3
                total_tris += n_tri
                if n_tri:
                    tris = np.arange(n_tri * 3, dtype=np.int64).reshape(-1, 3)

            if tris is not None and len(tris):
                a, b, c = pos[tris[:, 0]], pos[tris[:, 1]], pos[tris[:, 2]]
                cross = np.cross(b - a, c - a)
                area2 = np.einsum("ij,ij->i", cross, cross)
                degen += int((~np.isfinite(area2) | (area2 <= 1e-24)).sum())

                # Local vertex-normal vs face-normal check
                if "NORMAL" in attrs:
                    try:
                        nrm = read_accessor(gltf, binbuf, attrs["NORMAL"]).astype(np.float64)
                        step = max(1, len(tris) // 20000)
                        ts = tris[::step]
                        fn = np.cross(pos[ts[:, 1]] - pos[ts[:, 0]],
                                      pos[ts[:, 2]] - pos[ts[:, 0]])
                        vn = nrm[ts].mean(axis=1)
                        ok = (np.linalg.norm(fn, axis=1) > 0) & (np.linalg.norm(vn, axis=1) > 0)
                        if ok.any():
                            dots = np.einsum("ij,ij->i", fn[ok], vn[ok])
                            normal_checked += int(ok.sum())
                            normal_inverted += int((dots < 0).sum())
                    except GLBError as e:
                        accessor_errors.append(str(e))

                # Evaluate connected welded components under EVERY scene node transform
                if finite.all():
                    for _ni, mat in instances:
                        wp = pos @ mat[:3, :3].T + mat[:3, 3]
                        cs = analyze_primitive_components(wp, tris)
                        components_total += cs["components"]
                        closed_components += cs["closed_components"]
                        neg_vol_components += cs["negative_volume_components"]
                        signed_volume_m3 += cs["signed_volume_m3"]
                        winding_conflicts += cs["winding_conflicts"]
                        if (
                            ref_normals is not None
                            and ref_checked == 0
                            and len(tris) == len(ref_normals)
                        ):
                            cur_n = _unit_face_normals(wp, tris)
                            ref_valid = np.einsum("ij,ij->i", ref_normals, ref_normals) > 0.0
                            if ref_valid.any():
                                rdots = np.einsum("ij,ij->i", ref_normals[ref_valid], cur_n[ref_valid])
                                ref_checked = int(ref_valid.sum())
                                ref_flipped = int((rdots < 0.0).sum())
                                ref_min_dot = float(rdots.min())

    degen_ratio = (degen / total_tris) if total_tris > 0 else 0.0
    inv_nrm_frac = (normal_inverted / normal_checked) if normal_checked > 0 else 0.0

    rep["meshes"] = len(meshes)
    rep["mesh_instances"] = int(total_instances)
    rep["primitives"] = prim_count
    rep["vertices"] = int(total_verts)
    rep["triangles"] = int(total_tris)
    rep["degenerate_triangles"] = int(degen)
    rep["degenerate_triangle_ratio"] = round(float(degen_ratio), 6)
    rep["nan_vertices"] = int(nan_verts)
    rep["components"] = int(components_total)
    rep["closed_components"] = int(closed_components)
    rep["negative_volume_components"] = int(neg_vol_components)
    rep["signed_volume_m3"] = round(float(signed_volume_m3), 6)
    rep["winding_conflicts"] = int(winding_conflicts)
    rep["inverted_normal_fraction"] = round(float(inv_nrm_frac), 4)
    if reference is not None:
        rep["reference_checked_faces"] = int(ref_checked)
        rep["reference_flipped_faces"] = int(ref_flipped)
        rep["reference_min_normal_dot"] = (
            round(float(ref_min_dot), 6) if ref_min_dot is not None else None
        )
    rep["morph_targets_total"] = int(morph_total)
    rep["morph_targets_max_per_primitive"] = int(morph_max)
    if accessor_errors:
        rep["accessor_errors"] = accessor_errors[:5]
    if draco:
        rep["draco"] = True

    min_extent = 0.005 if role == "part" else 0.1
    if np.isfinite(bbox_min).all():
        dims = (bbox_max - bbox_min).tolist()
        rep["bbox_min"] = [round(v, 4) for v in bbox_min.tolist()]
        rep["bbox_max"] = [round(v, 4) for v in bbox_max.tolist()]
        rep["bbox_dims_m"] = [round(v, 4) for v in dims]
        rep["max_extent_m"] = round(float(max(dims)), 4)
        rep["up_axis"] = ("X", "Y", "Z")[int(np.argmax(dims))]
        rep["upright_y"] = bool(dims[1] >= dims[2])
        rep["scale_flag"] = ("too_small" if max(dims) < min_extent else
                             "too_large" if max(dims) > 10 else None)
    else:
        rep["bbox_dims_m"] = None
        rep["max_extent_m"] = None
        rep["up_axis"] = None
        rep["upright_y"] = None
        rep["scale_flag"] = "no_geometry"

    # ---- textures
    images = gltf.get("images", [])
    emb = ext = 0
    for im in images:
        if "bufferView" in im:
            emb += 1
        elif str(im.get("uri", "")).startswith("data:"):
            emb += 1
        else:
            ext += 1
    rep["textures"] = {"total": len(images), "embedded": emb, "external": ext}
    rep["materials"] = len(gltf_materials)
    rep["uvs"] = {
        "primitives_with_uvs": int(prims_with_uvs),
        "nan_uvs": int(nan_uvs),
        "udim_primitives": int(udim_prims),
        "textured_primitives_missing_uvs": int(textured_prims_missing_uvs),
    }
    rep["tangents"] = {
        "primitives_with_tangents": int(prims_with_tangents),
        "invalid_tangents": int(invalid_tangents),
    }
    rep["material_details"] = {
        "count": len(gltf_materials),
        "primitives_with_materials": int(prims_with_materials),
        "invalid_material_refs": int(invalid_material_refs),
        "anisotropy_missing_tangents": anisotropy_missing_tangents,
    }
    rep["animations"] = len(gltf.get("animations", []))

    # ---- skin + contract
    skin_rep = {"present": bool(skins), "count": len(skins)}
    best = None  # skin with the most contract matches
    for si, sk in enumerate(skins):
        joints = sk.get("joints", [])
        jnames = [node_names[j] if j < len(node_names) else None for j in joints]
        part_rec = [n for n in jnames if _is_recognized_part_bone(n)]
        entry = {
            "index": si,
            "joint_count": len(joints),
            "joint_names": jnames,
            "has_inverse_bind_matrices": "inverseBindMatrices" in sk,
        }
        matches = [n for n in CONTRACT_BONES if n in jnames]
        entry["contract_matched"] = len(matches)
        entry["contract_missing"] = [n for n in CONTRACT_BONES if n not in jnames]
        entry["contract_extra"] = [n for n in jnames if n not in CONTRACT_BONES]
        entry["part_recognized_joints"] = len(part_rec)
        if best is None or (len(matches), len(part_rec)) > (
            best["contract_matched"], best["part_recognized_joints"]
        ):
            best = entry
    if best is not None:
        skin_rep.update(best)
        skin_rep["contract_full_match"] = (
            best["contract_matched"] == 36 and best["joint_count"] == 36)
    rep["skin"] = skin_rep
    rep["primitives_with_joints"] = prims_with_joints
    rep["primitives_with_weights"] = prims_with_weights

    # ---- status classification
    st = {}
    st["parse"] = "ok" if rep["parses"] else "fail"
    if not skins:
        st["skin"] = "n/a" if role == "part" else "warn"
    elif not skin_rep.get("has_inverse_bind_matrices"):
        st["skin"] = "fail"
    elif prims_with_joints == 0 or prims_with_weights == 0:
        st["skin"] = "fail"  # skin declared but geometry carries no weights
    else:
        st["skin"] = "ok"

    if not skins:
        st["contract"] = "n/a"
    elif role == "part":
        if skin_rep.get("joint_count", 0) == 0:
            st["contract"] = "fail"
        elif skin_rep.get("part_recognized_joints", 0) > 0:
            st["contract"] = "ok"
        else:
            st["contract"] = "warn"
    elif role == "import":
        st["contract"] = "ok" if skin_rep.get("contract_full_match") else "warn"
    else:  # avatar
        if skin_rep.get("contract_full_match"):
            st["contract"] = "ok"
        elif skin_rep.get("contract_matched", 0) >= 30:
            st["contract"] = "warn"
        else:
            st["contract"] = "fail"

    st["morphs"] = "ok" if morph_total > 0 else "warn"
    st["textures"] = "fail" if ext > 0 else "ok"
    if (
        nan_uvs > 0
        or udim_prims > 0
        or textured_prims_missing_uvs > 0
        or (0 < prims_with_uvs < prim_count)
    ):
        st["uvs"] = "fail"
    elif prim_count > 0 and prims_with_uvs == prim_count:
        st["uvs"] = "ok"
    else:
        st["uvs"] = "warn"

    if invalid_tangents > 0:
        st["tangents"] = "fail"
    elif prim_count > 0 and prims_with_tangents == prim_count:
        st["tangents"] = "ok"
    else:
        st["tangents"] = "warn"

    if invalid_material_refs > 0 or len(anisotropy_missing_tangents) > 0:
        st["materials"] = "fail"
    elif len(gltf_materials) > 0 and prims_with_materials == prim_count:
        st["materials"] = "ok"
    else:
        st["materials"] = "warn"

    if nan_verts > 0 or accessor_errors or degen_ratio > DEGEN_FAIL_RATIO or ref_flipped > 0:
        st["geometry"] = "fail"
    elif degen > 0:
        st["geometry"] = "warn"
    else:
        st["geometry"] = "ok"

    if neg_vol_components > 0 or (role != "import" and inv_nrm_frac > 0.05):
        st["winding"] = "fail"
    elif winding_conflicts > 0 or inv_nrm_frac > 0.005:
        st["winding"] = "warn"
    else:
        st["winding"] = "ok"

    upright_ok = True if role != "avatar" else bool(rep.get("upright_y"))
    st["scale"] = "ok" if (rep["scale_flag"] is None and upright_ok) else "warn"
    rep["status"] = st
    rep["blocked"] = bool(
        any(v == "fail" for v in st.values())
        or not rep["parses"]
        or nan_verts > 0
        or ext > 0
        or neg_vol_components > 0
        or ref_flipped > 0
    )
    return rep


def summary_line(rep):
    if not rep["parses"]:
        return f"FAIL-PARSE  {rep['file']}: {rep['error']}"
    sk = rep["skin"]
    if sk["present"]:
        skin_s = (f"skin {sk['joint_count']}j "
                  f"contract {sk.get('contract_matched', 0)}/36")
    else:
        skin_s = "no skin"
    return (f"{rep['file']} [{rep.get('role', 'avatar')}]: {rep['meshes']} meshes, "
            f"{rep['vertices']:,} v / {rep['triangles']:,} t, {skin_s}, "
            f"morphs {rep['morph_targets_total']}, "
            f"tex {rep['textures']['embedded']}emb/{rep['textures']['external']}ext, "
            f"degen {rep['degenerate_triangles']}, NaN {rep['nan_vertices']}, "
            f"negVol {rep.get('negative_volume_components', 0)}/{rep.get('closed_components', 0)}, "
            f"extent {rep['max_extent_m']} m"
            + (f" [{rep['scale_flag']}]" if rep.get("scale_flag") else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target", help="GLB/VRM file or directory")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(
        os.path.abspath(__file__)), "results"))
    ap.add_argument("--max", type=int, default=0, help="cap files (0 = all)")
    ap.add_argument("--role", choices=VALID_ROLES, default="avatar",
                    help="QA role: avatar (default), part (modular socket), or import (external rig)")
    ap.add_argument("--reference", default=None,
                    help="Optional reference GLB or base .npz to detect inverted face normals")
    args = ap.parse_args()

    base = None
    if os.path.isdir(args.target):
        base = os.path.abspath(args.target)
        files = []
        for root, _dirs, names in os.walk(args.target):
            for n in sorted(names):
                if n.lower().endswith((".glb", ".vrm")):
                    files.append(os.path.join(root, n))
        files.sort()
    else:
        files = [args.target]
    if args.max:
        files = files[:args.max]

    os.makedirs(args.out, exist_ok=True)
    reports = []
    for f in files:
        rep = validate(f, role=args.role, reference=args.reference)
        reports.append(rep)
        if base:
            slug = os.path.relpath(f, base).replace(os.sep, "__")
        else:
            slug = os.path.basename(f)
        out_name = os.path.splitext(slug)[0] + ".qa.json"
        with open(os.path.join(args.out, out_name), "w") as fh:
            json.dump(rep, fh, indent=1)
        print(summary_line(rep))
    with open(os.path.join(args.out, "_summary.json"), "w") as fh:
        json.dump(reports, fh, indent=1)
    nfail = sum(1 for r in reports if not r["parses"])
    print(f"\n{len(reports)} file(s) validated, {nfail} parse failure(s). "
          f"Per-file JSON in {args.out}")
    return 1 if nfail else 0


if __name__ == "__main__":
    sys.exit(main())
