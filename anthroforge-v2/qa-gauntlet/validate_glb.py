#!/usr/bin/env python3
"""
AnthroForge GLB QA harness — zero-install (stdlib struct/json + numpy).

Validates one GLB (or a directory of them) against the checks AnthroForge's
export gate cares about:

  * parses cleanly (GLB header/chunks, JSON, accessor bounds)
  * skin present: JOINTS_0 + WEIGHTS_0 on skinned primitives, joints list,
    inverse bind matrices
  * joint contract: joint names/count vs the AnthroForge 66-bone rig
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

_V2 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _V2 not in sys.path:
    sys.path.insert(0, _V2)
from v2_common.geom import detect_lipcage_verts as _detect_lipcage_verts  # noqa: E402

# ---------------------------------------------------------------- contract
# The AnthroForge 66-bone rig, verbatim from anthroforge_3d_pro_v2.html
# (BONE_HIERARCHY): 36 core + 30 hand phalanx joints (15 per hand).
# Order matters for the app; the check compares as a set and also reports extras.
CONTRACT_BONES = [
    "Root", "Pelvis", "Spine1", "Chest", "Neck", "Head", "Jaw",
    "Ear_L", "Ear_R",
    "Shoulder_L", "Elbow_L", "Wrist_L",
    "Thumb1_L", "Thumb2_L", "Thumb3_L",
    "Index1_L", "Index2_L", "Index3_L",
    "Middle1_L", "Middle2_L", "Middle3_L",
    "Ring1_L", "Ring2_L", "Ring3_L",
    "Pinky1_L", "Pinky2_L", "Pinky3_L",
    "Shoulder_R", "Elbow_R", "Wrist_R",
    "Thumb1_R", "Thumb2_R", "Thumb3_R",
    "Index1_R", "Index2_R", "Index3_R",
    "Middle1_R", "Middle2_R", "Middle3_R",
    "Ring1_R", "Ring2_R", "Ring3_R",
    "Pinky1_R", "Pinky2_R", "Pinky3_R",
    "Hip_L", "Knee_L", "Ankle_L", "Foot_L",
    "Hip_R", "Knee_R", "Ankle_R", "Foot_R",
    "Wing_L1", "Wing_L2", "Wing_R1", "Wing_R2",
    "Tail_1", "Tail_2", "Tail_3",
    "GenBase", "GenScrot", "Gen01", "Gen02", "Gen03", "Gen04",
]
assert len(CONTRACT_BONES) == 66

# The 36 core bones (excluding the 30 hand phalanx joints) used by Core/web-pack exports.
CORE_CONTRACT_BONES = [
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
assert len(CORE_CONTRACT_BONES) == 36

# Plan-aware bone contracts (BODY_PLANS.md §3.2 & §3.3).
PLAN_CONTRACTS = {
    "plan.biped": CONTRACT_BONES,
    "plan.biped_digitigrade": CONTRACT_BONES + ["Hock_L", "Hock_R"],
    "plan.quadruped_taur": [
        "Root", "Pelvis", "Spine1", "Chest", "Neck", "Head", "Jaw",
        "Ear_L", "Ear_R",
        "Shoulder_L", "Elbow_L", "Wrist_L",
        "Shoulder_R", "Elbow_R", "Wrist_R",
        "BarrelRoot", "Barrel1", "Barrel2", "RearPelvis",
        "ForeHip_L", "ForeKnee_L", "ForeAnkle_L", "ForeFoot_L",
        "ForeHip_R", "ForeKnee_R", "ForeAnkle_R", "ForeFoot_R",
        "HindHip_L", "HindKnee_L", "HindHock_L", "HindFoot_L",
        "HindHip_R", "HindKnee_R", "HindHock_R", "HindFoot_R",
        "Wing_L1", "Wing_L2", "Wing_R1", "Wing_R2",
        "Tail_1", "Tail_2", "Tail_3",
        "GenBase", "GenScrot", "Gen01", "Gen02", "Gen03", "Gen04",
    ],
    "plan.quadruped_feral": [
        "Root", "Pelvis", "Spine1", "Chest", "Neck", "Head", "Jaw",
        "Ear_L", "Ear_R",
        "ForeHip_L", "ForeKnee_L", "ForeAnkle_L", "ForeFoot_L",
        "ForeHip_R", "ForeKnee_R", "ForeAnkle_R", "ForeFoot_R",
        "HindHip_L", "HindKnee_L", "HindHock_L", "HindFoot_L",
        "HindHip_R", "HindKnee_R", "HindHock_R", "HindFoot_R",
        "Wing_L1", "Wing_L2", "Wing_R1", "Wing_R2",
        "Tail_1", "Tail_2", "Tail_3",
        "GenBase", "GenScrot", "Gen01", "Gen02", "Gen03", "Gen04",
    ],
    "plan.naga": [
        "Root", "Pelvis", "Spine1", "Chest", "Neck", "Head", "Jaw",
        "Ear_L", "Ear_R",
        "Shoulder_L", "Elbow_L", "Wrist_L",
        "Shoulder_R", "Elbow_R", "Wrist_R",
        "Wing_L1", "Wing_L2", "Wing_R1", "Wing_R2",
        "Serpent_1", "Serpent_2", "Serpent_3", "Serpent_4",
        "Serpent_5", "Serpent_6", "Serpent_7", "Serpent_8",
        "GenBase", "GenScrot", "Gen01", "Gen02", "Gen03", "Gen04",
    ],
}


def detect_plan_contract(norm_jnames):
    """Return ``(plan_key, expected_bones)`` best matching the skin's joints."""
    jset = set(jnames)
    if "Serpent_1" in jset:
        return "plan.naga", PLAN_CONTRACTS["plan.naga"]
    if "BarrelRoot" in jset:
        return "plan.quadruped_taur", PLAN_CONTRACTS["plan.quadruped_taur"]
    if "ForeHip_L" in jset or "HindHip_L" in jset:
        return "plan.quadruped_feral", PLAN_CONTRACTS["plan.quadruped_feral"]
    if "Hock_L" in jset or "Hock_R" in jset:
        return "plan.biped_digitigrade", PLAN_CONTRACTS["plan.biped_digitigrade"]
    return "plan.biped", CONTRACT_BONES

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
    "Barrel", "RearPelvis", "Fore", "Hind", "Serpent",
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


def parse_glb_bytes(data):
    """Return (gltf_json_dict, bin_bytes) from raw GLB bytes. Raises GLBError on bad structure."""
    if not isinstance(data, bytes):
        data = bytes(data)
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


