"""Print-ready STL export pipeline with in-process Manifold CSG boolean fusion.

Implements APP_BLUEPRINT §11.5, HEROFORGE Rule HF7, and STANDARDS §4 (Print):
- Strips non-printable helper geometry (``base.body_face_mask`` on body bases;
  internal anatomy and socket helpers on multi-mesh head bases).
- Closes open boundary loops into watertight manifold volumes before CSG.
- Fuses body, head, equipped socketed parts, and optional pedestal base into
  a single closed manifold solid with 0 internal walls via ``manifold3d``.
- Scales accurately in millimetres to ``30 mm`` miniature, ``34 mm`` miniature,
  or life-size ``wearable`` height (within 0.1 mm).
- Supports separate watertight pedestal STL export (``separate_base=True``).
- Provides an explicit, user-toggleable strength pass (never silent per HF7)
  that thickens thin walls and logs every modified region.
- Runs pre-export print QA verifying manifold edges, closed boundaries,
  positive volume, 100,000-triangle cap, scale accuracy, and wall thickness.
"""

from __future__ import annotations

import json as _json
import math
import struct
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import manifold3d as m3d
import numpy as np

from .bases import BasePackage
from .errors import GeometryError
from .geometry import (
    _cross3,
    _unit_rows,
    export_head_positions,
    export_positions,
    signed_volume,
)

TRIANGLE_CAP = 100_000
SCALE_TOLERANCE_MM = 0.1
DEFAULT_BASE_DIAMETER_MM = 25.4  # 1-inch tabletop miniature base
DEFAULT_BASE_HEIGHT_MM = 3.0
BASE_OVERLAP_MM = 0.5  # slight overlap so fused pedestal merges cleanly into 1 solid

# Non-printable internal/helper/decal head meshes excluded from exterior print fusion.
_HEAD_PRINT_EXCLUDE_NAMES = frozenset({
    "Skull",
    "Muscles",
    "SkullMandible",
    "NeckSocket",
    "NeckSocketDisc",
    "Throat",
    "TeethUpper",
    "TeethLower",
    "Tongue",
    "Iris_L",
    "Iris_R",
    "Pupil_L",
    "Pupil_R",
})


@dataclass(frozen=True)
class PrintProfile:
    """Named print scale and wall-thickness profile."""

    name: str
    target_height_mm: float | None  # None -> derive from character wearable height
    min_wall_mm: float
    default_include_base: bool
    base_diameter_mm: float
    base_height_mm: float
    triangle_cap: int = TRIANGLE_CAP


PRINT_PROFILES: dict[str, PrintProfile] = {
    "miniature_30mm": PrintProfile(
        name="miniature_30mm",
        target_height_mm=30.0,
        min_wall_mm=0.8,
        default_include_base=True,
        base_diameter_mm=DEFAULT_BASE_DIAMETER_MM,
        base_height_mm=DEFAULT_BASE_HEIGHT_MM,
    ),
    "miniature_34mm": PrintProfile(
        name="miniature_34mm",
        target_height_mm=34.0,
        min_wall_mm=0.8,
        default_include_base=True,
        base_diameter_mm=DEFAULT_BASE_DIAMETER_MM,
        base_height_mm=DEFAULT_BASE_HEIGHT_MM,
    ),
    "wearable": PrintProfile(
        name="wearable",
        target_height_mm=None,
        min_wall_mm=2.0,
        default_include_base=False,
        base_diameter_mm=DEFAULT_BASE_DIAMETER_MM,
        base_height_mm=DEFAULT_BASE_HEIGHT_MM,
    ),
}

_PROFILE_ALIASES: dict[str, str] = {
    "30mm": "miniature_30mm",
    "mini_30mm": "miniature_30mm",
    "miniature": "miniature_30mm",
    "34mm": "miniature_34mm",
    "mini_34mm": "miniature_34mm",
    "heroic_34mm": "miniature_34mm",
    "life_size": "wearable",
    "lifesize": "wearable",
    "fursuit": "wearable",
}


def resolve_print_profile(profile: str | None) -> PrintProfile:
    """Resolve a print profile name or alias; raise ValueError if unknown."""
    if profile is None or not str(profile).strip():
        return PRINT_PROFILES["miniature_30mm"]
    key = str(profile).strip().lower().replace("-", "_").replace(" ", "_")
    canonical = _PROFILE_ALIASES.get(key, key)
    if canonical not in PRINT_PROFILES:
        valid = ", ".join(sorted(PRINT_PROFILES))
        raise ValueError(
            f"unsupported print profile {profile!r}; supported profiles: {valid}"
        )
    return PRINT_PROFILES[canonical]


def resolve_target_height_mm(
    profile: PrintProfile,
    *,
    species_preset: dict[str, Any] | None = None,
    natural_height_m: float = 1.69,
    target_height_mm: float | None = None,
) -> float:
    """Determine target character height in millimetres for the chosen profile."""
    if target_height_mm is not None:
        h = float(target_height_mm)
        if not math.isfinite(h) or h <= 0.0:
            raise ValueError(f"target_height_mm must be a positive finite number, got {target_height_mm!r}")
        return h
    if profile.target_height_mm is not None:
        return profile.target_height_mm
    # Wearable / life-size profile: prefer species_preset.height_cm, then export_scale, then natural height
    if isinstance(species_preset, dict):
        height_cm = species_preset.get("height_cm")
        if isinstance(height_cm, (int, float)) and not isinstance(height_cm, bool) and height_cm > 0:
            return float(height_cm) * 10.0
        export_scale = species_preset.get("export_scale")
        if isinstance(export_scale, (int, float)) and not isinstance(export_scale, bool) and export_scale > 0:
            return float(natural_height_m) * float(export_scale) * 1000.0
    return float(natural_height_m) * 1000.0


# ---------------------------------------------------------------------------
# Coordinate conversion & helper stripping
# ---------------------------------------------------------------------------