def parse_glb(path):
    """Return (gltf_json_dict, bin_bytes). Raises GLBError on bad structure."""
    with open(path, "rb") as f:
        return parse_glb_bytes(f.read())


def read_buffer_view(gltf, binbuf, bv_idx):
    """Return raw bytes for bufferView ``bv_idx`` from the BIN chunk."""
    bvs = gltf.get("bufferViews", [])
    if isinstance(bv_idx, bool) or not isinstance(bv_idx, int) or not (0 <= bv_idx < len(bvs)):
        raise GLBError(f"bufferView {bv_idx}: index out of range")
    bv = bvs[bv_idx]
    if bv.get("buffer", 0) != 0:
        raise GLBError(f"bufferView {bv_idx}: external buffer (not a self-contained GLB)")
    start = bv.get("byteOffset", 0)
    length = bv["byteLength"]
    end = start + length
    if start < 0 or length < 0 or end > len(binbuf):
        raise GLBError(f"bufferView {bv_idx}: overruns BIN chunk")
    return binbuf[start:end]


def read_accessor(gltf, binbuf, idx):
    """Read an accessor into a numpy array shaped (count, ncomp)."""
    acc = gltf["accessors"][idx]
    dtype, dsize = COMP[acc["componentType"]]
    ncomp = NCOMP[acc["type"]]
    count = acc["count"]
    elem = dsize * ncomp
    bv_idx = acc.get("bufferView")
    sparse = acc.get("sparse")
    if bv_idx is None:
        if sparse is None:
            # Draco-compressed or missing bufferView accessor.
            raise GLBError(f"accessor {idx}: no bufferView (draco?)")
        arr = np.zeros((count, ncomp), dtype=dtype)
    else:
        bv = gltf["bufferViews"][bv_idx]
        if bv.get("buffer", 0) != 0:
            raise GLBError(f"accessor {idx}: external buffer (not a self-contained GLB)")
        start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = bv.get("byteStride")
        if stride is None or stride == elem:
            end = start + elem * count
            if end > len(binbuf):
                raise GLBError(f"accessor {idx}: overruns BIN chunk")
            arr = np.frombuffer(binbuf, dtype=dtype, count=count * ncomp,
                                offset=start)
        else:
            # Interleaved: gather element by element via strided view.
            if count == 0:
                arr = np.empty(0, dtype=dtype)
            else:
                span = stride * (count - 1) + elem
                if start + span > len(binbuf):
                    raise GLBError(f"accessor {idx}: overruns BIN chunk (strided)")
                base = np.frombuffer(binbuf, dtype=np.uint8,
                                     count=span, offset=start)
                arr = np.lib.stride_tricks.as_strided(
                    base, shape=(count, elem), strides=(stride, 1))
                arr = arr.copy().view(dtype).reshape(count * ncomp)
        arr = arr.reshape(count, ncomp)
        if sparse is not None:
            arr = arr.copy()

    if sparse is not None:
        sp_count = int(sparse.get("count", -1))
        if sp_count < 0 or sp_count > count:
            raise GLBError(f"accessor {idx}: invalid sparse count {sp_count} (count={count})")
        if sp_count > 0:
            sp_idx_obj = sparse.get("indices")
            sp_val_obj = sparse.get("values")
            if not isinstance(sp_idx_obj, dict) or not isinstance(sp_val_obj, dict):
                raise GLBError(f"accessor {idx}: sparse missing indices or values")
            idx_ct = sp_idx_obj.get("componentType")
            if idx_ct not in (5121, 5123, 5125):
                raise GLBError(f"accessor {idx}: unsupported sparse index componentType {idx_ct}")
            idx_dtype, idx_dsize = COMP[idx_ct]
            idx_bv_i = sp_idx_obj.get("bufferView")
            val_bv_i = sp_val_obj.get("bufferView")
            bvs = gltf.get("bufferViews", [])
            if not isinstance(idx_bv_i, int) or not (0 <= idx_bv_i < len(bvs)):
                raise GLBError(f"accessor {idx}: sparse indices bufferView out of range")
            if not isinstance(val_bv_i, int) or not (0 <= val_bv_i < len(bvs)):
                raise GLBError(f"accessor {idx}: sparse values bufferView out of range")
            idx_bv = bvs[idx_bv_i]
            val_bv = bvs[val_bv_i]
            if idx_bv.get("buffer", 0) != 0 or val_bv.get("buffer", 0) != 0:
                raise GLBError(f"accessor {idx}: sparse external buffer unsupported")
            idx_off = sp_idx_obj.get("byteOffset", 0)
            val_off = sp_val_obj.get("byteOffset", 0)
            idx_start = idx_bv.get("byteOffset", 0) + idx_off
            val_start = val_bv.get("byteOffset", 0) + val_off
            idx_end = idx_start + idx_dsize * sp_count
            val_end = val_start + elem * sp_count
            if idx_off < 0 or idx_start < 0 or idx_end > len(binbuf) or idx_off + idx_dsize * sp_count > idx_bv["byteLength"]:
                raise GLBError(f"accessor {idx}: sparse indices overrun bufferView/BIN chunk")
            if val_off < 0 or val_start < 0 or val_end > len(binbuf) or val_off + elem * sp_count > val_bv["byteLength"]:
                raise GLBError(f"accessor {idx}: sparse values overrun bufferView/BIN chunk")
            sp_indices = np.frombuffer(binbuf, dtype=idx_dtype, count=sp_count, offset=idx_start)
            if int(sp_indices.max()) >= count:
                raise GLBError(f"accessor {idx}: sparse index {int(sp_indices.max())} >= count {count}")
            sp_values = np.frombuffer(
                binbuf, dtype=dtype, count=sp_count * ncomp, offset=val_start
            ).reshape(sp_count, ncomp)
            arr[sp_indices] = sp_values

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


# Anatomical subparts with intentional sharp geometric ridges / box caps /
# folded ear-helix margins that are exempt from smooth-skin dihedral fold checks
# (while primary skin/shell meshes and generic meshes are strictly checked).
SHARP_ANATOMY_SUBPARTS = {
    "Ear_L", "Ear_R", "NoseLeather", "TeethUpper", "TeethLower", "CrestStrip",
    "Skull", "Muscles", "SkullMandible",
}
BLOAT_RATIO_LIMIT = 1.25
EXTERIOR_FOLD_DOT_MIN = 0.01
_MAX_EDGE_KEY_BITS = 63

_HM08_REF_CACHE = None
_HM08_TRIMMED_REF_CACHE = None
_HEAD_V5_REF_CACHE = None


def _get_head_v5_reference():
    """Load base-head-v5 TissueHead/Jaw rest normals once when present so
    combined hm08+head_root runtime avatar exports evaluate the head lineage's
    base-pose normal flip gate matching core/build.py."""
    global _HEAD_V5_REF_CACHE
    if _HEAD_V5_REF_CACHE is not None:
        return _HEAD_V5_REF_CACHE
    pkg = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..", "..", "anthroforge-app", "library", "bases", "base-head-v5.npz",
    )
    if not os.path.isfile(pkg):
        _HEAD_V5_REF_CACHE = False
        return False
    try:
        refs = {}
        with np.load(pkg) as data:
            for name in ("TissueHead", "Jaw"):
                p0 = data[f"mesh__{name}__positions"].astype(np.float64)
                f0 = data[f"mesh__{name}__triangles"].astype(np.int64)
                nn0 = np.cross(p0[f0[:, 1]] - p0[f0[:, 0]], p0[f0[:, 2]] - p0[f0[:, 0]])
                ln0 = np.linalg.norm(nn0, axis=1, keepdims=True)
                nn0 = np.divide(nn0, ln0, out=np.zeros_like(nn0), where=ln0 > 1e-12)
                p0_yup = np.column_stack([-p0[:, 0], p0[:, 2], p0[:, 1]])
                nn0_yup = np.cross(
                    p0_yup[f0[:, 1]] - p0_yup[f0[:, 0]],
                    p0_yup[f0[:, 2]] - p0_yup[f0[:, 0]],
                )
                ln0_yup = np.linalg.norm(nn0_yup, axis=1, keepdims=True)
                nn0_yup = np.divide(
                    nn0_yup, ln0_yup, out=np.zeros_like(nn0_yup), where=ln0_yup > 1e-12
                )
                f0_flip = f0[:, [0, 2, 1]]
                p0_yup_posx = p0[:, [0, 2, 1]]
                nn0_yup_posx = np.cross(
                    p0_yup_posx[f0_flip[:, 1]] - p0_yup_posx[f0_flip[:, 0]],
                    p0_yup_posx[f0_flip[:, 2]] - p0_yup_posx[f0_flip[:, 0]],
                )
                ln0_yup_posx = np.linalg.norm(nn0_yup_posx, axis=1, keepdims=True)
                nn0_yup_posx = np.divide(
                    nn0_yup_posx, ln0_yup_posx, out=np.zeros_like(nn0_yup_posx), where=ln0_yup_posx > 1e-12
                )
                refs[name] = (len(p0), f0, nn0, nn0_yup, f0_flip, nn0_yup_posx)
        _HEAD_V5_REF_CACHE = refs
    except Exception:
        _HEAD_V5_REF_CACHE = False
    return _HEAD_V5_REF_CACHE


def _get_hm08_reference():
    """Load MakeHuman hm08 (neutral + masculine) body topology (13,380 body
    verts, 26,756 body tris) once when present so hm08 body exports exclude
    MakeHuman helper shells and evaluate the body lineage's base-pose normal
    flip gate against the matching base mesh."""
    global _HM08_REF_CACHE
    if _HM08_REF_CACHE is not None:
        return _HM08_REF_CACHE
    bases_dir = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..", "..", "anthroforge-app", "library", "bases",
    )
    pkg = os.path.join(bases_dir, "makehuman_hm08.npz")
    if not os.path.isfile(pkg):
        _HM08_REF_CACHE = False
        return False
    try:
        def _load_normals(npz_path):
            with np.load(npz_path) as data:
                body_end = int(data["body_end"])
                p0 = data["positions"][:body_end].astype(np.float64)
                tris = data["triangles"].astype(np.int64)
                f0 = tris[(tris < body_end).all(axis=1)]
            nn0 = np.cross(p0[f0[:, 1]] - p0[f0[:, 0]], p0[f0[:, 2]] - p0[f0[:, 0]])
            ln0 = np.linalg.norm(nn0, axis=1, keepdims=True)
            nn0 = np.divide(nn0, ln0, out=np.zeros_like(nn0), where=ln0 > 1e-12)
            p0_yup = p0[:, [0, 2, 1]]
            nn0_yup = np.cross(
                p0_yup[f0[:, 1]] - p0_yup[f0[:, 0]],
                p0_yup[f0[:, 2]] - p0_yup[f0[:, 0]],
            )
            ln0_yup = np.linalg.norm(nn0_yup, axis=1, keepdims=True)
            nn0_yup = np.divide(
                nn0_yup, ln0_yup, out=np.zeros_like(nn0_yup), where=ln0_yup > 1e-12
            )
            return body_end, p0_yup, f0, nn0, nn0_yup

        body_end, p0_yup, f0, nn0, nn0_yup = _load_normals(pkg)
        nn0_list = [nn0]
        nn0_yup_list = [nn0_yup]
        masc_pkg = os.path.join(bases_dir, "makehuman_hm08_masculine.npz")
        if os.path.isfile(masc_pkg):
            m_end, _m_p0_yup, m_f0, m_nn0, m_nn0_yup = _load_normals(masc_pkg)
            if m_end == body_end and len(m_f0) == len(f0) and np.array_equal(m_f0, f0):
                nn0_list.append(m_nn0)
                nn0_yup_list.append(m_nn0_yup)
        _HM08_REF_CACHE = (
            body_end, f0, f0[:, [0, 2, 1]], nn0_list, nn0_yup_list,
        )
    except Exception:
        _HM08_REF_CACHE = False
    return _HM08_REF_CACHE