def gltf_to_zup(positions: np.ndarray) -> np.ndarray:
    """Convert right-handed glTF Y-up [x, y_up, z_fwd] to right-handed
    slicer Z-up [x, -z_fwd, y_up] (det = +1, preserves outward winding)."""
    arr = np.asarray(positions, dtype=np.float64)
    return np.stack([arr[:, 0], -arr[:, 2], arr[:, 1]], axis=1)


def extract_body_shell(
    base: BasePackage,
    positions: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, int, int]:
    """Strip non-printable helper vertices and triangles using ``base.body_face_mask``.

    Returns ``(body_positions_gltf, body_triangles_compacted, stripped_verts, stripped_tris)``.
    """
    pos_all = np.asarray(positions, dtype=np.float64)
    tris_all = np.asarray(base.triangles, dtype=np.int64)
    mask = np.asarray(base.body_face_mask, dtype=bool)
    body_tris_raw = tris_all[mask]
    stripped_tris = int((~mask).sum())

    if len(body_tris_raw) == 0:
        raise GeometryError(f"base {base.id!r}: body_face_mask selected 0 triangles")

    # Compact vertex array to referenced body vertices (< body_end)
    used_verts = np.unique(body_tris_raw)
    stripped_verts = int(len(pos_all) - len(used_verts))
    remap = np.full(len(pos_all), -1, dtype=np.int64)
    remap[used_verts] = np.arange(len(used_verts), dtype=np.int64)
    body_pos = export_positions(pos_all[used_verts])
    body_tris = remap[body_tris_raw]
    return body_pos, body_tris, stripped_verts, stripped_tris


# ---------------------------------------------------------------------------
# Boundary loop capping & Manifold conversion
# ---------------------------------------------------------------------------

def cap_open_boundary_loops(
    positions: np.ndarray,
    triangles: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, int]:
    """Close open boundary half-edge loops with outward-oriented centroid fans.

    Returns ``(new_positions, new_triangles, loops_capped)``.
    """
    pos = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64)
    if len(tris) == 0:
        return pos, tris, 0

    edge_count: dict[tuple[int, int], int] = defaultdict(int)
    directed: dict[tuple[int, int], tuple[int, int]] = {}
    for a, b, c in tris:
        ia, ib, ic = int(a), int(b), int(c)
        for u, v in ((ia, ib), (ib, ic), (ic, ia)):
            key = (u, v) if u < v else (v, u)
            edge_count[key] += 1
            directed[key] = (u, v)

    next_map: dict[int, list[int]] = defaultdict(list)
    for key, cnt in edge_count.items():
        if cnt == 1:
            u, v = directed[key]
            # Cap triangle must traverse the boundary edge in reverse (v -> u)
            next_map[v].append(u)

    if not next_map:
        return pos, tris, 0

    visited: set[tuple[int, int]] = set()
    extra_verts: list[np.ndarray] = []
    extra_tris: list[tuple[int, int, int]] = []
    n_base = len(pos)
    loops_capped = 0

    for start in list(next_map.keys()):
        for nxt in list(next_map[start]):
            if (start, nxt) in visited:
                continue
            loop = [start]
            cur_u, cur_v = start, nxt
            while True:
                visited.add((cur_u, cur_v))
                if cur_v == start:
                    break
                loop.append(cur_v)
                cands = [w for w in next_map.get(cur_v, ()) if (cur_v, w) not in visited]
                if not cands:
                    break
                cur_u, cur_v = cur_v, cands[0]
            if len(loop) >= 3 and cur_v == start:
                c_idx = n_base + len(extra_verts)
                extra_verts.append(pos[loop].mean(axis=0))
                for i in range(len(loop)):
                    a = loop[i]
                    b = loop[(i + 1) % len(loop)]
                    extra_tris.append((a, b, c_idx))
                loops_capped += 1

    if not extra_tris:
        return pos, tris, 0

    new_pos = np.vstack([pos, np.asarray(extra_verts, dtype=np.float64)])
    new_tris = np.vstack([tris, np.asarray(extra_tris, dtype=np.int64)])
    return new_pos, new_tris, loops_capped


def mesh_to_manifold(
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    cap_boundaries: bool = True,
    name: str = "mesh",
) -> m3d.Manifold:
    """Convert a triangle mesh into a positive-volume ``manifold3d.Manifold``."""
    pos = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64)
    if len(pos) == 0 or len(tris) == 0:
        raise GeometryError(f"{name}: empty mesh cannot be converted to Manifold")
    if not np.isfinite(pos).all():
        raise GeometryError(f"{name}: non-finite vertex coordinates")

    if cap_boundaries:
        pos, tris, _ = cap_open_boundary_loops(pos, tris)

    # Filter out degenerate zero-index-duplicate triangles before Manifold
    valid = (tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 2] != tris[:, 0])
    tris = tris[valid]

    mesh = m3d.Mesh(
        vert_properties=np.ascontiguousarray(pos, dtype=np.float32),
        tri_verts=np.ascontiguousarray(tris, dtype=np.uint32),
    )
    mesh.merge()
    try:
        mf = m3d.Manifold(mesh)
    except Exception as exc:
        raise GeometryError(f"{name}: mesh is not manifold ({exc})") from exc

    if mf.status() != m3d.Error.NoError:
        raise GeometryError(f"{name}: Manifold error status {mf.status()}")

    if mf.volume() < 0.0:
        # Reverse winding to make outward-oriented positive volume
        flipped = tris[:, [0, 2, 1]]
        mesh_f = m3d.Mesh(
            vert_properties=np.ascontiguousarray(pos, dtype=np.float32),
            tri_verts=np.ascontiguousarray(flipped, dtype=np.uint32),
        )
        mesh_f.merge()
        mf = m3d.Manifold(mesh_f)

    if mf.is_empty() or mf.volume() <= 0.0:
        raise GeometryError(f"{name}: Manifold solid has non-positive volume ({mf.volume()})")
    return mf