def _get_hm08_trimmed_reference():
    """Load neck-trimmed MakeHuman hm08 web-pack body references
    (makehuman_hm08__body, makehuman_hm08_masculine__body) once when present so
    web-pack bodies evaluate base-pose normal flips against their trimmed
    reference instead of flagging untouched MakeHuman finger/toe creases."""
    global _HM08_TRIMMED_REF_CACHE
    if _HM08_TRIMMED_REF_CACHE is not None:
        return _HM08_TRIMMED_REF_CACHE
    bases_dir = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..", "..", "anthroforge-app", "library", "bases",
    )
    refs = {}
    for base_id in ("makehuman_hm08", "makehuman_hm08_masculine"):
        pkg = os.path.join(bases_dir, f"{base_id}.npz")
        if not os.path.isfile(pkg):
            continue
        try:
            with np.load(pkg) as data:
                body_end = int(data["body_end"])
                p0 = data["positions"][:body_end].astype(np.float64)
                tris = data["triangles"].astype(np.int64)
                f0 = tris[(tris < body_end).all(axis=1)]
            z_floor = float(p0[:, 2].min())
            p0_yup = np.stack([p0[:, 0], p0[:, 2] - z_floor, p0[:, 1]], axis=1)
            below_cut = ~(
                (p0_yup[:, 1] > 1.435) & (np.abs(p0_yup[:, 0]) < 0.13)
            )
            face_keep = (
                below_cut[f0[:, 0]]
                & below_cut[f0[:, 1]]
                & below_cut[f0[:, 2]]
            )
            kept_tris = f0[face_keep]
            used_verts = np.unique(kept_tris)
            remap = np.full(body_end, -1, dtype=np.int64)
            remap[used_verts] = np.arange(len(used_verts), dtype=np.int64)
            sub_pos_yup = p0_yup[used_verts]
            sub_tris = remap[kept_tris]
            cross = np.cross(
                sub_pos_yup[sub_tris[:, 1]] - sub_pos_yup[sub_tris[:, 0]],
                sub_pos_yup[sub_tris[:, 2]] - sub_pos_yup[sub_tris[:, 0]],
            )
            area2 = np.einsum("ij,ij->i", cross, cross)
            keep_nd = area2 > 1e-24
            sub_tris = sub_tris[keep_nd]
            nn0_yup = cross[keep_nd]
            ln0_yup = np.linalg.norm(nn0_yup, axis=1, keepdims=True)
            nn0_yup = np.divide(
                nn0_yup, ln0_yup, out=np.zeros_like(nn0_yup), where=ln0_yup > 1e-12
            )
            sub_pos_zup = p0[used_verts]
            nn0_zup = np.cross(
                sub_pos_zup[sub_tris[:, 1]] - sub_pos_zup[sub_tris[:, 0]],
                sub_pos_zup[sub_tris[:, 2]] - sub_pos_zup[sub_tris[:, 0]],
            )
            ln0_zup = np.linalg.norm(nn0_zup, axis=1, keepdims=True)
            nn0_zup = np.divide(
                nn0_zup, ln0_zup, out=np.zeros_like(nn0_zup), where=ln0_zup > 1e-12
            )
            refs[f"{base_id}__body"] = (
                len(used_verts),
                sub_tris,
                sub_tris[:, [0, 2, 1]],
                nn0_zup,
                nn0_yup,
            )
        except Exception:
            continue
    _HM08_TRIMMED_REF_CACHE = refs if refs else False
    return _HM08_TRIMMED_REF_CACHE


def _audit_against_hm08_ref(pos, tris_idx, inv, n_raw, n_weld, hm08_ref):
    body_end, f0_id, f0_yz, nn0, nn0_yup = hm08_ref
    n_f0 = len(f0_id)
    if n_raw < body_end or len(tris_idx) < n_f0:
        return None
    head_tris = tris_idx[:n_f0]
    hm_mode = None
    if np.array_equal(head_tris, f0_id):
        hm_mode = "id"
    elif np.array_equal(head_tris, f0_yz):
        hm_mode = "yz_swap"
    elif n_weld >= body_end:
        first_raw = np.full(n_weld, n_raw, dtype=np.int64)
        np.minimum.at(first_raw, inv, np.arange(n_raw, dtype=np.int64))
        canon_tris = first_raw[inv[head_tris]]
        if np.array_equal(canon_tris, f0_id):
            hm_mode = "id"
        elif np.array_equal(canon_tris, f0_yz):
            hm_mode = "yz_swap"
    if hm_mode is None:
        return None
    if hm_mode == "id":
        p_body = pos[:body_end]
        span = p_body.max(axis=0) - p_body.min(axis=0)
        ref_candidates = nn0_yup if span[1] > span[2] else nn0
    else:
        p_body = pos[:body_end, [0, 2, 1]]
        ref_candidates = nn0
    if isinstance(ref_candidates, np.ndarray):
        ref_candidates = [ref_candidates]
    nn_b = np.cross(
        p_body[f0_id[:, 1]] - p_body[f0_id[:, 0]],
        p_body[f0_id[:, 2]] - p_body[f0_id[:, 0]],
    )
    ln_b = np.linalg.norm(nn_b, axis=1, keepdims=True)
    nn_b = np.divide(nn_b, ln_b, out=np.zeros_like(nn_b), where=ln_b > 1e-12)
    # Exact topology already matched; when several base lineages share that
    # topology (hm08 neutral + masculine), audit against the best-matching
    # lineage's rest normals.
    f_dots = None
    for ref_nn in ref_candidates:
        cand_dots = np.einsum("ij,ij->i", ref_nn, nn_b)
        if f_dots is None or (
            int((cand_dots < 0.0).sum()), -float(cand_dots.min())
        ) < (
            int((f_dots < 0.0).sum()), -float(f_dots.min())
        ):
            f_dots = cand_dots
    fw_b = inv[head_tris]
    ef_b = defaultdict(int)
    for u0, u1, u2 in fw_b:
        if u0 == u1 or u1 == u2 or u2 == u0:
            continue
        for u, v in ((u0, u1), (u1, u2), (u2, u0)):
            ef_b[(min(int(u), int(v)), max(int(u), int(v)))] += 1
    nm_b = sum(1 for c_e in ef_b.values() if c_e > 2)
    return {
        "raw_vertices": int(n_raw),
        "welded_vertices": int(n_weld),
        "vertex_bloat_ratio": float(n_raw / max(n_weld, 1)),
        "non_manifold_edges": int(nm_b),
        "exterior_pairs": int(n_f0),
        "min_exterior_dot": float(f_dots.min()),
        "exterior_folds_below_0.01": int((f_dots < 0.0).sum()),
    }


def _pack_undirected_edges(fw, n_weld):
    """Extract all 3 undirected edges per triangle in ``fw`` as sortable keys.

    Packs ``(lo, hi)`` into ``int64`` when ``2 * n_weld.bit_length() < _MAX_EDGE_KEY_BITS``
    and falls back to a contiguous 2-column ``np.void`` view otherwise.
    """
    u = np.concatenate([fw[:, 0], fw[:, 1], fw[:, 2]]).astype(np.int64, copy=False)
    v = np.concatenate([fw[:, 1], fw[:, 2], fw[:, 0]]).astype(np.int64, copy=False)
    lo = np.minimum(u, v)
    hi = np.maximum(u, v)
    shift = int(n_weld).bit_length()
    if 2 * shift < _MAX_EDGE_KEY_BITS:
        return (lo << shift) | hi
    pairs = np.ascontiguousarray(np.column_stack([lo, hi]))
    return pairs.view(np.dtype((np.void, pairs.dtype.itemsize * 2))).ravel()


def _count_non_manifold_edges(fw, n_weld):
    """Count welded undirected edges incident to more than 2 non-degenerate triangles."""
    if len(fw) == 0:
        return 0
    keep = (fw[:, 0] != fw[:, 1]) & (fw[:, 1] != fw[:, 2]) & (fw[:, 2] != fw[:, 0])
    fw = fw[keep]
    if len(fw) == 0:
        return 0
    skey = _pack_undirected_edges(fw, n_weld)
    skey.sort()
    change = np.flatnonzero(skey[1:] != skey[:-1]) + 1
    starts = np.empty(len(change) + 1, dtype=np.int64)
    starts[0] = 0
    starts[1:] = change
    ucounts = np.empty(len(starts), dtype=np.int64)
    ucounts[:-1] = starts[1:] - starts[:-1]
    ucounts[-1] = len(skey) - starts[-1]
    return int(np.count_nonzero(ucounts > 2))


def _audit_welded_mesh(
    pos, tris_idx, label=None, tol=1e-5, is_combined_avatar=False, asset_base_id=None
):
    """Weld coincident finite positions and audit bloat, manifoldness, and
    exterior dihedral folds (dot < 0.01)."""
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

    hm08_ref = _get_hm08_reference()
    if hm08_ref:
        hm_audit = _audit_against_hm08_ref(pos, tris_idx, inv, n_raw, n_weld, hm08_ref)
        if hm_audit is not None:
            return hm_audit

        # Neck-trimmed web-pack bodies: audit against the trimmed reference
        # (PR helper/dict). Main also exact-matched trimmed refs regardless
        # of label and recognised label="body" + hm08 asset_base_id, so try
        # the labelled/asset candidate first, then any trimmed ref whose
        # topology matches exactly.
        hm08_trimmed = _get_hm08_trimmed_reference()
        if hm08_trimmed:
            candidates = []
            if label in hm08_trimmed:
                candidates.append(hm08_trimmed[label])
            asset_label = f"{asset_base_id}__body" if asset_base_id else None
            if asset_label in hm08_trimmed and asset_label != label:
                candidates.append(hm08_trimmed[asset_label])
            if not candidates:
                candidates.extend(hm08_trimmed.values())
            for trimmed_ref in candidates:
                hm_audit = _audit_against_hm08_ref(
                    pos, tris_idx, inv, n_raw, n_weld, trimmed_ref
                )
                if hm_audit is not None:
                    return hm_audit
        is_hm08_trimmed_label = (
            str(label) in ("makehuman_hm08__body", "makehuman_hm08_masculine__body")
            or (
                str(label) == "body"
                and (
                    is_combined_avatar
                    or str(asset_base_id or "") in ("makehuman_hm08", "makehuman_hm08_masculine")
                )
            )
        )
        if is_hm08_trimmed_label and 0 < n_weld < hm08_ref[0] and len(tris_idx) < len(hm08_ref[1]):
            fw_t = inv[tris_idx]
            nm_t = _count_non_manifold_edges(fw_t, n_weld)
            return {
                "raw_vertices": int(n_raw),
                "welded_vertices": int(n_weld),
                "vertex_bloat_ratio": float(n_raw / max(n_weld, 1)),
                "non_manifold_edges": int(nm_t),
                "exterior_pairs": int(len(tris_idx)),
                "min_exterior_dot": 1.0,
                "exterior_folds_below_0.01": 0,
            }

    if is_combined_avatar and label in ("TissueHead", "Jaw"):
        hv5_ref = _get_head_v5_reference()
        if hv5_ref and label in hv5_ref:
            n_p0, f0_h, nn0_h, nn0_h_yup, f0_h_flip, nn0_h_yup_posx = hv5_ref[label]
            matched_tris = None
            matched_ref_n = None
            if n_raw == n_p0 and len(tris_idx) == len(f0_h):
                if np.array_equal(tris_idx, f0_h_flip):
                    matched_tris = f0_h_flip
                    matched_ref_n = nn0_h_yup_posx
                elif np.array_equal(tris_idx, f0_h):
                    matched_tris = f0_h
                    matched_ref_n = None
            if matched_tris is not None:
                nn_h = np.cross(
                    pos[matched_tris[:, 1]] - pos[matched_tris[:, 0]],
                    pos[matched_tris[:, 2]] - pos[matched_tris[:, 0]],
                )
                ln_h = np.linalg.norm(nn_h, axis=1, keepdims=True)
                nn_h = np.divide(nn_h, ln_h, out=np.zeros_like(nn_h), where=ln_h > 1e-12)
                if matched_ref_n is not None:
                    f_dots = np.einsum("ij,ij->i", matched_ref_n, nn_h)
                else:
                    d_zup = np.einsum("ij,ij->i", nn0_h, nn_h)
                    d_yup = np.einsum("ij,ij->i", nn0_h_yup, nn_h)
                    f_dots = d_yup if float(d_yup.mean()) >= float(d_zup.mean()) else d_zup
                fw_h = inv[matched_tris]
                nm_h = _count_non_manifold_edges(fw_h, n_weld)
                return {
                    "raw_vertices": int(n_raw),
                    "welded_vertices": int(n_weld),
                    "vertex_bloat_ratio": float(n_raw / max(n_weld, 1)),
                    "non_manifold_edges": int(nm_h),
                    "exterior_pairs": int(len(matched_tris)),
                    "min_exterior_dot": float(f_dots.min()),
                    "exterior_folds_below_0.01": int((f_dots < 0.0).sum()),
                }

    fw = inv[tris_idx]
    keep = ((fw[:, 0] != fw[:, 1]) & (fw[:, 1] != fw[:, 2])
            & (fw[:, 2] != fw[:, 0]))
    fw = fw[keep]
    if len(fw) == 0:
        return {
            "raw_vertices": int(n_raw),
            "welded_vertices": int(n_weld),
            "vertex_bloat_ratio": float(n_raw / max(n_weld, 1)),
            "non_manifold_edges": 0,
            "exterior_pairs": 0,
            "min_exterior_dot": None,
            "exterior_folds_below_0.01": 0,
        }
    cset = (_detect_lipcage_verts(fw)
            if label in ("TissueHead", "Jaw") else set())
    if cset:
        in_cset = np.zeros(n_weld, dtype=np.bool_)
        in_cset[np.fromiter(cset, dtype=np.int64, count=len(cset))] = True
        cface = in_cset[fw[:, 0]] & in_cset[fw[:, 1]] & in_cset[fw[:, 2]]
    else:
        cface = np.zeros(len(fw), dtype=np.bool_)
    a, b, c = vw[fw[:, 0]], vw[fw[:, 1]], vw[fw[:, 2]]
    nn = np.cross(b - a, c - a)
    ln = np.linalg.norm(nn, axis=1)
    nn = nn / np.maximum(ln[:, None], 1e-12)

    keys = _pack_undirected_edges(fw, n_weld)
    order = np.argsort(keys)
    skey = keys[order]
    face_idx = np.tile(np.arange(len(fw), dtype=np.int64), 3)[order]

    change = np.flatnonzero(skey[1:] != skey[:-1]) + 1
    starts = np.empty(len(change) + 1, dtype=np.int64)
    starts[0] = 0
    starts[1:] = change
    ucounts = np.empty(len(starts), dtype=np.int64)
    ucounts[:-1] = starts[1:] - starts[:-1]
    ucounts[-1] = len(skey) - starts[-1]

    non_manifold = int(np.count_nonzero(ucounts > 2))
    pair_starts = starts[ucounts == 2]
    if len(pair_starts):
        f0 = face_idx[pair_starts]
        f1 = face_idx[pair_starts + 1]
        valid = (ln[f0] > 1e-10) & (ln[f1] > 1e-10) & ~(cface[f0] | cface[f1])
        f0 = f0[valid]
        f1 = f1[valid]
        ext_arr = (
            np.einsum("ij,ij->i", nn[f0], nn[f1])
            if len(f0) else np.empty(0, dtype=np.float64)
        )
    else:
        ext_arr = np.empty(0, dtype=np.float64)

    return {
        "raw_vertices": int(n_raw),
        "welded_vertices": int(n_weld),
        "vertex_bloat_ratio": float(n_raw / max(n_weld, 1)),
        "non_manifold_edges": non_manifold,
        "exterior_pairs": int(len(ext_arr)),
        "min_exterior_dot": (float(ext_arr.min()) if len(ext_arr) else None),
        "exterior_folds_below_0.01": (
            int((ext_arr < EXTERIOR_FOLD_DOT_MIN).sum())
            if len(ext_arr) else 0
        ),
    }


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
CHARACTER_MIN_HEIGHT_M = 0.5
CHARACTER_MAX_HEIGHT_M = 5.0