def manifold_to_arrays(mf: m3d.Manifold) -> tuple[np.ndarray, np.ndarray]:
    """Extract float64 ``(positions, triangles)`` from a ``manifold3d.Manifold``."""
    mesh = mf.to_mesh()
    pos = np.asarray(mesh.vert_properties[:, :3], dtype=np.float64)
    tris = np.asarray(mesh.tri_verts, dtype=np.int64)
    return pos, tris


def fuse_print_solids(solids: list[m3d.Manifold]) -> m3d.Manifold:
    """Boolean-union a list of Manifold solids into one fused Manifold."""
    if not solids:
        raise GeometryError("fuse_print_solids: at least one solid is required")
    if len(solids) == 1:
        return solids[0]
    fused = m3d.Manifold.batch_boolean(solids, m3d.OpType.Add)
    if fused.status() != m3d.Error.NoError or fused.is_empty():
        raise GeometryError(f"CSG union failed with status {fused.status()}")
    return fused


def build_pedestal_manifold(
    diameter_mm: float = DEFAULT_BASE_DIAMETER_MM,
    height_mm: float = DEFAULT_BASE_HEIGHT_MM,
    *,
    center_xy: tuple[float, float] = (0.0, 0.0),
    z_bottom_mm: float = 0.0,
    circular_segments: int = 64,
) -> m3d.Manifold:
    """Create a watertight cylindrical tabletop pedestal in millimetres (Z-up)."""
    radius = float(diameter_mm) * 0.5
    if radius <= 0.0 or height_mm <= 0.0:
        raise ValueError("pedestal diameter_mm and height_mm must be positive")
    cyl = m3d.Manifold.cylinder(
        float(height_mm),
        radius,
        radius,
        int(circular_segments),
        False,
    )
    return cyl.translate((float(center_xy[0]), float(center_xy[1]), float(z_bottom_mm)))


# ---------------------------------------------------------------------------
# Lightweight GLB mesh loader for equipped socketed parts (stdlib + numpy)
# ---------------------------------------------------------------------------

_GLTF_COMPONENT_DTYPE = {
    5120: np.int8,
    5121: np.uint8,
    5122: np.int16,
    5123: np.uint16,
    5125: np.uint32,
    5126: np.float32,
}
_GLTF_TYPE_COUNTS = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT4": 16,
}


def _quat_to_mat3(q: list[float]) -> np.ndarray:
    x, y, z, w = (float(v) for v in q)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ], dtype=np.float64)


def _node_local_matrix(node: dict[str, Any]) -> np.ndarray:
    if "matrix" in node:
        return np.asarray(node["matrix"], dtype=np.float64).reshape((4, 4), order="F")
    m = np.eye(4, dtype=np.float64)
    if "scale" in node:
        sx, sy, sz = (float(v) for v in node["scale"])
        m[:3, :3] = np.diag([sx, sy, sz])
    if "rotation" in node:
        m[:3, :3] = _quat_to_mat3(node["rotation"]) @ m[:3, :3]
    if "translation" in node:
        m[:3, 3] = [float(v) for v in node["translation"]]
    return m