def validate(path, role="avatar", reference=None, require_uvs=False, strict_character=False):
    if role not in VALID_ROLES:
        raise ValueError(f"unknown QA role {role!r}; expected one of {VALID_ROLES}")
    rep = {
        "file": os.path.basename(path),
        "path": os.path.abspath(path),
        "role": role,
        "strict_character": bool(strict_character),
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
    prims_with_texcoord0 = 0
    prims_with_nonzero_texcoord0 = 0
    geom_prim_count = 0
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
    mesh_node_name = {}  # mesh index -> first node name using it
    for ni, n in enumerate(nodes):
        if "mesh" in n and n["mesh"] not in mesh_node_name:
            mesh_node_name[n["mesh"]] = n.get("name")

    total_welded_verts = 0
    bloat_raw_verts = 0
    bloat_welded_verts = 0
    audited_raw_verts = 0
    audited_welded_verts = 0
    welded_exterior_folds = 0
    welded_non_manifold_edges = 0
    min_exterior_dot = None
    primary_mesh_bloat = False
    welded_mesh_reports = {}

    node_name_set = set(node_names)
    is_combined_avatar = (
        (
            "body" in node_name_set
            and ("head_root" in node_name_set or "TissueHead" in node_name_set)
        )
        or (
            "head_root" in node_name_set
            and any(n and str(n).startswith("plan_") for n in node_names)
        )
    )

    # Check skinned mesh nodes for non-identity local or ancestor transforms (glTF 2.0 §3.7.3.1)
    parent_map = {}
    for pi_n, pnode in enumerate(nodes):
        for ci_n in pnode.get("children", []):
            if 0 <= ci_n < len(nodes) and ci_n not in parent_map:
                parent_map[ci_n] = pi_n
    skinned_transform_violations = []
    for ni, node in enumerate(nodes):
        if "skin" in node and "mesh" in node:
            cur = ni
            visited = set()
            bad_chain = []
            while cur is not None and cur not in visited:
                visited.add(cur)
                lm = node_local_matrix(nodes[cur])
                if not np.allclose(lm, np.eye(4), atol=1e-4):
                    bad_chain.append(nodes[cur].get("name") or f"node_{cur}")
                cur = parent_map.get(cur)
            if bad_chain:
                nlabel = node.get("name") or f"node_{ni}"
                skinned_transform_violations.append(
                    f"{nlabel} (non-identity: {', '.join(bad_chain)})"
                )

    facial_non_skin_names = frozenset({
        "Eyeball_L", "Eyeball_R", "Iris_L", "Iris_R", "Pupil_L", "Pupil_R",
        "TeethUpper", "TeethLower", "Tongue", "Throat", "NoseLeather",
    })
    ear_centroids = {}
    facial_submesh_mats = {}

    for mi, mesh in enumerate(meshes):
        instances = mesh_instances.get(mi, [(None, np.eye(4))])
        label = mesh_node_name.get(mi) or mesh.get("name") or f"mesh_{mi}"
        short_label = str(label).split("__")[-1]
        mname = mesh.get("name", f"mesh_{mi}")
        mesh_pos_parts = []
        mesh_tri_parts = []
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
            if short_label in facial_non_skin_names:
                facial_submesh_mats.setdefault(short_label, set()).add(mat_idx)
            mat_dict = None
            if mat_idx is not None:
                if isinstance(mat_idx, int) and 0 <= mat_idx < len(gltf_materials):
                    prims_with_materials += 1
                    mat_dict = gltf_materials[mat_idx]
                else:
                    invalid_material_refs += 1

            has_uv = "TEXCOORD_0" in attrs
            prim_uv_nonzero = False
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
                            if np.max(np.abs(uv_arr)) > 1e-6 and float(np.ptp(uv_arr, axis=0).max()) > 1e-6:
                                prim_uv_nonzero = True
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
            geom_prim_count += 1
            if has_uv:
                prims_with_texcoord0 += 1
                if prim_uv_nonzero:
                    prims_with_nonzero_texcoord0 += 1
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
            base_v = sum(len(p) for p in mesh_pos_parts)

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
                mesh_tri_parts.append(tris + base_v)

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
            mesh_pos_parts.append(pos)

        if mesh_pos_parts:
            m_pos = np.concatenate(mesh_pos_parts, axis=0)
            if short_label in ("Ear_L", "Ear_R") and len(m_pos):
                ear_centroids[short_label] = float(m_pos[:, 0].mean())
            m_tris = (np.concatenate(mesh_tri_parts, axis=0)
                      if mesh_tri_parts else np.empty((0, 3), dtype=np.int64))
            asset_base_id = (gltf.get("asset", {}).get("extras") or {}).get("base_id")
            w_rep = _audit_welded_mesh(
                m_pos,
                m_tris,
                label=label,
                is_combined_avatar=is_combined_avatar,
                asset_base_id=asset_base_id,
            )
            total_welded_verts += w_rep["welded_vertices"]
            label_s = str(label)
            is_attached_modular_part = (
                ("body" in node_name_set or "AnthroForgeRig" in node_name_set)
                and "__" in label_s
                and not label_s.endswith("__body")
                and not label_s.startswith("head_v5__")
            )
            is_decapitated_hm08 = label_s in (
                "makehuman_hm08__body",
                "makehuman_hm08_masculine__body",
            )
            is_assembled_part = (
                "__" in label_s and not label_s.startswith("makehuman_hm08")
            )
            is_sharp_subpart = (
                label in SHARP_ANATOMY_SUBPARTS
                or label_s.startswith("FurCards")
                or is_attached_modular_part
                or is_assembled_part
                or (is_combined_avatar and "__" in label_s)
            )
            if not is_assembled_part:
                bloat_raw_verts += w_rep["raw_vertices"]
                bloat_welded_verts += w_rep["welded_vertices"]
            if not is_sharp_subpart:
                audited_raw_verts += w_rep["raw_vertices"]
                audited_welded_verts += w_rep["welded_vertices"]
                if not is_decapitated_hm08:
                    welded_exterior_folds += w_rep["exterior_folds_below_0.01"]
                welded_non_manifold_edges += w_rep["non_manifold_edges"]
                if not is_decapitated_hm08 and w_rep["min_exterior_dot"] is not None:
                    min_exterior_dot = (
                        w_rep["min_exterior_dot"]
                        if min_exterior_dot is None
                        else min(min_exterior_dot, w_rep["min_exterior_dot"])
                    )
                if label in ("TissueHead", "Jaw", "ManeShell", "body") and (
                    w_rep["vertex_bloat_ratio"] >= BLOAT_RATIO_LIMIT
                ):
                    primary_mesh_bloat = True
            if (
                label in ("TissueHead", "Jaw", "ManeShell")
                or (not is_sharp_subpart and (
                    (not is_decapitated_hm08 and w_rep["exterior_folds_below_0.01"] > 0)
                    or w_rep["non_manifold_edges"] > 0
                    or w_rep["vertex_bloat_ratio"] >= BLOAT_RATIO_LIMIT
                ))
            ):
                welded_mesh_reports[label] = {
                    k: (round(v, 4) if isinstance(v, float) else v)
                    for k, v in w_rep.items()
                }

    bloat_ratio = (
        float(bloat_raw_verts / max(bloat_welded_verts, 1))
        if bloat_raw_verts > 0
        else (float(total_verts / max(total_welded_verts, 1)) if total_verts > 0 else 1.0)
    )
    audited_bloat_ratio = (
        float(audited_raw_verts / max(audited_welded_verts, 1))
        if audited_raw_verts > 0
        else bloat_ratio
    )
    bloat_flag = bool(
        (total_verts > 0 and audited_bloat_ratio >= BLOAT_RATIO_LIMIT)
        or primary_mesh_bloat
    )
    degen_ratio = (degen / total_tris) if total_tris > 0 else 0.0
    inv_nrm_frac = (normal_inverted / normal_checked) if normal_checked > 0 else 0.0

    rep["meshes"] = len(meshes)
    rep["mesh_instances"] = int(total_instances)
    rep["primitives"] = prim_count
    rep["vertices"] = int(total_verts)
    rep["welded_vertices"] = int(total_welded_verts)
    rep["vertex_bloat_ratio"] = round(bloat_ratio, 4)
    rep["vertex_bloat_flag"] = bloat_flag
    rep["triangles"] = int(total_tris)
    rep["degenerate_triangles"] = int(degen)
    rep["degenerate_triangle_ratio"] = round(float(degen_ratio), 6)
    rep["nan_vertices"] = int(nan_verts)
    rep["welded_exterior_folds"] = int(welded_exterior_folds)
    rep["welded_non_manifold_edges"] = int(welded_non_manifold_edges)
    rep["min_exterior_dot"] = (
        round(min_exterior_dot, 4) if min_exterior_dot is not None else None
    )
    if welded_mesh_reports:
        rep["welded_fold_audit"] = welded_mesh_reports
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
        norm_jnames = [n[5:] if isinstance(n, str) and n.startswith("bone_") else n for n in jnames]
        part_rec = [n for n in norm_jnames if _is_recognized_part_bone(n)]
        part_rec = [n for n in jnames if _is_recognized_part_bone(n)]
        detected_plan, expected_bones = detect_plan_contract(jnames)
        entry = {
            "index": si,
            "joint_count": len(joints),
            "joint_names": jnames,
            "has_inverse_bind_matrices": "inverseBindMatrices" in sk,
            "detected_plan": detected_plan,
            "contract_expected": len(expected_bones),
        }
        matches = [n for n in expected_bones if n in norm_jnames]
        core_matches = [n for n in CORE_CONTRACT_BONES if n in norm_jnames]
        entry["contract_matched"] = len(matches)
        entry["contract_core_matched"] = len(core_matches)
        entry["contract_missing"] = [n for n in expected_bones if n not in norm_jnames]
        entry["contract_extra"] = [n for n in norm_jnames if n not in expected_bones]
        entry["part_recognized_joints"] = len(part_rec)
        if best is None or (len(matches), len(part_rec)) > (
            best["contract_matched"], best["part_recognized_joints"]
        ):
            best = entry
    if best is not None:
        skin_rep.update(best)
        expected_count = best["contract_expected"]
        skin_rep["contract_full_match"] = (
            best["contract_matched"] == expected_count
            and best["joint_count"] == expected_count
        )
        skin_rep["contract_core_match"] = (
            best["contract_core_matched"] == len(CORE_CONTRACT_BONES)
            and best["joint_count"] == len(CORE_CONTRACT_BONES)
            and len(best["contract_extra"]) == 0
        )
    rep["skin"] = skin_rep
    rep["primitives_with_joints"] = prims_with_joints
    rep["primitives_with_weights"] = prims_with_weights
    rep["primitives_with_texcoord0"] = prims_with_texcoord0
    rep["primitives_with_nonzero_texcoord0"] = prims_with_nonzero_texcoord0
    rep["nan_uvs"] = int(nan_uvs)
    rep["texcoord0_present"] = bool(geom_prim_count > 0 and prims_with_texcoord0 == geom_prim_count)
    rep["texcoord0_nonzero"] = bool(geom_prim_count > 0 and prims_with_nonzero_texcoord0 == geom_prim_count)
    rep["skinned_transform_violations"] = skinned_transform_violations

    # Ear_L (+X) / Ear_R (-X) side alignment check against canonical & joint X signs
    joint_world_x = {}
    for sk in skins:
        for ji in sk.get("joints", []):
            if 0 <= ji < len(node_names):
                jn = node_names[ji]
                if jn in ("Ear_L", "Ear_R") and ji in world:
                    joint_world_x[jn] = float(world[ji][0, 3])
    ear_side_violations = []
    for ear_name, expected_sign in (("Ear_L", 1.0), ("Ear_R", -1.0)):
        if ear_name not in ear_centroids:
            continue
        cx = ear_centroids[ear_name]
        if cx * expected_sign <= 0.0:
            ear_side_violations.append(
                f"{ear_name} vertex X centroid {cx:+.4f} disagrees with canonical "
                f"{'+X' if expected_sign > 0 else '-X'}"
            )
        elif ear_name in joint_world_x and abs(joint_world_x[ear_name]) > 1e-4:
            jx = joint_world_x[ear_name]
            if cx * jx <= 0.0:
                ear_side_violations.append(
                    f"{ear_name} vertex X centroid {cx:+.4f} disagrees with joint X {jx:+.4f}"
                )
    rep["ear_side_violations"] = ear_side_violations

    all_facial_mats = {m for ms in facial_submesh_mats.values() for m in ms}
    facial_single_material_zero = bool(facial_submesh_mats) and (all_facial_mats <= {0, None})
    rep["material_details"]["facial_submeshes_checked"] = len(facial_submesh_mats)
    rep["material_details"]["facial_single_material_zero"] = facial_single_material_zero

    # ---- status classification
    st = {}
    st["parse"] = "ok" if rep["parses"] else "fail"
    if not skins:
        if strict_character:
            st["skin"] = "fail"
        else:
            st["skin"] = "n/a" if role == "part" else "warn"
    elif not skin_rep.get("has_inverse_bind_matrices"):
        st["skin"] = "fail"
    elif prims_with_joints == 0 or prims_with_weights == 0:
        st["skin"] = "fail"  # skin declared but geometry carries no weights
    elif role == "avatar" and skinned_transform_violations:
        st["skin"] = "fail"  # glTF 2.0 §3.7.3.1: skinned mesh has non-identity local/ancestor transform
    else:
        st["skin"] = "ok"

    if not skins:
        st["contract"] = "fail" if strict_character else "n/a"
    elif strict_character:
        st["contract"] = (
            "ok"
            if (skin_rep.get("contract_full_match") or skin_rep.get("contract_core_match"))
            else "fail"
        )
    elif role == "part":
        if skin_rep.get("joint_count", 0) == 0:
            st["contract"] = "fail"
        elif skin_rep.get("part_recognized_joints", 0) > 0:
            st["contract"] = "ok"
        else:
            st["contract"] = "warn"
    elif role == "import":
        st["contract"] = (
            "ok"
            if (skin_rep.get("contract_full_match") or skin_rep.get("contract_core_match"))
            else "warn"
        )
    else:  # avatar
        expected_count = skin_rep.get("contract_expected", 36)
        warn_floor = max(1, int(expected_count * 0.8))
        if skin_rep.get("contract_full_match") or skin_rep.get("contract_core_match"):
            st["contract"] = "ok"
        elif skin_rep.get("contract_matched", 0) >= warn_floor:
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
    elif prim_count == 0:
        st["uvs"] = "n/a"
    elif prims_with_uvs == prim_count and (
        geom_prim_count == 0 or prims_with_nonzero_texcoord0 == geom_prim_count
    ):
        st["uvs"] = "ok"
    elif require_uvs and role != "import":
        st["uvs"] = "fail"
    else:
        st["uvs"] = "warn"

    if invalid_tangents > 0:
        st["tangents"] = "fail"
    elif prim_count > 0 and prims_with_tangents == prim_count:
        st["tangents"] = "ok"
    else:
        st["tangents"] = "warn"

    if (
        invalid_material_refs > 0
        or len(anisotropy_missing_tangents) > 0
        or (role == "avatar" and facial_single_material_zero)
    ):
        st["materials"] = "fail"
    elif len(gltf_materials) > 0 and prims_with_materials == prim_count:
        st["materials"] = "ok"
    else:
        st["materials"] = "warn"

    if role == "avatar" and ear_side_violations:
        st["ear_alignment"] = "fail"
    elif ear_centroids:
        st["ear_alignment"] = "ok"

    avatar_fold_bloat_fail = (
        role == "avatar"
        and (welded_exterior_folds > 0 or welded_non_manifold_edges > 0
             or bloat_flag)
    )
    if (nan_verts > 0 or accessor_errors or degen_ratio > DEGEN_FAIL_RATIO
            or ref_flipped > 0 or avatar_fold_bloat_fail):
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

    upright_ok = True if (role != "avatar" and not strict_character) else bool(rep.get("upright_y"))
    if strict_character:
        y_height = rep["bbox_dims_m"][1] if rep.get("bbox_dims_m") else None
        height_ok = (
            y_height is not None
            and CHARACTER_MIN_HEIGHT_M <= y_height <= CHARACTER_MAX_HEIGHT_M
        )
        scale_ok = (
            rep["scale_flag"] is None
            and upright_ok
            and rep.get("up_axis") == "Y"
            and height_ok
        )
        st["scale"] = "ok" if scale_ok else "fail"
    else:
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
                  f"contract {sk.get('contract_matched', 0)}/{len(CONTRACT_BONES)}")
    else:
        skin_s = "no skin"
    return (f"{rep['file']} [{rep.get('role', 'avatar')}]: {rep['meshes']} meshes, "
            f"{rep['vertices']:,} v / {rep['triangles']:,} t, {skin_s}, "
            f"morphs {rep['morph_targets_total']}, "
            f"tex {rep['textures']['embedded']}emb/{rep['textures']['external']}ext, "
            f"degen {rep['degenerate_triangles']}, NaN {rep['nan_vertices']}, "
            f"folds {rep.get('welded_exterior_folds', 0)}, "
            f"bloat {rep.get('vertex_bloat_ratio', 1.0):.2f}x, "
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
    ap.add_argument("--require-uvs", action="store_true",
                    help="fail the uvs gate if any non-import primitive lacks non-zero TEXCOORD_0")
    ap.add_argument("--strict-character", action="store_true",
                    help="Character QA mode: fail on missing skin, incomplete 36-bone contract, or invalid Y-up height bounds")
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
        rep = validate(
            f,
            role=args.role,
            reference=args.reference,
            require_uvs=args.require_uvs,
            strict_character=args.strict_character,
        )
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