def load_glb_meshes(path: str | Path) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """Load all triangle primitives from a binary ``.glb`` file in world space
    (glTF Y-up metres). Uses only stdlib + numpy."""
    glb_path = Path(path)
    raw = glb_path.read_bytes()
    if len(raw) < 20 or raw[:4] != b"glTF":
        raise GeometryError(f"{glb_path}: not a valid GLB file")
    offset = 12
    gltf_json = None
    bin_chunk = b""
    while offset + 8 <= len(raw):
        clen, ctype = struct.unpack_from("<I4s", raw, offset)
        offset += 8
        payload = raw[offset:offset + clen]
        offset += clen
        if ctype == b"JSON":
            gltf_json = _json.loads(payload.decode("utf-8"))
        elif ctype == b"BIN\x00":
            bin_chunk = payload
    if not isinstance(gltf_json, dict):
        raise GeometryError(f"{glb_path}: missing JSON chunk")

    views = gltf_json.get("bufferViews", [])
    accessors = gltf_json.get("accessors", [])
    meshes = gltf_json.get("meshes", [])
    nodes = gltf_json.get("nodes", [])

    def read_accessor(acc_idx: int) -> np.ndarray:
        acc = accessors[acc_idx]
        bv = views[acc["bufferView"]]
        dtype = _GLTF_COMPONENT_DTYPE[acc["componentType"]]
        n_comp = _GLTF_TYPE_COUNTS[acc["type"]]
        count = int(acc["count"])
        byte_off = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
        stride = bv.get("byteStride")
        elem_size = np.dtype(dtype).itemsize * n_comp
        if stride is None or stride == elem_size:
            arr = np.frombuffer(bin_chunk, dtype=dtype, count=count * n_comp, offset=byte_off)
            return arr.reshape((count, n_comp)) if n_comp > 1 else arr.copy()
        out = np.empty((count, n_comp), dtype=dtype)
        for i in range(count):
            out[i] = np.frombuffer(bin_chunk, dtype=dtype, count=n_comp, offset=byte_off + i * stride)
        return out if n_comp > 1 else out.ravel()

    # Compute world transforms for all nodes
    parent_map: dict[int, int] = {}
    for idx, node in enumerate(nodes):
        for child in node.get("children", ()):
            parent_map[child] = idx

    world_mats: dict[int, np.ndarray] = {}

    def get_world(idx: int) -> np.ndarray:
        if idx not in world_mats:
            local = _node_local_matrix(nodes[idx])
            if idx in parent_map:
                world_mats[idx] = get_world(parent_map[idx]) @ local
            else:
                world_mats[idx] = local
        return world_mats[idx]

    result: list[tuple[str, np.ndarray, np.ndarray]] = []
    for n_idx, node in enumerate(nodes):
        m_idx = node.get("mesh")
        if m_idx is None:
            continue
        wmat = get_world(n_idx)
        mesh_obj = meshes[m_idx]
        mname = node.get("name") or mesh_obj.get("name") or f"mesh_{m_idx}"
        for p_idx, prim in enumerate(mesh_obj.get("primitives", ())):
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                continue
            pos = read_accessor(attrs["POSITION"]).astype(np.float64)
            pos_w = (pos @ wmat[:3, :3].T) + wmat[:3, 3]
            if "indices" in prim:
                idx_arr = read_accessor(prim["indices"]).astype(np.int64).ravel()
            else:
                idx_arr = np.arange(len(pos), dtype=np.int64)
            if len(idx_arr) < 3:
                continue
            tris = idx_arr[: (len(idx_arr) // 3) * 3].reshape((-1, 3))
            if np.linalg.det(wmat[:3, :3]) < 0.0:
                tris = tris[:, [0, 2, 1]]
            pname = f"{mname}_{p_idx}" if p_idx else mname
            result.append((pname, pos_w, tris))
    return result


# ---------------------------------------------------------------------------
# Topology audit, wall thickness analysis & explicit strength pass
# ---------------------------------------------------------------------------

def audit_stl_topology(positions: np.ndarray, triangles: np.ndarray) -> dict[str, Any]:
    """Audit closed-manifold topology, connected components, volume, and bounds."""
    pos = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64)
    n_verts = len(pos)
    n_tris = len(tris)
    if n_verts == 0 or n_tris == 0:
        return {
            "vertex_count": n_verts,
            "triangle_count": n_tris,
            "open_boundary_edges": 0,
            "non_manifold_edges": 0,
            "manifold": False,
            "components": 0,
            "volume_mm3": 0.0,
            "dimensions_mm": [0.0, 0.0, 0.0],
        }

    # Undirected edge multiplicity
    e01 = np.sort(tris[:, [0, 1]], axis=1)
    e12 = np.sort(tris[:, [1, 2]], axis=1)
    e20 = np.sort(tris[:, [2, 0]], axis=1)
    all_edges = np.vstack([e01, e12, e20])
    keys = all_edges[:, 0].astype(np.int64) * max(n_verts, 1) + all_edges[:, 1].astype(np.int64)
    _, counts = np.unique(keys, return_counts=True)
    open_boundary_edges = int((counts == 1).sum())
    non_manifold_edges = int((counts > 2).sum())

    # Connected components via union-find on triangle vertices
    parent = np.arange(n_verts, dtype=np.int64)

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = int(parent[x])
        return x

    for a, b, c in tris:
        ra, rb, rc = find(int(a)), find(int(b)), find(int(c))
        if ra != rb:
            parent[rb] = ra
        if ra != rc:
            parent[rc] = ra

    used = np.unique(tris)
    comp_roots = {find(int(v)) for v in used}
    components = len(comp_roots)

    vol = float(signed_volume(pos, tris))
    bmin = pos.min(axis=0)
    bmax = pos.max(axis=0)
    dims = (bmax - bmin).tolist()
    is_manifold = (open_boundary_edges == 0) and (non_manifold_edges == 0) and (vol > 0.0)

    return {
        "vertex_count": n_verts,
        "triangle_count": n_tris,
        "open_boundary_edges": open_boundary_edges,
        "non_manifold_edges": non_manifold_edges,
        "manifold": is_manifold,
        "components": components,
        "volume_mm3": round(vol, 4),
        "dimensions_mm": [round(float(d), 4) for d in dims],
        "bbox_min_mm": [round(float(v), 4) for v in bmin],
        "bbox_max_mm": [round(float(v), 4) for v in bmax],
    }


def _compute_vertex_normals(positions: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    n_v = len(positions)
    i0, i1, i2 = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    v0 = positions[i0]
    fn = _cross3(positions[i1] - v0, positions[i2] - v0)
    vn = np.zeros((n_v, 3), dtype=np.float64)
    for c in range(3):
        nc = fn[:, c]
        vn[:, c] = (
            np.bincount(i0, weights=nc, minlength=n_v)
            + np.bincount(i1, weights=nc, minlength=n_v)
            + np.bincount(i2, weights=nc, minlength=n_v)
        )
    return _unit_rows(vn)


def _classify_region(pt: np.ndarray, bmin: np.ndarray, dims: np.ndarray) -> str:
    """Classify a Z-up mm point into a human-readable anatomical region."""
    h = max(float(dims[2]), 1e-6)
    w = max(float(dims[0]), 1e-6)
    z_rel = (float(pt[2]) - float(bmin[2])) / h
    x_abs = abs(float(pt[0]) - (float(bmin[0]) + w * 0.5)) / (w * 0.5)
    if z_rel >= 0.88:
        return "ears_crown" if x_abs > 0.12 else "head_crown"
    if z_rel >= 0.78:
        return "head_muzzle"
    if z_rel >= 0.45:
        if x_abs > 0.48:
            return "hands_forearms"
        if x_abs > 0.28:
            return "arms"
        return "torso"
    if z_rel >= 0.12:
        return "legs_tail"
    return "feet_ankles"


def measure_wall_thickness(
    mf: m3d.Manifold,
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    min_wall_mm: float,
    max_samples: int = 1200,
) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]], float]:
    """Measure local wall thickness (mm) by inward ray-casting along ``-vertex_normal``.

    Returns ``(sample_indices, thicknesses_mm, thin_region_warnings, measured_min_wall_mm)``.
    """
    n_v = len(positions)
    if n_v == 0:
        return np.array([], dtype=np.int64), np.array([], dtype=np.float64), [], 0.0

    vn = _compute_vertex_normals(positions, triangles)
    bmin = positions.min(axis=0)
    bmax = positions.max(axis=0)
    dims = bmax - bmin
    max_ray = float(np.linalg.norm(dims)) * 1.2 + 1.0
    eps = max(min_wall_mm * 1e-3, 1e-4)

    if n_v <= max_samples:
        sample_idx = np.arange(n_v, dtype=np.int64)
    else:
        step = max(1, n_v // max_samples)
        sample_idx = np.arange(0, n_v, step, dtype=np.int64)[:max_samples]

    thicknesses = np.full(len(sample_idx), np.inf, dtype=np.float64)
    for k, vi in enumerate(sample_idx):
        nrm = vn[vi]
        if float(np.dot(nrm, nrm)) < 0.25:
            continue
        p = positions[vi]
        origin = p - nrm * eps
        endpoint = p - nrm * max_ray
        hits = mf.ray_cast(
            (float(origin[0]), float(origin[1]), float(origin[2])),
            (float(endpoint[0]), float(endpoint[1]), float(endpoint[2])),
        )
        if hits:
            # First hit along inward ray is the opposite interior wall
            dist = float(hits[0].distance) + eps
            if dist > eps * 2.0:
                thicknesses[k] = dist

    finite = thicknesses[np.isfinite(thicknesses)]
    measured_min = float(finite.min()) if len(finite) else float(min(dims))

    # Group thin vertices by anatomical region
    region_bins: dict[str, list[float]] = defaultdict(list)
    for k, vi in enumerate(sample_idx):
        t = thicknesses[k]
        if np.isfinite(t) and t < min_wall_mm:
            reg = _classify_region(positions[vi], bmin, dims)
            region_bins[reg].append(float(t))

    thin_warnings: list[dict[str, Any]] = []
    for reg, vals in sorted(region_bins.items()):
        thin_warnings.append({
            "region": reg,
            "sampled_vertices": len(vals),
            "min_thickness_mm": round(min(vals), 4),
            "threshold_mm": round(float(min_wall_mm), 4),
            "message": (
                f"Thin wall in {reg}: minimum {min(vals):.2f} mm "
                f"is below {min_wall_mm:.2f} mm print threshold ({len(vals)} sampled verts)"
            ),
        })

    return sample_idx, thicknesses, thin_warnings, round(measured_min, 4)


def apply_strength_pass(
    mf: m3d.Manifold,
    min_wall_mm: float,
    *,
    margin_mm: float = 0.08,
) -> tuple[m3d.Manifold, list[dict[str, Any]]]:
    """Explicitly thicken regions below ``min_wall_mm`` and log every modified region.

    Never called silently (Rule HF7). Uses inward ray-cast thickness estimation,
    smoothly propagates outward normal offsets to thin vertices, and validates
    that the resulting mesh stays a closed positive-volume manifold.
    """
    pos, tris = manifold_to_arrays(mf)
    n_v = len(pos)
    if n_v == 0 or len(tris) == 0:
        return mf, []

    vn = _compute_vertex_normals(pos, tris)
    bmin = pos.min(axis=0)
    bmax = pos.max(axis=0)
    dims = bmax - bmin
    max_ray = float(np.linalg.norm(dims)) * 1.2 + 1.0
    eps = max(min_wall_mm * 1e-3, 1e-4)

    # Measure thickness on every vertex (or subsampled + propagated for large meshes)
    step = 1 if n_v <= 4000 else max(1, n_v // 4000)
    sample_idx = np.arange(0, n_v, step, dtype=np.int64)
    raw_offset = np.zeros(n_v, dtype=np.float64)
    region_stats: dict[str, dict[str, Any]] = {}

    max_single_offset = min_wall_mm * 0.65
    for vi in sample_idx:
        nrm = vn[vi]
        if float(np.dot(nrm, nrm)) < 0.25:
            continue
        p = pos[vi]
        origin = p - nrm * eps
        endpoint = p - nrm * max_ray
        hits = mf.ray_cast(
            (float(origin[0]), float(origin[1]), float(origin[2])),
            (float(endpoint[0]), float(endpoint[1]), float(endpoint[2])),
        )
        if not hits:
            continue
        dist = float(hits[0].distance) + eps
        if eps * 2.0 < dist < min_wall_mm:
            needed = min((min_wall_mm - dist + margin_mm) * 0.5, max_single_offset)
            raw_offset[vi] = needed
            reg = _classify_region(p, bmin, dims)
            st = region_stats.get(reg)
            if st is None:
                region_stats[reg] = {
                    "region": reg,
                    "vertices_modified": 1,
                    "min_thickness_before_mm": dist,
                    "max_added_offset_mm": needed,
                }
            else:
                st["vertices_modified"] += 1
                st["min_thickness_before_mm"] = min(st["min_thickness_before_mm"], dist)
                st["max_added_offset_mm"] = max(st["max_added_offset_mm"], needed)

    if not region_stats:
        return mf, []

    # Smooth the scalar offset field over mesh edges so transitions stay organic
    e0 = np.concatenate([tris[:, 0], tris[:, 1], tris[:, 2]])
    e1 = np.concatenate([tris[:, 1], tris[:, 2], tris[:, 0]])
    deg = np.maximum(np.bincount(e0, minlength=n_v).astype(np.float64), 1.0)
    offset = raw_offset.copy()
    for _ in range(2):
        nbr_avg = np.bincount(e0, weights=offset[e1], minlength=n_v) / deg
        offset = np.maximum(raw_offset, 0.5 * offset + 0.5 * nbr_avg)

    # Apply with adaptive damping to guarantee manifoldness is preserved
    chosen_scale = 0.0
    result_mf = mf
    for scale in (1.0, 0.75, 0.5, 0.25):
        warped_pos = pos + vn * (offset * scale)[:, None]
        try:
            cand = mesh_to_manifold(warped_pos, tris, cap_boundaries=False, name="strength_pass")
            if cand.volume() >= mf.volume() * 0.99:
                result_mf = cand
                chosen_scale = scale
                break
        except GeometryError:
            continue

    if chosen_scale == 0.0:
        return mf, []

    strength_log: list[dict[str, Any]] = []
    for reg, st in sorted(region_stats.items()):
        strength_log.append({
            "region": reg,
            "vertices_modified": int(st["vertices_modified"]),
            "min_thickness_before_mm": round(float(st["min_thickness_before_mm"]), 4),
            "added_thickness_mm": round(float(st["max_added_offset_mm"] * chosen_scale * 2.0), 4),
        })
    return result_mf, strength_log


# ---------------------------------------------------------------------------
# Binary STL writer & reader
# ---------------------------------------------------------------------------

def write_binary_stl(
    path: str | Path,
    positions: np.ndarray,
    triangles: np.ndarray,
    *,
    header_text: str = "AnthroForge Print STL (mm, Z-up, Manifold CSG)",
) -> Path:
    """Write a standard IEEE-754 little-endian binary STL file."""
    pos = np.asarray(positions, dtype=np.float32)
    tris = np.asarray(triangles, dtype=np.int64)
    if pos.ndim != 2 or pos.shape[1] != 3 or len(pos) == 0:
        raise GeometryError(f"write_binary_stl: invalid positions shape {pos.shape}")
    if tris.ndim != 2 or tris.shape[1] != 3 or len(tris) == 0:
        raise GeometryError(f"write_binary_stl: invalid triangles shape {tris.shape}")
    if not np.isfinite(pos).all():
        raise GeometryError("write_binary_stl: positions contain non-finite values")

    v0 = pos[tris[:, 0]]
    v1 = pos[tris[:, 1]]
    v2 = pos[tris[:, 2]]
    fn = _unit_rows(_cross3((v1 - v0).astype(np.float64), (v2 - v0).astype(np.float64))).astype(np.float32)

    n_tris = len(tris)
    header = header_text.encode("ascii", errors="replace")[:80].ljust(80, b"\x00")

    rec_dtype = np.dtype([
        ("normal", "<f4", (3,)),
        ("v0", "<f4", (3,)),
        ("v1", "<f4", (3,)),
        ("v2", "<f4", (3,)),
        ("attr", "<u2"),
    ])
    records = np.empty(n_tris, dtype=rec_dtype)
    records["normal"] = fn
    records["v0"] = v0
    records["v1"] = v1
    records["v2"] = v2
    records["attr"] = 0

    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as fh:
        fh.write(header)
        fh.write(struct.pack("<I", n_tris))
        fh.write(records.tobytes())
    return out_path


def read_binary_stl(path: str | Path) -> tuple[np.ndarray, np.ndarray]:
    """Read a binary STL file back into welded ``(positions, triangles)``."""
    raw = Path(path).read_bytes()
    if len(raw) < 84:
        raise GeometryError(f"{path}: binary STL too short ({len(raw)} bytes)")
    n_tris = struct.unpack_from("<I", raw, 80)[0]
    expected_bytes = 84 + n_tris * 50
    if len(raw) != expected_bytes:
        raise GeometryError(
            f"{path}: binary STL byte size {len(raw)} != expected {expected_bytes} for {n_tris} tris"
        )
    rec_dtype = np.dtype([
        ("normal", "<f4", (3,)),
        ("v0", "<f4", (3,)),
        ("v1", "<f4", (3,)),
        ("v2", "<f4", (3,)),
        ("attr", "<u2"),
    ])
    records = np.frombuffer(raw, dtype=rec_dtype, count=n_tris, offset=84)
    all_v = np.stack([records["v0"], records["v1"], records["v2"]], axis=1).reshape((-1, 3))
    # Weld exact duplicate float32 vertices
    uniq_v, inv = np.unique(all_v, axis=0, return_inverse=True)
    tris = inv.reshape((-1, 3)).astype(np.int64)
    return uniq_v.astype(np.float64), tris


# ---------------------------------------------------------------------------
# End-to-end print STL build & QA
# ---------------------------------------------------------------------------

@dataclass
class PrintSTLResult:
    """Output paths and full print QA verdict from ``build_print_stl``."""

    stl_path: str
    base_stl_path: str | None
    profile: str
    qa: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    blocked: bool = False


def _strip_internal_voids_and_pinches(
    positions: np.ndarray,
    triangles: np.ndarray,
    height_mm: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Remove negative-volume internal void cavities (resin traps) and separate
    any distinct topological vertices that quantize to identical float32 coordinates
    so unindexed binary STLs round-trip with 0 non-manifold edges and 1 shell."""
    pos = np.asarray(positions, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64)
    n_v = len(pos)
    if n_v == 0 or len(tris) == 0:
        return pos, tris

    # 1. Partition into vertex-connected triangle shells and drop negative-volume voids
    parent = np.arange(n_v, dtype=np.int64)

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = int(parent[x])
        return x

    for a, b, c in tris:
        ra, rb, rc = find(int(a)), find(int(b)), find(int(c))
        if ra != rb:
            parent[rb] = ra
        if ra != rc:
            parent[rc] = ra

    comp_tris: dict[int, list[int]] = defaultdict(list)
    for idx, (a, _, _) in enumerate(tris):
        comp_tris[find(int(a))].append(idx)

    if len(comp_tris) > 1:
        kept_indices: list[int] = []
        for tidxs in comp_tris.values():
            ct = tris[tidxs]
            if signed_volume(pos, ct) > 0.0:
                kept_indices.extend(tidxs)
        if kept_indices:
            tris = tris[kept_indices]
            used = np.unique(tris)
            remap = np.full(n_v, -1, dtype=np.int64)
            remap[used] = np.arange(len(used), dtype=np.int64)
            pos = pos[used]
            tris = remap[tris]

    # 2. Quantize to float32 and separate any distinct vertices sharing identical float32 coords
    pos_f32 = pos.astype(np.float32)
    _, inv, counts = np.unique(pos_f32, axis=0, return_inverse=True, return_counts=True)
    if np.any(counts > 1):
        vn = _compute_vertex_normals(pos_f32.astype(np.float64), tris)
        eps = float(max(height_mm * 1e-5, 5e-4))
        pos_adj = pos_f32.astype(np.float64)
        dup_groups = np.where(counts > 1)[0]
        for g in dup_groups:
            vidxs = np.where(inv == g)[0]
            for rank, vi in enumerate(vidxs):
                if rank == 0:
                    continue
                nrm = vn[vi]
                if float(np.dot(nrm, nrm)) < 0.25:
                    nrm = np.array([0.0, 0.0, 1.0], dtype=np.float64)
                pos_adj[vi] = pos_adj[vi] + nrm * (eps * rank)
        pos_f32 = pos_adj.astype(np.float32)

    return pos_f32.astype(np.float64), tris


def build_print_stl(
    *,
    base: BasePackage,
    body_positions: np.ndarray,
    out_path: str | Path,
    profile: str | None = None,
    species_preset: dict[str, Any] | None = None,
    head_meshes: dict[str, tuple[np.ndarray, np.ndarray, str]] | None = None,
    head_mount: dict[str, Any] | None = None,
    part_meshes: list[tuple[str, np.ndarray, np.ndarray]] | None = None,
    include_base: bool | None = None,
    separate_base: bool = False,
    base_out_path: str | Path | None = None,
    base_diameter_mm: float | None = None,
    base_height_mm: float | None = None,
    strength_pass: bool = False,
    min_wall_mm: float | None = None,
    target_height_mm: float | None = None,
    strict: bool = False,
) -> PrintSTLResult:
    """Strip helpers, fuse body + head + equipped parts + optional pedestal via
    Manifold CSG, scale to millimetres, run print QA, and write binary STL(s)."""
    prof = resolve_print_profile(profile)
    use_min_wall = float(min_wall_mm) if min_wall_mm is not None else prof.min_wall_mm
    use_base_dia = float(base_diameter_mm) if base_diameter_mm is not None else prof.base_diameter_mm
    use_base_h = float(base_height_mm) if base_height_mm is not None else prof.base_height_mm
    use_include_base = prof.default_include_base if include_base is None else bool(include_base)
    if separate_base:
        use_include_base = True

    warnings: list[str] = []
    errors: list[str] = []

    # 1. Strip non-printable helper vertices/triangles from body
    body_gltf, body_tris, stripped_verts, stripped_tris = extract_body_shell(base, body_positions)
    body_zup = gltf_to_zup(body_gltf)
    solids: list[m3d.Manifold] = [
        mesh_to_manifold(body_zup, body_tris, cap_boundaries=True, name="body")
    ]
    fused_part_names: list[str] = ["body"]

    # 2. Add printable head meshes (excluding anatomy & socket helpers)
    if head_meshes:
        mount_scale = np.array([1.0, 1.0, 1.0], dtype=np.float64)
        mount_trans = np.array([0.0, 0.0, 0.0], dtype=np.float64)
        if head_mount:
            if "scale" in head_mount:
                mount_scale = np.asarray(head_mount["scale"], dtype=np.float64)
            if "translation" in head_mount:
                tx, ty_d, tz_h = (float(x) for x in head_mount["translation"])
                mount_trans = np.array([tx, tz_h, ty_d], dtype=np.float64)

        for mname, (hpos, htris, mrole) in head_meshes.items():
            if mrole == "anatomy" or mname in _HEAD_PRINT_EXCLUDE_NAMES:
                continue
            h_gltf = export_head_positions(hpos) * mount_scale + mount_trans
            h_zup = gltf_to_zup(h_gltf)
            htris_out = np.asarray(htris)[:, [0, 2, 1]]
            try:
                solids.append(mesh_to_manifold(h_zup, htris_out, cap_boundaries=True, name=f"head:{mname}"))
                fused_part_names.append(f"head:{mname}")
            except GeometryError as exc:
                warnings.append(f"Skipped non-manifold head part {mname!r}: {exc}")

    # 3. Add equipped socketed parts (already in glTF Y-up metres)
    if part_meshes:
        for pname, ppos, ptris in part_meshes:
            p_zup = gltf_to_zup(ppos)
            solids.append(mesh_to_manifold(p_zup, ptris, cap_boundaries=True, name=f"part:{pname}"))
            fused_part_names.append(f"part:{pname}")

    # 4. Boolean union into 1 fused solid (0 internal walls)
    fused = fuse_print_solids(solids)

    # 5. Uniform scale to chosen millimetre height, seated at Z = 0.0 mm
    bb = fused.bounding_box()  # (min_x, min_y, min_z, max_x, max_y, max_z)
    natural_height_m = float(bb[5] - bb[2])
    if natural_height_m <= 1e-6:
        raise GeometryError("fused character has zero height")

    chosen_height_mm = resolve_target_height_mm(
        prof,
        species_preset=species_preset,
        natural_height_m=natural_height_m,
        target_height_mm=target_height_mm,
    )
    scale_factor = chosen_height_mm / natural_height_m
    cx = (bb[0] + bb[3]) * 0.5
    cy = (bb[1] + bb[4]) * 0.5
    z_min = bb[2]
    # Translate feet to Z=0 and center XY at origin, then scale to mm
    fused = fused.translate((-cx, -cy, -z_min)).scale((scale_factor, scale_factor, scale_factor))
    char_bb = fused.bounding_box()
    character_height_mm = float(char_bb[5] - char_bb[2])

    # 6. Optional explicit strength pass (NEVER silent per Rule HF7)
    strength_log: list[dict[str, Any]] = []
    if strength_pass:
        fused, strength_log = apply_strength_pass(fused, use_min_wall)

    # 7. Optional pedestal base (fused or separate watertight STL)
    base_stl_out: str | None = None
    base_qa: dict[str, Any] | None = None
    if use_include_base:
        if separate_base:
            pedestal = build_pedestal_manifold(
                diameter_mm=use_base_dia,
                height_mm=use_base_h,
                center_xy=(0.0, 0.0),
                z_bottom_mm=0.0,
            )
            ped_pos, ped_tris = manifold_to_arrays(pedestal)
            out_p = Path(out_path)
            b_path = Path(base_out_path) if base_out_path else out_p.with_name(f"{out_p.stem}_base.stl")
            written_base = write_binary_stl(
                b_path,
                ped_pos,
                ped_tris,
                header_text=f"AnthroForge Pedestal Base ({use_base_dia:.1f}mm x {use_base_h:.1f}mm)",
            )
            base_stl_out = str(written_base)
            base_qa = audit_stl_topology(ped_pos, ped_tris)
        else:
            # Lift character onto pedestal top with small overlap so union produces 1 solid
            fused = fused.translate((0.0, 0.0, use_base_h - BASE_OVERLAP_MM))
            pedestal = build_pedestal_manifold(
                diameter_mm=use_base_dia,
                height_mm=use_base_h,
                center_xy=(0.0, 0.0),
                z_bottom_mm=0.0,
            )
            fused = fuse_print_solids([fused, pedestal])

    # 8. Clean micro-slivers / enforce 100,000-triangle cap and float32 STL integrity
    micro_tol = max(chosen_height_mm * 2e-5, 5e-4)
    fused = fused.simplify(micro_tol)
    if fused.num_tri() > prof.triangle_cap:
        tol = max(chosen_height_mm * 0.0005, 0.01)
        for _ in range(6):
            if fused.num_tri() <= prof.triangle_cap:
                break
            fused = fused.simplify(tol)
            tol *= 2.0

    # If CSG left microscopic disconnected debris (< 0.1% of main volume), keep the main solid
    comps = fused.decompose()
    if len(comps) > 1:
        comps_sorted = sorted(comps, key=lambda c: c.volume(), reverse=True)
        main_vol = comps_sorted[0].volume()
        kept = [c for c in comps_sorted if c.volume() >= main_vol * 0.001]
        if len(kept) == 1:
            fused = kept[0]

    # 9. Strip internal voids & float32 pinch duplicates, then run pre-export print QA
    final_pos_f64, final_tris = manifold_to_arrays(fused)
    final_pos, final_tris = _strip_internal_voids_and_pinches(
        final_pos_f64, final_tris, chosen_height_mm
    )
    # Drop any degenerate triangles collapsed by float32 quantization
    v0_q = final_pos[final_tris[:, 0]]
    v1_q = final_pos[final_tris[:, 1]]
    v2_q = final_pos[final_tris[:, 2]]
    non_degen = (
        (np.linalg.norm(v1_q - v0_q, axis=1) > 0.0)
        & (np.linalg.norm(v2_q - v1_q, axis=1) > 0.0)
        & (np.linalg.norm(v0_q - v2_q, axis=1) > 0.0)
    )
    if not non_degen.all():
        final_tris = final_tris[non_degen]
    topo = audit_stl_topology(final_pos, final_tris)
    _, _, thin_warnings, measured_min_wall = measure_wall_thickness(
        fused, final_pos, final_tris, min_wall_mm=use_min_wall
    )

    scale_error_mm = abs(character_height_mm - chosen_height_mm)
    scale_ok = scale_error_mm <= SCALE_TOLERANCE_MM
    tri_cap_ok = topo["triangle_count"] <= prof.triangle_cap

    if not topo["manifold"]:
        errors.append(
            f"Non-manifold STL output: {topo['open_boundary_edges']} open boundary edges, "
            f"{topo['non_manifold_edges']} non-manifold edges"
        )
    if topo["volume_mm3"] <= 0.0:
        errors.append(f"Non-positive volume: {topo['volume_mm3']} mm^3")
    if not tri_cap_ok:
        errors.append(
            f"Triangle count {topo['triangle_count']} exceeds {prof.triangle_cap} cap"
        )
    if not scale_ok:
        errors.append(
            f"Character height {character_height_mm:.3f} mm differs from target "
            f"{chosen_height_mm:.3f} mm by {scale_error_mm:.3f} mm (> {SCALE_TOLERANCE_MM} mm)"
        )
    if topo["components"] != 1:
        warnings.append(
            f"Exported STL contains {topo['components']} disconnected shell components (expected 1)"
        )
    for tw in thin_warnings:
        warnings.append(tw["message"])

    blocked = bool(errors)
    if strict and blocked:
        raise GeometryError(
            "strict print STL QA failed: " + "; ".join(errors)
        )

    written_stl = write_binary_stl(
        out_path,
        final_pos,
        final_tris,
        header_text=f"AnthroForge STL {prof.name} {chosen_height_mm:.1f}mm",
    )

    qa: dict[str, Any] = {
        **topo,
        "profile": prof.name,
        "character_height_mm": round(character_height_mm, 4),
        "target_height_mm": round(chosen_height_mm, 4),
        "scale_error_mm": round(scale_error_mm, 4),
        "scale_ok": scale_ok,
        "triangle_cap": prof.triangle_cap,
        "triangle_cap_ok": tri_cap_ok,
        "min_wall_mm": round(use_min_wall, 4),
        "measured_min_wall_mm": measured_min_wall,
        "thin_wall_warnings": thin_warnings,
        "strength_pass_applied": bool(strength_pass),
        "strength_pass_log": strength_log,
        "stripped_helper_vertices": stripped_verts,
        "stripped_helper_triangles": stripped_tris,
        "fused_parts": fused_part_names,
        "include_base": use_include_base,
        "separate_base": bool(separate_base),
        "base_qa": base_qa,
        "warnings": warnings,
        "errors": errors,
        "blocked": blocked,
    }
    return PrintSTLResult(
        stl_path=str(written_stl),
        base_stl_path=base_stl_out,
        profile=prof.name,
        qa=qa,
        warnings=warnings,
        errors=errors,
        blocked=blocked,
    )
